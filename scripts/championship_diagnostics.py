#!/usr/bin/env python3
"""Championship FRONTB save/build diagnostics.

The structured editor writes both FRONTB.LZC and FRONTB.BUN. This module proves
three separate states instead of conflating them:

* workspace pair synchronization (BUN == decompress(LZC));
* clean-baseline differences for both siblings;
* actual Fast Test ISO bytes at every manifest-recorded archive slot.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from championship_race_editor import FrontbPair
from ea_comp_lzc import decompress_lzc_bytes


LEGACY_SUFFIXES = (".championship_editor.bak", ".championship_event.bak")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _backup(path: Path) -> Optional[Path]:
    standard = path.with_suffix(path.suffix + ".bak")
    if standard.is_file():
        return standard
    for suffix in LEGACY_SUFFIXES:
        candidate = Path(str(path) + suffix)
        if candidate.is_file():
            return candidate
    return None


def _workspace_from_extracted_root(extracted_root: Path) -> Optional[Path]:
    root = extracted_root.resolve()
    if root.name.lower() == "zzdata_extracted":
        return root.parent
    for parent in (root, *root.parents):
        if (parent / "build" / "FAST_TEST").exists() or (parent / "iso_archives").exists():
            return parent
    return None


def _manifest_key(path: Path, extracted_root: Path) -> Optional[str]:
    try:
        return path.resolve().relative_to(extracted_root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class ChampionshipFastTestStatus:
    state: str
    summary: str
    details: tuple[str, ...] = ()
    bun_sha256: str = ""
    lzc_sha256: str = ""
    bun_baseline_sha256: str = ""
    lzc_baseline_sha256: str = ""
    manifest_path: Optional[Path] = None
    output_iso: Optional[Path] = None
    verified_files: int = 0
    verified_slots: int = 0

    @property
    def is_current(self) -> bool:
        return self.state == "current"


def inspect_championship_fast_test_status(
    pair: FrontbPair,
    extracted_root: Path,
) -> ChampionshipFastTestStatus:
    if not pair.lzc_path or not pair.bun_path or not pair.lzc_path.is_file() or not pair.bun_path.is_file():
        return ChampionshipFastTestStatus(
            "missing-pair",
            "FRONTB status unavailable: both FRONTB.LZC and FRONTB.BUN are required.",
        )

    lzc_path = pair.lzc_path.resolve()
    bun_path = pair.bun_path.resolve()
    lzc_bytes = lzc_path.read_bytes()
    bun_bytes = bun_path.read_bytes()
    try:
        decoded = decompress_lzc_bytes(lzc_bytes)
    except Exception as exc:
        return ChampionshipFastTestStatus("bad-lzc", f"FRONTB.LZC could not be decompressed: {exc}")
    if decoded != bun_bytes:
        return ChampionshipFastTestStatus(
            "pair-mismatch",
            "FRONTB.LZC/BUN are NOT synchronized.",
            details=("Do not build an ISO until BUN exactly matches the decompressed LZC.",),
            bun_sha256=hashlib.sha256(bun_bytes).hexdigest(),
            lzc_sha256=hashlib.sha256(lzc_bytes).hexdigest(),
        )

    bun_hash = hashlib.sha256(bun_bytes).hexdigest()
    lzc_hash = hashlib.sha256(lzc_bytes).hexdigest()
    bun_backup = _backup(bun_path)
    lzc_backup = _backup(lzc_path)
    bun_baseline_hash = _sha256(bun_backup) if bun_backup else ""
    lzc_baseline_hash = _sha256(lzc_backup) if lzc_backup else ""

    if not bun_backup or not lzc_backup:
        return ChampionshipFastTestStatus(
            "missing-baseline",
            "FRONTB pair is synchronized, but one or both clean .bak baselines are missing.",
            details=("Save once through the structured event editor to create/migrate both baselines.",),
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
        )

    try:
        if decompress_lzc_bytes(lzc_backup.read_bytes()) != bun_backup.read_bytes():
            return ChampionshipFastTestStatus(
                "baseline-mismatch",
                "The clean FRONTB backup pair is not synchronized.",
                details=("Restore a clean FRONTB.BUN/LZC pair before building.",),
                bun_sha256=bun_hash,
                lzc_sha256=lzc_hash,
                bun_baseline_sha256=bun_baseline_hash,
                lzc_baseline_sha256=lzc_baseline_hash,
            )
    except Exception as exc:
        return ChampionshipFastTestStatus("bad-baseline", f"FRONTB baseline verification failed: {exc}")

    changed_bun = bun_hash != bun_baseline_hash
    changed_lzc = lzc_hash != lzc_baseline_hash
    if changed_bun != changed_lzc:
        return ChampionshipFastTestStatus(
            "one-sided-change",
            "Only one FRONTB sibling differs from its clean baseline.",
            details=("A Championship save must change/restore both LZC and BUN together.",),
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
        )
    if not changed_bun:
        return ChampionshipFastTestStatus(
            "stock",
            "FRONTB pair is synchronized and IDENTICAL TO ORIGINAL; no Championship ISO update is needed.",
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
        )

    extracted_root = extracted_root.resolve()
    workspace = _workspace_from_extracted_root(extracted_root)
    if workspace is None:
        return ChampionshipFastTestStatus(
            "no-workspace",
            "FRONTB is modified and synchronized, but the workspace build folder could not be resolved.",
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
        )
    manifest_path = workspace / "build" / "FAST_TEST" / "FAST_TEST_MANIFEST.json"
    if not manifest_path.is_file():
        return ChampionshipFastTestStatus(
            "not-built",
            "FRONTB is modified and synchronized; Fast Test ISO has not recorded this edit yet.",
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
            manifest_path=manifest_path,
        )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ChampionshipFastTestStatus("bad-manifest", f"Fast Test manifest could not be read: {exc}")

    output_value = manifest.get("output_iso")
    output_iso = Path(output_value) if isinstance(output_value, str) and output_value else None
    last_written = manifest.get("last_written") if isinstance(manifest.get("last_written"), dict) else {}
    paths = ((lzc_path, lzc_hash), (bun_path, bun_hash))
    records: list[tuple[Path, str, dict]] = []
    failures: list[str] = []
    for path, current_hash in paths:
        key = _manifest_key(path, extracted_root)
        record = last_written.get(key) if key else None
        if not isinstance(record, dict):
            failures.append(f"{path.name}: not recorded in the Fast Test manifest")
            continue
        if str(record.get("current_sha256", "")) != current_hash:
            failures.append(f"{path.name}: workspace bytes changed after the last Fast Test build")
            continue
        records.append((path, current_hash, record))

    if failures:
        return ChampionshipFastTestStatus(
            "out-of-date",
            "FRONTB is modified and synchronized, but the Fast Test ISO is OUT OF DATE.",
            details=tuple(failures + ["Run Create ISO again."]),
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
        )

    if output_iso is None or not output_iso.is_file():
        return ChampionshipFastTestStatus(
            "missing-iso",
            "Manifest matches both FRONTB files, but the Fast Test ISO cannot be found.",
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
        )

    verified_files = 0
    verified_slots = 0
    iso_failures: list[str] = []
    try:
        iso_size = output_iso.stat().st_size
        with output_iso.open("rb") as handle:
            for path, _current_hash, record in records:
                offsets = record.get("iso_offsets")
                if not isinstance(offsets, list) or not offsets:
                    iso_failures.append(f"{path.name}: no ISO offsets were recorded")
                    continue
                payload = path.read_bytes()
                file_ok = True
                for raw_offset in offsets:
                    if not isinstance(raw_offset, int) or raw_offset < 0 or raw_offset + len(payload) > iso_size:
                        iso_failures.append(f"{path.name}: invalid ISO offset {raw_offset!r}")
                        file_ok = False
                        continue
                    handle.seek(raw_offset)
                    if handle.read(len(payload)) != payload:
                        iso_failures.append(f"{path.name}: ISO bytes differ at 0x{raw_offset:X}")
                        file_ok = False
                    else:
                        verified_slots += 1
                if file_ok:
                    verified_files += 1
    except Exception as exc:
        iso_failures.append(f"ISO read failed: {exc}")

    if iso_failures:
        return ChampionshipFastTestStatus(
            "iso-mismatch",
            "Manifest hashes match, but the actual Fast Test ISO FRONTB bytes do NOT match.",
            details=tuple(iso_failures),
            bun_sha256=bun_hash,
            lzc_sha256=lzc_hash,
            bun_baseline_sha256=bun_baseline_hash,
            lzc_baseline_sha256=lzc_baseline_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
            verified_files=verified_files,
            verified_slots=verified_slots,
        )

    return ChampionshipFastTestStatus(
        "current",
        f"VERIFIED IN FAST TEST ISO: FRONTB.LZC + FRONTB.BUN ({verified_slots} archive slot(s) match).",
        bun_sha256=bun_hash,
        lzc_sha256=lzc_hash,
        bun_baseline_sha256=bun_baseline_hash,
        lzc_baseline_sha256=lzc_baseline_hash,
        manifest_path=manifest_path,
        output_iso=output_iso,
        verified_files=verified_files,
        verified_slots=verified_slots,
    )

@dataclass(frozen=True)
class LanguageFastTestStatus:
    state: str
    summary: str
    details: tuple[str, ...] = ()
    current_sha256: str = ""
    baseline_sha256: str = ""
    manifest_path: Optional[Path] = None
    output_iso: Optional[Path] = None
    verified_slots: int = 0

    @property
    def is_current(self) -> bool:
        return self.state == "current"


def inspect_language_fast_test_status(path: Optional[Path], extracted_root: Path) -> LanguageFastTestStatus:
    if not path or not Path(path).is_file():
        return LanguageFastTestStatus("missing", "FE_ENGLISH build status: language file not loaded.")
    path = Path(path).resolve()
    current_hash = _sha256(path)
    baseline = _backup(path)
    if not baseline:
        return LanguageFastTestStatus(
            "missing-baseline",
            "FE_ENGLISH is loaded, but no clean .bak baseline exists yet.",
            current_sha256=current_hash,
        )
    baseline_hash = _sha256(baseline)
    if current_hash == baseline_hash:
        return LanguageFastTestStatus(
            "stock",
            "FE_ENGLISH is IDENTICAL TO ORIGINAL; no language ISO update is needed.",
            current_sha256=current_hash,
            baseline_sha256=baseline_hash,
        )
    extracted_root = Path(extracted_root).resolve()
    workspace = _workspace_from_extracted_root(extracted_root)
    if workspace is None:
        return LanguageFastTestStatus("no-workspace", "FE_ENGLISH is modified, but the workspace build folder is unresolved.")
    manifest_path = workspace / "build" / "FAST_TEST" / "FAST_TEST_MANIFEST.json"
    if not manifest_path.is_file():
        return LanguageFastTestStatus(
            "not-built",
            "FE_ENGLISH is modified; Fast Test ISO has not recorded this edit yet.",
            current_sha256=current_hash,
            baseline_sha256=baseline_hash,
            manifest_path=manifest_path,
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return LanguageFastTestStatus("bad-manifest", f"Fast Test manifest could not be read: {exc}")
    key = _manifest_key(path, extracted_root)
    last_written = manifest.get("last_written") if isinstance(manifest.get("last_written"), dict) else {}
    record = last_written.get(key) if key else None
    output_value = manifest.get("output_iso")
    output_iso = Path(output_value) if isinstance(output_value, str) and output_value else None
    if not isinstance(record, dict) or str(record.get("current_sha256", "")) != current_hash:
        return LanguageFastTestStatus(
            "out-of-date",
            "FE_ENGLISH is modified, but the Fast Test ISO is OUT OF DATE.",
            details=("Run Create ISO again.",),
            current_sha256=current_hash,
            baseline_sha256=baseline_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
        )
    if not output_iso or not output_iso.is_file():
        return LanguageFastTestStatus("missing-iso", "Manifest matches FE_ENGLISH, but the Fast Test ISO cannot be found.")
    offsets = record.get("iso_offsets")
    if not isinstance(offsets, list) or not offsets:
        return LanguageFastTestStatus("no-offsets", "FE_ENGLISH has no recorded Fast Test ISO offsets.")
    payload = path.read_bytes()
    verified = 0
    failures = []
    with output_iso.open("rb") as handle:
        for offset in offsets:
            if not isinstance(offset, int) or offset < 0 or offset + len(payload) > output_iso.stat().st_size:
                failures.append(f"Invalid ISO offset {offset!r}")
                continue
            handle.seek(offset)
            if handle.read(len(payload)) == payload:
                verified += 1
            else:
                failures.append(f"ISO bytes differ at 0x{offset:X}")
    if failures:
        return LanguageFastTestStatus(
            "iso-mismatch",
            "Manifest matches, but actual Fast Test ISO FE_ENGLISH bytes do NOT match.",
            details=tuple(failures),
            current_sha256=current_hash,
            baseline_sha256=baseline_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
            verified_slots=verified,
        )
    return LanguageFastTestStatus(
        "current",
        f"VERIFIED IN FAST TEST ISO: FE_ENGLISH.BIN ({verified} archive slot(s) match).",
        current_sha256=current_hash,
        baseline_sha256=baseline_hash,
        manifest_path=manifest_path,
        output_iso=output_iso,
        verified_slots=verified,
    )
