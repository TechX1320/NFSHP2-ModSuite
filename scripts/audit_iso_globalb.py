#!/usr/bin/env python3
"""Audit whether an NFS HP2 PS2 ISO contains a specific edited GLOBALB.LZC.

Examples:
  python scripts/audit_iso_globalb.py game_DIRECT_MOD.iso workspace/zzdata_extracted/.../GLOBALB.LZC
  python scripts/audit_iso_globalb.py game_DIRECT_MOD.iso GLOBALB.LZC --backup GLOBALB.LZC.bak
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parents[1]
if str(SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(SUITE_ROOT))

from main import IsoReader, SECTOR_SIZE  # noqa: E402


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_in_iso_range(iso_path: Path, start: int, size: int, needle: bytes) -> list[int]:
    if not needle:
        return []
    chunk_size = max(4 * 1024 * 1024, min(64 * 1024 * 1024, len(needle) * 4))
    overlap = len(needle) - 1
    hits: list[int] = []
    consumed = 0
    carry = b""
    with iso_path.open("rb") as fh:
        fh.seek(start)
        while consumed < size:
            chunk = fh.read(min(chunk_size, size - consumed))
            if not chunk:
                break
            data = carry + chunk
            base = consumed - len(carry)
            pos = 0
            while True:
                idx = data.find(needle, pos)
                if idx < 0:
                    break
                rel = base + idx
                if 0 <= rel <= size - len(needle):
                    hits.append(rel)
                pos = idx + 1
            carry = data[-overlap:] if overlap else b""
            consumed += len(chunk)
    return sorted(set(hits))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("current_lzc", type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--extract-zzdata", type=Path)
    args = parser.parse_args()

    current = args.current_lzc.read_bytes()
    backup = args.backup.read_bytes() if args.backup else None

    reader = IsoReader(args.iso)
    entry = reader.find_entry(["NFSHP2", "ZZDATA.BIN"])
    if args.extract_zzdata:
        reader.extract_entry(entry, args.extract_zzdata)
    reader.close()

    base = entry.extent_lba * SECTOR_SIZE
    current_hits = find_in_iso_range(args.iso, base, entry.size, current)
    backup_hits = find_in_iso_range(args.iso, base, entry.size, backup) if backup is not None else []

    print(f"ISO: {args.iso}")
    print(f"ZZDATA: LBA={entry.extent_lba}, size={entry.size}, ISO offset=0x{base:X}")
    print(f"Current LZC: {args.current_lzc}")
    print(f"Current SHA-256: {sha256_bytes(current)}")
    print("Current exact hits in ISO ZZDATA: " + (", ".join(f"0x{x:X}" for x in current_hits) or "NONE"))
    if backup is not None:
        print(f"Backup LZC: {args.backup}")
        print(f"Backup SHA-256: {sha256_bytes(backup)}")
        print("Backup exact hits in ISO ZZDATA: " + (", ".join(f"0x{x:X}" for x in backup_hits) or "NONE"))

    if len(current_hits) == 1 and not backup_hits:
        print("PASS: the ISO contains the edited GLOBALB.LZC and no exact copy of the backup.")
        return 0
    if not current_hits and backup_hits:
        print("FAIL: the ISO still contains the backup/original GLOBALB.LZC, not the edited file.")
        return 1
    if not current_hits and not backup_hits:
        print("INCONCLUSIVE: neither exact file was found. The ISO may use a repacked archive or different source file.")
        return 2
    print("AMBIGUOUS: multiple/current-and-backup matches were found.")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
