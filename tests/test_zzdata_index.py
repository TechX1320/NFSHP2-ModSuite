from __future__ import annotations

import struct
from pathlib import Path

from zzdata_index import (
    nfs_filename_hash,
    normalize_archive_path,
    parse_hp2_zdir_bytes,
    resolve_zdir_entry,
)


def test_known_diablo_hashes_match_recovered_archive_names() -> None:
    assert nfs_filename_hash(r"CARS\DIABLO\GEOMETRY.BIN") == 0xCA52719E
    assert nfs_filename_hash(r"CARS\DIABLO\GEOMETRY.LZC") == 0xCA529E4E
    assert normalize_archive_path(Path("ZZDATA/CARS/DIABLO/GEOMETRY.BIN")) == r"CARS\DIABLO\GEOMETRY.BIN"


def test_zdir_resolves_path_when_payload_is_duplicated(tmp_path: Path) -> None:
    payload = b"SAME-CAR-TEXTURE-PAYLOAD"
    archive = bytearray(5 * 2048)
    archive[1 * 2048:1 * 2048 + len(payload)] = payload
    archive[3 * 2048:3 * 2048 + len(payload)] = payload
    zzdata = tmp_path / "ZZDATA.BIN"
    zzdata.write_bytes(archive)

    zdir_raw = b"".join(
        (
            struct.pack("<IIi", nfs_filename_hash(r"CARS\OPEL\TEXTURES.BIN"), 1, len(payload)),
            struct.pack("<IIi", nfs_filename_hash(r"CARS\VAUXHALL\TEXTURES.BIN"), 3, len(payload)),
        )
    )
    entries = parse_hp2_zdir_bytes(zdir_raw)
    assert len(entries) == 2
    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(zdir_raw)

    resolved = resolve_zdir_entry(
        zdir_path=zdir,
        zzdata_path=zzdata,
        extracted_relative_path=Path("ZZDATA/CARS/VAUXHALL/TEXTURES.BIN"),
        expected_bytes=payload,
    )
    assert resolved.zzdata_offset == 3 * 2048
    assert resolved.zdir_index == 1
    assert resolved.archive_path == r"CARS\VAUXHALL\TEXTURES.BIN"


def test_zdir_returns_all_verified_mirrored_slots(tmp_path: Path) -> None:
    from zzdata_index import resolve_zdir_entries

    payload = b"GLOBAL-CAR-TEXTURE-PACK" * 4
    archive = bytearray(8 * 2048)
    archive[1 * 2048:1 * 2048 + len(payload)] = payload
    archive[6 * 2048:6 * 2048 + len(payload)] = payload
    zzdata = tmp_path / "ZZDATA.BIN"
    zzdata.write_bytes(archive)

    path = r"CARS\TEXTURES.BIN"
    path_hash = nfs_filename_hash(path)
    zdir_raw = b"".join(
        (
            struct.pack("<IIi", path_hash, 1, len(payload)),
            struct.pack("<IIi", path_hash, 6, len(payload)),
        )
    )
    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(zdir_raw)

    logs: list[str] = []
    resolved = resolve_zdir_entries(
        zdir_path=zdir,
        zzdata_path=zzdata,
        extracted_relative_path=Path("ZZDATA/CARS/TEXTURES.BIN"),
        expected_bytes=payload,
        log=logs.append,
    )

    assert [item.zzdata_offset for item in resolved] == [1 * 2048, 6 * 2048]
    assert [item.zdir_index for item in resolved] == [0, 1]
    assert all(item.method == "zdir-verified-mirrors" for item in resolved)
    assert any("every verified slot" in line for line in logs)


def test_zdir_collapses_duplicate_records_for_same_physical_range(tmp_path: Path) -> None:
    from zzdata_index import resolve_zdir_entries

    payload = b"ONE-PHYSICAL-SLOT"
    archive = bytearray(3 * 2048)
    archive[2048:2048 + len(payload)] = payload
    zzdata = tmp_path / "ZZDATA.BIN"
    zzdata.write_bytes(archive)

    path_hash = nfs_filename_hash(r"CARS\TEXTURES.BIN")
    zdir = tmp_path / "ZDIR.BIN"
    zdir.write_bytes(b"".join((
        struct.pack("<IIi", path_hash, 1, len(payload)),
        struct.pack("<IIi", path_hash, 1, len(payload)),
    )))

    resolved = resolve_zdir_entries(
        zdir_path=zdir,
        zzdata_path=zzdata,
        extracted_relative_path=Path("ZZDATA/CARS/TEXTURES.BIN"),
        expected_bytes=payload,
    )
    assert len(resolved) == 1
    assert resolved[0].zzdata_offset == 2048
    assert resolved[0].method == "zdir-path-hash"
