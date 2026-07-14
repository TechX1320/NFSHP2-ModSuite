#!/usr/bin/env python3
"""Transactional GEOMETRY.BIN / GEOMETRY.LZC pair handling.

The PS2 game keeps both the compressed LZC and its decoded BIN in ZZDATA.
Whenever either copy is edited, both must describe the exact same decoded
bytes.  This module centralizes pair verification and atomic save/rollback so
individual UI tools cannot accidentally update only one side.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class GeometryPairStatus:
    lzc_path: Path
    bin_path: Path
    lzc_exists: bool
    bin_exists: bool
    lzc_size: Optional[int]
    bin_size: Optional[int]
    decoded_size: Optional[int]
    lzc_sha256: Optional[str]
    bin_sha256: Optional[str]
    decoded_sha256: Optional[str]
    synchronized: bool
    detail: str


@dataclass(frozen=True)
class GeometryPairSaveResult:
    lzc_path: Path
    bin_path: Path
    lzc_size: int
    bin_size: int
    decoded_sha256: str
    lzc_sha256: str
    bin_sha256: str
    lzc_backup: Optional[Path]
    bin_backup: Optional[Path]
    created_lzc: bool
    created_bin: bool


def _target_paths(lzc_path: Optional[Path], bin_path: Optional[Path]) -> tuple[Path, Path]:
    if lzc_path is None and bin_path is None:
        raise ValueError("At least one GEOMETRY source path is required.")
    folder = (lzc_path or bin_path).parent  # type: ignore[union-attr]
    return lzc_path or (folder / "GEOMETRY.LZC"), bin_path or (folder / "GEOMETRY.BIN")


def inspect_geometry_pair(
    lzc_path: Optional[Path],
    bin_path: Optional[Path],
) -> GeometryPairStatus:
    lzc_target, bin_target = _target_paths(lzc_path, bin_path)
    lzc_exists = lzc_target.is_file()
    bin_exists = bin_target.is_file()
    lzc_raw: Optional[bytes] = None
    bin_raw: Optional[bytes] = None
    decoded: Optional[bytes] = None
    detail: str

    if lzc_exists:
        lzc_raw = lzc_target.read_bytes()
        try:
            decoded = decompress_lzc_bytes(lzc_raw)
        except Exception as exc:
            return GeometryPairStatus(
                lzc_target, bin_target, True, bin_exists, len(lzc_raw),
                bin_target.stat().st_size if bin_exists else None, None,
                sha256_bytes(lzc_raw), None, None, False,
                f"GEOMETRY.LZC could not be decompressed: {exc}",
            )
    if bin_exists:
        bin_raw = bin_target.read_bytes()

    if lzc_exists and bin_exists:
        synchronized = decoded == bin_raw
        detail = (
            "GEOMETRY.BIN matches the decoded GEOMETRY.LZC byte-for-byte."
            if synchronized
            else "GEOMETRY.BIN does not match the decoded GEOMETRY.LZC."
        )
    elif lzc_exists:
        synchronized = False
        detail = "GEOMETRY.BIN is missing; saving will create the decoded companion file."
    elif bin_exists:
        synchronized = False
        detail = "GEOMETRY.LZC is missing; saving will create a compressed companion file."
    else:
        synchronized = False
        detail = "Neither GEOMETRY.LZC nor GEOMETRY.BIN exists."

    return GeometryPairStatus(
        lzc_target,
        bin_target,
        lzc_exists,
        bin_exists,
        len(lzc_raw) if lzc_raw is not None else None,
        len(bin_raw) if bin_raw is not None else None,
        len(decoded) if decoded is not None else None,
        sha256_bytes(lzc_raw) if lzc_raw is not None else None,
        sha256_bytes(bin_raw) if bin_raw is not None else None,
        sha256_bytes(decoded) if decoded is not None else None,
        synchronized,
        detail,
    )


def _backup_once(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    return backup


def _write_temp(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
    return Path(name)


def save_geometry_pair(
    *,
    decoded_data: bytes,
    lzc_path: Optional[Path],
    bin_path: Optional[Path],
    template_lzc: Optional[bytes] = None,
    preserve_lzc_size: bool = True,
) -> GeometryPairSaveResult:
    """Write both geometry files transactionally and verify the final pair.

    GEOMETRY.LZC is built from ``decoded_data`` and treated as the compressed
    authoritative source.  GEOMETRY.BIN is always regenerated from the exact
    verified decoded bytes.  On any failure, both paths are restored to their
    pre-save state.
    """
    lzc_target, bin_target = _target_paths(lzc_path, bin_path)
    old_lzc = lzc_target.read_bytes() if lzc_target.exists() else None
    old_bin = bin_target.read_bytes() if bin_target.exists() else None
    created_lzc = old_lzc is None
    created_bin = old_bin is None

    template = template_lzc if template_lzc is not None else old_lzc
    if template is not None:
        rebuilt_lzc = build_lzc_bytes(
            decoded_data,
            template=template,
            preserve_template_size=preserve_lzc_size,
        )
        if preserve_lzc_size and len(rebuilt_lzc) != len(template):
            raise ValueError(
                f"Recompressed GEOMETRY.LZC is {len(rebuilt_lzc):,} bytes; "
                f"the original archive slot is {len(template):,} bytes."
            )
    else:
        rebuilt_lzc = build_lzc_bytes(decoded_data, preserve_template_size=False)

    verified_decoded = decompress_lzc_bytes(rebuilt_lzc)
    if verified_decoded != decoded_data:
        raise RuntimeError("Rebuilt GEOMETRY.LZC did not decompress to the requested geometry bytes.")

    lzc_backup = _backup_once(lzc_target)
    bin_backup = _backup_once(bin_target)
    temp_lzc: Optional[Path] = None
    temp_bin: Optional[Path] = None

    try:
        temp_lzc = _write_temp(lzc_target, rebuilt_lzc)
        temp_bin = _write_temp(bin_target, verified_decoded)
        os.replace(temp_lzc, lzc_target)
        os.replace(temp_bin, bin_target)
        final_lzc = lzc_target.read_bytes()
        final_bin = bin_target.read_bytes()
        final_decoded = decompress_lzc_bytes(final_lzc)
        if final_decoded != final_bin:
            raise RuntimeError("Saved GEOMETRY.BIN does not match decompressed GEOMETRY.LZC.")
        if final_bin != decoded_data:
            raise RuntimeError("Saved GEOMETRY pair does not match the staged working geometry.")
    except Exception:
        for path, old in ((lzc_target, old_lzc), (bin_target, old_bin)):
            try:
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(old)
            except Exception:
                pass
        raise
    finally:
        if temp_lzc is not None:
            temp_lzc.unlink(missing_ok=True)
        if temp_bin is not None:
            temp_bin.unlink(missing_ok=True)

    return GeometryPairSaveResult(
        lzc_path=lzc_target,
        bin_path=bin_target,
        lzc_size=len(final_lzc),
        bin_size=len(final_bin),
        decoded_sha256=sha256_bytes(final_decoded),
        lzc_sha256=sha256_bytes(final_lzc),
        bin_sha256=sha256_bytes(final_bin),
        lzc_backup=lzc_backup,
        bin_backup=bin_backup,
        created_lzc=created_lzc,
        created_bin=created_bin,
    )
