#!/usr/bin/env python3
"""Rebuild HP2 PS2's old-format ZDIR/ZZDATA pair with growable entries.

The retail Hot Pursuit 2 PS2 archive uses a 12-byte ZDIR record::

    uint32 name_hash
    uint32 local_sector
    int32  payload_size

ZZDATA is a concatenation of payloads aligned to 2048-byte sectors.  Unlike
same-size Fast Test patching, this module rewrites every entry offset after a
replacement grows or shrinks.  Unmodified and unknown payloads are copied
byte-for-byte from the original archive; only workspace files with a clean
``.bak`` baseline are eligible replacements.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from zzdata_index import (
    HP2ZDirEntry,
    HP2_ZDIR_RECORD_SIZE,
    SECTOR_SIZE,
    normalize_archive_path,
    parse_hp2_zdir,
    resolve_zdir_entries,
)

LogFn = Callable[[str], None]


def _noop(_message: str) -> None:
    return


def align_up(value: int, alignment: int = SECTOR_SIZE) -> int:
    if alignment <= 0:
        raise ValueError("alignment must be positive")
    return ((value + alignment - 1) // alignment) * alignment


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class WorkspaceReplacement:
    relative_path: Path
    current_path: Path
    backup_path: Path

    @property
    def archive_path(self) -> str:
        return normalize_archive_path(self.relative_path)

    @property
    def old_size(self) -> int:
        return self.backup_path.stat().st_size

    @property
    def new_size(self) -> int:
        return self.current_path.stat().st_size


@dataclass(frozen=True)
class PhysicalRange:
    old_offset: int
    old_size: int
    entry_indices: tuple[int, ...]

    @property
    def old_end(self) -> int:
        return self.old_offset + self.old_size


@dataclass(frozen=True)
class RebuiltRange:
    old_offset: int
    old_size: int
    new_offset: int
    new_size: int
    entry_indices: tuple[int, ...]
    replacement_paths: tuple[str, ...] = ()


@dataclass
class GrowingArchiveResult:
    output_zdir: Path
    output_zzdata: Path
    original_zzdata_size: int
    rebuilt_zzdata_size: int
    entry_count: int
    unique_payload_count: int
    modified_workspace_files: int
    replaced_physical_ranges: int
    ranges: list[RebuiltRange] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def growth_bytes(self) -> int:
        return self.rebuilt_zzdata_size - self.original_zzdata_size


BASELINE_SUFFIXES = (
    ".bak",
    ".championship_editor.bak",
    ".championship_event.bak",
)


def _baseline_for(path: Path) -> Optional[Path]:
    standard = Path(str(path) + ".bak")
    if standard.is_file():
        return standard
    for suffix in BASELINE_SUFFIXES[1:]:
        candidate = Path(str(path) + suffix)
        if candidate.is_file():
            return candidate
    return None


def discover_workspace_replacements(
    extracted_root: Path,
    *,
    supported_predicate: Optional[Callable[[Path], bool]] = None,
) -> list[WorkspaceReplacement]:
    """Return changed workspace files that have an original backup baseline."""

    replacements: list[WorkspaceReplacement] = []
    for current in extracted_root.rglob("*"):
        if not current.is_file():
            continue
        upper_name = current.name.upper()
        if upper_name.endswith(".BAK") or ".BAK." in upper_name:
            continue
        if supported_predicate is not None and not supported_predicate(current):
            continue
        backup = _baseline_for(current)
        if backup is None:
            continue
        if current.read_bytes() == backup.read_bytes():
            continue
        replacements.append(
            WorkspaceReplacement(
                relative_path=current.relative_to(extracted_root),
                current_path=current,
                backup_path=backup,
            )
        )
    replacements.sort(key=lambda item: str(item.relative_path).upper())
    return replacements


def _group_physical_ranges(entries: Sequence[HP2ZDirEntry], archive_size: int) -> list[PhysicalRange]:
    grouped: dict[tuple[int, int], list[int]] = {}
    for entry in entries:
        if entry.size < 0:
            raise ValueError(f"ZDIR entry #{entry.index} has negative size {entry.size}.")
        if entry.size == 0:
            continue
        if entry.offset < 0 or entry.offset + entry.size > archive_size:
            raise ValueError(
                f"ZDIR entry #{entry.index} points outside ZZDATA: "
                f"offset=0x{entry.offset:X}, size={entry.size:,}, archive={archive_size:,}."
            )
        if entry.offset % SECTOR_SIZE:
            raise ValueError(
                f"ZDIR entry #{entry.index} is not sector aligned: offset=0x{entry.offset:X}."
            )
        grouped.setdefault((entry.offset, entry.size), []).append(entry.index)

    ranges = [
        PhysicalRange(offset, size, tuple(indices))
        for (offset, size), indices in grouped.items()
    ]
    ranges.sort(key=lambda item: (item.old_offset, item.old_size))

    previous: Optional[PhysicalRange] = None
    for current in ranges:
        if previous is not None and current.old_offset < previous.old_end:
            raise RuntimeError(
                "ZZDATA contains partially overlapping physical ranges, which the experimental growable "
                "repacker will not rewrite without a game-specific alias rule. "
                f"Previous=0x{previous.old_offset:X}+{previous.old_size:,}; "
                f"current=0x{current.old_offset:X}+{current.old_size:,}."
            )
        previous = current
    return ranges


def _write_padding(stream, target_offset: int) -> None:
    current = stream.tell()
    if current > target_offset:
        raise RuntimeError(f"Internal layout error: output cursor {current} passed target {target_offset}.")
    remaining = target_offset - current
    zero = b"\x00" * min(SECTOR_SIZE, max(1, remaining))
    while remaining:
        chunk = min(remaining, len(zero))
        stream.write(zero[:chunk])
        remaining -= chunk


def _copy_range(source, target, start: int, length: int, chunk_size: int = 4 * 1024 * 1024) -> None:
    if length <= 0:
        return
    source.seek(start)
    remaining = length
    while remaining:
        chunk = source.read(min(chunk_size, remaining))
        if not chunk:
            raise IOError(f"Unexpected EOF copying original ZZDATA at 0x{source.tell():X}.")
        target.write(chunk)
        remaining -= len(chunk)


def build_growing_hp2_archive(
    *,
    original_zdir: Path,
    original_zzdata: Path,
    output_zdir: Path,
    output_zzdata: Path,
    replacements: Iterable[WorkspaceReplacement],
    log: Optional[LogFn] = None,
) -> GrowingArchiveResult:
    """Build a new old-format ZDIR/ZZDATA pair with rewritten offsets.

    All ZDIR records, including duplicate metadata records and unknown hashes,
    remain in their original order. Exact physical aliases continue sharing one
    payload. Separate mirrored ranges remain separate ranges and receive the
    same replacement when they resolve to the same workspace path.
    """

    log = log or _noop
    entries = parse_hp2_zdir(original_zdir)
    archive_size = original_zzdata.stat().st_size
    ranges = _group_physical_ranges(entries, archive_size)
    range_by_key = {(item.old_offset, item.old_size): item for item in ranges}

    replacement_data: dict[tuple[int, int], bytes] = {}
    replacement_paths: dict[tuple[int, int], set[str]] = {}
    replacement_list = list(replacements)
    if not replacement_list:
        raise RuntimeError(
            "There are no modified workspace files with clean .bak baselines to rebuild into ZZDATA."
        )

    log(f"HP2 growable archive rebuild: {len(entries):,} ZDIR records, {len(ranges):,} unique payload ranges.")
    for item in replacement_list:
        old_bytes = item.backup_path.read_bytes()
        new_bytes = item.current_path.read_bytes()
        if old_bytes == new_bytes:
            continue
        log(
            f"Replacement {item.archive_path}: {len(old_bytes):,} -> {len(new_bytes):,} bytes "
            f"({len(new_bytes) - len(old_bytes):+,})"
        )
        resolved = resolve_zdir_entries(
            zdir_path=original_zdir,
            zzdata_path=original_zzdata,
            extracted_relative_path=item.relative_path,
            expected_bytes=old_bytes,
            log=log,
        )
        for slot in resolved:
            key = (slot.zzdata_offset, slot.size)
            if key not in range_by_key:
                raise RuntimeError(
                    f"Resolved archive range 0x{slot.zzdata_offset:X}+{slot.size:,} is not present in the "
                    "physical range inventory."
                )
            existing = replacement_data.get(key)
            if existing is not None and existing != new_bytes:
                paths = sorted(replacement_paths.get(key, set()))
                raise RuntimeError(
                    "Two workspace files resolve to the same physical ZZDATA payload but contain different "
                    f"replacement bytes: {paths + [item.archive_path]}."
                )
            replacement_data[key] = new_bytes
            replacement_paths.setdefault(key, set()).add(item.archive_path)

    output_zdir.parent.mkdir(parents=True, exist_ok=True)
    output_zzdata.parent.mkdir(parents=True, exist_ok=True)
    temp_zzdata = output_zzdata.with_suffix(output_zzdata.suffix + ".tmp")
    temp_zdir = output_zdir.with_suffix(output_zdir.suffix + ".tmp")
    temp_zzdata.unlink(missing_ok=True)
    temp_zdir.unlink(missing_ok=True)

    rebuilt_ranges: list[RebuiltRange] = []
    key_to_new: dict[tuple[int, int], tuple[int, int]] = {}

    try:
        with original_zzdata.open("rb") as source, temp_zzdata.open("wb") as target:
            if ranges:
                first = ranges[0]
                _copy_range(source, target, 0, first.old_offset)

            for index, physical in enumerate(ranges):
                if target.tell() % SECTOR_SIZE:
                    _write_padding(target, align_up(target.tell()))
                new_offset = target.tell()
                key = (physical.old_offset, physical.old_size)
                payload = replacement_data.get(key)
                if payload is None:
                    source.seek(physical.old_offset)
                    payload = source.read(physical.old_size)
                    if len(payload) != physical.old_size:
                        raise IOError(f"Could not read original payload at 0x{physical.old_offset:X}.")
                target.write(payload)
                new_size = len(payload)
                _write_padding(target, align_up(target.tell()))

                # Preserve any whole unreferenced sectors between this payload's
                # normal alignment boundary and the next indexed payload.
                old_aligned_end = align_up(physical.old_end)
                next_old_offset = ranges[index + 1].old_offset if index + 1 < len(ranges) else archive_size
                if next_old_offset < old_aligned_end:
                    raise RuntimeError("Internal overlap detected while preserving ZZDATA gaps.")
                _copy_range(source, target, old_aligned_end, next_old_offset - old_aligned_end)

                rebuilt = RebuiltRange(
                    old_offset=physical.old_offset,
                    old_size=physical.old_size,
                    new_offset=new_offset,
                    new_size=new_size,
                    entry_indices=physical.entry_indices,
                    replacement_paths=tuple(sorted(replacement_paths.get(key, set()))),
                )
                rebuilt_ranges.append(rebuilt)
                key_to_new[key] = (new_offset, new_size)

            if not ranges:
                _copy_range(source, target, 0, archive_size)

        # Recreate the original 12-byte table in original record order.
        zdir_out = bytearray(len(entries) * HP2_ZDIR_RECORD_SIZE)
        for entry in entries:
            if entry.size == 0:
                new_sector = entry.local_sector
                new_size = 0
            else:
                new_offset, new_size = key_to_new[(entry.offset, entry.size)]
                if new_offset % SECTOR_SIZE:
                    raise RuntimeError("Rebuilt payload is not sector aligned.")
                new_sector = new_offset // SECTOR_SIZE
            struct.pack_into(
                "<IIi",
                zdir_out,
                entry.index * HP2_ZDIR_RECORD_SIZE,
                entry.name_hash,
                new_sector,
                new_size,
            )
        temp_zdir.write_bytes(zdir_out)

        # Full structural and byte verification against the newly written pair.
        rebuilt_entries = parse_hp2_zdir(temp_zdir)
        rebuilt_size = temp_zzdata.stat().st_size
        with temp_zzdata.open("rb") as rebuilt_stream, original_zzdata.open("rb") as original_stream:
            for old_range, new_range in zip(ranges, rebuilt_ranges):
                expected = replacement_data.get((old_range.old_offset, old_range.old_size))
                if expected is None:
                    original_stream.seek(old_range.old_offset)
                    expected = original_stream.read(old_range.old_size)
                rebuilt_stream.seek(new_range.new_offset)
                actual = rebuilt_stream.read(new_range.new_size)
                if actual != expected:
                    raise RuntimeError(
                        f"Rebuilt payload verification failed at new offset 0x{new_range.new_offset:X}."
                    )
            for entry in rebuilt_entries:
                if entry.size and entry.offset + entry.size > rebuilt_size:
                    raise RuntimeError(
                        f"Rebuilt ZDIR entry #{entry.index} points outside new ZZDATA."
                    )

        os.replace(temp_zzdata, output_zzdata)
        os.replace(temp_zdir, output_zdir)
    except Exception:
        temp_zzdata.unlink(missing_ok=True)
        temp_zdir.unlink(missing_ok=True)
        raise

    replaced_ranges = sum(1 for item in rebuilt_ranges if item.replacement_paths)
    result = GrowingArchiveResult(
        output_zdir=output_zdir,
        output_zzdata=output_zzdata,
        original_zzdata_size=archive_size,
        rebuilt_zzdata_size=output_zzdata.stat().st_size,
        entry_count=len(entries),
        unique_payload_count=len(ranges),
        modified_workspace_files=len(replacement_list),
        replaced_physical_ranges=replaced_ranges,
        ranges=rebuilt_ranges,
    )
    log(
        f"Growable ZZDATA rebuilt: {archive_size:,} -> {result.rebuilt_zzdata_size:,} bytes "
        f"({result.growth_bytes:+,}); ZDIR remains {output_zdir.stat().st_size:,} bytes."
    )
    log(f"Archive SHA-256: {sha256_file(output_zzdata)}")
    return result


def validate_workspace_lzc_pairs(
    replacements: Sequence[WorkspaceReplacement],
    *,
    log: Optional[LogFn] = None,
) -> None:
    """Require known compressed/raw sibling pairs to decode identically.

    HP2 PS2 commonly stores both a compressed LZC and its decoded BIN/BUN. A
    growing archive must never solve a size problem by allowing those siblings
    to drift apart. This validates both the current files and, when available,
    their clean backup baselines.
    """

    from ea_comp_lzc import decompress_lzc_bytes

    log = log or _noop
    pair_names = {
        "GEOMETRY.LZC": "GEOMETRY.BIN",
        "GLOBALB.LZC": "GLOBALB.BUN",
        "FRONTB.LZC": "FRONTB.BUN",
        "INGAMEB.LZC": "INGAMEB.BUN",
    }
    directories = {item.current_path.parent for item in replacements}
    for directory in sorted(directories, key=lambda value: str(value).upper()):
        for lzc_name, raw_name in pair_names.items():
            lzc = directory / lzc_name
            raw = directory / raw_name
            if not lzc.exists() and not raw.exists():
                continue
            if not lzc.is_file() or not raw.is_file():
                raise RuntimeError(
                    f"Required HP2 pair is incomplete in {directory}: expected both {lzc_name} and {raw_name}."
                )
            decoded = decompress_lzc_bytes(lzc.read_bytes())
            raw_bytes = raw.read_bytes()
            if decoded != raw_bytes:
                raise RuntimeError(
                    "HP2 compressed/raw pair mismatch before growable archive rebuild:\n"
                    f"  {lzc}\n  {raw}\n"
                    f"Decoded LZC: {len(decoded):,} bytes\n"
                    f"Raw sibling: {len(raw_bytes):,} bytes\n\n"
                    "Save or regenerate the pair so decompress(LZC) is byte-identical to BIN/BUN."
                )
            log(
                f"PASS synchronized pair: {lzc.name} -> {raw.name} "
                f"({len(raw_bytes):,} decoded bytes)"
            )

            lzc_backup = _baseline_for(lzc)
            raw_backup = _baseline_for(raw)
            if lzc_backup is not None and raw_backup is not None:
                baseline_decoded = decompress_lzc_bytes(lzc_backup.read_bytes())
                baseline_raw = raw_backup.read_bytes()
                if baseline_decoded != baseline_raw:
                    raise RuntimeError(
                        "Clean HP2 backup pair is not synchronized:\n"
                        f"  {lzc_backup}\n  {raw_backup}\n"
                        "Restore both siblings from the same clean extraction before rebuilding ZZDATA."
                    )
