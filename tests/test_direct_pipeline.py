from __future__ import annotations

import struct
from pathlib import Path

from main import (
    IsoEntry,
    SECTOR_SIZE,
    build_direct_patched_zzdata,
    patch_iso_in_place_copy,
    verify_direct_candidates_in_iso,
    verify_zzdata_archive_in_iso,
)


def _dir_record(name: bytes, extent: int, size: int, flags: int) -> bytes:
    name_len = len(name)
    length = 33 + name_len + (0 if name_len % 2 else 1)
    rec = bytearray(length)
    rec[0] = length
    rec[1] = 0
    struct.pack_into('<I', rec, 2, extent)
    struct.pack_into('>I', rec, 6, extent)
    struct.pack_into('<I', rec, 10, size)
    struct.pack_into('>I', rec, 14, size)
    rec[18:25] = bytes([126, 7, 10, 12, 0, 0, 0])
    rec[25] = flags
    rec[26] = 0
    rec[27] = 0
    struct.pack_into('<H', rec, 28, 1)
    struct.pack_into('>H', rec, 30, 1)
    rec[32] = name_len
    rec[33:33 + name_len] = name
    return bytes(rec)


def _make_minimal_iso(path: Path, zzdata: bytes) -> IsoEntry:
    sectors = 40
    image = bytearray(sectors * SECTOR_SIZE)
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
    records = [
        _dir_record(b'\x00', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'\x01', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'NFSHP2', nfs_lba, SECTOR_SIZE, 0x02),
    ]
    pos = 0
    for rec in records:
        root[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[root_lba * SECTOR_SIZE:(root_lba + 1) * SECTOR_SIZE] = root

    nfs = bytearray(SECTOR_SIZE)
    records = [
        _dir_record(b'\x00', nfs_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'\x01', root_lba, SECTOR_SIZE, 0x02),
        _dir_record(b'ZZDATA.BIN;1', zz_lba, len(zzdata), 0x00),
    ]
    pos = 0
    for rec in records:
        nfs[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[nfs_lba * SECTOR_SIZE:(nfs_lba + 1) * SECTOR_SIZE] = nfs
    image[zz_lba * SECTOR_SIZE:zz_lba * SECTOR_SIZE + len(zzdata)] = zzdata
    path.write_bytes(image)
    return IsoEntry('ZZDATA.BIN', zz_lba, len(zzdata), 0, False)


def test_direct_patch_survives_final_iso_roundtrip(tmp_path: Path) -> None:
    original_file = b'COMP' + bytes(range(64)) * 8
    replacement = bytearray(original_file)
    replacement[20:32] = b'MODIFIED1234'
    replacement = bytes(replacement)

    original_zzdata_bytes = b'HEADER' * 17 + original_file + b'TAIL' * 29
    original_zzdata = tmp_path / 'original_ZZDATA.BIN'
    original_zzdata.write_bytes(original_zzdata_bytes)

    extracted = tmp_path / 'zzdata_extracted' / 'CARS'
    extracted.mkdir(parents=True)
    current = extracted / 'GLOBALB.LZC'
    backup = extracted / 'GLOBALB.LZC.bak'
    current.write_bytes(replacement)
    backup.write_bytes(original_file)

    patched_zzdata = tmp_path / 'build' / 'ZZDATA.BIN'
    logs: list[str] = []
    applied = build_direct_patched_zzdata(
        original_zzdata,
        tmp_path / 'zzdata_extracted',
        patched_zzdata,
        logs.append,
    )
    assert len(applied) == 1
    assert replacement in patched_zzdata.read_bytes()
    assert original_file not in patched_zzdata.read_bytes()

    original_iso = tmp_path / 'clean.iso'
    entry = _make_minimal_iso(original_iso, original_zzdata_bytes)
    output_iso = tmp_path / 'mod.iso'
    patch_iso_in_place_copy(original_iso, output_iso, [(entry, patched_zzdata)], logs.append)

    verify_copy = tmp_path / 'verify' / 'ZZDATA.BIN'
    line = verify_zzdata_archive_in_iso(output_iso, entry, patched_zzdata, verify_copy, logs.append)
    assert line.startswith('PASS full ZZDATA archive')
    assert verify_copy.read_bytes() == patched_zzdata.read_bytes()

    lines = verify_direct_candidates_in_iso(output_iso, entry, applied, logs.append)
    assert len(lines) == 1
    assert lines[0].startswith('PASS CARS')


def test_direct_patch_updates_all_verified_mirrored_zdir_slots(tmp_path: Path) -> None:
    from zzdata_index import nfs_filename_hash

    original = b"MIRRORED-TEXTURE-PACK" + bytes(range(64))
    modified = bytearray(original)
    modified[8:16] = b"UNDERGLO"
    modified = bytes(modified)
    assert len(modified) == len(original)

    first_offset = 2 * SECTOR_SIZE
    second_offset = 7 * SECTOR_SIZE
    archive = bytearray(10 * SECTOR_SIZE)
    archive[first_offset:first_offset + len(original)] = original
    archive[second_offset:second_offset + len(original)] = original
    original_zzdata = tmp_path / "original_ZZDATA.BIN"
    original_zzdata.write_bytes(archive)

    zdir = tmp_path / "ZDIR.BIN"
    path_hash = nfs_filename_hash(r"CARS\TEXTURES.BIN")
    zdir.write_bytes(b"".join((
        struct.pack("<IIi", path_hash, 2, len(original)),
        struct.pack("<IIi", path_hash, 7, len(original)),
    )))

    extracted_root = tmp_path / "zzdata_extracted"
    texture_dir = extracted_root / "ZZDATA" / "CARS"
    texture_dir.mkdir(parents=True)
    current = texture_dir / "TEXTURES.BIN"
    current.write_bytes(modified)
    current.with_suffix(".BIN.bak").write_bytes(original)

    patched_zzdata = tmp_path / "build" / "ZZDATA.BIN"
    logs: list[str] = []
    applied = build_direct_patched_zzdata(
        original_zzdata,
        extracted_root,
        patched_zzdata,
        logs.append,
        original_zdir=zdir,
    )
    assert len(applied) == 2
    assert [offset for _candidate, offset in applied] == [first_offset, second_offset]
    raw = patched_zzdata.read_bytes()
    assert raw[first_offset:first_offset + len(modified)] == modified
    assert raw[second_offset:second_offset + len(modified)] == modified
    assert any("across 2 archive slot(s)" in line for line in logs)
