#!/usr/bin/env python3
"""ISO9660 growth/relocation support for HP2 PS2 ISOs.

The HP2 retail NTSC-U layout places ``NFSHP2/ZZDATA.BIN`` immediately before
``SLUS_203.62`` and ``SYSTEM.CNF``.  Growing ZZDATA therefore cannot be handled
by merely extending the image tail: the live files that follow it must be moved
and their ISO9660 directory records rewritten.

This module implements two conservative strategies while keeping ZZDATA at its
original LBA:

* ``compact_tail_growth`` when ZZDATA is already the final live extent;
* ``relocate_regular_tail_files`` when every live extent after ZZDATA is a
  normal, single-extent, non-interleaved file.

Directories, multi-extent files, interleaved files, and partially-overlapping
extents are rejected.  Directory relocation would additionally require path-table and parent-directory work, which is intentionally outside this focused
HP2 implementation.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

SECTOR_SIZE = 2048
LogFn = Callable[[str], None]


def align_up(value: int, alignment: int = SECTOR_SIZE) -> int:
    return ((value + alignment - 1) // alignment) * alignment


def _sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_region(path: Path, offset: int, size: int, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        stream.seek(offset)
        remaining = size
        while remaining:
            chunk = stream.read(min(chunk_size, remaining))
            if not chunk:
                raise IOError(f"Unexpected EOF hashing {path} at 0x{stream.tell():X}.")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def _normalize_iso_path(path: str) -> str:
    return path.replace("\\", "/").strip("/").upper()


@dataclass(frozen=True)
class IsoTreeEntry:
    path: str
    name: str
    extent_lba: int
    size: int
    flags: int
    is_dir: bool
    record_offset: int
    file_unit_size: int = 0
    interleave_gap_size: int = 0

    @property
    def offset(self) -> int:
        return self.extent_lba * SECTOR_SIZE

    @property
    def allocated_end(self) -> int:
        return self.offset + align_up(self.size)

    @property
    def is_multi_extent(self) -> bool:
        return bool(self.flags & 0x80)


@dataclass
class TailGrowthAnalysis:
    iso_path: Path
    zzdata: IsoTreeEntry
    zdir: IsoTreeEntry
    volume_space_sectors: int
    image_size: int
    max_other_allocated_end: int
    tail_safe: bool
    relocation_safe: bool = False
    relocation_reason: str = ""
    blockers: list[IsoTreeEntry] = field(default_factory=list)

    @property
    def existing_tail_capacity(self) -> int:
        return max(0, self.image_size - self.zzdata.offset)

    @property
    def strategy(self) -> str:
        if self.tail_safe:
            return "compact_tail_growth"
        if self.relocation_safe:
            return "relocate_regular_tail_files"
        return "blocked"


@dataclass(frozen=True)
class RelocatedIsoExtent:
    paths: tuple[str, ...]
    old_lba: int
    new_lba: int
    size: int
    sha256: str


@dataclass
class TailGrowthResult:
    output_iso: Path
    old_zzdata_size: int
    new_zzdata_size: int
    old_iso_size: int
    new_iso_size: int
    volume_space_sectors: int
    zzdata_lba: int
    sha256: str
    strategy: str = "compact_tail_growth"
    relocated_extents: list[RelocatedIsoExtent] = field(default_factory=list)


@dataclass(frozen=True)
class _RelocationGroup:
    old_offset: int
    size: int
    entries: tuple[IsoTreeEntry, ...]

    @property
    def old_lba(self) -> int:
        return self.old_offset // SECTOR_SIZE

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(item.path for item in self.entries)


class PrimaryIso9660:
    def __init__(self, path: Path):
        self.path = path
        self._fh = path.open("rb")
        self.pvd_offset = 16 * SECTOR_SIZE
        self.volume_space_sectors = 0
        self.root_lba = 0
        self.root_size = 0
        try:
            self._read_pvd()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _read_pvd(self) -> None:
        self._fh.seek(self.pvd_offset)
        pvd = self._fh.read(SECTOR_SIZE)
        if len(pvd) != SECTOR_SIZE or pvd[0] != 1 or pvd[1:6] != b"CD001":
            raise ValueError("Primary ISO9660 volume descriptor was not found at sector 16.")
        self.volume_space_sectors = struct.unpack_from("<I", pvd, 80)[0]
        root = pvd[156:]
        if not root or root[0] < 34:
            raise ValueError("Primary ISO9660 root directory record is invalid.")
        self.root_lba = struct.unpack_from("<I", root, 2)[0]
        self.root_size = struct.unpack_from("<I", root, 10)[0]

    @staticmethod
    def _name(raw: bytes) -> str:
        if raw == b"\x00":
            return "."
        if raw == b"\x01":
            return ".."
        value = raw.decode("ascii", errors="replace")
        return value.split(";", 1)[0]

    def _directory_records(self, lba: int, size: int, parent_path: str) -> list[IsoTreeEntry]:
        base = lba * SECTOR_SIZE
        self._fh.seek(base)
        data = self._fh.read(size)
        entries: list[IsoTreeEntry] = []
        pos = 0
        while pos < len(data):
            length = data[pos]
            if length == 0:
                pos = ((pos // SECTOR_SIZE) + 1) * SECTOR_SIZE
                continue
            if length < 34 or pos + length > len(data):
                raise ValueError(f"Malformed ISO9660 directory record at 0x{base + pos:X}.")
            rec = data[pos:pos + length]
            extent = struct.unpack_from("<I", rec, 2)[0]
            data_len = struct.unpack_from("<I", rec, 10)[0]
            flags = rec[25]
            name_len = rec[32]
            name = self._name(rec[33:33 + name_len])
            if name not in (".", ".."):
                path = f"{parent_path}/{name}" if parent_path else name
                entries.append(
                    IsoTreeEntry(
                        path=path,
                        name=name,
                        extent_lba=extent,
                        size=data_len,
                        flags=flags,
                        is_dir=bool(flags & 0x02),
                        record_offset=base + pos,
                        file_unit_size=rec[26],
                        interleave_gap_size=rec[27],
                    )
                )
            pos += length
        return entries

    def walk(self) -> list[IsoTreeEntry]:
        result: list[IsoTreeEntry] = []
        pending: list[tuple[int, int, str]] = [(self.root_lba, self.root_size, "")]
        visited_dirs: set[tuple[int, int]] = set()
        while pending:
            lba, size, parent = pending.pop(0)
            key = (lba, size)
            if key in visited_dirs:
                continue
            visited_dirs.add(key)
            for entry in self._directory_records(lba, size, parent):
                result.append(entry)
                if entry.is_dir:
                    pending.append((entry.extent_lba, entry.size, entry.path))
        return result

    def find(self, path: str) -> IsoTreeEntry:
        wanted = _normalize_iso_path(path)
        for entry in self.walk():
            if _normalize_iso_path(entry.path) == wanted:
                return entry
        raise FileNotFoundError(path)


def _group_relocation_entries(entries: Sequence[IsoTreeEntry]) -> tuple[list[_RelocationGroup], str]:
    if not entries:
        return [], "No following live extents require relocation."

    grouped: dict[tuple[int, int], list[IsoTreeEntry]] = {}
    for item in entries:
        if item.is_dir:
            return [], f"Directory extent {item.path} follows ZZDATA; directory/path-table relocation is not implemented."
        if item.is_multi_extent:
            return [], f"Multi-extent file {item.path} follows ZZDATA; multi-extent relocation is not implemented."
        if item.file_unit_size or item.interleave_gap_size:
            return [], f"Interleaved file {item.path} follows ZZDATA; interleaved relocation is not implemented."
        if item.offset % SECTOR_SIZE:
            return [], f"File {item.path} has a non-sector-aligned extent."
        grouped.setdefault((item.offset, item.size), []).append(item)

    groups = [
        _RelocationGroup(old_offset=offset, size=size, entries=tuple(items))
        for (offset, size), items in grouped.items()
    ]
    groups.sort(key=lambda item: (item.old_offset, item.size))

    previous: Optional[_RelocationGroup] = None
    for current in groups:
        if previous is not None:
            previous_end = previous.old_offset + align_up(previous.size)
            if current.old_offset < previous_end:
                return [], (
                    "Live file extents after ZZDATA partially overlap: "
                    f"{previous.paths} and {current.paths}."
                )
        previous = current
    return groups, "All following live extents are relocatable regular files."


def analyze_hp2_tail_growth(iso_path: Path) -> TailGrowthAnalysis:
    with PrimaryIso9660(iso_path) as image:
        entries = image.walk()
        zzdata = next((item for item in entries if _normalize_iso_path(item.path) == "NFSHP2/ZZDATA.BIN"), None)
        zdir = next((item for item in entries if _normalize_iso_path(item.path) == "NFSHP2/ZDIR.BIN"), None)
        if zzdata is None or zdir is None:
            raise FileNotFoundError("NFSHP2/ZDIR.BIN or NFSHP2/ZZDATA.BIN is missing from the primary ISO9660 tree.")

        blockers = [
            item for item in entries
            if _normalize_iso_path(item.path) != _normalize_iso_path(zzdata.path)
            and item.offset >= zzdata.offset
            and item.allocated_end > zzdata.offset
        ]
        blockers.sort(key=lambda item: (item.offset, item.size, item.path.upper()))
        max_other = max(
            (item.allocated_end for item in entries if _normalize_iso_path(item.path) != _normalize_iso_path(zzdata.path)),
            default=0,
        )
        tail_safe = not blockers and zzdata.offset >= max_other
        _groups, relocation_reason = _group_relocation_entries(blockers)
        relocation_safe = tail_safe or bool(blockers and _groups)
        return TailGrowthAnalysis(
            iso_path=iso_path,
            zzdata=zzdata,
            zdir=zdir,
            volume_space_sectors=image.volume_space_sectors,
            image_size=iso_path.stat().st_size,
            max_other_allocated_end=max_other,
            tail_safe=tail_safe,
            relocation_safe=relocation_safe,
            relocation_reason=relocation_reason,
            blockers=blockers,
        )


def _copy_file(source: Path, target: Path, chunk_size: int = 16 * 1024 * 1024) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst, length=chunk_size)


def _copy_region(source, target, source_offset: int, target_offset: int, size: int, chunk_size: int = 4 * 1024 * 1024) -> None:
    source.seek(source_offset)
    target.seek(target_offset)
    remaining = size
    while remaining:
        chunk = source.read(min(chunk_size, remaining))
        if not chunk:
            raise IOError(f"Unexpected EOF reading source ISO at 0x{source.tell():X}.")
        target.write(chunk)
        remaining -= len(chunk)


def _copy_path_to_stream(path: Path, target, target_offset: int, chunk_size: int = 4 * 1024 * 1024) -> None:
    target.seek(target_offset)
    with path.open("rb") as source:
        shutil.copyfileobj(source, target, length=chunk_size)


def _patch_record_size(stream, record_offset: int, size: int) -> None:
    stream.seek(record_offset + 10)
    stream.write(struct.pack("<I", size))
    stream.write(struct.pack(">I", size))


def _patch_record_extent(stream, record_offset: int, extent_lba: int) -> None:
    stream.seek(record_offset + 2)
    stream.write(struct.pack("<I", extent_lba))
    stream.write(struct.pack(">I", extent_lba))


def _patch_volume_space_descriptors(stream, sectors: int) -> int:
    """Patch both-endian volume-space size in primary/supplementary descriptors."""

    patched = 0
    for lba in range(16, 16 + 64):
        offset = lba * SECTOR_SIZE
        stream.seek(offset)
        header = stream.read(7)
        if len(header) != 7:
            break
        descriptor_type = header[0]
        if header[1:6] != b"CD001":
            if lba == 16:
                raise ValueError("ISO9660 volume descriptor set was not found at sector 16.")
            break
        if descriptor_type in (1, 2):
            stream.seek(offset + 80)
            stream.write(struct.pack("<I", sectors))
            stream.write(struct.pack(">I", sectors))
            patched += 1
        if descriptor_type == 255:
            break
    return patched


def _select_group_replacement(
    group: _RelocationGroup,
    replacement_map: dict[str, Path],
) -> Optional[Path]:
    candidates = {
        replacement_map[_normalize_iso_path(entry.path)]
        for entry in group.entries
        if _normalize_iso_path(entry.path) in replacement_map
    }
    if not candidates:
        return None
    if len(candidates) > 1:
        hashes = {_sha256_file(path) for path in candidates}
        if len(hashes) > 1:
            raise RuntimeError(
                "Aliased ISO records resolve to different replacement files: "
                + ", ".join(str(path) for path in sorted(candidates))
            )
    return next(iter(candidates))


def build_tail_grown_hp2_iso(
    *,
    source_iso: Path,
    output_iso: Path,
    rebuilt_zdir: Path,
    rebuilt_zzdata: Optional[Path],
    archive_stream: Optional[tuple[int, Callable]] = None,
    extend_directory: bool = False,
    extra_replacements: Sequence[tuple[str, Path]] = (),
    log: Optional[LogFn] = None,
) -> TailGrowthResult:
    """Create an HP2 ISO with a growable ZZDATA and verified tail relocation.

    ZZDATA always retains its original LBA.  When regular files follow it, those
    files are copied to new sector-aligned extents after the enlarged archive,
    and every matching primary ISO9660 directory record is patched.
    """

    log = log or (lambda _message: None)
    source_iso = Path(source_iso)
    output_iso = Path(output_iso)
    rebuilt_zdir = Path(rebuilt_zdir)
    if (rebuilt_zzdata is None) == (archive_stream is None):
        raise ValueError("Provide either a rebuilt archive or a streaming writer.")
    if rebuilt_zzdata is not None:
        rebuilt_zzdata = Path(rebuilt_zzdata)
    if source_iso.resolve() == output_iso.resolve():
        raise RuntimeError("Growing ISO output must be a separate file from the source ISO.")

    analysis = analyze_hp2_tail_growth(source_iso)
    if not analysis.tail_safe and not analysis.relocation_safe:
        details = "\n".join(
            f"  {item.path}: LBA {item.extent_lba}, size {item.size:,}, flags=0x{item.flags:02X}"
            for item in analysis.blockers[:16]
        ) or f"Another live extent ends after ZZDATA starts (max end 0x{analysis.max_other_allocated_end:X})."
        raise RuntimeError(
            "The source ISO cannot use the supported growing-ZZDATA strategies.\n"
            f"ZZDATA starts at LBA {analysis.zzdata.extent_lba}.\n{details}\n\n"
            f"Reason: {analysis.relocation_reason}"
        )

    directory_size = rebuilt_zdir.stat().st_size
    if extend_directory:
        extra = directory_size - analysis.zdir.size
        if not archive_stream or not 0 < extra <= 240 or extra % 12:
            raise ValueError("Invalid number of additional geometry entries.")
    elif directory_size != analysis.zdir.size:
        raise RuntimeError(
            f"Rebuilt ZDIR must remain the original {analysis.zdir.size:,} bytes; got "
            f"{rebuilt_zdir.stat().st_size:,}."
        )

    with PrimaryIso9660(source_iso) as source_tree:
        source_entries = source_tree.walk()
        source_by_path = {_normalize_iso_path(item.path): item for item in source_entries}

    replacement_map: dict[str, Path] = {}
    for iso_path, replacement in extra_replacements:
        key = _normalize_iso_path(iso_path)
        if key not in source_by_path:
            raise FileNotFoundError(f"Extra ISO replacement path was not found: {iso_path}")
        replacement = Path(replacement)
        if not replacement.is_file():
            raise FileNotFoundError(replacement)
        expected = source_by_path[key].size
        actual = replacement.stat().st_size
        if actual != expected:
            raise RuntimeError(
                f"Extra ISO replacement {iso_path} must remain {expected:,} bytes; got {actual:,}."
            )
        replacement_map[key] = replacement

    relocation_groups: list[_RelocationGroup] = []
    if not analysis.tail_safe:
        relocation_groups, reason = _group_relocation_entries(analysis.blockers)
        if not relocation_groups:
            raise RuntimeError(f"Tail relocation planning failed: {reason}")

    new_zz_size = archive_stream[0] if archive_stream else rebuilt_zzdata.stat().st_size
    old_iso_size = source_iso.stat().st_size
    new_zz_end = analysis.zzdata.offset + align_up(new_zz_size)

    relocation_plan: list[tuple[_RelocationGroup, int, Optional[Path]]] = []
    cursor = new_zz_end
    for group in relocation_groups:
        cursor = align_up(cursor)
        replacement = _select_group_replacement(group, replacement_map)
        relocation_plan.append((group, cursor, replacement))
        cursor += align_up(group.size)

    new_image_size = max(old_iso_size, cursor if relocation_plan else new_zz_end)
    directory_offset = analysis.zdir.offset
    if extend_directory and directory_size > align_up(analysis.zdir.size):
        directory_offset = align_up(new_image_size)
        new_image_size = directory_offset + align_up(directory_size)
    new_volume_sectors = max(analysis.volume_space_sectors, align_up(new_image_size) // SECTOR_SIZE)
    final_size = max(new_image_size, new_volume_sectors * SECTOR_SIZE)
    strategy = analysis.strategy

    if relocation_plan:
        log(
            f"ISO growth strategy: relocate {len(relocation_plan)} regular tail extent(s); "
            f"ZZDATA remains at LBA {analysis.zzdata.extent_lba}."
        )
        for group, new_offset, replacement in relocation_plan:
            source_note = f" using {replacement}" if replacement else ""
            log(
                f"Relocation plan: {', '.join(group.paths)} | "
                f"LBA {group.old_lba} -> {new_offset // SECTOR_SIZE} | {group.size:,} bytes{source_note}"
            )
    else:
        log(f"ISO growth strategy: compact tail growth at ZZDATA LBA {analysis.zzdata.extent_lba}.")

    temp_iso = output_iso.with_suffix(output_iso.suffix + ".tmp")
    temp_iso.unlink(missing_ok=True)
    output_iso.parent.mkdir(parents=True, exist_ok=True)
    relocated_results: list[RelocatedIsoExtent] = []

    try:
        log(f"Copying source ISO to transactional output: {temp_iso}")
        if archive_stream:
            # The stream replaces the entire archive. Avoid a second full archive write.
            with source_iso.open("rb") as src, temp_iso.open("wb") as dst:
                _copy_region(src, dst, 0, 0, analysis.zzdata.offset)
                after = analysis.zzdata.offset + analysis.zzdata.size
                _copy_region(src, dst, after, after, old_iso_size - after)
        else:
            _copy_file(source_iso, temp_iso)

        with source_iso.open("rb") as original, temp_iso.open("r+b") as stream:
            # Stay in the existing sector allocation when possible, otherwise
            # relocate the expanded index after the archive and all tail files.
            _copy_path_to_stream(rebuilt_zdir, stream, directory_offset)
            if extend_directory:
                _patch_record_size(stream, analysis.zdir.record_offset, directory_size)
                _patch_record_extent(stream, analysis.zdir.record_offset, directory_offset // SECTOR_SIZE)

            # ZZDATA keeps its LBA and may overwrite the old tail-file locations.
            if archive_stream:
                stream.seek(analysis.zzdata.offset)
                archive_digest = archive_stream[1](original, stream)
                if stream.tell() != analysis.zzdata.offset + new_zz_size:
                    raise RuntimeError("Streamed archive length mismatch.")
            else:
                _copy_path_to_stream(rebuilt_zzdata, stream, analysis.zzdata.offset, chunk_size=16 * 1024 * 1024)
                archive_digest = _sha256_file(rebuilt_zzdata)
            pad = align_up(new_zz_size) - new_zz_size
            if pad:
                stream.seek(analysis.zzdata.offset + new_zz_size)
                stream.write(b"\x00" * pad)
            _patch_record_size(stream, analysis.zzdata.record_offset, new_zz_size)

            relocated_paths: set[str] = set()
            for group, new_offset, replacement in relocation_plan:
                if replacement is not None:
                    _copy_path_to_stream(replacement, stream, new_offset)
                    expected_hash = _sha256_file(replacement)
                else:
                    _copy_region(original, stream, group.old_offset, new_offset, group.size)
                    expected_hash = _sha256_region(source_iso, group.old_offset, group.size)
                padding = align_up(group.size) - group.size
                if padding:
                    stream.seek(new_offset + group.size)
                    stream.write(b"\x00" * padding)
                new_lba = new_offset // SECTOR_SIZE
                for entry in group.entries:
                    _patch_record_extent(stream, entry.record_offset, new_lba)
                    relocated_paths.add(_normalize_iso_path(entry.path))
                relocated_results.append(
                    RelocatedIsoExtent(
                        paths=group.paths,
                        old_lba=group.old_lba,
                        new_lba=new_lba,
                        size=group.size,
                        sha256=expected_hash,
                    )
                )

            # Same-size replacements not moved by the relocation plan.
            for key, replacement in replacement_map.items():
                if key in relocated_paths:
                    continue
                entry = source_by_path[key]
                _copy_path_to_stream(replacement, stream, entry.offset)
                log(f"Patched extra ISO file {entry.path} at unchanged LBA {entry.extent_lba}.")

            descriptor_count = _patch_volume_space_descriptors(stream, new_volume_sectors)
            if descriptor_count < 1:
                raise RuntimeError("No ISO9660 primary volume descriptor was patched.")

            stream.truncate(final_size)
            stream.flush()
            os.fsync(stream.fileno())

        # Reparse and validate before replacing any prior output file.
        with PrimaryIso9660(temp_iso) as rebuilt_tree:
            rebuilt_entry = rebuilt_tree.find("NFSHP2/ZZDATA.BIN")
            if rebuilt_entry.extent_lba != analysis.zzdata.extent_lba:
                raise RuntimeError("ZZDATA LBA changed unexpectedly during growing ISO build.")
            if rebuilt_entry.size != new_zz_size:
                raise RuntimeError(
                    f"Completed ISO reports ZZDATA size {rebuilt_entry.size:,}, expected {new_zz_size:,}."
                )
            if rebuilt_tree.volume_space_sectors != new_volume_sectors:
                raise RuntimeError("Completed ISO volume-space size did not persist.")

            for relocated in relocated_results:
                for path in relocated.paths:
                    item = rebuilt_tree.find(path)
                    if item.extent_lba != relocated.new_lba or item.size != relocated.size:
                        raise RuntimeError(
                            f"Relocated ISO record verification failed for {path}: "
                            f"LBA {item.extent_lba}, size {item.size:,}; expected "
                            f"LBA {relocated.new_lba}, size {relocated.size:,}."
                        )

        if _sha256_region(temp_iso, directory_offset, directory_size) != _sha256_file(rebuilt_zdir):
            raise RuntimeError("Completed ISO ZDIR bytes do not match the rebuilt ZDIR.")
        if _sha256_region(temp_iso, analysis.zzdata.offset, new_zz_size) != archive_digest:
            raise RuntimeError("Completed ISO ZZDATA bytes do not match the rebuilt archive.")

        for relocated in relocated_results:
            actual_hash = _sha256_region(temp_iso, relocated.new_lba * SECTOR_SIZE, relocated.size)
            if actual_hash != relocated.sha256:
                raise RuntimeError(
                    f"Relocated payload verification failed for {', '.join(relocated.paths)}."
                )

        for key, replacement in replacement_map.items():
            matching = [item for item in relocated_results if key in {_normalize_iso_path(p) for p in item.paths}]
            if matching:
                continue
            entry = source_by_path[key]
            if _sha256_region(temp_iso, entry.offset, entry.size) != _sha256_file(replacement):
                raise RuntimeError(f"Extra ISO replacement verification failed for {entry.path}.")

        output_hash = _sha256_file(temp_iso)
        os.replace(temp_iso, output_iso)
    except Exception:
        temp_iso.unlink(missing_ok=True)
        raise

    result = TailGrowthResult(
        output_iso=output_iso,
        old_zzdata_size=analysis.zzdata.size,
        new_zzdata_size=new_zz_size,
        old_iso_size=old_iso_size,
        new_iso_size=output_iso.stat().st_size,
        volume_space_sectors=new_volume_sectors,
        zzdata_lba=analysis.zzdata.extent_lba,
        sha256=output_hash,
        strategy=strategy,
        relocated_extents=relocated_results,
    )
    log(
        f"Growable ISO complete ({strategy}): ZZDATA {result.old_zzdata_size:,} -> "
        f"{result.new_zzdata_size:,}; ISO {result.old_iso_size:,} -> {result.new_iso_size:,} bytes; "
        f"relocated extents={len(result.relocated_extents)}."
    )
    return result
