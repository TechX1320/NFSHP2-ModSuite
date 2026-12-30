#!/usr/bin/env python3
"""Synchronized GLOBALB.BUN / GLOBALB.LZC save support.

HP2 PS2 can read different parts of the GLOBALB database through both files.
The editor therefore treats the uncompressed GLOBALB payload as one source of
truth and writes the raw BUN plus a verified EA COMP LZC from the same bytes.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class GlobalBPairPaths:
    bun: Path
    lzc: Path


@dataclass(frozen=True)
class GlobalBPairSaveReport:
    paths: GlobalBPairPaths
    payload_sha256: str
    bun_sha256: str
    lzc_file_sha256: str
    lzc_unpacked_sha256: str
    bun_size: int
    lzc_size: int
    created_bun_backup: bool
    created_lzc_backup: bool

    @property
    def synchronized(self) -> bool:
        return self.payload_sha256 == self.bun_sha256 == self.lzc_unpacked_sha256


def resolve_globalb_pair_paths(opened_path: Path) -> GlobalBPairPaths:
    """Resolve the BUN/LZC companions for an opened GLOBALB path.

    In a normal workspace these are exactly GLOBALB.BUN and GLOBALB.LZC. For
    externally named test copies such as GLOBALB(6).LZC, the same stem is used
    first so the editor does not overwrite an unrelated canonical file.
    """
    path = Path(opened_path)
    suffix = path.suffix.upper()
    if suffix not in {".BUN", ".LZC"}:
        raise ValueError(f"Expected a .BUN or .LZC path, got: {path}")

    same_stem_bun = path.with_suffix(".BUN")
    same_stem_lzc = path.with_suffix(".LZC")
    canonical_bun = path.parent / "GLOBALB.BUN"
    canonical_lzc = path.parent / "GLOBALB.LZC"

    # Canonical workspace files should always remain paired with one another.
    if path.stem.upper() == "GLOBALB":
        return GlobalBPairPaths(canonical_bun, canonical_lzc)

    # For renamed external/test copies, prefer an existing same-stem pair.
    if same_stem_bun.exists() or same_stem_lzc.exists():
        return GlobalBPairPaths(same_stem_bun, same_stem_lzc)

    # Fall back to canonical companions when they already exist beside the file.
    if canonical_bun.exists() or canonical_lzc.exists():
        return GlobalBPairPaths(canonical_bun, canonical_lzc)

    return GlobalBPairPaths(same_stem_bun, same_stem_lzc)


def compare_globalb_pair(paths: GlobalBPairPaths) -> Tuple[bool, Optional[str], Optional[str]]:
    """Return synchronization status and the two uncompressed hashes."""
    if not paths.bun.exists() or not paths.lzc.exists():
        return False, None, None
    bun = paths.bun.read_bytes()
    unpacked = decompress_lzc_bytes(paths.lzc.read_bytes())
    bun_hash = sha256_bytes(bun)
    unpacked_hash = sha256_bytes(unpacked)
    return bun == unpacked, bun_hash, unpacked_hash


def pair_revision(opened_path: Path) -> tuple[Optional[str], Optional[str]]:
    """Fingerprints of BOTH on-disk files, independent of editor buffers and backups."""
    paths = resolve_globalb_pair_paths(opened_path)
    return tuple(sha256_bytes(p.read_bytes()) if p.is_file() else None
                 for p in (paths.bun, paths.lzc))


def check_pair_revision(path: Path, expected) -> None:
    if expected is not None and pair_revision(path) != expected:
        raise RuntimeError(
            "Another tool changed the saved bundle. No edits were written. "
            "Keep a note of any pending values, reopen the file and reapply them."
        )


def save_synchronized_globalb_pair(
    payload: bytes,
    opened_path: Path,
    *,
    preserve_template_size: bool = True,
    max_chain: int = 256,
    expected_revision: Optional[tuple[Optional[str], Optional[str]]] = None,
) -> GlobalBPairSaveReport:
    """Write BUN and LZC from one payload, with backups and full verification.

    The LZC is completely built and verified before either live file is
    replaced. If the second replacement fails, the original pair is restored.
    """
    paths = resolve_globalb_pair_paths(opened_path)
    paths.bun.parent.mkdir(parents=True, exist_ok=True)
    paths.lzc.parent.mkdir(parents=True, exist_ok=True)

    if not paths.lzc.exists():
        raise FileNotFoundError(
            f"The companion LZC template is required but was not found:\n{paths.lzc}"
        )

    check_pair_revision(opened_path, expected_revision)
    original_lzc = paths.lzc.read_bytes()
    original_bun = paths.bun.read_bytes() if paths.bun.exists() else None

    rebuilt_lzc = build_lzc_bytes(
        payload,
        template=original_lzc,
        preserve_template_size=preserve_template_size,
        max_chain=max_chain,
    )
    rebuilt_unpacked = decompress_lzc_bytes(rebuilt_lzc)
    if rebuilt_unpacked != payload:
        raise RuntimeError("Rebuilt GLOBALB.LZC failed byte-for-byte payload verification.")

    bun_backup = paths.bun.with_suffix(paths.bun.suffix + ".bak")
    lzc_backup = paths.lzc.with_suffix(paths.lzc.suffix + ".bak")
    created_bun_backup = False
    created_lzc_backup = False
    if paths.bun.exists() and not bun_backup.exists():
        shutil.copyfile(paths.bun, bun_backup)
        created_bun_backup = True
    if not lzc_backup.exists():
        shutil.copyfile(paths.lzc, lzc_backup)
        created_lzc_backup = True

    # Build temporary files in the destination directory so os.replace remains
    # atomic for each individual file.
    temp_bun: Optional[Path] = None
    temp_lzc: Optional[Path] = None
    started_replace = False
    try:
        with tempfile.NamedTemporaryFile(
            prefix="GLOBALB_", suffix=".BUN.tmp", dir=paths.bun.parent, delete=False
        ) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            temp_bun = Path(handle.name)
        with tempfile.NamedTemporaryFile(
            prefix="GLOBALB_", suffix=".LZC.tmp", dir=paths.lzc.parent, delete=False
        ) as handle:
            handle.write(rebuilt_lzc)
            handle.flush()
            os.fsync(handle.fileno())
            temp_lzc = Path(handle.name)

        # LZC first, then BUN. Roll back both if either replacement fails.
        check_pair_revision(opened_path, expected_revision)
        os.replace(temp_lzc, paths.lzc)
        started_replace = True
        temp_lzc = None
        os.replace(temp_bun, paths.bun)
        temp_bun = None
    except Exception:
        if not started_replace:
            raise  # Never roll an external writer back to our stale snapshot.
        # Best-effort rollback to the exact pre-save state.
        try:
            paths.lzc.write_bytes(original_lzc)
        except Exception:
            pass
        try:
            if original_bun is None:
                if paths.bun.exists():
                    paths.bun.unlink()
            else:
                paths.bun.write_bytes(original_bun)
        except Exception:
            pass
        raise
    finally:
        for temp_path in (temp_bun, temp_lzc):
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    saved_bun = paths.bun.read_bytes()
    saved_lzc = paths.lzc.read_bytes()
    saved_unpacked = decompress_lzc_bytes(saved_lzc)
    if saved_bun != payload or saved_unpacked != payload or saved_bun != saved_unpacked:
        # Restore the prior pair if post-write verification fails.
        paths.lzc.write_bytes(original_lzc)
        if original_bun is None:
            paths.bun.unlink(missing_ok=True)
        else:
            paths.bun.write_bytes(original_bun)
        raise RuntimeError("GLOBALB pair post-write verification failed; original files were restored.")

    payload_hash = sha256_bytes(payload)
    report = GlobalBPairSaveReport(
        paths=paths,
        payload_sha256=payload_hash,
        bun_sha256=sha256_bytes(saved_bun),
        lzc_file_sha256=sha256_bytes(saved_lzc),
        lzc_unpacked_sha256=sha256_bytes(saved_unpacked),
        bun_size=len(saved_bun),
        lzc_size=len(saved_lzc),
        created_bun_backup=created_bun_backup,
        created_lzc_backup=created_lzc_backup,
    )
    if not report.synchronized:
        raise RuntimeError("GLOBALB pair hashes did not synchronize after save.")
    return report
