#!/usr/bin/env python3
"""Safe byte-level experiments for locating HP2 PS2 Championship event fields.

The retail Championship record layout is not decoded yet.  This module does not
pretend otherwise: it provides a factual event-reference catalog plus reversible,
expected-value-guarded patches at decoded file offsets.  The patcher supports raw
BUN/BIN files and EA-COMP LZC files while preserving the original outer file size.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


@dataclass(frozen=True)
class ChampionshipReferenceEvent:
    number: int
    title: str
    event_type: str
    reward: str


# Research/reference catalog used to locate localization and campaign source files.
# It is not treated as proof of the binary record layout.
CHAMPIONSHIP_REFERENCE_EVENTS: Tuple[ChampionshipReferenceEvent, ...] = (
    ChampionshipReferenceEvent(1, "National Forest Challenge", "Single Race", "National Forest"),
    ChampionshipReferenceEvent(2, "CL55 AMG Mediterranean Time Trial", "Circuit Time Trial", "Mercedes CL55 AMG"),
    ChampionshipReferenceEvent(3, "Ford TS50 Lap Knockout", "Lap Knockout", "Ford TS50"),
    ChampionshipReferenceEvent(4, "Lotus Elise Challenge Race", "Single Race", "Coastal Parklands II"),
    ChampionshipReferenceEvent(5, "National Forest Knockout", "Knockout Race", "None"),
    ChampionshipReferenceEvent(6, "Jaguar XKR Tournament", "Tournament", "Scenic Drive II"),
    ChampionshipReferenceEvent(7, "BMW M5 Autumn Hill Climb", "Single Race", "None"),
    ChampionshipReferenceEvent(8, "General Motors Time Trial", "Circuit Time Trial", "Island Outskirts II"),
    ChampionshipReferenceEvent(9, "U.K. vs Germany Tournament", "Tournament", "Rocky Canyons II"),
    ChampionshipReferenceEvent(10, "Point-to-Point Series", "Tournament", "None"),
    ChampionshipReferenceEvent(11, "Outback Time Trial", "Circuit Time Trial", "Outback"),
    ChampionshipReferenceEvent(12, "U.S. vs U.K. Knockout", "Knockout Race", "None"),
    ChampionshipReferenceEvent(13, "Calypso Coast Lap Knockout", "Lap Knockout", "None"),
    ChampionshipReferenceEvent(14, "Mediterranean Knockout", "Knockout Race", "Mediterranean Paradise II"),
    ChampionshipReferenceEvent(15, "Ferrari vs Ford Showdown", "Tournament", "None"),
    ChampionshipReferenceEvent(16, "Ferrari 360 Sprint", "Single Race", "Ferrari 360 Spider"),
    ChampionshipReferenceEvent(17, "V8 Multi-Track Knockout", "Knockout Race", "None"),
    ChampionshipReferenceEvent(18, "400 BHP Tournament", "Tournament", "Aston Martin V12 Vanquish"),
    ChampionshipReferenceEvent(19, "Convertible Cruise Race", "Single Race", "None"),
    ChampionshipReferenceEvent(20, "Aussie Rules Lap Knockout", "Lap Knockout", "None"),
    ChampionshipReferenceEvent(21, "Lamborghini Murcielago Race", "Single Race", "Lamborghini Murcielago"),
    ChampionshipReferenceEvent(22, "V10 Alpine Lap Knockout", "Lap Knockout", "Alpine Trail II"),
    ChampionshipReferenceEvent(23, "V12 Challenge Race", "Single Race", "None"),
    ChampionshipReferenceEvent(24, "Porsche Autumn Time Trial", "Circuit Time Trial", "Fall Winds II"),
    ChampionshipReferenceEvent(25, "Muscle Car Knockout", "Knockout Race", "Desert Heat II"),
    ChampionshipReferenceEvent(26, "Point-to-Point Knockout", "Knockout Race", "Porsche Carrera GT"),
    ChampionshipReferenceEvent(27, "Lamborghini Past vs Present", "Tournament", "Rocky Canyons"),
    ChampionshipReferenceEvent(28, "McLaren F1 Invitational Tournament", "Tournament", "Tropical Circuit II"),
    ChampionshipReferenceEvent(29, "Mercedes CLK-GTR Invitational Race", "Single Race", "Tropical Sunset / Tropical Circuit"),
    ChampionshipReferenceEvent(30, "McLaren F1 LM Endurance Race", "Single Race", "McLaren F1 LM"),
)


@dataclass(frozen=True)
class ReferenceStringMatch:
    event_number: int
    title: str
    offset: int
    encoding: str


@dataclass(frozen=True)
class EventPatchResult:
    source_path: str
    backup_path: str
    manifest_path: str
    decoded_offset: int
    value_type: str
    old_value: str
    new_value: str
    compressed: bool
    old_sha256: str
    new_sha256: str
    note: str = ""


_VALUE_FORMATS = {
    "u8": ("<B", 1),
    "u16": ("<H", 2),
    "u32": ("<I", 4),
    "s32": ("<i", 4),
    "float32": ("<f", 4),
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_reference_title_matches(data: bytes) -> List[ReferenceStringMatch]:
    """Find exact event-title strings in ASCII and UTF-16LE form."""
    matches: List[ReferenceStringMatch] = []
    lower = data.lower()
    for event in CHAMPIONSHIP_REFERENCE_EVENTS:
        ascii_needle = event.title.encode("ascii", "ignore")
        start = 0
        while ascii_needle:
            offset = lower.find(ascii_needle.lower(), start)
            if offset < 0:
                break
            matches.append(ReferenceStringMatch(event.number, event.title, offset, "ascii"))
            start = offset + 1

        utf16_needle = event.title.encode("utf-16le")
        start = 0
        while utf16_needle:
            offset = data.find(utf16_needle, start)
            if offset < 0:
                break
            matches.append(ReferenceStringMatch(event.number, event.title, offset, "utf-16le"))
            start = offset + 2
    matches.sort(key=lambda item: (item.offset, item.event_number, item.encoding))
    return matches


def _load_decoded(path: Path) -> Tuple[bytes, bytes, bool]:
    raw = path.read_bytes()
    if raw[:4] == b"COMP" or path.suffix.upper() == ".LZC":
        try:
            return raw, decompress_lzc_bytes(raw), True
        except Exception:
            if raw[:4] == b"COMP":
                raise
    return raw, raw, False


def _parse_value(text: str, value_type: str):
    value_type = value_type.lower()
    if value_type == "float32":
        return float(text.strip())
    return int(text.strip(), 0)


def _format_value(value, value_type: str) -> str:
    if value_type == "float32":
        return f"{float(value):.9g}"
    return f"{int(value)} (0x{int(value) & ((1 << (_VALUE_FORMATS[value_type][1] * 8)) - 1):0{_VALUE_FORMATS[value_type][1] * 2}X})"


def read_decoded_value(path: Path, decoded_offset: int, value_type: str) -> str:
    """Read a typed value at a decoded/raw file offset."""
    value_type = value_type.lower()
    if value_type not in _VALUE_FORMATS:
        raise ValueError(f"Unsupported value type: {value_type}")
    _raw, decoded, _compressed = _load_decoded(Path(path))
    fmt, size = _VALUE_FORMATS[value_type]
    if decoded_offset < 0 or decoded_offset + size > len(decoded):
        raise ValueError(f"Offset 0x{decoded_offset:X} is outside decoded size {len(decoded):,}.")
    value = struct.unpack_from(fmt, decoded, decoded_offset)[0]
    return _format_value(value, value_type)


def apply_event_probe_patch(
    path: Path,
    *,
    decoded_offset: int,
    value_type: str,
    expected_value: str,
    replacement_value: str,
    note: str = "",
) -> EventPatchResult:
    """Apply one guarded, same-size field experiment and retain an original backup."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    value_type = value_type.lower()
    if value_type not in _VALUE_FORMATS:
        raise ValueError(f"Unsupported value type: {value_type}")

    raw, decoded, compressed = _load_decoded(source)
    fmt, size = _VALUE_FORMATS[value_type]
    if decoded_offset < 0 or decoded_offset + size > len(decoded):
        raise ValueError(f"Offset 0x{decoded_offset:X} is outside decoded size {len(decoded):,}.")

    current = struct.unpack_from(fmt, decoded, decoded_offset)[0]
    expected = _parse_value(expected_value, value_type)
    replacement = _parse_value(replacement_value, value_type)
    if value_type == "float32":
        expected_bytes = struct.pack(fmt, expected)
        current_bytes = decoded[decoded_offset:decoded_offset + size]
        if current_bytes != expected_bytes:
            raise ValueError(
                f"Expected float32 {expected:g}, but decoded bytes currently read {_format_value(current, value_type)}."
            )
    elif current != expected:
        raise ValueError(f"Expected {_format_value(expected, value_type)}, but found {_format_value(current, value_type)}.")

    new_decoded = bytearray(decoded)
    struct.pack_into(fmt, new_decoded, decoded_offset, replacement)
    if compressed:
        new_raw = build_lzc_bytes(bytes(new_decoded), template=raw, preserve_template_size=True)
        if len(new_raw) != len(raw):
            raise ValueError(
                f"Recompressed LZC is {len(new_raw):,} bytes, not the original {len(raw):,}; patch was not written."
            )
        if decompress_lzc_bytes(new_raw) != bytes(new_decoded):
            raise RuntimeError("Post-compression verification failed; patch was not written.")
    else:
        new_raw = bytes(new_decoded)

    backup = Path(str(source) + ".championship.bak")
    if not backup.exists():
        shutil.copy2(source, backup)
    manifest = Path(str(source) + ".championship_patch.json")
    temp = Path(str(source) + ".championship.tmp")
    temp.write_bytes(new_raw)
    temp.replace(source)

    result = EventPatchResult(
        source_path=str(source),
        backup_path=str(backup),
        manifest_path=str(manifest),
        decoded_offset=decoded_offset,
        value_type=value_type,
        old_value=_format_value(current, value_type),
        new_value=_format_value(replacement, value_type),
        compressed=compressed,
        old_sha256=sha256_bytes(raw),
        new_sha256=sha256_bytes(new_raw),
        note=note.strip(),
    )
    payload = asdict(result)
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    payload["warning"] = "Binary field meaning is experimental until verified in game."
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return result


def restore_event_probe_backup(path: Path) -> Path:
    source = Path(path)
    backup = Path(str(source) + ".championship.bak")
    if not backup.is_file():
        raise FileNotFoundError(f"No Championship backup exists for {source}")
    temp = Path(str(source) + ".championship.restore.tmp")
    shutil.copy2(backup, temp)
    temp.replace(source)
    return backup
