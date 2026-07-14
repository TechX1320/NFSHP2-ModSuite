from __future__ import annotations

import struct
from pathlib import Path

import pytest

from hp2_growing_archive import WorkspaceReplacement, build_growing_hp2_archive
from iso9660_tail_growth import (
    PrimaryIso9660,
    analyze_hp2_tail_growth,
    build_tail_grown_hp2_iso,
)
from zzdata_index import nfs_filename_hash, parse_hp2_zdir

SECTOR = 2048


def _write_at(buffer: bytearray, offset: int, payload: bytes) -> None:
    buffer[offset:offset + len(payload)] = payload


def test_growing_archive_rewrites_offsets_and_preserves_unknown_payloads(tmp_path: Path) -> None:
    original_a = b"A" * 700
    replacement_a = b"GROWN-A" * 500  # 3,500 bytes: grows beyond one sector.
    unknown = bytes(range(256)) * 5
    original_b = b"B" * 1000

    archive = bytearray(8 * SECTOR)
    archive[:SECTOR] = b"PREFIX" + b"\x00" * (SECTOR - 6)
    _write_at(archive, 1 * SECTOR, original_a)
    _write_at(archive, 3 * SECTOR, unknown)
    _write_at(archive, 6 * SECTOR, original_b)

    path_a = r"CARS\OPEL\GEOMETRY.BIN"
    path_unknown = r"__UNKNOWN\DEADBEEF"
    path_b = r"GLOBAL\GLOBALB.BUN"
    zdir_raw = b"".join(
        (
            struct.pack("<IIi", nfs_filename_hash(path_a), 1, len(original_a)),
            # Duplicate metadata record for the exact same payload range.
            struct.pack("<IIi", nfs_filename_hash(path_a), 1, len(original_a)),
            struct.pack("<IIi", nfs_filename_hash(path_unknown), 3, len(unknown)),
            struct.pack("<IIi", nfs_filename_hash(path_b), 6, len(original_b)),
        )
    )
    original_zdir = tmp_path / "ZDIR.BIN"
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zdir.write_bytes(zdir_raw)
    original_zzdata.write_bytes(archive)

    workspace = tmp_path / "zzdata_extracted" / "ZZDATA" / "CARS" / "OPEL"
    workspace.mkdir(parents=True)
    current = workspace / "GEOMETRY.BIN"
    backup = workspace / "GEOMETRY.BIN.bak"
    current.write_bytes(replacement_a)
    backup.write_bytes(original_a)

    output_zdir = tmp_path / "out" / "ZDIR.BIN"
    output_zzdata = tmp_path / "out" / "ZZDATA.BIN"
    result = build_growing_hp2_archive(
        original_zdir=original_zdir,
        original_zzdata=original_zzdata,
        output_zdir=output_zdir,
        output_zzdata=output_zzdata,
        replacements=[
            WorkspaceReplacement(
                relative_path=Path("ZZDATA/CARS/OPEL/GEOMETRY.BIN"),
                current_path=current,
                backup_path=backup,
            )
        ],
    )

    rebuilt_entries = parse_hp2_zdir(output_zdir)
    assert rebuilt_entries[0].local_sector == rebuilt_entries[1].local_sector
    assert rebuilt_entries[0].size == len(replacement_a)
    assert rebuilt_entries[1].size == len(replacement_a)
    assert rebuilt_entries[2].local_sector > 3  # shifted because A grew.
    assert result.growth_bytes > 0

    data = output_zzdata.read_bytes()
    a_offset = rebuilt_entries[0].offset
    unknown_offset = rebuilt_entries[2].offset
    b_offset = rebuilt_entries[3].offset
    assert data[a_offset:a_offset + len(replacement_a)] == replacement_a
    assert data[unknown_offset:unknown_offset + len(unknown)] == unknown
    assert data[b_offset:b_offset + len(original_b)] == original_b
    assert data[:6] == b"PREFIX"


def test_growing_archive_updates_separate_verified_mirrors(tmp_path: Path) -> None:
    original = b"MIRROR" * 100
    replacement = b"NEW-MIRROR" * 400
    archive = bytearray(7 * SECTOR)
    _write_at(archive, 1 * SECTOR, original)
    _write_at(archive, 5 * SECTOR, original)

    path = r"CARS\TEXTURES.BIN"
    original_zdir = tmp_path / "ZDIR.BIN"
    original_zdir.write_bytes(
        struct.pack("<IIi", nfs_filename_hash(path), 1, len(original))
        + struct.pack("<IIi", nfs_filename_hash(path), 5, len(original))
    )
    original_zzdata = tmp_path / "ZZDATA.BIN"
    original_zzdata.write_bytes(archive)

    current = tmp_path / "TEXTURES.BIN"
    backup = tmp_path / "TEXTURES.BIN.bak"
    current.write_bytes(replacement)
    backup.write_bytes(original)

    out_zdir = tmp_path / "new" / "ZDIR.BIN"
    out_zzdata = tmp_path / "new" / "ZZDATA.BIN"
    result = build_growing_hp2_archive(
        original_zdir=original_zdir,
        original_zzdata=original_zzdata,
        output_zdir=out_zdir,
        output_zzdata=out_zzdata,
        replacements=[WorkspaceReplacement(Path("ZZDATA/CARS/TEXTURES.BIN"), current, backup)],
    )
    entries = parse_hp2_zdir(out_zdir)
    assert entries[0].local_sector != entries[1].local_sector
    assert entries[0].size == entries[1].size == len(replacement)
    rebuilt = out_zzdata.read_bytes()
    assert rebuilt[entries[0].offset:entries[0].offset + len(replacement)] == replacement
    assert rebuilt[entries[1].offset:entries[1].offset + len(replacement)] == replacement
    assert result.replaced_physical_ranges == 2


def _both32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _dir_record(name: bytes, lba: int, size: int, flags: int) -> bytes:
    length = 33 + len(name)
    if length % 2:
        length += 1
    rec = bytearray(length)
    rec[0] = length
    rec[1] = 0
    rec[2:10] = _both32(lba)
    rec[10:18] = _both32(size)
    rec[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    rec[25] = flags
    rec[26] = 0
    rec[27] = 0
    rec[28:32] = struct.pack("<H", 1) + struct.pack(">H", 1)
    rec[32] = len(name)
    rec[33:33 + len(name)] = name
    return bytes(rec)


def _make_iso(
    path: Path,
    zdir: bytes,
    zzdata: bytes,
    *,
    trailing_file: bytes | None = None,
    trailing_name: bytes = b"AFTER.BIN;1",
    trailing_flags: int = 0,
) -> None:
    root_lba = 20
    nfs_lba = 21
    zdir_lba = 24
    zz_lba = 26
    zz_alloc = (len(zzdata) + SECTOR - 1) // SECTOR
    trailing_lba = zz_lba + zz_alloc + 1
    sectors = trailing_lba + (2 if trailing_file is not None else 1)
    image = bytearray(sectors * SECTOR)

    pvd = bytearray(SECTOR)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[80:88] = _both32(sectors)
    root_rec = _dir_record(b"\x00", root_lba, SECTOR, 0x02)
    pvd[156:156 + len(root_rec)] = root_rec
    image[16 * SECTOR:17 * SECTOR] = pvd
    term = bytearray(SECTOR)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1
    image[17 * SECTOR:18 * SECTOR] = term

    root = bytearray(SECTOR)
    pos = 0
    for rec in (
        _dir_record(b"\x00", root_lba, SECTOR, 0x02),
        _dir_record(b"\x01", root_lba, SECTOR, 0x02),
        _dir_record(b"NFSHP2", nfs_lba, SECTOR, 0x02),
    ):
        root[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[root_lba * SECTOR:(root_lba + 1) * SECTOR] = root

    nfs = bytearray(SECTOR)
    pos = 0
    records = [
        _dir_record(b"\x00", nfs_lba, SECTOR, 0x02),
        _dir_record(b"\x01", root_lba, SECTOR, 0x02),
        _dir_record(b"ZDIR.BIN;1", zdir_lba, len(zdir), 0),
        _dir_record(b"ZZDATA.BIN;1", zz_lba, len(zzdata), 0),
    ]
    if trailing_file is not None:
        records.append(_dir_record(trailing_name, trailing_lba, len(trailing_file), trailing_flags))
    for rec in records:
        nfs[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[nfs_lba * SECTOR:(nfs_lba + 1) * SECTOR] = nfs
    _write_at(image, zdir_lba * SECTOR, zdir)
    _write_at(image, zz_lba * SECTOR, zzdata)
    if trailing_file is not None:
        _write_at(image, trailing_lba * SECTOR, trailing_file)
    path.write_bytes(image)


def test_tail_growth_iso_updates_directory_size_and_volume(tmp_path: Path) -> None:
    old_payload = b"OLD" * 500
    new_payload = b"NEW-GROWTH" * 900
    zdir = struct.pack("<IIi", 0x12345678, 0, len(new_payload))
    source = tmp_path / "source.iso"
    _make_iso(source, zdir, old_payload)

    rebuilt_zdir = tmp_path / "ZDIR.BIN"
    rebuilt_zzdata = tmp_path / "ZZDATA.BIN"
    rebuilt_zdir.write_bytes(zdir)
    rebuilt_zzdata.write_bytes(new_payload)
    output = tmp_path / "grown.iso"

    analysis = analyze_hp2_tail_growth(source)
    assert analysis.tail_safe is True
    result = build_tail_grown_hp2_iso(
        source_iso=source,
        output_iso=output,
        rebuilt_zdir=rebuilt_zdir,
        rebuilt_zzdata=rebuilt_zzdata,
    )
    assert result.new_zzdata_size == len(new_payload)
    assert result.new_iso_size >= result.old_iso_size

    with PrimaryIso9660(output) as iso:
        entry = iso.find("NFSHP2/ZZDATA.BIN")
        assert entry.size == len(new_payload)
        with output.open("rb") as stream:
            stream.seek(entry.offset)
            assert stream.read(len(new_payload)) == new_payload
        assert iso.volume_space_sectors * SECTOR <= output.stat().st_size


def test_tail_growth_relocates_regular_file_after_zzdata(tmp_path: Path) -> None:
    zdir = struct.pack("<IIi", 0x12345678, 0, 5000)
    source = tmp_path / "relocate.iso"
    original_tail = b"AFTER-ORIGINAL"
    _make_iso(source, zdir, b"Z" * 100, trailing_file=original_tail)
    analysis = analyze_hp2_tail_growth(source)
    assert analysis.tail_safe is False
    assert analysis.relocation_safe is True
    original_entry = next(item for item in analysis.blockers if item.path == "NFSHP2/AFTER.BIN")

    rebuilt_zdir = tmp_path / "ZDIR.BIN"
    rebuilt_zzdata = tmp_path / "ZZDATA.BIN"
    rebuilt_zdir.write_bytes(zdir)
    rebuilt_zzdata.write_bytes(b"G" * 5000)
    output = tmp_path / "relocated.iso"
    result = build_tail_grown_hp2_iso(
        source_iso=source,
        output_iso=output,
        rebuilt_zdir=rebuilt_zdir,
        rebuilt_zzdata=rebuilt_zzdata,
    )
    assert result.strategy == "relocate_regular_tail_files"
    assert len(result.relocated_extents) == 1

    with PrimaryIso9660(output) as iso:
        moved = iso.find("NFSHP2/AFTER.BIN")
        assert moved.extent_lba > original_entry.extent_lba
        with output.open("rb") as stream:
            stream.seek(moved.offset)
            assert stream.read(len(original_tail)) == original_tail


def test_tail_growth_uses_replacement_for_relocated_file(tmp_path: Path) -> None:
    zdir = struct.pack("<IIi", 0x12345678, 0, 6000)
    source = tmp_path / "relocate-replacement.iso"
    original_tail = b"OLD-SLUS-DATA"
    replacement_tail = b"NEW-SLUS-DATA"
    assert len(original_tail) == len(replacement_tail)
    _make_iso(
        source,
        zdir,
        b"Z" * 100,
        trailing_file=original_tail,
        trailing_name=b"SLUS_203.62;1",
    )
    rebuilt_zdir = tmp_path / "ZDIR.BIN"
    rebuilt_zzdata = tmp_path / "ZZDATA.BIN"
    replacement = tmp_path / "SLUS_203.62"
    rebuilt_zdir.write_bytes(zdir)
    rebuilt_zzdata.write_bytes(b"G" * 6000)
    replacement.write_bytes(replacement_tail)
    output = tmp_path / "relocated-replacement.iso"
    result = build_tail_grown_hp2_iso(
        source_iso=source,
        output_iso=output,
        rebuilt_zdir=rebuilt_zdir,
        rebuilt_zzdata=rebuilt_zzdata,
        extra_replacements=[("NFSHP2/SLUS_203.62", replacement)],
    )
    assert result.relocated_extents
    with PrimaryIso9660(output) as iso:
        moved = iso.find("NFSHP2/SLUS_203.62")
        with output.open("rb") as stream:
            stream.seek(moved.offset)
            assert stream.read(len(replacement_tail)) == replacement_tail


def test_tail_growth_refuses_directory_relocation(tmp_path: Path) -> None:
    zdir = struct.pack("<IIi", 0x12345678, 0, 5000)
    source = tmp_path / "unsafe-directory.iso"
    _make_iso(
        source,
        zdir,
        b"Z" * 100,
        trailing_file=b"\x00" * SECTOR,
        trailing_name=b"LATE_DIR",
        trailing_flags=0x02,
    )
    analysis = analyze_hp2_tail_growth(source)
    assert analysis.tail_safe is False
    assert analysis.relocation_safe is False
    assert "Directory extent" in analysis.relocation_reason

    rebuilt_zdir = tmp_path / "ZDIR.BIN"
    rebuilt_zzdata = tmp_path / "ZZDATA.BIN"
    rebuilt_zdir.write_bytes(zdir)
    rebuilt_zzdata.write_bytes(b"G" * 5000)
    with pytest.raises(RuntimeError, match="Directory extent"):
        build_tail_grown_hp2_iso(
            source_iso=source,
            output_iso=tmp_path / "nope.iso",
            rebuilt_zdir=rebuilt_zdir,
            rebuilt_zzdata=rebuilt_zzdata,
        )


def _make_hp2_like_tail_iso(
    path: Path,
    zdir: bytes,
    zzdata: bytes,
    *,
    slus: bytes,
    system_cnf: bytes,
) -> None:
    """Create the relevant retail ordering: ZZDATA, then SLUS, then SYSTEM.CNF."""

    root_lba = 20
    nfs_lba = 21
    zdir_lba = 24
    zz_lba = 26
    zz_alloc = (len(zzdata) + SECTOR - 1) // SECTOR
    slus_lba = zz_lba + zz_alloc
    slus_alloc = (len(slus) + SECTOR - 1) // SECTOR
    system_lba = slus_lba + slus_alloc
    sectors = system_lba + 1
    image = bytearray(sectors * SECTOR)

    pvd = bytearray(SECTOR)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[80:88] = _both32(sectors)
    root_rec = _dir_record(b"\x00", root_lba, SECTOR, 0x02)
    pvd[156:156 + len(root_rec)] = root_rec
    image[16 * SECTOR:17 * SECTOR] = pvd
    term = bytearray(SECTOR)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1
    image[17 * SECTOR:18 * SECTOR] = term

    root = bytearray(SECTOR)
    pos = 0
    for rec in (
        _dir_record(b"\x00", root_lba, SECTOR, 0x02),
        _dir_record(b"\x01", root_lba, SECTOR, 0x02),
        _dir_record(b"NFSHP2", nfs_lba, SECTOR, 0x02),
        _dir_record(b"SLUS_203.62;1", slus_lba, len(slus), 0),
        _dir_record(b"SYSTEM.CNF;1", system_lba, len(system_cnf), 0),
    ):
        root[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[root_lba * SECTOR:(root_lba + 1) * SECTOR] = root

    nfs = bytearray(SECTOR)
    pos = 0
    for rec in (
        _dir_record(b"\x00", nfs_lba, SECTOR, 0x02),
        _dir_record(b"\x01", root_lba, SECTOR, 0x02),
        _dir_record(b"ZDIR.BIN;1", zdir_lba, len(zdir), 0),
        _dir_record(b"ZZDATA.BIN;1", zz_lba, len(zzdata), 0),
    ):
        nfs[pos:pos + len(rec)] = rec
        pos += len(rec)
    image[nfs_lba * SECTOR:(nfs_lba + 1) * SECTOR] = nfs

    _write_at(image, zdir_lba * SECTOR, zdir)
    _write_at(image, zz_lba * SECTOR, zzdata)
    _write_at(image, slus_lba * SECTOR, slus)
    _write_at(image, system_lba * SECTOR, system_cnf)
    path.write_bytes(image)


def test_retail_hp2_tail_layout_relocates_slus_and_system_cnf(tmp_path: Path) -> None:
    source = tmp_path / "hp2-layout.iso"
    old_zz = b"Z" * 3000
    new_zz = b"G" * 11000
    slus = b"S" * 3000
    patched_slus = b"P" * len(slus)
    system_cnf = b"BOOT2 = cdrom0:\\SLUS_203.62;1\r\nVER = 1.00\r\nVMODE = NTSC\r\n"
    zdir = struct.pack("<IIi", 0x12345678, 0, len(new_zz))
    _make_hp2_like_tail_iso(source, zdir, old_zz, slus=slus, system_cnf=system_cnf)

    analysis = analyze_hp2_tail_growth(source)
    assert analysis.tail_safe is False
    assert analysis.relocation_safe is True
    assert [item.path for item in analysis.blockers] == ["SLUS_203.62", "SYSTEM.CNF"]

    rebuilt_zdir = tmp_path / "ZDIR.BIN"
    rebuilt_zzdata = tmp_path / "ZZDATA.BIN"
    replacement_slus = tmp_path / "SLUS_203.62"
    rebuilt_zdir.write_bytes(zdir)
    rebuilt_zzdata.write_bytes(new_zz)
    replacement_slus.write_bytes(patched_slus)
    output = tmp_path / "hp2-layout-grown.iso"

    result = build_tail_grown_hp2_iso(
        source_iso=source,
        output_iso=output,
        rebuilt_zdir=rebuilt_zdir,
        rebuilt_zzdata=rebuilt_zzdata,
        extra_replacements=[("SLUS_203.62", replacement_slus)],
    )
    assert result.strategy == "relocate_regular_tail_files"
    assert len(result.relocated_extents) == 2

    with PrimaryIso9660(source) as original_tree:
        old_zz_entry = original_tree.find("NFSHP2/ZZDATA.BIN")
        old_slus_entry = original_tree.find("SLUS_203.62")
    with PrimaryIso9660(output) as rebuilt_tree:
        new_zz_entry = rebuilt_tree.find("NFSHP2/ZZDATA.BIN")
        new_slus_entry = rebuilt_tree.find("SLUS_203.62")
        new_system_entry = rebuilt_tree.find("SYSTEM.CNF")
        assert new_zz_entry.extent_lba == old_zz_entry.extent_lba
        assert new_zz_entry.size == len(new_zz)
        assert new_slus_entry.extent_lba > old_slus_entry.extent_lba
        assert new_system_entry.extent_lba > new_slus_entry.extent_lba
        with output.open("rb") as stream:
            stream.seek(new_slus_entry.offset)
            assert stream.read(len(patched_slus)) == patched_slus
            stream.seek(new_system_entry.offset)
            assert stream.read(len(system_cnf)) == system_cnf
