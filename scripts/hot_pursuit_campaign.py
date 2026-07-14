#!/usr/bin/env python3
"""Hot Pursuit event-tree editing and seeded randomization.

The retail PS2 ``FRONTB`` bundle stores two adjacent campaign containers with
one shared binary schema: ``Championship`` and ``Hot Pursuit``.  Championship
was decoded first, but the Hot Pursuit sibling contains its own 32-event tree,
56 race configurations, completion/progression rules, rewards, eligibility
ranges, and opponent presets.

This module retains the original guarded phase-one editor and provides the
Hot Pursuit-specific completion helpers used by the Championship-parity
workbench. The full seeded randomizer lives in ``hot_pursuit_randomizer.py`` and
handles every completion/progression row and validated reward slot separately.

The manual single-event editor remains conservative: it edits confirmed
fixed-size event/race fields and same-count eligibility/opponent entries. The
staged batch editor changes only the primary completion row and explicitly
preserves additional Hot Pursuit progression rows.
"""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import struct
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from championship_race_editor import (
    BUILTIN_TRACKS,
    CHAMPIONSHIP_LZC_MAX_CHAIN,
    EVENT_CLASS_OFFSET,
    EVENT_INTERNAL_NAME_OFFSET,
    EVENT_INTERNAL_NAME_SIZE,
    EVENT_TYPE_NAMES,
    EVENT_TYPE_OFFSET,
    EligibilityEntry,
    FrontbPair,
    OpponentEntry,
    RaceConfiguration,
    TrackDefinition,
    ChampionshipData,
    ChampionshipEventEditRequest,
    ChampionshipEventEditResult,
    ChampionshipFieldChange,
    _editor_backup_path,
    _encode_internal_name,
    _ensure_original_backup,
    _pair_decoded_bytes,
    decode_race_lap_count,
    encode_race_lap_count,
    decode_race_traffic_density,
    encode_race_traffic_density,
    parse_globalb_car_catalog,
    parse_globalb_track_catalog,
    parse_hot_pursuit_bytes,
    sha256_bytes,
)
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


@dataclass(frozen=True)
class HotPursuitRandomizerOptions:
    seed: str
    randomize_tracks: bool = True
    randomize_laps_or_attempts: bool = False
    randomize_traffic_density: bool = True
    randomize_eligibility: bool = True
    randomize_opponents: bool = True
    randomize_ai_difficulty: bool = True


@dataclass(frozen=True)
class HotPursuitRandomizerResult:
    seed: str
    event_count: int
    race_config_change_count: int
    eligibility_change_count: int
    opponent_change_count: int
    total_byte_change_count: int
    bun_path: str
    lzc_path: str
    backup_paths: Tuple[str, ...]
    manifest_path: str
    old_decoded_sha256: str
    new_decoded_sha256: str
    old_lzc_sha256: str
    new_lzc_sha256: str
    warnings: Tuple[str, ...]


def _seed_value(seed: str) -> int:
    text = str(seed).strip() or "NFSHP2-HOT-PURSUIT"
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")


def completion_rules_for_event(data: ChampionshipData, event_number: int):
    """Return every completion/progression row for an event in table order."""
    return tuple(rule for rule in data.completion_rules if rule.event_number == int(event_number))


def race_configuration_consumers(data: ChampionshipData) -> Dict[int, Tuple[Tuple[int, int], ...]]:
    consumers: Dict[int, List[Tuple[int, int]]] = {
        index: [] for index in range(len(data.race_configurations))
    }
    for event in data.events:
        for slot, index in enumerate(event.race_config_indices, 1):
            consumers.setdefault(index, []).append((event.number, slot))
    return {index: tuple(values) for index, values in consumers.items()}


def eligibility_entry_consumers(data: ChampionshipData) -> Dict[int, Tuple[int, ...]]:
    consumers: Dict[int, List[int]] = {
        index: [] for index in range(len(data.eligibility_entries))
    }
    for event in data.events:
        for index in event.eligibility_indices:
            consumers.setdefault(index, []).append(event.number)
    return {index: tuple(sorted(set(values))) for index, values in consumers.items()}


def opponent_entry_consumers(data: ChampionshipData) -> Dict[int, Tuple[Tuple[int, int], ...]]:
    consumers: Dict[int, List[Tuple[int, int]]] = {
        index: [] for index in range(len(data.opponents))
    }
    for event in data.events:
        for slot, index in enumerate(event.opponent_indices, 1):
            consumers.setdefault(index, []).append((event.number, slot))
    return {index: tuple(values) for index, values in consumers.items()}


def _load_pair_and_data(
    pair: FrontbPair,
    *,
    globalb_path: Optional[Path] = None,
) -> Tuple[bytes, bytes, bytes, ChampionshipData]:
    if not pair.lzc_path or not pair.lzc_path.is_file():
        raise FileNotFoundError("Hot Pursuit editing requires FRONTB.LZC as the authoritative source.")
    if not pair.bun_path or not pair.bun_path.is_file():
        raise FileNotFoundError("Hot Pursuit editing requires sibling FRONTB.BUN for synchronization.")
    lzc_raw = pair.lzc_path.read_bytes()
    bun_raw = pair.bun_path.read_bytes()
    decoded = decompress_lzc_bytes(lzc_raw)
    if decoded != bun_raw:
        raise ValueError(
            "FRONTB.BUN does not match the decompressed FRONTB.LZC. Restore or synchronize the pair before editing."
        )
    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    cars = parse_globalb_car_catalog(globalb_path)
    data = parse_hot_pursuit_bytes(
        decoded,
        source_path=str(pair.lzc_path),
        compressed=True,
        tracks=tracks,
        cars=cars,
    )
    return decoded, bun_raw, lzc_raw, data


def _write_verified_frontb_pair(
    pair: FrontbPair,
    *,
    decoded_old: bytes,
    lzc_old: bytes,
    decoded_new: bytes,
    manifest_name: str,
    manifest_payload: Mapping[str, object],
) -> Tuple[bytes, Tuple[str, ...], Path]:
    """Compress, verify, back up, and atomically replace a FRONTB pair."""
    new_lzc = build_lzc_bytes(
        decoded_new,
        template=lzc_old,
        preserve_template_size=True,
        max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN,
    )
    if len(new_lzc) != len(lzc_old):
        raise ValueError(
            f"Recompressed FRONTB.LZC is {len(new_lzc):,} bytes, not the original {len(lzc_old):,}; no files were written."
        )
    if decompress_lzc_bytes(new_lzc) != decoded_new:
        raise RuntimeError("EA-COMP verification failed; no files were written.")
    # Reparse the exact candidate through the Hot Pursuit parser before touching disk.
    parse_hot_pursuit_bytes(decoded_new)

    assert pair.bun_path is not None and pair.lzc_path is not None
    backups = (
        str(_ensure_original_backup(pair.bun_path, _editor_backup_path(pair.bun_path))),
        str(_ensure_original_backup(pair.lzc_path, _editor_backup_path(pair.lzc_path))),
    )
    bun_tmp = Path(str(pair.bun_path) + ".hot_pursuit.tmp")
    lzc_tmp = Path(str(pair.lzc_path) + ".hot_pursuit.tmp")
    try:
        bun_tmp.write_bytes(decoded_new)
        lzc_tmp.write_bytes(new_lzc)
        if bun_tmp.read_bytes() != decoded_new:
            raise IOError("Temporary FRONTB.BUN verification failed.")
        if decompress_lzc_bytes(lzc_tmp.read_bytes()) != decoded_new:
            raise IOError("Temporary FRONTB.LZC verification failed.")
        bun_tmp.replace(pair.bun_path)
        lzc_tmp.replace(pair.lzc_path)
    finally:
        for path in (bun_tmp, lzc_tmp):
            if path.exists():
                path.unlink()

    manifest_path = pair.bun_path.with_name(manifest_name)
    payload = dict(manifest_payload)
    payload.setdefault("generated_at", datetime.now().isoformat(timespec="seconds"))
    payload.setdefault("campaign", "Hot Pursuit")
    payload.setdefault("old_decoded_sha256", sha256_bytes(decoded_old))
    payload.setdefault("new_decoded_sha256", sha256_bytes(decoded_new))
    payload.setdefault("old_lzc_sha256", sha256_bytes(lzc_old))
    payload.setdefault("new_lzc_sha256", sha256_bytes(new_lzc))
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return new_lzc, backups, manifest_path


def apply_hot_pursuit_event_edit(
    pair: FrontbPair,
    request: ChampionshipEventEditRequest,
    *,
    globalb_path: Optional[Path] = None,
    allow_shared_race_config_write: bool = False,
) -> ChampionshipEventEditResult:
    """Apply confirmed fixed-size Hot Pursuit event changes.

    Completion and reward fields are intentionally rejected for now because the
    Hot Pursuit table can contain multiple completion rows for one event.
    """
    if any(
        value is not None
        for value in (
            request.completion_condition_type,
            request.completion_value,
            request.reward_type,
            request.reward_object_id,
            request.reward_variant,
            request.reward_condition_value,
            request.eligibility_start_index,
            request.eligibility_count,
            request.eligibility_custom_car_indices,
            request.opponent_entry_indices,
            request.opponent_custom_car_indices,
            request.opponent_custom_skin_ids,
            request.opponent_custom_difficulties,
        )
    ):
        raise ValueError(
            "This first Hot Pursuit editor supports fixed event/race fields and same-count table edits only. "
            "Completion, rewards, table redirects, and table growth remain read-only."
        )

    decoded, bun_raw, lzc_raw, data = _load_pair_and_data(pair, globalb_path=globalb_path)
    old_sha = sha256_bytes(decoded)
    if request.expected_decoded_sha256 and request.expected_decoded_sha256 != old_sha:
        raise ValueError(
            "FRONTB changed after the Hot Pursuit event was loaded. Reload before saving."
        )
    event = data.event(int(request.event_number))
    race_consumers = race_configuration_consumers(data)
    shared_race_events = sorted({
        other_event
        for config_index in event.race_config_indices
        for other_event, _slot in race_consumers.get(config_index, ())
        if other_event != event.number
    })
    race_edit_requested = any(
        value is not None
        for value in (request.track_codes, request.lap_counts, request.traffic_density_percents)
    )
    if race_edit_requested and shared_race_events and not allow_shared_race_config_write:
        raise ValueError(
            "This event shares one or more race configurations with Hot Pursuit event(s) "
            + ", ".join(map(str, shared_race_events))
            + ". Enable the shared race-config confirmation before saving."
        )
    patched = bytearray(decoded)
    changes: List[ChampionshipFieldChange] = []
    allowed_offsets: set[int] = set()

    def write_bytes(field: str, offset: int, new: bytes, confidence: str = "confirmed shared campaign field") -> None:
        old = bytes(patched[offset:offset + len(new)])
        if old == new:
            return
        patched[offset:offset + len(new)] = new
        allowed_offsets.update(range(offset, offset + len(new)))
        changes.append(
            ChampionshipFieldChange(
                field=field,
                decoded_offset=offset,
                old_value=old.hex(" ").upper(),
                new_value=new.hex(" ").upper(),
                confidence=confidence,
            )
        )

    if request.internal_name is not None:
        offset = event.record_offset + EVENT_INTERNAL_NAME_OFFSET
        original = bytes(patched[offset:offset + EVENT_INTERNAL_NAME_SIZE])
        write_bytes("Internal developer label", offset, _encode_internal_name(request.internal_name, original))

    if request.event_type_code is not None:
        code = int(request.event_type_code)
        if code not in EVENT_TYPE_NAMES:
            raise ValueError(f"Unsupported event type code {code}.")
        write_bytes("Event type", event.record_offset + EVENT_TYPE_OFFSET, bytes([code]), "confirmed in retail Hot Pursuit")

    if request.class_tier is not None:
        tier = int(request.class_tier)
        if tier not in {1, 2, 3, 4, 5}:
            raise ValueError("Class tier must be 1, 2, 3, 4, or 5.")
        write_bytes("Class tier", event.record_offset + EVENT_CLASS_OFFSET, bytes([tier]))

    if request.track_codes is not None:
        values = tuple(int(value) for value in request.track_codes)
        if len(values) != event.race_count:
            raise ValueError(f"Event {event.number} has {event.race_count} race slot(s), not {len(values)}.")
        for slot, (config_index, code) in enumerate(zip(event.race_config_indices, values), 1):
            if not 0 <= code <= 0xFF:
                raise ValueError(f"Race slot {slot} track code must fit in one byte.")
            config = data.race_configuration(config_index)
            write_bytes(f"Race slot {slot} track", config.decoded_offset, bytes([code]))

    if request.lap_counts is not None:
        values = tuple(int(value) for value in request.lap_counts)
        if len(values) != event.race_count:
            raise ValueError(f"Event {event.number} has {event.race_count} race slot(s), not {len(values)}.")
        for slot, (config_index, value) in enumerate(zip(event.race_config_indices, values), 1):
            config = data.race_configuration(config_index)
            flags, parameter = encode_race_lap_count(
                patched[config.decoded_offset + 1],
                patched[config.decoded_offset + 2],
                value,
            )
            write_bytes(f"Race slot {slot} laps/attempts flags", config.decoded_offset + 1, bytes([flags]))
            write_bytes(f"Race slot {slot} laps/attempts parameter", config.decoded_offset + 2, bytes([parameter]))

    if request.traffic_density_percents is not None:
        values = tuple(int(value) for value in request.traffic_density_percents)
        if len(values) != event.race_count:
            raise ValueError(f"Event {event.number} has {event.race_count} race slot(s), not {len(values)}.")
        for slot, (config_index, value) in enumerate(zip(event.race_config_indices, values), 1):
            config = data.race_configuration(config_index)
            flags, parameter, target = encode_race_traffic_density(
                patched[config.decoded_offset + 1],
                patched[config.decoded_offset + 2],
                patched[config.decoded_offset + 3],
                value,
            )
            write_bytes(f"Race slot {slot} traffic flags", config.decoded_offset + 1, bytes([flags]))
            write_bytes(f"Race slot {slot} traffic parameter", config.decoded_offset + 2, bytes([parameter]))
            write_bytes(f"Race slot {slot} traffic target", config.decoded_offset + 3, bytes([target]))

    if request.eligibility_car_indices is not None:
        values = tuple(int(value) for value in request.eligibility_car_indices)
        if len(values) != event.eligibility_count:
            raise ValueError(
                f"Event {event.number} has {event.eligibility_count} eligibility entries, not {len(values)}."
            )
        consumers = eligibility_entry_consumers(data)
        shared = sorted({other for index in event.eligibility_indices for other in consumers[index] if other != event.number})
        if shared and not request.allow_shared_eligibility_write:
            raise ValueError(
                "This event shares eligibility entries with Hot Pursuit event(s) "
                + ", ".join(map(str, shared))
                + ". Enable the shared-table confirmation before saving."
            )
        for slot, (index, car_index) in enumerate(zip(event.eligibility_indices, values), 1):
            if not 0 <= car_index <= 0xFFFF:
                raise ValueError(f"Eligibility slot {slot} car index must fit in 16 bits.")
            entry = data.eligibility_entries[index]
            write_bytes(
                f"Eligibility slot {slot} car index",
                entry.decoded_offset + 2,
                struct.pack("<H", car_index),
                "confirmed same-count eligibility entry" + ("; shared table entry" if len(consumers[index]) > 1 else ""),
            )

    opponent_fields = (
        request.opponent_car_indices,
        request.opponent_skin_ids,
        request.opponent_difficulties,
    )
    if any(value is not None for value in opponent_fields):
        if any(value is None for value in opponent_fields):
            raise ValueError("Opponent car, skin, and difficulty values must be supplied together.")
        cars = tuple(int(value) for value in request.opponent_car_indices or ())
        skins = tuple(int(value) for value in request.opponent_skin_ids or ())
        difficulties = tuple(int(value) for value in request.opponent_difficulties or ())
        if not (len(cars) == len(skins) == len(difficulties) == event.opponent_count):
            raise ValueError(f"Event {event.number} has {event.opponent_count} opponent slot(s).")
        consumers = opponent_entry_consumers(data)
        shared = sorted({other for index in event.opponent_indices for other, _slot in consumers[index] if other != event.number})
        if shared and not request.allow_shared_opponent_write:
            raise ValueError(
                "This event shares opponent entries with Hot Pursuit event(s) "
                + ", ".join(map(str, shared))
                + ". Enable the shared-table confirmation before saving."
            )
        for slot, (index, car, skin, difficulty) in enumerate(
            zip(event.opponent_indices, cars, skins, difficulties), 1
        ):
            if not 0 <= car <= 0xFF or not 0 <= skin <= 0xFF:
                raise ValueError(f"Opponent slot {slot} car and skin values must fit in one byte.")
            if not 0 <= difficulty <= 9:
                raise ValueError(f"Opponent slot {slot} difficulty must be between 0 and 9.")
            entry = data.opponents[index]
            write_bytes(
                f"Opponent slot {slot}",
                entry.decoded_offset,
                bytes([car, skin, difficulty, entry.reserved]),
                "confirmed same-count opponent entry" + ("; shared table entry" if len(consumers[index]) > 1 else ""),
            )

    candidate = bytes(patched)
    if not changes:
        raise ValueError("No Hot Pursuit fields changed.")
    unexpected = [index for index, (old, new) in enumerate(zip(decoded, candidate)) if old != new and index not in allowed_offsets]
    if unexpected:
        raise RuntimeError(f"Hot Pursuit editor changed an unexpected byte at 0x{unexpected[0]:08X}.")
    parse_hot_pursuit_bytes(candidate, tracks=data.tracks, cars=data.cars)

    manifest_name = f"FRONTB_HOT_PURSUIT_EVENT_{event.number:02d}_EDIT.json"
    payload = {
        "event_number": event.number,
        "internal_name": event.internal_name,
        "note": request.note or "Structured Hot Pursuit event edit",
        "changes": [asdict(change) for change in changes],
        "completion_rules_preserved": [asdict(rule) for rule in completion_rules_for_event(data, event.number)],
        "reward_records_preserved": list(event.reward_indices),
    }
    new_lzc, backups, manifest_path = _write_verified_frontb_pair(
        pair,
        decoded_old=decoded,
        lzc_old=lzc_raw,
        decoded_new=candidate,
        manifest_name=manifest_name,
        manifest_payload=payload,
    )
    return ChampionshipEventEditResult(
        event_number=event.number,
        bun_path=str(pair.bun_path or ""),
        lzc_path=str(pair.lzc_path or ""),
        backup_paths=backups,
        manifest_path=str(manifest_path),
        changes=tuple(changes),
        old_decoded_sha256=sha256_bytes(decoded),
        new_decoded_sha256=sha256_bytes(candidate),
        old_bun_sha256=sha256_bytes(bun_raw),
        new_bun_sha256=sha256_bytes(candidate),
        old_lzc_sha256=sha256_bytes(lzc_raw),
        new_lzc_sha256=sha256_bytes(new_lzc),
    )


def _group_indices_by_signature(
    indices: Iterable[int],
    signature_for_index,
) -> Dict[Tuple[int, ...], List[int]]:
    groups: Dict[Tuple[int, ...], List[int]] = {}
    for index in indices:
        signature = tuple(signature_for_index(index))
        groups.setdefault(signature, []).append(index)
    return groups


def apply_hot_pursuit_randomizer(
    pair: FrontbPair,
    options: HotPursuitRandomizerOptions,
    *,
    globalb_path: Optional[Path] = None,
) -> HotPursuitRandomizerResult:
    """Randomize only existing Hot Pursuit records and table entries.

    Shared race configs and table rows are randomized once, not independently
    per event.  Values are shuffled within consumer-class/type signatures so the
    first version never invents an unobserved car/skin tuple or an event-type
    track pairing.
    """
    decoded, _bun_raw, lzc_raw, data = _load_pair_and_data(pair, globalb_path=globalb_path)
    rng = random.Random(_seed_value(options.seed))
    patched = bytearray(decoded)
    warnings: List[str] = []
    race_changes = 0
    eligibility_changes = 0
    opponent_changes = 0

    race_consumers = race_configuration_consumers(data)
    event_by_number = {event.number: event for event in data.events}

    def race_signature(index: int) -> Tuple[int, ...]:
        return tuple(sorted({event_by_number[number].event_type_code for number, _slot in race_consumers[index]}))

    race_groups = _group_indices_by_signature(range(len(data.race_configurations)), race_signature)
    for signature, indices in sorted(race_groups.items()):
        if len(signature) > 1:
            warnings.append(
                f"Race-config group {indices} is shared by event types {signature}; shuffled only within that shared signature."
            )
        track_values = [data.race_configurations[index].track_code for index in indices]
        lap_values = [data.race_configurations[index].lap_count for index in indices]
        traffic_values = [data.race_configurations[index].traffic_density_percent for index in indices]
        if options.randomize_tracks and len(track_values) > 1:
            rng.shuffle(track_values)
        if options.randomize_laps_or_attempts and len(lap_values) > 1:
            rng.shuffle(lap_values)
        if options.randomize_traffic_density and len(traffic_values) > 1:
            rng.shuffle(traffic_values)
        for position, index in enumerate(indices):
            config = data.race_configurations[index]
            before = bytes(patched[config.decoded_offset:config.decoded_offset + 4])
            track = track_values[position] if options.randomize_tracks else config.track_code
            lap = lap_values[position] if options.randomize_laps_or_attempts else config.lap_count
            traffic = traffic_values[position] if options.randomize_traffic_density else config.traffic_density_percent
            flags, parameter = encode_race_lap_count(config.setup_flags, config.parameter, lap)
            flags, parameter, target = encode_race_traffic_density(flags, parameter, config.target_value, traffic)
            after = bytes([track, flags, parameter, target])
            if before != after:
                patched[config.decoded_offset:config.decoded_offset + 4] = after
                race_changes += 1

    eligibility_consumers = eligibility_entry_consumers(data)
    if options.randomize_eligibility:
        def eligibility_signature(index: int) -> Tuple[int, ...]:
            return tuple(sorted({event_by_number[number].class_tier for number in eligibility_consumers[index]}))

        groups = _group_indices_by_signature(range(len(data.eligibility_entries)), eligibility_signature)
        for signature, indices in sorted(groups.items()):
            values = [data.eligibility_entries[index].car_index for index in indices]
            if len(values) > 1:
                rng.shuffle(values)
            for position, index in enumerate(indices):
                entry = data.eligibility_entries[index]
                offset = entry.decoded_offset + 2
                new = struct.pack("<H", values[position])
                if bytes(patched[offset:offset + 2]) != new:
                    patched[offset:offset + 2] = new
                    eligibility_changes += 1
            if len(signature) > 1:
                warnings.append(
                    f"Eligibility entries {indices} are shared across class tiers {signature}; values stayed inside that shared group."
                )

    opponent_consumers = opponent_entry_consumers(data)
    if options.randomize_opponents or options.randomize_ai_difficulty:
        def opponent_signature(index: int) -> Tuple[int, ...]:
            return tuple(sorted({event_by_number[number].class_tier for number, _slot in opponent_consumers[index]}))

        groups = _group_indices_by_signature(range(len(data.opponents)), opponent_signature)
        for signature, indices in sorted(groups.items()):
            tuples = [
                (data.opponents[index].car_id, data.opponents[index].skin_id, data.opponents[index].difficulty)
                for index in indices
            ]
            if options.randomize_opponents and len(tuples) > 1:
                rng.shuffle(tuples)
            for position, index in enumerate(indices):
                entry = data.opponents[index]
                car, skin, difficulty = tuples[position]
                if options.randomize_ai_difficulty:
                    # Use only the confirmed retail 0..9 range; bias toward harder
                    # values without forcing every entry to maximum.
                    difficulty = rng.choice((5, 6, 7, 8, 9))
                after = bytes([car, skin, difficulty, entry.reserved])
                if bytes(patched[entry.decoded_offset:entry.decoded_offset + 4]) != after:
                    patched[entry.decoded_offset:entry.decoded_offset + 4] = after
                    opponent_changes += 1
            if len(signature) > 1:
                warnings.append(
                    f"Opponent entries {indices} are shared across class tiers {signature}; tuples stayed inside that shared group."
                )

    candidate = bytes(patched)
    if candidate == decoded:
        raise ValueError("The selected Hot Pursuit randomizer options produced no changes.")
    parsed = parse_hot_pursuit_bytes(candidate, tracks=data.tracks, cars=data.cars)
    if len(parsed.events) != len(data.events):
        raise RuntimeError("Hot Pursuit event count changed during randomization.")
    if len(parsed.race_configurations) != len(data.race_configurations):
        raise RuntimeError("Hot Pursuit race-config count changed during randomization.")
    if len(parsed.eligibility_entries) != len(data.eligibility_entries):
        raise RuntimeError("Hot Pursuit eligibility table size changed during randomization.")
    if len(parsed.opponents) != len(data.opponents):
        raise RuntimeError("Hot Pursuit opponent table size changed during randomization.")

    byte_changes = sum(1 for old, new in zip(decoded, candidate) if old != new)
    payload = {
        "seed": options.seed,
        "seed_value": _seed_value(options.seed),
        "options": asdict(options),
        "event_count": len(data.events),
        "race_config_change_count": race_changes,
        "eligibility_change_count": eligibility_changes,
        "opponent_change_count": opponent_changes,
        "total_byte_change_count": byte_changes,
        "warnings": warnings,
        "preserved": [
            "event numbers and record count",
            "event types and class tiers",
            "race-config references and race counts",
            "completion/progression table",
            "reward table and event reward references",
            "eligibility/opponent table sizes and event ranges",
            "title and description localization IDs",
        ],
    }
    new_lzc, backups, manifest_path = _write_verified_frontb_pair(
        pair,
        decoded_old=decoded,
        lzc_old=lzc_raw,
        decoded_new=candidate,
        manifest_name="FRONTB_HOT_PURSUIT_RANDOMIZER.json",
        manifest_payload=payload,
    )
    return HotPursuitRandomizerResult(
        seed=options.seed,
        event_count=len(data.events),
        race_config_change_count=race_changes,
        eligibility_change_count=eligibility_changes,
        opponent_change_count=opponent_changes,
        total_byte_change_count=byte_changes,
        bun_path=str(pair.bun_path or ""),
        lzc_path=str(pair.lzc_path or ""),
        backup_paths=backups,
        manifest_path=str(manifest_path),
        old_decoded_sha256=sha256_bytes(decoded),
        new_decoded_sha256=sha256_bytes(candidate),
        old_lzc_sha256=sha256_bytes(lzc_raw),
        new_lzc_sha256=sha256_bytes(new_lzc),
        warnings=tuple(warnings),
    )


def build_hot_pursuit_hardcore_edits(
    data: ChampionshipData,
    *,
    time_reduction_ms: int = 10_000,
    baseline_data: Optional[ChampionshipData] = None,
):
    """Build primary-rule batch edits for all 32 Hot Pursuit events.

    Events with multiple completion/progression rows keep their additional rows
    untouched in the manual batch editor. The full randomizer understands and
    preserves every row separately.
    """
    from championship_race_editor import ChampionshipCompletionBatchEdit

    reduction = max(0, int(time_reduction_ms))
    baseline_by_number = {
        event.number: event for event in (baseline_data.events if baseline_data else data.events)
    }
    edits = []
    for event in sorted(data.events, key=lambda item: item.number):
        current = event.completion_rule
        baseline = baseline_by_number.get(event.number, event).completion_rule
        if not current or not baseline:
            continue
        if baseline.condition_type == 1:
            new_type, new_value = 1, 1
        elif baseline.condition_type == 2:
            new_type, new_value = 2, max(1_000, int(baseline.value) - reduction)
        else:
            continue
        if (new_type, new_value) != (current.condition_type, current.value):
            edits.append(ChampionshipCompletionBatchEdit(event.number, new_type, new_value))
    return tuple(edits)


def apply_hot_pursuit_completion_batch(
    pair: FrontbPair,
    edits,
    *,
    expected_decoded_sha256: str = "",
    globalb_path: Optional[Path] = None,
    note: str = "Staged Hot Pursuit primary completion-rule batch edit",
):
    """Apply primary completion-rule edits with one verified FRONTB save."""
    from championship_race_editor import (
        ChampionshipBatchEditResult,
        ChampionshipFieldChange,
    )

    requested = tuple(edits)
    if not requested:
        raise ValueError("No staged Hot Pursuit completion changes were supplied.")
    numbers = [int(item.event_number) for item in requested]
    if len(numbers) != len(set(numbers)):
        raise ValueError("A Hot Pursuit event can appear only once in a completion batch.")
    decoded, bun_raw, lzc_raw, data = _load_pair_and_data(pair, globalb_path=globalb_path)
    old_sha = sha256_bytes(decoded)
    if expected_decoded_sha256 and expected_decoded_sha256 != old_sha:
        raise ValueError("FRONTB changed after the Hot Pursuit batch editor loaded it. Reload first.")
    patched = bytearray(decoded)
    changes = []
    allowed = set()
    for item in requested:
        event = data.event(int(item.event_number))
        rule = event.completion_rule
        if not rule:
            raise ValueError(f"Hot Pursuit Event {event.number} has no primary completion rule.")
        condition_type = int(item.condition_type)
        value = int(item.value)
        if condition_type == 1 and not 1 <= value <= 8:
            raise ValueError(f"Event {event.number}: finish position must be 1 through 8.")
        if condition_type == 2 and not 1_000 <= value <= 86_399_999:
            raise ValueError(f"Event {event.number}: time target is outside the supported range.")
        if condition_type not in {1, 2}:
            raise ValueError(f"Event {event.number}: unsupported completion type {condition_type}.")
        for field, offset, new in (
            ("completion type", rule.decoded_offset, struct.pack("<H", condition_type)),
            ("completion value", rule.decoded_offset + 4, struct.pack("<I", value)),
        ):
            old = bytes(patched[offset:offset + len(new)])
            if old == new:
                continue
            patched[offset:offset + len(new)] = new
            allowed.update(range(offset, offset + len(new)))
            changes.append(ChampionshipFieldChange(
                field=f"Hot Pursuit Event {event.number:02d} primary {field}",
                decoded_offset=offset,
                old_value=old.hex(" ").upper(),
                new_value=new.hex(" ").upper(),
                confidence="confirmed primary completion row; additional rows preserved",
            ))
    if not changes:
        raise ValueError("The staged Hot Pursuit values already match FRONTB.")
    candidate = bytes(patched)
    diff = {index for index, (old, new) in enumerate(zip(decoded, candidate)) if old != new}
    if not diff.issubset(allowed):
        raise RuntimeError("Unexpected bytes changed during the Hot Pursuit batch edit.")
    parse_hot_pursuit_bytes(candidate, tracks=data.tracks, cars=data.cars)
    new_lzc, backups, manifest_path = _write_verified_frontb_pair(
        pair,
        decoded_old=decoded,
        lzc_old=lzc_raw,
        decoded_new=candidate,
        manifest_name="FRONTB_HOT_PURSUIT_BATCH_EDIT.json",
        manifest_payload={
            "event_numbers": sorted(numbers),
            "note": note,
            "changes": [asdict(change) for change in changes],
            "scope": "primary completion row only; additional Hot Pursuit progression rows preserved",
        },
    )
    return ChampionshipBatchEditResult(
        event_numbers=tuple(sorted(numbers)),
        bun_path=str(pair.bun_path or ""),
        lzc_path=str(pair.lzc_path or ""),
        backup_paths=backups,
        manifest_path=str(manifest_path),
        changes=tuple(changes),
        old_decoded_sha256=sha256_bytes(decoded),
        new_decoded_sha256=sha256_bytes(candidate),
        old_bun_sha256=sha256_bytes(bun_raw),
        new_bun_sha256=sha256_bytes(candidate),
        old_lzc_sha256=sha256_bytes(lzc_raw),
        new_lzc_sha256=sha256_bytes(new_lzc),
    )
