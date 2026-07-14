from pathlib import Path
import os
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from frontend_language import (
    apply_frontend_language_edit,
    build_edited_language_bytes,
    parse_frontend_language_bytes,
    parse_frontend_language_file,
    restore_frontend_language_backup,
)


def _language_bytes() -> bytes:
    values = [(70000, b"National Forest Challenge\0"), (70064, b"Original description text.\0")]
    count = len(values)
    raw = bytearray(0x60 + (count + 1) * 8)
    struct.pack_into("<I", raw, 0x54, count)
    index = 0x60 + (count + 1) * 8
    raw += struct.pack("<I", 0x12345678)
    pool = bytearray()
    for string_id, encoded in values:
        raw += struct.pack("<II", string_id, len(pool))
        pool += encoded
    raw += pool
    return bytes(raw)


def test_language_parser_and_fixed_slot_edit() -> None:
    raw = _language_bytes()
    parsed = parse_frontend_language_bytes(raw)
    assert parsed.text(70000) == "National Forest Challenge"
    edited, changes = build_edited_language_bytes(raw, {70000: "Custom Forest Race"})
    assert len(edited) == len(raw)
    assert len(changes) == 1
    assert parse_frontend_language_bytes(edited).text(70000) == "Custom Forest Race"


def test_language_rejects_longer_than_existing_slot() -> None:
    raw = _language_bytes()
    try:
        build_edited_language_bytes(raw, {70000: "X" * 100})
    except ValueError as exc:
        assert "too long" in str(exc)
    else:
        raise AssertionError("Expected oversized language edit to be rejected")


def test_language_save_backup_and_restore(tmp_path: Path) -> None:
    path = tmp_path / "FE_ENGLISH.BIN"
    original = _language_bytes()
    path.write_bytes(original)
    result = apply_frontend_language_edit(path, {70064: "New description"})
    assert Path(result.backup_path).read_bytes() == original
    assert parse_frontend_language_file(path).text(70064) == "New description"
    restore_frontend_language_backup(path)
    assert path.read_bytes() == original


def test_real_english_fixture_maps_event1_when_available() -> None:
    fixture = os.environ.get("NFSHP2_FE_ENGLISH_FIXTURE")
    if not fixture or not Path(fixture).is_file():
        import pytest
        pytest.skip("NFSHP2_FE_ENGLISH_FIXTURE not supplied")
    parsed = parse_frontend_language_file(Path(fixture))
    assert parsed.text(70000) == "National Forest Challenge"
    assert parsed.text(70064).startswith("Your first step towards becoming the World Champion")


def test_language_file_is_fast_test_candidate(tmp_path: Path) -> None:
    from main import find_direct_patch_candidates
    root = tmp_path / "zzdata_extracted"
    language_dir = root / "ZZDATA" / "LANGUAGES"
    language_dir.mkdir(parents=True)
    current = language_dir / "FE_ENGLISH.BIN"
    current.write_bytes(_language_bytes())
    backup = current.with_suffix(".BIN.bak")
    backup.write_bytes(_language_bytes())
    apply_frontend_language_edit(current, {70000: "Custom Forest Race"})
    candidates = find_direct_patch_candidates(root)
    assert [candidate.relative_path.as_posix() for candidate in candidates] == ["ZZDATA/LANGUAGES/FE_ENGLISH.BIN"]


def test_language_fast_test_status_stock(tmp_path: Path) -> None:
    from championship_diagnostics import inspect_language_fast_test_status
    extracted = tmp_path / "work" / "zzdata_extracted"
    lang_dir = extracted / "ZZDATA" / "LANGUAGES"
    lang_dir.mkdir(parents=True)
    path = lang_dir / "FE_ENGLISH.BIN"
    raw = _language_bytes()
    path.write_bytes(raw)
    path.with_suffix(".BIN.bak").write_bytes(raw)
    status = inspect_language_fast_test_status(path, extracted)
    assert status.state == "stock"
