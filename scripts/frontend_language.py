#!/usr/bin/env python3
"""Read and safely edit NFS HP2 PS2 frontend language tables.

The retail ``FE_*.BIN`` files use a fixed-size index followed by a NUL-terminated
CP1252 string pool. This module intentionally edits text in place only: a new
string must fit inside the existing slot so every localization ID and downstream
offset remains stable.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional, Tuple

COUNT_OFFSET = 0x54
FIRST_TABLE_OFFSET = 0x60


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class FrontendLanguageEntry:
    index: int
    string_id: int
    relative_offset: int
    absolute_offset: int
    slot_size: int
    text: str

    @property
    def max_encoded_bytes(self) -> int:
        return max(0, self.slot_size - 1)


@dataclass
class FrontendLanguageData:
    source_path: str
    raw_size: int
    count: int
    index_table_offset: int
    string_pool_offset: int
    sha256: str
    entries: Dict[int, FrontendLanguageEntry]

    def entry(self, string_id: int) -> FrontendLanguageEntry:
        try:
            return self.entries[int(string_id)]
        except KeyError as exc:
            raise KeyError(f"Localization ID {int(string_id)} was not found in {Path(self.source_path).name}.") from exc

    def text(self, string_id: int, default: str = "") -> str:
        item = self.entries.get(int(string_id))
        return item.text if item else default


@dataclass(frozen=True)
class FrontendLanguageChange:
    string_id: int
    absolute_offset: int
    slot_size: int
    old_text: str
    new_text: str


@dataclass(frozen=True)
class FrontendLanguageEditResult:
    source_path: str
    backup_path: str
    manifest_path: str
    old_sha256: str
    new_sha256: str
    changes: Tuple[FrontendLanguageChange, ...]


def parse_frontend_language_bytes(raw: bytes, *, source_path: str = "") -> FrontendLanguageData:
    if len(raw) < FIRST_TABLE_OFFSET + 16:
        raise ValueError("Frontend language file is too small.")
    count = struct.unpack_from("<I", raw, COUNT_OFFSET)[0]
    if count <= 0 or count > 100_000:
        raise ValueError(f"Implausible frontend language entry count: {count}.")

    # The first table has count+1 8-byte records. The localization index then
    # stores one initial pool offset followed by (ID, next pool offset) pairs.
    index_table_offset = FIRST_TABLE_OFFSET + (count + 1) * 8
    string_pool_offset = index_table_offset + count * 8 + 4
    if string_pool_offset >= len(raw):
        raise ValueError("Frontend language index points beyond the file.")

    # A 32-bit table marker/checksum precedes ``count`` pairs of
    # ``(string_id, pool_start_offset)``. The next pair's start offset is the
    # current entry's slot end.
    table_marker = struct.unpack_from("<I", raw, index_table_offset)[0]
    pairs = [
        struct.unpack_from("<II", raw, index_table_offset + 4 + index * 8)
        for index in range(count)
    ]
    if not pairs or pairs[0][1] != 0:
        raise ValueError("Frontend language string pool does not begin at offset zero.")

    pool_size = len(raw) - string_pool_offset
    distinct_offsets = sorted({offset for _string_id, offset in pairs if 0 <= offset <= pool_size})
    next_offset_by_start = {
        offset: (distinct_offsets[pos + 1] if pos + 1 < len(distinct_offsets) else pool_size)
        for pos, offset in enumerate(distinct_offsets)
    }
    entries: Dict[int, FrontendLanguageEntry] = {}
    for index, (string_id, start_offset) in enumerate(pairs):
        if start_offset not in next_offset_by_start:
            raise ValueError(f"Frontend language entry {index} has an invalid pool offset 0x{start_offset:X}.")
        end_offset = next_offset_by_start[start_offset]
        absolute = string_pool_offset + start_offset
        end = string_pool_offset + end_offset
        if absolute < string_pool_offset or end > len(raw):
            raise ValueError(f"Frontend language entry {index} points outside the string pool.")
        slot = raw[absolute:end]
        encoded = slot.split(b"\0", 1)[0]
        text = encoded.decode("cp1252", "replace")
        if string_id in entries:
            raise ValueError(f"Duplicate frontend localization ID {string_id}.")
        entries[string_id] = FrontendLanguageEntry(
            index=index,
            string_id=string_id,
            relative_offset=start_offset,
            absolute_offset=absolute,
            slot_size=end_offset - start_offset,
            text=text,
        )
    return FrontendLanguageData(
        source_path=source_path,
        raw_size=len(raw),
        count=count,
        index_table_offset=index_table_offset,
        string_pool_offset=string_pool_offset,
        sha256=sha256_bytes(raw),
        entries=entries,
    )


def parse_frontend_language_file(path: Path) -> FrontendLanguageData:
    path = Path(path)
    return parse_frontend_language_bytes(path.read_bytes(), source_path=str(path))


def discover_frontend_language(root: Path, language: str = "ENGLISH") -> Optional[Path]:
    root = Path(root)
    if not root.exists():
        return None
    wanted = f"FE_{language.upper()}.BIN"
    candidates = [p for p in root.rglob("*") if p.is_file() and p.name.upper() == wanted]
    candidates.sort(key=lambda p: ("LANGUAGES" not in {part.upper() for part in p.parts}, len(p.parts), str(p).upper()))
    return candidates[0] if candidates else None


def validate_replacements(data: FrontendLanguageData, replacements: Mapping[int, str]) -> Tuple[FrontendLanguageChange, ...]:
    changes = []
    for raw_id, new_text in replacements.items():
        string_id = int(raw_id)
        entry = data.entry(string_id)
        if "\x00" in new_text:
            raise ValueError(f"Localization ID {string_id} contains an embedded NUL character.")
        try:
            encoded = new_text.encode("cp1252")
        except UnicodeEncodeError as exc:
            raise ValueError(
                f"Localization ID {string_id} contains characters not supported by the game's CP1252 text encoding."
            ) from exc
        if len(encoded) > entry.max_encoded_bytes:
            raise ValueError(
                f"Localization ID {string_id} is too long: {len(encoded)} encoded byte(s), "
                f"maximum {entry.max_encoded_bytes}. Shorten it by {len(encoded) - entry.max_encoded_bytes} byte(s)."
            )
        if new_text != entry.text:
            changes.append(
                FrontendLanguageChange(
                    string_id=string_id,
                    absolute_offset=entry.absolute_offset,
                    slot_size=entry.slot_size,
                    old_text=entry.text,
                    new_text=new_text,
                )
            )
    return tuple(changes)


def build_edited_language_bytes(raw: bytes, replacements: Mapping[int, str]) -> Tuple[bytes, Tuple[FrontendLanguageChange, ...]]:
    data = parse_frontend_language_bytes(raw)
    changes = validate_replacements(data, replacements)
    edited = bytearray(raw)
    for change in changes:
        entry = data.entry(change.string_id)
        encoded = change.new_text.encode("cp1252")
        slot = encoded + b"\0" + b"\0" * (entry.slot_size - len(encoded) - 1)
        edited[entry.absolute_offset : entry.absolute_offset + entry.slot_size] = slot
    verified = parse_frontend_language_bytes(bytes(edited))
    for string_id, expected in replacements.items():
        if verified.entry(int(string_id)).text != expected:
            raise ValueError(f"Post-write verification failed for localization ID {int(string_id)}.")
    if len(edited) != len(raw):
        raise ValueError("Frontend language edit unexpectedly changed file size.")
    return bytes(edited), changes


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


def apply_frontend_language_edit(
    path: Path,
    replacements: Mapping[int, str],
    *,
    expected_sha256: str = "",
    note: str = "Championship localization edit",
) -> FrontendLanguageEditResult:
    path = Path(path)
    raw = path.read_bytes()
    old_sha = sha256_bytes(raw)
    if expected_sha256 and old_sha.lower() != expected_sha256.lower():
        raise ValueError("The language file changed after it was loaded. Reload it before saving.")
    edited, changes = build_edited_language_bytes(raw, replacements)
    if not changes:
        raise ValueError("No localization text changed.")

    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    _atomic_write(path, edited)
    saved = path.read_bytes()
    if saved != edited:
        raise ValueError("Saved frontend language file does not match the verified edited bytes.")
    new_sha = sha256_bytes(saved)

    manifest_path = path.with_name(path.name + ".championship_language_manifest.json")
    manifest = {
        "format_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "note": note,
        "source_path": str(path),
        "backup_path": str(backup),
        "old_sha256": old_sha,
        "new_sha256": new_sha,
        "file_size": len(saved),
        "changes": [change.__dict__ for change in changes],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return FrontendLanguageEditResult(
        source_path=str(path),
        backup_path=str(backup),
        manifest_path=str(manifest_path),
        old_sha256=old_sha,
        new_sha256=new_sha,
        changes=changes,
    )


def restore_frontend_language_backup(path: Path) -> Path:
    path = Path(path)
    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.is_file():
        raise FileNotFoundError(f"No language backup exists at {backup}.")
    restored = backup.read_bytes()
    parse_frontend_language_bytes(restored, source_path=str(backup))
    _atomic_write(path, restored)
    if path.read_bytes() != restored:
        raise ValueError("Language backup restore verification failed.")
    return backup
