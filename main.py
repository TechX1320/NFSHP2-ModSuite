#!/usr/bin/env python3
"""
NFS Hot Pursuit 2 PS2 Mod Suite

Open a clean ISO directly, save individual files into its local edit cache,
then save a separate working ISO. Legacy full extraction remains optional.

The built-in LZC codec implements HP2's EA COMP stream. QuickBMS, pyBIG,
NFS.Packer, and CD/DVDGen are not required for the recommended path.

Use 64-bit Python 3.11+ or newer. Keep an untouched original ISO.
"""

from __future__ import annotations

import argparse
import json
import hashlib
import os
import queue
import re
import shutil
import shlex
import struct
import subprocess
import sys
import tempfile
import time
from datetime import datetime
import wave
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

# Project layout policy: main.py is the only Python file in the suite root.
# All implementation modules live under scripts/. Add that folder to the
# import path before importing the application modules.
SUITE_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = SUITE_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from texture_editor import HP2TextureEditorFrame
from frontend_language_editor_ui import FrontendLanguageEditorFrame
from track_extractor import TrackExtractorFrame
from car_geometry import CarGeometryExplorerFrame
from traffic_unlocker import TrafficUnlockerDialog, HAS_SLUS_CATALOG
from direct_workbench import DirectWorkbench
from direct_iso import SLUS
from unknown_recovery import recover_known_unknown_files, recovery_summary
from championship_explorer import ChampionshipEventExplorerFrame
from hot_pursuit_explorer import HotPursuitEventExplorerFrame
from mod_patch_ui import CreatePatchDialog, ImportPatchDialog
from zzdata_index import resolve_zdir_entries
from hp2_growing_archive import (
    build_growing_hp2_archive,
    discover_workspace_replacements,
    validate_workspace_lzc_pairs,
)
from iso9660_tail_growth import analyze_hp2_tail_growth, build_tail_grown_hp2_iso
from help_dialogs import show_about_dialog, show_user_guide_dialog
from app_metadata import APP_NAME, APP_VERSION
from app_paths import (
    BUNDLED_TOOLS_DIR,
    LOG_DIR,
    RESOURCE_ROOT,
    SETTINGS_FILE,
    USER_TOOLS_DIR,
    WORKSPACE_DIR,
    ensure_user_directories,
    load_settings as load_app_settings,
    save_settings as save_app_settings,
    tool_search_roots,
)
from globalb_pair import (
    pair_revision,
    compare_globalb_pair,
    resolve_globalb_pair_paths,
    save_synchronized_globalb_pair,
)

from ea_comp_lzc import (
    decompress_lzc_bytes,
    pack_lzc_file as native_pack_lzc_file,
    parse_lzc_header as native_parse_lzc_header,
)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
except Exception:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None


TOOLS_DIR = BUNDLED_TOOLS_DIR
SECTOR_SIZE = 2048
RECORD_SIZE = 0x560
GEOM_PATH_RE = re.compile(rb"CARS[\\/][A-Za-z0-9_]+[\\/]GEOMETRY\.BIN", re.I)
FAST_MANIFEST_FORMAT_VERSION = 3


class NothingToPatchError(RuntimeError):
    """Friendly non-failure state used when every tracked file is stock."""


def canonical_path_key(path: Path) -> str:
    """Return a stable settings key for a filesystem path."""

    try:
        resolved = path.expanduser().resolve(strict=False)
    except Exception:
        resolved = path.expanduser().absolute()
    return os.path.normcase(str(resolved))


def normalize_workspace_selection(selected: Path) -> Path:
    """Resolve a user-selected workspace child back to the workspace root.

    Users commonly select ``zzdata_extracted`` or its inner ``ZZDATA`` folder
    because that is where their edits live.  The workbench, however, stores
    build output and ISO archives beside that folder.  Accept either selection
    and normalize it to the parent workspace instead of silently showing an
    empty file browser.
    """

    path = selected.expanduser().resolve(strict=False)

    for candidate in (path, *path.parents):
        if candidate.name.lower() == "zzdata_extracted":
            return candidate.parent

    # A conventional workspace root contains one or more of these siblings.
    if (path / "zzdata_extracted").is_dir() or (path / "iso_archives").is_dir() or (path / "build").is_dir():
        return path

    return path


def find_workspace_extracted_root(workspace: Optional[Path]) -> Optional[Path]:
    """Find an already-unpacked ZZDATA tree for a workspace-like path."""

    if workspace is None:
        return None

    path = workspace.expanduser().resolve(strict=False)
    candidates = [
        path / "zzdata_extracted",
        path,
    ]

    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if candidate.name.lower() == "zzdata_extracted":
            return candidate
        # Some older/manual layouts point the workspace directly at a flat
        # extracted tree.  Recognize those without requiring a re-unpack.
        child_names = {child.name.upper() for child in candidate.iterdir() if child.is_dir()}
        if child_names.intersection({"ZZDATA", "GLOBAL", "FRONTEND", "INGAME", "CARS", "__UNKNOWN"}):
            return candidate

    return None


# ---------------------------
# Basic binary helpers
# ---------------------------

def read_c_string(data: bytes | bytearray, offset: int, max_len: int) -> str:
    raw = bytes(data[offset: offset + max_len])
    raw = raw.split(b"\x00", 1)[0]
    return raw.decode("ascii", errors="replace")


def write_c_string(data: bytearray, offset: int, max_len: int, value: str) -> None:
    encoded = value.encode("ascii", errors="strict")
    if len(encoded) >= max_len:
        raise ValueError(f"String is too long: max {max_len - 1} ASCII chars")
    data[offset: offset + max_len] = b"\x00" * max_len
    data[offset: offset + len(encoded)] = encoded


def read_f32(data: bytes | bytearray, offset: int) -> float:
    return struct.unpack_from("<f", data, offset)[0]


def write_f32(data: bytearray, offset: int, value: float) -> None:
    struct.pack_into("<f", data, offset, float(value))


def read_u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def write_u32(data: bytearray, offset: int, value: int) -> None:
    if value < 0 or value > 0xFFFFFFFF:
        raise ValueError("u32 out of range")
    struct.pack_into("<I", data, offset, int(value))


def read_u8(data: bytes | bytearray, offset: int) -> int:
    return int(data[offset])


def write_u8(data: bytearray, offset: int, value: int) -> None:
    if value < 0 or value > 0xFF:
        raise ValueError("u8 out of range")
    data[offset] = int(value)


def hexdump(data: bytes | bytearray, start: int, length: int = 0x160, width: int = 16) -> str:
    out: List[str] = []
    end = min(len(data), start + length)
    for pos in range(start, end, width):
        chunk = bytes(data[pos: pos + width])
        hx = " ".join(f"{b:02X}" for b in chunk)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append(f"{pos:08X}  {hx:<{width * 3}}  {asc}")
    return "\n".join(out)


def copy_file_chunked(src: Path, dst: Path, chunk_size: int = 16 * 1024 * 1024) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as fin, dst.open("wb") as fout:
        while True:
            chunk = fin.read(chunk_size)
            if not chunk:
                break
            fout.write(chunk)


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_file_range(path: Path, offset: int, size: int, chunk_size: int = 8 * 1024 * 1024) -> str:
    """Hash exactly one byte range from a file without loading it all into memory."""
    if offset < 0 or size < 0:
        raise ValueError("offset and size must be non-negative")
    h = hashlib.sha256()
    remaining = size
    with path.open("rb") as f:
        f.seek(offset)
        while remaining:
            chunk = f.read(min(chunk_size, remaining))
            if not chunk:
                raise IOError(f"Unexpected EOF hashing {path} at offset 0x{f.tell():X}")
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def move_existing_directory_to_timestamped_backup(path: Path, log: Callable[[str], None]) -> Optional[Path]:
    """Move an existing extraction tree aside so a new unpack cannot reuse stale files."""
    if not path.exists():
        return None
    if not any(path.iterdir()):
        path.rmdir()
        return None

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = path.with_name(f"{path.name}_backup_{stamp}")
    backup = base
    counter = 2
    while backup.exists():
        backup = path.with_name(f"{base.name}_{counter}")
        counter += 1
    shutil.move(str(path), str(backup))
    log(f"Moved previous extraction tree aside to prevent stale files: {backup}")
    return backup


def files_differ(a: Path, b: Path) -> bool:
    if not a.exists() or not b.exists():
        return True
    if a.stat().st_size != b.stat().st_size:
        return True
    with a.open("rb") as fa, b.open("rb") as fb:
        while True:
            ca = fa.read(1024 * 1024)
            cb = fb.read(1024 * 1024)
            if ca != cb:
                return True
            if not ca:
                return False


def path_is_within(path: Path, root: Path) -> bool:
    """Return True when path resolves inside root, including root itself."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def count_file_differences(a: Path, b: Path, limit: Optional[int] = None) -> Tuple[int, List[int]]:
    """Return byte-difference count and the first few offsets."""
    if not a.exists() or not b.exists():
        return -1, []
    data_a = a.read_bytes()
    data_b = b.read_bytes()
    n = min(len(data_a), len(data_b))
    count = abs(len(data_a) - len(data_b))
    first: List[int] = []
    for i in range(n):
        if data_a[i] != data_b[i]:
            count += 1
            if len(first) < 16:
                first.append(i)
            if limit is not None and count >= limit and len(first) >= 16:
                break
    return count, first



def find_unique_bytes_in_file(haystack_path: Path, needle: bytes, log: Optional[Callable[[str], None]] = None) -> int:
    """Find exactly one occurrence of needle in haystack_path.

    Returns byte offset. Raises if zero or multiple matches.
    Designed for direct same-size file replacement inside original ZZDATA.BIN.
    """
    if not needle:
        raise ValueError("Cannot search for an empty byte sequence.")
    needle_len = len(needle)
    overlap = max(0, needle_len - 1)
    chunk_size = max(4 * 1024 * 1024, min(64 * 1024 * 1024, needle_len * 4))

    matches: List[int] = []
    absolute = 0
    carry = b""

    with haystack_path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break

            data = carry + chunk
            base = absolute - len(carry)
            search_pos = 0
            while True:
                idx = data.find(needle, search_pos)
                if idx == -1:
                    break
                hit = base + idx
                if hit >= 0:
                    matches.append(hit)
                    if log:
                        log(f"  found candidate at 0x{hit:X}")
                    if len(matches) > 1:
                        raise RuntimeError(
                            f"The same original file bytes occur more than once in {haystack_path.name}. "
                            "A raw byte search cannot tell which archive entry belongs to this workspace path. "
                            "Use the original ZDIR.BIN so the suite can resolve the exact entry by filename hash."
                        )
                search_pos = idx + 1

            if overlap:
                carry = data[-overlap:]
            else:
                carry = b""
            absolute += len(chunk)

    if not matches:
        raise RuntimeError(
            f"Could not find the original file bytes inside {haystack_path.name}. "
            "This usually means the .bak file does not match the original ZZDATA contents, "
            "or the file was compressed/rebuilt before this patch attempt."
        )

    return matches[0]


def resolve_direct_patch_offsets(
    *,
    original_zzdata: Path,
    extracted_root: Path,
    candidate: "DirectPatchCandidate",
    original_zdir: Optional[Path],
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[List[int], dict]:
    """Resolve a workspace file to one or more deterministic ZZDATA offsets.

    Prefer HP2's ZDIR pathname hash. The retail archive can contain mirrored
    records with the same hash, size, and byte-identical payload. In that case
    every verified mirror is returned so the caller can update all possible
    game-visible copies. Byte searching remains a compatibility fallback only
    when the original ZDIR is unavailable and must still resolve uniquely.
    """

    backup_bytes = candidate.backup_path.read_bytes()
    if original_zdir and original_zdir.exists():
        try:
            resolved = resolve_zdir_entries(
                zdir_path=original_zdir,
                zzdata_path=original_zzdata,
                extracted_relative_path=candidate.relative_path,
                expected_bytes=backup_bytes,
                log=log,
            )
            offsets = [item.zzdata_offset for item in resolved]
            return offsets, {
                "resolution_method": resolved[0].method,
                "archive_path": resolved[0].archive_path,
                "name_hash": f"0x{resolved[0].name_hash:08X}",
                "zdir_indices": [item.zdir_index for item in resolved],
                "mirror_count": len(resolved),
            }
        except LookupError as exc:
            if log:
                log(f"  ZDIR path lookup unavailable for this file; falling back to exact-byte search: {exc}")

    offset = find_unique_bytes_in_file(original_zzdata, backup_bytes, log=log)
    return [offset], {
        "resolution_method": "unique-byte-search",
        "mirror_count": 1,
    }


def resolve_direct_patch_offset(
    *,
    original_zzdata: Path,
    extracted_root: Path,
    candidate: "DirectPatchCandidate",
    original_zdir: Optional[Path],
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[int, dict]:
    """Backward-compatible single-offset wrapper used by older integrations."""

    offsets, resolution = resolve_direct_patch_offsets(
        original_zzdata=original_zzdata,
        extracted_root=extracted_root,
        candidate=candidate,
        original_zdir=original_zdir,
        log=log,
    )
    if len(offsets) != 1:
        joined = ", ".join(f"0x{value:X}" for value in offsets)
        raise RuntimeError(
            f"This archive path resolves to {len(offsets)} verified mirror slots ({joined}). "
            "Use resolve_direct_patch_offsets() and patch all mirrors."
        )
    return offsets[0], resolution



# ---------------------------
# ISO9660 minimal reader
# ---------------------------

@dataclass
class IsoEntry:
    name: str
    extent_lba: int
    size: int
    flags: int
    is_dir: bool


class IsoReader:
    """Minimal ISO9660 reader enough to locate/extract files from PS2 DVD ISOs."""

    def __init__(self, iso_path: Path):
        self.iso_path = iso_path
        self._fh = iso_path.open("rb")
        self.root_extent: int = 0
        self.root_size: int = 0
        self._read_pvd()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass

    def _read_sector(self, lba: int, count: int = 1) -> bytes:
        self._fh.seek(lba * SECTOR_SIZE)
        return self._fh.read(count * SECTOR_SIZE)

    def _read_pvd(self) -> None:
        pvd = self._read_sector(16)
        if len(pvd) < SECTOR_SIZE or pvd[0] != 1 or pvd[1:6] != b"CD001":
            raise ValueError("This does not look like an ISO9660 image. Missing primary volume descriptor.")
        root = pvd[156:]
        if root[0] < 34:
            raise ValueError("Invalid root directory record in ISO.")
        self.root_extent = struct.unpack_from("<I", root, 2)[0]
        self.root_size = struct.unpack_from("<I", root, 10)[0]

    @staticmethod
    def _normalize_name(raw_name: bytes) -> str:
        if raw_name == b"\x00":
            return "."
        if raw_name == b"\x01":
            return ".."
        name = raw_name.decode("ascii", errors="replace")
        if ";" in name:
            name = name.split(";", 1)[0]
        return name

    def list_dir_by_extent(self, extent_lba: int, size: int) -> List[IsoEntry]:
        self._fh.seek(extent_lba * SECTOR_SIZE)
        data = self._fh.read(size)
        entries: List[IsoEntry] = []
        pos = 0
        while pos < len(data):
            length = data[pos]
            if length == 0:
                # Directory records cannot cross sector boundaries.
                pos = ((pos // SECTOR_SIZE) + 1) * SECTOR_SIZE
                continue
            if pos + length > len(data):
                break
            rec = data[pos:pos + length]
            extent = struct.unpack_from("<I", rec, 2)[0]
            data_len = struct.unpack_from("<I", rec, 10)[0]
            flags = rec[25]
            name_len = rec[32]
            name = self._normalize_name(rec[33:33 + name_len])
            if name not in (".", ".."):
                entries.append(IsoEntry(
                    name=name,
                    extent_lba=extent,
                    size=data_len,
                    flags=flags,
                    is_dir=bool(flags & 0x02),
                ))
            pos += length
        return entries

    def find_entry(self, path_parts: Iterable[str]) -> IsoEntry:
        parts = [p.upper() for p in path_parts if p]
        extent = self.root_extent
        size = self.root_size
        cur_entry: Optional[IsoEntry] = None

        for part in parts:
            entries = self.list_dir_by_extent(extent, size)
            hit = None
            for entry in entries:
                if entry.name.upper() == part:
                    hit = entry
                    break
            if hit is None:
                raise FileNotFoundError("/".join(parts))
            cur_entry = hit
            if hit.is_dir:
                extent = hit.extent_lba
                size = hit.size

        if cur_entry is None:
            raise FileNotFoundError("Empty ISO path")
        return cur_entry

    def extract_entry(self, entry: IsoEntry, out_path: Path, chunk_size: int = 16 * 1024 * 1024) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        remaining = entry.size
        self._fh.seek(entry.extent_lba * SECTOR_SIZE)
        with out_path.open("wb") as fout:
            while remaining > 0:
                chunk = self._fh.read(min(chunk_size, remaining))
                if not chunk:
                    raise IOError(f"Unexpected EOF extracting {entry.name}")
                fout.write(chunk)
                remaining -= len(chunk)


def patch_iso_in_place_copy(
    original_iso: Path,
    output_iso: Path,
    replacements: List[Tuple[IsoEntry, Path]],
    log: Callable[[str], None],
) -> None:
    log(f"Copying original ISO to {output_iso} ...")
    copy_file_chunked(original_iso, output_iso)

    with output_iso.open("r+b") as fh:
        for entry, replacement_path in replacements:
            data_size = replacement_path.stat().st_size
            if data_size > entry.size:
                raise ValueError(
                    f"{replacement_path.name} is too large for in-place ISO patch.\n"
                    f"Replacement: {data_size:,} bytes\n"
                    f"Original ISO slot: {entry.size:,} bytes\n\n"
                    "Use full ISO rebuild only if we cannot make the rebuilt archive fit."
                )

            log(f"Patching {entry.name}: {data_size:,} / {entry.size:,} bytes at LBA {entry.extent_lba}")
            fh.seek(entry.extent_lba * SECTOR_SIZE)
            with replacement_path.open("rb") as src:
                while True:
                    chunk = src.read(16 * 1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)

            padding = entry.size - data_size
            if padding > 0:
                log(f"Padding {entry.name} with {padding:,} zero bytes to preserve original ISO file size.")
                zero = b"\x00" * (1024 * 1024)
                while padding > 0:
                    n = min(padding, len(zero))
                    fh.write(zero[:n])
                    padding -= n

            # Verify the replacement bytes were written to the ISO slot.
            fh.flush()
            fh.seek(entry.extent_lba * SECTOR_SIZE)
            with replacement_path.open("rb") as verify_src:
                remaining = data_size
                while remaining > 0:
                    expected = verify_src.read(min(1024 * 1024, remaining))
                    actual = fh.read(len(expected))
                    if actual != expected:
                        raise RuntimeError(f"ISO verification failed for {entry.name} at LBA {entry.extent_lba}.")
                    remaining -= len(expected)
            log(f"Verified ISO patch for {entry.name}.")


def verify_zzdata_archive_in_iso(
    output_iso: Path,
    zzdata_entry: IsoEntry,
    expected_zzdata: Path,
    verification_copy: Path,
    log: Callable[[str], None],
) -> str:
    """Extract ZZDATA back from the completed ISO and prove it matches the rebuilt archive."""
    verification_copy.parent.mkdir(parents=True, exist_ok=True)
    reader = IsoReader(output_iso)
    final_entry = reader.find_entry(["NFSHP2", "ZZDATA.BIN"])
    reader.extract_entry(final_entry, verification_copy)
    reader.close()

    expected_hash = sha256_file(expected_zzdata)
    extracted_hash = sha256_file(verification_copy)
    direct_range_hash = sha256_file_range(
        output_iso, final_entry.extent_lba * SECTOR_SIZE, final_entry.size
    )
    if final_entry.extent_lba != zzdata_entry.extent_lba or final_entry.size != zzdata_entry.size:
        raise RuntimeError(
            "The output ISO's ZZDATA directory entry changed unexpectedly. "
            f"Expected LBA/size {zzdata_entry.extent_lba}/{zzdata_entry.size}, "
            f"found {final_entry.extent_lba}/{final_entry.size}."
        )
    if not (expected_hash == extracted_hash == direct_range_hash):
        raise RuntimeError(
            "Completed ISO ZZDATA hash verification failed. "
            f"rebuilt={expected_hash}, extracted={extracted_hash}, iso_range={direct_range_hash}"
        )
    line = (
        f"PASS full ZZDATA archive | size={final_entry.size} | LBA={final_entry.extent_lba} | "
        f"sha256={expected_hash} | extracted_copy={verification_copy}"
    )
    log("Final ISO archive verification: " + line)
    return line


def verify_direct_candidates_in_iso(
    output_iso: Path,
    zzdata_entry: IsoEntry,
    applied: List[Tuple[DirectPatchCandidate, int]],
    log: Callable[[str], None],
) -> List[str]:
    """Verify each replacement at its final absolute byte position in the built ISO."""
    report: List[str] = []
    zzdata_base = zzdata_entry.extent_lba * SECTOR_SIZE
    with output_iso.open("rb") as fh:
        for cand, zz_offset in applied:
            expected = cand.current_path.read_bytes()
            absolute = zzdata_base + zz_offset
            fh.seek(absolute)
            actual = fh.read(len(expected))
            if actual != expected:
                raise RuntimeError(
                    f"Final ISO verification failed for {cand.relative_path}. "
                    f"Expected replacement bytes at ISO offset 0x{absolute:X}."
                )
            current_hash = hashlib.sha256(expected).hexdigest()
            backup_hash = sha256_file(cand.backup_path)
            line = (
                f"PASS {cand.relative_path} | size={len(expected)} | "
                f"ZZDATA offset=0x{zz_offset:X} | ISO offset=0x{absolute:X} | "
                f"current_sha256={current_hash} | backup_sha256={backup_hash}"
            )
            report.append(line)
            log("Final ISO embedded-file verification: " + line)
    return report


# ---------------------------
# LZC / QuickBMS helpers
# ---------------------------

LZC_BMS_SCRIPT = r"""
idstring "COMP"
get FLAGS long
get SIZE long
get ZSIZE long
math ZSIZE -= 0x10
comtype ea_comp
clog "payload.bin" 0x10 ZSIZE SIZE
"""


def find_tool_in_path(names: List[str]) -> Optional[Path]:
    # Prefer user-installed tools, then optional bundled resources, then PATH.
    for name in names:
        for root in tool_search_roots():
            hit = root / name
            if hit.exists() and hit.is_file():
                return hit
        path_hit = shutil.which(name)
        if path_hit:
            return Path(path_hit)
    return None


QUICKBMS_TIMEOUT_SECONDS = 30


def run_quickbms_command(cmd: List[str], timeout: int = QUICKBMS_TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    """Run QuickBMS with a hard timeout so the Tk UI cannot hang forever."""
    try:
        return subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        raise RuntimeError(
            f"QuickBMS timed out after {timeout} seconds. The process was stopped.\n\n"
            f"Command:\n{' '.join(cmd)}\n\nSTDOUT:\n{stdout}\n\nSTDERR:\n{stderr}"
        )


def validate_comp_lzc(path: Path) -> Tuple[int, int, int]:
    data = path.read_bytes()
    if len(data) < 16:
        raise ValueError("File too small to be COMP/LZC.")
    magic, flags, unpacked_size, packed_size = struct.unpack_from("<4sIII", data, 0)
    if magic != b"COMP":
        raise ValueError(f"{path.name} is not a COMP/LZC file.")
    return flags, unpacked_size, packed_size


def write_temp_bms(temp_dir: Path) -> Path:
    bms = temp_dir / "hp2_lzc_payload.bms"
    bms.write_text(LZC_BMS_SCRIPT.strip() + "\n", encoding="ascii")
    return bms


def native_extract_lzc(lzc_path: Path, out_bun_path: Path) -> None:
    """Decompress an HP2 PS2 COMP/LZC file without external tools."""
    unpacked = decompress_lzc_bytes(lzc_path.read_bytes())
    out_bun_path.parent.mkdir(parents=True, exist_ok=True)
    out_bun_path.write_bytes(unpacked)


def native_pack_lzc_from_bun(
    bun_path: Path,
    out_lzc_path: Path,
    template_lzc_path: Path,
    log: Optional[Callable[[str], None]] = None,
) -> None:
    """Compress BUN bytes with HP2's actual EA COMP algorithm.

    Output is padded to the template file size when smaller so it remains safe for
    fixed-size replacement workflows; the COMP packed-size field excludes padding.
    """
    header = native_pack_lzc_file(
        bun_path,
        out_lzc_path,
        template_lzc_path=template_lzc_path,
        preserve_template_size=True,
        max_chain=256,
    )
    if log:
        log(
            f"Native EA COMP output: unpacked={header.unpacked_size:,} bytes, "
            f"packed field={header.packed_size:,} bytes, file={header.file_size:,} bytes, "
            f"padding={header.padding_size:,} bytes."
        )


def quickbms_extract_lzc(lzc_path: Path, out_bun_path: Path, quickbms_exe: Path) -> None:
    validate_comp_lzc(lzc_path)
    with tempfile.TemporaryDirectory(prefix="hp2_lzc_extract_") as td:
        temp = Path(td)
        bms = write_temp_bms(temp)
        outdir = temp / "out"
        outdir.mkdir()
        cmd = [str(quickbms_exe), "-o", str(bms), str(lzc_path), str(outdir)]
        result = run_quickbms_command(cmd)
        if result.returncode != 0:
            raise RuntimeError(f"QuickBMS extraction failed:\n{result.stdout}\n{result.stderr}")
        payload = outdir / "payload.bin"
        if not payload.exists():
            raise RuntimeError("QuickBMS finished but did not create payload.bin")
        out_bun_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(payload, out_bun_path)


def verify_lzc_payload_matches_bun(
    lzc_path: Path,
    expected_bun_bytes: bytes,
    quickbms_exe: Optional[Path] = None,
) -> Tuple[bool, str]:
    """Decompress with the native EA COMP decoder and compare byte-for-byte."""
    try:
        raw_lzc = lzc_path.read_bytes()
        header = native_parse_lzc_header(raw_lzc)
        actual = decompress_lzc_bytes(raw_lzc)
    except Exception as exc:
        return False, f"native EA COMP decompression failed: {exc}"

    if actual == expected_bun_bytes:
        return True, (
            f"decompressed payload matches edited BUN bytes; "
            f"packed={header.packed_size:,}, file={header.file_size:,}, padding={header.padding_size:,}"
        )
    diffs = abs(len(actual) - len(expected_bun_bytes))
    first = []
    for i, (left, right) in enumerate(zip(actual, expected_bun_bytes)):
        if left != right:
            diffs += 1
            if len(first) < 8:
                first.append(i)
    return False, (
        f"decompressed payload does not match edited BUN bytes; "
        f"actual={len(actual):,} bytes expected={len(expected_bun_bytes):,} bytes "
        f"diffs={diffs:,} first={', '.join(hex(x) for x in first) if first else '(size only)'}"
    )

def external_pack_lzc_from_bun(
    bun_path: Path,
    out_lzc_path: Path,
    template_lzc_path: Path,
    external_tool: Path,
    command_template: str,
    quickbms_exe: Optional[Path] = None,
    log: Optional[Callable[[str], None]] = None,
) -> None:
    """Run a user-configured external LZC compressor/repacker.

    Command template placeholders:
      {tool}         external tool path
      {input_bun}    edited decompressed GLOBALB data
      {output_lzc}   desired LZC output path
      {template_lzc} original/source LZC
    """
    if not command_template.strip():
        raise RuntimeError("External LZC command template is empty.")

    mapping = {
        "tool": str(external_tool),
        "input_bun": str(bun_path),
        "output_lzc": str(out_lzc_path),
        "template_lzc": str(template_lzc_path),
    }
    command_text = command_template.format(**mapping)
    cmd = shlex.split(command_text, posix=False)

    if log:
        log("Running external LZC tool:")
        log("  " + command_text)

    result = subprocess.run(
        cmd,
        text=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=QUICKBMS_TIMEOUT_SECONDS,
    )
    if log:
        if result.stdout.strip():
            log("External LZC stdout:\n" + result.stdout.strip())
        if result.stderr.strip():
            log("External LZC stderr:\n" + result.stderr.strip())

    if result.returncode != 0:
        raise RuntimeError(f"External LZC tool failed with exit code {result.returncode}.")

    if not out_lzc_path.exists():
        raise RuntimeError("External LZC tool finished but did not create the output LZC file.")

    ok, detail = verify_lzc_payload_matches_bun(out_lzc_path, bun_path.read_bytes())
    if not ok:
        raise RuntimeError("External LZC verification failed: " + detail)

    if log:
        log("External LZC save verification passed.")


def quickbms_pack_lzc_from_bun(
    bun_path: Path,
    out_lzc_path: Path,
    template_lzc_path: Path,
    quickbms_exe: Path,
) -> None:
    validate_comp_lzc(template_lzc_path)
    out_lzc_path.parent.mkdir(parents=True, exist_ok=True)
    if template_lzc_path.resolve() != out_lzc_path.resolve():
        shutil.copyfile(template_lzc_path, out_lzc_path)

    with tempfile.TemporaryDirectory(prefix="hp2_lzc_reimport_") as td:
        temp = Path(td)
        bms = write_temp_bms(temp)
        repl = temp / "replacement"
        repl.mkdir()
        shutil.copyfile(bun_path, repl / "payload.bin")

        before_bytes = out_lzc_path.read_bytes() if out_lzc_path.exists() else b""

        commands = [
            [str(quickbms_exe), "-w", "-r", "-r", str(bms), str(out_lzc_path), str(repl)],
            [str(quickbms_exe), "-w", "-r", str(bms), str(out_lzc_path), str(repl)],
        ]
        last = None
        attempted = []
        for cmd in commands:
            try:
                last = run_quickbms_command(cmd)
            except Exception as exc:
                attempted.append("COMMAND: " + " ".join(cmd) + "\nERROR:\n" + str(exc) + "\n")
                continue
            attempted.append(
                "COMMAND: " + " ".join(cmd) + "\n"
                f"RETURNCODE: {last.returncode}\n"
                f"STDOUT:\n{last.stdout}\nSTDERR:\n{last.stderr}\n"
            )
            if last.returncode == 0:
                # Header sanity. QuickBMS should normally handle this, but keep fields accurate.
                data = bytearray(out_lzc_path.read_bytes())
                if len(data) >= 16 and data[:4] == b"COMP":
                    struct.pack_into("<I", data, 8, bun_path.stat().st_size)
                    struct.pack_into("<I", data, 12, len(data))
                    out_lzc_path.write_bytes(data)

                after_bytes = out_lzc_path.read_bytes()
                if after_bytes == before_bytes:
                    # QuickBMS sometimes returns success while leaving this COMP block unchanged.
                    continue
                return

        raise RuntimeError(
            "QuickBMS reported success/failure, but the LZC output did not change. "
            "This means GLOBALB.LZC was not actually recompressed/reimported.\n\n"
            "Important: QuickBMS reimport is trying to put the edited decompressed payload back into the old compressed slot. "
            "For GLOBALB.LZC, that payload is larger than the original compressed data, so QuickBMS cannot make a valid replacement "
            "unless it actually recompresses smaller. In this workflow it is not acting as a usable EA COMP compressor.\n\n"
            "Use the native EA COMP backend, or configure a proven external HP2 EA COMP compressor.\n\n"
            + "\n---\n".join(attempted)
        )


# ---------------------------
# GLOBALB car records
# ---------------------------

@dataclass
class CarRecord:
    index: int
    offset: int
    car_id: str
    base_id: str
    manufacturer: str
    geom_bin_path: str
    geom_lzc_path: str


def detect_car_records(data: bytes | bytearray) -> List[CarRecord]:
    records: List[CarRecord] = []
    seen: set[int] = set()

    for match in GEOM_PATH_RE.finditer(bytes(data)):
        rec_off = match.start() - 0x40
        if rec_off < 0 or rec_off + RECORD_SIZE > len(data) or rec_off in seen:
            continue

        car_id = read_c_string(data, rec_off + 0x000, 0x20)
        base_id = read_c_string(data, rec_off + 0x020, 0x20)
        geom_bin = read_c_string(data, rec_off + 0x040, 0x20)
        geom_lzc = read_c_string(data, rec_off + 0x060, 0x60)
        manufacturer = read_c_string(data, rec_off + 0x0C0, 0x20)

        if not car_id or not base_id:
            continue
        if "GEOMETRY.BIN" not in geom_bin.upper() or "CARS" not in geom_bin.upper():
            continue

        seen.add(rec_off)
        records.append(CarRecord(
            index=len(records),
            offset=rec_off,
            car_id=car_id,
            base_id=base_id,
            manufacturer=manufacturer,
            geom_bin_path=geom_bin,
            geom_lzc_path=geom_lzc,
        ))

    records.sort(key=lambda r: r.offset)
    for i, r in enumerate(records):
        r.index = i
    return records


@dataclass
class FieldSpec:
    key: str
    label: str
    rel_offset: int
    kind: str
    max_len: int = 0
    note: str = ""


FIELD_SPECS: List[FieldSpec] = [
    FieldSpec("car_id", "Car/variant ID", 0x000, "str", 0x20,
              "Keep coordinated with the geometry ID and paths during model swaps."),
    FieldSpec("base_id", "Base geometry ID", 0x020, "str", 0x20,
              "Likely the model/folder selector. Change it with both geometry paths."),
    FieldSpec("geom_bin_path", "Geometry BIN path", 0x040, "str", 0x20,
              "Changing paths alone can make the car invisible; use a matching base geometry ID."),
    FieldSpec("geom_lzc_path", "Geometry LZC path", 0x060, "str", 0x60,
              "Changing paths alone can make the car invisible; use a matching base geometry ID."),
    FieldSpec("manufacturer", "Manufacturer/display", 0x0C0, "str", 0x20),

    FieldSpec("gear_count", "Forward gear count (experimental)", 0x288, "u32",
              note="Keep for testing; the game may instead infer gears from non-zero ratio slots."),
    FieldSpec("reverse_ratio", "Reverse ratio", 0x290, "f32"),
    FieldSpec("gear_1", "1st gear", 0x298, "f32"),
    FieldSpec("gear_2", "2nd gear", 0x29C, "f32"),
    FieldSpec("gear_3", "3rd gear", 0x2A0, "f32"),
    FieldSpec("gear_4", "4th gear", 0x2A4, "f32"),
    FieldSpec("gear_5", "5th gear", 0x2A8, "f32"),
    FieldSpec("gear_6", "6th gear", 0x2AC, "f32",
              note="QA confirmed a non-zero sixth ratio produces a usable sixth gear."),

    FieldSpec("curve_00", "Power curve 00", 0x2C0, "f32"),
    FieldSpec("curve_01", "Power curve 01", 0x2C4, "f32"),
    FieldSpec("curve_02", "Power curve 02", 0x2C8, "f32"),
    FieldSpec("curve_03", "Power curve 03", 0x2CC, "f32"),
    FieldSpec("curve_04", "Power curve 04", 0x2D0, "f32"),
    FieldSpec("curve_05", "Power curve 05", 0x2D4, "f32"),
    FieldSpec("curve_06", "Power curve 06", 0x2D8, "f32"),
    FieldSpec("curve_07", "Power curve 07", 0x2DC, "f32"),
    FieldSpec("curve_08", "Power curve 08", 0x2E0, "f32"),
    FieldSpec("curve_09", "Power curve 09", 0x2E4, "f32"),
    FieldSpec("curve_10", "Power curve 10", 0x2E8, "f32"),
    FieldSpec("curve_11", "Power curve 11", 0x2EC, "f32",
              note="QA confirmed these values affect engine output."),

    FieldSpec("top_speed_mph", "Top Speed Bonus target (MPH)", 0x320, "f32",
              note="Confirmed bonus threshold only; it does not cap the car's physical speed."),
    FieldSpec("engine_sound", "Engine/controller resource", 0x330, "str", 0x20,
              note="Traffic-car XDELTA writes NewECtr here; this is broader than a simple engine-sound name."),
    FieldSpec("controller_suffix", "Controller identifier (experimental)", 0x356, "str", 0x0A,
              note="Traffic-car XDELTA writes Ctr here. Primarily relevant to GLOBALB.BUN frontend/controller setup."),
    FieldSpec("rpm_display_max", "Tachometer / RPM scale candidate", 0x4E0, "f32",
              note="Traffic records use 0 stock and 7000 when unlocked. Racer values range roughly 6000-10000. Runtime meaning still needs isolated QA."),
    FieldSpec("vehicle_class", "Vehicle classification / eligibility", 0x53C, "u8",
              note="Stock traffic records use 3; playable-traffic QA confirmed changing this in GLOBALB.LZC exposes the dormant vehicles."),
]

CURVE_FIELDS = [f"curve_{i:02d}" for i in range(12)]


class GlobalBEditorFrame(ttk.Frame):
    def __init__(
        self,
        master,
        log: Callable[[str], None],
        get_quickbms: Callable[[], Optional[Path]],
        on_saved: Optional[Callable[[Path], None]] = None,
        get_lzc_tool: Optional[Callable[[], Optional[Path]]] = None,
        get_lzc_command_template: Optional[Callable[[], str]] = None,
        get_active_extracted_root: Optional[Callable[[], Optional[Path]]] = None,
        open_traffic_patcher: Optional[Callable[[], None]] = None,
    ):
        super().__init__(master)
        self.log = log
        self.get_quickbms = get_quickbms
        self.on_saved = on_saved
        self.get_lzc_tool = get_lzc_tool
        self.get_lzc_command_template = get_lzc_command_template
        self.get_active_extracted_root = get_active_extracted_root
        self.open_traffic_patcher = open_traffic_patcher

        self.file_path: Optional[Path] = None
        self.loaded_revision = None
        self.pair_saving = False
        self.source_lzc_path: Optional[Path] = None
        self.data: bytearray = bytearray()
        self.records: List[CarRecord] = []
        self.current_index: Optional[int] = None
        self.dirty = False
        self.fields_dirty = False
        self._loading_fields = False
        self.vars: Dict[str, tk.StringVar] = {}
        self.curve_step_var = tk.StringVar(value="0.01")

        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # Keep the source path and all save actions visible even when the
        # editable field list is scrolled.
        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew", padx=6, pady=(5, 2))
        top.columnconfigure(1, weight=1)

        ttk.Button(top, text="Open GLOBALB.BUN/LZC", command=self.open_dialog).grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.path_label = ttk.Label(top, text="No GLOBALB loaded", anchor="w")
        self.path_label.grid(row=0, column=1, sticky="ew", padx=(0, 4))

        action_bar = ttk.Frame(top)
        action_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        ttk.Button(action_bar, text="Apply edits", command=self.apply_current_edits).pack(side="left", padx=(0, 4))
        ttk.Button(action_bar, text="Save / Sync BUN + LZC", command=self.save_replace_source).pack(side="left", padx=4)
        ttk.Button(action_bar, text="Verify saved changes", command=self.verify_saved_changes).pack(side="left", padx=4)
        ttk.Button(action_bar, text="Save As...", command=self.save_as).pack(side="left", padx=4)
        if self.open_traffic_patcher:
            ttk.Button(action_bar, text="Traffic / Unlock Patcher...", command=self.open_traffic_patcher).pack(side="left", padx=(12, 4))
        self.edit_state_var = tk.StringVar(value="No pending edits")
        ttk.Label(action_bar, textvariable=self.edit_state_var, anchor="e").pack(side="right", padx=(8, 2))

        # Three resizable panes prevent the field labels/help text from being
        # clipped at common 1280-1440 pixel desktop widths.
        self.editor_panes = ttk.PanedWindow(self, orient="horizontal")
        self.editor_panes.grid(row=1, column=0, sticky="nsew", padx=6, pady=(2, 6))

        left = ttk.LabelFrame(self.editor_panes, text="Car records", padding=5)
        mid = ttk.LabelFrame(self.editor_panes, text="Editable fields", padding=5)
        right = ttk.LabelFrame(self.editor_panes, text="Curve and raw data", padding=5)
        self.editor_panes.add(left, weight=2)
        self.editor_panes.add(mid, weight=3)
        self.editor_panes.add(right, weight=4)

        # Car list: individual columns remain readable, and a horizontal
        # scrollbar is available instead of silently truncating long IDs.
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.populate_list())
        filter_row = ttk.Frame(left)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="Filter").grid(row=0, column=0, sticky="w", padx=(0, 4))
        ttk.Entry(filter_row, textvariable=self.filter_var).grid(row=0, column=1, sticky="ew")

        self.record_count_var = tk.StringVar(value="0 records")
        ttk.Label(left, textvariable=self.record_count_var).grid(row=1, column=0, sticky="w", pady=(0, 3))

        tree_frame = ttk.Frame(left)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.record_tree = ttk.Treeview(
            tree_frame,
            columns=("idx", "car", "make", "base"),
            show="headings",
            selectmode="browse",
        )
        self.record_tree.heading("idx", text="#")
        self.record_tree.heading("car", text="Car / variant")
        self.record_tree.heading("make", text="Make")
        self.record_tree.heading("base", text="Base geometry")
        self.record_tree.column("idx", width=38, minwidth=34, stretch=False, anchor="e")
        self.record_tree.column("car", width=115, minwidth=80, stretch=True)
        self.record_tree.column("make", width=95, minwidth=70, stretch=True)
        self.record_tree.column("base", width=110, minwidth=80, stretch=True)
        self.record_tree.grid(row=0, column=0, sticky="nsew")
        tree_y = ttk.Scrollbar(tree_frame, orient="vertical", command=self.record_tree.yview)
        tree_x = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.record_tree.xview)
        tree_y.grid(row=0, column=1, sticky="ns")
        tree_x.grid(row=1, column=0, sticky="ew")
        self.record_tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.record_tree.bind("<<TreeviewSelect>>", self.on_select)

        # Scrollable field area. The embedded frame is explicitly resized to
        # the canvas width so controls never disappear beyond its right edge.
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        mid_canvas_frame = ttk.Frame(mid)
        mid_canvas_frame.grid(row=0, column=0, sticky="nsew")
        mid_canvas_frame.rowconfigure(0, weight=1)
        mid_canvas_frame.columnconfigure(0, weight=1)
        self.fields_canvas = tk.Canvas(mid_canvas_frame, borderwidth=0, highlightthickness=0)
        mid_scroll = ttk.Scrollbar(mid_canvas_frame, orient="vertical", command=self.fields_canvas.yview)
        self.fields_canvas.configure(yscrollcommand=mid_scroll.set)
        self.fields_canvas.grid(row=0, column=0, sticky="nsew")
        mid_scroll.grid(row=0, column=1, sticky="ns")
        self.fields_frame = ttk.Frame(self.fields_canvas)
        self.fields_frame.columnconfigure(0, weight=1)
        self._fields_window = self.fields_canvas.create_window((0, 0), window=self.fields_frame, anchor="nw")
        self.fields_frame.bind(
            "<Configure>",
            lambda _e: self.fields_canvas.configure(scrollregion=self.fields_canvas.bbox("all")),
        )
        self.fields_canvas.bind("<Configure>", self._resize_fields_window)

        sections = [
            ("Identity and geometry", {"car_id", "base_id", "geom_bin_path", "geom_lzc_path", "manufacturer"}),
            ("Transmission", {"gear_count", "reverse_ratio", "gear_1", "gear_2", "gear_3", "gear_4", "gear_5", "gear_6"}),
            ("Power / torque curve", set(CURVE_FIELDS)),
            ("Gameplay stat and audio", {"top_speed_mph", "engine_sound"}),
            ("Advanced BUN / frontend research", {"controller_suffix", "rpm_display_max", "vehicle_class"}),
        ]
        row = 0
        self.field_entries: Dict[str, ttk.Entry] = {}
        for section_title, keys in sections:
            section = ttk.LabelFrame(self.fields_frame, text=section_title, padding=(6, 4))
            section.grid(row=row, column=0, sticky="ew", padx=(0, 4), pady=(0, 6))
            section.columnconfigure(1, weight=1)
            section_row = 0
            if section_title == "Power / torque curve":
                ttk.Label(section, text="Per-point +/- step").grid(
                    row=section_row, column=0, sticky="w", padx=(0, 8), pady=(0, 4)
                )
                step_box = ttk.Combobox(
                    section,
                    textvariable=self.curve_step_var,
                    values=("0.001", "0.005", "0.01", "0.025", "0.05", "0.10"),
                    width=10,
                )
                step_box.grid(row=section_row, column=1, sticky="w", pady=(0, 4))
                section_row += 1
            for spec in FIELD_SPECS:
                if spec.key not in keys:
                    continue
                ttk.Label(section, text=f"+0x{spec.rel_offset:03X}  {spec.label}").grid(
                    row=section_row, column=0, sticky="w", padx=(0, 8), pady=2
                )
                var = tk.StringVar()
                self.vars[spec.key] = var
                var.trace_add("write", lambda *_args: self._on_field_value_changed())
                if spec.key in CURVE_FIELDS:
                    controls = ttk.Frame(section)
                    controls.grid(row=section_row, column=1, sticky="ew", pady=2)
                    controls.columnconfigure(0, weight=1)
                    entry = ttk.Entry(controls, textvariable=var, width=12)
                    entry.grid(row=0, column=0, sticky="ew")
                    ttk.Button(
                        controls,
                        text="-",
                        width=3,
                        command=lambda key=spec.key: self.adjust_curve_point(key, -1),
                    ).grid(row=0, column=1, padx=(5, 2))
                    ttk.Button(
                        controls,
                        text="+",
                        width=3,
                        command=lambda key=spec.key: self.adjust_curve_point(key, 1),
                    ).grid(row=0, column=2, padx=(2, 0))
                else:
                    entry = ttk.Entry(section, textvariable=var)
                    entry.grid(row=section_row, column=1, sticky="ew", pady=2)
                entry.bind("<FocusIn>", lambda _e, selected=spec: self._show_field_help(selected))
                self.field_entries[spec.key] = entry
                section_row += 1
            row += 1

        help_box = ttk.LabelFrame(mid, text="Selected field help", padding=(6, 4))
        help_box.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        help_box.columnconfigure(0, weight=1)
        self.field_help_title_var = tk.StringVar(value="Click a field to see its format and QA notes.")
        self.field_help_note_var = tk.StringVar(value="")
        ttk.Label(help_box, textvariable=self.field_help_title_var).grid(row=0, column=0, sticky="w")
        self.field_help_label = ttk.Label(
            help_box,
            textvariable=self.field_help_note_var,
            justify="left",
            wraplength=360,
        )
        self.field_help_label.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        mid.bind("<Configure>", self._resize_field_help)

        # Preview area uses a vertical splitter and scrollbars, so both the
        # graph and raw record remain usable on shorter displays.
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        preview_panes = ttk.PanedWindow(right, orient="vertical")
        preview_panes.grid(row=0, column=0, sticky="nsew")

        graph_frame = ttk.Frame(preview_panes)
        graph_frame.rowconfigure(1, weight=1)
        graph_frame.columnconfigure(0, weight=1)
        ttk.Label(graph_frame, text="Estimated power / torque curve").grid(row=0, column=0, sticky="w")
        self.graph = tk.Canvas(
            graph_frame,
            width=360,
            height=230,
            background="white",
            highlightthickness=1,
            highlightbackground="#aaa",
        )
        self.graph.grid(row=1, column=0, sticky="nsew", pady=4)
        self.graph.bind("<Configure>", lambda _e: self.after_idle(self.draw_graph))
        graph_buttons = ttk.Frame(graph_frame)
        graph_buttons.grid(row=2, column=0, sticky="ew")
        ttk.Button(graph_buttons, text="Refresh graph", command=self.draw_graph).pack(side="left", padx=(0, 4))
        ttk.Button(graph_buttons, text="+10% curve", command=lambda: self.scale_curve(1.10)).pack(side="left", padx=4)
        ttk.Button(graph_buttons, text="-10% curve", command=lambda: self.scale_curve(0.90)).pack(side="left", padx=4)

        raw_frame = ttk.Frame(preview_panes)
        raw_frame.rowconfigure(1, weight=1)
        raw_frame.columnconfigure(0, weight=1)
        ttk.Label(raw_frame, text="Raw record preview").grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.raw_text = tk.Text(raw_frame, height=12, wrap="none", font=("Consolas", 9))
        raw_y = ttk.Scrollbar(raw_frame, orient="vertical", command=self.raw_text.yview)
        raw_x = ttk.Scrollbar(raw_frame, orient="horizontal", command=self.raw_text.xview)
        self.raw_text.configure(yscrollcommand=raw_y.set, xscrollcommand=raw_x.set)
        self.raw_text.grid(row=1, column=0, sticky="nsew")
        raw_y.grid(row=1, column=1, sticky="ns")
        raw_x.grid(row=2, column=0, sticky="ew")

        preview_panes.add(graph_frame, weight=3)
        preview_panes.add(raw_frame, weight=2)
        self.after_idle(self._set_default_editor_sashes)
        self.after(150, self._set_default_editor_sashes)

    def _resize_fields_window(self, event) -> None:
        self.fields_canvas.itemconfigure(self._fields_window, width=max(1, event.width))

    def _resize_field_help(self, event) -> None:
        self.field_help_label.configure(wraplength=max(220, event.width - 24))

    def _show_field_help(self, spec: FieldSpec) -> None:
        self.field_help_title_var.set(f"+0x{spec.rel_offset:03X}  {spec.label}  [{spec.kind}]")
        self.field_help_note_var.set(spec.note or "No additional QA note is currently available for this field.")

    def _set_default_editor_sashes(self) -> None:
        try:
            width = self.editor_panes.winfo_width()
            if width > 700:
                left_pos = max(220, min(275, int(width * 0.23)))
                right_min = 340
                desired_mid = max(380, int(width * 0.38))
                second_pos = min(width - right_min, left_pos + desired_mid)
                if second_pos - left_pos < 340:
                    second_pos = min(width - 300, left_pos + 340)
                self.editor_panes.sashpos(0, left_pos)
                self.editor_panes.sashpos(1, second_pos)
        except Exception:
            pass

    def _on_field_value_changed(self) -> None:
        if self._loading_fields or self.current_index is None:
            return
        self.fields_dirty = True
        self._update_edit_state()

    def _update_edit_state(self) -> None:
        if self.fields_dirty:
            text = "Unapplied field edits"
        elif self.dirty:
            text = "Applied - save source"
        else:
            text = "No pending edits"
        try:
            self.edit_state_var.set(text)
        except Exception:
            pass

    def _active_extracted_root(self) -> Optional[Path]:
        if not self.get_active_extracted_root:
            return None
        try:
            root = self.get_active_extracted_root()
        except Exception:
            return None
        return Path(root) if root else None

    def _is_active_workspace_source(self, path: Path) -> Optional[bool]:
        root = self._active_extracted_root()
        if root is None:
            return None
        return path_is_within(path, root)

    def _source_status_text(self, path: Path) -> str:
        state = self._is_active_workspace_source(path)
        if state is True:
            return "ACTIVE WORKSPACE FILE - eligible for Create ISO"
        if state is False:
            return "EXTERNAL FILE - will NOT be included in the active workspace build"
        return "No active extracted workspace is selected"

    def _confirm_external_source_save(self) -> bool:
        if not self.file_path:
            return False
        state = self._is_active_workspace_source(self.file_path)
        if state is not False:
            return True
        root = self._active_extracted_root()
        return messagebox.askyesno(
            "External GLOBALB file",
            "This GLOBALB file is outside the active ISO workspace.\n\n"
            f"File being edited:\n{self.file_path}\n\n"
            f"Active extracted tree:\n{root}\n\n"
            "Saving this file will NOT make Create ISO include it. "
            "Open the GLOBALB.LZC listed under [ZZDATA] in the suite instead.\n\n"
            "Save this external copy anyway?"
        )

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Open GLOBALB.BUN or GLOBALB.LZC",
            filetypes=[("GLOBALB files", "GLOBALB.BUN GLOBALB.LZC *.BUN *.LZC"), ("All files", "*.*")],
        )
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        if self.pair_saving:
            raise RuntimeError("Wait for GLOBALB to finish saving before opening another file.")
        self.loaded_revision = pair_revision(path)
        self.file_path = path
        self.source_lzc_path = None

        if path.suffix.upper() == ".LZC":
            self.data = bytearray(decompress_lzc_bytes(path.read_bytes()))
            self.source_lzc_path = path
            self.log("Opened LZC with the built-in native EA COMP decoder.")
        else:
            self.data = bytearray(path.read_bytes())

        self.records = detect_car_records(self.data)
        if not self.records:
            raise RuntimeError("No GLOBALB car records detected.")
        status = self._source_status_text(path)
        role = (
            "BUN role: compatibility mirror / some frontend data"
            if path.suffix.upper() == ".BUN"
            else "LZC role: authoritative PS2 runtime car database"
        )
        self.path_label.config(text=f"{path} ({len(self.records)} car records) | {role} | {status}")
        self.log(f"Loaded {path.name}; detected {len(self.records)} car records. {role}.")
        self.log(f"GLOBALB source status: {status}")
        if self._is_active_workspace_source(path) is False:
            self.log("WARNING: This is an external GLOBALB copy. It will not be included by Create ISO.")

        pair_paths = resolve_globalb_pair_paths(path)
        if pair_paths.bun.exists() and pair_paths.lzc.exists():
            try:
                pair_ok, bun_hash, lzc_unpacked_hash = compare_globalb_pair(pair_paths)
                if pair_ok:
                    self.log("GLOBALB pair check: BUN matches the decompressed LZC.")
                else:
                    self.log("WARNING: GLOBALB.BUN and decompressed GLOBALB.LZC do not match.")
                    self.log(f"  BUN SHA256:          {bun_hash}")
                    self.log(f"  LZC unpacked SHA256: {lzc_unpacked_hash}")
                    self.log(f"  Saving will use the currently opened {path.name} data as the source of truth and overwrite both companions.")
                    messagebox.showwarning(
                        "GLOBALB pair mismatch",
                        "GLOBALB.BUN and the decompressed GLOBALB.LZC are not identical.\n\n"
                        f"Currently opened source of truth: {path.name}\n\n"
                        "Save / Sync BUN + LZC will write this opened data to both files."
                    )
            except Exception as exc:
                self.log(f"WARNING: Could not compare GLOBALB companions: {exc}")
        self.dirty = False
        self.fields_dirty = False
        self._update_edit_state()
        self.populate_list()
        self.select_index(0)

    def populate_list(self) -> None:
        selected = str(self.current_index) if self.current_index is not None else None
        for item in self.record_tree.get_children(""):
            self.record_tree.delete(item)
        q = self.filter_var.get().strip().upper()
        visible_count = 0
        for rec in self.records:
            searchable = f"{rec.index} {rec.car_id} {rec.manufacturer} {rec.base_id}".upper()
            if q and q not in searchable:
                continue
            self.record_tree.insert(
                "",
                "end",
                iid=str(rec.index),
                values=(f"{rec.index:02d}", rec.car_id, rec.manufacturer, rec.base_id),
            )
            visible_count += 1
        self.record_count_var.set(f"{visible_count} of {len(self.records)} records")
        if selected is not None and self.record_tree.exists(selected):
            self.record_tree.selection_set(selected)
            self.record_tree.see(selected)

    def on_select(self, _event=None) -> None:
        selected = self.record_tree.selection()
        if not selected:
            return
        try:
            idx = int(selected[0])
        except (TypeError, ValueError):
            return
        if 0 <= idx < len(self.records):
            self.load_record(idx)

    def select_index(self, idx: int) -> None:
        iid = str(idx)
        if not self.record_tree.exists(iid):
            self.filter_var.set("")
        if self.record_tree.exists(iid):
            self.record_tree.selection_set(iid)
            self.record_tree.focus(iid)
            self.record_tree.see(iid)
        self.load_record(idx)

    def load_record(self, idx: int) -> None:
        self.current_index = idx
        rec = self.records[idx]
        base = rec.offset
        self._loading_fields = True
        try:
            for spec in FIELD_SPECS:
                off = base + spec.rel_offset
                if spec.kind == "str":
                    value = read_c_string(self.data, off, spec.max_len)
                elif spec.kind == "f32":
                    value = f"{read_f32(self.data, off):.6g}"
                elif spec.kind == "u32":
                    value = str(read_u32(self.data, off))
                elif spec.kind == "u8":
                    value = str(read_u8(self.data, off))
                else:
                    value = ""
                self.vars[spec.key].set(value)
        finally:
            self._loading_fields = False
        self.fields_dirty = False
        self._update_edit_state()

        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", hexdump(self.data, base, 0x180))
        self.draw_graph()

    def apply_current_edits(self) -> bool:
        if self.current_index is None:
            return False
        rec = self.records[self.current_index]
        base = rec.offset
        before_record = bytes(self.data[base:base + RECORD_SIZE])
        changed_fields: List[str] = []
        try:
            for spec in FIELD_SPECS:
                displayed = self.vars[spec.key].get()
                value = displayed.strip()
                off = base + spec.rel_offset

                if spec.kind == "str":
                    old_value = read_c_string(self.data, off, spec.max_len)
                    if old_value == displayed:
                        continue  # Preserve padding after the terminating NUL.
                    if old_value != value:
                        changed_fields.append(f"{spec.label}: {old_value!r} -> {value!r}")
                    write_c_string(self.data, off, spec.max_len, value)
                elif spec.kind == "f32":
                    old_value = read_f32(self.data, off)
                    if displayed == f"{old_value:.6g}":
                        continue  # Display rounding must not alter other tuning fields.
                    new_value = float(value)
                    if old_value != new_value:
                        changed_fields.append(f"{spec.label}: {old_value:.6g} -> {new_value:.6g}")
                    write_f32(self.data, off, new_value)
                elif spec.kind == "u32":
                    old_value = read_u32(self.data, off)
                    new_value = int(value, 0)
                    if old_value != new_value:
                        changed_fields.append(f"{spec.label}: {old_value} -> {new_value}")
                    write_u32(self.data, off, new_value)
                elif spec.kind == "u8":
                    old_value = read_u8(self.data, off)
                    new_value = int(value, 0)
                    if old_value != new_value:
                        changed_fields.append(f"{spec.label}: {old_value} -> {new_value}")
                    write_u8(self.data, off, new_value)

            after_record = bytes(self.data[base:base + RECORD_SIZE])
            record_diff = sum(1 for a, b in zip(before_record, after_record) if a != b)

            if record_diff:
                self.dirty = True
            self.fields_dirty = False
            self._update_edit_state()
            old_offset = rec.offset
            old_index = self.current_index
            self.records = detect_car_records(self.data)

            # Reload the same physical record offset. This is safer after changing car IDs,
            # manufacturer strings, or geometry refs that may duplicate another car.
            new_index = old_index
            for i, new_rec in enumerate(self.records):
                if new_rec.offset == old_offset:
                    new_index = i
                    break

            self.load_record(new_index)
            if changed_fields:
                self.log(f"Applied edits to record offset 0x{old_offset:X}; {record_diff} byte(s) changed in record.")
                for line in changed_fields:
                    self.log("  " + line)
            else:
                self.log(f"Apply edits clicked for record offset 0x{old_offset:X}; no field value changes detected.")
            return True
        except Exception as exc:
            self.data[base:base + RECORD_SIZE] = before_record
            messagebox.showerror("Apply edits failed", str(exc))
            return False

    def draw_graph(self) -> None:
        self.graph.delete("all")
        w = max(self.graph.winfo_width(), 320)
        h = max(self.graph.winfo_height(), 180)
        pad_l, pad_r, pad_t, pad_b = 44, 14, 22, 28
        x0, y0 = pad_l, h - pad_b
        x1, y1 = w - pad_r, pad_t

        self.graph.create_rectangle(0, 0, w, h, fill="white", outline="")
        for i in range(5):
            y = y0 - (y0 - y1) * i / 4
            self.graph.create_line(x0, y, x1, y, fill="#e5e5e5")
            self.graph.create_text(x0 - 8, y, text=f"{i/4:.2g}", anchor="e", font=("Arial", 8))

        vals = []
        for i in range(12):
            try:
                vals.append(float(self.vars[f"curve_{i:02d}"].get()))
            except Exception:
                vals.append(0.0)

        if vals:
            mn = min(0.0, min(vals))
            mx = max(1.0, max(vals))
            points = []
            for i, val in enumerate(vals):
                x = x0 + (x1 - x0) * i / max(1, len(vals) - 1)
                y = y0 - (y0 - y1) * ((val - mn) / max(0.0001, mx - mn))
                points.append((x, y))
            for a, b in zip(points, points[1:]):
                self.graph.create_line(a[0], a[1], b[0], b[1], fill="#1e5bff", width=2)
            for x, y in points:
                self.graph.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#1e5bff", outline="")

        self.graph.create_text(x0, h - 10, text="low RPM", anchor="w", font=("Arial", 8))
        self.graph.create_text(x1, h - 10, text="high RPM", anchor="e", font=("Arial", 8))
        self.graph.create_text(x0, 8, text="Blue: raw normalized curve", anchor="w", font=("Arial", 8))

    def adjust_curve_point(self, key: str, direction: int) -> None:
        if key not in CURVE_FIELDS:
            return
        try:
            current = float(self.vars[key].get().strip())
            step = abs(float(self.curve_step_var.get().strip()))
            if step <= 0 or not (step < 1000):
                raise ValueError
        except Exception:
            messagebox.showerror(
                "Invalid curve adjustment",
                "Enter valid numeric curve values and a positive per-point step, such as 0.01.",
            )
            return
        updated = current + (step if direction > 0 else -step)
        self.vars[key].set(f"{updated:.6g}")
        self.draw_graph()
        try:
            self.field_entries[key].focus_set()
            spec = next(item for item in FIELD_SPECS if item.key == key)
            self._show_field_help(spec)
        except Exception:
            pass

    def scale_curve(self, factor: float) -> None:
        for key in CURVE_FIELDS:
            try:
                self.vars[key].set(f"{float(self.vars[key].get()) * factor:.6g}")
            except Exception:
                pass
        self.draw_graph()

    def refresh_saved_pair(self) -> None:
        """Reload external workspace edits while keeping the selected car."""
        if not self.file_path or self.pair_saving:
            return
        if self.loaded_revision == pair_revision(self.file_path):
            return
        if self.dirty or self.fields_dirty:
            raise RuntimeError("GLOBALB changed in another editor. Preserve pending values and reopen the pair.")
        selected = self.records[self.current_index].offset if self.current_index is not None else None
        self.open_path(self.file_path)
        for record in self.records:
            if record.offset == selected:
                self.select_index(record.index)
                break
        self.log("Reloaded saved GLOBALB changes into Car data.")

    def _is_loaded_companion(self, path: Path) -> bool:
        if not self.file_path:
            return False
        pair = resolve_globalb_pair_paths(self.file_path)
        return path.resolve() in (pair.bun.resolve(), pair.lzc.resolve())

    def save_replace_source(self) -> None:
        """Save one edited payload to both GLOBALB.BUN and GLOBALB.LZC.

        Runtime QA showed that HP2 PS2 can consume different systems from the
        two companion files. Keeping them synchronized prevents traffic/front-
        end data and performance data from silently diverging.
        """
        if not self.file_path:
            messagebox.showwarning("No source", "Open GLOBALB first.")
            return
        try:
            self.refresh_saved_pair()
            if not self._confirm_external_source_save():
                return
            if self.current_index is not None and not self.apply_current_edits():
                return
            self.save_globalb_pair_background()
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))

    def save_globalb_pair_background(self) -> None:
        if not self.file_path:
            raise RuntimeError("Open GLOBALB first.")

        data_snapshot = bytes(self.data)
        opened_path = Path(self.file_path)
        paths = resolve_globalb_pair_paths(opened_path)
        expected = self.loaded_revision

        if not paths.lzc.exists():
            raise RuntimeError(
                "The companion GLOBALB.LZC is required as the compression template.\n\n"
                f"Expected: {paths.lzc}"
            )

        if getattr(self, "pair_saving", False):
            return
        self.pair_saving = True
        self.log("Saving synchronized GLOBALB pair from one edited payload...")
        self.log(f"  Source of truth: {opened_path.name}")
        self.log(f"  BUN output: {paths.bun}")
        self.log(f"  LZC output: {paths.lzc}")
        self.config(cursor="watch")

        def worker():
            try:
                report = save_synchronized_globalb_pair(
                    data_snapshot, opened_path, expected_revision=expected
                )
                self.log("GLOBALB pair save passed.")
                self.log(f"  BUN SHA256:          {report.bun_sha256}")
                self.log(f"  LZC file SHA256:     {report.lzc_file_sha256}")
                self.log(f"  LZC unpacked SHA256: {report.lzc_unpacked_sha256}")
                self.log("  BUN and decompressed LZC are byte-identical.")
                def mark_saved():
                    if self.file_path == opened_path:
                        self.loaded_revision = (report.bun_sha256, report.lzc_file_sha256)
                        self.dirty = bytes(self.data) != data_snapshot
                        self._update_edit_state()
                self.after(0, mark_saved)
                if self.on_saved:
                    self.after(0, lambda p=report.paths.bun: self.on_saved(p))
                    self.after(0, lambda p=report.paths.lzc: self.on_saved(p))
                msg = (
                    "Saved and verified both GLOBALB files from the same edited data:\n\n"
                    f"{report.paths.bun.name} ({report.bun_size:,} bytes)\n"
                    f"{report.paths.lzc.name} ({report.lzc_size:,} bytes)\n\n"
                    "BUN SHA256 matches the decompressed LZC SHA256."
                )
                self.after(0, lambda msg=msg: messagebox.showinfo("GLOBALB pair saved", msg))
            except Exception as exc:
                err = str(exc)
                self.log(f"ERROR: synchronized GLOBALB save failed: {err}")
                self.after(0, lambda err=err: messagebox.showerror("GLOBALB pair save failed", err))
            finally:
                self.pair_saving = False
                self.after(0, lambda: self.config(cursor=""))

        threading.Thread(target=worker, daemon=True).start()

    def verify_saved_changes(self) -> None:
        if not self.file_path:
            messagebox.showwarning("No source", "Open GLOBALB first.")
            return

        paths = resolve_globalb_pair_paths(self.file_path)
        missing = [str(p) for p in (paths.bun, paths.lzc) if not p.exists()]
        if missing:
            messagebox.showwarning(
                "Missing GLOBALB companion",
                "The synchronized pair is incomplete:\n\n" + "\n".join(missing),
            )
            return

        try:
            bun_data = paths.bun.read_bytes()
            lzc_file = paths.lzc.read_bytes()
            lzc_unpacked = decompress_lzc_bytes(lzc_file)
            synchronized = bun_data == lzc_unpacked

            bun_backup = paths.bun.with_suffix(paths.bun.suffix + ".bak")
            lzc_backup = paths.lzc.with_suffix(paths.lzc.suffix + ".bak")
            bun_diff = count_file_differences(paths.bun, bun_backup) if bun_backup.exists() else None
            lzc_diff = count_file_differences(paths.lzc, lzc_backup) if lzc_backup.exists() else None

            lines = [
                f"GLOBALB pair synchronized: {'YES' if synchronized else 'NO'}",
                "",
                f"BUN: {paths.bun}",
                f"BUN size: {len(bun_data):,} bytes",
                f"BUN SHA256: {hashlib.sha256(bun_data).hexdigest()}",
                "",
                f"LZC: {paths.lzc}",
                f"LZC file size: {len(lzc_file):,} bytes",
                f"LZC file SHA256: {hashlib.sha256(lzc_file).hexdigest()}",
                f"LZC unpacked size: {len(lzc_unpacked):,} bytes",
                f"LZC unpacked SHA256: {hashlib.sha256(lzc_unpacked).hexdigest()}",
            ]
            if bun_diff is not None:
                lines.extend([
                    "",
                    f"BUN different bytes vs .bak: {bun_diff[0]:,}",
                    "BUN first diff offsets: " + (", ".join(hex(x) for x in bun_diff[1]) if bun_diff[1] else "(none)"),
                ])
            if lzc_diff is not None:
                lines.extend([
                    "",
                    f"LZC different bytes vs .bak: {lzc_diff[0]:,}",
                    "LZC first diff offsets: " + (", ".join(hex(x) for x in lzc_diff[1]) if lzc_diff[1] else "(none)"),
                ])
            if not synchronized:
                diff_offsets = [i for i, (a, b) in enumerate(zip(bun_data, lzc_unpacked)) if a != b]
                if len(bun_data) != len(lzc_unpacked):
                    diff_offsets.extend(range(min(len(bun_data), len(lzc_unpacked)), max(len(bun_data), len(lzc_unpacked))))
                lines.extend([
                    "",
                    f"Uncompressed BUN/LZC different bytes: {len(diff_offsets):,}",
                    "First payload diff offsets: " + (", ".join(hex(x) for x in diff_offsets[:16]) if diff_offsets else "(none)"),
                ])

            msg = "\n".join(lines)
            self.log("GLOBALB pair verification:")
            for line in lines:
                self.log("  " + line)
            messagebox.showinfo("GLOBALB pair verification", msg)
        except Exception as exc:
            messagebox.showerror("GLOBALB verification failed", str(exc))

    def save_edited_data_as_bun(self) -> None:
        """Useful when GLOBALB.LZC is open: save the edited decompressed payload as GLOBALB.BUN."""
        if not self.file_path:
            messagebox.showwarning("No source", "Open GLOBALB first.")
            return
        if self.current_index is not None:
            if not self.apply_current_edits():
                return

        default = self.file_path.with_suffix(".BUN")
        out = filedialog.asksaveasfilename(
            title="Save edited GLOBALB data as BUN",
            initialfile=default.name,
            initialdir=str(default.parent),
            defaultextension=".BUN",
            filetypes=[("BUN files", "*.BUN"), ("All files", "*.*")],
        )
        if not out:
            return
        out_path = Path(out)
        if self._is_loaded_companion(out_path):
            self.save_replace_source()
            return
        data_bytes = bytes(self.data)
        backup = out_path.with_suffix(out_path.suffix + ".bak")
        if out_path.exists() and not backup.exists():
            shutil.copyfile(out_path, backup)
        out_path.write_bytes(data_bytes)
        self.log(f"Saved edited decompressed GLOBALB data as BUN: {out_path}")
        if backup.exists():
            diff_count, first = count_file_differences(out_path, backup)
            self.log(f"BUN save verification: {diff_count:,} byte(s) differ from .bak.")
            if first:
                self.log("  First diff offsets: " + ", ".join(hex(x) for x in first))
        if self.on_saved:
            self.on_saved(out_path)


    def save_as(self) -> None:
        if not self.file_path:
            messagebox.showwarning("No source", "Open GLOBALB first.")
            return
        initial = self.file_path.name
        out = filedialog.asksaveasfilename(
            title="Save GLOBALB as",
            initialfile=initial,
            defaultextension=self.file_path.suffix,
            filetypes=[("GLOBALB", "*.BUN *.LZC"), ("All files", "*.*")],
        )
        if out:
            out_path = Path(out)
            if self._is_loaded_companion(out_path):
                self.save_replace_source()
                return
            try:
                if out_path.suffix.upper() == ".LZC":
                    if self.current_index is not None and not self.apply_current_edits():
                        return
                    self.save_to_path_background(out_path)
                else:
                    self.save_to_path(out_path)
            except Exception as exc:
                messagebox.showerror("Save As failed", str(exc))

    def save_to_path_background(self, out_path: Path) -> None:
        """Run potentially slow LZC compression outside the Tk main thread."""
        data_snapshot = bytes(self.data)
        current_index_snapshot = self.current_index
        path_snapshot = Path(out_path)

        self.log(f"Starting background save: {path_snapshot}")
        self.config(cursor="watch")

        def worker():
            old_data = self.data
            old_skip = getattr(self, "_skip_apply_for_save", False)
            try:
                self.data = bytearray(data_snapshot)
                self._skip_apply_for_save = True
                self.save_to_path(path_snapshot)
                self.after(0, lambda: messagebox.showinfo("Save complete", f"Saved:\n{path_snapshot}"))
            except Exception as exc:
                err = str(exc)
                self.log(f"ERROR: background save failed: {err}")
                self.after(0, lambda err=err: messagebox.showerror("Save failed", err))
            finally:
                self.data = old_data
                self.current_index = current_index_snapshot
                self._skip_apply_for_save = old_skip
                self.after(0, lambda: self.config(cursor=""))

        threading.Thread(target=worker, daemon=True).start()


    def save_to_path(self, out_path: Path) -> None:
        if not getattr(self, "_skip_apply_for_save", False) and self.current_index is not None:
            if not self.apply_current_edits():
                return

        data_bytes = bytes(self.data)

        backup = out_path.with_suffix(out_path.suffix + ".bak")
        if out_path.exists() and not backup.exists():
            shutil.copyfile(out_path, backup)

        if out_path.suffix.upper() == ".LZC":
            template = self.source_lzc_path or out_path
            if not template.exists():
                raise RuntimeError("Need original/source GLOBALB.LZC as template.")

            with tempfile.TemporaryDirectory(prefix="hp2_globalb_save_") as td:
                temp_bun = Path(td) / "GLOBALB.BUN"
                temp_bun.write_bytes(data_bytes)

                saved = False
                backend_mode = self.get_lzc_backend_mode() if hasattr(self, "get_lzc_backend_mode") else "native"
                external_tool = self.get_lzc_tool() if hasattr(self, "get_lzc_tool") else None
                external_template = self.get_lzc_command_template() if hasattr(self, "get_lzc_command_template") else ""
                self.log(f"LZC backend mode: {backend_mode}")

                if backend_mode == "external":
                    if not external_tool or not external_template:
                        raise RuntimeError(
                            "External LZC backend selected, but no external tool and command template are configured."
                        )
                    external_pack_lzc_from_bun(
                        temp_bun,
                        out_path,
                        template,
                        external_tool,
                        external_template,
                        self.get_quickbms(),
                        log=self.log,
                    )
                    self.log("Saved patched LZC via external backend.")
                    saved = True
                elif backend_mode == "quickbms":
                    quickbms = self.get_quickbms()
                    if quickbms is None:
                        raise RuntimeError("QuickBMS backend selected, but QuickBMS was not found.")
                    self.log("Using legacy QuickBMS reimport backend only.")
                    quickbms_pack_lzc_from_bun(temp_bun, out_path, template, quickbms)
                    saved = True

                if not saved:
                    # Native is the recommended backend. Old v0.6.x 'auto' and
                    # 'pybig' settings are migrated to native by get_lzc_backend_mode().
                    self.log("Compressing with the built-in native HP2 EA COMP encoder...")
                    native_pack_lzc_from_bun(temp_bun, out_path, template, log=self.log)

            ok, detail = verify_lzc_payload_matches_bun(out_path, data_bytes)
            if not ok:
                raise RuntimeError("LZC save verification failed: " + detail)
            self.log(f"Saved patched LZC: {out_path}")
            self.log("LZC save verification passed: decompressed payload matches edited GLOBALB data.")
        else:
            out_path.write_bytes(bytes(self.data))
            self.log(f"Saved patched BUN: {out_path}")

        if backup.exists():
            diff_count, first = count_file_differences(out_path, backup)
            self.log(f"Save verification for {out_path.name}: {diff_count:,} byte(s) differ from .bak.")
            if first:
                self.log("  First diff offsets: " + ", ".join(hex(x) for x in first))
            if diff_count == 0:
                self.log(f"WARNING: {out_path.name} is byte-identical to its .bak. The save did not change this file.")
            else:
                self.log(f"  Current SHA256: {sha256_file(out_path)}")
                self.log(f"  Backup  SHA256: {sha256_file(backup)}")

        self.dirty = False
        self.fields_dirty = False
        self.after(0, self._update_edit_state)
        if self.on_saved:
            self.after(0, lambda out_path=out_path: self.on_saved(out_path))



# ---------------------------
# Generic FRONTB / INGAMEB / bundle string editor
# ---------------------------

@dataclass
class StringEntry:
    offset: int
    max_len: int
    value: str
    category: str


ASCII_RE = re.compile(rb"[A-Za-z0-9_./\\:()' +,\-\[\]#&]{3,}")


KNOWN_SHORT_STRINGS = {
    "YES", "NO", "ON", "OFF", "OK", "LAP", "MAP", "HUD", "RPM", "MPH",
    "CAM", "CAR", "COP", "POS", "NOS", "RVM", "FOV", "AUDIO", "PAUSE"
}


def is_likely_gibberish_string(value: str) -> bool:
    s = value.strip()
    if len(s) < 3:
        return True

    upper = s.upper()
    if "\\" in s or "/" in s or "." in s or "_" in s:
        return False
    if upper in KNOWN_SHORT_STRINGS:
        return False
    if any(prefix in upper for prefix in (
        "FONT", "CAR", "COP", "PURSUIT", "ROCKET", "SMOKE", "SHIFT", "NEEDLE",
        "GAUGE", "MAP", "LAP", "PAUSE", "AUDIO", "REPLAY", "RACE", "RESULT",
        "TRACK", "MENU", "BUTTON", "DIAL", "NITRO", "HELI", "ICON", "MARKER",
        "DRIVER", "TICKET", "ROAD", "SPIKE", "BARREL", "DAMAGE", "TIME", "BONUS",
    )):
        return False

    alnum = [c for c in s if c.isalnum()]
    if not alnum:
        return True

    most_common = max(s.count(c) for c in set(s))
    if len(s) >= 6 and most_common / max(1, len(s)) >= 0.65:
        return True

    letters = [c for c in s if c.isalpha()]
    digits = [c for c in s if c.isdigit()]
    vowels = [c for c in letters if c.lower() in "aeiou"]

    if len(s) <= 4:
        if not vowels and upper not in KNOWN_SHORT_STRINGS:
            return True
        if digits and len(letters) <= 2:
            return True

    if letters and not vowels and "_" not in s and len(s) <= 8:
        return True

    if digits and len(digits) / max(1, len(alnum)) > 0.45 and not any(ch in s for ch in "_- "):
        return True

    if letters and len(letters) >= 5:
        vowel_ratio = len(vowels) / len(letters)
        if vowel_ratio < 0.12 and s.lower() == s:
            return True

    return False



def detect_string_entries(data: bytes | bytearray) -> List[StringEntry]:
    entries: List[StringEntry] = []
    seen: set[int] = set()
    raw = bytes(data)
    for match in ASCII_RE.finditer(raw):
        start = match.start()
        if start in seen:
            continue
        end = match.end()
        term = raw.find(b"\x00", end)
        if term == -1 or term - start > 128:
            continue
        value_bytes = raw[start:term]
        try:
            value = value_bytes.decode("ascii")
        except Exception:
            continue
        value = value.strip("\x00")
        if len(value) < 3 or not any(c.isalpha() for c in value):
            continue
        cap = (term - start) + 1
        pos = term + 1
        while pos < len(raw) and pos - start < 128 and raw[pos] in (0x00, 0xCC):
            cap += 1
            pos += 1
        upper = value.upper()
        if upper.endswith(".TPK") or "TEXTURES" in upper:
            cat = "texture pack path"
        elif upper.endswith(".BIN") or upper.endswith(".LZC") or "\\" in value or "/" in value:
            cat = "path/reference"
        elif upper in ("FRONTEND", "INGAME", "GLOBAL"):
            cat = "bundle marker"
        elif upper.startswith(("FONT_", "CARLOGO", "PURSUIT", "COP", "ROCKET", "SMOKEBOMB", "SHIFT", "NEEDLE", "MAP", "GAUGE")):
            cat = "texture/name"
        elif is_likely_gibberish_string(value):
            cat = "gibberish/noise"
        else:
            cat = "string/name"
        entries.append(StringEntry(start, cap, value, cat))
        seen.add(start)
    entries.sort(key=lambda e: e.offset)
    return entries


class GenericBundleEditorFrame(ttk.Frame):
    def __init__(self, master, log: Callable[[str], None], get_quickbms: Callable[[], Optional[Path]], on_saved: Optional[Callable[[Path], None]] = None):
        super().__init__(master)
        self.log = log
        self.get_quickbms = get_quickbms
        self.on_saved = on_saved
        self.file_path: Optional[Path] = None
        self.source_lzc_path: Optional[Path] = None
        self.data: bytearray = bytearray()
        self.entries: List[StringEntry] = []
        self.current_entry: Optional[StringEntry] = None
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        top = ttk.Frame(self)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
        top.columnconfigure(2, weight=1)
        ttk.Button(top, text="Open FRONTB/INGAMEB BUN/LZC", command=self.open_dialog).grid(row=0, column=0, padx=2)
        ttk.Button(top, text="Save / Replace Source", command=self.save_replace_source).grid(row=0, column=1, padx=2)
        self.path_label = ttk.Label(top, text="No bundle loaded")
        self.path_label.grid(row=0, column=2, sticky="w", padx=8)
        left = ttk.Frame(self)
        left.grid(row=1, column=0, sticky="nsew", padx=6, pady=4)
        left.rowconfigure(4, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text="Filter").grid(row=0, column=0, sticky="w")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.populate_list())
        ttk.Entry(left, textvariable=self.filter_var, width=42).grid(row=1, column=0, sticky="ew")
        self.category_var = tk.StringVar(value="All")
        cats = ["All", "path/reference", "texture pack path", "texture/name", "bundle marker", "string/name", "gibberish/noise"]
        ttk.Combobox(left, textvariable=self.category_var, values=cats, state="readonly", width=38).grid(row=2, column=0, sticky="ew", pady=(3, 0))
        self.category_var.trace_add("write", lambda *_: self.populate_list())
        self.show_gibberish_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            left,
            text="Show suspected gibberish/noise",
            variable=self.show_gibberish_var,
            command=self.populate_list,
        ).grid(row=3, column=0, sticky="w", pady=(3, 0))
        list_frame = ttk.Frame(left)
        list_frame.grid(row=4, column=0, sticky="nsew", pady=4)
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(list_frame, width=54, exportselection=False)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        bundle_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        bundle_scroll.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=bundle_scroll.set)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        right = ttk.Frame(self)
        right.grid(row=1, column=1, sticky="nsew", padx=6, pady=4)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(7, weight=1)
        self.offset_var = tk.StringVar(); self.cat_var = tk.StringVar(); self.max_var = tk.StringVar(); self.current_var = tk.StringVar(); self.new_var = tk.StringVar()
        labels = [("Offset", self.offset_var, True), ("Category", self.cat_var, True), ("Max bytes", self.max_var, True), ("Current", self.current_var, True), ("New value", self.new_var, False)]
        for i, (label, var, ro) in enumerate(labels):
            ttk.Label(right, text=label).grid(row=i, column=0, sticky="w")
            ttk.Entry(right, textvariable=var, state=("readonly" if ro else "normal")).grid(row=i, column=1, sticky="ew")
        buttons = ttk.Frame(right)
        buttons.grid(row=5, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Button(buttons, text="Apply same-length/shorter string edit", command=self.apply_edit).pack(side="left", padx=2)
        ttk.Button(buttons, text="Patch .LZC refs to .BUN refs", command=self.patch_lzc_to_bun_refs).pack(side="left", padx=2)
        ttk.Button(buttons, text="Rescan", command=self.rescan).pack(side="left", padx=2)
        self.summary_var = tk.StringVar(value="Open a bundle to scan strings.")
        ttk.Label(right, textvariable=self.summary_var).grid(row=6, column=0, columnspan=2, sticky="w")
        self.raw_text = tk.Text(right, wrap="none", font=("Consolas", 9), height=20)
        self.raw_text.grid(row=7, column=0, columnspan=2, sticky="nsew")

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(title="Open FRONTB/INGAMEB/GLOBALB BUN or LZC", filetypes=[("BUN/LZC files", "*.BUN *.LZC"), ("All files", "*.*")])
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        self.file_path = path
        self.source_lzc_path = None
        if path.suffix.upper() == ".LZC":
            self.data = bytearray(decompress_lzc_bytes(path.read_bytes()))
            self.source_lzc_path = path
            self.log("Opened LZC with the built-in native EA COMP decoder.")
        else:
            self.data = bytearray(path.read_bytes())
        self.rescan()
        self.path_label.config(text=f"{path} ({len(self.entries)} detected strings)")
        self.log(f"Loaded {path.name}; detected {len(self.entries)} editable/safe-ish strings.")

    def rescan(self) -> None:
        self.entries = detect_string_entries(self.data)
        self.populate_list()
        noise_count = sum(1 for e in self.entries if e.category == "gibberish/noise")
        visible_count = len(self._visible_entries())
        self.summary_var.set(
            f"Detected {len(self.entries)} strings ({noise_count} suspected noise hidden by default). "
            f"Showing {visible_count}. Edits must fit original fixed-size slots."
        )
        if self.entries:
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(0)
            self.listbox.activate(0)
            self.load_entry(self.entries[0])

    def _visible_entries(self) -> List[StringEntry]:
        q = self.filter_var.get().strip().upper()
        cat = self.category_var.get()
        show_noise = getattr(self, "show_gibberish_var", tk.BooleanVar(value=False)).get()
        out = []
        for e in self.entries:
            if e.category == "gibberish/noise" and not show_noise and cat != "gibberish/noise":
                continue
            if cat != "All" and e.category != cat:
                continue
            label = f"0x{e.offset:08X}  [{e.category}]  {e.value}"
            if q and q not in label.upper():
                continue
            out.append(e)
        return out

    def populate_list(self) -> None:
        if not hasattr(self, "listbox"):
            return
        self.listbox.delete(0, "end")
        for e in self._visible_entries():
            self.listbox.insert("end", f"0x{e.offset:08X}  [{e.category}]  {e.value}")

    def on_select(self, _event=None) -> None:
        if not self.listbox.curselection():
            return
        visible = self._visible_entries()
        idx = self.listbox.curselection()[0]
        if 0 <= idx < len(visible):
            self.load_entry(visible[idx])

    def load_entry(self, entry: StringEntry) -> None:
        self.current_entry = entry
        self.offset_var.set(f"0x{entry.offset:08X}")
        self.cat_var.set(entry.category)
        self.max_var.set(str(entry.max_len))
        self.current_var.set(entry.value)
        self.new_var.set(entry.value)
        start = max(0, entry.offset - 0x40)
        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", hexdump(self.data, start, 0x160))

    def apply_edit(self) -> None:
        if not self.current_entry:
            return
        entry = self.current_entry
        new_value = self.new_var.get()
        encoded = new_value.encode("ascii", errors="strict")
        if len(encoded) + 1 > entry.max_len:
            messagebox.showerror("Too long", f"New value requires {len(encoded) + 1} bytes, but slot has {entry.max_len}.")
            return
        self.data[entry.offset: entry.offset + entry.max_len] = b"\x00" * entry.max_len
        self.data[entry.offset: entry.offset + len(encoded)] = encoded
        self.log(f"Patched string at 0x{entry.offset:X}: {entry.value!r} -> {new_value!r}")
        self.rescan()

    def patch_lzc_to_bun_refs(self) -> None:
        if not self.data:
            return
        raw = bytes(self.data)
        count = 0
        for m in re.finditer(rb"\.LZC", raw, re.I):
            self.data[m.start():m.start() + 4] = b".BUN"
            count += 1
        self.log(f"Patched {count} .LZC references to .BUN references in loaded bundle.")
        self.rescan()
        messagebox.showinfo("Patch complete", f"Patched {count} .LZC references to .BUN references.")

    def save_replace_source(self) -> None:
        if not self.file_path:
            messagebox.showwarning("No file", "Open a file first.")
            return
        if (self.file_path.stem.upper() in {"FRONTB", "INGAMEB"}
                and self.file_path.with_suffix(".BUN").exists()
                and self.file_path.with_suffix(".LZC").exists()):
            try:
                # The same-stem pair writer also handles these COMP bundles.
                save_synchronized_globalb_pair(bytes(self.data), self.file_path)
                self.log(f"Saved and verified both companions for {self.file_path.stem}")
                if self.on_saved:
                    self.on_saved(self.file_path)
            except Exception as exc:
                messagebox.showerror("Could not save bundle pair", str(exc))
            return
        self.save_to_path(self.file_path)

    def save_to_path(self, out_path: Path) -> None:
        backup = out_path.with_suffix(out_path.suffix + ".bak")
        if out_path.exists() and not backup.exists():
            shutil.copyfile(out_path, backup)
        if out_path.suffix.upper() == ".LZC":
            template = self.source_lzc_path or out_path
            if not template.exists():
                raise RuntimeError("Need the original/source LZC as a template.")
            with tempfile.TemporaryDirectory(prefix="hp2_bundle_save_") as td:
                temp_bun = Path(td) / "payload.BUN"
                temp_bun.write_bytes(bytes(self.data))
                native_pack_lzc_from_bun(temp_bun, out_path, template, log=self.log)
            ok, detail = verify_lzc_payload_matches_bun(out_path, bytes(self.data))
            if not ok:
                raise RuntimeError("LZC save verification failed: " + detail)
            self.log(f"Saved patched LZC: {out_path}")
            self.log("LZC save verification passed: decompressed payload matches edited bundle data.")
        else:
            out_path.write_bytes(bytes(self.data))
            self.log(f"Saved patched BUN: {out_path}")
        if self.on_saved:
            self.on_saved(out_path)


# ---------------------------
# SLUS executable string editor
# ---------------------------


def patch_slus_lzc_to_bun_bytes(data: bytearray, log: Optional[Callable[[str], None]] = None) -> List[Tuple[int, str, str]]:
    """Patch known literal bundle refs in SLUS from .LZC to .BUN.

    Returns list of (offset, old, new). Same length patch only.
    """
    targets = [b"GLOBALB.LZC", b"INGAMEB.LZC", b"FRONTB.LZC"]
    patched: List[Tuple[int, str, str]] = []
    raw_upper = bytes(data).upper()
    for target in targets:
        start = 0
        repl = target.replace(b".LZC", b".BUN")
        while True:
            idx = raw_upper.find(target, start)
            if idx == -1:
                break
            data[idx: idx + len(repl)] = repl
            patched.append((idx, target.decode("ascii"), repl.decode("ascii")))
            start = idx + len(target)
    if log:
        log(f"SLUS patch LZC->BUN complete. Patched {len(patched)} references.")
        for idx, old, new in patched[:20]:
            log(f"  0x{idx:08X}: {old} -> {new}")
        if len(patched) > 20:
            log(f"  ... {len(patched) - 20} more")
    return patched


def slus_contains_globalb_bun(path: Path) -> bool:
    return path.exists() and b"GLOBALB.BUN" in path.read_bytes().upper()


class SlusEditorFrame(ttk.Frame):
    def __init__(self, master, log: Callable[[str], None], on_saved: Optional[Callable[[Path], None]] = None):
        super().__init__(master)
        self.log = log
        self.on_saved = on_saved
        self.file_path: Optional[Path] = None
        self.data: bytearray = bytearray()
        self.entries: List[StringEntry] = []
        self.current_entry: Optional[StringEntry] = None
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        top = ttk.Frame(self)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
        top.columnconfigure(5, weight=1)
        ttk.Button(top, text="Open SLUS_203.62", command=self.open_dialog).grid(row=0, column=0, padx=2)
        ttk.Button(top, text="Save / Replace Source", command=self.save_replace_source).grid(row=0, column=1, padx=2)
        ttk.Button(top, text="Patch LZC -> BUN refs", command=self.patch_lzc_refs).grid(row=0, column=2, padx=2)
        ttk.Button(top, text="Probe: break GLOBALB.LZC", command=lambda: self.probe_break_ref("GLOBALB.LZC")).grid(row=0, column=3, padx=2)
        ttk.Button(top, text="Probe: break GLOBALB.BUN", command=lambda: self.probe_break_ref("GLOBALB.BUN")).grid(row=0, column=4, padx=2)
        self.path_label = ttk.Label(top, text="No SLUS loaded")
        self.path_label.grid(row=0, column=5, sticky="w", padx=8)
        left = ttk.Frame(self)
        left.grid(row=1, column=0, sticky="nsew", padx=6, pady=4)
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text="Filter").grid(row=0, column=0, sticky="w")
        self.filter_var = tk.StringVar(value="LZC")
        self.filter_var.trace_add("write", lambda *_: self.populate_list())
        ttk.Entry(left, textvariable=self.filter_var).grid(row=1, column=0, sticky="ew")
        self.listbox = tk.Listbox(left, width=58, exportselection=False)
        self.listbox.grid(row=2, column=0, sticky="nsew", pady=4)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        right = ttk.Frame(self)
        right.grid(row=1, column=1, sticky="nsew", padx=6, pady=4)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(6, weight=1)
        self.offset_var = tk.StringVar(); self.max_var = tk.StringVar(); self.current_var = tk.StringVar(); self.new_var = tk.StringVar()
        labels = [("Offset", self.offset_var, True), ("Max bytes", self.max_var, True), ("Current", self.current_var, True), ("New value", self.new_var, False)]
        for i, (label, var, ro) in enumerate(labels):
            ttk.Label(right, text=label).grid(row=i, column=0, sticky="w")
            ttk.Entry(right, textvariable=var, state=("readonly" if ro else "normal")).grid(row=i, column=1, sticky="ew")
        ttk.Button(right, text="Apply same-length/shorter string edit", command=self.apply_edit).grid(row=4, column=0, columnspan=2, sticky="ew", pady=6)
        self.summary_var = tk.StringVar(value="Experimental: patch executable string refs only. Keep backups.")
        ttk.Label(right, textvariable=self.summary_var).grid(row=5, column=0, columnspan=2, sticky="w")
        self.raw_text = tk.Text(right, wrap="none", font=("Consolas", 9))
        self.raw_text.grid(row=6, column=0, columnspan=2, sticky="nsew")

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(title="Open SLUS executable", filetypes=[("PS2 executable", "SLUS_*.* SLES_*.* SCUS_*.* SCES_*.*"), ("All files", "*.*")])
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        self.file_path = path
        self.data = bytearray(path.read_bytes())
        self.rescan()
        self.path_label.config(text=f"{path} ({len(self.entries)} detected strings)")
        self.log(f"Loaded executable {path.name}; detected {len(self.entries)} strings.")

    def rescan(self) -> None:
        self.entries = detect_string_entries(self.data)
        self.populate_list()
        lzc_count = sum(1 for e in self.entries if ".LZC" in e.value.upper())
        bun_count = sum(1 for e in self.entries if ".BUN" in e.value.upper())
        self.summary_var.set(f"Detected {len(self.entries)} strings. LZC refs: {lzc_count}. BUN refs: {bun_count}.")

    def visible_entries(self) -> List[StringEntry]:
        q = self.filter_var.get().strip().upper()
        out = []
        for e in self.entries:
            label = f"0x{e.offset:08X}  {e.value}"
            if q and q not in label.upper():
                continue
            out.append(e)
        return out

    def populate_list(self) -> None:
        if not hasattr(self, "listbox"):
            return
        self.listbox.delete(0, "end")
        for e in self.visible_entries():
            self.listbox.insert("end", f"0x{e.offset:08X}  {e.value}")

    def on_select(self, _event=None) -> None:
        if not self.listbox.curselection():
            return
        visible = self.visible_entries()
        idx = self.listbox.curselection()[0]
        if 0 <= idx < len(visible):
            self.load_entry(visible[idx])

    def load_entry(self, entry: StringEntry) -> None:
        self.current_entry = entry
        self.offset_var.set(f"0x{entry.offset:08X}")
        self.max_var.set(str(entry.max_len))
        self.current_var.set(entry.value)
        self.new_var.set(entry.value)
        start = max(0, entry.offset - 0x40)
        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", hexdump(self.data, start, 0x180))

    def apply_edit(self) -> None:
        if not self.current_entry:
            return
        entry = self.current_entry
        new_value = self.new_var.get()
        encoded = new_value.encode("ascii", errors="strict")
        if len(encoded) + 1 > entry.max_len:
            messagebox.showerror("Too long", f"New value requires {len(encoded) + 1} bytes, slot has {entry.max_len}.")
            return
        self.data[entry.offset: entry.offset + entry.max_len] = b"\x00" * entry.max_len
        self.data[entry.offset: entry.offset + len(encoded)] = encoded
        self.log(f"Patched executable string at 0x{entry.offset:X}: {entry.value!r} -> {new_value!r}")
        self.rescan()

    def probe_break_ref(self, target: str) -> None:
        """Patch a specific GLOBALB ref to a missing same-length filename.

        This is a source-detection probe:
        - break GLOBALB.LZC and boot.
        - break GLOBALB.BUN and boot.
        Whichever break changes boot/loading behavior is likely the path the game is using.
        """
        if not self.data:
            messagebox.showwarning("No SLUS", "Open the SLUS executable first.")
            return

        target_b = target.encode("ascii")
        replacement = target_b.replace(b".LZC", b".BAD").replace(b".BUN", b".BAD")
        if len(replacement) != len(target_b):
            messagebox.showerror("Probe failed", "Internal probe replacement length mismatch.")
            return

        raw_upper = bytes(self.data).upper()
        idxs = [m.start() for m in re.finditer(re.escape(target_b), raw_upper, flags=re.I)]
        if not idxs:
            messagebox.showinfo("Not found", f"{target} was not found in this SLUS.")
            self.log(f"SLUS probe: {target} not found.")
            return

        for idx in idxs:
            self.data[idx:idx + len(replacement)] = replacement

        self.log(f"SLUS probe patched {len(idxs)} occurrence(s): {target} -> {replacement.decode('ascii')}")
        self.log("Save / Replace Source, create a Direct patched ISO, then boot to see if this path is used.")
        self.rescan()
        messagebox.showinfo(
            "Probe patch applied",
            f"Patched {len(idxs)} occurrence(s):\n{target} -> {replacement.decode('ascii')}\n\n"
            "Save / Replace Source, build 5A Direct patched ISO, and boot.\n"
            "If this breaks loading, the game probably uses that path."
        )


    def patch_lzc_refs(self) -> None:
        if not self.data:
            messagebox.showwarning("No SLUS", "Open the SLUS executable first.")
            return
        patched = patch_slus_lzc_to_bun_bytes(self.data, self.log)
        self.rescan()
        messagebox.showinfo("Patch complete", f"Patched {len(patched)} GLOBALB/INGAMEB/FRONTB .LZC references to .BUN.")

    def save_replace_source(self) -> None:
        if not self.file_path:
            messagebox.showwarning("No file", "Open SLUS first.")
            return
        backup = self.file_path.with_suffix(self.file_path.suffix + ".bak")
        if not backup.exists():
            shutil.copyfile(self.file_path, backup)
        self.file_path.write_bytes(bytes(self.data))
        self.log(f"Saved executable: {self.file_path}")
        if self.on_saved:
            self.on_saved(self.file_path)


# ---------------------------
# MSB / raw PS2 ADPCM engine sound bank editor
# ---------------------------

PSX_ADPCM_COEFS = [(0, 0), (60, 0), (115, -52), (98, -55), (122, -60)]


@dataclass
class MsbSegment:
    index: int
    start_block: int
    end_block: int

    @property
    def block_count(self) -> int:
        return self.end_block - self.start_block + 1

    @property
    def sample_count(self) -> int:
        return self.block_count * 28


def detect_msb_segments(data: bytes | bytearray) -> List[MsbSegment]:
    """Detect sequential PS2/PSX ADPCM segments by flag pattern.

    For NEWEBMW.MSB, each segment starts with a block flag 0, has a loop-start-ish
    flag 6 in the next block, regular flag 2 blocks, and ends with flag 3.
    """
    if len(data) % 16 != 0:
        raise ValueError("MSB size is not divisible by 16; not a raw ADPCM block bank?")
    blocks = [bytes(data[i:i + 16]) for i in range(0, len(data), 16)]
    starts = [i for i, block in enumerate(blocks) if block[1] == 0]
    if not starts:
        starts = [0]
    segments: List[MsbSegment] = []
    for idx, start in enumerate(starts):
        end = (starts[idx + 1] if idx + 1 < len(starts) else len(blocks)) - 1
        if end >= start:
            segments.append(MsbSegment(idx, start, end))
    return segments


def decode_psx_adpcm_blocks(raw: bytes) -> List[int]:
    s1 = 0
    s2 = 0
    pcm: List[int] = []
    for off in range(0, len(raw) // 16 * 16, 16):
        block = raw[off:off + 16]
        pred_shift = block[0]
        pred = (pred_shift >> 4) & 0xF
        shift = pred_shift & 0x0F
        if pred >= len(PSX_ADPCM_COEFS):
            pred = 0
        c0, c1 = PSX_ADPCM_COEFS[pred]
        for byte in block[2:16]:
            for nib in (byte & 0x0F, (byte >> 4) & 0x0F):
                if nib >= 8:
                    nib -= 16
                sample = (nib << 12)
                sample = sample >> shift if shift <= 12 else sample >> 12
                sample += ((s1 * c0 + s2 * c1 + 32) >> 6)
                sample = max(-32768, min(32767, sample))
                pcm.append(sample)
                s2 = s1
                s1 = sample
    return pcm


def _decode_block_with_state(block_payload: bytes, pred: int, shift: int, s1: int, s2: int) -> Tuple[List[int], int, int]:
    c0, c1 = PSX_ADPCM_COEFS[pred]
    pcm: List[int] = []
    for byte in block_payload:
        for nib in (byte & 0x0F, (byte >> 4) & 0x0F):
            if nib >= 8:
                nib -= 16
            sample = (nib << 12)
            sample = sample >> shift if shift <= 12 else sample >> 12
            sample += ((s1 * c0 + s2 * c1 + 32) >> 6)
            sample = max(-32768, min(32767, sample))
            pcm.append(sample)
            s2 = s1
            s1 = sample
    return pcm, s1, s2


def encode_pcm_to_psx_adpcm_blocks(pcm: List[int], block_count: int) -> bytes:
    """Simple brute-force PSX ADPCM encoder.

    This is experimental but good enough for replacement testing. It encodes exactly
    block_count ADPCM blocks, padding/truncating PCM to block_count*28 samples.
    """
    total_samples = block_count * 28
    pcm = [max(-32768, min(32767, int(x))) for x in pcm[:total_samples]]
    if len(pcm) < total_samples:
        pcm += [0] * (total_samples - len(pcm))

    out = bytearray()
    s1 = 0
    s2 = 0

    for block_index in range(block_count):
        samples = pcm[block_index * 28:(block_index + 1) * 28]
        best = None

        for pred in range(5):
            c0, c1 = PSX_ADPCM_COEFS[pred]
            for shift in range(0, 13):
                nibbles: List[int] = []
                ds1, ds2 = s1, s2
                decoded: List[int] = []
                err = 0

                for sample in samples:
                    predicted = ((ds1 * c0 + ds2 * c1 + 32) >> 6)
                    residual = sample - predicted
                    q = int(round(residual * (1 << shift) / 4096.0))
                    if q < -8:
                        q = -8
                    elif q > 7:
                        q = 7

                    # Decode quantized sample for closed-loop error.
                    dq = (q << 12)
                    dq = dq >> shift if shift <= 12 else dq >> 12
                    dec = dq + predicted
                    dec = max(-32768, min(32767, dec))
                    decoded.append(dec)
                    nibbles.append(q & 0x0F)

                    diff = sample - dec
                    err += diff * diff
                    ds2 = ds1
                    ds1 = dec

                cand = (err, pred, shift, nibbles, decoded, ds1, ds2)
                if best is None or err < best[0]:
                    best = cand

        assert best is not None
        _err, pred, shift, nibbles, decoded, ns1, ns2 = best

        if block_index == 0:
            flag = 0
        elif block_index == 1:
            flag = 6
        elif block_index == block_count - 1:
            flag = 3
        else:
            flag = 2

        out.append(((pred & 0x0F) << 4) | (shift & 0x0F))
        out.append(flag)
        for i in range(0, 28, 2):
            out.append((nibbles[i] & 0x0F) | ((nibbles[i + 1] & 0x0F) << 4))

        s1, s2 = ns1, ns2

    return bytes(out)


def read_wav_mono_pcm16(path: Path, target_rate: int) -> List[int]:
    with wave.open(str(path), "rb") as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        frames = w.getnframes()
        raw = w.readframes(frames)

    if width == 1:
        samples = [(b - 128) << 8 for b in raw]
    elif width == 2:
        samples = list(struct.unpack("<" + "h" * (len(raw) // 2), raw))
    else:
        raise ValueError("Only 8-bit or 16-bit PCM WAV import is supported right now.")

    if channels > 1:
        mono = []
        for i in range(0, len(samples), channels):
            mono.append(int(sum(samples[i:i + channels]) / channels))
        samples = mono

    if rate != target_rate and samples:
        # Simple linear resampler to avoid external dependencies.
        ratio = target_rate / rate
        new_len = max(1, int(len(samples) * ratio))
        resampled: List[int] = []
        for i in range(new_len):
            src_pos = i / ratio
            j = int(src_pos)
            frac = src_pos - j
            if j + 1 < len(samples):
                val = samples[j] * (1.0 - frac) + samples[j + 1] * frac
            else:
                val = samples[-1]
            resampled.append(int(max(-32768, min(32767, val))))
        samples = resampled

    return samples


def write_wav_pcm16(path: Path, pcm: List[int], sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        if pcm:
            w.writeframes(struct.pack("<" + "h" * len(pcm), *pcm))
        else:
            w.writeframes(b"")


class MsbAudioEditorFrame(ttk.Frame):
    def __init__(self, master, log: Callable[[str], None], on_saved: Optional[Callable[[Path], None]] = None):
        super().__init__(master)
        self.log = log
        self.on_saved = on_saved
        self.file_path: Optional[Path] = None
        self.data: bytearray = bytearray()
        self.segments: List[MsbSegment] = []
        self.sample_rate_var = tk.StringVar(value="32000")
        self.current_index: Optional[int] = None
        self._temp_preview: Optional[Path] = None
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.Frame(self)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
        top.columnconfigure(6, weight=1)
        ttk.Button(top, text="Open .MSB", command=self.open_dialog).grid(row=0, column=0, padx=2)
        ttk.Button(top, text="Save / Replace Source", command=self.save_replace_source).grid(row=0, column=1, padx=2)
        ttk.Button(top, text="Export selected WAV", command=self.export_selected_wav).grid(row=0, column=2, padx=2)
        ttk.Button(top, text="Export all WAVs", command=self.export_all_wavs).grid(row=0, column=3, padx=2)
        ttk.Button(top, text="Import WAV into selected", command=self.import_wav_selected).grid(row=0, column=4, padx=2)
        ttk.Button(top, text="Play selected WAV", command=self.play_selected_wav).grid(row=0, column=5, padx=2)
        self.path_label = ttk.Label(top, text="No MSB loaded")
        self.path_label.grid(row=0, column=6, sticky="w", padx=8)

        left = ttk.Frame(self)
        left.grid(row=1, column=0, sticky="nsew", padx=6, pady=4)
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)
        rate_frame = ttk.Frame(left)
        rate_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(rate_frame, text="Preview/export Hz").pack(side="left")
        ttk.Entry(rate_frame, textvariable=self.sample_rate_var, width=8).pack(side="left", padx=4)
        ttk.Label(left, text="Segments").grid(row=1, column=0, sticky="w")

        list_frame = ttk.Frame(left)
        list_frame.grid(row=2, column=0, sticky="nsew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(list_frame, width=48, exportselection=False)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

        right = ttk.Frame(self)
        right.grid(row=1, column=1, sticky="nsew", padx=6, pady=4)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.info_var = tk.StringVar(value="Open an MSB file. NEWEBMW.MSB appears to be raw PS2 ADPCM segments.")
        ttk.Label(right, textvariable=self.info_var).grid(row=0, column=0, sticky="w")
        self.raw_text = tk.Text(right, wrap="none", font=("Consolas", 9))
        self.raw_text.grid(row=1, column=0, sticky="nsew")

    def get_rate(self) -> int:
        try:
            rate = int(self.sample_rate_var.get())
            if rate <= 0:
                raise ValueError
            return rate
        except Exception:
            raise ValueError("Sample rate must be a positive integer, e.g. 32000.")

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(title="Open MSB engine sound bank", filetypes=[("MSB files", "*.MSB"), ("All files", "*.*")])
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        self.file_path = path
        self.data = bytearray(path.read_bytes())
        self.segments = detect_msb_segments(self.data)
        self.populate_list()
        self.path_label.config(text=f"{path} ({len(self.segments)} segments)")
        self.log(f"Loaded MSB {path.name}: {len(self.data):,} bytes, {len(self.segments)} detected ADPCM segments.")
        if self.segments:
            self.listbox.selection_set(0)
            self.load_segment(0)

    def populate_list(self) -> None:
        self.listbox.delete(0, "end")
        rate = 32000
        try:
            rate = self.get_rate()
        except Exception:
            pass
        for seg in self.segments:
            dur = seg.sample_count / rate
            self.listbox.insert("end", f"#{seg.index:02d} blocks {seg.start_block}-{seg.end_block}  {seg.block_count} blocks  {dur:.3f}s @ {rate}Hz")

    def on_select(self, _event=None) -> None:
        if not self.listbox.curselection():
            return
        self.load_segment(self.listbox.curselection()[0])

    def load_segment(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.segments):
            return
        self.current_index = idx
        seg = self.segments[idx]
        raw = self.data[seg.start_block * 16:(seg.end_block + 1) * 16]
        pcm = decode_psx_adpcm_blocks(bytes(raw))
        peak = max((abs(x) for x in pcm), default=0)
        rms = int((sum(x * x for x in pcm) / max(1, len(pcm))) ** 0.5)
        rate = self.get_rate()
        self.info_var.set(
            f"Segment {idx}: {seg.block_count} blocks, {len(pcm)} samples, "
            f"{len(pcm) / rate:.3f}s @ {rate}Hz, peak {peak}, RMS {rms}. "
            "Import must fit the selected segment duration."
        )
        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", hexdump(self.data, seg.start_block * 16, min(0x300, len(raw))))

    def selected_segment(self) -> MsbSegment:
        if self.current_index is None:
            raise RuntimeError("Select a segment first.")
        return self.segments[self.current_index]

    def selected_pcm(self) -> List[int]:
        seg = self.selected_segment()
        raw = self.data[seg.start_block * 16:(seg.end_block + 1) * 16]
        return decode_psx_adpcm_blocks(bytes(raw))

    def export_selected_wav(self) -> None:
        if not self.file_path:
            return
        seg = self.selected_segment()
        out = filedialog.asksaveasfilename(
            title="Export selected segment WAV",
            defaultextension=".wav",
            initialfile=f"{self.file_path.stem}_segment_{seg.index:02d}.wav",
            filetypes=[("WAV files", "*.wav"), ("All files", "*.*")]
        )
        if not out:
            return
        write_wav_pcm16(Path(out), self.selected_pcm(), self.get_rate())
        self.log(f"Exported WAV: {out}")

    def export_all_wavs(self) -> None:
        if not self.file_path:
            return
        out_dir = filedialog.askdirectory(title="Export all MSB segments as WAV")
        if not out_dir:
            return
        out_path = Path(out_dir)
        rate = self.get_rate()
        for seg in self.segments:
            raw = self.data[seg.start_block * 16:(seg.end_block + 1) * 16]
            pcm = decode_psx_adpcm_blocks(bytes(raw))
            write_wav_pcm16(out_path / f"{self.file_path.stem}_segment_{seg.index:02d}.wav", pcm, rate)
        self.log(f"Exported {len(self.segments)} WAV segments to {out_path}")

    def import_wav_selected(self) -> None:
        if not self.file_path:
            return
        seg = self.selected_segment()
        wav_path = filedialog.askopenfilename(title="Import WAV into selected segment", filetypes=[("WAV files", "*.wav"), ("All files", "*.*")])
        if not wav_path:
            return
        rate = self.get_rate()
        pcm = read_wav_mono_pcm16(Path(wav_path), rate)
        max_samples = seg.sample_count
        if len(pcm) > max_samples:
            if not messagebox.askyesno(
                "WAV longer than segment",
                f"The WAV has {len(pcm)} samples after resampling, but this segment only fits {max_samples}.\n\n"
                "Truncate it to fit?"
            ):
                return
            pcm = pcm[:max_samples]
        encoded = encode_pcm_to_psx_adpcm_blocks(pcm, seg.block_count)
        self.data[seg.start_block * 16:(seg.end_block + 1) * 16] = encoded
        self.log(f"Imported WAV into segment {seg.index}: {wav_path}")
        self.load_segment(seg.index)

    def play_selected_wav(self) -> None:
        # Windows: use winsound. Other systems: export temp WAV and open with default app.
        pcm = self.selected_pcm()
        rate = self.get_rate()
        temp_dir = Path(tempfile.gettempdir()) / "nfshp2_msb_preview"
        temp_dir.mkdir(parents=True, exist_ok=True)
        out = temp_dir / "preview.wav"
        write_wav_pcm16(out, pcm, rate)
        self._temp_preview = out
        try:
            if sys.platform.startswith("win"):
                import winsound
                winsound.PlaySound(str(out), winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                if sys.platform == "darwin":
                    subprocess.Popen(["open", str(out)])
                else:
                    subprocess.Popen(["xdg-open", str(out)])
            self.log(f"Playing/exported preview WAV: {out}")
        except Exception as exc:
            messagebox.showinfo("Preview WAV exported", f"Could not auto-play audio, but the preview WAV was written here:\n{out}\n\n{exc}")

    def save_replace_source(self) -> None:
        if not self.file_path:
            messagebox.showwarning("No file", "Open an MSB first.")
            return
        backup = self.file_path.with_suffix(self.file_path.suffix + ".bak")
        if not backup.exists():
            shutil.copyfile(self.file_path, backup)
        self.file_path.write_bytes(bytes(self.data))
        self.log(f"Saved MSB: {self.file_path}")
        if self.on_saved:
            self.on_saved(self.file_path)


# ---------------------------
# Ekey NFS pack/unpack wrappers
# ---------------------------

def convert_zdir_new24_to_hp2_old12(zdir_path: Path, output_path: Path) -> int:
    data = zdir_path.read_bytes()
    if len(data) % 24 != 0:
        raise ValueError(f"{zdir_path} size {len(data)} is not divisible by 24.")
    out = bytearray()
    count = len(data) // 24
    for i in range(count):
        off = i * 24
        name_hash, archive_id, local_sector, total_offset, size, checksum = struct.unpack_from("<IIIIII", data, off)
        out += struct.pack("<III", name_hash, local_sector, size)
    output_path.write_bytes(out)
    return count


def run_command(cmd: List[str], log: Callable[[str], None], cwd: Optional[Path] = None) -> None:
    if cwd:
        log(f"Working directory: {cwd}")
    log("> " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        log(line.rstrip())
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"Command failed with exit code {rc}: {' '.join(cmd)}")


def validate_ekey_projects_folder(tool_path: Path, tool_name: str) -> None:
    """Ekey's tools expect Projects/FileNames.list beside the EXE.

    If only the EXE is copied into tools/, the unpacker crashes with:
        Unable to load project file FileNames.list
    """
    projects = tool_path.parent / "Projects"
    filename_list = projects / "FileNames.list"
    if not filename_list.exists():
        raise RuntimeError(
            f"{tool_name} is missing its Projects/FileNames.list dependency.\n\n"
            f"Expected:\n  {filename_list}\n\n"
            "Fix:\n"
            "  Copy the entire Projects folder from the Ekey NFS.BIN.Tool release into the same folder as the EXE.\n\n"
            "Your tools folder should look like:\n"
            "  tools\\NFS.Unpacker.exe\n"
            "  tools\\NFS.Packer.exe\n"
            "  tools\\Projects\\FileNames.list\n\n"
            "Do not copy only the EXE files."
        )



# ---------------------------
# Direct original ZZDATA in-place patcher
# ---------------------------

SUPPORTED_DIRECT_PATCH_NAMES = {
    "GLOBALB.LZC",
    "GLOBALB.BUN",
    "FRONTB.LZC",
    "FRONTB.BUN",
    "INGAMEB.LZC",
    "INGAMEB.BUN",
    "TEXTURES.BIN",
    "DRIVTEX.BIN",
    "DYNTEX.BIN",
    "HUDTEX.BIN",
    "TSELECT.BIN",
    "GEOMETRY.LZC",
    "GEOMETRY.BIN",
}


def is_supported_direct_patch_path(path: Path) -> bool:
    upper_name = path.name.upper()
    if upper_name in SUPPORTED_DIRECT_PATCH_NAMES or path.suffix.upper() == ".MSB":
        return True
    parts = {part.upper() for part in path.parts}
    return upper_name.startswith("FE_") and upper_name.endswith(".BIN") and "LANGUAGES" in parts

# Older editor builds used feature-specific backup suffixes. Keep accepting
# them so an existing workspace becomes Fast-Test eligible immediately after
# upgrading, without forcing the user to restore/re-edit the file.
LEGACY_BASELINE_SUFFIXES = (
    ".championship_editor.bak",
    ".championship_event.bak",
)


def original_backup_for_path(path: Path) -> Optional[Path]:
    """Return the clean baseline used for ISO patching.

    The normal baseline is ``FILE.EXT.bak``. Championship builds before
    v0.12.16 created ``.championship_editor.bak`` instead, which made a valid
    event save invisible to the Fast Test scanner. Prefer the standard backup,
    but fall back to those legacy baselines for workspace compatibility.
    """

    standard = path.with_suffix(path.suffix + ".bak")
    if standard.is_file():
        return standard
    for suffix in LEGACY_BASELINE_SUFFIXES:
        legacy = Path(str(path) + suffix)
        if legacy.is_file():
            return legacy
    return None


@dataclass
class DirectPatchCandidate:
    relative_path: Path
    current_path: Path
    backup_path: Path
    size: int


@dataclass(frozen=True)
class IsoBuildPlan:
    mode: str
    changed_files: Tuple[DirectPatchCandidate, ...]
    size_changes: Tuple[str, ...]
    slus_changed: bool
    reason: str

    @property
    def requires_archive_rebuild(self) -> bool:
        return self.mode == "rebuild"


def choose_iso_build_plan(extracted_root: Path, archives_root: Path) -> IsoBuildPlan:
    """Choose the fastest safe ISO writer from the current workspace edits.

    Same-size archive replacements can be written directly into a reusable ISO.
    Any changed archive entry whose byte length differs from its clean baseline
    requires rebuilding ZDIR/ZZDATA so all following sectors and entry sizes are
    rewritten safely. The executable remains a same-size replacement for now.
    """

    changed = tuple(find_direct_patch_candidates(extracted_root))
    size_changes = tuple(
        f"{item.relative_path}: {item.backup_path.stat().st_size:,} -> {item.current_path.stat().st_size:,} bytes"
        for item in changed
        if item.backup_path.stat().st_size != item.current_path.stat().st_size
    )

    slus = archives_root / "SLUS_203.62"
    slus_backup = slus.with_suffix(slus.suffix + ".bak")
    slus_changed = bool(
        slus.is_file()
        and slus_backup.is_file()
        and files_differ(slus, slus_backup)
    )
    if slus_changed and slus.stat().st_size != slus_backup.stat().st_size:
        raise RuntimeError(
            "The edited SLUS_203.62 changed size. Automatic ISO creation currently supports "
            "relocating archive growth, but the game executable must remain the same byte size."
        )

    if size_changes:
        return IsoBuildPlan(
            mode="rebuild",
            changed_files=changed,
            size_changes=size_changes,
            slus_changed=slus_changed,
            reason="One or more ZZDATA entries changed byte size, so ZDIR/ZZDATA must be rebuilt.",
        )

    return IsoBuildPlan(
        mode="same_size",
        changed_files=changed,
        size_changes=(),
        slus_changed=slus_changed,
        reason="All changed files retain their original byte size, so direct in-place ISO updating is safe.",
    )


def find_direct_patch_slots(extracted_root: Path) -> List[DirectPatchCandidate]:
    """Return supported workspace files that have an original .bak beside them."""
    slots: List[DirectPatchCandidate] = []
    for path in extracted_root.rglob("*"):
        if not path.is_file() or path.name.upper().endswith(".BAK"):
            continue
        if not is_supported_direct_patch_path(path):
            continue
        backup = original_backup_for_path(path)
        if backup is None:
            continue
        slots.append(DirectPatchCandidate(
            relative_path=path.relative_to(extracted_root),
            current_path=path,
            backup_path=backup,
            size=path.stat().st_size,
        ))
    slots.sort(key=lambda c: str(c.relative_path).upper())
    return slots


def find_direct_patch_candidates(extracted_root: Path) -> List[DirectPatchCandidate]:
    return [
        slot for slot in find_direct_patch_slots(extracted_root)
        if files_differ(slot.current_path, slot.backup_path)
    ]


def validate_frontb_workspace_pair(extracted_root: Path, log: Optional[Callable[[str], None]] = None) -> None:
    """Refuse ISO builds when FRONTB.LZC/BUN are not synchronized.

    The PS2 executable or an applied SLUS patch may select either sibling. A
    structured Championship save therefore has to update both archive entries,
    and the build must prove that BUN is exactly the decompressed LZC before it
    writes either file into the ISO. The original baselines are checked too so
    ZDIR resolution cannot be anchored to mismatched backup generations.
    """

    for lzc in extracted_root.rglob("FRONTB.LZC"):
        if not lzc.is_file():
            continue
        bun = lzc.with_suffix(".BUN")
        if not bun.is_file():
            continue
        current_decoded = decompress_lzc_bytes(lzc.read_bytes())
        current_bun = bun.read_bytes()
        if current_decoded != current_bun:
            raise RuntimeError(
                "FRONTB synchronization check failed before ISO creation.\n\n"
                f"Decoded LZC: {lzc}\n"
                f"BUN: {bun}\n\n"
                "The two files do not contain the same decoded bytes. Reload or restore the Championship pair, "
                "then save through the structured event editor so FRONTB.BUN is regenerated automatically."
            )

        lzc_backup = original_backup_for_path(lzc)
        bun_backup = original_backup_for_path(bun)
        if lzc_backup and bun_backup:
            backup_decoded = decompress_lzc_bytes(lzc_backup.read_bytes())
            backup_bun = bun_backup.read_bytes()
            if backup_decoded != backup_bun:
                raise RuntimeError(
                    "The original FRONTB backup pair is not synchronized.\n\n"
                    f"LZC baseline: {lzc_backup}\n"
                    f"BUN baseline: {bun_backup}\n\n"
                    "Restore a clean FRONTB.BUN/LZC pair before building an ISO."
                )
        if log:
            log(
                "PASS FRONTB pair synchronized | "
                f"decoded_size={len(current_decoded):,} | LZC={lzc.name} | BUN={bun.name}"
            )


def build_direct_patched_zzdata(
    original_zzdata: Path,
    extracted_root: Path,
    output_zzdata: Path,
    log: Callable[[str], None],
    original_zdir: Optional[Path] = None,
) -> List[Tuple[DirectPatchCandidate, int]]:
    """Copy original ZZDATA and patch modified same-size files in place.

    This intentionally avoids NFS.Packer and preserves original ZDIR/layout/order.
    """
    validate_frontb_workspace_pair(extracted_root, log)
    candidates = find_direct_patch_candidates(extracted_root)
    if not candidates:
        raise NothingToPatchError(
            "There are no saved workspace changes to put into an ISO right now.\n\n"
            "This is normal after Restore original, or when Save / Replace Source produced bytes identical to the "
            "original .bak baseline. Nothing was damaged and the clean ISO was not changed.\n\n"
            "Keep the .bak file; it is how the suite knows what the original archive entry contained. To build a modded "
            "ISO, edit a supported file inside the active workspace, save it, then verify that it says DIFFERENT FROM ORIGINAL."
        )

    output_zzdata.parent.mkdir(parents=True, exist_ok=True)
    log(f"Copying original ZZDATA for direct patch: {original_zzdata} -> {output_zzdata}")
    copy_file_chunked(original_zzdata, output_zzdata)

    applied: List[Tuple[DirectPatchCandidate, int]] = []
    with output_zzdata.open("r+b") as out:
        for cand in candidates:
            old_size = cand.backup_path.stat().st_size
            new_size = cand.current_path.stat().st_size
            log(f"Direct patch candidate: {cand.relative_path}")
            log(f"  original backup size: {old_size:,} bytes")
            log(f"  replacement size:     {new_size:,} bytes")

            if old_size != new_size:
                raise RuntimeError(
                    f"Direct in-place patch requires same-size replacement for now:\n"
                    f"{cand.relative_path}\n"
                    f"Original backup: {old_size:,} bytes\n"
                    f"Replacement:     {new_size:,} bytes\n\n"
                    "This legacy in-place-only path cannot accept size changes. Use the main Create ISO button, "
                    "which automatically selects the rebuilt ZDIR/ZZDATA path when needed."
                )

            original_bytes = cand.backup_path.read_bytes()
            replacement = cand.current_path.read_bytes()

            if original_bytes == replacement:
                log("  skipped; backup and current file are identical.")
                continue

            log("  resolving the exact original ZZDATA archive entry or verified mirror set...")
            patch_offsets, resolution = resolve_direct_patch_offsets(
                original_zzdata=original_zzdata,
                extracted_root=extracted_root,
                candidate=cand,
                original_zdir=original_zdir,
                log=log,
            )
            for offset in patch_offsets:
                log(
                    f"  patching ZZDATA at offset 0x{offset:X} "
                    f"({resolution.get('resolution_method', 'unknown method')})"
                )
                out.seek(offset)
                out.write(replacement)
                out.flush()
                out.seek(offset)
                verify = out.read(len(replacement))
                if verify != replacement:
                    raise RuntimeError(
                        f"Verification failed after writing {cand.relative_path} into patched ZZDATA "
                        f"at 0x{offset:X}."
                    )
                log(f"  verified patched bytes in DIRECT/ZZDATA.BIN at 0x{offset:X}")
                applied.append((cand, offset))

    unique_files = len({str(cand.relative_path).lower() for cand, _offset in applied})
    log(
        f"Direct ZZDATA patch complete. Applied {unique_files} workspace file(s) "
        f"across {len(applied)} archive slot(s)."
    )
    return applied



@dataclass
class FastIsoPatchResult:
    output_iso: Path
    created_new_copy: bool
    patched_count: int
    unchanged_count: int
    report_lines: List[str]
    elapsed_seconds: float


def _stable_fast_iso_stem(stem: str) -> str:
    """Strip previous generated suffixes so output names do not grow every QA pass."""
    result = stem
    suffix_re = re.compile(r"_(?:DIRECT_MOD(?:_[0-9A-F]{8})?|GROWING_MOD(?:_[0-9A-F]{8})?|FAST_TEST|MOD)$", re.I)
    while True:
        cleaned = suffix_re.sub("", result)
        if cleaned == result:
            break
        result = cleaned
    return result or stem


def _load_json_object(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _fast_manifest_matches_source(
    manifest: dict,
    source_iso: Path,
    zzdata_entry: IsoEntry,
    output_iso: Path,
) -> bool:
    try:
        stat = source_iso.stat()
        return (
            manifest.get("format_version") == FAST_MANIFEST_FORMAT_VERSION
            and Path(manifest.get("source_iso", "")).resolve() == source_iso.resolve()
            and Path(manifest.get("output_iso", "")).resolve() == output_iso.resolve()
            and int(manifest.get("source_size", -1)) == stat.st_size
            and int(manifest.get("source_mtime_ns", -1)) == stat.st_mtime_ns
            and int(manifest.get("zzdata_lba", -1)) == zzdata_entry.extent_lba
            and int(manifest.get("zzdata_size", -1)) == zzdata_entry.size
            and output_iso.is_file()
            and output_iso.stat().st_size == stat.st_size
        )
    except Exception:
        return False


def patch_fast_test_iso(
    source_iso: Path,
    output_iso: Path,
    original_zzdata: Path,
    zzdata_entry: IsoEntry,
    extracted_root: Path,
    manifest_path: Path,
    report_path: Path,
    log: Callable[[str], None],
    slus_entry: Optional[IsoEntry] = None,
    slus_path: Optional[Path] = None,
    original_zdir: Optional[Path] = None,
) -> FastIsoPatchResult:
    """Create once, then update only modified embedded files in a reusable test ISO.

    The first run copies the source ISO. Later runs reuse the same output and write only
    the changed same-size files at their cached absolute offsets. No 3 GB ZZDATA rebuild,
    archive extraction, or full-archive hashing is performed in this fast QA path.
    """
    started = time.monotonic()
    if source_iso.resolve() == output_iso.resolve():
        raise RuntimeError(
            "The currently opened ISO is the same file selected for output. Reopen the clean/original source ISO "
            "in the suite, then choose a different output ISO."
        )
    output_iso.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = _load_json_object(manifest_path)
    source_matches = _fast_manifest_matches_source(manifest, source_iso, zzdata_entry, output_iso)
    created_new_copy = not output_iso.exists() or not source_matches

    tracked_keys = set()
    if not created_new_copy and isinstance(manifest.get("last_written"), dict):
        tracked_keys = set(manifest["last_written"].keys())

    validate_frontb_workspace_pair(extracted_root, log)
    slots = find_direct_patch_slots(extracted_root)
    candidates: List[DirectPatchCandidate] = []
    for slot in slots:
        key = str(slot.relative_path).replace("\\", "/")
        if files_differ(slot.current_path, slot.backup_path) or key in tracked_keys:
            candidates.append(slot)

    slus_key = "__ISO__/SLUS_203.62"
    slus_backup: Optional[Path] = None
    slus_needs_write = False
    if slus_entry and slus_path and slus_path.exists():
        candidate_backup = slus_path.with_suffix(slus_path.suffix + ".bak")
        if candidate_backup.exists():
            slus_backup = candidate_backup
            slus_needs_write = files_differ(slus_path, candidate_backup) or slus_key in tracked_keys

    if not candidates and not slus_needs_write:
        raise NothingToPatchError(
            "There are no saved changes to write into the ISO.\n\n"
            "This is normal after Restore original, or when the saved file is byte-for-byte identical to its original "
            ".bak baseline. Nothing was broken and the existing output ISO was left alone.\n\n"
            "Do not delete the .bak file; it is required to identify and restore the original archive entry. After editing "
            "a supported workspace file, use Save / Replace Source and verify that it says DIFFERENT FROM ORIGINAL, then try again."
        )

    if created_new_copy:
        if output_iso.exists():
            log("Selected output belongs to a different build or source. Recreating it from the clean ISO.")
        log(f"Creating reusable same-size ISO (one full copy only): {output_iso}")
        copy_file_chunked(source_iso, output_iso)
        manifest = {
            "format_version": FAST_MANIFEST_FORMAT_VERSION,
            "source_iso": str(source_iso.resolve()),
            "source_size": source_iso.stat().st_size,
            "source_mtime_ns": source_iso.stat().st_mtime_ns,
            "zzdata_lba": zzdata_entry.extent_lba,
            "zzdata_size": zzdata_entry.size,
            "offsets": {},
            "last_written": {},
        }
    else:
        log(f"Updating existing same-size ISO in place: {output_iso}")
        log("Skipping ISO copy, ZZDATA rebuild, full archive extraction, and full archive hashing.")

    if output_iso.stat().st_size != source_iso.stat().st_size:
        raise RuntimeError(
            f"Selected quick-update ISO size mismatch. Expected {source_iso.stat().st_size:,} bytes, "
            f"found {output_iso.stat().st_size:,}. Choose the file again so it can be recreated."
        )

    offsets = manifest.setdefault("offsets", {})
    last_written = manifest.setdefault("last_written", {})
    zzdata_base = zzdata_entry.extent_lba * SECTOR_SIZE
    patched_count = 0
    unchanged_count = 0
    report_lines: List[str] = []

    try:
        iso_fh = output_iso.open("r+b")
    except PermissionError as exc:
        raise RuntimeError(
            "The output ISO could not be opened for writing. Stop PCSX2 emulation or close any program "
            "that has the ISO locked, then try again."
        ) from exc

    with iso_fh:
        for cand in candidates:
            old_size = cand.backup_path.stat().st_size
            new_size = cand.current_path.stat().st_size
            if old_size != new_size:
                raise RuntimeError(
                    f"Quick ISO mode requires same-size replacements:\n{cand.relative_path}\n"
                    f"Original: {old_size:,} bytes\nReplacement: {new_size:,} bytes\n\n"
                    "The main Create ISO command should automatically select rebuilt ZDIR/ZZDATA mode for this file."
                )

            key = str(cand.relative_path).replace("\\", "/")
            backup_hash = sha256_file(cand.backup_path)
            current_hash = sha256_file(cand.current_path)
            backup_bytes = cand.backup_path.read_bytes()
            replacement = cand.current_path.read_bytes()
            cached = offsets.get(key, {}) if isinstance(offsets.get(key, {}), dict) else {}
            cached_is_valid = False
            cached_offsets = cached.get("zzdata_offsets")
            if (
                cached.get("backup_sha256") == backup_hash
                and int(cached.get("size", -1)) == old_size
                and isinstance(cached_offsets, list)
                and cached_offsets
                and all(isinstance(value, int) for value in cached_offsets)
            ):
                candidate_offsets = [int(value) for value in cached_offsets]
                cached_is_valid = True
                with original_zzdata.open("rb") as original_stream:
                    for candidate_offset in candidate_offsets:
                        if not (0 <= candidate_offset and candidate_offset + old_size <= original_zzdata.stat().st_size):
                            cached_is_valid = False
                            break
                        original_stream.seek(candidate_offset)
                        if original_stream.read(old_size) != backup_bytes:
                            cached_is_valid = False
                            break
                if cached_is_valid:
                    zz_offsets = candidate_offsets
                    joined = ", ".join(f"0x{value:X}" for value in zz_offsets)
                    log(
                        f"Using {len(zz_offsets)} verified cached ZZDATA slot(s) for "
                        f"{cand.relative_path}: {joined}"
                    )
                else:
                    log(
                        f"Cached offset set for {cand.relative_path} no longer matches its original .bak; "
                        "resolving again."
                    )

            if not cached_is_valid:
                log(
                    f"Resolving original {cand.relative_path} in ZZDATA "
                    "(first run only for this backup)..."
                )
                zz_offsets, resolution = resolve_direct_patch_offsets(
                    original_zzdata=original_zzdata,
                    extracted_root=extracted_root,
                    candidate=cand,
                    original_zdir=original_zdir,
                    log=log,
                )
                offsets[key] = {
                    "backup_sha256": backup_hash,
                    "size": old_size,
                    "zzdata_offsets": zz_offsets,
                    **resolution,
                }

            for zz_offset in zz_offsets:
                if zz_offset < 0 or zz_offset + new_size > zzdata_entry.size:
                    raise RuntimeError(
                        f"Cached ZZDATA offset is outside the ISO archive slot for {cand.relative_path}: "
                        f"0x{zz_offset:X}"
                    )

            absolute_offsets = [zzdata_base + value for value in zz_offsets]
            patched_slots = 0
            unchanged_slots = 0
            for zz_offset, absolute in zip(zz_offsets, absolute_offsets):
                iso_fh.seek(absolute)
                before = iso_fh.read(len(replacement))
                if before == replacement:
                    unchanged_slots += 1
                    slot_status = "UNCHANGED"
                else:
                    iso_fh.seek(absolute)
                    iso_fh.write(replacement)
                    iso_fh.flush()
                    iso_fh.seek(absolute)
                    if iso_fh.read(len(replacement)) != replacement:
                        raise RuntimeError(
                            f"Fast ISO verification failed for {cand.relative_path} at mirror "
                            f"ZZDATA offset 0x{zz_offset:X}."
                        )
                    patched_slots += 1
                    slot_status = "PATCHED"
                log(
                    f"  PASS {slot_status} mirror slot | ZZDATA offset=0x{zz_offset:X} | "
                    f"ISO offset=0x{absolute:X}"
                )

            if patched_slots:
                status = "PATCHED"
                patched_count += 1
            else:
                status = "UNCHANGED"
                unchanged_count += 1

            if current_hash == backup_hash:
                # The user reverted this workspace file to stock. The original bytes were
                # written back into every tracked mirror, so it no longer needs tracking.
                last_written.pop(key, None)
            else:
                last_written[key] = {
                    "current_sha256": current_hash,
                    "iso_offsets": absolute_offsets,
                    "mirror_count": len(absolute_offsets),
                    "written_at": datetime.now().isoformat(timespec="seconds"),
                }
            zz_text = ",".join(f"0x{value:X}" for value in zz_offsets)
            iso_text = ",".join(f"0x{value:X}" for value in absolute_offsets)
            line = (
                f"PASS {status} {cand.relative_path} | size={new_size} | "
                f"mirror_slots={len(zz_offsets)} | patched_slots={patched_slots} | "
                f"already_current_slots={unchanged_slots} | ZZDATA offsets={zz_text} | "
                f"ISO offsets={iso_text} | current_sha256={current_hash} | "
                f"backup_sha256={backup_hash}"
            )
            report_lines.append(line)
            log(line)

        # SLUS is outside ZZDATA. Track it like embedded files so restoring the
        # workspace backup also writes stock bytes back into the reusable ISO.
        if slus_needs_write and slus_entry and slus_path and slus_backup:
            replacement = slus_path.read_bytes()
            backup_bytes = slus_backup.read_bytes()
            if len(replacement) > slus_entry.size:
                raise RuntimeError("Edited SLUS is larger than its original ISO slot.")
            if len(replacement) != len(backup_bytes):
                raise RuntimeError("ISO creation requires the edited SLUS to keep its original byte size.")
            absolute = slus_entry.extent_lba * SECTOR_SIZE
            iso_fh.seek(absolute)
            before = iso_fh.read(len(replacement))
            if before == replacement:
                status = "UNCHANGED"
                unchanged_count += 1
            else:
                iso_fh.seek(absolute)
                iso_fh.write(replacement)
                iso_fh.flush()
                iso_fh.seek(absolute)
                if iso_fh.read(len(replacement)) != replacement:
                    raise RuntimeError("Fast ISO verification failed for SLUS_203.62.")
                status = "PATCHED"
                patched_count += 1
            current_hash = hashlib.sha256(replacement).hexdigest()
            backup_hash = hashlib.sha256(backup_bytes).hexdigest()
            if replacement == backup_bytes:
                last_written.pop(slus_key, None)
            else:
                last_written[slus_key] = {
                    "current_sha256": current_hash,
                    "iso_offset": absolute,
                    "written_at": datetime.now().isoformat(timespec="seconds"),
                }
            line = (
                f"PASS {status} SLUS_203.62 | size={len(replacement)} | "
                f"ISO offset=0x{absolute:X} | current_sha256={current_hash} | backup_sha256={backup_hash}"
            )
            report_lines.append(line)
            log(line)

    manifest["output_iso"] = str(output_iso.resolve())
    manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    elapsed = time.monotonic() - started
    report_text = [
        "NFS HP2 PS2 Quick Same-Size ISO Report",
        f"Mode: {'CREATED BASE COPY' if created_new_copy else 'UPDATED IN PLACE'}",
        f"Source ISO: {source_iso}",
        f"Output ISO: {output_iso}",
        f"Active extracted root: {extracted_root}",
        f"Patched regions this run: {patched_count}",
        f"Already current regions: {unchanged_count}",
        f"Elapsed seconds: {elapsed:.3f}",
        "",
        *report_lines,
        "",
        "Fast mode verifies each changed embedded file at its final ISO offset.",
        "It intentionally skips rebuilding/copying the full ZZDATA archive after the first ISO copy.",
    ]
    report_path.write_text("\n".join(report_text) + "\n", encoding="utf-8")
    return FastIsoPatchResult(
        output_iso=output_iso,
        created_new_copy=created_new_copy,
        patched_count=patched_count,
        unchanged_count=unchanged_count,
        report_lines=report_lines,
        elapsed_seconds=elapsed,
    )


# ---------------------------
# Main workbench UI
# ---------------------------

class WorkbenchApp(DirectWorkbench, tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1440x900")
        self.minsize(1200, 720)

        ensure_user_directories()
        self.settings = self.load_settings()
        self.iso_path: Optional[Path] = None
        self.workspace: Optional[Path] = None
        self.iso_zdir_entry: Optional[IsoEntry] = None
        self.iso_zzdata_entry: Optional[IsoEntry] = None
        self.log_lines: List[str] = []
        self._main_thread_id = threading.get_ident()
        self._shutting_down = False
        self._ui_queue: "queue.SimpleQueue[Callable[[], None]]" = queue.SimpleQueue()
        self._ui_pump_after_id: Optional[str] = None
        self.session_log_path = LOG_DIR / f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        self.session_log_path.parent.mkdir(parents=True, exist_ok=True)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_menu()
        self._build_ui()
        self._ui_pump_after_id = self.after(15, self._drain_ui_queue)
        # Resolve initial geometry once so both nested splitters start at
        # readable widths instead of inheriting oversized widget requests.
        self.update_idletasks()
        self._set_default_main_sash()
        self.update_idletasks()
        self.globalb_editor._set_default_editor_sashes()
        self.refresh_tool_labels()
        self.log(f"Session log file: {self.session_log_path}")
        self.restore_saved_session()

    def load_settings(self) -> dict:
        settings, migrated = load_app_settings()
        if migrated:
            try:
                save_app_settings(settings)
            except OSError:
                # Startup remains usable; the normal session log records later saves.
                pass
        return settings

    def save_settings(self) -> None:
        try:
            save_app_settings(self.settings)
        except OSError as exc:
            raise RuntimeError(f"Could not save settings to {SETTINGS_FILE}: {exc}") from exc

    def _build_menu(self) -> None:
        menubar = tk.Menu(self)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Open ISO…", accelerator="Ctrl+O", command=self.open_iso_dialog)
        file_menu.add_command(label="Open workspace...", command=self.open_workspace_dialog)
        file_menu.add_command(label="Open current workspace folder", command=self.open_workspace_folder)
        file_menu.add_command(label="Refresh workspace files", command=self.refresh_workspace_files)
        file_menu.add_separator()
        file_menu.add_command(label="Save ISO", accelerator="Ctrl+S", command=self.create_iso)
        file_menu.add_command(label="Save ISO As…", accelerator="Ctrl+Shift+S", command=lambda: self.create_iso(save_as=True))
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        view_menu = tk.Menu(menubar, tearoff=False)
        view_menu.add_command(label="Show supported files panel", command=self.show_supported_files_panel)
        view_menu.add_command(label="Reset main workspace layout", command=self.reset_main_workspace_layout)
        menubar.add_cascade(label="View", menu=view_menu)

        tools_menu = tk.Menu(menubar, tearoff=False)
        tools_menu.add_command(label="Load filename list…", command=self.select_names)
        tools_menu.add_command(label="Export files from ISO…", command=self.export_iso_files)
        from hp2_profiles import profile_dialog
        tools_menu.add_command(label="Check / back up game save…", command=lambda: profile_dialog(self))
        tools_menu.add_command(label="Export ISO index report…", command=self.export_iso_report)
        tools_menu.add_separator()
        tools_menu.add_command(label="Open ISO in legacy mode…", command=lambda: self.open_iso_dialog(legacy=True))
        tools_menu.add_command(label="Extract archives (legacy)", command=self.extract_iso_archives)
        tools_menu.add_command(label="Unpack ZZDATA (legacy)", command=self.unpack_zzdata)
        tools_menu.add_command(label="Set NFS.Unpacker...", command=lambda: self.select_tool("nfs_unpacker", "Select NFS.Unpacker.exe"))
        tools_menu.add_separator()
        tools_menu.add_command(label="Recover known hash-named files", command=self.recover_known_unknowns)
        tools_menu.add_separator()
        tools_menu.add_command(label="Export session log...", command=self.export_log_dialog)
        menubar.add_cascade(label="Tools", menu=tools_menu)

        mods_menu = tk.Menu(menubar, tearoff=False)
        mods_menu.add_command(label="Game Patches / Traffic Unlocks...", command=lambda: self.open_traffic_unlocker("patch"))
        mods_menu.add_command(label="Permanent Console SLUS Patches...", command=lambda: self.open_traffic_unlocker("game"))
        mods_menu.add_command(label="Developer Tools / Hidden Easter Eggs...", command=lambda: self.open_traffic_unlocker("developer"))
        mods_menu.add_command(label="Track / Replay Research Lab...", command=lambda: self.open_traffic_unlocker("lab"))
        mods_menu.add_command(label="Cheat Code Reference...", command=lambda: self.open_traffic_unlocker("cheats"))
        if not HAS_SLUS_CATALOG:
            for idx in (1, 2, 3):
                mods_menu.entryconfigure(idx, state="disabled")
        mods_menu.add_separator()
        mods_menu.add_command(label="NFS Edition wizard…", command=self.open_edition_wizard)
        mods_menu.add_command(label="Add Underground 1 car…", command=lambda: self.open_edition_wizard(import_model=True))
        mods_menu.add_command(label="Add HP2 PC paint variant…", command=lambda: self.open_edition_wizard(import_model="paint"))
        menubar.add_cascade(label="Mods", menu=mods_menu)

        patches_menu = tk.Menu(menubar, tearoff=False)
        patches_menu.add_command(label="Create a Patch...", command=self.open_create_patch_dialog)
        patches_menu.add_command(label="Import a Patch...", command=self.open_import_patch_dialog)
        menubar.add_cascade(label="Patches", menu=patches_menu)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="Mod Suite Guide...", command=self.show_mod_suite_guide)
        help_menu.add_command(label="Quick workflow notes", command=self.show_workflow_notes)
        help_menu.add_separator()
        help_menu.add_command(label="About / Credits...", command=self.show_about)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.config(menu=menubar)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        self.build_iso_bar()

        # Resizable content area. The file browser follows the active editor tab,
        # so large workspaces do not become one enormous mixed file list.
        self.content_pane = ttk.PanedWindow(self, orient="horizontal")
        self.content_pane.grid(row=2, column=0, sticky="nsew", padx=8, pady=6)

        left = ttk.LabelFrame(self.content_pane, text="Files for active tool")
        self.supported_files_frame = left
        left.rowconfigure(3, weight=1)
        left.columnconfigure(0, weight=1)

        workspace_buttons = ttk.Frame(left)
        workspace_buttons.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        workspace_buttons.columnconfigure(0, weight=1)
        workspace_buttons.columnconfigure(1, weight=1)
        self.refresh_workspace_button = ttk.Button(workspace_buttons, text="Refresh", command=self.refresh_workspace_files)
        self.refresh_workspace_button.grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self.open_workspace_folder_button = ttk.Button(workspace_buttons, text="Open folder", command=self.open_workspace_folder)
        self.open_workspace_folder_button.grid(row=0, column=1, sticky="ew", padx=(2, 0))

        self.workspace_status_var = tk.StringVar(value="Workspace: none selected")
        self.workspace_status_label = ttk.Label(left, textvariable=self.workspace_status_var, anchor="w", wraplength=300)
        self.workspace_status_label.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 4))

        self.supported_filter_var = tk.StringVar()
        self.supported_filter_var.trace_add("write", lambda *_: self.populate_supported_files_from_cache())
        filter_box = ttk.Frame(left)
        filter_box.grid(row=2, column=0, sticky="ew", padx=4, pady=(0, 4))
        filter_box.columnconfigure(1, weight=1)
        ttk.Label(filter_box, text="Filter").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.file_filter = ttk.Entry(filter_box, textvariable=self.supported_filter_var)
        self.file_filter.grid(row=0, column=1, sticky="ew")
        ttk.Button(filter_box, text="Clear", width=5, command=lambda: self.supported_filter_var.set("")).grid(row=0, column=2)
        self.file_filter.bind("<Escape>", lambda _: self.supported_filter_var.set(""))

        self.supported_files_cache: List[Tuple[str, Path, Path]] = []
        self.supported_tree_paths: Dict[str, Tuple[str, Path, Path]] = {}
        supported_list_frame = ttk.Frame(left)
        supported_list_frame.grid(row=3, column=0, sticky="nsew", padx=4, pady=4)
        supported_list_frame.rowconfigure(0, weight=1)
        supported_list_frame.columnconfigure(0, weight=1)
        self.supported_tree = ttk.Treeview(
            supported_list_frame,
            show="tree",
            selectmode="browse",
            height=18,
        )
        self.supported_tree.grid(row=0, column=0, sticky="nsew")
        supported_scroll = ttk.Scrollbar(supported_list_frame, orient="vertical", command=self.supported_tree.yview)
        supported_scroll.grid(row=0, column=1, sticky="ns")
        supported_scroll_x = ttk.Scrollbar(supported_list_frame, orient="horizontal", command=self.supported_tree.xview)
        supported_scroll_x.grid(row=1, column=0, sticky="ew")
        self.supported_tree.configure(yscrollcommand=supported_scroll.set, xscrollcommand=supported_scroll_x.set)
        self.supported_tree.bind("<Return>", lambda _: self.open_selected_supported_file())
        self.supported_tree.bind("<Double-Button-1>", self._on_supported_tree_double_click)

        self.supported_count_var = tk.StringVar(value="0 matching files / 0 supported")
        ttk.Label(left, textvariable=self.supported_count_var, anchor="w").grid(
            row=4, column=0, sticky="ew", padx=4, pady=(0, 2)
        )
        ttk.Button(left, text="Open selected file", command=self.open_selected_supported_file).grid(
            row=5, column=0, sticky="ew", padx=4, pady=(2, 4)
        )

        main = ttk.Notebook(self.content_pane)
        self.main_notebook = main
        self.content_pane.add(left, weight=1)
        self.content_pane.add(main, weight=4)

        # ttk.PanedWindow can map its first pane at zero width on Windows when
        # the top-level window has not finished DPI/layout negotiation.  Keep
        # the supported-files browser visible and provide delayed retries for
        # the first mapped frame.  The Configure guard also repairs a collapsed
        # pane after normal/windowed/full-screen transitions.
        self._main_sash_after_id = None
        self.content_pane.bind("<Map>", self._on_content_pane_layout_event, add="+")
        self.content_pane.bind("<Configure>", self._on_content_pane_layout_event, add="+")
        self.after_idle(lambda: self._ensure_supported_files_panel_visible(force=True))
        self.after(100, lambda: self._ensure_supported_files_panel_visible(force=True))
        self.after(500, lambda: self._ensure_supported_files_panel_visible(force=False))

        self.globalb_tab = ttk.Frame(main)
        self.bundle_tab = ttk.Frame(main)
        self.texture_tab = ttk.Frame(main)
        self.language_tab = ttk.Frame(main)
        self.track_tab = ttk.Frame(main)
        self.cars_tab = ttk.Frame(main)
        self.championship_tab = ttk.Frame(main)
        self.hot_pursuit_tab = ttk.Frame(main)
        self.slus_tab = ttk.Frame(main)
        self.msb_tab = ttk.Frame(main)
        self.log_tab = ttk.Frame(main)
        self.notes_tab = ttk.Frame(main)
        main.add(self.globalb_tab, text="Car data")
        main.add(self.bundle_tab, text="Bundles")
        main.add(self.texture_tab, text="Textures")
        main.add(self.language_tab, text="Language")
        main.add(self.cars_tab, text="3D Cars")
        main.add(self.track_tab, text="Tracks")
        main.add(self.championship_tab, text="Championship")
        main.add(self.hot_pursuit_tab, text="Hot Pursuit events")
        main.add(self.msb_tab, text="Audio")
        main.add(self.log_tab, text="Log")
        main.add(self.notes_tab, text="Workflow")

        self.supported_tab_rules = {
            str(self.globalb_tab): (
                "GLOBALB car editor",
                lambda path: path.name.upper() in {"GLOBALB.LZC", "GLOBALB.BUN"},
            ),
            str(self.bundle_tab): (
                "FRONTB / INGAMEB strings",
                lambda path: path.name.upper() in {"FRONTB.LZC", "INGAMEB.LZC"},
            ),
            str(self.texture_tab): (
                "Game textures",
                lambda path: path.name.upper() in {
                    "TEXTURES.BIN", "DRIVTEX.BIN", "DYNTEX.BIN", "HUDTEX.BIN", "TSELECT.BIN",
                    "FRONTB.BUN", "FRONTB.LZC", "GLOBALB.BUN", "GLOBALB.LZC", "INGAMEB.BUN", "INGAMEB.LZC"
                },
            ),
            str(self.language_tab): (
                "Language strings",
                lambda path: path.name.upper().startswith("FE_") and path.suffix.upper() == ".BIN" and "LANGUAGES" in {part.upper() for part in path.parts},
            ),
            str(self.cars_tab): (
                "3D Cars",
                lambda path: path.name.upper() in {"GEOMETRY.LZC", "GEOMETRY.BIN"} and "CARS" in {part.upper() for part in path.parts},
            ),
            str(self.track_tab): (
                "Track extractor",
                lambda path: bool(re.fullmatch(r"TRACKB\d+\.(?:LZC|BUN)", path.name.upper())),
            ),
            str(self.championship_tab): (
                "Championship events",
                lambda path: path.name.upper() in {
                    "FRONTB.LZC", "FRONTB.BUN", "ENGLISH_FRONTEND.BIN",
                    "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN", "CEA9F930"
                } or (path.name.upper().startswith("FE_") and path.suffix.upper() == ".BIN" and "LANGUAGES" in {part.upper() for part in path.parts}),
            ),
            str(self.hot_pursuit_tab): (
                "Hot Pursuit events",
                lambda path: path.name.upper() in {
                    "FRONTB.LZC", "FRONTB.BUN", "ENGLISH_FRONTEND.BIN",
                    "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN", "CEA9F930"
                } or (path.name.upper().startswith("FE_") and path.suffix.upper() == ".BIN" and "LANGUAGES" in {part.upper() for part in path.parts}),
            ),
            str(self.msb_tab): (
                "MSB engine audio",
                lambda path: path.suffix.upper() == ".MSB",
            ),
            str(self.log_tab): ("Log", lambda path: False),
            str(self.notes_tab): ("Rebuild notes", lambda path: False),
        }
        main.bind("<<NotebookTabChanged>>", self._on_main_tab_changed)

        self.globalb_tab.rowconfigure(0, weight=1)
        self.globalb_tab.columnconfigure(0, weight=1)
        self.globalb_editor = GlobalBEditorFrame(
            self.globalb_tab,
            log=self.log,
            get_quickbms=self.get_quickbms,
            on_saved=lambda p: self.refresh_supported_files(),
            get_lzc_tool=self.get_lzc_tool,
            get_lzc_command_template=self.get_lzc_command_template,
            get_active_extracted_root=lambda: self.find_extracted_root(),
            open_traffic_patcher=self.open_traffic_unlocker,
        )
        self.globalb_editor.grid(row=0, column=0, sticky="nsew")

        self.bundle_tab.rowconfigure(0, weight=1)
        self.bundle_tab.columnconfigure(0, weight=1)
        self.bundle_editor = GenericBundleEditorFrame(
            self.bundle_tab,
            log=self.log,
            get_quickbms=self.get_quickbms,
            on_saved=lambda p: self.refresh_supported_files(),
        )
        self.bundle_editor.grid(row=0, column=0, sticky="nsew")

        self.texture_tab.rowconfigure(0, weight=1)
        self.texture_tab.columnconfigure(0, weight=1)
        self.texture_editor = HP2TextureEditorFrame(
            self.texture_tab,
            log=self.log,
            on_saved=lambda p: self.refresh_supported_files(),
            get_active_extracted_root=lambda: self.find_extracted_root(),
        )
        self.texture_editor.grid(row=0, column=0, sticky="nsew")

        self.language_tab.rowconfigure(0, weight=1)
        self.language_tab.columnconfigure(0, weight=1)
        self.language_editor = FrontendLanguageEditorFrame(
            self.language_tab,
            log=self.log,
            on_saved=lambda p: self.refresh_supported_files(),
            get_active_extracted_root=lambda: self.find_extracted_root(),
        )
        self.language_editor.grid(row=0, column=0, sticky="nsew")

        self.cars_tab.rowconfigure(0, weight=1)
        self.cars_tab.columnconfigure(0, weight=1)
        self.car_geometry = CarGeometryExplorerFrame(
            self.cars_tab,
            log=self.log,
            get_active_extracted_root=lambda: self.find_extracted_root(),
            create_fast_iso=self.create_iso,
            create_growing_iso=self.create_iso,
        )
        self.car_geometry.grid(row=0, column=0, sticky="nsew")

        self.track_tab.rowconfigure(0, weight=1)
        self.track_tab.columnconfigure(0, weight=1)
        self.track_extractor = TrackExtractorFrame(
            self.track_tab,
            log=self.log,
            get_active_extracted_root=lambda: self.find_extracted_root(),
            run_background=self.run_bg,
        )
        self.track_extractor.grid(row=0, column=0, sticky="nsew")

        self.championship_tab.rowconfigure(0, weight=1)
        self.championship_tab.columnconfigure(0, weight=1)
        self.championship_explorer = ChampionshipEventExplorerFrame(
            self.championship_tab,
            log=self.log,
            get_active_extracted_root=lambda: self.find_extracted_root(),
            get_extra_paths=lambda: ([self.workspace / "iso_archives" / "SLUS_203.62"] if self.workspace else []),
            run_background=self.run_bg,
        )
        self.championship_explorer.grid(row=0, column=0, sticky="nsew")

        self.hot_pursuit_tab.rowconfigure(0, weight=1)
        self.hot_pursuit_tab.columnconfigure(0, weight=1)
        self.hot_pursuit_explorer = HotPursuitEventExplorerFrame(
            self.hot_pursuit_tab,
            log=self.log,
            get_active_extracted_root=lambda: self.find_extracted_root(),
            get_extra_paths=lambda: ([self.workspace / "iso_archives" / "SLUS_203.62"] if self.workspace else []),
            run_background=self.run_bg,
        )
        self.hot_pursuit_explorer.grid(row=0, column=0, sticky="nsew")

        self.slus_tab.rowconfigure(0, weight=1)
        self.slus_tab.columnconfigure(0, weight=1)
        self.slus_editor = SlusEditorFrame(
            self.slus_tab,
            log=self.log,
            on_saved=lambda p: self.log("Remember: Create patched ISO after editing SLUS."),
        )
        self.slus_editor.grid(row=0, column=0, sticky="nsew")

        self.msb_tab.rowconfigure(0, weight=1)
        self.msb_tab.columnconfigure(0, weight=1)
        self.msb_editor = MsbAudioEditorFrame(
            self.msb_tab,
            log=self.log,
            on_saved=lambda p: self.refresh_supported_files(),
        )
        self.msb_editor.grid(row=0, column=0, sticky="nsew")

        self.log_text = tk.Text(self.log_tab, wrap="word", font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True)

        notes = (
            "For a detailed explanation of every editor and patch area, open Help -> Mod Suite Guide.\n\n"
            "Writable user-data layout:\n"
            "%LOCALAPPDATA%\\NFSHP2-Mod-Suite\\\n"
            "  settings.json           saved tool paths and recent workspaces\n"
            "  logs/                   timestamped session logs\n"
            "  tools/                  optional user-managed external tools\n"
            "  workspaces/             new extracted ISO workspaces and build reports\n\n"
            "Direct ISO workflow\n"
            "1. Open ISO (Ctrl+O). Select a tool, then double-click a file on the left.\n"
            "2. Save inside the editor. GLOBALB uses Save / Sync BUN + LZC.\n"
            "3. Review edits shows files that differ from the read-only source.\n"
            "4. Stop PCSX2. Save ISO (Ctrl+S) creates a new copy, then reuses it. Save ISO As chooses a new target.\n"
            "5. Boot the output ISO. Reopen the clean source to continue editing the same cache.\n\n"
            "Tools → Load filename list accepts an optional FileNames.list for additional paths.\n"
            "Tools → Open ISO in legacy mode keeps full extraction and older projects separate.\n\n"
            "Supported executable: NFS HP2 PS2 NTSC-U SLUS_203.62. Keep a clean source ISO and use a separate output filename."
        )
        self.notes_text = tk.Text(self.notes_tab, wrap="word")
        self.notes_text.pack(fill="both", expand=True)
        self.notes_text.insert("1.0", notes)
        self.notes_text.config(state="disabled")

        self.status_var = tk.StringVar(value="Open an ISO to begin.")
        ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w").grid(row=3, column=0, sticky="ew")
        self.after_idle(self.populate_supported_files_from_cache)

    def _supported_sidebar_target_width(self, total_width: int) -> int:
        """Choose a useful sidebar width without starving the active editor."""

        if total_width <= 0:
            return 280
        minimum = 250 if total_width >= 1100 else 220
        desired = max(minimum, min(310, int(total_width * 0.19)))
        # Keep at least 650 px for the editor on normal desktop layouts.
        return max(minimum, min(desired, max(minimum, total_width - 650)))

    def _set_default_main_sash(self) -> None:
        self._ensure_supported_files_panel_visible(force=True)

    def _on_content_pane_layout_event(self, _event=None) -> None:
        """Repair a zero-width sidebar after Windows map/resize layout passes."""

        pending = getattr(self, "_main_sash_after_id", None)
        if pending:
            try:
                self.after_cancel(pending)
            except Exception:
                pass
        try:
            self._main_sash_after_id = self.after_idle(self._ensure_supported_files_panel_visible)
        except Exception:
            self._main_sash_after_id = None

    def _ensure_supported_files_panel_visible(self, force: bool = False) -> None:
        """Guarantee that the supported-file browser cannot initialize hidden."""

        self._main_sash_after_id = None
        if not hasattr(self, "content_pane") or not hasattr(self, "supported_files_frame"):
            return
        try:
            width = int(self.content_pane.winfo_width())
            if width < 700 or len(self.content_pane.panes()) < 2:
                return
            current = int(self.content_pane.sashpos(0))
            left_width = int(self.supported_files_frame.winfo_width())
            minimum_visible = 220 if width < 1100 else 250
            if force or current < minimum_visible or left_width < minimum_visible:
                self.content_pane.sashpos(0, self._supported_sidebar_target_width(width))
                self.update_idletasks()
        except (tk.TclError, AttributeError, ValueError):
            return

    def show_supported_files_panel(self) -> None:
        """User-facing recovery action for the supported-files browser."""

        self._ensure_supported_files_panel_visible(force=True)
        try:
            self.supported_tree.focus_set()
        except Exception:
            pass
        self.log("Supported files panel shown.")

    def reset_main_workspace_layout(self) -> None:
        """Restore the main sidebar and nested GLOBALB editor splitter widths."""

        self._ensure_supported_files_panel_visible(force=True)
        try:
            self.globalb_editor._set_default_editor_sashes()
        except Exception:
            pass
        self.log("Main workspace layout reset.")

    def destroy(self) -> None:
        """Stop the repeating UI pump before closing the application."""

        if getattr(self, "globalb_editor", None) and getattr(self.globalb_editor, "pair_saving", False):
            messagebox.showinfo("Saving GLOBALB", "Wait for the synchronized pair to finish saving.")
            return
        if self.saving_iso or getattr(self, "_shutting_down", False):
            return
        self._shutting_down = True
        for attr in ("_ui_pump_after_id", "_main_sash_after_id"):
            after_id = getattr(self, attr, None)
            if after_id:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        super().destroy()

    def post_ui(self, callback: Callable[[], None]) -> None:
        """Execute a callback on Tk's owning thread without calling Tk from workers."""
        if getattr(self, "_shutting_down", False):
            return
        if threading.get_ident() == self._main_thread_id:
            callback()
        else:
            self._ui_queue.put(callback)

    def _drain_ui_queue(self) -> None:
        """Drain worker results from the main thread; update()/mainloop both service this."""
        try:
            for _ in range(200):
                try:
                    callback = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    callback()
                except tk.TclError:
                    # The owning widget may have been closed while work finished.
                    pass
                except Exception as exc:
                    # Do not let one UI callback stop future background results.
                    try:
                        self.log_lines.append(f"[{datetime.now().strftime('%H:%M:%S')}] UI callback error: {exc}")
                    except Exception:
                        pass
            if self.winfo_exists():
                self._ui_pump_after_id = self.after(15, self._drain_ui_queue)
        except tk.TclError:
            self._ui_pump_after_id = None

    def log(self, msg: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        self.log_lines.append(line)
        try:
            with self.session_log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

        def _append():
            self.log_text.insert("end", line + "\n")
            self.log_text.see("end")
            self.status_var.set(msg[:180])
        self.post_ui(_append)

    def set_progress(self, text: str, mode: str = "determinate", value: Optional[float] = None, maximum: Optional[float] = None) -> None:
        def _set():
            self.progress_label.config(text=text)
            self.progress.config(mode=mode)
            if maximum is not None:
                self.progress.config(maximum=maximum)
            if value is not None:
                self.progress["value"] = value
        self.post_ui(_set)

    def start_busy(self, text: str) -> None:
        def _start():
            self.progress_label.config(text=text)
            self.progress.config(mode="indeterminate")
            self.progress.start(12)
        self.post_ui(_start)

    def stop_busy(self, text: str = "Idle") -> None:
        def _stop():
            self.progress.stop()
            self.progress.config(mode="determinate", maximum=100)
            self.progress["value"] = 0
            self.progress_label.config(text=text)
        self.post_ui(_stop)

    def run_bg(self, title: str, func: Callable[[], None]) -> None:
        # Busy-state widgets are updated on Tk's owning thread.  Worker code
        # performs only CPU/file work and posts all UI changes through the
        # queue, preventing visible freezes and cross-thread Tk failures.
        self.start_busy(title)

        def worker():
            try:
                self.log(f"--- {title} ---")
                func()
                self.log(f"--- Done: {title} ---")
                self.stop_busy("Done")
            except NothingToPatchError as exc:
                info = str(exc)
                self.log(f"INFO: {info}")
                self.stop_busy("No changes")
                self.post_ui(lambda info=info: messagebox.showinfo("No saved changes", info))
            except Exception as exc:
                err = str(exc)
                self.log(f"ERROR: {err}")
                self.stop_busy("Error")
                self.post_ui(lambda err=err: messagebox.showerror(title, err))

        threading.Thread(target=worker, daemon=True).start()

    def refresh_tool_labels(self) -> None:
        unpacker = self.settings.get("nfs_unpacker", "")
        self.tools_text.set(
            f"Unpacker: {unpacker if unpacker else '(auto-detect / not set)'}   |   "
            "LZC codec: built-in native EA COMP   |   ISO build mode: automatic"
        )

    def select_tool(self, key: str, title: str) -> None:
        path = filedialog.askopenfilename(title=title, filetypes=[("Executable", "*.exe"), ("All files", "*.*")])
        if path:
            self.settings[key] = path
            self.save_settings()
            self.refresh_tool_labels()

    def get_tool(self, key: str, friendly: str) -> Optional[Path]:
        val = self.settings.get(key)
        if val and Path(val).exists():
            return Path(val)

        # Best-effort auto-find for common command names.
        if key == "quickbms":
            hit = find_tool_in_path(["quickbms_4gb_files.exe", "quickbms.exe", "quickbms"])
        elif key == "nfs_unpacker":
            hit = find_tool_in_path(["NFS.Unpacker.exe", "nfs.unpacker.exe"])
        elif key == "nfs_packer":
            hit = find_tool_in_path(["NFS.Packer.exe", "nfs.packer.exe"])
        else:
            hit = None
        if hit:
            self.settings[key] = str(hit)
            self.save_settings()
            self.refresh_tool_labels()
            return hit

        if messagebox.askyesno("Tool required", f"{friendly} is not set. Select it now?"):
            self.select_tool(key, f"Select {friendly}")
            val = self.settings.get(key)
            if val and Path(val).exists():
                return Path(val)
        return None

    def get_quickbms(self) -> Optional[Path]:
        return self.get_tool("quickbms", "QuickBMS")

    def get_lzc_tool(self) -> Optional[Path]:
        val = self.settings.get("lzc_external_tool", "")
        if val and Path(val).exists():
            return Path(val)
        return None

    def get_lzc_command_template(self) -> str:
        return self.settings.get("lzc_external_command", "")

    def get_lzc_backend_mode(self) -> str:
        mode = self.settings.get("lzc_backend_mode", "native").strip().lower()
        # v0.6.x stored pyBIG/RefPack as option 3. Those streams are not HP2
        # EA COMP data, so silently migrate old auto/pybig settings to native.
        if mode in ("auto", "pybig"):
            return "native"
        return mode

    def set_lzc_backend_mode(self) -> None:
        current = self.get_lzc_backend_mode()
        choices = {
            "1": "native",
            "2": "external",
            "3": "quickbms",
        }
        prompt = (
            "Choose LZC backend mode:\n\n"
            "1 = native: built-in HP2 EA COMP encoder (recommended)\n"
            "2 = external: only a configured external tool/wrapper\n"
            "3 = quickbms: legacy reimport test; normally cannot recompress ea_comp\n\n"
            f"Current: {current}\n\n"
            "Enter 1, 2, or 3:"
        )
        current_to_num = {"native": "1", "external": "2", "quickbms": "3"}
        val = simpledialog.askstring(
            "LZC backend mode",
            prompt,
            initialvalue=current_to_num.get(current, current),
        )
        if val is None:
            return
        val = val.strip().lower()
        if val in choices:
            mode = choices[val]
        elif val in ("native", "external", "quickbms"):
            mode = val
        else:
            messagebox.showerror(
                "Invalid backend",
                "Use 1, 2, 3, native, external, or quickbms.",
            )
            return
        self.settings["lzc_backend_mode"] = mode
        self.save_settings()
        self.refresh_tool_labels()
        self.log(f"LZC backend mode set to: {mode}")
        messagebox.showinfo("LZC backend mode", f"LZC backend mode set to: {mode}")

    def select_lzc_tool(self) -> None:
        path = filedialog.askopenfilename(
            title="Select external HP2 EA COMP/LZC tool",
            filetypes=[("Executables", "*.exe"), ("All files", "*.*")]
        )
        if path:
            self.settings["lzc_external_tool"] = path
            self.save_settings()
            self.refresh_tool_labels()
            messagebox.showinfo(
                "External LZC tool set",
                "Now set the command template. Available placeholders:\\n"
                "{tool}\\n{input_bun}\\n{output_lzc}\\n{template_lzc}"
            )

    def set_lzc_command_template(self) -> None:
        current = self.settings.get(
            "lzc_external_command",
            '"{tool}" "{input_bun}" "{output_lzc}" "{template_lzc}"'
        )
        prompt = (
            "Enter external LZC command template.\\n\\n"
            "Placeholders:\\n"
            "{tool} = selected tool path\\n"
            "{input_bun} = edited decompressed GLOBALB data\\n"
            "{output_lzc} = LZC file to create/replace\\n"
            "{template_lzc} = original/source LZC\\n\\n"
            "Example only, adjust for the tool you pick:\\n"
            '"{tool}" "{input_bun}" "{output_lzc}" "{template_lzc}"'
        )
        value = simpledialog.askstring("External LZC command", prompt, initialvalue=current)
        if value is not None:
            self.settings["lzc_external_command"] = value
            self.save_settings()
            self.refresh_tool_labels()

    def export_log_dialog(self) -> None:
        default_name = self.session_log_path.name if hasattr(self, "session_log_path") else "NFSHP2_Mod_Suite.log"
        out = filedialog.asksaveasfilename(
            title="Export Mod Suite log",
            defaultextension=".log",
            initialfile=default_name,
            filetypes=[("Log files", "*.log"), ("Text files", "*.txt"), ("All files", "*.*")]
        )
        if not out:
            return
        out_path = Path(out)
        out_path.write_text("\\n".join(self.log_lines) + "\\n", encoding="utf-8")
        messagebox.showinfo("Log exported", f"Saved log to:\\n{out_path}")

    def open_iso_dialog(self, legacy=False) -> None:
        path = filedialog.askopenfilename(title="Open NFS HP2 PS2 ISO", filetypes=[("ISO files", "*.iso"), ("All files", "*.*")])
        if path:
            self.open_iso(Path(path), legacy=legacy)

    def _workspace_map(self) -> Dict[str, str]:
        mapping = self.settings.get("workspace_by_iso")
        if not isinstance(mapping, dict):
            mapping = {}
            self.settings["workspace_by_iso"] = mapping
        return mapping

    def _remember_workspace_for_iso(self) -> None:
        if not self.iso_path or not self.workspace:
            return
        self._workspace_map()[canonical_path_key(self.iso_path)] = str(self.workspace)

    def _set_workspace(self, path: Path, *, persist: bool = True, refresh: bool = True, reason: str = "Workspace set") -> Path:
        normalized = normalize_workspace_selection(path)
        if normalized.name.startswith("direct-") and (normalized.parent == WORKSPACE_DIR.resolve()):
            messagebox.showwarning("Direct cache", "Reopen its original ISO instead of selecting the cache folder.")
            return normalized
        self._legacy_mode()
        self.workspace = normalized
        if persist:
            self.settings["last_workspace"] = str(normalized)
            self._remember_workspace_for_iso()
            self.save_settings()
        self.log(f"{reason}: {normalized}")
        extracted = find_workspace_extracted_root(normalized)
        if extracted:
            self.log(f"Existing unpacked ZZDATA detected: {extracted}")
            self.log("Re-unpacking is not required. Existing edits remain in place.")
        self.update_workspace_status()
        if refresh:
            self.refresh_supported_files()
        return normalized

    def restore_saved_session(self) -> None:
        """Restore the most recent ISO/workspace without re-extracting data."""

        last_workspace_text = str(self.settings.get("last_workspace", "")).strip()
        last_iso_text = str(self.settings.get("last_iso", "")).strip()
        saved_workspace = Path(last_workspace_text) if last_workspace_text else None
        saved_iso = Path(last_iso_text) if last_iso_text else None

        if saved_iso and saved_iso.is_file():
            usable_workspace = saved_workspace if saved_workspace and saved_workspace.exists() else None
            self.open_iso(saved_iso, workspace_override=usable_workspace, quiet=True,
                          legacy=not self.settings.get("direct_mode", usable_workspace is None))
            return

        if saved_workspace and saved_workspace.exists():
            self._set_workspace(saved_workspace, persist=False, reason="Restored saved workspace")
            return

        self.update_workspace_status()
        self.refresh_supported_files()

    def _open_legacy_iso(self, iso_path: Path, *, workspace_override: Optional[Path] = None, quiet: bool = False) -> None:
        try:
            reader = IsoReader(iso_path)
            zdir = reader.find_entry(["NFSHP2", "ZDIR.BIN"])
            zzdata = reader.find_entry(["NFSHP2", "ZZDATA.BIN"])
            reader.close()

            self.iso_path = iso_path
            self._legacy_mode()
            self.iso_zdir_entry = zdir
            self.iso_zzdata_entry = zzdata

            default_workspace = WORKSPACE_DIR / (iso_path.stem + "_work")
            previous_workspace = str(self.settings.get("last_workspace", "")).strip()
            previous_iso = str(self.settings.get("last_iso", "")).strip()
            mapped_workspace = self._workspace_map().get(canonical_path_key(iso_path), "")

            if workspace_override:
                chosen_workspace = normalize_workspace_selection(workspace_override)
            elif mapped_workspace and Path(mapped_workspace).exists():
                chosen_workspace = normalize_workspace_selection(Path(mapped_workspace))
            elif not Path(previous_workspace).name.startswith("direct-") and previous_iso and canonical_path_key(Path(previous_iso)) == canonical_path_key(iso_path) and previous_workspace and Path(previous_workspace).exists():
                chosen_workspace = normalize_workspace_selection(Path(previous_workspace))
            else:
                chosen_workspace = default_workspace

            self.workspace = chosen_workspace
            self.settings["last_iso"] = str(iso_path)
            self.settings["last_workspace"] = str(self.workspace)
            self._remember_workspace_for_iso()
            self.save_settings()

            self.iso_label.config(text=f"{iso_path} | ZDIR LBA {zdir.extent_lba}, {zdir.size:,} bytes | ZZDATA LBA {zzdata.extent_lba}, {zzdata.size:,} bytes")
            self.log(f"Opened ISO: {iso_path}")
            self.log(f"Workspace for this ISO: {self.workspace}")
            if previous_workspace and Path(previous_workspace) != self.workspace:
                self.log(f"Workspace switched from previous setting: {previous_workspace}")
            self.log(f"Found NFSHP2/ZDIR.BIN at LBA {zdir.extent_lba}, size {zdir.size:,}")
            self.log(f"Found NFSHP2/ZZDATA.BIN at LBA {zzdata.extent_lba}, size {zzdata.size:,}")
            extracted = find_workspace_extracted_root(self.workspace)
            if extracted:
                self.log(f"Existing unpacked ZZDATA auto-detected: {extracted}")
                self.log("The workspace can be reused without running Unpack ZZDATA again.")
            self.update_workspace_status()
            self.refresh_supported_files()
        except Exception as exc:
            if quiet:
                self.log(f"Could not restore saved ISO: {exc}")
                if workspace_override and workspace_override.exists():
                    self._set_workspace(workspace_override, persist=False, reason="Restored saved workspace without ISO")
                return
            messagebox.showerror("Open ISO failed", str(exc))

    def open_workspace_dialog(self) -> None:
        initial = str(self.workspace) if self.workspace else str(WORKSPACE_DIR)
        path = filedialog.askdirectory(
            title="Open HP2 mod workspace (workspace root, zzdata_extracted, or ZZDATA)",
            initialdir=initial if Path(initial).exists() else None,
        )
        if path:
            self._set_workspace(Path(path))

    def update_workspace_status(self) -> None:
        if not hasattr(self, "workspace_status_var"):
            return
        if self.direct:
            self.workspace_status_var.set(f"{len(self.direct.files)} paths resolved • Files load on demand")
            return
        if not self.workspace:
            self.workspace_status_var.set("Workspace: none selected")
            return
        extracted = find_workspace_extracted_root(self.workspace)
        if extracted:
            self.workspace_status_var.set(f"Workspace ready: {self.workspace.name} (existing ZZDATA detected)")
        else:
            self.workspace_status_var.set(f"Workspace: {self.workspace.name} (ZZDATA not unpacked)")

    def refresh_workspace_files(self) -> None:
        if not self.workspace:
            saved = str(self.settings.get("last_workspace", "")).strip()
            if saved and Path(saved).exists():
                self._set_workspace(Path(saved), persist=False, refresh=False, reason="Recovered saved workspace")
        self.refresh_supported_files()
        self.after_idle(lambda: self._ensure_supported_files_panel_visible(force=True))
        root = self.find_extracted_root()
        if root:
            self.log(f"Workspace file list refreshed from: {root}")
        else:
            self.log("Workspace refresh found no unpacked zzdata_extracted tree.")
        self.update_workspace_status()

    def open_workspace_folder(self) -> None:
        if not self.workspace:
            saved = str(self.settings.get("last_workspace", "")).strip()
            if saved and Path(saved).exists():
                self._set_workspace(Path(saved), persist=False, refresh=False, reason="Recovered saved workspace")
        if not self.workspace or not self.workspace.exists():
            messagebox.showwarning("Workspace unavailable", "Open or select a workspace first.")
            return
        target = self.workspace.resolve(strict=False)
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            self.log(f"Opened workspace folder: {target}")
        except Exception as exc:
            messagebox.showerror("Open workspace folder failed", f"Could not open:\n{target}\n\n{exc}")

    def require_workspace(self) -> Path:
        if not self.workspace:
            if self.iso_path:
                mapped = self._workspace_map().get(canonical_path_key(self.iso_path), "")
                self.workspace = normalize_workspace_selection(Path(mapped)) if mapped else WORKSPACE_DIR / (self.iso_path.stem + "_work")
            else:
                raise RuntimeError("Open an ISO or workspace first.")
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.update_workspace_status()
        return self.workspace

    def extract_iso_archives(self) -> None:
        if self.direct:
            messagebox.showinfo("Direct ISO active", "For full extraction, first choose Tools → Open ISO in legacy mode.")
            return
        def task():
            if not self.iso_path or not self.iso_zdir_entry or not self.iso_zzdata_entry:
                raise RuntimeError("Open an ISO first.")
            ws = self.require_workspace()
            archives = ws / "iso_archives"
            archives.mkdir(parents=True, exist_ok=True)

            self.log(f"Extracting ISO archives to: {archives}")
            self.log(f"ZDIR source: LBA {self.iso_zdir_entry.extent_lba}, size {self.iso_zdir_entry.size:,} bytes")
            self.log(f"ZZDATA source: LBA {self.iso_zzdata_entry.extent_lba}, size {self.iso_zzdata_entry.size:,} bytes")
            reader = IsoReader(self.iso_path)
            reader.extract_entry(self.iso_zdir_entry, archives / "ZDIR.BIN")
            self.log(f"Extracted ZDIR.BIN -> {archives / 'ZDIR.BIN'}")
            reader.extract_entry(self.iso_zzdata_entry, archives / "ZZDATA.BIN")
            self.log(f"Extracted ZZDATA.BIN -> {archives / 'ZZDATA.BIN'}")
            try:
                slus_entry = reader.find_entry(["SLUS_203.62"])
                reader.extract_entry(slus_entry, archives / "SLUS_203.62")
                self.log(f"Extracted SLUS_203.62 -> {archives / 'SLUS_203.62'}")
            except Exception as exc:
                self.log(f"SLUS_203.62 not extracted automatically: {exc}")
            reader.close()
        self.run_bg("Extract ISO archives", task)

    def unpack_zzdata(self) -> None:
        if self.direct:
            messagebox.showinfo("Direct ISO active", "For full extraction, first choose Tools → Open ISO in legacy mode.")
            return
        existing_root = self.find_extracted_root()
        if existing_root and any(path.is_file() for path in existing_root.rglob("*")):
            proceed = messagebox.askyesno(
                "Existing ZZDATA workspace detected",
                "This workspace already contains unpacked ZZDATA files and may include unsaved mod progress.\n\n"
                f"Existing tree:\n{existing_root}\n\n"
                "You do not need to unpack again to continue editing. Choosing Yes will move the current tree to a timestamped backup and create a fresh extraction.\n\n"
                "Continue with a fresh unpack?",
                default="no",
            )
            if not proceed:
                self.log("Unpack ZZDATA cancelled because an existing extracted workspace was detected.")
                self.refresh_workspace_files()
                return

        def task():
            unpacker = self.get_tool("nfs_unpacker", "NFS.Unpacker")
            if unpacker is None:
                raise RuntimeError("NFS.Unpacker is required.")
            validate_ekey_projects_folder(unpacker, "NFS.Unpacker")
            ws = self.require_workspace()
            archives = ws / "iso_archives"
            zdir = archives / "ZDIR.BIN"
            zzdata = archives / "ZZDATA.BIN"
            if not zdir.exists() or not zzdata.exists():
                raise RuntimeError("Missing extracted ZDIR.BIN/ZZDATA.BIN. Run Extract ISO archives first.")

            self.log(f"Archive input folder: {archives}")
            self.log(f"ZDIR.BIN size: {zdir.stat().st_size:,} bytes")
            self.log(f"ZZDATA.BIN size: {zzdata.stat().st_size:,} bytes")
            self.log("Starting ZZDATA extraction. This can take a while; the progress bar will pulse while Ekey's unpacker is running.")

            out = ws / "zzdata_extracted"
            previous = move_existing_directory_to_timestamped_backup(out, self.log)
            if previous:
                self.log("A clean extraction folder is being used. This prevents Ekey's unpacker from leaving stale existing files in place.")
            out.mkdir(parents=True, exist_ok=True)

            # Ekey's unpacker finds ZZDATA.BIN beside ZDIR.BIN.
            # Run from the EXE folder so its Projects/FileNames.list dependency resolves consistently.
            run_command([str(unpacker), "-true", str(zdir), str(out)], self.log, cwd=unpacker.parent)
            recovery_results = recover_known_unknown_files(out, self.log)
            self.log(f"Known hash-named file recovery: {recovery_summary(recovery_results)}")
            count = sum(1 for p in out.rglob("*") if p.is_file())
            self.log(f"ZZDATA extraction complete. Files currently in extracted tree: {count:,}")
            self.after(0, self.refresh_supported_files)
        self.run_bg("Unpack ZZDATA", task)

    def recover_known_unknowns(self) -> None:
        if self.direct:
            messagebox.showinfo("Direct ISO active", "For full extraction, first choose Tools → Open ISO in legacy mode.")
            return
        def task():
            root = self.find_extracted_root()
            if not root:
                raise RuntimeError("Unpack ZZDATA first.")
            results = recover_known_unknown_files(root, self.log)
            summary = recovery_summary(results)
            self.log(f"Known hash-named file recovery: {summary}")
            self.after(0, self.refresh_supported_files)
            self.after(0, lambda: messagebox.showinfo("Known file recovery", summary))
        self.run_bg("Recover known hash-named files", task)

    def find_extracted_root(self) -> Optional[Path]:
        return find_workspace_extracted_root(self.workspace)

    def refresh_supported_files(self) -> None:
        root = self.find_extracted_root()
        self.supported_files_cache = []

        if self.direct:
            self.supported_files_cache = [
                ("ISO", self.direct.path(name), Path(name)) for name in self.direct.files
            ]
        elif root:
            names = [
                "GLOBALB.LZC",
                "GLOBALB.BUN",
                "INGAMEB.LZC",
                "INGAMEB.BUN",
                "FRONTB.LZC",
                "FRONTB.BUN",
                "TEXTURES.BIN",
                "DRIVTEX.BIN",
                "DYNTEX.BIN",
                "HUDTEX.BIN",
                "TSELECT.BIN",
            ]
            for path in root.rglob("*"):
                upper_name = path.name.upper()
                is_track_bundle = bool(re.fullmatch(r"TRACKB\d+\.(?:LZC|BUN)", upper_name))
                is_car_geometry = upper_name in {"GEOMETRY.LZC", "GEOMETRY.BIN"} and "CARS" in {part.upper() for part in path.parts}
                is_championship_source = upper_name in {
                    "FRONTB.LZC", "FRONTB.BUN", "ENGLISH_FRONTEND.BIN",
                    "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN", "CEA9F930"
                } or (upper_name.startswith("FE_") and upper_name.endswith(".BIN") and "LANGUAGES" in {part.upper() for part in path.parts})
                if path.is_file() and (upper_name in names or path.suffix.upper() == ".MSB" or is_track_bundle or is_car_geometry or is_championship_source):
                    self.supported_files_cache.append(("ZZDATA", path, path.relative_to(root)))

        self.supported_files_cache.sort(key=lambda item: (item[0], item[2].name.upper(), str(item[2]).upper()))
        self.populate_supported_files_from_cache()
        self.update_workspace_status()
        self.log(f"Supported files found: {len(self.supported_files_cache)}")

    def _active_supported_tab_rule(self):
        if not hasattr(self, "main_notebook"):
            return "Supported files", lambda path: True
        selected = self.main_notebook.select()
        return getattr(self, "supported_tab_rules", {}).get(selected, ("Supported files", lambda path: True))

    def _on_main_tab_changed(self, _event=None) -> None:
        self._prepare_event_files()
        self.populate_supported_files_from_cache()
        if hasattr(self, "championship_tab") and self.main_notebook.select() == str(self.championship_tab):
            self.after_idle(self.championship_explorer.on_tab_activated)
        if hasattr(self, "hot_pursuit_tab") and self.main_notebook.select() == str(self.hot_pursuit_tab):
            self.after_idle(self.hot_pursuit_explorer.on_tab_activated)

    def populate_supported_files_from_cache(self) -> None:
        if not hasattr(self, "supported_tree"):
            return
        for item in self.supported_tree.get_children(""):
            self.supported_tree.delete(item)
        self.supported_tree_paths = {}

        tab_name, predicate = self._active_supported_tab_rule()
        if hasattr(self, "supported_files_frame"):
            self.supported_files_frame.configure(text=f"Files for: {tab_name}")

        q = ""
        if hasattr(self, "supported_filter_var"):
            q = self.supported_filter_var.get().strip().upper()

        grouped: Dict[str, List[Tuple[str, Path, Path]]] = {}
        for source, path, rel in getattr(self, "supported_files_cache", []):
            if not predicate(path):
                continue
            searchable = f"{source} {rel}".upper()
            if q and q not in searchable:
                continue
            parent = rel.parent.as_posix()
            if parent in {"", "."}:
                parent = "ZZDATA root"
            grouped.setdefault(parent, []).append((source, path, rel))

        matching_count = sum(len(entries) for entries in grouped.values())
        total_count = len(getattr(self, "supported_files_cache", []))
        if hasattr(self, "supported_count_var"):
            self.supported_count_var.set(f"{matching_count} matching files / {total_count} supported")
        if hasattr(self, "supported_files_frame"):
            self.supported_files_frame.configure(text=f"Files for: {tab_name} ({matching_count})")

        if not grouped:
            message = "No matching files for this tab" if self.workspace else "Open an ISO to browse files"
            if tab_name in {"Log", "Rebuild notes"}:
                message = "This tab does not use workspace files"
            self.supported_tree.insert("", "end", text=message, open=False)
            return

        # Small, tool-specific lists should expose the actual files immediately.
        # Large car/track/texture collections remain collapsed unless filtered.
        auto_open_groups = bool(q) or matching_count <= 12
        for group_index, group_name in enumerate(sorted(grouped, key=str.upper)):
            entries = sorted(grouped[group_name], key=lambda item: (item[2].name.upper(), str(item[2]).upper()))
            group_id = f"folder_{group_index}"
            self.supported_tree.insert(
                "",
                "end",
                iid=group_id,
                text=f"{group_name} ({len(entries)})",
                open=auto_open_groups,
            )
            for file_index, entry in enumerate(entries):
                source, path, rel = entry
                item_id = f"file_{group_index}_{file_index}"
                self.supported_tree.insert(group_id, "end", iid=item_id, text=rel.name)
                self.supported_tree_paths[item_id] = entry

    def _on_supported_tree_double_click(self, event) -> None:
        item_id = self.supported_tree.identify_row(event.y)
        if not item_id:
            return
        self.supported_tree.selection_set(item_id)
        if item_id in self.supported_tree_paths:
            self.open_selected_supported_file()
            return
        if self.supported_tree.parent(item_id) == "":
            self.supported_tree.item(item_id, open=not bool(self.supported_tree.item(item_id, "open")))


    def open_selected_supported_file(self) -> None:
        selection = self.supported_tree.selection() if hasattr(self, "supported_tree") else ()
        if not selection:
            messagebox.showwarning("No selection", "Select a supported file first.")
            return

        selected_id = selection[0]
        selected_entry = self.supported_tree_paths.get(selected_id)
        if selected_entry is None:
            if self.supported_tree.parent(selected_id) == "":
                self.supported_tree.item(selected_id, open=not bool(self.supported_tree.item(selected_id, "open")))
            else:
                messagebox.showwarning("No file selected", "Select a file inside one of the folder groups.")
            return

        _source, path, _rel = selected_entry

        try:
            if self.direct and _source == "ISO":
                path = self.direct.stage(_rel.as_posix())
                if path.stem == "GEOMETRY":
                    self.direct.stage_named("GLOBALB.BUN")
            upper = path.name.upper()
            self.log(f"Opening supported file: {path}")

            championship_sources = {
                "FRONTB.LZC", "FRONTB.BUN", "ENGLISH_FRONTEND.BIN",
                "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN", "CEA9F930"
            }
            is_frontend_language = upper.startswith("FE_") and upper.endswith(".BIN") and "LANGUAGES" in {part.upper() for part in path.parts}
            texture_sources = {
                "TEXTURES.BIN", "DRIVTEX.BIN", "DYNTEX.BIN", "HUDTEX.BIN", "TSELECT.BIN",
                "FRONTB.BUN", "FRONTB.LZC", "GLOBALB.BUN", "GLOBALB.LZC", "INGAMEB.BUN", "INGAMEB.LZC"
            }
            if self.main_notebook.select() == str(self.texture_tab) and upper in texture_sources:
                self.texture_editor.open_path(path)
                self.main_notebook.select(self.texture_tab)
            elif self.main_notebook.select() == str(self.language_tab) and is_frontend_language:
                self.language_editor.open_path(path)
                self.main_notebook.select(self.language_tab)
            elif self.main_notebook.select() == str(self.championship_tab) and (upper in championship_sources or is_frontend_language):
                self.championship_explorer.open_candidate(path)
                self.main_notebook.select(self.championship_tab)
            elif self.main_notebook.select() == str(self.hot_pursuit_tab) and (upper in championship_sources or is_frontend_language):
                self.hot_pursuit_explorer.open_candidate(path)
                self.main_notebook.select(self.hot_pursuit_tab)
            elif upper in ("GLOBALB.BUN", "GLOBALB.LZC"):
                self.globalb_editor.open_path(path)
                self.main_notebook.select(self.globalb_tab)
            elif upper in ("FRONTB.BUN", "FRONTB.LZC", "INGAMEB.BUN", "INGAMEB.LZC"):
                self.bundle_editor.open_path(path)
                self.main_notebook.select(self.bundle_tab)
            elif upper == "TEXTURES.BIN":
                self.texture_editor.open_path(path)
                self.main_notebook.select(self.texture_tab)
            elif upper in {"GEOMETRY.LZC", "GEOMETRY.BIN"} and "CARS" in {part.upper() for part in path.parts}:
                self.car_geometry.open_geometry_dialog_path(path)
                self.main_notebook.select(self.cars_tab)
            elif re.fullmatch(r"TRACKB\d+\.(?:LZC|BUN)", upper):
                self.track_extractor.open_path(path)
                self.main_notebook.select(self.track_tab)
            elif is_frontend_language:
                self.language_editor.open_path(path)
                self.main_notebook.select(self.language_tab)
            elif upper in {"ENGLISH_FRONTEND.BIN", "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN", "CEA9F930"}:
                self.championship_explorer.open_candidate(path)
                self.main_notebook.select(self.championship_tab)
            elif upper.startswith(("SLUS_", "SLES_", "SCUS_", "SCES_")):
                self.slus_editor.open_path(path)
            elif path.suffix.upper() == ".MSB":
                self.msb_editor.open_path(path)
                self.main_notebook.select(self.msb_tab)
            else:
                messagebox.showinfo("Not editable yet", f"No editor registered for {path.name}.")
        except Exception as exc:
            messagebox.showerror("Open supported file failed", str(exc))


    def pack_zzdata(self) -> None:
        def task():
            packer = self.get_tool("nfs_packer", "NFS.Packer")
            if packer is None:
                raise RuntimeError("NFS.Packer is required.")
            validate_ekey_projects_folder(packer, "NFS.Packer")
            ws = self.require_workspace()
            extracted = ws / "zzdata_extracted"
            if not extracted.exists():
                raise RuntimeError("Missing zzdata_extracted. Run Unpack ZZDATA first.")

            build = ws / "build"
            packroot = build / "PACKROOT"
            zzdata0_root = packroot / "ZZDATA0"
            packed = build / "PACKED"

            if packroot.exists():
                shutil.rmtree(packroot)
            if packed.exists():
                shutil.rmtree(packed)

            self.log("Preparing PACKROOT/ZZDATA0 ...")
            file_count = sum(
                1 for p in extracted.rglob("*")
                if p.is_file() and not p.name.upper().endswith(".BAK")
            )
            self.log(f"Copying extracted tree into pack root. Source files excluding .bak backups: {file_count:,}")
            self.log("Pack ZZDATA is only used by 5B Packed ISO. 5A Direct ISO ignores this packed output.")
            shutil.copytree(
                extracted,
                zzdata0_root,
                ignore=shutil.ignore_patterns("*.bak", "*.BAK"),
            )

            self.log("Starting ZZDATA packing. This can take a while; the progress bar will pulse while Ekey's packer is running.")
            run_command([str(packer), str(packroot), str(packed)], self.log, cwd=packer.parent)

            zdir_new = packed / "ZDIR.BIN"
            zdir_backup = packed / "ZDIR.newformat.BIN"
            zdir_hp2 = packed / "ZDIR.BIN"
            zzdata0 = packed / "ZZDATA0.BIN"
            zzdata = packed / "ZZDATA.BIN"

            if not zdir_new.exists() or not zzdata0.exists():
                raise RuntimeError("NFS.Packer did not produce ZDIR.BIN and ZZDATA0.BIN.")

            shutil.copyfile(zdir_new, zdir_backup)
            count = convert_zdir_new24_to_hp2_old12(zdir_backup, zdir_hp2)
            shutil.copyfile(zzdata0, zzdata)

            self.log(f"Fixed ZDIR: {count} entries, 24-byte packer format -> HP2 old 12-byte format.")
            self.log(f"Packed HP2 files ready:\n  {zdir_hp2}\n  {zzdata}")
        self.run_bg("Pack ZZDATA", task)

    def quick_patch_slus_lzc_to_bun(self) -> None:
        """One-click patch workspace SLUS_203.62 to prefer BUN refs for key bundles."""
        try:
            ws = self.require_workspace()
            slus_path = ws / "iso_archives" / "SLUS_203.62"
            if not slus_path.exists():
                messagebox.showwarning(
                    "SLUS not extracted",
                    "Run '2. Extract ISO archives' first so the tool can patch workspace/iso_archives/SLUS_203.62."
                )
                return

            data = bytearray(slus_path.read_bytes())
            backup = slus_path.with_suffix(slus_path.suffix + ".bak")
            if not backup.exists():
                shutil.copyfile(slus_path, backup)

            patched = patch_slus_lzc_to_bun_bytes(data, self.log)
            slus_path.write_bytes(bytes(data))
            self.log(f"Saved quick-patched SLUS: {slus_path}")
            self.log(f"SLUS now contains GLOBALB.LZC: {b'GLOBALB.LZC' in bytes(data).upper()}")
            self.log(f"SLUS now contains GLOBALB.BUN: {b'GLOBALB.BUN' in bytes(data).upper()}")
            if backup.exists():
                diff_count, first = count_file_differences(slus_path, backup)
                self.log(f"SLUS verification: {diff_count:,} byte(s) differ from .bak.")
                if first:
                    self.log("  First diff offsets: " + ", ".join(hex(x) for x in first))

            # Keep the SLUS editor tab synchronized and make it obvious where the other button lives.
            try:
                self.slus_editor.open_path(slus_path)
            except Exception as exc:
                self.log(f"Could not refresh SLUS editor after quick patch: {exc}")

            if patched:
                messagebox.showinfo(
                    "SLUS patched",
                    f"Patched {len(patched)} LZC reference(s) to BUN in workspace SLUS_203.62.\n\n"
                    "Now edit GLOBALB.BUN, save, then use 5A Direct patched ISO."
                )
            else:
                messagebox.showinfo(
                    "No refs patched",
                    "No GLOBALB/INGAMEB/FRONTB .LZC references were found in SLUS_203.62.\n\n"
                    "That means the game may choose LZC/BUN another way."
                )
        except Exception as exc:
            messagebox.showerror("SLUS quick patch failed", str(exc))


    def _iso_output_map(self) -> Dict[str, str]:
        mapping = self.settings.get("iso_output_by_source")
        if not isinstance(mapping, dict):
            mapping = {}
            self.settings["iso_output_by_source"] = mapping
        return mapping

    def _select_iso_output_path(self) -> Optional[Path]:
        if not self.iso_path:
            messagebox.showwarning("No ISO opened", "Open the clean/original NFS HP2 PS2 ISO first.")
            return None

        saved_text = str(self._iso_output_map().get(canonical_path_key(self.iso_path), "")).strip()
        saved = Path(saved_text) if saved_text else None
        if saved is not None:
            initial_dir = saved.parent if saved.parent.exists() else self.iso_path.parent
            initial_file = saved.name
        else:
            initial_dir = self.iso_path.parent
            initial_file = f"{_stable_fast_iso_stem(self.iso_path.stem)}_MODDED.iso"

        selected = filedialog.asksaveasfilename(
            parent=self,
            title="Save built NFS HP2 ISO as",
            initialdir=str(initial_dir),
            initialfile=initial_file,
            defaultextension=".iso",
            filetypes=[("ISO disc image", "*.iso"), ("All files", "*.*")],
            confirmoverwrite=True,
        )
        if not selected:
            return None

        output = Path(selected).expanduser().resolve(strict=False)
        if canonical_path_key(output) == canonical_path_key(self.iso_path):
            messagebox.showerror(
                "Choose a different output file",
                "The built ISO cannot overwrite the clean source ISO. Choose another filename or folder.",
            )
            return None

        if not self.direct:
            self._remember_iso_output(output)
            self.save_settings()
        return output

    def _remember_iso_output(self, output: Path) -> None:
        self._iso_output_map()[canonical_path_key(self.iso_path)] = str(output)
        self.settings["last_iso_output"] = str(output)

    def create_iso(self, save_as=False) -> None:
        """Choose and run the fastest safe ISO build automatically."""
        if self.direct:
            self._save_direct(save_as)
            return

        if not self.iso_path:
            messagebox.showwarning("No ISO opened", "Open the clean/original NFS HP2 PS2 ISO first.")
            return
        try:
            ws = self.require_workspace()
            archives = ws / "iso_archives"
            extracted = self.find_extracted_root() or (ws / "zzdata_extracted")
            if not (archives / "ZDIR.BIN").is_file() or not (archives / "ZZDATA.BIN").is_file():
                raise RuntimeError("Missing clean ZDIR.BIN/ZZDATA.BIN. Run Extract ISO archives first.")
            if not extracted.is_dir():
                raise RuntimeError("Missing unpacked ZZDATA workspace. Run Unpack ZZDATA first.")

            output = self._select_iso_output_path()
            if output is None:
                return

            plan = choose_iso_build_plan(extracted, archives)
            self.log(f"Automatic ISO build decision: {plan.mode} | {plan.reason}")
            self.log(f"Selected ISO output: {output}")
            for detail in plan.size_changes:
                self.log(f"Size-changing archive entry: {detail}")

            if plan.requires_archive_rebuild:
                self.create_growing_zzdata_iso(output)
            else:
                self.create_fast_test_iso(output)
        except Exception as exc:
            messagebox.showerror("Create ISO", str(exc))

    def create_fast_test_iso(self, output_iso: Optional[Path] = None) -> None:
        """Build the quick same-size ISO path. Kept as an internal compatibility entrypoint."""
        def task():
            if not self.iso_path or not self.iso_zzdata_entry:
                raise RuntimeError("Open an ISO first.")

            ws = self.require_workspace()
            archives = ws / "iso_archives"
            original_zzdata = archives / "ZZDATA.BIN"
            extracted = self.find_extracted_root() or (ws / "zzdata_extracted")
            if not original_zzdata.exists():
                raise RuntimeError("Missing original ZZDATA.BIN. Run Extract ISO archives first.")
            if not extracted.exists():
                raise RuntimeError("Missing zzdata_extracted. Run Unpack ZZDATA first.")

            build = ws / "build" / "FAST_TEST"
            build.mkdir(parents=True, exist_ok=True)
            clean_stem = _stable_fast_iso_stem(self.iso_path.stem)
            out_iso = Path(output_iso) if output_iso is not None else self.iso_path.with_name(clean_stem + "_MODDED.iso")
            manifest_path = build / "FAST_TEST_MANIFEST.json"
            report_path = build / "FAST_TEST_REPORT.txt"

            slus_path = archives / "SLUS_203.62"
            slus_entry: Optional[IsoEntry] = None
            if slus_path.exists():
                try:
                    reader = IsoReader(self.iso_path)
                    slus_entry = reader.find_entry(["SLUS_203.62"])
                    reader.close()
                except Exception as exc:
                    self.log(f"SLUS lookup skipped in quick same-size mode: {exc}")

            result = patch_fast_test_iso(
                source_iso=self.iso_path,
                output_iso=out_iso,
                original_zzdata=original_zzdata,
                zzdata_entry=self.iso_zzdata_entry,
                extracted_root=extracted,
                manifest_path=manifest_path,
                report_path=report_path,
                log=self.log,
                slus_entry=slus_entry,
                slus_path=slus_path if slus_path.exists() else None,
                original_zdir=archives / "ZDIR.BIN",
            )

            mode = "Created reusable base copy" if result.created_new_copy else "Updated existing ISO in place"
            self.log(f"Quick same-size ISO complete: {result.output_iso}")
            self.log(f"{mode}; patched={result.patched_count}, already current={result.unchanged_count}, elapsed={result.elapsed_seconds:.3f}s")
            self.log(f"Quick ISO report: {report_path}")
            self.after(0, self.texture_editor.refresh_fast_test_status)
            self.after(0, self.championship_explorer.refresh_fast_test_status)
            self.after(0, lambda: messagebox.showinfo(
                "ISO ready",
                f"{mode}:\n{result.output_iso}\n\n"
                f"Patched regions: {result.patched_count}\n"
                f"Already current: {result.unchanged_count}\n"
                f"Elapsed: {result.elapsed_seconds:.2f} seconds\n\n"
                "Build mode: quick same-size update. The first run copies the ISO once; later runs update only edited regions.\n"
                "Stop/reset PCSX2 before rebuilding so it reloads the changed data.\n\n"
                f"Report:\n{report_path}"
            ))

        self.run_bg("Create ISO (quick same-size update)", task)


    def create_growing_zzdata_iso(self, output_iso: Optional[Path] = None) -> None:
        """Rebuild old-format ZDIR/ZZDATA and resize the ISO safely.

        It rewrites every old 12-byte ZDIR offset after a modified archive entry
        changes size, preserves unknown payloads byte-for-byte, and can relocate
        normal ISO files that physically follow ZZDATA before writing the verified ISO.
        """
        def task():
            if not self.iso_path or not self.iso_zdir_entry or not self.iso_zzdata_entry:
                raise RuntimeError("Open an ISO first.")

            ws = self.require_workspace()
            archives = ws / "iso_archives"
            original_zdir = archives / "ZDIR.BIN"
            original_zzdata = archives / "ZZDATA.BIN"
            extracted = self.find_extracted_root() or (ws / "zzdata_extracted")
            if not original_zdir.is_file() or not original_zzdata.is_file():
                raise RuntimeError("Missing clean ZDIR.BIN/ZZDATA.BIN. Run Extract ISO archives first.")
            if not extracted.is_dir():
                raise RuntimeError("Missing unpacked ZZDATA workspace. Run Unpack ZZDATA first.")

            build = ws / "build" / "GROWING"
            build.mkdir(parents=True, exist_ok=True)
            report_path = build / "GROWING_ZZDATA_REPORT.txt"

            analysis = analyze_hp2_tail_growth(self.iso_path)
            self.log(
                f"ISO growth analysis: ZZDATA LBA={analysis.zzdata.extent_lba}, "
                f"size={analysis.zzdata.size:,}, strategy={analysis.strategy}, "
                f"following_extents={len(analysis.blockers)}"
            )
            if not analysis.tail_safe:
                for item in analysis.blockers:
                    self.log(
                        f"Tail relocation candidate: {item.path} | "
                        f"LBA {item.extent_lba} | size {item.size:,}"
                    )
            if not analysis.tail_safe and not analysis.relocation_safe:
                blockers = [
                    f"{item.path} | LBA {item.extent_lba} | size {item.size:,} | flags 0x{item.flags:02X}"
                    for item in analysis.blockers
                ]
                report_path.write_text(
                    "NFS HP2 PS2 Growing ZZDATA ISO Analysis\n"
                    f"Source ISO: {self.iso_path}\n"
                    f"ZZDATA: LBA {analysis.zzdata.extent_lba}, size {analysis.zzdata.size:,}\n"
                    "Result: BLOCKED - following extents are not safely relocatable.\n\n"
                    + "\n".join(blockers)
                    + f"\n\nReason: {analysis.relocation_reason}\n",
                    encoding="utf-8",
                )
                raise RuntimeError(
                    "The custom ZZDATA archive was prepared, but this ISO contains a tail layout that the "
                    "safe relocation builder does not support.\n\n"
                    f"Reason: {analysis.relocation_reason}\n\n"
                    f"Analysis report: {report_path}"
                )

            replacements = discover_workspace_replacements(
                extracted,
                supported_predicate=is_supported_direct_patch_path,
            )
            if not replacements:
                raise NothingToPatchError(
                    "No modified supported workspace files with clean .bak baselines were found."
                )
            validate_workspace_lzc_pairs(replacements, log=self.log)

            rebuilt_zdir = build / "ZDIR.BIN"
            rebuilt_zzdata = build / "ZZDATA.BIN"
            archive_result = build_growing_hp2_archive(
                original_zdir=original_zdir,
                original_zzdata=original_zzdata,
                output_zdir=rebuilt_zdir,
                output_zzdata=rebuilt_zzdata,
                replacements=replacements,
                log=self.log,
            )

            hash_prefix = sha256_file(rebuilt_zzdata)[:8]
            clean_stem = _stable_fast_iso_stem(self.iso_path.stem)
            out_iso = Path(output_iso) if output_iso is not None else self.iso_path.with_name(clean_stem + "_MODDED.iso")
            extra_replacements: List[Tuple[str, Path]] = []
            slus = archives / "SLUS_203.62"
            if slus.is_file():
                extra_replacements.append(("SLUS_203.62", slus))

            iso_result = build_tail_grown_hp2_iso(
                source_iso=self.iso_path,
                output_iso=out_iso,
                rebuilt_zdir=rebuilt_zdir,
                rebuilt_zzdata=rebuilt_zzdata,
                extra_replacements=extra_replacements,
                log=self.log,
            )

            replacement_lines = [
                f"{item.archive_path}: {item.old_size:,} -> {item.new_size:,} bytes"
                for item in replacements
            ]
            range_lines = [
                f"0x{item.old_offset:X}+{item.old_size:,} -> "
                f"0x{item.new_offset:X}+{item.new_size:,} | "
                f"{', '.join(item.replacement_paths) if item.replacement_paths else 'preserved'}"
                for item in archive_result.ranges
                if item.replacement_paths
            ]
            relocation_lines = [
                f"{', '.join(item.paths)} | LBA {item.old_lba} -> {item.new_lba} | "
                f"{item.size:,} bytes | SHA-256 {item.sha256}"
                for item in iso_result.relocated_extents
            ]
            report_path.write_text(
                "\n".join([
                    "NFS HP2 PS2 Rebuilt ZZDATA ISO Report",
                    f"Source ISO: {self.iso_path}",
                    f"Output ISO: {out_iso}",
                    f"Workspace: {ws}",
                    f"ZDIR records: {archive_result.entry_count:,}",
                    f"Unique payload ranges: {archive_result.unique_payload_count:,}",
                    f"Original ZZDATA: {archive_result.original_zzdata_size:,} bytes",
                    f"Rebuilt ZZDATA: {archive_result.rebuilt_zzdata_size:,} bytes",
                    f"ZZDATA growth: {archive_result.growth_bytes:+,} bytes",
                    f"Original ISO: {iso_result.old_iso_size:,} bytes",
                    f"Output ISO: {iso_result.new_iso_size:,} bytes",
                    f"ZZDATA LBA retained: {iso_result.zzdata_lba}",
                    f"ISO growth strategy: {iso_result.strategy}",
                    f"Relocated ISO extents: {len(iso_result.relocated_extents)}",
                    f"Output ISO SHA-256: {iso_result.sha256}",
                    "",
                    "Workspace replacements:",
                    *replacement_lines,
                    "",
                    "Rewritten physical archive ranges:",
                    *range_lines,
                    "",
                    "Relocated ISO file extents:",
                    *(relocation_lines or ["None - ZZDATA was already the final live extent."]),
                    "",
                    "Validation:",
                    "PASS ZDIR record order/hash preservation",
                    "PASS all rebuilt ZDIR ranges stay inside ZZDATA",
                    "PASS replacement payload byte verification",
                    "PASS compressed LZC/raw BIN-BUN synchronization",
                    "PASS ISO9660 ZZDATA directory size update",
                    "PASS relocated ISO directory-record LBA updates",
                    "PASS relocated file byte/hash verification",
                    "PASS ISO volume-space size update",
                    "PASS final ISO ZDIR and ZZDATA byte-for-byte verification",
                ]) + "\n",
                encoding="utf-8",
            )
            self.log(f"Rebuilt-ZZDATA ISO ready: {out_iso}")
            self.log(f"Growing build report: {report_path}")
            self.after(0, lambda: messagebox.showinfo(
                "ISO ready",
                f"Created and verified:\n{out_iso}\n\n"
                f"ZZDATA: {archive_result.original_zzdata_size:,} -> "
                f"{archive_result.rebuilt_zzdata_size:,} bytes "
                f"({archive_result.growth_bytes:+,})\n"
                f"ISO: {iso_result.old_iso_size:,} -> {iso_result.new_iso_size:,} bytes\n"
                f"ISO strategy: {iso_result.strategy}\n"
                f"Relocated live extents: {len(iso_result.relocated_extents)}\n\n"
                "Build mode: rebuilt ZDIR/ZZDATA because one or more archive entries changed size.\n\n"
                f"Report:\n{report_path}"
            ))

        self.run_bg("Create ISO (rebuilt ZDIR/ZZDATA)", task)


    def create_direct_patched_iso(self) -> None:
        """Create ISO by patching modified files directly into original ZZDATA.

        This bypasses NFS.Packer entirely and preserves the original ZDIR/ZZDATA layout.
        """
        def task():
            if not self.iso_path or not self.iso_zdir_entry or not self.iso_zzdata_entry:
                raise RuntimeError("Open an ISO first.")

            ws = self.require_workspace()
            archives = ws / "iso_archives"
            original_zdir = archives / "ZDIR.BIN"
            original_zzdata = archives / "ZZDATA.BIN"
            extracted = ws / "zzdata_extracted"

            if not original_zdir.exists() or not original_zzdata.exists():
                raise RuntimeError("Missing extracted original ZDIR.BIN/ZZDATA.BIN. Run Extract ISO archives first.")
            if not extracted.exists():
                raise RuntimeError("Missing zzdata_extracted. Run Unpack ZZDATA first.")

            build = ws / "build" / "DIRECT"
            build.mkdir(parents=True, exist_ok=True)
            patched_zzdata = build / "ZZDATA.BIN"
            patched_zdir = build / "ZDIR.BIN"

            self.log("Direct patch mode: preserving original ZDIR and original ZZDATA layout.")
            self.log("IMPORTANT: 5A Direct ISO ignores build/PACKED and the Pack ZZDATA button entirely.")
            self.log("It only patches changed same-size files found inside the active zzdata_extracted tree, using .bak backups.")
            applied = build_direct_patched_zzdata(
                original_zzdata, extracted, patched_zzdata, self.log, original_zdir=original_zdir
            )
            shutil.copyfile(original_zdir, patched_zdir)

            # GLOBALB.BUN and GLOBALB.LZC serve different confirmed roles.
            # Traffic/frontend patches intentionally modify BUN without redirecting LZC references.

            archive_hash_prefix = sha256_file(patched_zzdata)[:8]
            clean_stem = _stable_fast_iso_stem(self.iso_path.stem)
            out_iso = self.iso_path.with_name(
                clean_stem + f"_DIRECT_MOD_{archive_hash_prefix}.iso"
            )
            self.log(f"Output ISO name includes rebuilt ZZDATA hash prefix: {archive_hash_prefix}")
            replacements = [(self.iso_zdir_entry, patched_zdir), (self.iso_zzdata_entry, patched_zzdata)]

            slus_path = ws / "iso_archives" / "SLUS_203.62"
            if slus_path.exists():
                try:
                    reader = IsoReader(self.iso_path)
                    slus_entry = reader.find_entry(["SLUS_203.62"])
                    reader.close()
                    replacements.append((slus_entry, slus_path))
                    self.log("Including SLUS_203.62 in direct ISO patch replacements.")
                except Exception as exc:
                    self.log(f"Could not include SLUS_203.62 in direct ISO patch: {exc}")

            patch_iso_in_place_copy(self.iso_path, out_iso, replacements, self.log)
            verify_root = build / "VERIFY_FROM_FINAL_ISO"
            if verify_root.exists():
                shutil.rmtree(verify_root)
            archive_line = verify_zzdata_archive_in_iso(
                out_iso,
                self.iso_zzdata_entry,
                patched_zzdata,
                verify_root / "ZZDATA.BIN",
                self.log,
            )
            verification_lines = [archive_line]
            verification_lines.extend(verify_direct_candidates_in_iso(
                out_iso, self.iso_zzdata_entry, applied, self.log
            ))

            unique_applied_count = len({str(cand.relative_path).lower() for cand, _offset in applied})
            report_path = build / "DIRECT_PATCH_REPORT.txt"
            report_text = [
                "NFS HP2 PS2 Direct Patch Report",
                f"Source ISO: {self.iso_path}",
                f"Output ISO: {out_iso}",
                f"Active workspace: {ws}",
                f"Applied workspace files: {unique_applied_count}",
                f"Patched archive slots: {len(applied)}",
                "",
                *verification_lines,
                "",
                "The PASS lines above verify both the complete ZZDATA archive and each replacement inside the final ISO itself.",
                "VERIFY_FROM_FINAL_ISO/ZZDATA.BIN was extracted from the completed ISO into a clean folder.",
            ]
            report_path.write_text("\n".join(report_text) + "\n", encoding="utf-8")

            self.log(f"Direct patched ISO created: {out_iso}")
            self.log(f"Applied workspace files: {unique_applied_count}")
            self.log(f"Patched archive slots: {len(applied)}")
            for cand, offset in applied:
                self.log(f"  {cand.relative_path} -> ZZDATA offset 0x{offset:X}")
            self.log(f"Direct patch report: {report_path}")
            self.log("Open the exact _DIRECT_MOD_<hash>.iso path shown above in PCSX2.")
            self.after(0, lambda: messagebox.showinfo(
                "Direct ISO verified",
                f"Created and verified:\n{out_iso}\n\n"
                f"Applied workspace files: {unique_applied_count}\n"
                f"Patched archive slots: {len(applied)}\n"
                "The completed ISO's entire ZZDATA archive was extracted back out and hash-verified.\n"
                f"Report:\n{report_path}"
            ))

        self.run_bg("Create direct patched ISO", task)


    def create_patched_iso(self) -> None:
        def task():
            if not self.iso_path or not self.iso_zdir_entry or not self.iso_zzdata_entry:
                raise RuntimeError("Open an ISO first.")
            ws = self.require_workspace()
            packed = ws / "build" / "PACKED"
            zdir = packed / "ZDIR.BIN"
            zzdata = packed / "ZZDATA.BIN"
            if not zdir.exists() or not zzdata.exists():
                raise RuntimeError("Missing packed ZDIR.BIN/ZZDATA.BIN. Run Pack ZZDATA first.")

            out_iso = self.iso_path.with_name(self.iso_path.stem + "_MOD.iso")
            replacements = [(self.iso_zdir_entry, zdir), (self.iso_zzdata_entry, zzdata)]
            slus_path = ws / "iso_archives" / "SLUS_203.62"
            if slus_path.exists():
                try:
                    reader = IsoReader(self.iso_path)
                    slus_entry = reader.find_entry(["SLUS_203.62"])
                    reader.close()
                    replacements.append((slus_entry, slus_path))
                    self.log("Including SLUS_203.62 executable in ISO patch replacements.")
                except Exception as exc:
                    self.log(f"Could not include SLUS_203.62 in ISO patch: {exc}")
            patch_iso_in_place_copy(
                self.iso_path,
                out_iso,
                replacements,
                self.log,
            )
            self.log(f"Patched ISO created: {out_iso}")
            self.log("Open this ISO directly in PCSX2 with System -> Start File.")
        self.run_bg("Create patched ISO", task)

    def open_cdvdgen(self) -> None:
        path = self.settings.get("cdvdgen")
        if not path or not Path(path).exists():
            self.select_tool("cdvdgen", "Select CD/DVD-ROM Generator executable")
            path = self.settings.get("cdvdgen")
        if path and Path(path).exists():
            subprocess.Popen([path], shell=False)

    def open_create_patch_dialog(self) -> None:
        """Create a portable .hp2patch from modified workspace files."""
        try:
            if not self.workspace:
                raise RuntimeError("Open an ISO or workspace first.")
            extracted = self.find_extracted_root()
            if extracted is None:
                raise RuntimeError(
                    "No extracted ZZDATA workspace was found. Open the existing workspace or run Unpack ZZDATA first."
                )
            dialog = CreatePatchDialog(
                self,
                extracted_root=extracted,
                workspace=self.workspace,
                suite_version=APP_NAME,
                log=self.log,
                run_background=self.run_bg,
                post_ui=self.post_ui,
                default_author=str(self.settings.get("patch_author", "")),
            )
            dialog.focus_set()
        except Exception as exc:
            messagebox.showerror("Create a Patch", str(exc))

    def open_import_patch_dialog(self) -> None:
        """Inspect and selectively import a portable .hp2patch."""
        try:
            if not self.workspace:
                raise RuntimeError("Open an ISO or workspace first.")
            extracted = self.find_extracted_root()
            if extracted is None:
                raise RuntimeError(
                    "No extracted ZZDATA workspace was found. Open the existing workspace or run Unpack ZZDATA first."
                )
            patch_file = filedialog.askopenfilename(
                parent=self,
                title="Import NFS HP2 patch",
                filetypes=[("NFS HP2 Mod Suite patch", "*.hp2patch"), ("All files", "*.*")],
            )
            if not patch_file:
                return
            dialog = ImportPatchDialog(
                self,
                patch_path=Path(patch_file),
                extracted_root=extracted,
                workspace=self.workspace,
                log=self.log,
                run_background=self.run_bg,
                post_ui=self.post_ui,
                refresh_workspace=self.refresh_supported_files,
                create_fast_iso=self.create_iso,
            )
            dialog.focus_set()
        except Exception as exc:
            messagebox.showerror("Import a Patch", str(exc))

    def _before_traffic_write(self, workspace: Path) -> None:
        if workspace != self.workspace or self.saving_iso:
            raise RuntimeError("The workspace changed or the ISO is being saved. Reopen Game Patches.")
        editor = self.globalb_editor
        if editor.pair_saving:
            raise RuntimeError("Wait for Save / Sync to finish before patching.")
        if editor.file_path and editor._is_active_workspace_source(editor.file_path):
            if editor.dirty or editor.fields_dirty:
                raise RuntimeError("Save your car edits with Save / Sync BUN + LZC before patching.")
        if self.car_geometry.modified_wheel_records:
            raise RuntimeError("Save or discard pending wheel edits before patching.")

    def _after_traffic_write(self) -> None:
        self.refresh_supported_files()
        editor = self.globalb_editor
        if editor.file_path and editor._is_active_workspace_source(editor.file_path):
            editor.refresh_saved_pair()
        wheels = self.car_geometry
        if wheels.globalb_path and not wheels.modified_wheel_records:
            wheels.loaded_globalb_path = None
            wheels.load_selected_wheel_record(show_errors=False)
        self.hint.set("Workspace updated. Stop PCSX2 and press Save ISO to update the game copy.")

    def open_traffic_unlocker(self, initial_tab: str = "patch") -> None:
        try:
            if self.direct and initial_tab != "cheats":
                self.direct.stage_named("GLOBALB.BUN", "GLOBALB.LZC")
                if self.direct.slus:
                    self.direct.stage(SLUS)
            dialog = TrafficUnlockerDialog(
                self,
                get_workspace=lambda: self.workspace,
                log=self.log,
                on_applied=self._after_traffic_write,
                before_write=self._before_traffic_write,
                initial_tab=initial_tab,
            )
            dialog.focus_set()
        except Exception as exc:
            messagebox.showerror("Traffic / Unlock Patcher", str(exc))


    def show_mod_suite_guide(self) -> None:
        show_user_guide_dialog(
            self,
            app_name=APP_NAME,
            guide_path=RESOURCE_ROOT / "docs" / "user-guide" / "USER_GUIDE.md",
        )

    def show_about(self) -> None:
        show_about_dialog(self, app_name=APP_NAME, version=APP_VERSION)

    def show_workflow_notes(self) -> None:
        messagebox.showinfo(
            "Workflow notes",
            "Open ISO → open a file on the left → save in the editor → stop PCSX2 → Save ISO.\n\n"
            "Use Review edits for saved differences. The working ISO is separate. Save ISO As selects another target. "
            "To resume, open the original ISO. Optional extraction is under Tools in legacy mode.\n\n"
            "Track extraction is read-only: open a TRACKB##.LZC/BUN in Supported Files, select the Track extractor tab, "
            "and create an organized folder named from the embedded track identity."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--iso", help="Open an ISO at startup")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    parser.add_argument("--release-self-check", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.release_self_check:
        ensure_user_directories()
        checks = {
            "version": APP_VERSION,
            "patch_registry": HAS_SLUS_CATALOG and (RESOURCE_ROOT / "scripts" / "data" / "slus_game_patches_ntscu.json").is_file(),
            "user_guide": (RESOURCE_ROOT / "docs" / "user-guide" / "USER_GUIDE.md").is_file(),
            "settings_parent_writable": os.access(SETTINGS_FILE.parent, os.W_OK),
        }
        try:
            import py7zr  # type: ignore
        except Exception:
            checks["py7zr"] = False
        else:
            checks["py7zr"] = True
        print(json.dumps(checks, sort_keys=True))
        return 0 if all(value for key, value in checks.items() if key != "version" and (key != "patch_registry" or HAS_SLUS_CATALOG)) else 3

    if tk is None:
        print("Tkinter is not available in this Python installation.", file=sys.stderr)
        return 2

    app = WorkbenchApp()
    if args.iso:
        app.open_iso(Path(args.iso))

    # Private release-engineering hooks used by packaged smoke tests. They are
    # intentionally environment-only so normal launches are unaffected.
    if os.environ.get("NFSHP2_SMOKE_TEST_SAVE_SETTINGS") == "1":
        app.settings["release_smoke_test_version"] = APP_VERSION
        app.save_settings()
    if os.environ.get("NFSHP2_SMOKE_TEST_OPEN_PATCHES") == "1":
        app.after(200, app.open_traffic_unlocker)

    smoke_exit_ms = os.environ.get("NFSHP2_SMOKE_TEST_EXIT_MS", "").strip()
    if smoke_exit_ms:
        try:
            app.after(max(1, int(smoke_exit_ms)), app.destroy)
        except ValueError:
            app.log("Ignored invalid NFSHP2_SMOKE_TEST_EXIT_MS value.")

    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
