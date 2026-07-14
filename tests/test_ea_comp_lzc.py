from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from ea_comp_lzc import (
    build_lzc_bytes,
    compress_ea_comp,
    decompress_ea_comp,
    decompress_lzc_bytes,
    parse_lzc_header,
)


class EaCompCodecTests(unittest.TestCase):
    def assert_round_trip(self, data: bytes) -> None:
        compressed = compress_ea_comp(data, max_chain=64)
        self.assertEqual(decompress_ea_comp(compressed, len(data)), data)
        wrapped = build_lzc_bytes(data, max_chain=64)
        self.assertEqual(decompress_lzc_bytes(wrapped), data)
        header = parse_lzc_header(wrapped)
        self.assertEqual(header.unpacked_size, len(data))
        self.assertEqual(header.packed_size, len(wrapped))

    def test_empty(self) -> None:
        self.assert_round_trip(b"")

    def test_literals(self) -> None:
        self.assert_round_trip(bytes(range(256)))

    def test_overlap_matches(self) -> None:
        self.assert_round_trip(b"A" * 10000)
        self.assert_round_trip((b"AB" * 6000) + b"tail")

    def test_mixed_repetition(self) -> None:
        data = (b"CARS\\OPEL\\GEOMETRY.BIN\x00" * 1000) + bytes(range(251)) * 8
        self.assert_round_trip(data)

    def test_deterministic_random_buffers(self) -> None:
        rng = random.Random(0x485032)
        for size in (1, 2, 3, 17, 31, 255, 4096, 12000):
            data = bytes(rng.randrange(256) for _ in range(size))
            self.assert_round_trip(data)

    def test_template_padding(self) -> None:
        template = build_lzc_bytes(b"template-data" * 100, max_chain=64) + (b"\x00" * 4096)
        data = b"modified-data" * 100
        wrapped = build_lzc_bytes(data, template=template, preserve_template_size=True, max_chain=64)
        header = parse_lzc_header(wrapped)
        self.assertEqual(len(wrapped), len(template))
        self.assertLessEqual(header.packed_size, len(wrapped))
        self.assertEqual(decompress_lzc_bytes(wrapped), data)


if __name__ == "__main__":
    unittest.main()
