#!/usr/bin/env python3
"""
hp2_fix_nfs_packer_output.py

Converts Ekey NFS.Packer output into the older NFS Hot Pursuit 2 PS2 layout.

Why this exists:
- NFS.Packer expects numbered archive folders like ZZDATA0 and writes a newer
  24-byte ZDIR format: hash, archive_id, local_offset_sector, total_offset, size, checksum.
- NFS HP2 PS2 uses the old 12-byte ZDIR format: hash, local_offset_sector, size.
- HP2 PS2 also expects ZZDATA.BIN, not ZZDATA0.BIN.

Suggested flow:
  1) Put unpacked files under a numbered root folder, e.g. PACKROOT/ZZDATA0/CARS/...
  2) Run: NFS.Packer "PACKROOT" "PACKED"
  3) Run: python hp2_fix_nfs_packer_output.py "PACKED"
  4) Use PACKED/ZDIR.BIN and PACKED/ZZDATA.BIN in the ISO.

This script overwrites PACKED/ZDIR.BIN only after saving a backup as ZDIR.newformat.BIN.
It copies/renames ZZDATA0.BIN to ZZDATA.BIN unless ZZDATA.BIN already exists.
"""
from __future__ import annotations

import argparse
import shutil
import struct
from pathlib import Path


def convert_zdir_new24_to_hp2_old12(zdir_path: Path, output_path: Path) -> tuple[int, list[int]]:
    data = zdir_path.read_bytes()
    if len(data) % 24 != 0:
        raise ValueError(f"{zdir_path} is {len(data)} bytes, not divisible by 24. This does not look like NFS.Packer's newer ZDIR format.")

    out = bytearray()
    archive_ids: list[int] = []
    count = len(data) // 24

    for i in range(count):
        off = i * 24
        name_hash, archive_id, local_sector, total_offset, size, checksum = struct.unpack_from("<IIIII I".replace(" ", ""), data, off)
        archive_ids.append(archive_id)
        # HP2 old format: hash, local offset in 2048-byte sectors, file size.
        out += struct.pack("<III", name_hash, local_sector, size)

    output_path.write_bytes(out)
    return count, sorted(set(archive_ids))


def main() -> int:
    parser = argparse.ArgumentParser(description="Fix Ekey NFS.Packer output for NFS Hot Pursuit 2 PS2 old ZDIR format.")
    parser.add_argument("packed_dir", help="Directory produced by NFS.Packer, containing ZDIR.BIN and ZZDATA0.BIN")
    parser.add_argument("--archive", default="ZZDATA0.BIN", help="Archive file produced by NFS.Packer. Default: ZZDATA0.BIN")
    parser.add_argument("--out-archive", default="ZZDATA.BIN", help="HP2 archive name to create. Default: ZZDATA.BIN")
    parser.add_argument("--keep-new-zdir-name", default="ZDIR.newformat.BIN", help="Backup name for NFS.Packer's 24-byte ZDIR. Default: ZDIR.newformat.BIN")
    parser.add_argument("--force", action="store_true", help="Overwrite existing ZZDATA.BIN / backup files if needed")
    args = parser.parse_args()

    packed_dir = Path(args.packed_dir)
    zdir_path = packed_dir / "ZDIR.BIN"
    zdir_backup = packed_dir / args.keep_new_zdir_name
    archive_in = packed_dir / args.archive
    archive_out = packed_dir / args.out_archive

    if not packed_dir.is_dir():
        raise SystemExit(f"Not a directory: {packed_dir}")
    if not zdir_path.is_file():
        raise SystemExit(f"Missing {zdir_path}")
    if not archive_in.is_file():
        raise SystemExit(f"Missing {archive_in}. Did you use a numbered root folder like ZZDATA0?")

    if zdir_backup.exists() and not args.force:
        raise SystemExit(f"Backup already exists: {zdir_backup}. Use --force to overwrite.")
    if archive_out.exists() and archive_out.resolve() != archive_in.resolve() and not args.force:
        raise SystemExit(f"Output archive already exists: {archive_out}. Use --force to overwrite.")

    # Preserve the original packer ZDIR, then write HP2 old-format ZDIR.BIN.
    shutil.copy2(zdir_path, zdir_backup)
    count, archive_ids = convert_zdir_new24_to_hp2_old12(zdir_backup, zdir_path)

    # HP2 normally expects ZZDATA.BIN. Copy rather than move so the packer output remains inspectable.
    if archive_out.resolve() != archive_in.resolve():
        shutil.copy2(archive_in, archive_out)

    print(f"Converted {count} ZDIR entries: 24-byte new format -> 12-byte HP2 old format")
    print(f"Archive IDs found in new ZDIR: {archive_ids}")
    if archive_ids != [0]:
        print("WARNING: Archive IDs are not only [0]. HP2 PS2 old format has no archive ID field, so this may not work.")
    print(f"Backup kept: {zdir_backup}")
    print(f"HP2 ZDIR:    {zdir_path}")
    print(f"HP2 archive: {archive_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
