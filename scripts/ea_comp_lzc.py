#!/usr/bin/env python3
"""Native EA COMP/LZC codec used by Need for Speed: Hot Pursuit 2 (PS2).

The HP2 PS2 LZC payload is QuickBMS ``ea_comp`` data, not RefPack/QFS.
The stream is an LZSS variant with groups of 16 tokens:

* 16-bit little-endian flag word, least-significant bit first
* flag 0: one literal byte
* flag 1: two-byte back-reference
  * distance: 12 bits, 1..4095
  * length: low nibble + 3, therefore 3..18

The outer LZC file has a 16-byte little-endian ``COMP`` header::

    4s magic, uint32 flags, uint32 unpacked_size, uint32 packed_size

``packed_size`` includes the 16-byte header. A file may contain trailing zero
padding after ``packed_size`` so it can replace an original fixed-size slot.
"""

from __future__ import annotations

import argparse
import hashlib
import struct
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

COMP_HEADER = struct.Struct("<4sIII")
COMP_MAGIC = b"COMP"
DEFAULT_FLAGS = 0x1001
MAX_DISTANCE = 0xFFF
MIN_MATCH = 3
MAX_MATCH = 18
TOKENS_PER_FLAGS = 16


@dataclass(frozen=True)
class CompHeader:
    flags: int
    unpacked_size: int
    packed_size: int
    file_size: int

    @property
    def payload_size(self) -> int:
        return self.packed_size - COMP_HEADER.size

    @property
    def padding_size(self) -> int:
        return self.file_size - self.packed_size


def parse_lzc_header(data: bytes) -> CompHeader:
    if len(data) < COMP_HEADER.size:
        raise ValueError("File is too small to be an EA COMP/LZC file.")
    magic, flags, unpacked_size, packed_size = COMP_HEADER.unpack_from(data, 0)
    if magic != COMP_MAGIC:
        raise ValueError("Not an EA COMP/LZC file: expected magic 'COMP'.")
    if packed_size < COMP_HEADER.size:
        raise ValueError(f"Invalid COMP packed size {packed_size}; minimum is 16.")
    if packed_size > len(data):
        raise ValueError(
            f"COMP header declares {packed_size:,} packed bytes, but file has only {len(data):,}."
        )
    return CompHeader(flags, unpacked_size, packed_size, len(data))


def decompress_ea_comp(payload: bytes, expected_size: Optional[int] = None) -> bytes:
    """Decompress a raw QuickBMS ``ea_comp`` payload."""
    src_pos = 0
    output = bytearray()
    src_len = len(payload)

    while src_pos < src_len and (expected_size is None or len(output) < expected_size):
        if src_pos + 2 > src_len:
            raise ValueError(f"Truncated EA COMP flag word at input offset 0x{src_pos:X}.")
        flags = payload[src_pos] | (payload[src_pos + 1] << 8)
        src_pos += 2

        for _ in range(TOKENS_PER_FLAGS):
            if expected_size is not None and len(output) >= expected_size:
                break
            # The final flag group may contain fewer than 16 tokens.
            if src_pos >= src_len:
                break

            if flags & 1:
                if src_pos + 2 > src_len:
                    raise ValueError(f"Truncated EA COMP back-reference at 0x{src_pos:X}.")
                first = payload[src_pos]
                second = payload[src_pos + 1]
                src_pos += 2

                distance = second | ((first & 0xF0) << 4)
                length = (first & 0x0F) + MIN_MATCH
                if distance == 0 or distance > len(output):
                    raise ValueError(
                        f"Invalid EA COMP distance {distance} at input 0x{src_pos - 2:X}; "
                        f"only {len(output):,} output bytes exist."
                    )

                for _ in range(length):
                    output.append(output[-distance])
                    if expected_size is not None and len(output) >= expected_size:
                        break
            else:
                output.append(payload[src_pos])
                src_pos += 1

            flags >>= 1

    if expected_size is not None and len(output) != expected_size:
        raise ValueError(
            f"EA COMP decompression produced {len(output):,} bytes; expected {expected_size:,}."
        )
    return bytes(output)


def decompress_lzc_bytes(data: bytes) -> bytes:
    header = parse_lzc_header(data)
    payload = data[COMP_HEADER.size : header.packed_size]
    return decompress_ea_comp(payload, header.unpacked_size)


def _match_length(data: bytes, old_pos: int, new_pos: int, maximum: int) -> int:
    """Return match length; comparing the source data naturally supports overlap."""
    length = MIN_MATCH
    while length < maximum and data[old_pos + length] == data[new_pos + length]:
        length += 1
    return length



def compress_ea_comp(
    data: bytes,
    *,
    max_chain: int = 256,
    progress: Optional[Callable[[int, int], None]] = None,
) -> bytes:
    """Compress bytes into the raw HP2/QuickBMS ``ea_comp`` stream.

    The encoder uses integer three-byte keys plus a compact previous-position
    array.  This preserves the bounded hash-chain search used by the original
    implementation while avoiding millions of short ``bytes`` slices/deques.
    Large FRONTB bundles that previously took several minutes now compress in
    seconds on typical desktop hardware.
    """
    if max_chain < 1:
        raise ValueError("max_chain must be at least 1.")

    data_len = len(data)
    if not data_len:
        return b""
    previous = array("i", [-1]) * data_len
    heads: dict[int, int] = {}
    encoded = bytearray()
    position = 0
    last_progress = -1

    # Local bindings are deliberate: this loop processes every unpacked byte.
    source = data
    source_len = data_len
    max_distance = MAX_DISTANCE
    min_match = MIN_MATCH
    max_match = MAX_MATCH
    token_count = TOKENS_PER_FLAGS
    chain_limit = max_chain
    prev = previous
    head = heads
    out = encoded

    def add_position(pos: int) -> None:
        if pos + 2 >= source_len:
            return
        key = (source[pos] << 16) | (source[pos + 1] << 8) | source[pos + 2]
        prev[pos] = head.get(key, -1)
        head[key] = pos

    while position < source_len:
        flag_offset = len(out)
        out += b"\x00\x00"
        flags = 0

        for bit in range(token_count):
            if position >= source_len:
                break

            best_length = 0
            best_distance = 0
            if position + 2 < source_len:
                key = (source[position] << 16) | (source[position + 1] << 8) | source[position + 2]
                candidate = head.get(key, -1)
                checked = 0
                maximum = min(max_match, source_len - position)
                oldest = position - max_distance
                while candidate >= oldest and candidate >= 0 and checked < chain_limit:
                    length = min_match
                    while length < maximum and source[candidate + length] == source[position + length]:
                        length += 1
                    if length > best_length:
                        best_length = length
                        best_distance = position - candidate
                        if length == maximum:
                            break
                    candidate = prev[candidate]
                    checked += 1

            if best_length >= min_match:
                flags |= 1 << bit
                out.append((((best_distance >> 8) << 4) | (best_length - min_match)) & 0xFF)
                out.append(best_distance & 0xFF)
                end = position + best_length
                while position < end:
                    add_position(position)
                    position += 1
            else:
                out.append(source[position])
                add_position(position)
                position += 1

        out[flag_offset] = flags & 0xFF
        out[flag_offset + 1] = (flags >> 8) & 0xFF

        if progress:
            percent = position * 100 // source_len
            if percent != last_progress:
                progress(position, source_len)
                last_progress = percent

    return bytes(out)


def build_lzc_bytes(
    unpacked: bytes,
    *,
    flags: int = DEFAULT_FLAGS,
    template: Optional[bytes] = None,
    preserve_template_size: bool = True,
    max_chain: int = 256,
    progress: Optional[Callable[[int, int], None]] = None,
) -> bytes:
    """Build a complete COMP/LZC file from unpacked bytes."""
    target_size: Optional[int] = None
    if template is not None:
        template_header = parse_lzc_header(template)
        flags = template_header.flags
        if preserve_template_size:
            target_size = len(template)

    payload = compress_ea_comp(unpacked, max_chain=max_chain, progress=progress)
    packed_size = COMP_HEADER.size + len(payload)
    result = bytearray(COMP_HEADER.pack(COMP_MAGIC, flags, len(unpacked), packed_size))
    result += payload

    if target_size is not None and len(result) < target_size:
        result += b"\x00" * (target_size - len(result))
    return bytes(result)


def extract_lzc_file(lzc_path: Path, bun_path: Path) -> CompHeader:
    raw = lzc_path.read_bytes()
    header = parse_lzc_header(raw)
    unpacked = decompress_lzc_bytes(raw)
    bun_path.parent.mkdir(parents=True, exist_ok=True)
    bun_path.write_bytes(unpacked)
    return header


def pack_lzc_file(
    bun_path: Path,
    lzc_path: Path,
    *,
    template_lzc_path: Optional[Path] = None,
    preserve_template_size: bool = True,
    max_chain: int = 256,
    progress: Optional[Callable[[int, int], None]] = None,
) -> CompHeader:
    unpacked = bun_path.read_bytes()
    template = template_lzc_path.read_bytes() if template_lzc_path else None
    result = build_lzc_bytes(
        unpacked,
        template=template,
        preserve_template_size=preserve_template_size,
        max_chain=max_chain,
        progress=progress,
    )
    # Verify before replacing any destination.
    decoded = decompress_lzc_bytes(result)
    if decoded != unpacked:
        raise RuntimeError("Internal EA COMP verification failed: round-trip bytes do not match.")
    lzc_path.parent.mkdir(parents=True, exist_ok=True)
    lzc_path.write_bytes(result)
    return parse_lzc_header(result)


def verify_lzc_file(lzc_path: Path, bun_path: Path) -> tuple[bool, str]:
    expected = bun_path.read_bytes()
    actual = decompress_lzc_bytes(lzc_path.read_bytes())
    if actual == expected:
        header = parse_lzc_header(lzc_path.read_bytes())
        return True, (
            f"match: {len(actual):,} unpacked bytes; {header.packed_size:,} packed bytes; "
            f"{header.padding_size:,} padding bytes"
        )

    first = []
    differences = abs(len(actual) - len(expected))
    for offset, (left, right) in enumerate(zip(actual, expected)):
        if left != right:
            differences += 1
            if len(first) < 8:
                first.append(offset)
    detail = ", ".join(f"0x{x:X}" for x in first) if first else "size only"
    return False, (
        f"mismatch: actual={len(actual):,}, expected={len(expected):,}, "
        f"differences={differences:,}, first={detail}"
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="NFS HP2 PS2 native EA COMP/LZC codec")
    sub = parser.add_subparsers(dest="command", required=True)

    extract = sub.add_parser("extract", help="Decompress LZC to BUN")
    extract.add_argument("input_lzc", type=Path)
    extract.add_argument("output_bun", type=Path)

    pack = sub.add_parser("pack", help="Compress BUN to LZC")
    pack.add_argument("input_bun", type=Path)
    pack.add_argument("output_lzc", type=Path)
    pack.add_argument("--template", type=Path, help="Original LZC; preserves flags and, by default, file size")
    pack.add_argument("--no-pad", action="store_true", help="Do not pad output to the template's file size")
    pack.add_argument("--max-chain", type=int, default=256)

    verify = sub.add_parser("verify", help="Decompress LZC and compare it byte-for-byte with BUN")
    verify.add_argument("input_lzc", type=Path)
    verify.add_argument("input_bun", type=Path)

    info = sub.add_parser("info", help="Print COMP header information")
    info.add_argument("input_lzc", type=Path)

    args = parser.parse_args()
    try:
        if args.command == "extract":
            header = extract_lzc_file(args.input_lzc, args.output_bun)
            print(
                f"Extracted {args.input_lzc} -> {args.output_bun}: "
                f"{header.unpacked_size:,} bytes (SHA256 {_sha256(args.output_bun)})"
            )
        elif args.command == "pack":
            header = pack_lzc_file(
                args.input_bun,
                args.output_lzc,
                template_lzc_path=args.template,
                preserve_template_size=not args.no_pad,
                max_chain=args.max_chain,
            )
            print(
                f"Packed {args.input_bun} -> {args.output_lzc}: "
                f"header packed={header.packed_size:,}, file={header.file_size:,}, "
                f"padding={header.padding_size:,} (SHA256 {_sha256(args.output_lzc)})"
            )
        elif args.command == "verify":
            ok, detail = verify_lzc_file(args.input_lzc, args.input_bun)
            print(("PASS: " if ok else "FAIL: ") + detail)
            return 0 if ok else 1
        elif args.command == "info":
            header = parse_lzc_header(args.input_lzc.read_bytes())
            print(
                f"flags=0x{header.flags:08X}\n"
                f"unpacked_size={header.unpacked_size}\n"
                f"packed_size={header.packed_size}\n"
                f"file_size={header.file_size}\n"
                f"padding_size={header.padding_size}"
            )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
