#!/usr/bin/env python3
"""Backward-compatible command-line wrapper for the native HP2 EA COMP codec.

The filename is retained so old shortcuts keep working. QuickBMS is no longer
used or required.

Examples:
  python lzc_quickbms_helper.py extract GLOBALB.LZC GLOBALB.BUN
  python lzc_quickbms_helper.py pack GLOBALB.BUN GLOBALB.patched.LZC --template GLOBALB.original.LZC
  python lzc_quickbms_helper.py verify GLOBALB.patched.LZC GLOBALB.BUN
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parent.parent
if str(SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(SUITE_ROOT))

from ea_comp_lzc import extract_lzc_file, pack_lzc_file, verify_lzc_file


def main() -> int:
    parser = argparse.ArgumentParser(description="NFS HP2 PS2 native EA COMP/LZC helper")
    parser.add_argument("mode", choices=["extract", "pack", "verify"])
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, help="BUN output/input for extract, pack, or verify")
    parser.add_argument("--template", type=Path, help="Original/template LZC for pack mode")
    parser.add_argument("--quickbms", help="Ignored compatibility option; QuickBMS is no longer required")
    args = parser.parse_args()

    try:
        if args.mode == "extract":
            header = extract_lzc_file(args.input, args.output)
            print(f"Extracted {args.input} -> {args.output}: {header.unpacked_size:,} bytes")
        elif args.mode == "pack":
            if not args.template:
                parser.error("pack mode requires --template ORIGINAL.LZC")
            header = pack_lzc_file(
                args.input,
                args.output,
                template_lzc_path=args.template,
                preserve_template_size=True,
                max_chain=256,
            )
            print(
                f"Packed {args.input} -> {args.output}: "
                f"packed={header.packed_size:,}, file={header.file_size:,}, padding={header.padding_size:,}"
            )
        else:
            ok, detail = verify_lzc_file(args.input, args.output)
            print(("PASS: " if ok else "FAIL: ") + detail)
            return 0 if ok else 1
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
