#!/usr/bin/env python3
"""Seeded Hot Pursuit campaign randomizer with Championship feature parity.

The Hot Pursuit campaign uses the same fixed-size FRONTB event, race,
eligibility, opponent, reward, and language structures as Championship, but it
adds Delivery (type 5) and Pursuit Challenge (type 6) events and can contain
multiple completion rows for one event.  This module keeps those special roles
intact while exposing the same randomizer controls as Championship.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import struct
import tempfile
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from championship_race_editor import (
    CHAMPIONSHIP_LZC_MAX_CHAIN,
    EVENT_ELIGIBILITY_COUNT_OFFSET,
    EVENT_ELIGIBILITY_INDEX_OFFSET,
    EVENT_INTERNAL_NAME_OFFSET,
    EVENT_INTERNAL_NAME_SIZE,
    EVENT_OPPONENT_COUNT_OFFSET,
    EVENT_OPPONENT_INDEX_OFFSET,
    EVENT_OPPONENT_MAX_SLOTS,
    EVENT_TYPE_NAMES,
    EVENT_TYPE_OFFSET,
    FrontbPair,
    ChampionshipData,
    TrackDefinition,
    _editor_backup_path,
    _encode_internal_name,
    _ensure_original_backup,
    encode_race_lap_count,
    encode_race_traffic_density,
    parse_globalb_car_catalog,
    parse_globalb_track_catalog,
    parse_hot_pursuit_bytes,
    sha256_bytes,
)
from championship_randomizer import (
    AI_MODE_HARD,
    AI_MODE_MAXIMUM,
    AI_MODE_RETAIL,
    COMPLETION_MODE_HARDCORE,
    COMPLETION_MODE_PROGRESSIVE,
    RANDOMIZER_MODE_CURATED,
    RANDOMIZER_MODE_DONT_HOLD_BACK,
    RANDOMIZER_MODE_FAIR_CHAOS,
    RANDOMIZER_MODES,
    TRAFFIC_CAR_NAMES,
    TRAFFIC_DENSITY_FULL,
    TRAFFIC_DENSITY_MODES,
    TRAFFIC_DENSITY_PRESETS,
    TRAFFIC_DENSITY_PRESET_VALUES,
    TRAFFIC_DENSITY_RETAIL,
    POINT_TO_POINT_TRACK_CODES,
)
from championship_reward_validation import (
    REWARD_SHUFFLE_BALANCED,
    REWARD_SHUFFLE_FULL,
    REWARD_SHUFFLE_MODES,
    REWARD_SHUFFLE_OFF,
    RewardAudit,
    RewardPayload,
    reward_label,
    reward_unlock_sentence,
)
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from frontend_language import (
    FrontendLanguageData,
    build_edited_language_bytes,
    parse_frontend_language_bytes,
)


@dataclass(frozen=True)
class HotPursuitRandomizerOptions:
    seed: str
    randomize_event_types: bool = True
    randomize_tracks: bool = True
    randomize_laps: bool = True
    randomize_eligibility: bool = True
    randomize_opponents: bool = True
    update_visible_text: bool = True
    update_internal_labels: bool = True
    shuffle_rewards: bool = False
    reward_shuffle_mode: str = REWARD_SHUFFLE_OFF
    completion_mode: str = COMPLETION_MODE_PROGRESSIVE
    ai_mode: str = AI_MODE_HARD
    randomizer_mode: str = RANDOMIZER_MODE_CURATED
    include_nfs_editions: bool = False
    include_traffic_cars: bool = False
    traffic_density_mode: str = TRAFFIC_DENSITY_RETAIL


@dataclass(frozen=True)
class HotPursuitCompletionUpdate:
    rule_index: int
    old_type: int
    old_value: int
    new_type: int
    new_value: int


@dataclass(frozen=True)
class HotPursuitRandomizedEventPlan:
    event_number: int
    class_tier: int
    old_type: int
    new_type: int
    race_config_indices: Tuple[int, ...]
    old_tracks: Tuple[int, ...]
    new_tracks: Tuple[int, ...]
    old_laps: Tuple[int, ...]
    new_laps: Tuple[int, ...]
    old_traffic_density_percents: Tuple[int, ...]
    new_traffic_density_percents: Tuple[int, ...]
    old_completion_type: int
    old_completion_value: int
    new_completion_type: int
    new_completion_value: int
    completion_updates: Tuple[HotPursuitCompletionUpdate, ...]
    eligibility_start: int
    eligibility_count: int
    opponent_indices: Tuple[int, ...]
    eligible_car_indices: Tuple[int, ...]
    opponent_car_indices: Tuple[int, ...]
    title: str
    description: str
    internal_name: str
    reward_index: Optional[int]
    reward_type: Optional[int]
    reward_object_id: Optional[int]
    reward_variant: Optional[int]
    reward_condition_value: Optional[int]
    reward_source_event: Optional[int]
    reward_display: str


@dataclass(frozen=True)
class HotPursuitRandomizerPlan:
    seed: str
    seed_value: int
    options: HotPursuitRandomizerOptions
    events: Tuple[HotPursuitRandomizedEventPlan, ...]
    opponent_difficulty_overrides: Tuple[Tuple[int, int], ...]
    eligibility_entry_overrides: Tuple[Tuple[int, int, int], ...]
    opponent_preset_overrides: Tuple[Tuple[int, int, int, int], ...]
    warnings: Tuple[str, ...]
    reward_audit: RewardAudit


@dataclass(frozen=True)
class HotPursuitRandomizerApplyResult:
    seed: str
    event_count: int
    frontb_change_count: int
    language_change_count: int
    bun_path: str
    lzc_path: str
    language_path: str
    manifest_path: str
    old_frontb_sha256: str
    new_frontb_sha256: str
    old_language_sha256: str
    new_language_sha256: str
    compatibility_patch_groups: Tuple[str, ...] = ()
    compatibility_patch_report_path: str = ""


def _seed_value(seed: str) -> int:
    text = str(seed).strip() or "NFSHP2-HOT-PURSUIT"
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")


def _fit_cp1252(text: str, max_bytes: int, *, ellipsis: str = "...") -> str:
    text = " ".join(str(text).split())
    if len(text.encode("cp1252", "replace")) <= max_bytes:
        return text
    reserve = len(ellipsis.encode("cp1252", "replace"))
    if max_bytes <= reserve:
        return ellipsis[:max_bytes]
    words = text.split()
    while words:
        candidate = " ".join(words).rstrip(" ,;:-") + ellipsis
        if len(candidate.encode("cp1252", "replace")) <= max_bytes:
            return candidate
        words.pop()
    return ellipsis


def _is_traffic_name(name: str) -> bool:
    return str(name or "").upper() in TRAFFIC_CAR_NAMES


def _is_cop_name(name: str) -> bool:
    text = str(name or "").upper()
    return text == "CROWNVIC" or text.endswith("COP")


def _is_nfs_edition_name(name: str) -> bool:
    text = str(name or "").upper()
    return text.endswith("HP") and not _is_cop_name(text)


def _event_family(event_type: int, race_count: int, opponent_count: int) -> str:
    if event_type == 6:
        return "pursuit"
    if event_type in {1, 5} and opponent_count == 0:
        return "solo"
    if race_count > 1:
        return "series"
    return "race"


def _compatible_event_types(event) -> Tuple[int, ...]:
    family = _event_family(event.event_type_code, event.race_count, event.opponent_count)
    if family == "pursuit":
        # Type 6 changes the player/opponent roles and is not mixed with normal
        # races until the police-spawn tables are fully decoded.
        return (6,)
    if family == "solo":
        return (1, 5)
    if family == "series":
        return (3, 4)
    if event.opponent_count >= 2:
        return (0, 2, 3)
    return (0,)


def _progressive_lap_range(event_number: int) -> Tuple[int, int]:
    if event_number <= 8:
        return 1, 3
    if event_number <= 18:
        return 2, 5
    if event_number <= 26:
        return 3, 7
    return 4, 10


def _short_track_name(name: str) -> str:
    return (
        str(name)
        .replace(" Overcast", "")
        .replace(" Sunset", "")
        .replace(" Sunrise", "")
        .replace(" Paradise", "")
    )


def _event_type_suffix(event_type: int) -> str:
    return {
        0: "Race",
        1: "Time Trial",
        2: "Lap Knockout",
        3: "Knockout",
        4: "Tournament",
        5: "Delivery",
        6: "Pursuit",
    }.get(event_type, "Challenge")


def _event_intro(event_type: int, track_name: str, laps: Sequence[int], opponent_count: int, race_count: int) -> str:
    lap = laps[0] if laps else 1
    if event_type == 6:
        return f"Take the police car and stop {opponent_count} racer{'s' if opponent_count != 1 else ''} at {track_name}."
    if event_type == 5:
        return f"Deliver the selected car through {track_name} before the target time."
    if event_type == 1:
        return f"Beat the target time at {track_name}."
    if event_type == 2:
        return f"Survive a {lap}-lap knockout at {track_name}."
    if event_type == 3:
        return f"Win the knockout challenge starting at {track_name}."
    if event_type == 4:
        return f"Race a {race_count}-round tournament starting at {track_name}."
    return f"Race {lap} lap{'s' if lap != 1 else ''} at {track_name}."


def _completion_rules_for_event(data: ChampionshipData, event_number: int):
    return tuple(rule for rule in data.completion_rules if rule.event_number == int(event_number))


def _reward_payloads_by_event(data: ChampionshipData) -> Dict[int, RewardPayload]:
    result: Dict[int, RewardPayload] = {}
    for event in sorted(data.events, key=lambda item: item.number):
        if len(event.reward_indices) > 1:
            raise ValueError(f"Hot Pursuit Event {event.number} has more than one reward slot.")
        if not event.reward_indices:
            continue
        reward = data.reward_rules[event.reward_indices[0]]
        result[event.number] = RewardPayload(
            reward_type=reward.reward_type,
            object_id=reward.object_id,
            variant=reward.variant,
            source_event=event.number,
        )
    return result


def audit_hot_pursuit_rewards(data: ChampionshipData) -> RewardAudit:
    issues: List[str] = []
    notes: List[str] = []
    payloads: List[Tuple[int, int, int]] = []
    consumed: List[int] = []
    car_count = track_count = win_count = timed_count = 0
    for event in sorted(data.events, key=lambda item: item.number):
        if len(event.reward_indices) > 1:
            issues.append(f"Event {event.number} has {len(event.reward_indices)} reward slots; expected zero or one.")
        for reward_index in event.reward_indices:
            consumed.append(reward_index)
            if not 0 <= reward_index < len(data.reward_rules):
                issues.append(f"Event {event.number} references invalid reward index {reward_index}.")
                continue
            reward = data.reward_rules[reward_index]
            payloads.append((reward.reward_type, reward.object_id, reward.variant))
            if reward.reward_type == 0:
                car_count += 1
                if reward.object_id not in data.cars:
                    issues.append(f"Reward {reward_index} car ID {reward.object_id} is not in GLOBALB.")
            elif reward.reward_type == 1:
                track_count += 1
                if reward.object_id not in data.tracks:
                    issues.append(f"Reward {reward_index} track 0x{reward.object_id:02X} is not in GLOBALB.")
            else:
                issues.append(f"Reward {reward_index} uses unsupported type {reward.reward_type}.")
            if reward.condition_value > 8:
                timed_count += 1
            else:
                win_count += 1
    if len(consumed) != len(set(consumed)):
        issues.append("At least one Hot Pursuit reward row is shared by multiple events.")
    if sorted(consumed) != list(range(len(data.reward_rules))):
        issues.append(
            f"Hot Pursuit reward references are not a complete contiguous table: {sorted(consumed)}."
        )
    notes.extend((
        "Only reward type/object/variant are shuffled; the destination event keeps its original requirement.",
        "All 21 Hot Pursuit reward rows and event reward-slot counts remain fixed.",
    ))
    return RewardAudit(
        valid=not issues,
        reward_event_count=len(consumed),
        reward_record_count=len(consumed),
        car_reward_count=car_count,
        track_reward_count=track_count,
        win_requirement_count=win_count,
        timed_requirement_count=timed_count,
        unique_payload_count=len(set(payloads)),
        issues=tuple(issues),
        notes=tuple(notes),
    )


def _build_reward_assignment(data: ChampionshipData, mode: str, rng: random.Random):
    audit = audit_hot_pursuit_rewards(data)
    original = _reward_payloads_by_event(data)
    if mode == REWARD_SHUFFLE_OFF:
        return original, audit
    if mode not in REWARD_SHUFFLE_MODES:
        raise ValueError(f"Unsupported reward shuffle mode: {mode}")
    if not audit.valid:
        raise ValueError("Hot Pursuit reward audit failed:\n- " + "\n- ".join(audit.issues))
    events = sorted(original)
    assignment: Dict[int, RewardPayload] = {}
    if mode == REWARD_SHUFFLE_FULL:
        payloads = list(original.values())
        rng.shuffle(payloads)
        assignment = dict(zip(events, payloads))
    else:
        by_type: Dict[int, List[RewardPayload]] = defaultdict(list)
        destinations: Dict[int, List[int]] = defaultdict(list)
        for number in events:
            payload = original[number]
            by_type[payload.reward_type].append(payload)
            destinations[payload.reward_type].append(number)
        for reward_type in sorted(by_type):
            payloads = list(by_type[reward_type])
            rng.shuffle(payloads)
            assignment.update(zip(destinations[reward_type], payloads))
    if Counter(item.key for item in original.values()) != Counter(item.key for item in assignment.values()):
        raise RuntimeError("Hot Pursuit reward shuffle changed the payload multiset.")
    return assignment, audit


def _class_car_pools(data: ChampionshipData) -> Dict[int, set[int]]:
    pools: Dict[int, set[int]] = {tier: set() for tier in range(1, 6)}
    for event in data.events:
        for index in event.eligibility_indices:
            value = data.eligibility_entries[index].car_index
            if value <= 0xFF:
                pools[event.class_tier].add(value)
        for index in event.opponent_indices:
            pools[event.class_tier].add(data.opponents[index].car_id)
    return pools


def _eligible_consumers(data: ChampionshipData) -> Dict[int, Tuple[int, ...]]:
    result: Dict[int, List[int]] = {index: [] for index in range(len(data.eligibility_entries))}
    for event in data.events:
        for index in event.eligibility_indices:
            result[index].append(event.number)
    return {index: tuple(sorted(set(values))) for index, values in result.items()}


def _opponent_consumers(data: ChampionshipData) -> Dict[int, Tuple[int, ...]]:
    result: Dict[int, List[int]] = {index: [] for index in range(len(data.opponents))}
    for event in data.events:
        for index in event.opponent_indices:
            result[index].append(event.number)
    return {index: tuple(sorted(set(values))) for index, values in result.items()}


def _car_pools(data: ChampionshipData, options: HotPursuitRandomizerOptions):
    tier_existing = _class_car_pools(data)
    standard: set[int] = set()
    cops: set[int] = set()
    nfs: set[int] = set()
    traffic: set[int] = set()
    for index, name in data.cars.items():
        if not 0 <= index <= 0xFF:
            continue
        if _is_traffic_name(name):
            traffic.add(index)
        elif _is_cop_name(name):
            cops.add(index)
        elif _is_nfs_edition_name(name):
            nfs.add(index)
        else:
            standard.add(index)
    allowed_standard = set(standard)
    if options.include_nfs_editions:
        allowed_standard.update(nfs)
    if options.include_traffic_cars:
        allowed_standard.update(traffic)
    tier_pools: Dict[int, List[int]] = {}
    for tier in range(1, 6):
        values = sorted(value for value in tier_existing[tier] if value in allowed_standard)
        if options.include_nfs_editions:
            # NFS editions inherit the tier of their base car when the base name exists.
            base_names = {data.car_name(value).upper() for value in tier_existing[tier]}
            values.extend(
                value for value in sorted(nfs)
                if data.car_name(value).upper()[:-2] in base_names and value not in values
            )
        tier_pools[tier] = values or sorted(allowed_standard)
    if not allowed_standard:
        raise ValueError("No usable Hot Pursuit racer cars were found in GLOBALB.")
    if not cops:
        raise ValueError("No Hot Pursuit police-car IDs were found in GLOBALB.")
    return tier_pools, sorted(allowed_standard), sorted(cops), sorted(nfs), sorted(traffic)


def _random_values_with_required(rng: random.Random, pool: Sequence[int], count: int, required: Iterable[int] = ()) -> List[int]:
    values: List[int] = []
    for value in required:
        if value in pool and value not in values and len(values) < count:
            values.append(value)
    while len(values) < count:
        values.append(rng.choice(list(pool)))
    rng.shuffle(values)
    return values


def _build_car_tables(data: ChampionshipData, options: HotPursuitRandomizerOptions, rng: random.Random):
    tier_pools, unrestricted, cops, nfs_ids, traffic_ids = _car_pools(data, options)
    event_by_number = {event.number: event for event in data.events}
    eligibility_consumers = _eligible_consumers(data)
    eligibility_map: Dict[int, int] = {}
    for entry in data.eligibility_entries:
        if entry.car_index > 0xFF:
            # Event 31/32 use special 16-bit selectors; preserve until their
            # meaning is decoded instead of silently replacing them.
            eligibility_map[entry.index] = entry.car_index
            continue
        consumers = [event_by_number[number] for number in eligibility_consumers[entry.index]]
        if any(event.event_type_code == 6 for event in consumers):
            pool = cops
        elif options.randomizer_mode in {RANDOMIZER_MODE_FAIR_CHAOS, RANDOMIZER_MODE_DONT_HOLD_BACK}:
            pool = unrestricted
        else:
            tiers = sorted({event.class_tier for event in consumers}) or [5]
            merged = sorted({value for tier in tiers for value in tier_pools[tier]})
            pool = merged or unrestricted
        eligibility_map[entry.index] = rng.choice(pool)

    # Ensure every randomized selectable racer can also appear in at least one
    # opponent preset. This supports the Fair Chaos subset guarantee.
    required_racers = sorted({value for value in eligibility_map.values() if value <= 0xFF and value not in cops})
    opponent_consumers = _opponent_consumers(data)
    opponent_map: Dict[int, Tuple[int, int, int]] = {}
    required_iter = iter(required_racers)
    for entry in data.opponents:
        consumers = [event_by_number[number] for number in opponent_consumers[entry.index]]
        if options.randomizer_mode in {RANDOMIZER_MODE_FAIR_CHAOS, RANDOMIZER_MODE_DONT_HOLD_BACK}:
            pool = unrestricted
        else:
            tiers = sorted({event.class_tier for event in consumers}) or [5]
            merged = sorted({value for tier in tiers for value in tier_pools[tier]})
            pool = merged or unrestricted
        try:
            required_value = next(required_iter)
        except StopIteration:
            required_value = None
        car = required_value if required_value in pool else rng.choice(pool)
        skin = 255 if car in traffic_ids else (entry.skin_id if entry.skin_id in range(1, 10) or entry.skin_id == 255 else 255)
        opponent_map[entry.index] = (car, skin, entry.difficulty)
    return eligibility_map, opponent_map, tier_pools, unrestricted, cops, nfs_ids, traffic_ids


def _event_has_special_eligibility(data: ChampionshipData, event) -> bool:
    """Return True when an event references a flagged/16-bit selector.

    Retail Hot Pursuit Events 31 and 32 use eligibility values above 0xFF.
    Their exact runtime meaning is still being researched, so normal modes retain
    those selectors.  Fair Chaos cannot compare ordinary opponent car IDs with
    an opaque selector and must instead materialize an explicit car range.
    """
    return any(
        data.eligibility_entries[index].car_index > 0xFF
        for index in event.eligibility_indices
    )


def _valid_eligibility_ranges(
    data: ChampionshipData,
    eligibility_map: Mapping[int, int],
    event,
    cops: set[int],
    *,
    maximum_count: int = 7,
    preserve_special_selector: bool = True,
) -> List[Tuple[int, int]]:
    if preserve_special_selector and _event_has_special_eligibility(data, event):
        return [(event.eligibility_indices[0], event.eligibility_count)] if event.eligibility_indices else []
    want_cop = event.event_type_code == 6
    ranges: List[Tuple[int, int]] = []
    count_max = min(maximum_count, len(data.eligibility_entries))
    for count in range(1, count_max + 1):
        for start in range(0, len(data.eligibility_entries) - count + 1):
            values = [eligibility_map[index] for index in range(start, start + count)]
            if any(value > 0xFF for value in values):
                continue
            if want_cop and all(value in cops for value in values):
                ranges.append((start, count))
            elif not want_cop and all(value not in cops for value in values):
                ranges.append((start, count))
    return ranges


def _effective_reward_mode(options: HotPursuitRandomizerOptions) -> str:
    mode = str(options.reward_shuffle_mode or REWARD_SHUFFLE_OFF)
    if mode == REWARD_SHUFFLE_OFF and options.shuffle_rewards:
        mode = REWARD_SHUFFLE_FULL
    if mode not in REWARD_SHUFFLE_MODES:
        raise ValueError(f"Unsupported reward shuffle mode: {mode}")
    return mode


def generate_hot_pursuit_randomizer_plan(
    data: ChampionshipData,
    language_data: FrontendLanguageData,
    options: HotPursuitRandomizerOptions,
) -> HotPursuitRandomizerPlan:
    if options.randomizer_mode not in RANDOMIZER_MODES:
        raise ValueError(f"Unsupported randomizer mode: {options.randomizer_mode}")
    if options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS and (
        not options.randomize_eligibility or not options.randomize_opponents
    ):
        raise ValueError(
            "Fair Chaos requires both Eligible cars and Opponents to be enabled so its player-versus-AI fairness guarantee can be verified."
        )
    if options.traffic_density_mode not in TRAFFIC_DENSITY_MODES:
        raise ValueError(f"Unsupported civilian traffic mode: {options.traffic_density_mode}")
    seed_value = _seed_value(options.seed)
    rng = random.Random(seed_value)
    car_rng = random.Random(seed_value ^ 0x48505F434152535F)
    reward_rng = random.Random(seed_value ^ 0x48505F5245574152)
    all_tracks = sorted(data.tracks)
    circuit_tracks = [code for code in all_tracks if code not in POINT_TO_POINT_TRACK_CODES] or all_tracks
    point_to_point = [code for code in all_tracks if code in POINT_TO_POINT_TRACK_CODES] or all_tracks

    use_custom_eligibility = options.randomize_eligibility
    use_custom_opponents = options.randomize_opponents
    eligibility_map: Dict[int, int] = {entry.index: entry.car_index for entry in data.eligibility_entries}
    opponent_map: Dict[int, Tuple[int, int, int]] = {
        entry.index: (entry.car_id, entry.skin_id, entry.difficulty) for entry in data.opponents
    }
    tier_pools: Dict[int, List[int]] = {}
    unrestricted: List[int] = []
    cops: List[int] = []
    nfs_ids: List[int] = []
    traffic_ids: List[int] = []
    if use_custom_eligibility or use_custom_opponents:
        eligibility_map, opponent_map, tier_pools, unrestricted, cops, nfs_ids, traffic_ids = _build_car_tables(data, options, car_rng)
    else:
        tier_pools, unrestricted, cops, nfs_ids, traffic_ids = _car_pools(data, options)
    cop_set = set(cops)

    reward_mode = _effective_reward_mode(options)
    reward_by_event, reward_audit = _build_reward_assignment(data, reward_mode, reward_rng)
    warnings: List[str] = [
        "All 32 Hot Pursuit event records, event order, class tiers, localization IDs, race counts, and completion-row counts are preserved.",
        "Delivery and Pursuit Challenge roles are kept in their safe event families; type 6 is not converted into a normal race.",
        (
            "Event 31/32 special 16-bit eligibility selectors are converted to explicit player-car ranges for Fair Chaos; "
            "other car-logic modes preserve them until their exact runtime meaning is decoded."
        ),
        reward_audit.summary,
    ]
    if options.include_nfs_editions:
        warnings.append(f"NFS Edition pool enabled ({len(nfs_ids)} detected IDs).")
    if options.include_traffic_cars:
        warnings.append(f"Traffic-car pool enabled ({len(traffic_ids)} detected IDs); required compatibility patches apply.")

    config_assignments: Dict[int, Tuple[int, int, int]] = {}
    difficulty_overrides: Dict[int, int] = {}
    plans: List[HotPursuitRandomizedEventPlan] = []

    for event in sorted(data.events, key=lambda item: item.number):
        old_type = event.event_type_code
        new_type = rng.choice(_compatible_event_types(event)) if options.randomize_event_types else old_type
        old_tracks = tuple(data.race_configuration(index).track_code for index in event.race_config_indices)
        old_laps = tuple(data.race_configuration(index).lap_count for index in event.race_config_indices)
        old_traffic = tuple(data.race_configuration(index).traffic_density_percent for index in event.race_config_indices)
        new_tracks: List[int] = []
        new_laps: List[int] = []
        new_traffic: List[int] = []
        for config_index in event.race_config_indices:
            config = data.race_configuration(config_index)
            if config_index not in config_assignments:
                if options.randomize_tracks:
                    if new_type == 5:
                        track = rng.choice(point_to_point)
                    elif new_type in {1, 2}:
                        track = rng.choice(circuit_tracks)
                    else:
                        track = rng.choice(all_tracks)
                else:
                    track = config.track_code
                if options.randomize_laps and new_type not in {1, 5, 6}:
                    low, high = _progressive_lap_range(event.number)
                    lap = rng.randint(low, high)
                else:
                    lap = config.lap_count
                if options.traffic_density_mode == TRAFFIC_DENSITY_PRESETS:
                    traffic = rng.choice(TRAFFIC_DENSITY_PRESET_VALUES)
                elif options.traffic_density_mode == TRAFFIC_DENSITY_FULL:
                    traffic = rng.randint(0, 100)
                else:
                    traffic = config.traffic_density_percent
                config_assignments[config_index] = (track, lap, traffic)
            track, lap, traffic = config_assignments[config_index]
            new_tracks.append(track)
            new_laps.append(lap)
            new_traffic.append(traffic)

        completion_updates: List[HotPursuitCompletionUpdate] = []
        rules = _completion_rules_for_event(data, event.number)
        if not rules:
            raise ValueError(f"Hot Pursuit Event {event.number} has no completion row.")
        for rule in rules:
            new_rule_type = rule.condition_type
            new_rule_value = rule.value
            if rule.condition_type == 1:
                if options.completion_mode == COMPLETION_MODE_HARDCORE:
                    new_rule_value = 1
                else:
                    new_rule_value = rng.randint(1, max(1, min(rule.value, max(1, event.opponent_count))))
            # Time targets are deliberately preserved, matching Championship's
            # randomizer safety policy.
            completion_updates.append(HotPursuitCompletionUpdate(
                rule_index=rule.index,
                old_type=rule.condition_type,
                old_value=rule.value,
                new_type=new_rule_type,
                new_value=new_rule_value,
            ))

        # Retail Events 31/32 use opaque 16-bit eligibility selectors.  They
        # are valid in the retail campaign, but they are not literal car IDs,
        # so Fair Chaos used to compare values such as 0x4015/0x4019 against
        # 8-bit opponent IDs and fail for every seed.  In Fair Chaos only,
        # materialize those events onto a normal explicit eligibility range.
        # Other modes continue preserving the retail selectors unchanged.
        fair_chaos_special = (
            options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS
            and new_type != 6
            and _event_has_special_eligibility(data, event)
        )
        if options.randomize_eligibility or fair_chaos_special:
            ranges = _valid_eligibility_ranges(
                data,
                eligibility_map,
                event,
                cop_set,
                preserve_special_selector=not fair_chaos_special,
            )
            if not ranges:
                raise ValueError(f"No safe eligibility range exists for Hot Pursuit Event {event.number}.")
            if new_type in {1, 5, 6}:
                one_car = [item for item in ranges if item[1] == 1]
                eligibility_start, eligibility_count = car_rng.choice(one_car or ranges)
            else:
                eligibility_start, eligibility_count = car_rng.choice(ranges)
        else:
            eligibility_start = event.eligibility_indices[0] if event.eligibility_indices else 0
            eligibility_count = event.eligibility_count
        eligible_car_indices = tuple(
            eligibility_map[index] for index in range(eligibility_start, eligibility_start + eligibility_count)
        )

        if event.opponent_count:
            candidate_indices = list(range(len(data.opponents)))
            if options.randomizer_mode == RANDOMIZER_MODE_CURATED:
                pool = set(tier_pools.get(event.class_tier, unrestricted))
                candidate_indices = [index for index in candidate_indices if opponent_map[index][0] in pool]
            elif options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS and event.event_type_code != 6:
                eligible_set = {value for value in eligible_car_indices if value <= 0xFF}
                candidate_indices = [index for index in candidate_indices if opponent_map[index][0] in eligible_set]
            if not candidate_indices:
                candidate_indices = list(event.opponent_indices) or list(range(len(data.opponents)))
            if options.ai_mode == AI_MODE_HARD:
                hard = [index for index in candidate_indices if opponent_map[index][2] >= 6]
                if hard:
                    candidate_indices = hard
            if options.randomize_opponents:
                opponent_indices = tuple(car_rng.choice(candidate_indices) for _ in range(event.opponent_count))
            else:
                opponent_indices = tuple(event.opponent_indices)
            if options.ai_mode == AI_MODE_MAXIMUM:
                for index in opponent_indices:
                    difficulty_overrides[index] = 9
            opponent_car_indices = tuple(opponent_map[index][0] for index in opponent_indices)
        else:
            opponent_indices = ()
            opponent_car_indices = ()

        reward_index = event.reward_indices[0] if len(event.reward_indices) == 1 else None
        reward_type = reward_object = reward_variant = reward_condition = reward_source = None
        reward_display = "No reward"
        if reward_index is not None:
            current_reward = data.reward_rules[reward_index]
            payload = reward_by_event[event.number]
            reward_type = payload.reward_type
            reward_object = payload.object_id
            reward_variant = payload.variant
            reward_condition = current_reward.condition_value
            reward_source = payload.source_event
            reward_display = reward_label(data, reward_type, reward_object, reward_variant)

        track_name = data.track_name(new_tracks[0]) if new_tracks else "Unknown Course"
        title_entry = language_data.entry(event.title_string_id)
        desc_entry = language_data.entry(event.description_string_id)
        title = _fit_cp1252(f"{_short_track_name(track_name)} {_event_type_suffix(new_type)}", title_entry.max_encoded_bytes)
        intro = _event_intro(new_type, track_name, new_laps, event.opponent_count, event.race_count)
        reward_text = reward_unlock_sentence(data, reward_type, reward_object, reward_variant, reward_condition)
        description = _fit_cp1252(f"{intro} {reward_text}", desc_entry.max_encoded_bytes)
        internal = _fit_cp1252(
            f"HP Rnd E{event.number:02d} {_event_type_suffix(new_type)} {_short_track_name(track_name)}",
            EVENT_INTERNAL_NAME_SIZE - 1,
            ellipsis="",
        )
        primary = completion_updates[0]
        plans.append(HotPursuitRandomizedEventPlan(
            event_number=event.number,
            class_tier=event.class_tier,
            old_type=old_type,
            new_type=new_type,
            race_config_indices=tuple(event.race_config_indices),
            old_tracks=old_tracks,
            new_tracks=tuple(new_tracks),
            old_laps=old_laps,
            new_laps=tuple(new_laps),
            old_traffic_density_percents=old_traffic,
            new_traffic_density_percents=tuple(new_traffic),
            old_completion_type=primary.old_type,
            old_completion_value=primary.old_value,
            new_completion_type=primary.new_type,
            new_completion_value=primary.new_value,
            completion_updates=tuple(completion_updates),
            eligibility_start=eligibility_start,
            eligibility_count=eligibility_count,
            opponent_indices=opponent_indices,
            eligible_car_indices=eligible_car_indices,
            opponent_car_indices=opponent_car_indices,
            title=title,
            description=description,
            internal_name=internal,
            reward_index=reward_index,
            reward_type=reward_type,
            reward_object_id=reward_object,
            reward_variant=reward_variant,
            reward_condition_value=reward_condition,
            reward_source_event=reward_source,
            reward_display=reward_display,
        ))

    return HotPursuitRandomizerPlan(
        seed=options.seed.strip() or "NFSHP2-HOT-PURSUIT",
        seed_value=seed_value,
        options=options,
        events=tuple(plans),
        opponent_difficulty_overrides=tuple(sorted(difficulty_overrides.items())),
        eligibility_entry_overrides=tuple(
            (index, data.eligibility_entries[index].variant_or_wildcard, car)
            for index, car in sorted(eligibility_map.items())
        ) if use_custom_eligibility else (),
        opponent_preset_overrides=tuple(
            (index, car, skin, difficulty)
            for index, (car, skin, difficulty) in sorted(opponent_map.items())
        ) if use_custom_opponents else (),
        warnings=tuple(warnings),
        reward_audit=reward_audit,
    )


def _atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            Path(temp_name).unlink(missing_ok=True)
        except Exception:
            pass


def apply_hot_pursuit_randomizer_plan(
    pair: FrontbPair,
    language_path: Path,
    plan: HotPursuitRandomizerPlan,
    *,
    expected_frontb_sha256: str = "",
    expected_language_sha256: str = "",
    globalb_path: Optional[Path] = None,
    compatibility_patch_info: Optional[dict] = None,
) -> HotPursuitRandomizerApplyResult:
    if not pair.lzc_path or not pair.lzc_path.is_file() or not pair.bun_path or not pair.bun_path.is_file():
        raise FileNotFoundError("Hot Pursuit Randomizer requires synchronized FRONTB.LZC and FRONTB.BUN files.")
    language_path = Path(language_path)
    if not language_path.is_file():
        raise FileNotFoundError("Hot Pursuit Randomizer requires FE_ENGLISH.BIN.")
    lzc_raw = pair.lzc_path.read_bytes()
    bun_raw = pair.bun_path.read_bytes()
    decoded = decompress_lzc_bytes(lzc_raw)
    if decoded != bun_raw:
        raise ValueError("FRONTB.BUN does not match decompressed FRONTB.LZC.")
    old_frontb_sha = sha256_bytes(decoded)
    if expected_frontb_sha256 and expected_frontb_sha256 != old_frontb_sha:
        raise ValueError("FRONTB changed after the preview was generated. Generate a new preview.")
    language_raw = language_path.read_bytes()
    old_language_sha = sha256_bytes(language_raw)
    if expected_language_sha256 and expected_language_sha256 != old_language_sha:
        raise ValueError("FE_ENGLISH.BIN changed after the preview was generated. Generate a new preview.")

    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else None
    cars = parse_globalb_car_catalog(globalb_path)
    parsed = parse_hot_pursuit_bytes(decoded, tracks=tracks, cars=cars)
    patched = bytearray(decoded)
    intended: Dict[int, int] = {}
    frontb_changes: List[dict] = []

    def write(offset: int, new: bytes, field: str) -> None:
        old = bytes(patched[offset:offset + len(new)])
        if old == new:
            return
        for relative, value in enumerate(new):
            absolute = offset + relative
            previous = intended.get(absolute)
            if previous is not None and previous != value:
                raise ValueError(f"Randomizer has conflicting writes at FRONTB offset 0x{absolute:08X}.")
            intended[absolute] = value
        patched[offset:offset + len(new)] = new
        frontb_changes.append({"field": field, "offset": offset, "old": old.hex(), "new": new.hex()})

    for index, variant, car in plan.eligibility_entry_overrides:
        entry = parsed.eligibility_entries[index]
        write(entry.decoded_offset, struct.pack("<HH", variant, car), f"Hot Pursuit eligibility {index}")
    for index, car, skin, _difficulty in plan.opponent_preset_overrides:
        entry = parsed.opponents[index]
        write(entry.decoded_offset, bytes((car, skin)), f"Hot Pursuit opponent preset {index} car/skin")

    reward_mode = _effective_reward_mode(plan.options)
    for item in plan.events:
        event = parsed.event(item.event_number)
        write(event.record_offset + EVENT_TYPE_OFFSET, bytes((item.new_type,)), f"Hot Pursuit Event {event.number:02d} type")
        if plan.options.update_internal_labels:
            offset = event.record_offset + EVENT_INTERNAL_NAME_OFFSET
            original = bytes(patched[offset:offset + EVENT_INTERNAL_NAME_SIZE])
            write(offset, _encode_internal_name(item.internal_name, original), f"Hot Pursuit Event {event.number:02d} internal label")
        for slot, (config_index, track, lap, traffic) in enumerate(zip(
            item.race_config_indices, item.new_tracks, item.new_laps, item.new_traffic_density_percents
        ), 1):
            config = parsed.race_configuration(config_index)
            write(config.decoded_offset, bytes((track,)), f"Hot Pursuit Event {event.number:02d} race {slot} track")
            flags, parameter = encode_race_lap_count(config.setup_flags, config.parameter, lap)
            flags, parameter, target = encode_race_traffic_density(flags, parameter, config.target_value, traffic)
            write(config.decoded_offset + 1, bytes((flags,)), f"Hot Pursuit race config {config_index} flags")
            write(config.decoded_offset + 2, bytes((parameter,)), f"Hot Pursuit race config {config_index} parameter")
            write(config.decoded_offset + 3, bytes((target,)), f"Hot Pursuit race config {config_index} target")
        for update in item.completion_updates:
            rule = parsed.completion_rules[update.rule_index]
            write(rule.decoded_offset, struct.pack("<H", update.new_type), f"Hot Pursuit Event {event.number:02d} completion row {update.rule_index} type")
            write(rule.decoded_offset + 4, struct.pack("<I", update.new_value), f"Hot Pursuit Event {event.number:02d} completion row {update.rule_index} value")
        write(event.record_offset + EVENT_ELIGIBILITY_COUNT_OFFSET, bytes((item.eligibility_count,)), f"Hot Pursuit Event {event.number:02d} eligibility count")
        write(event.record_offset + EVENT_ELIGIBILITY_INDEX_OFFSET, struct.pack("<H", item.eligibility_start), f"Hot Pursuit Event {event.number:02d} eligibility start")
        if len(item.opponent_indices) > EVENT_OPPONENT_MAX_SLOTS:
            raise ValueError(f"Hot Pursuit Event {event.number} opponent count exceeds fixed capacity.")
        write(event.record_offset + EVENT_OPPONENT_COUNT_OFFSET, bytes((len(item.opponent_indices),)), f"Hot Pursuit Event {event.number:02d} opponent count")
        for slot in range(EVENT_OPPONENT_MAX_SLOTS):
            value = item.opponent_indices[slot] if slot < len(item.opponent_indices) else 0
            write(event.record_offset + EVENT_OPPONENT_INDEX_OFFSET + slot * 2, struct.pack("<H", value), f"Hot Pursuit Event {event.number:02d} opponent slot {slot + 1}")
        if reward_mode != REWARD_SHUFFLE_OFF and item.reward_index is not None:
            reward = parsed.reward_rules[item.reward_index]
            write(reward.decoded_offset, bytes((item.reward_type or 0,)), f"Hot Pursuit Event {event.number:02d} reward type")
            write(reward.decoded_offset + 1, bytes((item.reward_object_id or 0,)), f"Hot Pursuit Event {event.number:02d} reward object")
            write(reward.decoded_offset + 2, bytes((item.reward_variant or 0,)), f"Hot Pursuit Event {event.number:02d} reward variant")

    for index, difficulty in plan.opponent_difficulty_overrides:
        entry = parsed.opponents[index]
        write(entry.decoded_offset + 2, bytes((difficulty,)), f"Hot Pursuit opponent preset {index} AI")

    new_decoded = bytes(patched)
    verified = parse_hot_pursuit_bytes(new_decoded, tracks=tracks, cars=cars)
    if len(verified.events) != 32:
        raise RuntimeError("Randomized FRONTB no longer contains all 32 Hot Pursuit events.")
    for item in plan.events:
        event = verified.event(item.event_number)
        actual_eligible = tuple(verified.eligibility_entries[index].car_index for index in event.eligibility_indices)
        actual_opponents = tuple(verified.opponents[index].car_id for index in event.opponent_indices)
        if actual_eligible != item.eligible_car_indices:
            raise RuntimeError(f"Hot Pursuit Event {item.event_number:02d} eligibility verification failed.")
        if actual_opponents != item.opponent_car_indices:
            raise RuntimeError(f"Hot Pursuit Event {item.event_number:02d} opponent verification failed.")
        if plan.options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS and item.new_type != 6 and item.opponent_car_indices:
            if not set(actual_opponents).issubset(set(actual_eligible)):
                raise RuntimeError(f"Hot Pursuit Event {item.event_number:02d} Fair Chaos verification failed.")
    if reward_mode != REWARD_SHUFFLE_OFF:
        audit = audit_hot_pursuit_rewards(verified)
        if not audit.valid:
            raise RuntimeError("Post-edit Hot Pursuit reward audit failed: " + "; ".join(audit.issues))

    new_lzc = build_lzc_bytes(
        new_decoded,
        template=lzc_raw,
        preserve_template_size=True,
        max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN,
    )
    if len(new_lzc) != len(lzc_raw) or decompress_lzc_bytes(new_lzc) != new_decoded:
        raise RuntimeError("Randomized Hot Pursuit FRONTB failed same-size EA-COMP verification.")

    language_data = parse_frontend_language_bytes(language_raw, source_path=str(language_path))
    replacements: Dict[int, str] = {}
    if plan.options.update_visible_text:
        for item in plan.events:
            event = parsed.event(item.event_number)
            replacements[event.title_string_id] = item.title
            replacements[event.description_string_id] = item.description
    new_language, language_changes = build_edited_language_bytes(language_raw, replacements) if replacements else (language_raw, ())

    frontb_backups = []
    for path in (pair.lzc_path, pair.bun_path):
        frontb_backups.append(str(_ensure_original_backup(path, _editor_backup_path(path))))
    language_backup = language_path.with_suffix(language_path.suffix + ".bak")
    if not language_backup.exists():
        shutil.copy2(language_path, language_backup)
    try:
        _atomic_write(pair.lzc_path, new_lzc)
        _atomic_write(pair.bun_path, new_decoded)
        _atomic_write(language_path, new_language)
        if decompress_lzc_bytes(pair.lzc_path.read_bytes()) != pair.bun_path.read_bytes():
            raise RuntimeError("Post-save Hot Pursuit FRONTB synchronization failed.")
    except Exception:
        _atomic_write(pair.lzc_path, lzc_raw)
        _atomic_write(pair.bun_path, bun_raw)
        _atomic_write(language_path, language_raw)
        raise

    manifest = pair.lzc_path.with_name("FRONTB_HOT_PURSUIT_RANDOMIZER.json")
    manifest.write_text(json.dumps({
        "format_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "campaign": "Hot Pursuit",
        "seed": plan.seed,
        "seed_value": plan.seed_value,
        "options": asdict(plan.options),
        "frontb_backups": frontb_backups,
        "language_backup": str(language_backup),
        "old_frontb_sha256": old_frontb_sha,
        "new_frontb_sha256": sha256_bytes(new_decoded),
        "old_language_sha256": old_language_sha,
        "new_language_sha256": sha256_bytes(new_language),
        "frontb_change_count": len(frontb_changes),
        "language_change_count": len(language_changes),
        "warnings": list(plan.warnings),
        "reward_shuffle_mode": reward_mode,
        "reward_audit": asdict(plan.reward_audit),
        "events": [asdict(item) for item in plan.events],
        "frontb_changes": frontb_changes,
        "required_compatibility_patches": compatibility_patch_info or {"policy": "not-required", "groups": []},
    }, indent=2), encoding="utf-8")
    return HotPursuitRandomizerApplyResult(
        seed=plan.seed,
        event_count=len(plan.events),
        frontb_change_count=len(frontb_changes),
        language_change_count=len(language_changes),
        bun_path=str(pair.bun_path),
        lzc_path=str(pair.lzc_path),
        language_path=str(language_path),
        manifest_path=str(manifest),
        old_frontb_sha256=old_frontb_sha,
        new_frontb_sha256=sha256_bytes(new_decoded),
        old_language_sha256=old_language_sha,
        new_language_sha256=sha256_bytes(new_language),
        compatibility_patch_groups=tuple((compatibility_patch_info or {}).get("groups", ())),
        compatibility_patch_report_path=str((compatibility_patch_info or {}).get("report_path", "")),
    )
