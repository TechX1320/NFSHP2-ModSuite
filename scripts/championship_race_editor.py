#!/usr/bin/env python3
"""Decoded Championship race records and guarded Event 1 track editing.

The clean PS2 ``FRONTB`` data contains a nested ``0x80034A00`` container named
``Championship``. Its child chunks separate race configurations, completion
rules, eligibility, rewards, event records, and opponent rosters. This module
parses those structures without relying on absolute file offsets and provides
guarded fixed-size editors for confirmed fields, including staged eligibility
and opponent roster changes.

The writer treats ``FRONTB.LZC`` as the authoritative editable source, regenerates
``FRONTB.BUN`` from the verified decompressed bytes, creates backups, verifies
EA-COMP round trips, and records a JSON manifest.  Confirmed structured fields
can be edited while unresolved progression and shared-table fields remain read-only research data.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


CHAMPIONSHIP_CONTAINER_ID = 0x80034A00
CHAMPIONSHIP_CONTAINER_NAME = "Championship"
HOT_PURSUIT_CONTAINER_NAME = "Hot Pursuit"
CONTAINER_NAME_CHUNK_ID = 0x00000001
RACE_CONFIG_CHUNK_ID = 0x00034A02
COMPLETION_RULE_CHUNK_ID = 0x00034A03
ELIGIBILITY_CHUNK_ID = 0x00034A01
# Backward-compatible name retained for older callers/tests.
PROGRESSION_LINK_CHUNK_ID = ELIGIBILITY_CHUNK_ID
REWARD_RULE_CHUNK_ID = 0x00034A04
EVENT_RECORD_CHUNK_ID = 0x00034A05
OPPONENT_CHUNK_ID = 0x00034A06
EVENT_RECORD_SIZE = 0xBC
EVENT_INTERNAL_NAME_OFFSET = 0x08
EVENT_INTERNAL_NAME_SIZE = 0x20
EVENT_NUMBER_OFFSET = 0x28
EVENT_TYPE_OFFSET = 0x29
EVENT_CLASS_OFFSET = 0x2A
EVENT_ELIGIBILITY_COUNT_OFFSET = 0x3B
EVENT_RACE_COUNT_OFFSET = 0x3C
EVENT_REWARD_COUNT_OFFSET = 0x3E
EVENT_OPPONENT_COUNT_OFFSET = 0x3F
EVENT_ELIGIBILITY_INDEX_OFFSET = 0x44
EVENT_RACE_INDEX_OFFSET = 0x6C
EVENT_OPPONENT_INDEX_OFFSET = 0x9C
EVENT_TITLE_ID_OFFSET = 0xB0
EVENT_DESCRIPTION_ID_OFFSET = 0xB4
EVENT_OPPONENT_MAX_SLOTS = (EVENT_TITLE_ID_OFFSET - EVENT_OPPONENT_INDEX_OFFSET) // 2
EVENT_ELIGIBILITY_MAX_SLOTS = 16
CHAMPIONSHIP_NAME_MIN_SIZE = 0x10

EVENT_TYPE_NAMES: Mapping[int, str] = {
    0: "Single Race",
    1: "Circuit Time Trial",
    2: "Lap Knockout",
    3: "Knockout Race",
    4: "Tournament",
    5: "Delivery / Point-to-Point (Hot Pursuit)",
    6: "Pursuit Challenge (Hot Pursuit)",
}

CHAMPIONSHIP_CONFIRMED_EVENT_TYPES = frozenset({0, 1, 2, 3, 4})
HOT_PURSUIT_ONLY_EVENT_TYPES = frozenset({5, 6})

# Four candidates preserve same-size FRONTB output on the clean bundle while
# avoiding the multi-minute worst case of deeper hash-chain searches.
CHAMPIONSHIP_LZC_MAX_CHAIN = 4

# Confirmed from the supplied clean GLOBALB track records.  Codes are stored as
# bytes in the Championship race-configuration table.  The display strings in
# GLOBALB contain one typo (Rocky Overcast says T25), so metadata code 0x1A is
# authoritative.
BUILTIN_TRACKS: Mapping[int, str] = {
    0x0B: "Coastal Parklands",
    0x0C: "National Forest",
    0x0D: "Scenic Drive",
    0x0E: "Coastal Overcast",
    0x0F: "National Overcast",
    0x10: "Scenic Overcast",
    0x15: "Wild Water",
    0x16: "Outback",
    0x17: "Rocky Canyons",
    0x18: "Wild Overcast",
    0x19: "Outback Overcast",
    0x1A: "Rocky Overcast",
    0x1F: "Wine Country",
    0x20: "Calypso Coast",
    0x21: "Mediterranean Paradise",
    0x22: "Wine Sunset",
    0x23: "Calypso Sunrise",
    0x24: "Mediterranean Dawn",
    0x29: "Fall Winds",
    0x2A: "Alpine Trail",
    0x2B: "Autumn Crossing",
    0x2C: "Fall Sunset",
    0x2D: "Alpine Sunset",
    0x2E: "Autumn Sunset",
    0x3D: "Island Outskirts",
    0x3E: "Palm City Island",
    0x3F: "Tropical Sunset",
    0x40: "Island Sunset",
    0x41: "Palm City Sunset",
    0x42: "Tropical Sunset (T66)",
}


@dataclass(frozen=True)
class ChunkLocation:
    chunk_id: int
    header_offset: int
    data_offset: int
    size: int

    @property
    def end_offset(self) -> int:
        return self.data_offset + self.size


@dataclass(frozen=True)
class TrackDefinition:
    code: int
    name: str
    source: str = "built-in clean GLOBALB catalog"

    @property
    def display(self) -> str:
        return f"0x{self.code:02X} — {self.name}"


@dataclass(frozen=True)
class RaceConfiguration:
    index: int
    decoded_offset: int
    track_code: int
    setup_flags: int
    parameter: int
    target_value: int

    @property
    def raw_hex(self) -> str:
        return f"{self.track_code:02X} {self.setup_flags:02X} {self.parameter:02X} {self.target_value:02X}"

    @property
    def packed_value(self) -> int:
        """Return the four-byte configuration as a little-endian 32-bit value."""
        return (
            int(self.track_code)
            | (int(self.setup_flags) << 8)
            | (int(self.parameter) << 16)
            | (int(self.target_value) << 24)
        )

    @property
    def traffic_density_percent(self) -> int:
        """Return the confirmed civilian-traffic density percentage (0..100).

        SLUS converts the runtime traffic-density float to an integer percent,
        masks it to seven bits, and stores it in packed race-config bits 18..24.
        The retail Championship uses 0, 40, 50, 75, 90, and 100 percent.
        """
        return decode_race_traffic_density(
            self.setup_flags, self.parameter, self.target_value
        )

    @property
    def lap_count(self) -> int:
        """Decode the confirmed four-bit Championship lap/attempt counter.

        The retail records split the value across the two high bits of
        ``setup_flags`` and the two low bits of ``parameter``::

            laps = (setup_flags >> 6) + 4 * (parameter & 0x03)

        Clean examples include one-, two-, three-, four-, five-, six-, and
        ten-lap events.  The remaining bits in both bytes control unrelated
        race setup data and must be preserved when editing.
        """
        return decode_race_lap_count(self.setup_flags, self.parameter)


def decode_race_lap_count(setup_flags: int, parameter: int) -> int:
    """Return the lap/attempt counter encoded by a race configuration."""
    return ((int(setup_flags) >> 6) & 0x03) | ((int(parameter) & 0x03) << 2)


def encode_race_lap_count(setup_flags: int, parameter: int, lap_count: int) -> Tuple[int, int]:
    """Encode a 1..15 lap count while preserving all unrelated flag bits."""
    value = int(lap_count)
    if not 1 <= value <= 15:
        raise ValueError(
            "Championship lap count must be between 1 and 15. The clean campaign proves values through 10; "
            "the decoded field is four bits wide."
        )
    new_flags = (int(setup_flags) & 0x3F) | ((value & 0x03) << 6)
    new_parameter = (int(parameter) & 0xFC) | ((value >> 2) & 0x03)
    return new_flags, new_parameter


def decode_race_traffic_density(setup_flags: int, parameter: int, target_value: int) -> int:
    """Decode civilian traffic density from packed race-config bits 18..24."""
    packed = (
        (int(setup_flags) & 0xFF) << 8
        | (int(parameter) & 0xFF) << 16
        | (int(target_value) & 0xFF) << 24
    )
    return (packed >> 18) & 0x7F


def encode_race_traffic_density(
    setup_flags: int, parameter: int, target_value: int, density_percent: int
) -> Tuple[int, int, int]:
    """Encode a 0..100 civilian-traffic percentage while preserving other bits.

    The engine masks this field to seven bits, but the public editor restricts
    it to a meaningful percentage range.  The write spans parameter bits 2..7
    and target byte bit 0; lap bits and the upper seven target bits are retained.
    """
    value = int(density_percent)
    if not 0 <= value <= 100:
        raise ValueError("Civilian traffic density must be between 0 and 100 percent.")
    packed = (
        (int(setup_flags) & 0xFF) << 8
        | (int(parameter) & 0xFF) << 16
        | (int(target_value) & 0xFF) << 24
    )
    packed = (packed & ~(0x7F << 18)) | ((value & 0x7F) << 18)
    return (packed >> 8) & 0xFF, (packed >> 16) & 0xFF, (packed >> 24) & 0xFF


@dataclass(frozen=True)
class CompletionRule:
    index: int
    decoded_offset: int
    condition_type: int
    event_number: int
    value: int

    @property
    def description(self) -> str:
        if self.condition_type == 1:
            if self.value == 1:
                return "Finish 1st / win"
            suffix = "nd" if self.value == 2 else "rd" if self.value == 3 else "th"
            return f"Finish {self.value}{suffix} or better"
        if self.condition_type == 2:
            minutes, remainder = divmod(self.value, 60_000)
            seconds = remainder / 1000.0
            return f"Beat {minutes}:{seconds:06.3f} ({self.value:,} ms)"
        return f"Condition {self.condition_type}, value {self.value}"


@dataclass(frozen=True)
class EligibilityEntry:
    """One eligible-car table entry from Championship chunk 0x00034A01."""

    index: int
    decoded_offset: int
    variant_or_wildcard: int
    car_index: int

    @property
    def raw_a(self) -> int:  # compatibility with v0.12.12 research UI/tests
        return self.variant_or_wildcard

    @property
    def raw_b(self) -> int:
        return self.car_index

    @property
    def raw_hex(self) -> str:
        return f"{self.variant_or_wildcard:04X} {self.car_index:04X}"


# Compatibility alias: v0.12.12 called this table progression links.
ProgressionLinkEntry = EligibilityEntry


@dataclass(frozen=True)
class RewardRule:
    index: int
    decoded_offset: int
    reward_type: int
    object_id: int
    variant: int
    reserved: int
    condition_value: int

    @property
    def raw_value(self) -> int:
        return self.reward_type | (self.object_id << 8) | (self.variant << 16) | (self.reserved << 24)

    @property
    def raw_hex(self) -> str:
        return f"{self.reward_type:02X} {self.object_id:02X} {self.variant:02X} {self.reserved:02X} {self.condition_value:08X}"

    @property
    def type_name(self) -> str:
        return {0: "Car", 1: "Track"}.get(self.reward_type, f"Unknown type {self.reward_type}")


@dataclass(frozen=True)
class OpponentEntry:
    index: int
    decoded_offset: int
    car_id: int
    skin_id: int
    difficulty: int
    reserved: int

    @property
    def raw_hex(self) -> str:
        return f"{self.car_id:02X} {self.skin_id:02X} {self.difficulty:02X} {self.reserved:02X}"


@dataclass(frozen=True)
class ChampionshipEventRecord:
    number: int
    internal_name: str
    event_type_code: int
    class_tier: int
    eligibility_count: int
    race_count: int
    reward_count: int
    opponent_count: int
    record_offset: int
    eligibility_indices: Tuple[int, ...]
    race_config_indices: Tuple[int, ...]
    reward_indices: Tuple[int, ...]
    opponent_indices: Tuple[int, ...]
    title_string_id: int
    description_string_id: int
    completion_rule: Optional[CompletionRule] = None

    @property
    def event_type_name(self) -> str:
        return EVENT_TYPE_NAMES.get(self.event_type_code, f"Unknown type {self.event_type_code}")


@dataclass
class ChampionshipData:
    source_path: str
    compressed: bool
    decoded_size: int
    container_offset: int
    container_size: int
    chunks: Dict[int, ChunkLocation]
    race_configurations: List[RaceConfiguration]
    completion_rules: List[CompletionRule]
    eligibility_entries: List[EligibilityEntry]
    reward_rules: List[RewardRule]
    events: List[ChampionshipEventRecord]
    opponents: List[OpponentEntry]
    campaign_name: str = CHAMPIONSHIP_CONTAINER_NAME
    tracks: Dict[int, TrackDefinition] = field(default_factory=dict)
    cars: Dict[int, str] = field(default_factory=dict)

    @property
    def progression_links(self) -> List[EligibilityEntry]:
        """Deprecated v0.12.12 name for the now-decoded eligibility table."""
        return self.eligibility_entries

    def event(self, number: int) -> ChampionshipEventRecord:
        for item in self.events:
            if item.number == number:
                return item
        raise KeyError(f"{self.campaign_name} Event {number} was not found.")

    def race_configuration(self, index: int) -> RaceConfiguration:
        if index < 0 or index >= len(self.race_configurations):
            raise IndexError(f"Race configuration index {index} is outside 0..{len(self.race_configurations) - 1}.")
        return self.race_configurations[index]

    def track_name(self, code: int) -> str:
        definition = self.tracks.get(code)
        return definition.name if definition else f"Unknown track code 0x{code:02X}"

    def car_name(self, index: int) -> str:
        return self.cars.get(index, f"Unknown/special car index {index}")

    def reward_description(self, reward: RewardRule) -> str:
        if reward.reward_type == 0:
            object_text = self.car_name(reward.object_id)
            kind = "Car"
        elif reward.reward_type == 1:
            object_text = self.track_name(reward.object_id)
            if reward.variant == 1:
                object_text += " II"
            kind = "Track"
        else:
            return f"Unknown reward type {reward.reward_type}: {reward.raw_hex}"
        if reward.condition_value <= 8:
            value = reward.condition_value
            suffix = "th" if 10 <= value % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
            requirement = "win" if value == 1 else f"finish {value}{suffix} or better"
        else:
            requirement = f"beat {format_milliseconds_value(reward.condition_value)}"
        return f"{kind}: {object_text} (variant {reward.variant}; {requirement})"


def eligibility_entry_consumers(data: ChampionshipData) -> Dict[int, Tuple[int, ...]]:
    """Map each eligibility table index to the events that reference it."""
    consumers: Dict[int, List[int]] = {index: [] for index in range(len(data.eligibility_entries))}
    for event in data.events:
        for index in event.eligibility_indices:
            consumers.setdefault(index, []).append(event.number)
    return {index: tuple(sorted(numbers)) for index, numbers in consumers.items()}


def eligibility_shared_events(data: ChampionshipData, event_number: int) -> Tuple[int, ...]:
    """Return other events that overlap the selected event's eligibility range."""
    event = data.event(event_number)
    selected = set(event.eligibility_indices)
    return tuple(sorted(
        other.number for other in data.events
        if other.number != event.number and selected.intersection(other.eligibility_indices)
    ))


def eligibility_range_catalog(data: ChampionshipData) -> Tuple[Tuple[int, int, Tuple[int, ...]], ...]:
    """Return unique existing ranges as ``(start, count, source events)``."""
    by_range: Dict[Tuple[int, int], List[int]] = {}
    for event in data.events:
        if not event.eligibility_indices:
            continue
        key = (event.eligibility_indices[0], event.eligibility_count)
        by_range.setdefault(key, []).append(event.number)
    return tuple(
        (start, count, tuple(sorted(events)))
        for (start, count), events in sorted(by_range.items())
    )


def opponent_entry_consumers(data: ChampionshipData) -> Dict[int, Tuple[Tuple[int, int], ...]]:
    """Map each opponent table index to ``(event_number, slot_number)`` references."""
    consumers: Dict[int, List[Tuple[int, int]]] = {index: [] for index in range(len(data.opponents))}
    for event in data.events:
        for slot, index in enumerate(event.opponent_indices, 1):
            consumers.setdefault(index, []).append((event.number, slot))
    return {index: tuple(references) for index, references in consumers.items()}


def opponent_shared_events(data: ChampionshipData, event_number: int) -> Tuple[int, ...]:
    """Return other events that reference any opponent entry used by the selected event."""
    selected = data.event(event_number)
    selected_indices = set(selected.opponent_indices)
    return tuple(sorted({
        other.number
        for other in data.events
        if other.number != selected.number and selected_indices.intersection(other.opponent_indices)
    }))


def opponent_entry_catalog(data: ChampionshipData) -> Tuple[OpponentEntry, ...]:
    """Return all fixed-size opponent presets in table order."""
    return tuple(data.opponents)


def championship_table_expansion_capacity(decoded: bytes) -> int:
    """Return how many additional aligned 4-byte table entries can be borrowed.

    The clean Championship name chunk is 0x40 bytes but only needs 13 bytes for
    ``Championship\0``.  Phase 3 conservatively keeps a 0x10-byte aligned name
    payload and may reassign only trailing zero padding.  The returned capacity
    is shared by eligibility and opponent table growth.
    """
    _root_offset, _root_size, chunks = find_championship_container(decoded)
    name = chunks.get(CONTAINER_NAME_CHUNK_ID)
    if not name:
        return 0
    payload = decoded[name.data_offset:name.end_offset]
    minimum = max(CHAMPIONSHIP_NAME_MIN_SIZE, ((len(b"Championship\0") + 3) // 4) * 4)
    if len(payload) <= minimum:
        return 0
    removable = len(payload) - minimum
    while removable >= 4 and any(payload[len(payload) - removable:len(payload) - removable + 4]):
        removable -= 4
    if removable <= 0 or any(payload[-removable:]):
        return 0
    return removable // 4


def _rebuild_championship_tables(
    decoded: bytes,
    *,
    append_eligibility: bytes = b"",
    append_opponents: bytes = b"",
) -> bytes:
    """Grow Championship tables by consuming only proven zero name padding.

    The root container and decoded FRONTB size remain unchanged. Eligibility
    growth keeps every later child offset stable. Opponent growth shifts the
    intervening child chunks earlier, then restores the original root end by
    extending the final opponent chunk. All internal campaign references are
    table indices rather than absolute file offsets, and the rebuilt container
    is reparsed before it can be saved.
    """
    if len(append_eligibility) % 4 or len(append_opponents) % 4:
        raise ValueError("Championship table additions must be aligned 4-byte records.")
    borrowed = len(append_eligibility) + len(append_opponents)
    if borrowed == 0:
        return decoded
    required_entries = borrowed // 4
    available_entries = championship_table_expansion_capacity(decoded)
    if required_entries > available_entries:
        raise ValueError(
            f"This FRONTB has room for {available_entries} more 4-byte Championship table entr"
            f"{'y' if available_entries == 1 else 'ies'}, but {required_entries} are required."
        )

    root_offset, root_size, chunks = find_championship_container(decoded)
    ordered = sorted(chunks.values(), key=lambda item: item.header_offset)
    name_chunk = chunks[CONTAINER_NAME_CHUNK_ID]
    name_payload = decoded[name_chunk.data_offset:name_chunk.end_offset]
    if any(name_payload[-borrowed:]):
        raise ValueError("The Championship name-chunk bytes selected for table growth are not zero padding.")
    new_name_payload = name_payload[:-borrowed]
    if len(new_name_payload) < CHAMPIONSHIP_NAME_MIN_SIZE or len(new_name_payload) % 4:
        raise ValueError("Championship name padding cannot be reduced below the aligned 0x10-byte safety floor.")

    child_bytes = bytearray()
    for chunk in ordered:
        payload = decoded[chunk.data_offset:chunk.end_offset]
        if chunk.chunk_id == CONTAINER_NAME_CHUNK_ID:
            payload = new_name_payload
        elif chunk.chunk_id == ELIGIBILITY_CHUNK_ID:
            payload = payload + append_eligibility
        elif chunk.chunk_id == OPPONENT_CHUNK_ID:
            payload = payload + append_opponents
        child_bytes += struct.pack("<II", chunk.chunk_id, len(payload))
        child_bytes += payload
    if len(child_bytes) != root_size:
        raise RuntimeError(
            f"Championship table rebuild changed root payload size from 0x{root_size:X} to 0x{len(child_bytes):X}."
        )
    rebuilt = bytearray(decoded)
    rebuilt[root_offset + 8:root_offset + 8 + root_size] = child_bytes
    result = bytes(rebuilt)
    # Full structural validation before returning the candidate bytes.
    parse_championship_bytes(result)
    return result


def _first_free_contiguous_range(total: int, used: set[int], count: int) -> Optional[int]:
    if count <= 0:
        return 0
    for start in range(0, total - count + 1):
        if all(index not in used for index in range(start, start + count)):
            return start
    return None


def _apply_variable_eligibility_list(
    decoded: bytes,
    *,
    event_number: int,
    car_indices: Sequence[int],
    tracks: Mapping[int, TrackDefinition],
    cars: Mapping[int, str],
    allow_reflow: bool,
) -> Tuple[bytes, dict]:
    parsed = parse_championship_bytes(decoded, tracks=tracks, cars=cars)
    event = parsed.event(event_number)
    requested = tuple(int(value) for value in car_indices)
    if not 1 <= len(requested) <= EVENT_ELIGIBILITY_MAX_SLOTS:
        raise ValueError(
            f"A Championship event must have between 1 and {EVENT_ELIGIBILITY_MAX_SLOTS} eligible cars."
        )
    known_cars = set(parsed.cars)
    for slot, car_index in enumerate(requested, 1):
        if not 0 <= car_index <= 0xFFFF:
            raise ValueError(f"Eligibility car for slot {slot} must fit in an unsigned 16-bit value.")
        if known_cars and car_index not in known_cars:
            raise ValueError(f"Eligibility car index {car_index} for slot {slot} is not present in GLOBALB.")

    desired = tuple((0xFFFF, car_index) for car_index in requested)
    current_entries = tuple(
        (parsed.eligibility_entries[index].variant_or_wildcard, parsed.eligibility_entries[index].car_index)
        for index in event.eligibility_indices
    )
    old_count = len(parsed.eligibility_entries)
    allocation = "existing identical range"

    start_index: Optional[int] = None
    for start in range(0, len(parsed.eligibility_entries) - len(desired) + 1):
        candidate = tuple(
            (parsed.eligibility_entries[index].variant_or_wildcard, parsed.eligibility_entries[index].car_index)
            for index in range(start, start + len(desired))
        )
        if candidate == desired:
            start_index = start
            break

    working = bytearray(decoded)
    if start_index is None:
        used_by_other_events = {
            index
            for other in parsed.events
            if other.number != event.number
            for index in other.eligibility_indices
        }
        start_index = _first_free_contiguous_range(len(parsed.eligibility_entries), used_by_other_events, len(desired))
        if start_index is not None:
            allocation = "reused unreferenced contiguous table range"
            for slot, (variant, car_index) in enumerate(desired):
                offset = parsed.eligibility_entries[start_index + slot].decoded_offset
                working[offset:offset + 4] = struct.pack("<HH", variant, car_index)
        else:
            if not allow_reflow:
                raise ValueError(
                    "This custom eligibility list needs new table entries. Enable the experimental fixed-size table reflow "
                    "after reviewing the warning."
                )
            append = b"".join(struct.pack("<HH", variant, car_index) for variant, car_index in desired)
            working = bytearray(_rebuild_championship_tables(bytes(working), append_eligibility=append))
            start_index = old_count
            allocation = f"appended {len(desired)} eligibility entries from Championship name padding"

    reparsed = parse_championship_bytes(bytes(working), tracks=tracks, cars=cars)
    target = reparsed.event(event_number)
    count_offset = target.record_offset + EVENT_ELIGIBILITY_COUNT_OFFSET
    start_offset = target.record_offset + EVENT_ELIGIBILITY_INDEX_OFFSET
    working[count_offset] = len(desired)
    working[start_offset:start_offset + 2] = struct.pack("<H", start_index)
    final = bytes(working)
    verified = parse_championship_bytes(final, tracks=tracks, cars=cars)
    final_event = verified.event(event_number)
    final_entries = tuple(
        (verified.eligibility_entries[index].variant_or_wildcard, verified.eligibility_entries[index].car_index)
        for index in final_event.eligibility_indices
    )
    if final_entries != desired:
        raise RuntimeError("Variable eligibility allocation failed post-write verification.")
    return final, {
        "kind": "eligibility",
        "old_values": current_entries,
        "new_values": desired,
        "old_table_count": old_count,
        "new_table_count": len(verified.eligibility_entries),
        "allocation": allocation,
    }


def _apply_variable_opponent_roster(
    decoded: bytes,
    *,
    event_number: int,
    car_indices: Sequence[int],
    skin_ids: Sequence[int],
    difficulties: Sequence[int],
    tracks: Mapping[int, TrackDefinition],
    cars: Mapping[int, str],
    allow_reflow: bool,
) -> Tuple[bytes, dict]:
    parsed = parse_championship_bytes(decoded, tracks=tracks, cars=cars)
    event = parsed.event(event_number)
    requested = tuple(zip(
        (int(value) for value in car_indices),
        (int(value) for value in skin_ids),
        (int(value) for value in difficulties),
    ))
    if not (len(car_indices) == len(skin_ids) == len(difficulties)):
        raise ValueError("Custom opponent car, skin, and difficulty lists must have the same length.")
    if len(requested) > EVENT_OPPONENT_MAX_SLOTS:
        raise ValueError(
            f"The fixed Championship event record has room for at most {EVENT_OPPONENT_MAX_SLOTS} opponent slots."
        )
    known_cars = set(parsed.cars)
    for slot, (car_index, skin_id, difficulty) in enumerate(requested, 1):
        if not 0 <= car_index <= 0xFF:
            raise ValueError(f"Opponent car for slot {slot} must fit in one byte.")
        if known_cars and car_index not in known_cars:
            raise ValueError(f"Opponent car index {car_index} for slot {slot} is not present in GLOBALB.")
        if skin_id not in set(range(1, 9)) | {0xFF}:
            raise ValueError(f"Opponent skin for slot {slot} must be 1 through 8, or 255 for automatic/default.")
        if not 0 <= difficulty <= 9:
            raise ValueError(f"Opponent AI difficulty for slot {slot} must be between 0 and 9.")

    old_specs = tuple(
        (parsed.opponents[index].car_id, parsed.opponents[index].skin_id, parsed.opponents[index].difficulty)
        for index in event.opponent_indices
    )
    old_table_count = len(parsed.opponents)
    consumers = opponent_entry_consumers(parsed)
    free_indices = [
        index for index, refs in consumers.items()
        if not any(other_event != event.number for other_event, _slot in refs)
    ]
    reserved_free: set[int] = set()
    spec_to_index: Dict[Tuple[int, int, int], int] = {}
    for item in parsed.opponents:
        spec_to_index.setdefault((item.car_id, item.skin_id, item.difficulty), item.index)

    desired_indices: List[Optional[int]] = []
    append_specs: List[Tuple[int, int, int]] = []
    pending_spec_position: Dict[Tuple[int, int, int], int] = {}
    rewrites: Dict[int, Tuple[int, int, int]] = {}
    for spec in requested:
        if spec in spec_to_index:
            desired_indices.append(spec_to_index[spec])
            continue
        if spec in pending_spec_position:
            desired_indices.append(None)
            continue
        free = next((index for index in free_indices if index not in reserved_free), None)
        if free is not None:
            reserved_free.add(free)
            rewrites[free] = spec
            spec_to_index[spec] = free
            desired_indices.append(free)
            continue
        if not allow_reflow:
            raise ValueError(
                "This custom opponent roster needs additional preset-table entries. Enable the experimental fixed-size "
                "table reflow after reviewing the warning."
            )
        pending_spec_position[spec] = len(append_specs)
        append_specs.append(spec)
        desired_indices.append(None)

    working = bytearray(decoded)
    for index, (car_id, skin_id, difficulty) in rewrites.items():
        offset = parsed.opponents[index].decoded_offset
        working[offset:offset + 4] = bytes((car_id, skin_id, difficulty, 0))

    if append_specs:
        append = b"".join(bytes((car_id, skin_id, difficulty, 0)) for car_id, skin_id, difficulty in append_specs)
        working = bytearray(_rebuild_championship_tables(bytes(working), append_opponents=append))
        append_start = old_table_count
        for spec, position in pending_spec_position.items():
            spec_to_index[spec] = append_start + position
        desired_indices = [spec_to_index[spec] for spec in requested]
        allocation = f"appended {len(append_specs)} opponent preset(s) from Championship name padding"
    elif rewrites:
        allocation = f"reused {len(rewrites)} opponent preset slot(s) not referenced by other events"
    else:
        allocation = "reused existing opponent presets"

    reparsed = parse_championship_bytes(bytes(working), tracks=tracks, cars=cars)
    target = reparsed.event(event_number)
    count_offset = target.record_offset + EVENT_OPPONENT_COUNT_OFFSET
    list_offset = target.record_offset + EVENT_OPPONENT_INDEX_OFFSET
    working[count_offset] = len(requested)
    for slot in range(EVENT_OPPONENT_MAX_SLOTS):
        value = desired_indices[slot] if slot < len(desired_indices) else 0
        working[list_offset + slot * 2:list_offset + slot * 2 + 2] = struct.pack("<H", value)
    final = bytes(working)
    verified = parse_championship_bytes(final, tracks=tracks, cars=cars)
    final_event = verified.event(event_number)
    final_specs = tuple(
        (verified.opponents[index].car_id, verified.opponents[index].skin_id, verified.opponents[index].difficulty)
        for index in final_event.opponent_indices
    )
    if final_specs != requested:
        raise RuntimeError("Variable opponent allocation failed post-write verification.")
    return final, {
        "kind": "opponents",
        "old_values": old_specs,
        "new_values": requested,
        "old_table_count": old_table_count,
        "new_table_count": len(verified.opponents),
        "allocation": allocation,
    }


@dataclass(frozen=True)
class FrontbPair:
    bun_path: Optional[Path]
    lzc_path: Optional[Path]

    @property
    def source_path(self) -> Path:
        # LZC is the authoritative editable source.  BUN is regenerated from
        # the verified decompressed LZC whenever a structured edit is saved.
        if self.lzc_path and self.lzc_path.is_file():
            return self.lzc_path
        if self.bun_path and self.bun_path.is_file():
            return self.bun_path
        raise FileNotFoundError("No FRONTB.BUN or FRONTB.LZC file is available.")




@dataclass(frozen=True)
class ChampionshipEventEditRequest:
    event_number: int
    expected_decoded_sha256: str = ""
    internal_name: Optional[str] = None
    event_type_code: Optional[int] = None
    class_tier: Optional[int] = None
    track_codes: Optional[Tuple[int, ...]] = None
    lap_counts: Optional[Tuple[int, ...]] = None
    traffic_density_percents: Optional[Tuple[int, ...]] = None
    completion_condition_type: Optional[int] = None
    completion_value: Optional[int] = None
    reward_type: Optional[int] = None
    reward_object_id: Optional[int] = None
    reward_variant: Optional[int] = None
    reward_condition_value: Optional[int] = None
    eligibility_start_index: Optional[int] = None
    eligibility_count: Optional[int] = None
    eligibility_car_indices: Optional[Tuple[int, ...]] = None
    eligibility_custom_car_indices: Optional[Tuple[int, ...]] = None
    allow_shared_eligibility_write: bool = False
    opponent_entry_indices: Optional[Tuple[int, ...]] = None
    opponent_car_indices: Optional[Tuple[int, ...]] = None
    opponent_skin_ids: Optional[Tuple[int, ...]] = None
    opponent_difficulties: Optional[Tuple[int, ...]] = None
    opponent_custom_car_indices: Optional[Tuple[int, ...]] = None
    opponent_custom_skin_ids: Optional[Tuple[int, ...]] = None
    opponent_custom_difficulties: Optional[Tuple[int, ...]] = None
    allow_shared_opponent_write: bool = False
    allow_experimental_table_reflow: bool = False
    note: str = "Structured Championship event edit"


@dataclass(frozen=True)
class ChampionshipFieldChange:
    field: str
    decoded_offset: int
    old_value: str
    new_value: str
    confidence: str


@dataclass(frozen=True)
class ChampionshipEventEditResult:
    event_number: int
    bun_path: str
    lzc_path: str
    backup_paths: Tuple[str, ...]
    manifest_path: str
    changes: Tuple[ChampionshipFieldChange, ...]
    old_decoded_sha256: str
    new_decoded_sha256: str
    old_bun_sha256: str
    new_bun_sha256: str
    old_lzc_sha256: str
    new_lzc_sha256: str


@dataclass(frozen=True)
class ChampionshipCompletionBatchEdit:
    """One staged completion-rule replacement for a Championship event."""

    event_number: int
    condition_type: int
    value: int


@dataclass(frozen=True)
class ChampionshipBatchEditResult:
    event_numbers: Tuple[int, ...]
    bun_path: str
    lzc_path: str
    backup_paths: Tuple[str, ...]
    manifest_path: str
    changes: Tuple[ChampionshipFieldChange, ...]
    old_decoded_sha256: str
    new_decoded_sha256: str
    old_bun_sha256: str
    new_bun_sha256: str
    old_lzc_sha256: str
    new_lzc_sha256: str


@dataclass(frozen=True)
class EventTrackPatchResult:
    event_number: int
    race_slot: int
    race_config_index: int
    decoded_offset: int
    old_track_code: int
    old_track_name: str
    new_track_code: int
    new_track_name: str
    bun_path: str
    lzc_path: str
    backup_paths: Tuple[str, ...]
    manifest_path: str
    old_bun_sha256: str
    new_bun_sha256: str
    old_lzc_sha256: str
    new_lzc_sha256: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def format_milliseconds_value(value: int) -> str:
    minutes, remainder = divmod(int(value), 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{minutes}:{seconds:02d}.{millis:03d}"


def _load_decoded(path: Path) -> Tuple[bytes, bytes, bool]:
    raw = Path(path).read_bytes()
    if raw[:4] == b"COMP" or Path(path).suffix.upper() == ".LZC":
        return raw, decompress_lzc_bytes(raw), True
    return raw, raw, False


def _read_ascii_field(data: bytes, offset: int, size: int) -> str:
    return data[offset : offset + size].split(b"\0", 1)[0].decode("ascii", "replace").strip()


def _iter_occurrences(data: bytes, needle: bytes) -> Iterable[int]:
    start = 0
    while True:
        offset = data.find(needle, start)
        if offset < 0:
            return
        yield offset
        start = offset + 1


def find_campaign_container(
    data: bytes,
    campaign_name: str,
) -> Tuple[int, int, Dict[int, ChunkLocation]]:
    """Return a validated campaign container by its embedded ASCII name.

    ``FRONTB`` stores Championship and Hot Pursuit as adjacent sibling
    ``0x80034A00`` containers with the same child chunk schema.  Earlier builds
    hard-coded the Championship name check, which meant the already-understood
    Hot Pursuit records could not be opened by the editor.  Keep the structural
    validation identical and select the requested sibling by name.
    """
    wanted = str(campaign_name).strip().casefold()
    if not wanted:
        raise ValueError("Campaign name cannot be empty.")
    needle = struct.pack("<I", CHAMPIONSHIP_CONTAINER_ID)
    for root_offset in _iter_occurrences(data, needle):
        if root_offset + 8 > len(data):
            continue
        payload_size = struct.unpack_from("<I", data, root_offset + 4)[0]
        root_end = root_offset + 8 + payload_size
        if payload_size < 8 or root_end > len(data):
            continue
        pos = root_offset + 8
        children: Dict[int, ChunkLocation] = {}
        valid = True
        while pos + 8 <= root_end:
            chunk_id, size = struct.unpack_from("<II", data, pos)
            data_offset = pos + 8
            end = data_offset + size
            if end > root_end:
                valid = False
                break
            children[chunk_id] = ChunkLocation(chunk_id, pos, data_offset, size)
            pos = end
        if not valid or pos != root_end:
            continue
        name_chunk = children.get(CONTAINER_NAME_CHUNK_ID)
        required = {
            RACE_CONFIG_CHUNK_ID,
            COMPLETION_RULE_CHUNK_ID,
            EVENT_RECORD_CHUNK_ID,
            OPPONENT_CHUNK_ID,
        }
        if not name_chunk or not required.issubset(children):
            continue
        name = _read_ascii_field(data, name_chunk.data_offset, min(name_chunk.size, 64))
        if name.casefold() != wanted:
            continue
        return root_offset, payload_size, children
    raise ValueError(
        f"No validated {campaign_name} 0x{CHAMPIONSHIP_CONTAINER_ID:08X} container was found."
    )


def find_championship_container(data: bytes) -> Tuple[int, int, Dict[int, ChunkLocation]]:
    """Backward-compatible Championship container lookup."""
    return find_campaign_container(data, CHAMPIONSHIP_CONTAINER_NAME)


def find_hot_pursuit_container(data: bytes) -> Tuple[int, int, Dict[int, ChunkLocation]]:
    """Return the sibling Hot Pursuit event-tree container."""
    return find_campaign_container(data, HOT_PURSUIT_CONTAINER_NAME)


def _parse_race_configurations(data: bytes, chunk: ChunkLocation) -> List[RaceConfiguration]:
    if chunk.size % 4:
        raise ValueError(f"Championship race-config chunk size 0x{chunk.size:X} is not divisible by 4.")
    result: List[RaceConfiguration] = []
    for index in range(chunk.size // 4):
        offset = chunk.data_offset + index * 4
        track, flags, parameter, target = struct.unpack_from("<4B", data, offset)
        result.append(RaceConfiguration(index, offset, track, flags, parameter, target))
    return result


def _parse_completion_rules(data: bytes, chunk: ChunkLocation) -> List[CompletionRule]:
    if chunk.size % 8:
        raise ValueError(f"Championship completion-rule chunk size 0x{chunk.size:X} is not divisible by 8.")
    result: List[CompletionRule] = []
    for index in range(chunk.size // 8):
        offset = chunk.data_offset + index * 8
        condition_type, event_number, value = struct.unpack_from("<HHI", data, offset)
        result.append(CompletionRule(index, offset, condition_type, event_number, value))
    return result


def _parse_eligibility_entries(data: bytes, chunk: Optional[ChunkLocation]) -> List[EligibilityEntry]:
    if not chunk:
        return []
    if chunk.size % 4:
        raise ValueError(f"Championship eligibility chunk size 0x{chunk.size:X} is not divisible by 4.")
    result: List[EligibilityEntry] = []
    for index in range(chunk.size // 4):
        offset = chunk.data_offset + index * 4
        variant_or_wildcard, car_index = struct.unpack_from("<HH", data, offset)
        result.append(EligibilityEntry(index, offset, variant_or_wildcard, car_index))
    return result


def _parse_progression_links(data: bytes, chunk: Optional[ChunkLocation]) -> List[EligibilityEntry]:
    """Compatibility wrapper for the old, incorrect table name."""
    return _parse_eligibility_entries(data, chunk)


def _parse_reward_rules(data: bytes, chunk: Optional[ChunkLocation]) -> List[RewardRule]:
    if not chunk:
        return []
    if chunk.size % 8:
        raise ValueError(f"Championship reward-rule chunk size 0x{chunk.size:X} is not divisible by 8.")
    result: List[RewardRule] = []
    for index in range(chunk.size // 8):
        offset = chunk.data_offset + index * 8
        reward_type, object_id, variant, reserved, condition_value = struct.unpack_from("<BBBBI", data, offset)
        result.append(RewardRule(index, offset, reward_type, object_id, variant, reserved, condition_value))
    return result


def _parse_opponents(data: bytes, chunk: ChunkLocation) -> List[OpponentEntry]:
    if chunk.size % 4:
        raise ValueError(f"Championship opponent chunk size 0x{chunk.size:X} is not divisible by 4.")
    result: List[OpponentEntry] = []
    for index in range(chunk.size // 4):
        offset = chunk.data_offset + index * 4
        result.append(OpponentEntry(index, offset, *struct.unpack_from("<4B", data, offset)))
    return result


def _parse_events(
    data: bytes,
    chunk: ChunkLocation,
    completion_rules: Sequence[CompletionRule],
    race_configuration_count: int,
    eligibility_count: int,
    reward_count: int,
    opponent_count: int,
) -> List[ChampionshipEventRecord]:
    if chunk.size % EVENT_RECORD_SIZE:
        raise ValueError(
            f"Championship event-record chunk size 0x{chunk.size:X} is not divisible by 0x{EVENT_RECORD_SIZE:X}."
        )
    completion_by_event = {item.event_number: item for item in completion_rules if item.event_number}
    result: List[ChampionshipEventRecord] = []
    reward_cursor = 0
    for index in range(chunk.size // EVENT_RECORD_SIZE):
        record_offset = chunk.data_offset + index * EVENT_RECORD_SIZE
        record = data[record_offset : record_offset + EVENT_RECORD_SIZE]
        event_number = record[EVENT_NUMBER_OFFSET]
        if event_number == 0:
            continue
        eligibility_entries = record[EVENT_ELIGIBILITY_COUNT_OFFSET]
        races = record[EVENT_RACE_COUNT_OFFSET]
        rewards = record[EVENT_REWARD_COUNT_OFFSET]
        opponents = record[EVENT_OPPONENT_COUNT_OFFSET]
        if any(value > 16 for value in (eligibility_entries, races, rewards, opponents)):
            raise ValueError(
                f"Implausible Championship counts in event record {index}: eligibility={eligibility_entries}, "
                f"races={races}, rewards={rewards}, opponents={opponents}."
            )
        eligibility_start = struct.unpack_from("<H", record, EVENT_ELIGIBILITY_INDEX_OFFSET)[0]
        eligibility_indices = tuple(range(eligibility_start, eligibility_start + eligibility_entries))
        race_indices = tuple(struct.unpack_from(f"<{races}H", record, EVENT_RACE_INDEX_OFFSET)) if races else ()
        reward_indices = tuple(range(reward_cursor, reward_cursor + rewards))
        reward_cursor += rewards
        opponent_indices = tuple(struct.unpack_from(f"<{opponents}H", record, EVENT_OPPONENT_INDEX_OFFSET)) if opponents else ()
        if any(item >= race_configuration_count for item in race_indices):
            raise ValueError(f"Event {event_number} references a race configuration outside the parsed table.")
        if any(item >= eligibility_count for item in eligibility_indices):
            raise ValueError(f"Event {event_number} references an eligibility entry outside the parsed table.")
        if any(item >= reward_count for item in reward_indices):
            raise ValueError(f"Event {event_number} references a reward outside the parsed table.")
        if any(item >= opponent_count for item in opponent_indices):
            raise ValueError(f"Event {event_number} references an opponent outside the parsed table.")
        result.append(
            ChampionshipEventRecord(
                number=event_number,
                internal_name=_read_ascii_field(record, EVENT_INTERNAL_NAME_OFFSET, EVENT_INTERNAL_NAME_SIZE),
                event_type_code=record[EVENT_TYPE_OFFSET],
                class_tier=record[EVENT_CLASS_OFFSET],
                eligibility_count=eligibility_entries,
                race_count=races,
                reward_count=rewards,
                opponent_count=opponents,
                record_offset=record_offset,
                eligibility_indices=eligibility_indices,
                race_config_indices=race_indices,
                reward_indices=reward_indices,
                opponent_indices=opponent_indices,
                title_string_id=struct.unpack_from("<I", record, EVENT_TITLE_ID_OFFSET)[0],
                description_string_id=struct.unpack_from("<I", record, EVENT_DESCRIPTION_ID_OFFSET)[0],
                completion_rule=completion_by_event.get(event_number),
            )
        )
    result.sort(key=lambda item: item.number)
    if reward_cursor and reward_cursor != reward_count:
        raise ValueError(
            f"Championship events consume {reward_cursor} reward entries, but the reward table contains {reward_count}."
        )
    return result


def parse_globalb_car_catalog(path: Optional[Path]) -> Dict[int, str]:
    if not path or not Path(path).is_file():
        return {}
    _raw, decoded, _compressed = _load_decoded(Path(path))
    try:
        from globalb_car_editor_lzc import detect_car_records
        records = detect_car_records(decoded)
    except Exception:
        return {}
    return {record.index: record.car_id for record in records}


def parse_globalb_track_catalog(path: Path) -> Dict[int, TrackDefinition]:
    """Read the clean GLOBALB track records, falling back to confirmed built-ins."""
    catalog = {code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()}
    if not path or not Path(path).is_file():
        return catalog
    _raw, decoded, _compressed = _load_decoded(Path(path))
    # Track records are 0xA4 bytes and begin with a NUL-terminated display name.
    # Metadata at +0x40 starts with 1 and stores the authoritative code at +0x41.
    pattern = re.compile(rb"[A-Za-z][A-Za-z .'-]{2,39} T\d{1,2}\x00")
    for match in pattern.finditer(decoded):
        start = match.start()
        if start + 0x42 >= len(decoded) or decoded[start + 0x40] != 1:
            continue
        code = decoded[start + 0x41]
        text = match.group(0)[:-1].decode("ascii", "replace")
        name = re.sub(r"\s+T\d{1,2}$", "", text).strip()
        if code and name:
            catalog[code] = TrackDefinition(code, name, f"{Path(path).name}@0x{start:08X}")
    return dict(sorted(catalog.items()))


def parse_campaign_bytes(
    decoded: bytes,
    *,
    campaign_name: str,
    source_path: str = "",
    compressed: bool = False,
    tracks: Optional[Mapping[int, TrackDefinition]] = None,
    cars: Optional[Mapping[int, str]] = None,
) -> ChampionshipData:
    root_offset, root_size, chunks = find_campaign_container(decoded, campaign_name)
    race_configurations = _parse_race_configurations(decoded, chunks[RACE_CONFIG_CHUNK_ID])
    completion_rules = _parse_completion_rules(decoded, chunks[COMPLETION_RULE_CHUNK_ID])
    eligibility_entries = _parse_eligibility_entries(decoded, chunks.get(ELIGIBILITY_CHUNK_ID))
    reward_rules = _parse_reward_rules(decoded, chunks.get(REWARD_RULE_CHUNK_ID))
    opponents = _parse_opponents(decoded, chunks[OPPONENT_CHUNK_ID])
    events = _parse_events(
        decoded,
        chunks[EVENT_RECORD_CHUNK_ID],
        completion_rules,
        len(race_configurations),
        len(eligibility_entries),
        len(reward_rules),
        len(opponents),
    )
    if not events:
        raise ValueError(f"The {campaign_name} container contains no valid event records.")
    catalog = dict(tracks or {code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()})
    return ChampionshipData(
        source_path=source_path,
        compressed=compressed,
        decoded_size=len(decoded),
        container_offset=root_offset,
        container_size=root_size,
        chunks=chunks,
        race_configurations=race_configurations,
        completion_rules=completion_rules,
        eligibility_entries=eligibility_entries,
        reward_rules=reward_rules,
        events=events,
        opponents=opponents,
        campaign_name=campaign_name,
        tracks=catalog,
        cars=dict(cars or {}),
    )


def parse_championship_bytes(
    decoded: bytes,
    *,
    source_path: str = "",
    compressed: bool = False,
    tracks: Optional[Mapping[int, TrackDefinition]] = None,
    cars: Optional[Mapping[int, str]] = None,
) -> ChampionshipData:
    """Parse the retail Championship event tree."""
    return parse_campaign_bytes(
        decoded,
        campaign_name=CHAMPIONSHIP_CONTAINER_NAME,
        source_path=source_path,
        compressed=compressed,
        tracks=tracks,
        cars=cars,
    )


def parse_hot_pursuit_bytes(
    decoded: bytes,
    *,
    source_path: str = "",
    compressed: bool = False,
    tracks: Optional[Mapping[int, TrackDefinition]] = None,
    cars: Optional[Mapping[int, str]] = None,
) -> ChampionshipData:
    """Parse the sibling Hot Pursuit event tree using the shared schema."""
    return parse_campaign_bytes(
        decoded,
        campaign_name=HOT_PURSUIT_CONTAINER_NAME,
        source_path=source_path,
        compressed=compressed,
        tracks=tracks,
        cars=cars,
    )


def parse_championship_file(path: Path, *, globalb_path: Optional[Path] = None) -> ChampionshipData:
    _raw, decoded, compressed = _load_decoded(Path(path))
    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    cars = parse_globalb_car_catalog(globalb_path)
    return parse_championship_bytes(
        decoded,
        source_path=str(Path(path)),
        compressed=compressed,
        tracks=tracks,
        cars=cars,
    )


def parse_hot_pursuit_file(path: Path, *, globalb_path: Optional[Path] = None) -> ChampionshipData:
    """Parse Hot Pursuit records from a FRONTB.BUN/LZC file."""
    _raw, decoded, compressed = _load_decoded(Path(path))
    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    cars = parse_globalb_car_catalog(globalb_path)
    return parse_hot_pursuit_bytes(
        decoded,
        source_path=str(Path(path)),
        compressed=compressed,
        tracks=tracks,
        cars=cars,
    )


def discover_frontb_pair(root: Path) -> FrontbPair:
    root = Path(root)
    if not root.exists():
        return FrontbPair(None, None)
    bun_candidates: List[Path] = []
    lzc_candidates: List[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        upper = path.name.upper()
        if upper == "FRONTB.BUN":
            bun_candidates.append(path)
        elif upper == "FRONTB.LZC":
            lzc_candidates.append(path)
    bun_candidates.sort(key=lambda item: (len(item.parts), str(item).upper()))
    lzc_candidates.sort(key=lambda item: (len(item.parts), str(item).upper()))
    return FrontbPair(bun_candidates[0] if bun_candidates else None, lzc_candidates[0] if lzc_candidates else None)


def discover_globalb(root: Path) -> Optional[Path]:
    root = Path(root)
    if not root.exists():
        return None
    candidates: List[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and path.name.upper() in {"GLOBALB.BUN", "GLOBALB.LZC"}:
            candidates.append(path)
    candidates.sort(key=lambda item: (item.suffix.upper() != ".BUN", len(item.parts), str(item).upper()))
    return candidates[0] if candidates else None


def resolve_frontb_pair(selected: Path) -> FrontbPair:
    selected = Path(selected)
    if not selected.is_file():
        raise FileNotFoundError(selected)
    suffix = selected.suffix.upper()
    if suffix == ".BUN":
        sibling = selected.with_suffix(".LZC")
        return FrontbPair(selected, sibling if sibling.is_file() else None)
    if suffix == ".LZC":
        sibling = selected.with_suffix(".BUN")
        return FrontbPair(sibling if sibling.is_file() else None, selected)
    raise ValueError("Select FRONTB.BUN or FRONTB.LZC.")


def _pair_decoded_bytes(pair: FrontbPair) -> Tuple[bytes, Optional[bytes], Optional[bytes]]:
    bun_raw = pair.bun_path.read_bytes() if pair.bun_path and pair.bun_path.is_file() else None
    lzc_raw = pair.lzc_path.read_bytes() if pair.lzc_path and pair.lzc_path.is_file() else None
    if bun_raw is None and lzc_raw is None:
        raise FileNotFoundError("No FRONTB pair files exist.")
    if lzc_raw is not None:
        lzc_decoded = decompress_lzc_bytes(lzc_raw)
        if bun_raw is not None and bun_raw != lzc_decoded:
            raise ValueError("FRONTB.BUN does not match the decoded FRONTB.LZC; synchronize the pair before editing.")
        decoded = bun_raw if bun_raw is not None else lzc_decoded
    else:
        decoded = bun_raw
    assert decoded is not None
    return decoded, bun_raw, lzc_raw


def _standard_backup_path(path: Path) -> Path:
    """Return the generic clean baseline consumed by the ISO patch pipeline."""

    return path.with_suffix(path.suffix + ".bak")


def _backup_path(path: Path) -> Path:
    """Legacy v0.12.9 narrow-editor backup path."""

    return Path(str(path) + ".championship_event.bak")


def _ensure_original_backup(path: Path, legacy_path: Optional[Path] = None) -> Path:
    """Create/migrate the standard ``.bak`` baseline without losing clean bytes.

    Championship builds before v0.12.16 wrote feature-specific backups which
    the Fast Test scanner did not recognize. If one exists, migrate it to the
    standard baseline rather than snapshotting an already-modified current file.
    A legacy copy is retained for older restore actions.
    """

    standard = _standard_backup_path(path)
    if not standard.exists():
        if legacy_path is not None and legacy_path.is_file():
            shutil.copy2(legacy_path, standard)
        else:
            shutil.copy2(path, standard)
    if legacy_path is not None and not legacy_path.exists():
        shutil.copy2(standard, legacy_path)
    return standard


def apply_event1_track_patch(
    pair: FrontbPair,
    *,
    new_track_code: int,
    race_slot: int = 1,
    globalb_path: Optional[Path] = None,
    note: str = "Event 1 track-only in-game experiment",
) -> EventTrackPatchResult:
    """Change only Event 1's selected race-config track byte.

    ``race_slot`` is one-based.  Event 1 currently has one race, but keeping the
    parameter explicit makes manifests and future controlled tests unambiguous.
    """
    if not 0 <= int(new_track_code) <= 0xFF:
        raise ValueError("Track code must fit in one byte.")
    decoded, bun_raw, lzc_raw = _pair_decoded_bytes(pair)
    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    parsed = parse_championship_bytes(decoded, source_path=str(pair.source_path), tracks=tracks)
    event = parsed.event(1)
    if race_slot < 1 or race_slot > event.race_count:
        raise ValueError(f"Event 1 has {event.race_count} race(s); race slot {race_slot} is invalid.")
    config_index = event.race_config_indices[race_slot - 1]
    config = parsed.race_configuration(config_index)
    old_track_code = config.track_code
    if old_track_code == new_track_code:
        raise ValueError(f"Event 1 already uses track code 0x{new_track_code:02X}.")
    if old_track_code != 0x0C:
        raise ValueError(
            f"Expected clean Event 1 track code 0x0C (National Forest), but found 0x{old_track_code:02X}. "
            "Restore a clean/known backup before running the first controlled test."
        )

    new_decoded = bytearray(decoded)
    new_decoded[config.decoded_offset] = new_track_code
    new_decoded_bytes = bytes(new_decoded)

    new_lzc: Optional[bytes] = None
    if lzc_raw is not None:
        new_lzc = build_lzc_bytes(
            new_decoded_bytes, template=lzc_raw, preserve_template_size=True, max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN
        )
        if len(new_lzc) != len(lzc_raw):
            raise ValueError(
                f"Recompressed FRONTB.LZC is {len(new_lzc):,} bytes, not the original {len(lzc_raw):,}; no files were written."
            )
        if decompress_lzc_bytes(new_lzc) != new_decoded_bytes:
            raise RuntimeError("EA-COMP verification failed; no files were written.")

    backups: List[str] = []
    if pair.bun_path and bun_raw is not None:
        backup = _ensure_original_backup(pair.bun_path, _backup_path(pair.bun_path))
        backups.append(str(backup))
    if pair.lzc_path and lzc_raw is not None:
        backup = _ensure_original_backup(pair.lzc_path, _backup_path(pair.lzc_path))
        backups.append(str(backup))

    temp_files: List[Tuple[Path, Path]] = []
    try:
        if pair.bun_path and bun_raw is not None:
            temp = Path(str(pair.bun_path) + ".championship_event.tmp")
            temp.write_bytes(new_decoded_bytes)
            temp_files.append((temp, pair.bun_path))
        if pair.lzc_path and lzc_raw is not None and new_lzc is not None:
            temp = Path(str(pair.lzc_path) + ".championship_event.tmp")
            temp.write_bytes(new_lzc)
            temp_files.append((temp, pair.lzc_path))
        for temp, destination in temp_files:
            temp.replace(destination)
    finally:
        for temp, _destination in temp_files:
            if temp.exists():
                temp.unlink()

    manifest_base = pair.bun_path or pair.lzc_path
    assert manifest_base is not None
    manifest = manifest_base.with_name("FRONTB_CHAMPIONSHIP_EVENT1_PATCH.json")
    result = EventTrackPatchResult(
        event_number=1,
        race_slot=race_slot,
        race_config_index=config_index,
        decoded_offset=config.decoded_offset,
        old_track_code=old_track_code,
        old_track_name=parsed.track_name(old_track_code),
        new_track_code=new_track_code,
        new_track_name=parsed.track_name(new_track_code),
        bun_path=str(pair.bun_path or ""),
        lzc_path=str(pair.lzc_path or ""),
        backup_paths=tuple(backups),
        manifest_path=str(manifest),
        old_bun_sha256=sha256_bytes(bun_raw) if bun_raw is not None else "",
        new_bun_sha256=sha256_bytes(new_decoded_bytes) if bun_raw is not None else "",
        old_lzc_sha256=sha256_bytes(lzc_raw) if lzc_raw is not None else "",
        new_lzc_sha256=sha256_bytes(new_lzc) if new_lzc is not None else "",
    )
    payload = asdict(result)
    payload.update(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        note=note.strip(),
        preserved_race_bytes={
            "setup_flags": f"0x{config.setup_flags:02X}",
            "parameter": f"0x{config.parameter:02X}",
            "target_value": f"0x{config.target_value:02X}",
        },
        completion_rule=event.completion_rule.description if event.completion_rule else "Unknown",
        warning="Only the track-code byte is decoded and changed. Reward, progression, opponents, and localization are untouched.",
    )
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return result


def restore_event1_track_patch(pair: FrontbPair) -> Tuple[Path, ...]:
    restored: List[Path] = []
    for path in (pair.bun_path, pair.lzc_path):
        if not path:
            continue
        backup = _standard_backup_path(path)
        if not backup.is_file():
            backup = _backup_path(path)
        if not backup.is_file():
            continue
        temp = Path(str(path) + ".championship_event.restore.tmp")
        shutil.copy2(backup, temp)
        temp.replace(path)
        restored.append(path)
    if not restored:
        raise FileNotFoundError("No .championship_event.bak FRONTB backups were found.")
    # Verify restored pair if both files are available.
    _pair_decoded_bytes(pair)
    return tuple(restored)



def decoded_sha256_for_pair(pair: FrontbPair) -> str:
    decoded, _bun_raw, _lzc_raw = _pair_decoded_bytes(pair)
    return sha256_bytes(decoded)


def _editor_backup_path(path: Path) -> Path:
    return Path(str(path) + ".championship_editor.bak")


def _encode_internal_name(value: str, original: bytes) -> bytes:
    """Encode the fixed string while preserving bytes after the first new NUL.

    Clean FRONTB records contain non-zero filler/stale bytes after shorter
    labels. They are inside the 32-byte array but are not part of the displayed
    C string. Preserving them keeps a no-op label unchanged and minimizes every
    structured patch to bytes that actually affect the requested text.
    """
    try:
        encoded = value.strip().encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("Internal event labels currently support ASCII characters only.") from exc
    if not encoded:
        raise ValueError("Internal event label cannot be empty.")
    if len(encoded) >= EVENT_INTERNAL_NAME_SIZE:
        raise ValueError(
            f"Internal event label must be at most {EVENT_INTERNAL_NAME_SIZE - 1} ASCII bytes; "
            f"the supplied value is {len(encoded)} bytes."
        )
    if len(original) != EVENT_INTERNAL_NAME_SIZE:
        raise ValueError("Internal event label source field has an unexpected size.")
    result = bytearray(original)
    result[: len(encoded)] = encoded
    result[len(encoded)] = 0
    return bytes(result)


def build_hardcore_completion_edits(
    data: ChampionshipData,
    *,
    time_reduction_ms: int = 10_000,
    max_event_number: int = 30,
    baseline_data: Optional[ChampionshipData] = None,
) -> Tuple[ChampionshipCompletionBatchEdit, ...]:
    """Build the staged completion-rule changes for the Hardcore preset.

    Position-based events become ``Finish 1st``. Timed events retain their
    baseline rule type and reduce the baseline target by ``time_reduction_ms``.
    When ``baseline_data`` is supplied (normally the clean ``.bak``), the preset
    is idempotent instead of shaving another ten seconds on every application.
    Extra FRONTB records above ``max_event_number`` are intentionally excluded.
    """
    reduction = int(time_reduction_ms)
    if reduction < 0:
        raise ValueError("Time reduction cannot be negative.")
    if max_event_number < 1:
        raise ValueError("At least one retail event must be included.")

    baseline_by_number = {
        event.number: event for event in (baseline_data.events if baseline_data else data.events)
    }
    edits: List[ChampionshipCompletionBatchEdit] = []
    for event in sorted(data.events, key=lambda item: item.number):
        if event.number < 1 or event.number > max_event_number:
            continue
        current_rule = event.completion_rule
        baseline_event = baseline_by_number.get(event.number, event)
        baseline_rule = baseline_event.completion_rule
        if not current_rule or not baseline_rule:
            continue
        if baseline_rule.condition_type == 1:
            new_type = 1
            new_value = 1
        elif baseline_rule.condition_type == 2:
            new_type = 2
            new_value = max(1_000, int(baseline_rule.value) - reduction)
        else:
            continue
        if new_type != current_rule.condition_type or new_value != current_rule.value:
            edits.append(
                ChampionshipCompletionBatchEdit(
                    event_number=event.number,
                    condition_type=new_type,
                    value=new_value,
                )
            )
    return tuple(edits)


def apply_championship_completion_batch(
    pair: FrontbPair,
    edits: Sequence[ChampionshipCompletionBatchEdit],
    *,
    expected_decoded_sha256: str = "",
    globalb_path: Optional[Path] = None,
    note: str = "Staged Championship completion-rule batch edit",
) -> ChampionshipBatchEditResult:
    """Apply many completion-rule changes with one LZC recompression/save.

    The batch writer follows the same safety model as the single-event editor:
    FRONTB.LZC is authoritative, its decoded bytes must equal FRONTB.BUN, all
    writes are fixed-size and overlap-checked, the LZC is rebuilt once, and the
    sibling BUN is regenerated from the verified decoded result.
    """
    if not pair.lzc_path or not pair.lzc_path.is_file():
        raise FileNotFoundError("Batch editing requires FRONTB.LZC as the authoritative source.")
    if not pair.bun_path or not pair.bun_path.is_file():
        raise FileNotFoundError("Batch editing requires sibling FRONTB.BUN for automatic synchronization.")
    requested = tuple(edits)
    if not requested:
        raise ValueError("No staged Championship changes were supplied.")
    event_numbers = [int(item.event_number) for item in requested]
    if len(event_numbers) != len(set(event_numbers)):
        raise ValueError("A Championship event can appear only once in a completion-rule batch.")

    lzc_raw = pair.lzc_path.read_bytes()
    bun_raw = pair.bun_path.read_bytes()
    decoded = decompress_lzc_bytes(lzc_raw)
    if decoded != bun_raw:
        raise ValueError(
            "FRONTB.BUN does not match the decompressed FRONTB.LZC. Restore or synchronize the pair before editing."
        )
    old_decoded_sha = sha256_bytes(decoded)
    if expected_decoded_sha256 and expected_decoded_sha256 != old_decoded_sha:
        raise ValueError(
            "FRONTB changed after the batch editor loaded it. Reload the Championship data before applying staged edits."
        )

    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    cars = parse_globalb_car_catalog(globalb_path)
    parsed = parse_championship_bytes(
        decoded, source_path=str(pair.lzc_path), compressed=True, tracks=tracks, cars=cars
    )
    patched = bytearray(decoded)
    changes: List[ChampionshipFieldChange] = []
    allowed_offsets: set[int] = set()
    intended_bytes: Dict[int, int] = {}

    def record_bytes(field: str, offset: int, old: bytes, new: bytes, confidence: str) -> None:
        if old == new:
            return
        for relative, value in enumerate(new):
            absolute = offset + relative
            prior = intended_bytes.get(absolute)
            if prior is not None and prior != value:
                raise ValueError(
                    f"Staged Championship edits conflict at decoded offset 0x{absolute:08X}."
                )
            intended_bytes[absolute] = value
        patched[offset : offset + len(new)] = new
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

    for item in requested:
        event = parsed.event(int(item.event_number))
        rule = event.completion_rule
        if not rule:
            raise ValueError(f"Event {event.number} has no mapped completion rule.")
        condition_type = int(item.condition_type)
        value = int(item.value)
        if condition_type == 1:
            if not 1 <= value <= 8:
                raise ValueError(f"Event {event.number}: finish position must be between 1 and 8.")
        elif condition_type == 2:
            if not 1_000 <= value <= 86_399_999:
                raise ValueError(f"Event {event.number}: time target must be between 0:01.000 and 23:59:59.999.")
        else:
            raise ValueError(f"Event {event.number}: unsupported completion type {condition_type}.")

        type_offset = rule.decoded_offset
        value_offset = rule.decoded_offset + 4
        record_bytes(
            f"Event {event.number:02d} completion rule type",
            type_offset,
            bytes(decoded[type_offset : type_offset + 2]),
            struct.pack("<H", condition_type),
            "confirmed field",
        )
        record_bytes(
            f"Event {event.number:02d} completion rule value",
            value_offset,
            bytes(decoded[value_offset : value_offset + 4]),
            struct.pack("<I", value),
            "confirmed field",
        )

    if not changes:
        raise ValueError("The staged campaign values already match FRONTB; nothing needs to be saved.")

    new_decoded = bytes(patched)
    actual_diff = {index for index, (old, new) in enumerate(zip(decoded, new_decoded)) if old != new}
    if not actual_diff.issubset(allowed_offsets):
        unexpected = sorted(actual_diff - allowed_offsets)[:8]
        raise RuntimeError(f"Unexpected Championship byte changes at offsets: {unexpected}")

    new_lzc = build_lzc_bytes(new_decoded, template=lzc_raw, preserve_template_size=True, max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN)
    if len(new_lzc) != len(lzc_raw):
        raise ValueError(
            f"Recompressed FRONTB.LZC is {len(new_lzc):,} bytes, not the original {len(lzc_raw):,}; no files were written."
        )
    if decompress_lzc_bytes(new_lzc) != new_decoded:
        raise RuntimeError("EA-COMP batch verification failed; no files were written.")

    backups: List[str] = []
    for path in (pair.lzc_path, pair.bun_path):
        legacy = _editor_backup_path(path)
        backup = _ensure_original_backup(path, legacy)
        backups.append(str(backup))

    temp_lzc = Path(str(pair.lzc_path) + ".championship_batch.tmp")
    temp_bun = Path(str(pair.bun_path) + ".championship_batch.tmp")
    temp_lzc.write_bytes(new_lzc)
    temp_bun.write_bytes(new_decoded)
    try:
        temp_lzc.replace(pair.lzc_path)
        temp_bun.replace(pair.bun_path)
        if pair.bun_path.read_bytes() != decompress_lzc_bytes(pair.lzc_path.read_bytes()):
            raise RuntimeError("Post-save FRONTB batch synchronization verification failed.")
    except Exception:
        pair.lzc_path.write_bytes(lzc_raw)
        pair.bun_path.write_bytes(bun_raw)
        raise
    finally:
        if temp_lzc.exists():
            temp_lzc.unlink()
        if temp_bun.exists():
            temp_bun.unlink()

    manifest = pair.lzc_path.with_name("FRONTB_CHAMPIONSHIP_BATCH_EDIT.json")
    result = ChampionshipBatchEditResult(
        event_numbers=tuple(sorted(event_numbers)),
        bun_path=str(pair.bun_path),
        lzc_path=str(pair.lzc_path),
        backup_paths=tuple(backups),
        manifest_path=str(manifest),
        changes=tuple(changes),
        old_decoded_sha256=old_decoded_sha,
        new_decoded_sha256=sha256_bytes(new_decoded),
        old_bun_sha256=sha256_bytes(bun_raw),
        new_bun_sha256=sha256_bytes(new_decoded),
        old_lzc_sha256=sha256_bytes(lzc_raw),
        new_lzc_sha256=sha256_bytes(new_lzc),
    )
    payload = asdict(result)
    payload.update(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        note=note.strip(),
        source_authority="FRONTB.LZC; FRONTB.BUN regenerated automatically from verified decompressed LZC",
        save_mode="single staged campaign batch / one recompression",
        unresolved_fields_not_modified=[
            "campaign progression / event unlock links",
            "rewards",
            "tracks",
            "event types",
            "shared eligibility table",
            "opponent rosters",
            "localized text",
        ],
    )
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return result


def apply_championship_event_edit(
    pair: FrontbPair,
    request: ChampionshipEventEditRequest,
    *,
    globalb_path: Optional[Path] = None,
) -> ChampionshipEventEditResult:
    """Apply validated structured changes using FRONTB.LZC as authority.

    Both sibling files are required.  The LZC is decompressed, compared to BUN,
    patched in memory, recompressed to the original size, verified, and then the
    exact decompressed bytes are written to BUN.  Unresolved reward/progression
    and localization fields are not accepted by this API.
    """
    if not pair.lzc_path or not pair.lzc_path.is_file():
        raise FileNotFoundError("Structured event editing requires FRONTB.LZC as the authoritative source.")
    if not pair.bun_path or not pair.bun_path.is_file():
        raise FileNotFoundError("Structured event editing requires sibling FRONTB.BUN for automatic synchronization.")

    lzc_raw = pair.lzc_path.read_bytes()
    bun_raw = pair.bun_path.read_bytes()
    decoded = decompress_lzc_bytes(lzc_raw)
    if decoded != bun_raw:
        raise ValueError(
            "FRONTB.BUN does not match the decompressed FRONTB.LZC. Restore or synchronize the pair before editing."
        )
    old_decoded_sha = sha256_bytes(decoded)
    if request.expected_decoded_sha256 and request.expected_decoded_sha256 != old_decoded_sha:
        raise ValueError(
            "FRONTB changed after this event was loaded. Reload the Championship data before saving to avoid overwriting newer edits."
        )

    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else {
        code: TrackDefinition(code, name) for code, name in BUILTIN_TRACKS.items()
    }
    cars = parse_globalb_car_catalog(globalb_path)
    original_decoded = decoded
    original_parsed = parse_championship_bytes(
        original_decoded, source_path=str(pair.lzc_path), compressed=True, tracks=tracks, cars=cars
    )
    original_parsed.event(int(request.event_number))
    structural_summaries: List[dict] = []

    eligibility_custom_requested = request.eligibility_custom_car_indices is not None
    eligibility_legacy_requested = any(
        value is not None
        for value in (request.eligibility_start_index, request.eligibility_count, request.eligibility_car_indices)
    )
    if eligibility_custom_requested and eligibility_legacy_requested:
        raise ValueError(
            "Choose one eligibility workflow: variable custom list, existing-list redirect, or same-count replacement."
        )
    if eligibility_custom_requested:
        before_structure = decoded
        decoded, summary = _apply_variable_eligibility_list(
            decoded,
            event_number=int(request.event_number),
            car_indices=request.eligibility_custom_car_indices or (),
            tracks=tracks,
            cars=cars,
            allow_reflow=bool(request.allow_experimental_table_reflow),
        )
        if decoded != before_structure:
            structural_summaries.append(summary)

    opponent_custom_requested = any(
        value is not None
        for value in (
            request.opponent_custom_car_indices,
            request.opponent_custom_skin_ids,
            request.opponent_custom_difficulties,
        )
    )
    opponent_legacy_requested = any(
        value is not None
        for value in (
            request.opponent_entry_indices,
            request.opponent_car_indices,
            request.opponent_skin_ids,
            request.opponent_difficulties,
        )
    )
    if opponent_custom_requested and opponent_legacy_requested:
        raise ValueError(
            "Choose one opponent workflow: variable custom roster, existing-preset redirect, or same-count replacement."
        )
    if opponent_custom_requested:
        if any(
            value is None
            for value in (
                request.opponent_custom_car_indices,
                request.opponent_custom_skin_ids,
                request.opponent_custom_difficulties,
            )
        ):
            raise ValueError("Variable opponent car, skin, and difficulty lists must be supplied together.")
        before_structure = decoded
        decoded, summary = _apply_variable_opponent_roster(
            decoded,
            event_number=int(request.event_number),
            car_indices=request.opponent_custom_car_indices or (),
            skin_ids=request.opponent_custom_skin_ids or (),
            difficulties=request.opponent_custom_difficulties or (),
            tracks=tracks,
            cars=cars,
            allow_reflow=bool(request.allow_experimental_table_reflow),
        )
        if decoded != before_structure:
            structural_summaries.append(summary)

    parsed = parse_championship_bytes(
        decoded, source_path=str(pair.lzc_path), compressed=True, tracks=tracks, cars=cars
    )
    event = parsed.event(int(request.event_number))
    patched = bytearray(decoded)
    changes: List[ChampionshipFieldChange] = []
    allowed_offsets: set[int] = set()
    if structural_summaries:
        root_offset, root_size, _chunks = find_championship_container(original_decoded)
        allowed_offsets.update(range(root_offset, root_offset + 8 + root_size))
        for summary in structural_summaries:
            if summary["kind"] == "eligibility":
                offset = event.record_offset + EVENT_ELIGIBILITY_COUNT_OFFSET
                field = "Variable eligibility list"
            else:
                offset = event.record_offset + EVENT_OPPONENT_COUNT_OFFSET
                field = "Variable opponent roster"
            changes.append(
                ChampionshipFieldChange(
                    field=field,
                    decoded_offset=offset,
                    old_value=str(summary["old_values"]),
                    new_value=str(summary["new_values"]),
                    confidence=(
                        f"confirmed event count/index fields; {summary['allocation']}; "
                        f"table entries {summary['old_table_count']} -> {summary['new_table_count']}"
                    ),
                )
            )

    def record_bytes(field: str, offset: int, old: bytes, new: bytes, confidence: str) -> None:
        if old == new:
            return
        patched[offset : offset + len(new)] = new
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
        old_bytes = bytes(patched[offset : offset + EVENT_INTERNAL_NAME_SIZE])
        new_bytes = _encode_internal_name(request.internal_name, old_bytes)
        record_bytes(
            "Internal developer label (not confirmed as visible title)",
            offset,
            old_bytes,
            new_bytes,
            "confirmed storage / display purpose unresolved",
        )

    if request.event_type_code is not None:
        code = int(request.event_type_code)
        if code not in EVENT_TYPE_NAMES:
            raise ValueError(f"Unsupported event type code {code}. Select one of {sorted(EVENT_TYPE_NAMES)}.")
        offset = event.record_offset + EVENT_TYPE_OFFSET
        confidence = "confirmed in Championship" if code in CHAMPIONSHIP_CONFIRMED_EVENT_TYPES else "experimental: used by Hot Pursuit only"
        record_bytes("Event type", offset, bytes([patched[offset]]), bytes([code]), confidence)

    if request.class_tier is not None:
        tier = int(request.class_tier)
        if tier not in {1, 2, 3, 4, 5}:
            raise ValueError("Class tier must be one of 1, 2, 3, 4, or 5.")
        offset = event.record_offset + EVENT_CLASS_OFFSET
        record_bytes("Class tier", offset, bytes([patched[offset]]), bytes([tier]), "confirmed field")

    if request.track_codes is not None:
        codes = tuple(int(value) for value in request.track_codes)
        if len(codes) != event.race_count:
            raise ValueError(
                f"Event {event.number} has {event.race_count} race slot(s), but {len(codes)} track value(s) were supplied."
            )
        for slot, (config_index, code) in enumerate(zip(event.race_config_indices, codes), 1):
            if not 0 <= code <= 0xFF:
                raise ValueError(f"Track code for race slot {slot} must fit in one byte.")
            config = parsed.race_configuration(config_index)
            offset = config.decoded_offset
            old = bytes([patched[offset]])
            new = bytes([code])
            old_name = parsed.track_name(old[0])
            new_name = parsed.track_name(code)
            if old != new:
                patched[offset] = code
                allowed_offsets.add(offset)
                changes.append(
                    ChampionshipFieldChange(
                        field=f"Race slot {slot} track ({old_name} -> {new_name})",
                        decoded_offset=offset,
                        old_value=f"0x{old[0]:02X}",
                        new_value=f"0x{code:02X}",
                        confidence="confirmed field",
                    )
                )

    if request.lap_counts is not None:
        counts = tuple(int(value) for value in request.lap_counts)
        if len(counts) != event.race_count:
            raise ValueError(
                f"Event {event.number} has {event.race_count} race slot(s), but {len(counts)} lap value(s) were supplied."
            )
        for slot, (config_index, lap_count) in enumerate(zip(event.race_config_indices, counts), 1):
            config = parsed.race_configuration(config_index)
            new_flags, new_parameter = encode_race_lap_count(config.setup_flags, config.parameter, lap_count)
            flags_offset = config.decoded_offset + 1
            parameter_offset = config.decoded_offset + 2
            record_bytes(
                f"Race slot {slot} lap count ({config.lap_count} -> {lap_count}) — setup flags",
                flags_offset,
                bytes([patched[flags_offset]]),
                bytes([new_flags]),
                "confirmed split lap-count field; unrelated lower six flag bits preserved",
            )
            record_bytes(
                f"Race slot {slot} lap count ({config.lap_count} -> {lap_count}) — parameter",
                parameter_offset,
                bytes([patched[parameter_offset]]),
                bytes([new_parameter]),
                "confirmed split lap-count field; unrelated upper six parameter bits preserved",
            )

    if request.traffic_density_percents is not None:
        densities = tuple(int(value) for value in request.traffic_density_percents)
        if len(densities) != event.race_count:
            raise ValueError(
                f"Event {event.number} has {event.race_count} race slot(s), but {len(densities)} traffic-density value(s) were supplied."
            )
        for slot, (config_index, density) in enumerate(zip(event.race_config_indices, densities), 1):
            config = parsed.race_configuration(config_index)
            new_flags, new_parameter, new_target = encode_race_traffic_density(
                patched[config.decoded_offset + 1],
                patched[config.decoded_offset + 2],
                patched[config.decoded_offset + 3],
                density,
            )
            record_bytes(
                f"Race slot {slot} civilian traffic ({config.traffic_density_percent}% -> {density}%) — setup flags",
                config.decoded_offset + 1,
                bytes([patched[config.decoded_offset + 1]]),
                bytes([new_flags]),
                "confirmed SLUS encoder field bits 18..24; unrelated race flags preserved",
            )
            record_bytes(
                f"Race slot {slot} civilian traffic ({config.traffic_density_percent}% -> {density}%) — parameter",
                config.decoded_offset + 2,
                bytes([patched[config.decoded_offset + 2]]),
                bytes([new_parameter]),
                "confirmed SLUS encoder field bits 18..24; lap bits preserved",
            )
            record_bytes(
                f"Race slot {slot} civilian traffic ({config.traffic_density_percent}% -> {density}%) — target flags",
                config.decoded_offset + 3,
                bytes([patched[config.decoded_offset + 3]]),
                bytes([new_target]),
                "confirmed SLUS encoder field bits 18..24; upper target bits preserved",
            )

    eligibility_reference_requested = (
        request.eligibility_start_index is not None or request.eligibility_count is not None
    )
    eligibility_replacement_requested = request.eligibility_car_indices is not None
    if eligibility_reference_requested and eligibility_replacement_requested:
        raise ValueError(
            "Choose either a safe eligibility-list redirect or a same-count table replacement, not both in one save."
        )

    if eligibility_reference_requested:
        if request.eligibility_start_index is None or request.eligibility_count is None:
            raise ValueError("Eligibility start index and count must be supplied together.")
        start_index = int(request.eligibility_start_index)
        count = int(request.eligibility_count)
        if count < 1 or count > 16:
            raise ValueError("Eligibility count must be between 1 and 16 cars.")
        if start_index < 0 or start_index + count > len(parsed.eligibility_entries):
            raise ValueError(
                f"Eligibility range {start_index}..{start_index + count - 1} is outside the "
                f"{len(parsed.eligibility_entries)} decoded table entries."
            )
        count_offset = event.record_offset + EVENT_ELIGIBILITY_COUNT_OFFSET
        start_offset = event.record_offset + EVENT_ELIGIBILITY_INDEX_OFFSET
        old_start = event.eligibility_indices[0] if event.eligibility_indices else 0
        record_bytes(
            "Eligibility list count", count_offset, bytes([decoded[count_offset]]), bytes([count]),
            "confirmed event range reference; in-game list-size edit requires validation",
        )
        record_bytes(
            f"Eligibility list start ({old_start} -> {start_index})", start_offset,
            bytes(decoded[start_offset:start_offset + 2]), struct.pack("<H", start_index),
            "confirmed event range reference; shared table remains untouched",
        )

    if eligibility_replacement_requested:
        car_indices = tuple(int(value) for value in request.eligibility_car_indices or ())
        if len(car_indices) != event.eligibility_count:
            raise ValueError(
                f"Event {event.number} currently has {event.eligibility_count} eligibility slot(s); "
                f"same-count replacement requires exactly {event.eligibility_count} cars."
            )
        if not event.eligibility_indices:
            raise ValueError(f"Event {event.number} has no eligibility entries to replace.")
        shared_events = eligibility_shared_events(parsed, event.number)
        if shared_events and not request.allow_shared_eligibility_write:
            formatted = ", ".join(f"{number:02d}" for number in shared_events)
            raise ValueError(
                "This event's eligibility entries are shared with Championship Event(s) "
                f"{formatted}. Use the safe existing-list redirect, select an exclusive event, "
                "or explicitly enable shared-table editing after reviewing the impact."
            )
        known_cars = set(parsed.cars)
        for slot, (entry_index, car_index) in enumerate(zip(event.eligibility_indices, car_indices), 1):
            if not 0 <= car_index <= 0xFFFF:
                raise ValueError(f"Eligibility car for slot {slot} must fit in an unsigned 16-bit value.")
            if known_cars and car_index not in known_cars:
                raise ValueError(
                    f"Eligibility car index {car_index} for slot {slot} was not found in the active GLOBALB catalog."
                )
            entry = parsed.eligibility_entries[entry_index]
            offset = entry.decoded_offset + 2
            old_name = parsed.car_name(entry.car_index)
            new_name = parsed.car_name(car_index)
            confidence = "confirmed car-index field"
            if shared_events:
                confidence += "; intentionally shared with Events " + ", ".join(str(n) for n in shared_events)
            record_bytes(
                f"Eligibility slot {slot} ({old_name} -> {new_name})", offset,
                bytes(decoded[offset:offset + 2]), struct.pack("<H", car_index), confidence,
            )

    opponent_redirect_requested = request.opponent_entry_indices is not None
    opponent_replacement_requested = any(
        value is not None
        for value in (request.opponent_car_indices, request.opponent_skin_ids, request.opponent_difficulties)
    )
    if opponent_redirect_requested and opponent_replacement_requested:
        raise ValueError(
            "Choose either safe opponent-entry redirects or direct same-count opponent replacement, not both in one save."
        )

    if opponent_redirect_requested:
        indices = tuple(int(value) for value in request.opponent_entry_indices or ())
        if len(indices) != event.opponent_count:
            raise ValueError(
                f"Event {event.number} currently has {event.opponent_count} opponent slot(s); "
                f"safe redirect requires exactly {event.opponent_count} table indices."
            )
        for slot, (old_index, new_index) in enumerate(zip(event.opponent_indices, indices), 1):
            if not 0 <= new_index < len(parsed.opponents):
                raise ValueError(
                    f"Opponent table index {new_index} for slot {slot} is outside 0..{len(parsed.opponents) - 1}."
                )
            offset = event.record_offset + EVENT_OPPONENT_INDEX_OFFSET + (slot - 1) * 2
            old_entry = parsed.opponents[old_index]
            new_entry = parsed.opponents[new_index]
            record_bytes(
                f"Opponent slot {slot} preset ({parsed.car_name(old_entry.car_id)} #{old_index} -> "
                f"{parsed.car_name(new_entry.car_id)} #{new_index})",
                offset,
                bytes(decoded[offset:offset + 2]),
                struct.pack("<H", new_index),
                "confirmed event roster-index field; shared opponent table remains untouched",
            )

    if opponent_replacement_requested:
        if any(
            value is None
            for value in (request.opponent_car_indices, request.opponent_skin_ids, request.opponent_difficulties)
        ):
            raise ValueError("Opponent car, skin, and difficulty values must be supplied together.")
        car_indices = tuple(int(value) for value in request.opponent_car_indices or ())
        skin_ids = tuple(int(value) for value in request.opponent_skin_ids or ())
        difficulties = tuple(int(value) for value in request.opponent_difficulties or ())
        if not (len(car_indices) == len(skin_ids) == len(difficulties) == event.opponent_count):
            raise ValueError(
                f"Event {event.number} currently has {event.opponent_count} opponent slot(s); "
                "same-count replacement requires one car, skin, and difficulty value per slot."
            )
        if not event.opponent_indices:
            raise ValueError(f"Event {event.number} has no opponent entries to replace.")
        shared_events = opponent_shared_events(parsed, event.number)
        if shared_events and not request.allow_shared_opponent_write:
            formatted = ", ".join(f"{number:02d}" for number in shared_events)
            raise ValueError(
                "This event's opponent table entries are shared with Championship Event(s) "
                f"{formatted}. Use safe opponent-entry redirects, select an event with exclusive entries, "
                "or explicitly enable shared-table editing after reviewing the impact."
            )
        desired_by_entry: Dict[int, Tuple[int, int, int]] = {}
        for slot, (entry_index, car_index, skin_id, difficulty) in enumerate(
            zip(event.opponent_indices, car_indices, skin_ids, difficulties), 1
        ):
            if parsed.cars and car_index not in parsed.cars:
                raise ValueError(
                    f"Opponent car index {car_index} for slot {slot} was not found in the active GLOBALB catalog."
                )
            if not 0 <= car_index <= 0xFF:
                raise ValueError(f"Opponent car index for slot {slot} must fit in one byte.")
            if skin_id not in {*range(1, 9), 0xFF}:
                raise ValueError(
                    f"Opponent skin for slot {slot} must be 1 through 8, or 255 for automatic/default."
                )
            if not 0 <= difficulty <= 9:
                raise ValueError(f"Opponent difficulty for slot {slot} must be between 0 and 9.")
            desired = (car_index, skin_id, difficulty)
            existing = desired_by_entry.get(entry_index)
            if existing is not None and existing != desired:
                raise ValueError(
                    f"Opponent table entry {entry_index} is referenced by multiple slots in this event. "
                    "Those slots must use the same car, skin, and difficulty, or use safe redirects first."
                )
            desired_by_entry[entry_index] = desired

        for entry_index, (car_index, skin_id, difficulty) in desired_by_entry.items():
            entry = parsed.opponents[entry_index]
            offset = entry.decoded_offset
            old_bytes = bytes(decoded[offset:offset + 3])
            new_bytes = bytes((car_index, skin_id, difficulty))
            confidence = (
                "confirmed 4-byte opponent record and car-index mapping; skin/color and AI difficulty semantics "
                "are strongly inferred from clean campaign patterns and require in-game validation"
            )
            if shared_events:
                confidence += "; intentionally shared with Events " + ", ".join(str(number) for number in shared_events)
            record_bytes(
                f"Opponent table entry {entry_index} ({parsed.car_name(entry.car_id)} -> {parsed.car_name(car_index)})",
                offset, old_bytes, new_bytes, confidence,
            )

    completion_requested = request.completion_condition_type is not None or request.completion_value is not None
    if completion_requested:
        if request.completion_condition_type is None or request.completion_value is None:
            raise ValueError("Completion rule type and value must be supplied together.")
        if not event.completion_rule:
            raise ValueError(f"Event {event.number} has no mapped completion rule.")
        condition_type = int(request.completion_condition_type)
        value = int(request.completion_value)
        if condition_type == 1:
            if not 1 <= value <= 8:
                raise ValueError("Finish-position completion values must be between 1 and 8.")
        elif condition_type == 2:
            if not 1_000 <= value <= 86_399_999:
                raise ValueError("Time-trial target must be between 0:01.000 and 23:59:59.999.")
        else:
            raise ValueError("Supported completion types are Finish position and Beat time.")
        rule = event.completion_rule
        type_offset = rule.decoded_offset
        value_offset = rule.decoded_offset + 4
        record_bytes(
            "Completion rule type",
            type_offset,
            bytes(decoded[type_offset : type_offset + 2]),
            struct.pack("<H", condition_type),
            "confirmed field",
        )
        record_bytes(
            "Completion rule value",
            value_offset,
            bytes(decoded[value_offset : value_offset + 4]),
            struct.pack("<I", value),
            "confirmed field",
        )

    reward_requested = any(
        value is not None
        for value in (request.reward_type, request.reward_object_id, request.reward_variant, request.reward_condition_value)
    )
    if reward_requested:
        if any(
            value is None
            for value in (request.reward_type, request.reward_object_id, request.reward_variant, request.reward_condition_value)
        ):
            raise ValueError("Reward type, object, variant, and condition must be supplied together.")
        if len(event.reward_indices) != 1:
            raise ValueError(
                f"Event {event.number} has {len(event.reward_indices)} reward slot(s). This release edits exactly one existing slot; "
                "adding or removing rewards is not yet supported."
            )
        reward = parsed.reward_rules[event.reward_indices[0]]
        reward_type = int(request.reward_type)
        object_id = int(request.reward_object_id)
        variant = int(request.reward_variant)
        condition = int(request.reward_condition_value)
        if reward_type not in {0, 1}:
            raise ValueError("Reward type must be 0 (car) or 1 (track).")
        if not 0 <= object_id <= 0xFF:
            raise ValueError("Reward object ID must fit in one byte.")
        if variant not in {0, 1}:
            raise ValueError("Reward variant must be 0 or 1.")
        if not 1 <= condition <= 86_399_999:
            raise ValueError("Reward requirement must be a finish position or time value between 1 and 86,399,999.")
        offset = reward.decoded_offset
        old_bytes = bytes(decoded[offset : offset + 8])
        new_bytes = struct.pack("<BBBBI", reward_type, object_id, variant, 0, condition)
        record_bytes(
            "Existing reward slot",
            offset,
            old_bytes,
            new_bytes,
            "validated fixed-slot mapping; runtime unlock confirmation recommended",
        )

    if not changes:
        raise ValueError("No event values changed.")

    new_decoded = bytes(patched)
    actual_diff = {index for index, (old, new) in enumerate(zip(original_decoded, new_decoded)) if old != new}
    if not actual_diff.issubset(allowed_offsets):
        unexpected = sorted(actual_diff - allowed_offsets)[:8]
        raise RuntimeError(f"Unexpected Championship byte changes at offsets: {unexpected}")

    new_lzc = build_lzc_bytes(
        new_decoded, template=lzc_raw, preserve_template_size=True, max_chain=CHAMPIONSHIP_LZC_MAX_CHAIN
    )
    if len(new_lzc) != len(lzc_raw):
        raise ValueError(
            f"Recompressed FRONTB.LZC is {len(new_lzc):,} bytes, not the original {len(lzc_raw):,}; no files were written."
        )
    if decompress_lzc_bytes(new_lzc) != new_decoded:
        raise RuntimeError("EA-COMP verification failed; no files were written.")
    # Reparse the exact final decoded bytes after every fixed-field and table
    # change. This catches count/index overflow and malformed child boundaries.
    parse_championship_bytes(new_decoded, tracks=tracks, cars=cars)

    backups: List[str] = []
    for path in (pair.lzc_path, pair.bun_path):
        legacy = _editor_backup_path(path)
        backup = _ensure_original_backup(path, legacy)
        backups.append(str(backup))

    temp_lzc = Path(str(pair.lzc_path) + ".championship_editor.tmp")
    temp_bun = Path(str(pair.bun_path) + ".championship_editor.tmp")
    temp_lzc.write_bytes(new_lzc)
    temp_bun.write_bytes(new_decoded)
    try:
        temp_lzc.replace(pair.lzc_path)
        temp_bun.replace(pair.bun_path)
        # Final on-disk verification. Roll back from the in-memory originals on
        # any problem so the pair cannot be left desynchronized.
        if pair.bun_path.read_bytes() != decompress_lzc_bytes(pair.lzc_path.read_bytes()):
            raise RuntimeError("Post-save FRONTB synchronization verification failed.")
    except Exception:
        pair.lzc_path.write_bytes(lzc_raw)
        pair.bun_path.write_bytes(bun_raw)
        raise
    finally:
        if temp_lzc.exists():
            temp_lzc.unlink()
        if temp_bun.exists():
            temp_bun.unlink()

    manifest = pair.lzc_path.with_name(f"FRONTB_CHAMPIONSHIP_EVENT_{event.number:02d}_EDIT.json")
    result = ChampionshipEventEditResult(
        event_number=event.number,
        bun_path=str(pair.bun_path),
        lzc_path=str(pair.lzc_path),
        backup_paths=tuple(backups),
        manifest_path=str(manifest),
        changes=tuple(changes),
        old_decoded_sha256=old_decoded_sha,
        new_decoded_sha256=sha256_bytes(new_decoded),
        old_bun_sha256=sha256_bytes(bun_raw),
        new_bun_sha256=sha256_bytes(new_decoded),
        old_lzc_sha256=sha256_bytes(lzc_raw),
        new_lzc_sha256=sha256_bytes(new_lzc),
    )
    payload = asdict(result)
    payload.update(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        note=request.note.strip(),
        source_authority="FRONTB.LZC; FRONTB.BUN regenerated automatically from verified decompressed LZC",
        phase3_variable_rosters=structural_summaries,
        phase3_table_reflow_allowed=bool(request.allow_experimental_table_reflow),
        phase3_remaining_padding_records=championship_table_expansion_capacity(new_decoded),
        unresolved_fields_not_modified=[
            "campaign progression / event unlock links",
            "adding or removing reward slots",
            "eligibility variant/wildcard semantics beyond the confirmed 0xFFFF clean value",
            "opponent reserved-byte semantics",
            "expanding beyond the shared Championship name-padding budget",
        ],
    )
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return result


def restore_championship_event_editor_backups(pair: FrontbPair) -> Tuple[Path, ...]:
    if not pair.lzc_path or not pair.bun_path:
        raise FileNotFoundError("Both FRONTB.LZC and FRONTB.BUN are required for restore.")
    backups = []
    for destination in (pair.lzc_path, pair.bun_path):
        source = _standard_backup_path(destination)
        if not source.is_file():
            source = _editor_backup_path(destination)
        backups.append((source, destination))
    if not all(source.is_file() for source, _destination in backups):
        raise FileNotFoundError("Complete FRONTB .bak baselines were not found.")
    restored: List[Path] = []
    for source, destination in backups:
        temp = Path(str(destination) + ".championship_editor.restore.tmp")
        shutil.copy2(source, temp)
        temp.replace(destination)
        restored.append(destination)
    decoded = decompress_lzc_bytes(pair.lzc_path.read_bytes())
    if decoded != pair.bun_path.read_bytes():
        raise RuntimeError("Restored FRONTB pair failed synchronization verification.")
    return tuple(restored)


def championship_to_jsonable(data: ChampionshipData) -> dict:
    payload = asdict(data)
    payload["chunks"] = {f"0x{key:08X}": value for key, value in payload["chunks"].items()}
    payload["tracks"] = {f"0x{key:02X}": value for key, value in payload["tracks"].items()}
    return payload
