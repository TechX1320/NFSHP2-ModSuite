#!/usr/bin/env python3
"""Seeded, progression-safe Championship campaign randomizer.

The initial creator intentionally leaves class tiers, event numbering, localization
IDs, reward-slot counts, and the unresolved event-unlock graph in place.  It
randomizes only confirmed fixed-size fields and existing table references, then
saves FRONTB once and FE_ENGLISH once.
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
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from championship_race_editor import (
    CHAMPIONSHIP_LZC_MAX_CHAIN,
    EVENT_CLASS_OFFSET,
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
    parse_championship_bytes,
    parse_globalb_car_catalog,
    parse_globalb_track_catalog,
    sha256_bytes,
)
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from frontend_language import (
    FrontendLanguageData,
    build_edited_language_bytes,
    parse_frontend_language_bytes,
)
from championship_reward_validation import (
    REWARD_SHUFFLE_FULL,
    REWARD_SHUFFLE_MODES,
    REWARD_SHUFFLE_OFF,
    RewardAudit,
    audit_championship_rewards,
    build_reward_assignment,
    reward_label,
    reward_unlock_sentence,
)

# These are the point-to-point course families proven by the clean Championship
# Point-to-Point Series / Knockout records.  Lap Knockout and Circuit Time Trial
# are restricted to the remaining circuit-capable course codes.
POINT_TO_POINT_TRACK_CODES = frozenset({
    0x0D, 0x10,  # Scenic Drive / Scenic Overcast
    0x17, 0x1A,  # Rocky Canyons / Rocky Overcast
    0x21, 0x24,  # Mediterranean Paradise / Dawn
    0x2B, 0x2E,  # Autumn Crossing / Sunset
    0x3F, 0x42,  # Tropical course / sunset variants
})

AI_MODE_RETAIL = "Retail progressive"
AI_MODE_HARD = "Hard (top clean tiers)"
AI_MODE_MAXIMUM = "Maximum confirmed (all AI 9)"
COMPLETION_MODE_PROGRESSIVE = "Progressive"
COMPLETION_MODE_HARDCORE = "Hardcore — Finish 1st"

RANDOMIZER_MODE_CURATED = "Curated progression"
RANDOMIZER_MODE_FAIR_CHAOS = "Fair Chaos — unrestricted, opponents match player choices"
RANDOMIZER_MODE_DONT_HOLD_BACK = "Don't Hold Back — unrestricted car pools"
RANDOMIZER_MODES = (
    RANDOMIZER_MODE_CURATED,
    RANDOMIZER_MODE_FAIR_CHAOS,
    RANDOMIZER_MODE_DONT_HOLD_BACK,
)

TRAFFIC_DENSITY_RETAIL = "Retail — keep existing"
TRAFFIC_DENSITY_PRESETS = "Random presets — Off/Minimum/Moderate/Maximum"
TRAFFIC_DENSITY_FULL = "True random — 0–100%"
TRAFFIC_DENSITY_MODES = (
    TRAFFIC_DENSITY_RETAIL,
    TRAFFIC_DENSITY_PRESETS,
    TRAFFIC_DENSITY_FULL,
)
TRAFFIC_DENSITY_PRESET_VALUES = (0, 33, 67, 100)

TRAFFIC_CAR_NAMES = frozenset({
    "PARCELVAN", "PICKUP", "4DR_SEDAN", "BUS", "SUV", "MINIVAN",
    "HATCHBACK", "HATCHBACK02", "TAXI", "4DR_SEDAN02", "AMBULANCE",
    "TAXI02", "PANELVAN", "COUPE", "FIRETRUCK",
})


@dataclass(frozen=True)
class ChampionshipRandomizerOptions:
    seed: str
    randomize_event_types: bool = True
    randomize_tracks: bool = True
    randomize_laps: bool = True
    randomize_eligibility: bool = True
    randomize_opponents: bool = True
    update_visible_text: bool = True
    update_internal_labels: bool = True
    # Backward compatibility for v0.12.22/23 callers.
    shuffle_rewards: bool = False
    reward_shuffle_mode: str = REWARD_SHUFFLE_OFF
    completion_mode: str = COMPLETION_MODE_PROGRESSIVE
    ai_mode: str = AI_MODE_HARD
    randomizer_mode: str = RANDOMIZER_MODE_CURATED
    include_nfs_editions: bool = False
    include_traffic_cars: bool = False
    traffic_density_mode: str = TRAFFIC_DENSITY_RETAIL


@dataclass(frozen=True)
class RandomizedEventPlan:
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
class ChampionshipRandomizerPlan:
    seed: str
    seed_value: int
    options: ChampionshipRandomizerOptions
    events: Tuple[RandomizedEventPlan, ...]
    opponent_difficulty_overrides: Tuple[Tuple[int, int], ...]
    eligibility_entry_overrides: Tuple[Tuple[int, int, int], ...]
    opponent_preset_overrides: Tuple[Tuple[int, int, int, int], ...]
    warnings: Tuple[str, ...]
    reward_audit: RewardAudit


@dataclass(frozen=True)
class ChampionshipRandomizerApplyResult:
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
    text = str(seed).strip() or "NFSHP2-HARDCORE"
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")


def _fit_cp1252(text: str, max_bytes: int, *, ellipsis: str = "...") -> str:
    text = " ".join(str(text).split())
    if len(text.encode("cp1252", "replace")) <= max_bytes:
        return text
    reserve = len(ellipsis.encode("cp1252"))
    if max_bytes <= reserve:
        return ellipsis[:max_bytes]
    words = text.split()
    while words:
        candidate = " ".join(words).rstrip(" ,;:-") + ellipsis
        if len(candidate.encode("cp1252", "replace")) <= max_bytes:
            return candidate
        words.pop()
    return ellipsis


def _short_track_name(name: str) -> str:
    families = (
        (("Mediterranean Paradise", "Mediterranean Dawn"), "Mediterranean"),
        (("Coastal Parklands", "Coastal Overcast"), "Coastal"),
        (("National Forest", "National Overcast"), "National Forest"),
        (("Island Outskirts", "Island Sunset"), "Island"),
        (("Palm City Island", "Palm City Sunset"), "Palm City"),
        (("Autumn Crossing", "Autumn Sunset"), "Autumn"),
        (("Rocky Canyons", "Rocky Overcast"), "Rocky"),
        (("Wine Country", "Wine Sunset"), "Wine Country"),
        (("Calypso Coast", "Calypso Sunrise"), "Calypso Coast"),
        (("Fall Winds", "Fall Sunset"), "Fall Winds"),
        (("Alpine Trail", "Alpine Sunset"), "Alpine"),
        (("Wild Water", "Wild Overcast"), "Wild Water"),
        (("Outback", "Outback Overcast"), "Outback"),
        (("Tropical Sunset",), "Tropical"),
    )
    for names, short in families:
        if name in names:
            return short
    return name.replace(" Overcast", "").replace(" Sunset", "").replace(" Sunrise", "")


def _event_type_suffix(event_type: int) -> str:
    return {
        0: "Race",
        1: "Time Trial",
        2: "Lap Knockout",
        3: "Knockout",
        4: "Tournament",
    }.get(event_type, "Challenge")


def _progression_numbers(description: str, event_number: int) -> Tuple[int, ...]:
    found: set[int] = set()
    for sentence in re.split(r"[.!?@]+", description or ""):
        lower = sentence.lower()
        if not any(word in lower for word in ("unlock", "advance", "continue", "crowned", "champion")):
            continue
        for raw in re.findall(r"\b\d+\b", sentence):
            value = int(raw)
            if event_number < value <= 30:
                found.add(value)
    return tuple(sorted(found))


def _progression_text(description: str, event_number: int) -> str:
    numbers = _progression_numbers(description, event_number)
    if numbers:
        label = "Event" if len(numbers) == 1 else "Events"
        joined = ", ".join(str(value) for value in numbers[:-1])
        if len(numbers) > 1:
            joined = f"{joined} and {numbers[-1]}" if joined else str(numbers[-1])
        else:
            joined = str(numbers[0])
        return f"Complete it to unlock {label} {joined}."
    if event_number == 30:
        return "Win to become World Champion."
    return "Original Championship progression remains unchanged."


def _event_intro(event_type: int, track_name: str, laps: Sequence[int], opponent_count: int, race_count: int) -> str:
    lap = laps[0] if laps else 1
    if event_type == 1:
        return f"Set the target time at {track_name}; the original time target is unchanged."
    if event_type == 2:
        return f"Survive a {lap}-lap knockout at {track_name} against {opponent_count} opponents."
    if event_type == 3:
        if race_count > 1:
            return f"Win a {race_count}-round knockout starting at {track_name}."
        return f"Win a {lap}-lap knockout race at {track_name}."
    if event_type == 4:
        return f"Race a {race_count}-round tournament starting at {track_name}."
    return f"Race {lap} lap{'s' if lap != 1 else ''} at {track_name} against {opponent_count} opponents."


def _fit_description(intro: str, progression: str, reward_text: str, max_bytes: int) -> str:
    """Fit critical progression/reward text before optional race flavor."""
    progression = _fit_cp1252(progression, max_bytes)
    reward_text = _fit_cp1252(reward_text, max_bytes)
    critical = f"{progression}@ @{reward_text}"
    if len(critical.encode("cp1252", "replace")) >= max_bytes:
        return _fit_cp1252(critical, max_bytes)
    remaining = max_bytes - len(("@ @" + critical).encode("cp1252", "replace"))
    if remaining < 8:
        return critical
    intro = _fit_cp1252(intro, remaining)
    return _fit_cp1252(f"{intro}@ @{critical}", max_bytes)


def _compatible_event_types(event) -> Tuple[int, ...]:
    if event.opponent_count == 0:
        return (1,)
    if event.race_count > 1:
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


def _class_ranges(data: ChampionshipData) -> Dict[int, List[Tuple[int, int]]]:
    ranges: Dict[int, List[Tuple[int, int]]] = {tier: [] for tier in range(1, 6)}
    seen: Dict[int, set[Tuple[int, int]]] = {tier: set() for tier in range(1, 6)}
    for event in data.events:
        if not 1 <= event.number <= 30 or not event.eligibility_indices:
            continue
        key = (event.eligibility_indices[0], event.eligibility_count)
        if key not in seen[event.class_tier]:
            ranges[event.class_tier].append(key)
            seen[event.class_tier].add(key)
    return ranges


def _class_car_pools(data: ChampionshipData) -> Dict[int, set[int]]:
    pools: Dict[int, set[int]] = {tier: set() for tier in range(1, 6)}
    for event in data.events:
        if not 1 <= event.number <= 30:
            continue
        for index in event.eligibility_indices:
            pools[event.class_tier].add(data.eligibility_entries[index].car_index)
        for index in event.opponent_indices:
            pools[event.class_tier].add(data.opponents[index].car_id)
    return pools



def _is_nfs_edition_name(name: str) -> bool:
    text = str(name or "").upper()
    return text.endswith("HP") and len(text) > 2


def _is_traffic_name(name: str) -> bool:
    return str(name or "").upper() in TRAFFIC_CAR_NAMES


def _partition_ranges(total: int, groups: int = 5) -> Dict[int, Tuple[int, int]]:
    """Split a fixed table into stable contiguous tier ranges."""
    if total < groups:
        raise ValueError(f"Cannot split {total} records across {groups} car tiers.")
    base, extra = divmod(total, groups)
    result: Dict[int, Tuple[int, int]] = {}
    cursor = 0
    for tier in range(1, groups + 1):
        size = base + (1 if tier <= extra else 0)
        result[tier] = (cursor, size)
        cursor += size
    return result


def _random_values_with_required(
    rng: random.Random,
    pool: Sequence[int],
    count: int,
    required_groups: Sequence[Sequence[int]] = (),
) -> List[int]:
    if not pool:
        raise ValueError("The selected randomizer car pool is empty.")
    values: List[int] = []
    for group in required_groups:
        candidates = [value for value in group if value in pool]
        if candidates and len(values) < count:
            values.append(rng.choice(candidates))
    while len(values) < count:
        values.append(rng.choice(list(pool)))
    rng.shuffle(values)
    return values


def _randomizer_car_pools(
    data: ChampionshipData,
    options: ChampionshipRandomizerOptions,
) -> Tuple[Dict[int, List[int]], List[int], List[int], List[int]]:
    """Return tier pools, unrestricted pool, NFS Edition IDs, and traffic IDs.

    Retail racers come from the clean Championship's proven class pools. NFS
    Edition records inherit every tier used by their base car. Traffic vehicles
    are deliberately assigned to Class 2 because the current traffic records
    use Corvette-like performance data and the clean Corvette is a Class 2 car.
    """
    clean = _class_car_pools(data)
    tier_pools: Dict[int, set[int]] = {tier: set(values) for tier, values in clean.items()}
    name_to_index = {name.upper(): index for index, name in data.cars.items()}
    standard = sorted(set().union(*tier_pools.values()))
    nfs_ids: List[int] = []
    traffic_ids: List[int] = []

    if options.include_nfs_editions:
        for index, name in sorted(data.cars.items()):
            upper = name.upper()
            if not _is_nfs_edition_name(upper):
                continue
            base_index = name_to_index.get(upper[:-2])
            if base_index is None:
                continue
            inherited = False
            for tier, clean_pool in clean.items():
                if base_index in clean_pool:
                    tier_pools[tier].add(index)
                    inherited = True
            if inherited:
                nfs_ids.append(index)

    if options.include_traffic_cars:
        for index, name in sorted(data.cars.items()):
            if _is_traffic_name(name):
                traffic_ids.append(index)
                tier_pools[2].add(index)

    normalized = {tier: sorted(values) for tier, values in tier_pools.items()}
    unrestricted = sorted(set(standard).union(nfs_ids, traffic_ids))
    if not unrestricted:
        raise ValueError("No usable Championship cars were found in GLOBALB.")
    return normalized, unrestricted, sorted(nfs_ids), sorted(traffic_ids)


def _build_custom_car_tables(
    data: ChampionshipData,
    options: ChampionshipRandomizerOptions,
    rng: random.Random,
) -> Tuple[
    Dict[int, int],
    Dict[int, Tuple[int, int, int]],
    Dict[int, Tuple[int, int]],
    Dict[int, Tuple[int, int]],
    List[int],
    List[int],
]:
    """Build deterministic fixed-table car replacements for a full campaign.

    The whole randomizer owns all 30 events at once, so it can safely repurpose
    the existing 25 eligibility records and 132 opponent presets instead of
    consuming the limited Phase 3 expansion padding. No table sizes change.
    """
    tier_pools, unrestricted, nfs_ids, traffic_ids = _randomizer_car_pools(data, options)
    unrestricted_mode = options.randomizer_mode in {
        RANDOMIZER_MODE_FAIR_CHAOS, RANDOMIZER_MODE_DONT_HOLD_BACK
    }

    eligibility_map: Dict[int, int] = {}
    eligibility_ranges = _partition_ranges(len(data.eligibility_entries))
    if unrestricted_mode:
        required = []
        if nfs_ids:
            required.append(nfs_ids)
        if traffic_ids:
            required.append(traffic_ids)
        values = _random_values_with_required(rng, unrestricted, len(data.eligibility_entries), required)
        eligibility_map = {index: value for index, value in enumerate(values)}
    else:
        for tier, (start, size) in eligibility_ranges.items():
            required = []
            tier_nfs = [value for value in nfs_ids if value in tier_pools[tier]]
            tier_traffic = [value for value in traffic_ids if value in tier_pools[tier]]
            if tier_nfs:
                required.append(tier_nfs)
            if tier_traffic:
                required.append(tier_traffic)
            values = _random_values_with_required(rng, tier_pools[tier], size, required)
            for slot, value in enumerate(values):
                eligibility_map[start + slot] = value

    opponent_ranges = _partition_ranges(len(data.opponents))
    opponent_map: Dict[int, Tuple[int, int, int]] = {}
    if unrestricted_mode:
        required = []
        if options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS:
            # Every car that may appear in a player eligibility range must have
            # at least one matching opponent preset. This makes the per-event
            # fairness guarantee possible without growing the fixed table.
            if options.randomize_eligibility and eligibility_map:
                fair_required = sorted(set(eligibility_map.values()))
            else:
                fair_required = sorted({item.car_index for item in data.eligibility_entries})
            required.extend(([value] for value in fair_required))
        if nfs_ids:
            required.append(nfs_ids)
        if traffic_ids:
            required.append(traffic_ids)
        values = _random_values_with_required(rng, unrestricted, len(data.opponents), required)
        for item, car_id in zip(data.opponents, values):
            skin = 255 if car_id in traffic_ids else (item.skin_id if item.skin_id in range(1, 9) or item.skin_id == 255 else 255)
            opponent_map[item.index] = (car_id, skin, item.difficulty)
    else:
        for tier, (start, size) in opponent_ranges.items():
            required = []
            tier_nfs = [value for value in nfs_ids if value in tier_pools[tier]]
            tier_traffic = [value for value in traffic_ids if value in tier_pools[tier]]
            if tier_nfs:
                required.append(tier_nfs)
            if tier_traffic:
                required.append(tier_traffic)
            values = _random_values_with_required(rng, tier_pools[tier], size, required)
            for relative, car_id in enumerate(values):
                item = data.opponents[start + relative]
                skin = 255 if car_id in traffic_ids else (item.skin_id if item.skin_id in range(1, 9) or item.skin_id == 255 else 255)
                opponent_map[item.index] = (car_id, skin, item.difficulty)

    return eligibility_map, opponent_map, eligibility_ranges, opponent_ranges, nfs_ids, traffic_ids


def _opponent_candidates(data: ChampionshipData, car_pool: set[int], ai_mode: str) -> List[int]:
    candidates = [item.index for item in data.opponents if item.car_id in car_pool]
    if ai_mode == AI_MODE_HARD and candidates:
        highest = max(data.opponents[index].difficulty for index in candidates)
        threshold = max(6, highest - 1)
        hard = [index for index in candidates if data.opponents[index].difficulty >= threshold]
        if hard:
            return hard
    return candidates


def _effective_reward_shuffle_mode(options: ChampionshipRandomizerOptions) -> str:
    mode = str(getattr(options, "reward_shuffle_mode", REWARD_SHUFFLE_OFF) or REWARD_SHUFFLE_OFF)
    if mode == REWARD_SHUFFLE_OFF and getattr(options, "shuffle_rewards", False):
        return REWARD_SHUFFLE_FULL
    if mode not in REWARD_SHUFFLE_MODES:
        raise ValueError(f"Unsupported reward shuffle mode: {mode}")
    return mode


def generate_championship_randomizer_plan(
    data: ChampionshipData,
    language_data: FrontendLanguageData,
    options: ChampionshipRandomizerOptions,
) -> ChampionshipRandomizerPlan:
    """Generate a deterministic staged campaign without modifying files."""
    seed_value = _seed_value(options.seed)
    rng = random.Random(seed_value)
    car_rng = random.Random(seed_value ^ 0x4341525F4348414F)
    if options.randomizer_mode not in RANDOMIZER_MODES:
        raise ValueError(f"Unsupported randomizer mode: {options.randomizer_mode}")
    if options.traffic_density_mode not in TRAFFIC_DENSITY_MODES:
        raise ValueError(f"Unsupported civilian traffic mode: {options.traffic_density_mode}")
    # Reward shuffling has its own deterministic stream so enabling/disabling it
    # does not unexpectedly change tracks, laps, eligibility, or opponents for
    # the same seed.
    reward_rng = random.Random(seed_value ^ 0x5245574152445F32)
    all_tracks = sorted(data.tracks)
    circuit_tracks = [code for code in all_tracks if code not in POINT_TO_POINT_TRACK_CODES]
    if not circuit_tracks:
        circuit_tracks = all_tracks
    class_ranges = _class_ranges(data)
    class_cars = _class_car_pools(data)
    # v0.12.26: car randomization must rewrite the underlying fixed tables in
    # every mode. Earlier curated builds only shuffled event start/count and
    # opponent-preset references. Those changes were valid structurally but
    # could leave the same player-car set (especially Event 1's complete Class 5
    # pool), and game testing showed that reference-only opponent changes were
    # not a reliable way to force visible roster changes. Rebuilding the car-ID
    # fields makes the requested modification explicit and independently
    # verifiable in the saved FRONTB.
    use_custom_eligibility = options.randomize_eligibility
    use_custom_opponents = options.randomize_opponents
    eligibility_car_map: Dict[int, int] = {}
    opponent_preset_map: Dict[int, Tuple[int, int, int]] = {}
    eligibility_tier_ranges: Dict[int, Tuple[int, int]] = {}
    opponent_tier_ranges: Dict[int, Tuple[int, int]] = {}
    nfs_car_ids: List[int] = []
    traffic_car_ids: List[int] = []
    if use_custom_eligibility or use_custom_opponents:
        (
            eligibility_car_map,
            opponent_preset_map,
            eligibility_tier_ranges,
            opponent_tier_ranges,
            nfs_car_ids,
            traffic_car_ids,
        ) = _build_custom_car_tables(data, options, car_rng)

    # Race configurations can be shared by multiple retail events. Assign each
    # unique config once so a seed can never request conflicting writes.
    config_assignments: Dict[int, Tuple[int, int, int]] = {}

    reward_mode = _effective_reward_shuffle_mode(options)
    reward_by_event, reward_audit = build_reward_assignment(data, reward_mode, reward_rng)

    plans: List[RandomizedEventPlan] = []
    difficulty_overrides: Dict[int, int] = {}
    warnings: List[str] = [
        "Class tiers, event numbers, localization IDs, reward-slot counts, time-trial targets, and the original event-unlock graph are preserved.",
        "AI difficulty 9 is the highest value used by the clean campaign; values 10+ are intentionally not generated.",
        "The clean Championship proves lap counts through 10. The decoded four-bit field supports 1 through 15.",
        reward_audit.summary,
    ]
    if options.randomize_eligibility:
        warnings.append(
            "Eligible-car randomization rewrites all 25 underlying eligibility table car IDs, then assigns each event a generated range. It is not reference-only."
        )
    if options.randomize_opponents:
        warnings.append(
            "Opponent randomization rewrites all 132 underlying opponent preset car IDs, then assigns generated preset references. It is not reference-only."
        )
    if options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS:
        warnings.append(
            "Fair Chaos disables class matching, but every generated opponent car is drawn from that event's player-selectable car list."
        )
    elif options.randomizer_mode == RANDOMIZER_MODE_DONT_HOLD_BACK:
        warnings.append(
            "Don't Hold Back disables class-aware car matching for eligibility and opponents. Structural event/track compatibility checks remain enabled to avoid known invalid combinations."
        )
    if options.traffic_density_mode != TRAFFIC_DENSITY_RETAIL:
        warnings.append(
            "Civilian on-track traffic density is randomized through the confirmed packed race-config field (bits 18–24). Custom Race presets are Off 0%, Minimum 33%, Moderate 67%, and Maximum 100%."
        )
    if options.include_nfs_editions:
        warnings.append(
            "NFS Edition car IDs are enabled for player eligibility and opponents. When opponents are randomized, the required NFS Edition opponent compatibility patch is installed automatically during apply."
        )
    if options.include_traffic_cars:
        warnings.append(
            "Traffic car IDs are enabled for player eligibility and opponents. The required playable-traffic GLOBALB/SLUS, large-vehicle camera, and BUS handling patches are installed automatically during apply; traffic cars are treated as Class 2 in Curated mode."
        )

    for event in sorted(data.events, key=lambda item: item.number):
        if not 1 <= event.number <= 30:
            continue
        original_description = language_data.text(event.description_string_id, "")
        compatible = _compatible_event_types(event)
        new_type = rng.choice(compatible) if options.randomize_event_types else event.event_type_code
        old_tracks = tuple(data.race_configuration(index).track_code for index in event.race_config_indices)
        old_laps = tuple(data.race_configuration(index).lap_count for index in event.race_config_indices)
        old_traffic = tuple(
            data.race_configuration(index).traffic_density_percent for index in event.race_config_indices
        )
        new_tracks: List[int] = []
        new_laps: List[int] = []
        new_traffic: List[int] = []
        for config_index, old_track, old_lap, old_density in zip(
            event.race_config_indices, old_tracks, old_laps, old_traffic
        ):
            if config_index in config_assignments:
                track_code, lap_count, traffic_density = config_assignments[config_index]
            else:
                pool = circuit_tracks if new_type in {1, 2} else all_tracks
                track_code = rng.choice(pool) if options.randomize_tracks else old_track
                if not options.randomize_laps:
                    lap_count = old_lap
                elif new_type == 1:
                    # The time target remains unchanged; this value is the clean
                    # number of attempts/laps available to set it.
                    lap_count = old_lap
                elif new_type == 2:
                    lap_count = max(1, min(15, event.opponent_count))
                elif track_code in POINT_TO_POINT_TRACK_CODES:
                    lap_count = 1
                else:
                    low, high = _progressive_lap_range(event.number)
                    lap_count = rng.randint(low, high)
                if options.traffic_density_mode == TRAFFIC_DENSITY_PRESETS:
                    traffic_density = rng.choice(TRAFFIC_DENSITY_PRESET_VALUES)
                elif options.traffic_density_mode == TRAFFIC_DENSITY_FULL:
                    traffic_density = rng.randint(0, 100)
                else:
                    traffic_density = old_density
                config_assignments[config_index] = (track_code, lap_count, traffic_density)
            new_tracks.append(track_code)
            new_laps.append(lap_count)
            new_traffic.append(traffic_density)

        rule = event.completion_rule
        if not rule:
            raise ValueError(f"Event {event.number} has no decoded completion rule.")
        if new_type == 1:
            new_completion_type, new_completion_value = 2, rule.value
        else:
            new_completion_type = 1
            if options.completion_mode == COMPLETION_MODE_HARDCORE:
                new_completion_value = 1
            elif event.number <= 8:
                new_completion_value = rng.choice((1, 2, 2, 3))
            elif event.number <= 18:
                new_completion_value = rng.choice((1, 1, 2))
            else:
                new_completion_value = 1

        ranges = class_ranges.get(event.class_tier) or []
        if use_custom_eligibility:
            if options.randomizer_mode in {RANDOMIZER_MODE_FAIR_CHAOS, RANDOMIZER_MODE_DONT_HOLD_BACK}:
                segment_start, segment_size = 0, len(data.eligibility_entries)
                maximum = min(7, segment_size)
                eligibility_count = car_rng.randint(1, maximum)
            else:
                segment_start, segment_size = eligibility_tier_ranges[event.class_tier]
                maximum = min(7, segment_size)
                minimum = min(3, maximum) if event.number <= 5 else 1
                eligibility_count = car_rng.randint(minimum, maximum)
            eligibility_start = car_rng.randint(segment_start, segment_start + segment_size - eligibility_count)
            eligible_car_indices = tuple(
                eligibility_car_map[index]
                for index in range(eligibility_start, eligibility_start + eligibility_count)
            )
        elif options.randomize_eligibility and ranges:
            # Keep the opening events approachable and varied instead of
            # randomly collapsing Event 1 to a one-car invitational.
            candidates = [item for item in ranges if item[1] >= 3] if event.number <= 5 else list(ranges)
            eligibility_start, eligibility_count = rng.choice(candidates or ranges)
            eligible_car_indices = tuple(
                data.eligibility_entries[index].car_index
                for index in range(eligibility_start, eligibility_start + eligibility_count)
            )
        else:
            eligibility_start = event.eligibility_indices[0] if event.eligibility_indices else 0
            eligibility_count = event.eligibility_count
            eligible_car_indices = tuple(
                data.eligibility_entries[index].car_index for index in event.eligibility_indices
            )

        if use_custom_opponents and event.opponent_count:
            if options.randomizer_mode == RANDOMIZER_MODE_DONT_HOLD_BACK:
                candidate_indices = list(range(len(data.opponents)))
            elif options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS:
                eligible_set = set(eligible_car_indices)
                candidate_indices = [
                    index for index in range(len(data.opponents))
                    if opponent_preset_map[index][0] in eligible_set
                ]
                if not candidate_indices:
                    raise ValueError(
                        f"Fair Chaos could not find an opponent preset matching Event {event.number:02d}'s eligible cars."
                    )
            else:
                start, size = opponent_tier_ranges[event.class_tier]
                candidate_indices = list(range(start, start + size))
            if options.ai_mode == AI_MODE_HARD:
                hard = [index for index in candidate_indices if opponent_preset_map[index][2] >= 7]
                if hard:
                    candidate_indices = hard
            opponent_indices = tuple(car_rng.choice(candidate_indices) for _ in range(event.opponent_count))
            if options.ai_mode == AI_MODE_MAXIMUM:
                for index in opponent_indices:
                    difficulty_overrides[index] = 9
            opponent_car_indices = tuple(opponent_preset_map[index][0] for index in opponent_indices)
        elif options.randomize_opponents and event.opponent_count:
            candidates = _opponent_candidates(data, class_cars.get(event.class_tier, set()), options.ai_mode)
            if not candidates:
                candidates = list(event.opponent_indices)
            opponent_indices = tuple(rng.choice(candidates) for _ in range(event.opponent_count))
            if options.ai_mode == AI_MODE_MAXIMUM:
                for index in opponent_indices:
                    difficulty_overrides[index] = 9
            opponent_car_indices = tuple(data.opponents[index].car_id for index in opponent_indices)
        else:
            opponent_indices = tuple(event.opponent_indices)
            if options.ai_mode == AI_MODE_MAXIMUM:
                for index in opponent_indices:
                    difficulty_overrides[index] = 9
            opponent_car_indices = tuple(data.opponents[index].car_id for index in opponent_indices)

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

        title_entry = language_data.entry(event.title_string_id)
        desc_entry = language_data.entry(event.description_string_id)
        track_name = data.track_name(new_tracks[0]) if new_tracks else "Unknown Course"
        title_candidate = f"{_short_track_name(track_name)} {_event_type_suffix(new_type)}"
        title = _fit_cp1252(title_candidate, title_entry.max_encoded_bytes)
        intro = _event_intro(new_type, track_name, new_laps, event.opponent_count, event.race_count)
        description = _fit_description(
            intro,
            _progression_text(original_description, event.number),
            reward_unlock_sentence(data, reward_type, reward_object, reward_variant, reward_condition),
            desc_entry.max_encoded_bytes,
        )
        internal = _fit_cp1252(
            f"Rnd E{event.number:02d} {_event_type_suffix(new_type)} {_short_track_name(track_name)}",
            EVENT_INTERNAL_NAME_SIZE - 1,
            ellipsis="",
        )

        plans.append(RandomizedEventPlan(
            event_number=event.number,
            class_tier=event.class_tier,
            old_type=event.event_type_code,
            new_type=new_type,
            race_config_indices=tuple(event.race_config_indices),
            old_tracks=old_tracks,
            new_tracks=tuple(new_tracks),
            old_laps=old_laps,
            new_laps=tuple(new_laps),
            old_traffic_density_percents=old_traffic,
            new_traffic_density_percents=tuple(new_traffic),
            old_completion_type=rule.condition_type,
            old_completion_value=rule.value,
            new_completion_type=new_completion_type,
            new_completion_value=new_completion_value,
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

    return ChampionshipRandomizerPlan(
        seed=options.seed.strip() or "NFSHP2-HARDCORE",
        seed_value=seed_value,
        options=options,
        events=tuple(plans),
        opponent_difficulty_overrides=tuple(sorted(difficulty_overrides.items())),
        eligibility_entry_overrides=tuple(
            (index, data.eligibility_entries[index].variant_or_wildcard, car_id)
            for index, car_id in sorted(eligibility_car_map.items())
        ) if use_custom_eligibility else (),
        opponent_preset_overrides=tuple(
            (index, car_id, skin_id, difficulty)
            for index, (car_id, skin_id, difficulty) in sorted(opponent_preset_map.items())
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


def apply_championship_randomizer_plan(
    pair: FrontbPair,
    language_path: Path,
    plan: ChampionshipRandomizerPlan,
    *,
    expected_frontb_sha256: str = "",
    expected_language_sha256: str = "",
    globalb_path: Optional[Path] = None,
    compatibility_patch_info: Optional[dict] = None,
) -> ChampionshipRandomizerApplyResult:
    """Apply a generated plan with one FRONTB and one language save."""
    if not pair.lzc_path or not pair.lzc_path.is_file() or not pair.bun_path or not pair.bun_path.is_file():
        raise FileNotFoundError("Champ Randomizer requires synchronized FRONTB.LZC and FRONTB.BUN files.")
    language_path = Path(language_path)
    if not language_path.is_file():
        raise FileNotFoundError("Champ Randomizer requires ZZDATA\\LANGUAGES\\FE_ENGLISH.BIN.")

    lzc_raw = pair.lzc_path.read_bytes()
    bun_raw = pair.bun_path.read_bytes()
    decoded = decompress_lzc_bytes(lzc_raw)
    if decoded != bun_raw:
        raise ValueError("FRONTB.BUN does not match the decompressed FRONTB.LZC.")
    old_frontb_sha = sha256_bytes(decoded)
    if expected_frontb_sha256 and expected_frontb_sha256 != old_frontb_sha:
        raise ValueError("FRONTB changed after the randomizer preview was generated. Generate a new preview.")

    language_raw = language_path.read_bytes()
    old_language_sha = sha256_bytes(language_raw)
    if expected_language_sha256 and expected_language_sha256 != old_language_sha:
        raise ValueError("FE_ENGLISH.BIN changed after the randomizer preview was generated. Generate a new preview.")

    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else None
    cars = parse_globalb_car_catalog(globalb_path)
    parsed = parse_championship_bytes(decoded, tracks=tracks, cars=cars)
    reward_mode = _effective_reward_shuffle_mode(plan.options)
    if reward_mode != REWARD_SHUFFLE_OFF:
        current_payloads = sorted(
            (parsed.reward_rules[event.reward_indices[0]].reward_type,
             parsed.reward_rules[event.reward_indices[0]].object_id,
             parsed.reward_rules[event.reward_indices[0]].variant)
            for event in parsed.events if 1 <= event.number <= 30 and len(event.reward_indices) == 1
        )
        planned_payloads = sorted(
            (item.reward_type, item.reward_object_id, item.reward_variant)
            for item in plan.events if item.reward_index is not None
        )
        if current_payloads != planned_payloads:
            raise ValueError("Generated reward plan does not preserve the exact retail reward payload multiset.")
    patched = bytearray(decoded)
    frontb_changes: List[dict] = []
    intended: Dict[int, int] = {}

    def write(offset: int, new: bytes, field: str) -> None:
        old = bytes(patched[offset:offset + len(new)])
        if old == new:
            return
        for relative, value in enumerate(new):
            absolute = offset + relative
            previous = intended.get(absolute)
            if previous is not None and previous != value:
                raise ValueError(f"Randomizer plan has conflicting writes at FRONTB offset 0x{absolute:08X}.")
            intended[absolute] = value
        patched[offset:offset + len(new)] = new
        frontb_changes.append({"field": field, "offset": offset, "old": old.hex(), "new": new.hex()})

    for entry_index, variant, car_index in plan.eligibility_entry_overrides:
        if not 0 <= entry_index < len(parsed.eligibility_entries):
            raise ValueError(f"Eligibility override index {entry_index} is outside the fixed table.")
        entry = parsed.eligibility_entries[entry_index]
        write(
            entry.decoded_offset,
            struct.pack("<HH", variant, car_index),
            f"Eligibility table {entry_index} car {cars.get(car_index, car_index)}",
        )

    for preset_index, car_id, skin_id, difficulty in plan.opponent_preset_overrides:
        if not 0 <= preset_index < len(parsed.opponents):
            raise ValueError(f"Opponent preset override index {preset_index} is outside the fixed table.")
        opponent = parsed.opponents[preset_index]
        write(
            opponent.decoded_offset,
            bytes((car_id, skin_id)),
            f"Opponent preset {preset_index} car/skin",
        )

    for item in plan.events:
        event = parsed.event(item.event_number)
        write(event.record_offset + EVENT_TYPE_OFFSET, bytes((item.new_type,)), f"Event {item.event_number:02d} type")
        if plan.options.update_internal_labels:
            offset = event.record_offset + EVENT_INTERNAL_NAME_OFFSET
            original = bytes(patched[offset:offset + EVENT_INTERNAL_NAME_SIZE])
            write(offset, _encode_internal_name(item.internal_name, original), f"Event {item.event_number:02d} internal label")

        for slot, (config_index, track_code, lap_count, traffic_density) in enumerate(
            zip(
                item.race_config_indices,
                item.new_tracks,
                item.new_laps,
                item.new_traffic_density_percents,
            ), 1
        ):
            config = parsed.race_configuration(config_index)
            write(config.decoded_offset, bytes((track_code,)), f"Event {item.event_number:02d} race {slot} track")
            flags, parameter = encode_race_lap_count(config.setup_flags, config.parameter, lap_count)
            final_flags, final_parameter, final_target = encode_race_traffic_density(
                flags, parameter, config.target_value, traffic_density
            )
            write(
                config.decoded_offset + 1,
                bytes((final_flags,)),
                f"Race config {config_index} lap/traffic flags",
            )
            write(
                config.decoded_offset + 2,
                bytes((final_parameter,)),
                f"Race config {config_index} lap/traffic parameter",
            )
            write(
                config.decoded_offset + 3,
                bytes((final_target,)),
                f"Race config {config_index} traffic target flags",
            )

        rule = event.completion_rule
        if not rule:
            raise ValueError(f"Event {event.number} has no completion rule.")
        write(rule.decoded_offset, struct.pack("<H", item.new_completion_type), f"Event {event.number:02d} completion type")
        write(rule.decoded_offset + 4, struct.pack("<I", item.new_completion_value), f"Event {event.number:02d} completion value")

        write(event.record_offset + EVENT_ELIGIBILITY_COUNT_OFFSET, bytes((item.eligibility_count,)), f"Event {event.number:02d} eligibility count")
        write(event.record_offset + EVENT_ELIGIBILITY_INDEX_OFFSET, struct.pack("<H", item.eligibility_start), f"Event {event.number:02d} eligibility start")

        if len(item.opponent_indices) > EVENT_OPPONENT_MAX_SLOTS:
            raise ValueError(f"Event {event.number} opponent count exceeds the fixed record capacity.")
        write(event.record_offset + EVENT_OPPONENT_COUNT_OFFSET, bytes((len(item.opponent_indices),)), f"Event {event.number:02d} opponent count")
        for slot in range(EVENT_OPPONENT_MAX_SLOTS):
            index = item.opponent_indices[slot] if slot < len(item.opponent_indices) else 0
            write(
                event.record_offset + EVENT_OPPONENT_INDEX_OFFSET + slot * 2,
                struct.pack("<H", index),
                f"Event {event.number:02d} opponent slot {slot + 1}",
            )

        if _effective_reward_shuffle_mode(plan.options) != REWARD_SHUFFLE_OFF and item.reward_index is not None:
            reward = parsed.reward_rules[item.reward_index]
            write(reward.decoded_offset, bytes((item.reward_type or 0,)), f"Event {event.number:02d} reward type")
            write(reward.decoded_offset + 1, bytes((item.reward_object_id or 0,)), f"Event {event.number:02d} reward object")
            write(reward.decoded_offset + 2, bytes((item.reward_variant or 0,)), f"Event {event.number:02d} reward variant")

    for opponent_index, difficulty in plan.opponent_difficulty_overrides:
        opponent = parsed.opponents[opponent_index]
        write(opponent.decoded_offset + 2, bytes((difficulty,)), f"Opponent preset {opponent_index} AI difficulty")

    new_decoded = bytes(patched)
    verified = parse_championship_bytes(new_decoded, tracks=tracks, cars=cars)
    if len([event for event in verified.events if 1 <= event.number <= 30]) != 30:
        raise RuntimeError("Randomized FRONTB no longer contains all 30 retail Championship events.")
    for item in plan.events:
        verified_event = verified.event(item.event_number)
        actual_eligible = tuple(
            verified.eligibility_entries[index].car_index for index in verified_event.eligibility_indices
        )
        actual_opponents = tuple(
            verified.opponents[index].car_id for index in verified_event.opponent_indices
        )
        if actual_eligible != item.eligible_car_indices:
            raise RuntimeError(
                f"Event {item.event_number:02d} eligibility verification failed: "
                f"expected {item.eligible_car_indices}, got {actual_eligible}."
            )
        if actual_opponents != item.opponent_car_indices:
            raise RuntimeError(
                f"Event {item.event_number:02d} opponent verification failed: "
                f"expected {item.opponent_car_indices}, got {actual_opponents}."
            )
        actual_traffic = tuple(
            verified.race_configuration(index).traffic_density_percent
            for index in verified_event.race_config_indices
        )
        if actual_traffic != item.new_traffic_density_percents:
            raise RuntimeError(
                f"Event {item.event_number:02d} civilian traffic verification failed: "
                f"expected {item.new_traffic_density_percents}, got {actual_traffic}."
            )
        if (
            plan.options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS
            and plan.options.randomize_opponents
            and not set(actual_opponents).issubset(set(actual_eligible))
        ):
            raise RuntimeError(
                f"Event {item.event_number:02d} Fair Chaos verification failed: opponent cars are not a subset of player-selectable cars."
            )
    if reward_mode != REWARD_SHUFFLE_OFF:
        verified_audit = audit_championship_rewards(verified)
        if not verified_audit.valid:
            raise RuntimeError("Post-edit reward audit failed: " + "; ".join(verified_audit.issues))
        verified_payloads = sorted(
            (verified.reward_rules[event.reward_indices[0]].reward_type,
             verified.reward_rules[event.reward_indices[0]].object_id,
             verified.reward_rules[event.reward_indices[0]].variant)
            for event in verified.events if 1 <= event.number <= 30 and len(event.reward_indices) == 1
        )
        if verified_payloads != current_payloads:
            raise RuntimeError("Post-edit reward payload multiset differs from the pre-edit campaign.")
    new_lzc = build_lzc_bytes(
        new_decoded,
        template=lzc_raw,
        preserve_template_size=True,
        max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN,
    )
    if len(new_lzc) != len(lzc_raw) or decompress_lzc_bytes(new_lzc) != new_decoded:
        raise RuntimeError("Randomized FRONTB failed same-size EA-COMP verification.")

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
        backup = _ensure_original_backup(path, _editor_backup_path(path))
        frontb_backups.append(str(backup))
    language_backup = language_path.with_suffix(language_path.suffix + ".bak")
    if not language_backup.exists():
        shutil.copy2(language_path, language_backup)

    try:
        _atomic_write(pair.lzc_path, new_lzc)
        _atomic_write(pair.bun_path, new_decoded)
        _atomic_write(language_path, new_language)
        if decompress_lzc_bytes(pair.lzc_path.read_bytes()) != pair.bun_path.read_bytes():
            raise RuntimeError("Post-save FRONTB LZC/BUN synchronization verification failed.")
        if pair.bun_path.read_bytes() != new_decoded or language_path.read_bytes() != new_language:
            raise RuntimeError("Post-save campaign file verification failed.")
    except Exception:
        _atomic_write(pair.lzc_path, lzc_raw)
        _atomic_write(pair.bun_path, bun_raw)
        _atomic_write(language_path, language_raw)
        raise

    manifest = pair.lzc_path.with_name("FRONTB_CHAMPIONSHIP_RANDOMIZER.json")
    payload = {
        "format_version": 3,
        "created_at": datetime.now().isoformat(timespec="seconds"),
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
        "car_pool_mode": plan.options.randomizer_mode,
        "include_nfs_editions": plan.options.include_nfs_editions,
        "include_traffic_cars": plan.options.include_traffic_cars,
        "eligibility_table_override_count": len(plan.eligibility_entry_overrides),
        "eligibility_table_changed_entry_count": sum(
            1 for index, _variant, car_id in plan.eligibility_entry_overrides
            if parsed.eligibility_entries[index].car_index != car_id
        ),
        "opponent_preset_override_count": len(plan.opponent_preset_overrides),
        "opponent_preset_changed_entry_count": sum(
            1 for index, car_id, skin_id, _difficulty in plan.opponent_preset_overrides
            if parsed.opponents[index].car_id != car_id or parsed.opponents[index].skin_id != skin_id
        ),
        "reward_shuffle_mode": reward_mode,
        "reward_audit": asdict(plan.reward_audit),
        "events": [asdict(item) for item in plan.events],
        "frontb_changes": frontb_changes,
        "required_compatibility_patches": compatibility_patch_info or {
            "policy": "not-required",
            "groups": [],
        },
    }
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return ChampionshipRandomizerApplyResult(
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
