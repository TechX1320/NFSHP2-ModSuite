from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

import unknown_recovery
from unknown_recovery import KnownUnknownFile, recover_known_unknown_files


def _synthetic_spec(payload: bytes) -> KnownUnknownFile:
    return KnownUnknownFile(
        archive_name="DEADBEEF",
        destination="CARS/TEST/GEOMETRY.BIN",
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        role="synthetic fixture",
    )


def test_recover_known_hash_named_file_creates_destination_and_backup(tmp_path, monkeypatch):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    payload = b"synthetic-known-file"
    source = unknown / "DEADBEEF"
    source.write_bytes(payload)
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    results = recover_known_unknown_files(root)

    destination = root / "ZZDATA" / "CARS" / "TEST" / "GEOMETRY.BIN"
    assert results[0].status == "recovered"
    assert destination.read_bytes() == payload
    assert destination.with_suffix(".BIN.bak").read_bytes() == payload
    assert not source.exists()
    assert (root / "KNOWN_FILE_RECOVERY_REPORT.json").exists()


def test_rerun_removes_identical_hash_duplicate_without_overwriting_destination(tmp_path, monkeypatch):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    destination = root / "ZZDATA" / "CARS" / "TEST" / "GEOMETRY.BIN"
    unknown.mkdir(parents=True)
    destination.parent.mkdir(parents=True)
    payload = b"synthetic-known-file"
    destination.write_bytes(payload)
    (unknown / "DEADBEEF").write_bytes(payload)
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    results = recover_known_unknown_files(root)

    assert results[0].status == "duplicate_removed"
    assert destination.read_bytes() == payload
    assert not (unknown / "DEADBEEF").exists()


def test_existing_different_destination_is_not_overwritten(tmp_path, monkeypatch):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    destination = root / "ZZDATA" / "CARS" / "TEST" / "GEOMETRY.BIN"
    unknown.mkdir(parents=True)
    destination.parent.mkdir(parents=True)
    payload = b"synthetic-known-file"
    (unknown / "DEADBEEF").write_bytes(payload)
    destination.write_bytes(b"different")
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    results = recover_known_unknown_files(root)

    assert results[0].status == "conflict"
    assert destination.read_bytes() == b"different"
    assert (unknown / "DEADBEEF").exists()



def test_recovered_destination_is_discoverable_by_3d_cars(tmp_path, monkeypatch):
    from car_geometry import discover_car_assets

    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    payload = b"synthetic-known-file"
    (unknown / "DEADBEEF").write_bytes(payload)
    spec = KnownUnknownFile(
        archive_name="DEADBEEF",
        destination="CARS/DIABLO/GEOMETRY.BIN",
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        role="synthetic Diablo discovery fixture",
    )
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (spec,))

    recover_known_unknown_files(root)
    assets = discover_car_assets(root)

    assert any(asset.key == "DIABLO" and asset.geometry_bin for asset in assets)

def test_real_diablo_pair_recovers_and_verifies_when_fixture_available(tmp_path):
    value = os.environ.get("NFSHP2_DIABLO_FIXTURE_ROOT", "")
    source_root = Path(value) if value else Path("/__missing_diablo_fixture__")
    if not (source_root / "CA52719E").exists():
        pytest.skip("Set NFSHP2_DIABLO_FIXTURE_ROOT to a fixture containing CA52719E and CA529E4E")
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    for name in ("CA52719E", "CA529E4E"):
        (unknown / name).write_bytes((source_root / name).read_bytes())

    results = recover_known_unknown_files(root)

    assert {item.status for item in results} == {"recovered"}
    assert (root / "ZZDATA" / "CARS" / "DIABLO" / "GEOMETRY.BIN").stat().st_size == 527_872
    assert (root / "ZZDATA" / "CARS" / "DIABLO" / "GEOMETRY.LZC").stat().st_size == 343_767
    report = (root / "KNOWN_FILE_RECOVERY_REPORT.json").read_text(encoding="utf-8")
    assert '"diablo_pair_status": "verified"' in report


def test_recovery_targets_nested_zzdata_archive_tree(tmp_path, monkeypatch):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    archive_root = root / "ZZDATA"
    unknown.mkdir(parents=True)
    archive_root.mkdir(parents=True)
    payload = b"nested-zzdata-known-file"
    source = unknown / "DEADBEEF"
    source.write_bytes(payload)
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    results = recover_known_unknown_files(root)

    destination = archive_root / "CARS" / "TEST" / "GEOMETRY.BIN"
    assert results[0].status == "recovered"
    assert results[0].destination == "ZZDATA/CARS/TEST/GEOMETRY.BIN"
    assert destination.read_bytes() == payload
    assert not (root / "CARS" / "TEST" / "GEOMETRY.BIN").exists()
    report = (root / "KNOWN_FILE_RECOVERY_REPORT.json").read_text(encoding="utf-8")
    import json
    assert json.loads(report)["archive_content_root"] == str(archive_root.resolve())


def test_direct_zzdata_root_layout_remains_supported(tmp_path, monkeypatch):
    root = tmp_path / "ZZDATA"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    payload = b"direct-zzdata-known-file"
    (unknown / "DEADBEEF").write_bytes(payload)
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    results = recover_known_unknown_files(root)

    destination = root / "CARS" / "TEST" / "GEOMETRY.BIN"
    assert results[0].destination == "CARS/TEST/GEOMETRY.BIN"
    assert destination.read_bytes() == payload


def test_outer_extraction_creates_zzdata_when_only_unknown_exists(tmp_path, monkeypatch):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    payload = b"force-correct-archive-root"
    (unknown / "DEADBEEF").write_bytes(payload)
    monkeypatch.setattr(unknown_recovery, "KNOWN_UNKNOWN_FILES", (_synthetic_spec(payload),))

    recover_known_unknown_files(root)

    assert (root / "ZZDATA" / "CARS" / "TEST" / "GEOMETRY.BIN").read_bytes() == payload
    assert not (root / "CARS" / "TEST" / "GEOMETRY.BIN").exists()
