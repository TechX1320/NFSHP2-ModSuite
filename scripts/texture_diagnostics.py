#!/usr/bin/env python3
"""Texture workflow diagnostics for NFS HP2 PS2.

This module keeps two kinds of evidence separate:

* Fast Test ISO synchronization: compare the active workspace TEXTURES.BIN,
  FAST_TEST_MANIFEST.json and the actual bytes in the reusable ISO.
* Geometry usage: inspect a car's GEOMETRY.BIN/LZC material table to determine
  which texture hashes are referenced directly.  This never assumes that a
  runtime-selected skin variant is directly present in geometry.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ea_comp_lzc import decompress_lzc_bytes
from hp2_mesh import parse_track_model_library
from hp2_tpk import HP2TextureEntry, HP2TexturePack



_GEOMETRY_MATERIAL_CACHE: dict[tuple[str, int, int], dict[int, tuple[int, tuple[str, ...]]]] = {}

_SKIN_RE = re.compile(r"^(?P<car>[A-Z0-9_]+)_SKIN(?P<number>[0-9]+)(?P<small>B?)$", re.I)


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative_manifest_key(file_path: Path, extracted_root: Path) -> Optional[str]:
    try:
        return file_path.resolve().relative_to(extracted_root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def workspace_from_extracted_root(extracted_root: Path) -> Optional[Path]:
    root = extracted_root.resolve()
    if root.name.lower() == "zzdata_extracted":
        return root.parent
    for parent in (root, *root.parents):
        if (parent / "build" / "FAST_TEST").exists() or (parent / "iso_archives").exists():
            return parent
    return None


@dataclass(frozen=True)
class FastTestTextureStatus:
    state: str
    summary: str
    current_sha256: str = ""
    manifest_sha256: str = ""
    manifest_path: Optional[Path] = None
    output_iso: Optional[Path] = None
    iso_offsets: tuple[int, ...] = ()
    verified_slots: int = 0
    details: tuple[str, ...] = ()

    @property
    def is_current(self) -> bool:
        return self.state == "current"


def inspect_fast_test_texture_status(file_path: Path, extracted_root: Path) -> FastTestTextureStatus:
    file_path = file_path.resolve()
    extracted_root = extracted_root.resolve()
    if not file_path.exists():
        return FastTestTextureStatus("missing-source", "Current TEXTURES.BIN is missing.")

    current_hash = sha256_path(file_path)
    key = relative_manifest_key(file_path, extracted_root)
    if key is None:
        return FastTestTextureStatus(
            "external",
            "External file: it is not part of the active workspace Fast Test build.",
            current_sha256=current_hash,
        )

    workspace = workspace_from_extracted_root(extracted_root)
    if workspace is None:
        return FastTestTextureStatus(
            "no-workspace",
            "Could not resolve the workspace build folder for this extracted tree.",
            current_sha256=current_hash,
        )

    manifest_path = workspace / "build" / "FAST_TEST" / "FAST_TEST_MANIFEST.json"
    if not manifest_path.exists():
        return FastTestTextureStatus(
            "not-built",
            "Fast Test ISO has not recorded this workspace yet.",
            current_sha256=current_hash,
            manifest_path=manifest_path,
        )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return FastTestTextureStatus(
            "bad-manifest",
            f"Fast Test manifest could not be read: {exc}",
            current_sha256=current_hash,
            manifest_path=manifest_path,
        )

    last_written = manifest.get("last_written", {})
    record = last_written.get(key) if isinstance(last_written, dict) else None
    if not isinstance(record, dict):
        return FastTestTextureStatus(
            "not-recorded",
            "Current TEXTURES.BIN is not recorded as modified in the Fast Test ISO.",
            current_sha256=current_hash,
            manifest_path=manifest_path,
        )

    manifest_hash = str(record.get("current_sha256", ""))
    raw_offsets = record.get("iso_offsets", [])
    offsets = tuple(int(value) for value in raw_offsets if isinstance(value, int)) if isinstance(raw_offsets, list) else ()
    output_raw = manifest.get("output_iso")
    output_iso = Path(output_raw) if isinstance(output_raw, str) and output_raw else None

    if manifest_hash != current_hash:
        return FastTestTextureStatus(
            "out-of-date",
            "Fast Test ISO is OUT OF DATE for the current TEXTURES.BIN.",
            current_sha256=current_hash,
            manifest_sha256=manifest_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
            iso_offsets=offsets,
            details=(
                "The workspace file changed after the last Fast Test build, or the uploaded report belongs to an earlier build.",
                "Run Create ISO again before testing in PCSX2.",
            ),
        )

    if output_iso is None or not output_iso.exists():
        return FastTestTextureStatus(
            "missing-iso",
            "Manifest matches the workspace file, but the Fast Test ISO cannot be found.",
            current_sha256=current_hash,
            manifest_sha256=manifest_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
            iso_offsets=offsets,
        )
    if not offsets:
        return FastTestTextureStatus(
            "no-offsets",
            "Manifest hash matches, but no Fast Test ISO texture offsets were recorded.",
            current_sha256=current_hash,
            manifest_sha256=manifest_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
        )

    payload = file_path.read_bytes()
    verified = 0
    failures: list[str] = []
    try:
        with output_iso.open("rb") as handle:
            iso_size = output_iso.stat().st_size
            for offset in offsets:
                if offset < 0 or offset + len(payload) > iso_size:
                    failures.append(f"0x{offset:X}: outside ISO file bounds")
                    continue
                handle.seek(offset)
                if handle.read(len(payload)) == payload:
                    verified += 1
                else:
                    failures.append(f"0x{offset:X}: bytes do not match current TEXTURES.BIN")
    except Exception as exc:
        failures.append(f"ISO read failed: {exc}")

    if failures:
        return FastTestTextureStatus(
            "iso-mismatch",
            "Manifest hash matches, but the actual Fast Test ISO texture bytes do NOT match.",
            current_sha256=current_hash,
            manifest_sha256=manifest_hash,
            manifest_path=manifest_path,
            output_iso=output_iso,
            iso_offsets=offsets,
            verified_slots=verified,
            details=tuple(failures),
        )

    return FastTestTextureStatus(
        "current",
        f"VERIFIED IN FAST TEST ISO ({verified}/{len(offsets)} mirror slots match).",
        current_sha256=current_hash,
        manifest_sha256=manifest_hash,
        manifest_path=manifest_path,
        output_iso=output_iso,
        iso_offsets=offsets,
        verified_slots=verified,
    )


@dataclass(frozen=True)
class TextureUsageInfo:
    texture_name: str
    geometry_path: Optional[Path]
    direct_reference_count: int = 0
    direct_models: tuple[str, ...] = ()
    base_texture_name: str = ""
    base_reference_count: int = 0
    base_models: tuple[str, ...] = ()
    companion_name: str = ""
    family_names: tuple[str, ...] = ()
    interpretation: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


def _find_car_geometry(extracted_root: Path, car_name: str) -> Optional[Path]:
    candidates = [
        extracted_root / "ZZDATA" / "CARS" / car_name / "GEOMETRY.LZC",
        extracted_root / "ZZDATA" / "CARS" / car_name / "GEOMETRY.BIN",
        extracted_root / "CARS" / car_name / "GEOMETRY.LZC",
        extracted_root / "CARS" / car_name / "GEOMETRY.BIN",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    # Case-insensitive fallback for manually selected workspaces.
    target = car_name.upper()
    for geometry in extracted_root.rglob("GEOMETRY.*"):
        if geometry.is_file() and geometry.suffix.upper() in {".BIN", ".LZC"} and geometry.parent.name.upper() == target:
            return geometry
    return None


def _material_references(geometry_path: Path, texture_hash: int) -> tuple[int, tuple[str, ...]]:
    stat = geometry_path.stat()
    cache_key = (str(geometry_path.resolve()), stat.st_mtime_ns, stat.st_size)
    table = _GEOMETRY_MATERIAL_CACHE.get(cache_key)
    if table is None:
        raw = geometry_path.read_bytes()
        data = decompress_lzc_bytes(raw) if geometry_path.suffix.upper() == ".LZC" else raw
        library = parse_track_model_library(data, strict=False)
        mutable: dict[int, tuple[int, list[str]]] = {}
        for model in library.models:
            per_model: dict[int, int] = {}
            for material in model.materials:
                per_model[material.texture_hash] = per_model.get(material.texture_hash, 0) + 1
            for material_hash, hits in per_model.items():
                count, models = mutable.setdefault(material_hash, (0, []))
                mutable[material_hash] = (count + hits, [*models, model.name])
        table = {key: (count, tuple(models)) for key, (count, models) in mutable.items()}
        # Keep only current entries for this path so repeated workspace edits do not leak cache entries.
        prefix = str(geometry_path.resolve())
        for old_key in [key for key in _GEOMETRY_MATERIAL_CACHE if key[0] == prefix and key != cache_key]:
            _GEOMETRY_MATERIAL_CACHE.pop(old_key, None)
        _GEOMETRY_MATERIAL_CACHE[cache_key] = table
    return table.get(texture_hash, (0, ()))


def analyze_texture_usage(
    pack: HP2TexturePack,
    entry: HP2TextureEntry,
    extracted_root: Optional[Path],
) -> TextureUsageInfo:
    match = _SKIN_RE.match(entry.name)
    car_name = match.group("car").upper() if match else entry.name.split("_", 1)[0].upper()
    geometry_path = _find_car_geometry(extracted_root, car_name) if extracted_root else None
    errors: list[str] = []
    direct_count = 0
    direct_models: tuple[str, ...] = ()
    base_name = ""
    base_count = 0
    base_models: tuple[str, ...] = ()
    companion = ""
    family: tuple[str, ...] = ()
    interpretation: list[str] = []

    if geometry_path:
        try:
            direct_count, direct_models = _material_references(geometry_path, entry.name_hash)
        except Exception as exc:
            errors.append(f"Geometry material scan failed: {exc}")

    if match:
        number = int(match.group("number"))
        is_small = bool(match.group("small"))
        suffix = "B" if is_small else ""
        base_name = f"{car_name}_SKIN1{suffix}"
        by_name = {candidate.name.upper(): candidate for candidate in pack.entries}
        base_entry = by_name.get(base_name.upper())
        if geometry_path and base_entry:
            try:
                base_count, base_models = _material_references(geometry_path, base_entry.name_hash)
            except Exception as exc:
                errors.append(f"Base skin material scan failed: {exc}")
        if is_small:
            companion = f"{car_name}_SKIN{number}"
        else:
            companion = f"{car_name}_SKIN{number}B"
        family = tuple(
            candidate.name
            for candidate in pack.entries
            if _SKIN_RE.match(candidate.name)
            and _SKIN_RE.match(candidate.name).group("car").upper() == car_name  # type: ignore[union-attr]
            and bool(_SKIN_RE.match(candidate.name).group("small")) == is_small  # type: ignore[union-attr]
        )
        if number == 1 and direct_count:
            interpretation.append(
                "This is the base skin hash referenced directly by the car geometry material table."
            )
        elif base_count and not direct_count:
            interpretation.append(
                f"Geometry references {base_name}, not {entry.name}. The game likely selects numbered skin variants at runtime; "
                "that variant mapping still needs an in-game proof."
            )
        if companion.upper() in by_name:
            interpretation.append(
                f"{companion} is the matching lower/higher-resolution companion record and should normally be updated with the same design."
            )
    else:
        if direct_count:
            interpretation.append("This exact texture hash is referenced directly by geometry materials.")
        elif geometry_path:
            interpretation.append(
                "This exact texture hash is not referenced by the decoded geometry material table; it may be selected by naming convention or another runtime system."
            )

    upper_name = entry.name.upper()
    if upper_name.endswith("_SHADOWIG"):
        interpretation.append(
            "The IG suffix is consistent with an in-game shadow record, while FE is consistent with front-end usage; this naming interpretation is not yet runtime-proven."
        )
    elif upper_name.endswith("_SHADOWFE"):
        interpretation.append(
            "The FE suffix is consistent with front-end/showroom usage; this naming interpretation is not yet runtime-proven."
        )

    return TextureUsageInfo(
        texture_name=entry.name,
        geometry_path=geometry_path,
        direct_reference_count=direct_count,
        direct_models=direct_models,
        base_texture_name=base_name,
        base_reference_count=base_count,
        base_models=base_models,
        companion_name=companion,
        family_names=family,
        interpretation=tuple(interpretation),
        errors=tuple(errors),
    )
