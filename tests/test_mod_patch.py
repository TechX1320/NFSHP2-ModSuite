from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from mod_patch import (
    PatchConflictError,
    PatchFormatError,
    apply_patch_archive,
    create_patch_archive,
    discover_workspace_modifications,
    inspect_patch_archive,
)


def _write_modified(root: Path, rel: str, original: bytes, modified: bytes) -> Path:
    path = root / Path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(modified)
    path.with_suffix(path.suffix + ".bak").write_bytes(original)
    return path


def _make_workspace(tmp_path: Path, name: str):
    ws = tmp_path / name
    extracted = ws / "zzdata_extracted"
    extracted.mkdir(parents=True)
    return ws, extracted


def test_sparse_patch_round_trip_and_clean_backup(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source")
    original = bytearray(b"A" * 4096)
    modified = bytearray(original)
    modified[100:110] = b"0123456789"
    modified[3000:3004] = b"MOD!"
    _write_modified(source_root, "ZZDATA/LANGUAGES/FE_ENGLISH.BIN", bytes(original), bytes(modified))

    mods = discover_workspace_modifications(source_root, source_ws)
    assert len(mods) == 1
    assert mods[0].suggested_payload == "sparse"

    patch_path = tmp_path / "language.hp2patch"
    manifest = create_patch_archive(
        mods,
        [mods[0].component_id],
        patch_path,
        {"title": "Language Test", "author": "QA"},
        "Suite Test",
    )
    assert manifest["components"][0]["payload_type"] == "sparse"

    target_ws, target_root = _make_workspace(tmp_path, "target")
    target = target_root / "ZZDATA/LANGUAGES/FE_ENGLISH.BIN"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)

    inspection = inspect_patch_archive(patch_path, target_root, target_ws)
    assert inspection.components[0].status == "clean"
    result = apply_patch_archive(inspection, [inspection.components[0].component_id], target_ws)
    assert target.read_bytes() == modified
    assert target.with_suffix(".BIN.bak").read_bytes() == original
    assert result.applied == ["ZZDATA/LANGUAGES/FE_ENGLISH.BIN"]
    assert result.report_json.is_file()


def test_sparse_patch_merges_unrelated_existing_edit(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source")
    original = bytearray(b"X" * 2048)
    modified = bytearray(original)
    modified[100:104] = b"ABCD"
    _write_modified(source_root, "ZZDATA/GLOBAL/FRONTENDMEMORYFILE.BIN", bytes(original), bytes(modified))
    mods = discover_workspace_modifications(source_root, source_ws)
    patch_path = tmp_path / "merge.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch_path, {"title": "Merge"}, "Suite Test")

    target_ws, target_root = _make_workspace(tmp_path, "target")
    target = target_root / "ZZDATA/GLOBAL/FRONTENDMEMORYFILE.BIN"
    target.parent.mkdir(parents=True)
    current = bytearray(original)
    current[1500:1504] = b"USER"
    target.write_bytes(current)
    target.with_suffix(".BIN.bak").write_bytes(original)

    inspection = inspect_patch_archive(patch_path, target_root, target_ws)
    assert inspection.components[0].status == "merge-compatible"
    result = apply_patch_archive(inspection, [inspection.components[0].component_id], target_ws)
    final = target.read_bytes()
    assert final[100:104] == b"ABCD"
    assert final[1500:1504] == b"USER"
    assert result.merged == ["ZZDATA/GLOBAL/FRONTENDMEMORYFILE.BIN"]


def test_physical_texture_is_raw_and_requires_exact_baseline(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source")
    original = b"T" * 8192
    modified = original[:4000] + b"WRAP" + original[4004:]
    _write_modified(source_root, "ZZDATA/CARS/TEXTURES.BIN", original, modified)
    mods = discover_workspace_modifications(source_root, source_ws)
    assert mods[0].physical is True
    assert mods[0].suggested_payload == "raw"

    patch_path = tmp_path / "wrap.hp2patch"
    manifest = create_patch_archive(mods, [mods[0].component_id], patch_path, {"title": "Wrap"}, "Suite Test")
    assert manifest["components"][0]["payload_type"] == "raw"

    target_ws, target_root = _make_workspace(tmp_path, "target")
    target = target_root / "ZZDATA/CARS/TEXTURES.BIN"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"Q" + original[1:])
    inspection = inspect_patch_archive(patch_path, target_root, target_ws)
    assert inspection.components[0].status == "conflict"
    assert not inspection.components[0].applicable


def test_linked_pair_requires_all_discovered_members(tmp_path: Path):
    ws, root = _make_workspace(tmp_path, "source")
    _write_modified(root, "ZZDATA/FRONTEND/FRONTB.BUN", b"A" * 32, b"B" * 32)
    _write_modified(root, "ZZDATA/FRONTEND/FRONTB.LZC", b"C" * 32, b"D" * 32)
    mods = discover_workspace_modifications(root, ws)
    assert len(mods) == 2
    with pytest.raises(ValueError, match="Linked archive pair"):
        create_patch_archive(mods, [mods[0].component_id], tmp_path / "bad.hp2patch", {"title": "Bad"}, "Suite")


def test_slus_patch_discovery_and_apply(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source")
    archives = source_ws / "iso_archives"
    archives.mkdir()
    slus = archives / "SLUS_203.62"
    slus.write_bytes(b"MODDED")
    slus.with_suffix(".62.bak").write_bytes(b"CLEAN!")
    mods = discover_workspace_modifications(source_root, source_ws)
    assert len(mods) == 1
    assert mods[0].scope == "slus"

    patch_path = tmp_path / "slus.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch_path, {"title": "SLUS"}, "Suite")

    target_ws, target_root = _make_workspace(tmp_path, "target")
    target_archives = target_ws / "iso_archives"
    target_archives.mkdir()
    target = target_archives / "SLUS_203.62"
    target.write_bytes(b"CLEAN!")
    inspection = inspect_patch_archive(patch_path, target_root, target_ws)
    assert inspection.components[0].status == "clean"
    apply_patch_archive(inspection, [inspection.components[0].component_id], target_ws)
    assert target.read_bytes() == b"MODDED"
    assert target.with_suffix(".62.bak").read_bytes() == b"CLEAN!"


def test_size_changing_component_warns_full_rebuild(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source")
    _write_modified(source_root, "ZZDATA/CARS/TEST/GEOMETRY.BIN", b"A" * 64, b"B" * 80)
    mods = discover_workspace_modifications(source_root, source_ws)
    patch_path = tmp_path / "size.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch_path, {"title": "Size"}, "Suite")

    target_ws, target_root = _make_workspace(tmp_path, "target")
    target = target_root / "ZZDATA/CARS/TEST/GEOMETRY.BIN"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"A" * 64)
    inspection = inspect_patch_archive(patch_path, target_root, target_ws)
    assert inspection.components[0].requires_full_rebuild
    result = apply_patch_archive(inspection, [inspection.components[0].component_id], target_ws)
    assert result.requires_full_rebuild
    assert target.read_bytes() == b"B" * 80


def test_manifest_target_path_traversal_is_rejected(tmp_path: Path):
    patch = tmp_path / "evil.hp2patch"
    manifest = {
        "format": "NFSHP2_MOD_SUITE_PATCH",
        "format_version": 1,
        "patch_id": "evil",
        "components": [{
            "id": "x",
            "scope": "zzdata",
            "relative_path": "../outside.bin",
            "payload_type": "raw",
            "payload_path": "payloads/x.bin",
            "baseline_size": 1,
            "modified_size": 1,
            "baseline_sha256": "0" * 64,
            "modified_sha256": "1" * 64,
            "changed_bytes": 1,
        }],
    }
    with zipfile.ZipFile(patch, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("payloads/x.bin", b"x")
    ws, root = _make_workspace(tmp_path, "target")
    with pytest.raises(PatchFormatError, match="Unsafe target path"):
        inspect_patch_archive(patch, root, ws)


def test_already_applied_without_clean_backup_is_blocked(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source_already")
    original = b"A" * 256
    modified = b"B" * 256
    _write_modified(source_root, "ZZDATA/LANGUAGES/FE_ENGLISH.BIN", original, modified)
    mods = discover_workspace_modifications(source_root, source_ws)
    patch = tmp_path / "already.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch, {"title": "Already"}, "Suite")

    target_ws, target_root = _make_workspace(tmp_path, "target_already")
    target = target_root / "ZZDATA/LANGUAGES/FE_ENGLISH.BIN"
    target.parent.mkdir(parents=True)
    target.write_bytes(modified)
    inspection = inspect_patch_archive(patch, target_root, target_ws)
    assert inspection.components[0].status == "needs-clean-backup"
    assert not inspection.components[0].applicable


def test_unsupported_same_size_component_requires_full_rebuild(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source_unknown")
    original = b"A" * 128
    modified = b"C" * 128
    _write_modified(source_root, "ZZDATA/UNKNOWN/CUSTOM.DAT", original, modified)
    mods = discover_workspace_modifications(source_root, source_ws)
    patch = tmp_path / "unknown.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch, {"title": "Unknown"}, "Suite")

    target_ws, target_root = _make_workspace(tmp_path, "target_unknown")
    target = target_root / "ZZDATA/UNKNOWN/CUSTOM.DAT"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    inspection = inspect_patch_archive(patch, target_root, target_ws)
    assert inspection.components[0].requires_full_rebuild
    assert not inspection.components[0].fast_test_supported


def test_import_rolls_back_previous_component_when_later_payload_is_corrupt(tmp_path: Path):
    source_ws, source_root = _make_workspace(tmp_path, "source_rollback")
    original_a = b"A" * 512
    modified_a = bytearray(original_a)
    modified_a[10:14] = b"EDIT"
    original_b = b"B" * 512
    modified_b = bytearray(original_b)
    modified_b[20:24] = b"FAIL"
    _write_modified(source_root, "ZZDATA/LANGUAGES/FE_ENGLISH.BIN", original_a, bytes(modified_a))
    _write_modified(source_root, "ZZDATA/LANGUAGES/FE_FRENCH.BIN", original_b, bytes(modified_b))
    mods = discover_workspace_modifications(source_root, source_ws)
    patch = tmp_path / "rollback.hp2patch"
    create_patch_archive(mods, [m.component_id for m in mods], patch, {"title": "Rollback"}, "Suite")

    # Corrupt the second payload while leaving the manifest untouched.
    corrupt = tmp_path / "rollback_corrupt.hp2patch"
    with zipfile.ZipFile(patch, "r") as src, zipfile.ZipFile(corrupt, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        manifest = json.loads(src.read("manifest.json"))
        bad_payload = manifest["components"][1]["payload_path"]
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == bad_payload:
                data = b"corrupt"
            dst.writestr(info.filename, data)

    target_ws, target_root = _make_workspace(tmp_path, "target_rollback")
    target_a = target_root / "ZZDATA/LANGUAGES/FE_ENGLISH.BIN"
    target_b = target_root / "ZZDATA/LANGUAGES/FE_FRENCH.BIN"
    target_a.parent.mkdir(parents=True)
    target_a.write_bytes(original_a)
    target_b.write_bytes(original_b)
    inspection = inspect_patch_archive(corrupt, target_root, target_ws)
    with pytest.raises(PatchFormatError):
        apply_patch_archive(inspection, [c.component_id for c in inspection.components], target_ws)
    assert target_a.read_bytes() == original_a
    assert target_b.read_bytes() == original_b


@pytest.mark.parametrize("manifest_name", [
    "FRONTB_CHAMPIONSHIP_RANDOMIZER.json",
    "FRONTB_HOT_PURSUIT_RANDOMIZER.json",
])
def test_special_car_randomizer_patch_components_are_atomic(tmp_path: Path, manifest_name: str):
    ws, root = _make_workspace(tmp_path, "source")
    _write_modified(root, "ZZDATA/FRONTEND/FRONTB.BUN", b"A" * 32, b"B" * 32)
    _write_modified(root, "ZZDATA/FRONTEND/FRONTB.LZC", b"C" * 32, b"D" * 32)
    _write_modified(root, "ZZDATA/GLOBAL/GLOBALB.BUN", b"E" * 32, b"F" * 32)
    _write_modified(root, "ZZDATA/GLOBAL/GLOBALB.LZC", b"G" * 32, b"H" * 32)
    _write_modified(root, "ZZDATA/LANGUAGES/FE_ENGLISH.BIN", b"I" * 32, b"J" * 32)
    archives = ws / "iso_archives"
    archives.mkdir()
    slus = archives / "SLUS_203.62"
    slus.write_bytes(b"MODDED")
    slus.with_suffix(".62.bak").write_bytes(b"CLEAN!")
    manifest_path = root / "ZZDATA/FRONTEND" / manifest_name
    manifest_path.write_text(json.dumps({
        "seed": "ATOMIC",
        "old_language_sha256": "old",
        "new_language_sha256": "new",
        "required_compatibility_patches": {
            "policy": "required-auto-apply",
            "groups": ["traffic_core", "slus_runtime"],
        },
    }), encoding="utf-8")

    mods = discover_workspace_modifications(root, ws)
    assert len(mods) == 6
    group_ids = {item.group_id for item in mods}
    assert len(group_ids) == 1
    assert next(iter(group_ids)).startswith("required-randomizer:")
    with pytest.raises(ValueError, match="required component group"):
        create_patch_archive(mods, [mods[0].component_id], tmp_path / "partial.hp2patch", {"title": "Partial"}, "Suite")

    patch = tmp_path / "complete.hp2patch"
    created = create_patch_archive(mods, [item.component_id for item in mods], patch, {"title": "Complete"}, "Suite")
    assert len(created["required_component_groups"]) == 1
    with zipfile.ZipFile(patch, "r") as archive:
        embedded = json.loads(archive.read("manifest.json"))
    assert len(embedded["required_component_groups"]) == 1
    assert all(component["required_group_paths"] for component in embedded["components"])
