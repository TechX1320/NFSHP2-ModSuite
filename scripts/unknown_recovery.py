#!/usr/bin/env python3
"""Recover verified HP2 PS2 archive entries left hash-named by NFS.Unpacker.

The operation changes only the extracted workspace. Verified hash-named entries are
moved to their real game paths and a same-byte ``.bak`` is retained beside each
recovered file. The backup lets the suite locate the original bytes inside ZZDATA
for same-size Fast Test ISO replacement while keeping legacy repacks free of duplicate
hash-named entries.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from ea_comp_lzc import decompress_lzc_bytes
from known_archive_files import KNOWN_ARCHIVE_FILES, KnownArchiveFile

# Compatibility name retained for existing callers/tests.
KnownUnknownFile = KnownArchiveFile
KNOWN_UNKNOWN_FILES = KNOWN_ARCHIVE_FILES


@dataclass
class RecoveryResult:
    archive_name: str
    destination: str
    status: str
    detail: str
    source_path: str = ""
    destination_path: str = ""
    sha256: str = ""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _candidate_files(root: Path, archive_name: str) -> Iterable[Path]:
    wanted = archive_name.upper()
    for path in root.rglob("*"):
        if not path.is_file() or path.name.upper() != wanted:
            continue
        if path.name.upper().endswith(".BAK"):
            continue
        yield path


def _validate_known_file(path: Path, spec: KnownArchiveFile) -> tuple[bool, str, str]:
    data = path.read_bytes()
    digest = _sha256_bytes(data)
    if len(data) != spec.expected_size:
        return False, f"size {len(data):,} does not match expected {spec.expected_size:,}", digest
    if digest != spec.expected_sha256:
        return False, f"SHA-256 {digest} does not match the verified NTSC-U file", digest
    return True, "validated", digest


def _ensure_original_backup(destination: Path) -> Path:
    backup = destination.with_suffix(destination.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(destination, backup)
    return backup




def resolve_archive_content_root(extracted_root: Path) -> Path:
    """Return the directory that corresponds to the archive's ``ZZDATA`` root.

    Ekey's HP2 extractor commonly creates ``zzdata_extracted/ZZDATA`` while
    placing ``__Unknown`` beside it.  Older fixtures and some manual extractions
    are flat and place ``CARS`` directly under ``zzdata_extracted``.  Recovery
    destinations must follow the real archive tree instead of assuming the
    outer extraction directory is itself ZZDATA.
    """
    root = Path(extracted_root)
    if root.name.upper() == "ZZDATA":
        return root

    nested = root / "ZZDATA"
    if nested.is_dir():
        return nested

    # Case-insensitive fallback for filesystems/extractions that changed case.
    try:
        children = [child for child in root.iterdir() if child.is_dir()]
    except OSError:
        children = []
    for child in children:
        if child.name.upper() == "ZZDATA":
            return child

    # A direct ZZDATA folder can also be passed by older/manual workflows. Keep
    # that layout only when recognizable archive folders already exist at the
    # supplied root. Otherwise an outer extraction workspace (normally named
    # zzdata_extracted and containing __Unknown) must target/create ZZDATA.
    direct_archive_dirs = {
        "CARS", "TRACKS", "FRONTEND", "INGAME", "GLOBAL", "LANGUAGES",
        "MOVIES", "SOUND", "SOUNDS", "SPEECH", "TEXTURES",
    }
    child_names = {child.name.upper() for child in children}
    if child_names & direct_archive_dirs:
        return root
    if root.name.lower() == "zzdata_extracted" or "__UNKNOWN" in child_names:
        return nested
    return root


def recover_known_unknown_files(
    extracted_root: Path,
    log: Optional[Callable[[str], None]] = None,
    *,
    move_files: bool = True,
) -> List[RecoveryResult]:
    """Recover recognized hash-named files into their verified workspace paths.

    Production extraction uses ``move_files=True`` so the hash path cannot be packed
    as a second archive entry. ``move_files=False`` exists only for research/tests and
    is reported explicitly as retaining the original source.
    """
    root = Path(extracted_root)
    if not root.exists():
        raise FileNotFoundError(f"Extracted ZZDATA root does not exist: {root}")
    emit = log or (lambda _message: None)
    archive_root = resolve_archive_content_root(root)
    if archive_root != root:
        emit(f"Known-file recovery archive root: {archive_root}")
    results: List[RecoveryResult] = []

    for spec in KNOWN_UNKNOWN_FILES:
        matches = list(_candidate_files(root, spec.archive_name))
        matches.sort(key=lambda p: ("__UNKNOWN" not in {part.upper() for part in p.parts}, len(p.parts), str(p)))
        destination = archive_root / Path(spec.destination)
        try:
            display_destination = destination.relative_to(root).as_posix()
        except ValueError:
            display_destination = str(destination)

        if destination.exists():
            ok, detail, digest = _validate_known_file(destination, spec)
            if not ok:
                results.append(RecoveryResult(
                    spec.archive_name,
                    display_destination,
                    "conflict",
                    f"destination exists but is not the verified file: {detail}",
                    destination_path=str(destination),
                    sha256=digest,
                ))
                emit(f"WARNING: Known-file recovery conflict at {destination}: {detail}")
                continue

            _ensure_original_backup(destination)
            removed_duplicates = 0
            rejected_duplicates: List[str] = []
            if move_files:
                for duplicate in matches:
                    duplicate_ok, duplicate_detail, _ = _validate_known_file(duplicate, spec)
                    if duplicate_ok:
                        duplicate.unlink()
                        removed_duplicates += 1
                    else:
                        rejected_duplicates.append(f"{duplicate}: {duplicate_detail}")

            status = "already_recovered"
            detail_text = "destination already contains the verified file"
            if removed_duplicates:
                status = "duplicate_removed"
                detail_text += f"; removed {removed_duplicates} identical hash-named duplicate(s)"
            if rejected_duplicates:
                detail_text += "; left non-matching hash-named file(s) untouched"
            results.append(RecoveryResult(
                spec.archive_name,
                display_destination,
                status,
                detail_text,
                source_path="; ".join(str(item) for item in matches),
                destination_path=str(destination),
                sha256=digest,
            ))
            emit(f"Known-file recovery: {detail_text}: {display_destination}")
            continue

        if not matches:
            results.append(RecoveryResult(
                spec.archive_name,
                display_destination,
                "not_found",
                "hash-named source was not present in this extraction",
            ))
            emit(f"Known-file recovery: {spec.archive_name} was not found")
            continue

        source = matches[0]
        ok, detail, digest = _validate_known_file(source, spec)
        if not ok:
            results.append(RecoveryResult(
                spec.archive_name,
                display_destination,
                "rejected",
                detail,
                source_path=str(source),
                sha256=digest,
            ))
            emit(f"WARNING: Rejected {source}: {detail}")
            continue

        destination.parent.mkdir(parents=True, exist_ok=True)
        if move_files:
            shutil.move(str(source), str(destination))
            action = "moved"
            duplicate_note = "hash-named source removed to prevent duplicate repack entries"
        else:
            shutil.copy2(source, destination)
            action = "copied"
            duplicate_note = "research copy mode retained the hash-named source"
        _ensure_original_backup(destination)

        # Remove any additional identical duplicates in production mode. A differing
        # file with the same hash-name is never deleted silently.
        removed_extra = 0
        if move_files:
            for duplicate in matches[1:]:
                duplicate_ok, _, _ = _validate_known_file(duplicate, spec)
                if duplicate_ok:
                    duplicate.unlink()
                    removed_extra += 1

        results.append(RecoveryResult(
            spec.archive_name,
            display_destination,
            "recovered",
            f"{action} verified {spec.role}; created same-byte .bak; {duplicate_note}"
            + (f"; removed {removed_extra} extra duplicate(s)" if removed_extra else ""),
            source_path=str(source),
            destination_path=str(destination),
            sha256=digest,
        ))
        emit(f"Recovered {spec.archive_name} -> {display_destination} ({action}; SHA-256 verified)")

    bin_path = archive_root / "CARS" / "DIABLO" / "GEOMETRY.BIN"
    lzc_path = archive_root / "CARS" / "DIABLO" / "GEOMETRY.LZC"
    pair_status = "not_available"
    pair_detail = "Both Diablo files were not available after recovery."
    if bin_path.exists() and lzc_path.exists():
        try:
            decoded = decompress_lzc_bytes(lzc_path.read_bytes())
            if decoded != bin_path.read_bytes():
                pair_status = "mismatch"
                pair_detail = "GEOMETRY.LZC does not decompress byte-for-byte to GEOMETRY.BIN."
                emit(f"WARNING: {pair_detail}")
            else:
                pair_status = "verified"
                pair_detail = "GEOMETRY.LZC decompresses byte-for-byte to GEOMETRY.BIN."
                emit("Verified recovered Diablo GEOMETRY.LZC/BIN pair byte-for-byte")
        except Exception as exc:
            pair_status = "error"
            pair_detail = f"Pair verification failed: {exc}"
            emit(f"WARNING: {pair_detail}")

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "extracted_root": str(root.resolve()),
        "archive_content_root": str(archive_root.resolve()),
        "move_files": move_files,
        "results": [asdict(item) for item in results],
        "diablo_pair_status": pair_status,
        "diablo_pair_detail": pair_detail,
    }
    (root / "KNOWN_FILE_RECOVERY_REPORT.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return results


def recovery_summary(results: Iterable[RecoveryResult]) -> str:
    items = list(results)
    recovered = sum(item.status == "recovered" for item in items)
    present = sum(item.status in {"already_recovered", "duplicate_removed"} for item in items)
    errors = sum(item.status in {"rejected", "conflict"} for item in items)
    missing = sum(item.status == "not_found" for item in items)
    return f"Recovered {recovered}, already present {present}, missing {missing}, errors {errors}"
