from pathlib import Path

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from globalb_pair import (
    compare_globalb_pair,
    resolve_globalb_pair_paths,
    save_synchronized_globalb_pair,
)


def test_resolve_canonical_globalb_pair(tmp_path: Path):
    paths = resolve_globalb_pair_paths(tmp_path / "GLOBALB.LZC")
    assert paths.bun == tmp_path / "GLOBALB.BUN"
    assert paths.lzc == tmp_path / "GLOBALB.LZC"


def test_save_synchronized_pair_from_lzc(tmp_path: Path):
    original = (b"HP2-GLOBALB-ORIGINAL-" * 256) + bytes(range(64))
    edited = bytearray(original)
    edited[100:112] = b"FIRETRUCK123"
    edited = bytes(edited)

    bun = tmp_path / "GLOBALB.BUN"
    lzc = tmp_path / "GLOBALB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original))

    report = save_synchronized_globalb_pair(edited, lzc)

    assert report.synchronized
    assert bun.read_bytes() == edited
    assert decompress_lzc_bytes(lzc.read_bytes()) == edited
    assert bun.with_suffix(".BUN.bak").read_bytes() == original
    assert decompress_lzc_bytes(lzc.with_suffix(".LZC.bak").read_bytes()) == original
    assert compare_globalb_pair(report.paths)[0] is True


def test_compare_detects_mismatch(tmp_path: Path):
    payload = b"A" * 4096
    bun = tmp_path / "GLOBALB.BUN"
    lzc = tmp_path / "GLOBALB.LZC"
    bun.write_bytes(payload)
    lzc.write_bytes(build_lzc_bytes(payload))
    bun.write_bytes(b"B" + payload[1:])

    ok, bun_hash, lzc_hash = compare_globalb_pair(resolve_globalb_pair_paths(bun))
    assert ok is False
    assert bun_hash != lzc_hash
