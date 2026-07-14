#!/usr/bin/env python3
"""HP2 PS2 ZDIR helpers for deterministic ZZDATA entry resolution.

Hot Pursuit 2's old-format ZDIR table stores 12-byte records::

    uint32 name_hash
    uint32 local_sector
    int32  size

``local_sector`` is measured in 2048-byte sectors. The filename hash is the
EA/NFS ``33*x+c`` string hash seeded with ``0xFFFFFFFF``.

The old table does not store the original pathname or a unique entry ID. Most
paths resolve to one slot, but the retail archive can contain *mirrored* ZDIR
records: the same pathname hash, size, and byte-identical payload at more than
one sector. In that case there is no reliable basis for choosing only one
record. The safe same-size replacement strategy is to patch every verified
mirror so whichever duplicate the game resolves will contain the new data.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence

SECTOR_SIZE = 2048
HP2_ZDIR_RECORD_SIZE = 12


@dataclass(frozen=True)
class HP2ZDirEntry:
    index: int
    name_hash: int
    local_sector: int
    size: int

    @property
    def offset(self) -> int:
        return self.local_sector * SECTOR_SIZE


@dataclass(frozen=True)
class ResolvedZZDataEntry:
    archive_path: str
    name_hash: int
    zdir_index: int
    zzdata_offset: int
    size: int
    method: str = "zdir-path-hash"


def nfs_filename_hash(value: str, seed: int = 0xFFFFFFFF) -> int:
    """Return the filename hash used by Ekey's NFS.BIN.Tool."""

    result = seed & 0xFFFFFFFF
    for char in value:
        result = (33 * result + ord(char)) & 0xFFFFFFFF
    return result


def normalize_archive_path(relative_path: Path | str) -> str:
    """Convert an extracted-tree relative path to the path hashed by ZDIR.

    Ekey's HP2 unpacker writes entries below ``zzdata_extracted/ZZDATA``. The
    archive hashes paths below that synthetic ``ZZDATA`` directory, so the
    leading component must be removed.
    """

    if isinstance(relative_path, Path):
        parts = list(relative_path.parts)
    else:
        text = str(relative_path).replace("/", "\\")
        parts = [part for part in text.split("\\") if part not in {"", "."}]

    while parts and parts[0].upper() in {"ZZDATA", "ZZDATA0"}:
        parts.pop(0)
    if not parts:
        raise ValueError("Archive relative path is empty after removing the ZZDATA container folder.")
    return "\\".join(part.upper() for part in parts)


def parse_hp2_zdir_bytes(raw: bytes) -> List[HP2ZDirEntry]:
    if len(raw) % HP2_ZDIR_RECORD_SIZE:
        raise ValueError(
            f"HP2 ZDIR size {len(raw):,} is not divisible by {HP2_ZDIR_RECORD_SIZE}; "
            "this does not look like the old PS2 format."
        )
    entries: List[HP2ZDirEntry] = []
    for index, offset in enumerate(range(0, len(raw), HP2_ZDIR_RECORD_SIZE)):
        name_hash, local_sector, size = struct.unpack_from("<IIi", raw, offset)
        if size < 0:
            raise ValueError(f"HP2 ZDIR entry {index} has a negative size: {size}.")
        entries.append(HP2ZDirEntry(index, name_hash, local_sector, size))
    return entries


def parse_hp2_zdir(path: Path) -> List[HP2ZDirEntry]:
    return parse_hp2_zdir_bytes(path.read_bytes())


def entries_for_archive_path(entries: Sequence[HP2ZDirEntry], archive_path: str) -> List[HP2ZDirEntry]:
    target_hash = nfs_filename_hash(archive_path)
    return [entry for entry in entries if entry.name_hash == target_hash]


def resolve_zdir_entries(
    *,
    zdir_path: Path,
    zzdata_path: Path,
    extracted_relative_path: Path | str,
    expected_bytes: bytes,
    log: Optional[Callable[[str], None]] = None,
) -> List[ResolvedZZDataEntry]:
    """Resolve one extracted file to every verified original ZZDATA slot.

    The expected backup bytes are checked at every matching pathname-hash and
    size entry. A single match is the normal case. Multiple verified matches
    are treated as mirrored archive slots and returned together; callers must
    write the same replacement to all of them.
    """

    archive_path = normalize_archive_path(extracted_relative_path)
    target_hash = nfs_filename_hash(archive_path)
    entries = entries_for_archive_path(parse_hp2_zdir(zdir_path), archive_path)
    if log:
        log(
            f"  ZDIR path lookup: {archive_path} -> 0x{target_hash:08X}; "
            f"matching index entries={len(entries)}"
        )
    if not entries:
        raise LookupError(f"ZDIR has no entry for {archive_path} (hash 0x{target_hash:08X}).")

    size_matches = [entry for entry in entries if entry.size == len(expected_bytes)]
    if not size_matches:
        sizes = ", ".join(f"#{entry.index}={entry.size:,}" for entry in entries)
        raise RuntimeError(
            f"ZDIR found {archive_path}, but no entry has the expected {len(expected_bytes):,}-byte size. "
            f"Recorded sizes: {sizes}."
        )

    verified: List[HP2ZDirEntry] = []
    archive_size = zzdata_path.stat().st_size
    with zzdata_path.open("rb") as stream:
        for entry in size_matches:
            if entry.offset < 0 or entry.offset + entry.size > archive_size:
                continue
            stream.seek(entry.offset)
            if stream.read(entry.size) == expected_bytes:
                verified.append(entry)

    if not verified:
        candidates = ", ".join(f"#{entry.index}@0x{entry.offset:X}" for entry in size_matches)
        raise RuntimeError(
            f"ZDIR resolved {archive_path}, but the workspace .bak does not match the original bytes at "
            f"its archive slot(s): {candidates}. The backup may have been created after the file was already "
            "modified. Restore a clean extracted copy before patching the ISO."
        )

    # Ignore duplicate index records that point at the exact same physical
    # range. They are duplicate metadata, not separate payload mirrors.
    unique_by_range: dict[tuple[int, int], HP2ZDirEntry] = {}
    for entry in verified:
        unique_by_range.setdefault((entry.offset, entry.size), entry)
    verified = sorted(unique_by_range.values(), key=lambda item: (item.offset, item.index))

    method = "zdir-path-hash" if len(verified) == 1 else "zdir-verified-mirrors"
    if log:
        if len(verified) == 1:
            entry = verified[0]
            log(
                f"  resolved by ZDIR entry #{entry.index}: offset=0x{entry.offset:X}, "
                f"size={entry.size:,}"
            )
        else:
            candidates = ", ".join(f"#{entry.index}@0x{entry.offset:X}" for entry in verified)
            log(
                f"  ZDIR has {len(verified)} byte-identical verified mirror slots for {archive_path}: "
                f"{candidates}"
            )
            log(
                "  The old 12-byte ZDIR cannot distinguish which mirror the game selects; "
                "the same replacement will be written to every verified slot."
            )

    return [
        ResolvedZZDataEntry(
            archive_path=archive_path,
            name_hash=target_hash,
            zdir_index=entry.index,
            zzdata_offset=entry.offset,
            size=entry.size,
            method=method,
        )
        for entry in verified
    ]


def resolve_zdir_entry(
    *,
    zdir_path: Path,
    zzdata_path: Path,
    extracted_relative_path: Path | str,
    expected_bytes: bytes,
    log: Optional[Callable[[str], None]] = None,
) -> ResolvedZZDataEntry:
    """Compatibility helper for callers that require exactly one slot."""

    resolved = resolve_zdir_entries(
        zdir_path=zdir_path,
        zzdata_path=zzdata_path,
        extracted_relative_path=extracted_relative_path,
        expected_bytes=expected_bytes,
        log=log,
    )
    if len(resolved) != 1:
        candidates = ", ".join(f"#{item.zdir_index}@0x{item.zzdata_offset:X}" for item in resolved)
        raise RuntimeError(
            f"ZDIR contains multiple verified entries for {resolved[0].archive_path}: {candidates}. "
            "Use resolve_zdir_entries() and patch every verified mirror."
        )
    return resolved[0]
