from __future__ import annotations

import json
import struct

import pytest
from pathlib import Path

from zzdata_index import nfs_filename_hash

from main import FAST_MANIFEST_FORMAT_VERSION, IsoEntry, SECTOR_SIZE, patch_fast_test_iso


def _dir_record(name: bytes, extent: int, size: int, flags: int) -> bytes:
    name_len = len(name)
    length = 33 + name_len + (0 if name_len % 2 else 1)
    rec = bytearray(length)
    rec[0] = length
    struct.pack_into('<I', rec, 2, extent)
    struct.pack_into('>I', rec, 6, extent)
    struct.pack_into('<I', rec, 10, size)
    struct.pack_into('>I', rec, 14, size)
    rec[18:25] = bytes([126, 7, 10, 12, 0, 0, 0])
    rec[25] = flags
    struct.pack_into('<H', rec, 28, 1)
    struct.pack_into('>H', rec, 30, 1)
    rec[32] = name_len
    rec[33:33 + name_len] = name
    return bytes(rec)


def _make_minimal_iso(path: Path, zzdata: bytes) -> IsoEntry:
    image = bytearray(40 * SECTOR_SIZE)
    root_lba = 20
    nfs_lba = 21
    zz_lba = 22

    root_rec = _dir_record(b'\x00', root_lba, SECTOR_SIZE, 0x02)
    pvd = memoryview(image)[16 * SECTOR_SIZE:17 * SECTOR_SIZE]
    pvd[0] = 1
    pvd[1:6] = b'CD001'
    pvd[6] = 1
    pvd[156:156 + len(root_rec)] = root_rec

    term = memoryview(image)[17 * SECTOR_SIZE:18 * SECTOR_SIZE]
    term[0] = 255
    term[1:6] = b'CD001'
    term[6] = 1

    root = bytearray(SECTOR_SIZE)
    pos = 0
    for rec in (
        _dir_record(b'\x00', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'\x01', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'NFSHP2', nfs_lba, SECTOR_SIZE, 0x02),
    ):
        root[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[root_lba * SECTOR_SIZE:(root_lba + 1) * SECTOR_SIZE] = root

    nfs = bytearray(SECTOR_SIZE)
    pos = 0
    for rec in (
        _dir_record(b'\x00', nfs_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'\x01', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'ZZDATA.BIN;1', zz_lba, len(zzdata), 0x00),
    ):
        nfs[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[nfs_lba * SECTOR_SIZE:(nfs_lba + 1) * SECTOR_SIZE] = nfs
    image[zz_lba * SECTOR_SIZE:zz_lba * SECTOR_SIZE + len(zzdata)] = zzdata
    path.write_bytes(image)
    return IsoEntry('ZZDATA.BIN', zz_lba, len(zzdata), 0, False)


def test_fast_iso_creates_once_then_updates_in_place(tmp_path: Path) -> None:
    original_file = b'COMP' + bytes(range(64)) * 8
    first = bytearray(original_file)
    first[24:36] = b'FIRST_CHANGE'
    first = bytes(first)

    second = bytearray(original_file)
    second[24:36] = b'NEXT_CHANGE!'
    second = bytes(second)
    assert len(first) == len(original_file) == len(second)

    prefix = b'HEADER' * 31
    original_zzdata_bytes = prefix + original_file + b'TAIL' * 23
    original_zzdata = tmp_path / 'ZZDATA.BIN'
    original_zzdata.write_bytes(original_zzdata_bytes)

    root = tmp_path / 'zzdata_extracted' / 'GLOBAL'
    root.mkdir(parents=True)
    current = root / 'GLOBALB.LZC'
    backup = root / 'GLOBALB.LZC.bak'
    current.write_bytes(first)
    backup.write_bytes(original_file)

    source_iso = tmp_path / 'game.iso'
    entry = _make_minimal_iso(source_iso, original_zzdata_bytes)
    fast_iso = tmp_path / 'game_FAST_TEST.iso'
    manifest = tmp_path / 'build' / 'FAST_TEST_MANIFEST.json'
    report = tmp_path / 'build' / 'FAST_TEST_REPORT.txt'
    logs: list[str] = []

    first_result = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, entry,
        tmp_path / 'zzdata_extracted', manifest, report, logs.append,
    )
    assert first_result.created_new_copy is True
    assert first_result.patched_count == 1
    absolute = entry.extent_lba * SECTOR_SIZE + len(prefix)
    with fast_iso.open('rb') as fh:
        fh.seek(absolute)
        assert fh.read(len(first)) == first

    manifest_data = json.loads(manifest.read_text(encoding='utf-8'))
    cached = manifest_data['offsets']['GLOBAL/GLOBALB.LZC']['zzdata_offsets']
    assert cached == [len(prefix)]

    current.write_bytes(second)
    second_result = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, entry,
        tmp_path / 'zzdata_extracted', manifest, report, logs.append,
    )
    assert second_result.created_new_copy is False
    assert second_result.patched_count == 1
    with fast_iso.open('rb') as fh:
        fh.seek(absolute)
        assert fh.read(len(second)) == second

    assert 'Mode: UPDATED IN PLACE' in report.read_text(encoding='utf-8')
    assert source_iso.read_bytes() != fast_iso.read_bytes()

    # Reverting the workspace file to its .bak must also restore the reusable ISO.
    current.write_bytes(original_file)
    revert_result = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, entry,
        tmp_path / 'zzdata_extracted', manifest, report, logs.append,
    )
    assert revert_result.created_new_copy is False
    assert revert_result.patched_count == 1
    with fast_iso.open('rb') as fh:
        fh.seek(absolute)
        assert fh.read(len(original_file)) == original_file
    assert source_iso.read_bytes() == fast_iso.read_bytes()

    with pytest.raises(RuntimeError, match='no saved changes'):
        patch_fast_test_iso(
            source_iso, fast_iso, original_zzdata, entry,
            tmp_path / 'zzdata_extracted', manifest, report, logs.append,
        )


def test_fast_iso_can_patch_and_restore_slus_without_zzdata_changes(tmp_path: Path) -> None:
    zzdata = b"ORIGINAL_ZZDATA"
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(zzdata)
    source_iso = tmp_path / "game.iso"
    zz_entry = _make_minimal_iso(source_iso, zzdata)

    slus_original = b"SLUS-STOCK-" + bytes(range(32))
    slus_patched = bytearray(slus_original)
    slus_patched[6:11] = b"PATCH"
    slus_patched = bytes(slus_patched)
    slus_lba = 24
    with source_iso.open("r+b") as fh:
        fh.seek(slus_lba * SECTOR_SIZE)
        fh.write(slus_original)
    slus_entry = IsoEntry("SLUS_203.62", slus_lba, len(slus_original), 0, False)

    extracted = tmp_path / "zzdata_extracted"
    extracted.mkdir()
    archives = tmp_path / "iso_archives"
    archives.mkdir()
    slus_path = archives / "SLUS_203.62"
    slus_backup = archives / "SLUS_203.62.bak"
    slus_path.write_bytes(slus_patched)
    slus_backup.write_bytes(slus_original)

    fast_iso = tmp_path / "game_FAST_TEST.iso"
    manifest = tmp_path / "build" / "FAST_TEST_MANIFEST.json"
    report = tmp_path / "build" / "FAST_TEST_REPORT.txt"

    first = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, zz_entry, extracted, manifest, report,
        lambda _msg: None, slus_entry=slus_entry, slus_path=slus_path,
    )
    assert first.patched_count == 1
    with fast_iso.open("rb") as fh:
        fh.seek(slus_lba * SECTOR_SIZE)
        assert fh.read(len(slus_patched)) == slus_patched

    # Restoring the workspace executable must also restore the existing Fast ISO.
    slus_path.write_bytes(slus_original)
    restored = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, zz_entry, extracted, manifest, report,
        lambda _msg: None, slus_entry=slus_entry, slus_path=slus_path,
    )
    assert restored.patched_count == 1
    with fast_iso.open("rb") as fh:
        fh.seek(slus_lba * SECTOR_SIZE)
        assert fh.read(len(slus_original)) == slus_original

    with pytest.raises(RuntimeError, match="no saved changes"):
        patch_fast_test_iso(
            source_iso, fast_iso, original_zzdata, zz_entry, extracted, manifest, report,
            lambda _msg: None, slus_entry=slus_entry, slus_path=slus_path,
        )


def test_fast_iso_uses_zdir_to_patch_one_of_duplicate_texture_payloads(tmp_path: Path) -> None:
    original = b"TEXTURE" + bytes(range(64)) * 2
    modified = bytearray(original)
    modified[10:18] = b"UNDERGLO"
    modified = bytes(modified)
    assert len(modified) == len(original)

    archive = bytearray(5 * SECTOR_SIZE)
    archive[SECTOR_SIZE:SECTOR_SIZE + len(original)] = original
    target_offset = 3 * SECTOR_SIZE
    archive[target_offset:target_offset + len(original)] = original
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(archive)

    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(b"".join((
        struct.pack("<IIi", nfs_filename_hash(r"CARS\OPEL\TEXTURES.BIN"), 1, len(original)),
        struct.pack("<IIi", nfs_filename_hash(r"CARS\VAUXHALL\TEXTURES.BIN"), 3, len(original)),
    )))

    extracted = tmp_path / "zzdata_extracted"
    texture_dir = extracted / "ZZDATA" / "CARS" / "VAUXHALL"
    texture_dir.mkdir(parents=True)
    current = texture_dir / "TEXTURES.BIN"
    current.write_bytes(modified)
    current.with_suffix(".BIN.bak").write_bytes(original)

    source_iso = tmp_path / "game.iso"
    entry = _make_minimal_iso(source_iso, bytes(archive))
    fast_iso = tmp_path / "game_FAST_TEST.iso"
    manifest = tmp_path / "build" / "FAST_TEST_MANIFEST.json"
    report = tmp_path / "build" / "FAST_TEST_REPORT.txt"

    result = patch_fast_test_iso(
        source_iso, fast_iso, original_zzdata, entry, extracted, manifest, report,
        lambda _message: None, original_zdir=zdir,
    )
    assert result.patched_count == 1

    zzdata_base = entry.extent_lba * SECTOR_SIZE
    with fast_iso.open("rb") as stream:
        stream.seek(zzdata_base + SECTOR_SIZE)
        assert stream.read(len(original)) == original
        stream.seek(zzdata_base + target_offset)
        assert stream.read(len(modified)) == modified

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["format_version"] == FAST_MANIFEST_FORMAT_VERSION
    cached = data["offsets"]["ZZDATA/CARS/VAUXHALL/TEXTURES.BIN"]
    assert cached["zzdata_offsets"] == [target_offset]
    assert cached["resolution_method"] == "zdir-path-hash"
    assert cached["archive_path"] == r"CARS\VAUXHALL\TEXTURES.BIN"


def test_fast_iso_patches_every_verified_mirror_for_duplicate_zdir_path(tmp_path: Path) -> None:
    original = b"CARTEXTURES" + bytes(range(128)) * 2
    modified = bytearray(original)
    modified[40:52] = b"REDUNDERGLOW"
    modified = bytes(modified)
    assert len(modified) == len(original)

    archive = bytearray(9 * SECTOR_SIZE)
    first_offset = 1 * SECTOR_SIZE
    second_offset = 7 * SECTOR_SIZE
    archive[first_offset:first_offset + len(original)] = original
    archive[second_offset:second_offset + len(original)] = original
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(archive)

    path_hash = nfs_filename_hash(r"CARS\TEXTURES.BIN")
    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(b"".join((
        struct.pack("<IIi", path_hash, 1, len(original)),
        struct.pack("<IIi", path_hash, 7, len(original)),
    )))

    extracted = tmp_path / "zzdata_extracted"
    texture_dir = extracted / "ZZDATA" / "CARS"
    texture_dir.mkdir(parents=True)
    current = texture_dir / "TEXTURES.BIN"
    current.write_bytes(modified)
    current.with_suffix(".BIN.bak").write_bytes(original)

    source_iso = tmp_path / "game.iso"
    entry = _make_minimal_iso(source_iso, bytes(archive))
    fast_iso = tmp_path / "game_FAST_TEST.iso"
    manifest = tmp_path / "build" / "FAST_TEST_MANIFEST.json"
    report = tmp_path / "build" / "FAST_TEST_REPORT.txt"
    logs: list[str] = []

    result = patch_fast_test_iso(
        source_iso,
        fast_iso,
        original_zzdata,
        entry,
        extracted,
        manifest,
        report,
        logs.append,
        original_zdir=zdir,
    )
    assert result.patched_count == 1

    zzdata_base = entry.extent_lba * SECTOR_SIZE
    with fast_iso.open("rb") as stream:
        for zz_offset in (first_offset, second_offset):
            stream.seek(zzdata_base + zz_offset)
            assert stream.read(len(modified)) == modified

    data = json.loads(manifest.read_text(encoding="utf-8"))
    cached = data["offsets"]["ZZDATA/CARS/TEXTURES.BIN"]
    assert cached["zzdata_offsets"] == [first_offset, second_offset]
    assert cached["resolution_method"] == "zdir-verified-mirrors"
    assert cached["mirror_count"] == 2
    assert cached["zdir_indices"] == [0, 1]
    assert "mirror_slots=2" in report.read_text(encoding="utf-8")

    # Restoring the workspace file must restore both mirrors in the reusable ISO.
    current.write_bytes(original)
    restored = patch_fast_test_iso(
        source_iso,
        fast_iso,
        original_zzdata,
        entry,
        extracted,
        manifest,
        report,
        logs.append,
        original_zdir=zdir,
    )
    assert restored.patched_count == 1
    with fast_iso.open("rb") as stream:
        for zz_offset in (first_offset, second_offset):
            stream.seek(zzdata_base + zz_offset)
            assert stream.read(len(original)) == original
    assert any("every verified slot" in line for line in logs)


def test_fast_iso_patches_synchronized_frontb_lzc_and_bun(tmp_path: Path) -> None:
    from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes

    decoded_original = (b"FRONTB-CAMPAIGN-DATA-" * 80)[:1400]
    decoded_modified = bytearray(decoded_original)
    decoded_modified[333] ^= 0x1F
    decoded_modified = bytes(decoded_modified)

    original_lzc = build_lzc_bytes(decoded_original) + b"\0" * 512
    modified_lzc = build_lzc_bytes(
        decoded_modified,
        template=original_lzc,
        preserve_template_size=True,
        max_chain=16,
    )
    assert len(modified_lzc) == len(original_lzc)
    assert decompress_lzc_bytes(modified_lzc) == decoded_modified

    archive = bytearray(8 * SECTOR_SIZE)
    lzc_offset = 1 * SECTOR_SIZE
    bun_offset = 4 * SECTOR_SIZE
    archive[lzc_offset:lzc_offset + len(original_lzc)] = original_lzc
    archive[bun_offset:bun_offset + len(decoded_original)] = decoded_original
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(archive)

    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(b"".join((
        struct.pack("<IIi", nfs_filename_hash(r"FRONTEND\FRONTB.LZC"), 1, len(original_lzc)),
        struct.pack("<IIi", nfs_filename_hash(r"FRONTEND\FRONTB.BUN"), 4, len(decoded_original)),
    )))

    extracted = tmp_path / "zzdata_extracted"
    front = extracted / "ZZDATA" / "FRONTEND"
    front.mkdir(parents=True)
    lzc = front / "FRONTB.LZC"
    bun = front / "FRONTB.BUN"
    lzc.write_bytes(modified_lzc)
    bun.write_bytes(decoded_modified)
    lzc.with_suffix(".LZC.bak").write_bytes(original_lzc)
    bun.with_suffix(".BUN.bak").write_bytes(decoded_original)

    source_iso = tmp_path / "game.iso"
    entry = _make_minimal_iso(source_iso, bytes(archive))
    fast_iso = tmp_path / "game_FAST_TEST.iso"
    manifest = tmp_path / "build" / "FAST_TEST_MANIFEST.json"
    report = tmp_path / "build" / "FAST_TEST_REPORT.txt"
    logs: list[str] = []

    result = patch_fast_test_iso(
        source_iso,
        fast_iso,
        original_zzdata,
        entry,
        extracted,
        manifest,
        report,
        logs.append,
        original_zdir=zdir,
    )
    assert result.patched_count == 2
    base = entry.extent_lba * SECTOR_SIZE
    with fast_iso.open("rb") as handle:
        handle.seek(base + lzc_offset)
        assert handle.read(len(modified_lzc)) == modified_lzc
        handle.seek(base + bun_offset)
        assert handle.read(len(decoded_modified)) == decoded_modified

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["last_written"]["ZZDATA/FRONTEND/FRONTB.LZC"]["current_sha256"]
    assert data["last_written"]["ZZDATA/FRONTEND/FRONTB.BUN"]["current_sha256"]
    assert any("PASS FRONTB pair synchronized" in line for line in logs)


def test_fast_iso_rejects_desynchronized_frontb_pair(tmp_path: Path) -> None:
    from ea_comp_lzc import build_lzc_bytes

    decoded = b"A" * 512
    lzc_bytes = build_lzc_bytes(decoded) + b"\0" * 128
    extracted = tmp_path / "zzdata_extracted"
    front = extracted / "ZZDATA" / "FRONTEND"
    front.mkdir(parents=True)
    lzc = front / "FRONTB.LZC"
    bun = front / "FRONTB.BUN"
    lzc.write_bytes(lzc_bytes)
    bun.write_bytes(b"B" * 512)
    lzc.with_suffix(".LZC.bak").write_bytes(lzc_bytes)
    bun.with_suffix(".BUN.bak").write_bytes(decoded)

    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(lzc_bytes + decoded)
    source_iso = tmp_path / "game.iso"
    entry = _make_minimal_iso(source_iso, original_zzdata.read_bytes())

    with pytest.raises(RuntimeError, match="FRONTB synchronization check failed"):
        patch_fast_test_iso(
            source_iso,
            tmp_path / "game_FAST_TEST.iso",
            original_zzdata,
            entry,
            extracted,
            tmp_path / "build" / "FAST_TEST_MANIFEST.json",
            tmp_path / "build" / "FAST_TEST_REPORT.txt",
            lambda _message: None,
        )
