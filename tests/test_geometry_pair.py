from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from ea_comp_lzc import decompress_lzc_bytes
from geometry_pair import inspect_geometry_pair, save_geometry_pair


SOURCE_LZC = fixture_path('GEOMETRY(5).LZC')
SOURCE_BIN = fixture_path('GEOMETRY(6).BIN')


def _require_fixture():
    if not SOURCE_LZC.exists() or not SOURCE_BIN.exists():
        pytest.skip('uploaded Vauxhall geometry pair is unavailable')


def test_uploaded_geometry_pair_is_synchronized():
    _require_fixture()
    status = inspect_geometry_pair(SOURCE_LZC, SOURCE_BIN)
    assert status.synchronized
    assert status.decoded_size == SOURCE_BIN.stat().st_size
    assert status.decoded_sha256 == status.bin_sha256


def test_geometry_pair_save_writes_both_and_preserves_lzc_slot(tmp_path):
    _require_fixture()
    lzc = tmp_path / 'GEOMETRY.LZC'
    bin_path = tmp_path / 'GEOMETRY.BIN'
    lzc.write_bytes(SOURCE_LZC.read_bytes())
    bin_path.write_bytes(SOURCE_BIN.read_bytes())
    decoded = bytearray(bin_path.read_bytes())
    # Use a header byte known to be outside the model identity strings for a
    # deterministic pair-sync test. The parser need not accept this artificial
    # edit; the save layer must preserve the requested decoded bytes exactly.
    decoded[0x10] ^= 0x01
    result = save_geometry_pair(
        decoded_data=bytes(decoded),
        lzc_path=lzc,
        bin_path=bin_path,
        template_lzc=SOURCE_LZC.read_bytes(),
        preserve_lzc_size=True,
    )
    assert result.lzc_size == SOURCE_LZC.stat().st_size
    assert bin_path.read_bytes() == bytes(decoded)
    assert decompress_lzc_bytes(lzc.read_bytes()) == bin_path.read_bytes()
    assert lzc.with_suffix('.LZC.bak').read_bytes() == SOURCE_LZC.read_bytes()
    assert bin_path.with_suffix('.BIN.bak').read_bytes() == SOURCE_BIN.read_bytes()


def test_geometry_pair_save_creates_missing_bin(tmp_path):
    _require_fixture()
    lzc = tmp_path / 'GEOMETRY.LZC'
    lzc.write_bytes(SOURCE_LZC.read_bytes())
    result = save_geometry_pair(
        decoded_data=SOURCE_BIN.read_bytes(),
        lzc_path=lzc,
        bin_path=None,
        template_lzc=SOURCE_LZC.read_bytes(),
        preserve_lzc_size=True,
    )
    assert result.created_bin
    assert result.bin_path.name == 'GEOMETRY.BIN'
    assert result.bin_path.read_bytes() == SOURCE_BIN.read_bytes()
    assert inspect_geometry_pair(result.lzc_path, result.bin_path).synchronized


def test_mismatch_is_detected(tmp_path):
    _require_fixture()
    lzc = tmp_path / 'GEOMETRY.LZC'
    bin_path = tmp_path / 'GEOMETRY.BIN'
    lzc.write_bytes(SOURCE_LZC.read_bytes())
    broken = bytearray(SOURCE_BIN.read_bytes())
    broken[-1] ^= 0xFF
    bin_path.write_bytes(broken)
    status = inspect_geometry_pair(lzc, bin_path)
    assert not status.synchronized
    assert 'does not match' in status.detail


def test_geometry_pair_save_rolls_back_both_files_when_second_replace_fails(tmp_path, monkeypatch):
    _require_fixture()
    import geometry_pair

    lzc = tmp_path / 'GEOMETRY.LZC'
    bin_path = tmp_path / 'GEOMETRY.BIN'
    original_lzc = SOURCE_LZC.read_bytes()
    original_bin = SOURCE_BIN.read_bytes()
    lzc.write_bytes(original_lzc)
    bin_path.write_bytes(original_bin)
    edited = bytearray(original_bin)
    edited[0x20] ^= 0x01

    real_replace = geometry_pair.os.replace
    calls = 0

    def fail_second_replace(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('simulated second-file write failure')
        return real_replace(source, destination)

    monkeypatch.setattr(geometry_pair.os, 'replace', fail_second_replace)
    with pytest.raises(OSError, match='simulated second-file write failure'):
        save_geometry_pair(
            decoded_data=bytes(edited),
            lzc_path=lzc,
            bin_path=bin_path,
            template_lzc=original_lzc,
            preserve_lzc_size=True,
        )

    assert lzc.read_bytes() == original_lzc
    assert bin_path.read_bytes() == original_bin
    assert inspect_geometry_pair(lzc, bin_path).synchronized
