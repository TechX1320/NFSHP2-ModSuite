#!/usr/bin/env python3
"""Native reader/editor for NFS Hot Pursuit 2 PS2 TEXTURES.BIN files.

HP2 uses the early NFS TexturePack container (main chunk 0xB0300001).
The implementation handles the early PS2 TexturePack records used by car,
frontend, global, HUD, and in-game texture libraries:

* parse the 0xA4-byte HP2 texture records
* preview/export linear and PS2-swizzled 4-bit/8-bit textures as PNG
* preview/export linear 32-bit textures
* import an exact-size PNG into the existing fixed image/palette slot
* preserve every TexturePack byte length for safe reinsertion into a BIN/BUN

The swizzle implementation follows the PS2 GS PSMT4/PSMT8 page, block, and
column addressing used by the retail HP2 texture libraries. 8-bit CLUT entries
are reordered between GS storage order and normal palette-index order.
"""

from __future__ import annotations

import binascii
import struct
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

HP2_MAIN_MAGIC = 0xB0300001
HP2_INFO_MAGIC = 0x30300002
HP2_INDEX_MAGIC = 0x30300003
HP2_DATA_MAGIC = 0x30300004
HP2_RECORD_SIZE = 0xA4
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RGBA = Tuple[int, int, int, int]


def _base_image_size(width: int, height: int, compression_type: int) -> int:
    if compression_type == 4:
        return (width * height + 1) // 2
    if compression_type == 8:
        return width * height
    if compression_type == 32:
        return width * height * 4
    return 0


def _psmt4_layout_supported(width: int, height: int) -> bool:
    # Every swizzled HP2 PSMT4 base level found in the retail car, frontend,
    # global, and in-game packs uses these GS-compatible dimensions.
    return width >= 32 and height >= 16 and width % 32 == 0 and height % 16 == 0


def _psmt8_layout_supported(width: int, height: int) -> bool:
    return width >= 16 and height >= 16 and width % 16 == 0 and height % 16 == 0


def unpack_4bit_indices(raw: bytes, pixel_count: int) -> bytearray:
    out = bytearray(pixel_count)
    cursor = 0
    for value in raw:
        if cursor < pixel_count:
            out[cursor] = value & 0x0F
            cursor += 1
        if cursor < pixel_count:
            out[cursor] = (value >> 4) & 0x0F
            cursor += 1
        if cursor >= pixel_count:
            break
    return out


def pack_4bit_indices(indices: Sequence[int]) -> bytearray:
    out = bytearray((len(indices) + 1) // 2)
    for i in range(0, len(indices), 2):
        lo = int(indices[i]) & 0x0F
        hi = int(indices[i + 1]) & 0x0F if i + 1 < len(indices) else 0
        out[i // 2] = lo | (hi << 4)
    return out


def unswizzle_psmt4_indices(raw: bytes, width: int, height: int) -> bytearray:
    """Decode PS2 GS PSMT4 storage into one linear palette index per pixel."""
    if not _psmt4_layout_supported(width, height):
        raise ValueError(f"Unsupported PSMT4 swizzle dimensions {width}x{height}.")
    expected = (width * height + 1) // 2
    if len(raw) < expected:
        raise ValueError(f"PSMT4 buffer is {len(raw)} bytes; expected at least {expected}.")

    out = bytearray(width * height)
    pages_horz = (width + 127) // 128
    pages_vert = (height + 127) // 128
    for y in range(height):
        for x in range(width):
            page_x = x & ~0x7F
            page_y = y & ~0x7F
            page_number = (page_y // 128) * pages_horz + (page_x // 128)
            page32_y = (page_number // pages_vert) * 32
            page32_x = (page_number % pages_vert) * 64
            page_location = page32_y * height * 2 + page32_x * 4

            loc_x = x & 0x7F
            loc_y = y & 0x7F
            block_location = ((loc_x & ~0x1F) >> 1) * height + (loc_y & ~0x0F) * 2
            swap_selector = (((y + 2) >> 2) & 1) * 4
            pos_y = (((y & ~3) >> 1) + (y & 1)) & 7
            column_location = pos_y * height * 2 + ((x + swap_selector) & 7) * 4
            byte_number = (x >> 3) & 3
            source = page_location + block_location + column_location + byte_number
            value = raw[source]
            out[y * width + x] = (value >> 4) & 0x0F if ((y >> 1) & 1) else value & 0x0F
    return out


def swizzle_psmt4_indices(indices: Sequence[int], width: int, height: int) -> bytearray:
    """Encode linear palette indices into the retail HP2 PSMT4 layout."""
    if not _psmt4_layout_supported(width, height):
        raise ValueError(f"Unsupported PSMT4 swizzle dimensions {width}x{height}.")
    if len(indices) != width * height:
        raise ValueError("PSMT4 index buffer length does not match its dimensions.")

    out = bytearray((width * height + 1) // 2)
    pages_horz = (width + 127) // 128
    pages_vert = (height + 127) // 128
    for y in range(height):
        for x in range(width):
            page_x = x & ~0x7F
            page_y = y & ~0x7F
            page_number = (page_y // 128) * pages_horz + (page_x // 128)
            page32_y = (page_number // pages_vert) * 32
            page32_x = (page_number % pages_vert) * 64
            page_location = page32_y * height * 2 + page32_x * 4

            loc_x = x & 0x7F
            loc_y = y & 0x7F
            block_location = ((loc_x & ~0x1F) >> 1) * height + (loc_y & ~0x0F) * 2
            swap_selector = (((y + 2) >> 2) & 1) * 4
            pos_y = (((y & ~3) >> 1) + (y & 1)) & 7
            column_location = pos_y * height * 2 + ((x + swap_selector) & 7) * 4
            byte_number = (x >> 3) & 3
            target = page_location + block_location + column_location + byte_number
            value = int(indices[y * width + x]) & 0x0F
            if (y >> 1) & 1:
                out[target] = (out[target] & 0x0F) | (value << 4)
            else:
                out[target] = (out[target] & 0xF0) | value
    return out


def unswizzle_psmt8_indices(raw: bytes, width: int, height: int) -> bytearray:
    """Decode PS2 GS PSMT8 storage into linear palette indices."""
    if not _psmt8_layout_supported(width, height):
        raise ValueError(f"Unsupported PSMT8 swizzle dimensions {width}x{height}.")
    expected = width * height
    if len(raw) < expected:
        raise ValueError(f"PSMT8 buffer is {len(raw)} bytes; expected at least {expected}.")
    out = bytearray(expected)
    for y in range(height):
        for x in range(width):
            block_location = (y & ~0x0F) * width + (x & ~0x0F) * 2
            swap_selector = (((y + 2) >> 2) & 1) * 4
            pos_y = (((y & ~3) >> 1) + (y & 1)) & 7
            column_location = pos_y * width * 2 + ((x + swap_selector) & 7) * 4
            byte_number = ((y >> 1) & 1) + ((x >> 2) & 2)
            source = block_location + column_location + byte_number
            out[y * width + x] = raw[source]
    return out


def swizzle_psmt8_indices(indices: Sequence[int], width: int, height: int) -> bytearray:
    """Encode linear palette indices into the retail HP2 PSMT8 layout."""
    if not _psmt8_layout_supported(width, height):
        raise ValueError(f"Unsupported PSMT8 swizzle dimensions {width}x{height}.")
    if len(indices) != width * height:
        raise ValueError("PSMT8 index buffer length does not match its dimensions.")
    out = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            block_location = (y & ~0x0F) * width + (x & ~0x0F) * 2
            swap_selector = (((y + 2) >> 2) & 1) * 4
            pos_y = (((y & ~3) >> 1) + (y & 1)) & 7
            column_location = pos_y * width * 2 + ((x + swap_selector) & 7) * 4
            byte_number = ((y >> 1) & 1) + ((x >> 2) & 2)
            target = block_location + column_location + byte_number
            out[target] = int(indices[y * width + x]) & 0xFF
    return out


def _clut8_linear_index(stored_index: int) -> int:
    # GS 8-bit CLUT order swaps the middle two groups of eight entries in each
    # 32-entry block. This permutation is its own inverse.
    return (stored_index & 0xE7) + ((stored_index & 0x08) << 1) + ((stored_index & 0x10) >> 1)


def unswizzle_clut8(raw: bytes) -> bytes:
    if len(raw) < 1024:
        raise ValueError("PSMT8 CLUT needs at least 1024 bytes.")
    out = bytearray(raw)
    for stored_index in range(256):
        linear_index = _clut8_linear_index(stored_index)
        out[linear_index * 4:linear_index * 4 + 4] = raw[stored_index * 4:stored_index * 4 + 4]
    return bytes(out)


def swizzle_clut8(linear: bytes) -> bytes:
    if len(linear) < 1024:
        raise ValueError("PSMT8 CLUT needs at least 1024 bytes.")
    out = bytearray(linear)
    for stored_index in range(256):
        linear_index = _clut8_linear_index(stored_index)
        out[stored_index * 4:stored_index * 4 + 4] = linear[linear_index * 4:linear_index * 4 + 4]
    return bytes(out)


def _resize_box_rgba(rgba: bytes, width: int, height: int, new_width: int, new_height: int) -> bytes:
    """Small deterministic area sampler used only for embedded mip levels."""
    if new_width <= 0 or new_height <= 0:
        raise ValueError("Mip dimensions must be positive.")
    out = bytearray(new_width * new_height * 4)
    for y in range(new_height):
        y0 = y * height // new_height
        y1 = max(y0 + 1, (y + 1) * height // new_height)
        for x in range(new_width):
            x0 = x * width // new_width
            x1 = max(x0 + 1, (x + 1) * width // new_width)
            sums = [0, 0, 0, 0]
            count = 0
            for sy in range(y0, min(height, y1)):
                for sx in range(x0, min(width, x1)):
                    off = (sy * width + sx) * 4
                    for channel in range(4):
                        sums[channel] += rgba[off + channel]
                    count += 1
            dst = (y * new_width + x) * 4
            out[dst:dst + 4] = bytes(round(value / max(1, count)) for value in sums)
    return bytes(out)


@dataclass(frozen=True)
class HP2TextureEntry:
    index: int
    record_offset: int
    name: str
    name_hash: int
    width: int
    height: int
    compression_type: int
    rendering_order: int
    alpha_usage_type: int
    image_offset: int
    palette_offset: int
    image_size: int
    palette_size: int
    shift_width: int
    shift_height: int
    swizzled: bool
    raw_record: bytes

    @property
    def format_label(self) -> str:
        if self.compression_type == 4:
            return "PS2 indexed 4-bit (16 colors)"
        if self.compression_type == 8:
            return "PS2 indexed 8-bit (256 colors)"
        if self.compression_type == 32:
            return "32-bit RGBA"
        return f"Unknown type 0x{self.compression_type:02X}"

    @property
    def base_image_size(self) -> int:
        return _base_image_size(self.width, self.height, self.compression_type)

    @property
    def mip_tail_size(self) -> int:
        return max(0, self.image_size - self.base_image_size)

    @property
    def swizzle_supported(self) -> bool:
        if not self.swizzled:
            return True
        if self.compression_type == 4:
            return _psmt4_layout_supported(self.width, self.height)
        if self.compression_type == 8:
            return _psmt8_layout_supported(self.width, self.height)
        return False

    @property
    def editable(self) -> bool:
        if self.compression_type == 4:
            return (
                self.palette_size >= 64
                and self.image_size >= self.base_image_size
                and self.swizzle_supported
            )
        if self.compression_type == 8:
            return (
                self.palette_size >= 1024
                and self.image_size >= self.base_image_size
                and self.swizzle_supported
            )
        if self.compression_type == 32:
            return not self.swizzled and self.image_size >= self.base_image_size
        return False


@dataclass
class HP2TexturePack:
    path: Path | None
    data: bytearray
    entries: List[HP2TextureEntry]
    data_start: int
    info_name: str
    info_path: str
    original_size: int

    @classmethod
    def from_file(cls, path: Path) -> "HP2TexturePack":
        return cls.from_bytes(path.read_bytes(), path=path)

    @classmethod
    def from_bytes(cls, raw: bytes, path: Path | None = None) -> "HP2TexturePack":
        if len(raw) < 0x70:
            raise ValueError("TEXTURES.BIN is too small to be an HP2 TexturePack.")
        data = bytearray(raw)
        main_magic, main_size = struct.unpack_from("<II", data, 0)
        if main_magic != HP2_MAIN_MAGIC:
            raise ValueError(
                f"Unsupported texture container magic 0x{main_magic:08X}; expected HP2 0x{HP2_MAIN_MAGIC:08X}."
            )
        if main_size > len(data) - 8:
            raise ValueError("HP2 TexturePack main chunk size exceeds the file size.")

        info_off = 8
        info_magic, info_size = struct.unpack_from("<II", data, info_off)
        if info_magic != HP2_INFO_MAGIC:
            raise ValueError(f"Missing HP2 texture info chunk at 0x{info_off:X}.")
        info_payload = info_off + 8
        # HP2's 0x54-byte info payload starts with a 16-byte pack name,
        # followed by a 64-byte source path and a trailing 4-byte field.
        info_name = bytes(data[info_payload: info_payload + 0x10]).split(b"\0", 1)[0].decode("ascii", "replace")
        info_path = bytes(data[info_payload + 0x10: info_payload + 0x50]).split(b"\0", 1)[0].decode("ascii", "replace")

        index_off = info_payload + info_size
        index_magic, index_size = struct.unpack_from("<II", data, index_off)
        if index_magic != HP2_INDEX_MAGIC:
            raise ValueError(f"Missing HP2 texture index chunk at 0x{index_off:X}.")
        if index_size % HP2_RECORD_SIZE:
            raise ValueError(
                f"HP2 texture index size 0x{index_size:X} is not divisible by record size 0x{HP2_RECORD_SIZE:X}."
            )
        record_count = index_size // HP2_RECORD_SIZE
        record_start = index_off + 8

        data_chunk_off = record_start + index_size
        data_magic, data_size = struct.unpack_from("<II", data, data_chunk_off)
        if data_magic != HP2_DATA_MAGIC:
            raise ValueError(f"Missing HP2 texture data chunk at 0x{data_chunk_off:X}.")
        data_payload = data_chunk_off + 8
        data_end = min(len(data), data_payload + data_size)

        # EA pads the start of this chunk with 0x1111 words. The first other
        # word is byte zero of texture image data, matching XNFSTPKTool's scan.
        cursor = data_payload
        while cursor + 2 <= data_end and struct.unpack_from("<H", data, cursor)[0] == 0x1111:
            cursor += 2
        data_start = cursor

        entries: List[HP2TextureEntry] = []
        for i in range(record_count):
            off = record_start + i * HP2_RECORD_SIZE
            rec = bytes(data[off: off + HP2_RECORD_SIZE])
            name = rec[0x08:0x20].split(b"\0", 1)[0].decode("ascii", "replace")
            name_hash = struct.unpack_from("<I", rec, 0x20)[0]
            width, height = struct.unpack_from("<HH", rec, 0x24)
            compression_type = rec[0x28]
            rendering_order = rec[0x29]
            alpha_usage_type = rec[0x2F]
            image_offset = struct.unpack_from("<I", rec, 0x30)[0]
            palette_offset = struct.unpack_from("<i", rec, 0x34)[0]
            image_size = struct.unpack_from("<I", rec, 0x38)[0]
            palette_size = struct.unpack_from("<I", rec, 0x3C)[0]
            shift_width = rec[0x48]
            shift_height = rec[0x49]
            swizzled = bool(rec[0x55])

            if width <= 0 or height <= 0:
                raise ValueError(f"Texture record {i} ({name}) has invalid dimensions {width}x{height}.")
            if image_offset < 0 or data_start + image_offset + image_size > data_end:
                raise ValueError(f"Texture record {i} ({name}) image range is outside the data chunk.")
            if palette_offset >= 0 and palette_size:
                if data_start + palette_offset + palette_size > data_end:
                    raise ValueError(f"Texture record {i} ({name}) palette range is outside the data chunk.")

            entries.append(HP2TextureEntry(
                index=i,
                record_offset=off,
                name=name,
                name_hash=name_hash,
                width=width,
                height=height,
                compression_type=compression_type,
                rendering_order=rendering_order,
                alpha_usage_type=alpha_usage_type,
                image_offset=image_offset,
                palette_offset=palette_offset,
                image_size=image_size,
                palette_size=palette_size,
                shift_width=shift_width,
                shift_height=shift_height,
                swizzled=swizzled,
                raw_record=rec,
            ))

        return cls(
            path=path,
            data=data,
            entries=entries,
            data_start=data_start,
            info_name=info_name,
            info_path=info_path,
            original_size=len(data),
        )

    def entry_by_index(self, index: int) -> HP2TextureEntry:
        return self.entries[index]

    def image_slice(self, entry: HP2TextureEntry) -> slice:
        start = self.data_start + entry.image_offset
        return slice(start, start + entry.image_size)

    def palette_slice(self, entry: HP2TextureEntry) -> slice:
        if entry.palette_offset < 0 or entry.palette_size <= 0:
            return slice(0, 0)
        start = self.data_start + entry.palette_offset
        return slice(start, start + entry.palette_size)

    def linked_entries(self, entry: HP2TextureEntry) -> List[HP2TextureEntry]:
        return [
            other for other in self.entries
            if other.image_offset == entry.image_offset
            or (
                entry.palette_offset >= 0
                and other.palette_offset == entry.palette_offset
            )
        ]

    def current_palette(self, entry: HP2TextureEntry) -> List[RGBA]:
        if entry.palette_offset < 0 or entry.palette_size <= 0:
            return []
        raw = bytes(self.data[self.palette_slice(entry)])
        # PSMT8 palette entries use the GS CSM1 CLUT permutation even when
        # the image pixels themselves are stored linearly.  The record's
        # `swizzled` flag describes the image buffer only; it does not describe
        # the 256-color palette layout.  DYNTEX and several HUD records are the
        # important retail examples: linear pixels + reordered GS CLUT.
        if entry.compression_type == 8 and len(raw) >= 1024:
            raw = unswizzle_clut8(raw)
        palette: List[RGBA] = []
        for i in range(0, len(raw) - 3, 4):
            r, g, b, a = raw[i:i + 4]
            palette.append((r, g, b, min(255, a * 2)))
        return palette

    def decode_indices(self, entry: HP2TextureEntry) -> bytearray:
        """Return the base image as one linear palette index per pixel."""
        image = bytes(self.data[self.image_slice(entry)])
        pixel_count = entry.width * entry.height
        expected = entry.base_image_size
        if expected <= 0 or entry.image_size < expected:
            raise ValueError(
                f"{entry.name} has {entry.image_size} image bytes; expected at least {expected}."
            )
        base = image[:expected]
        if entry.compression_type == 4:
            if entry.swizzled:
                return unswizzle_psmt4_indices(base, entry.width, entry.height)
            return unpack_4bit_indices(base, pixel_count)
        if entry.compression_type == 8:
            if entry.swizzled:
                return unswizzle_psmt8_indices(base, entry.width, entry.height)
            return bytearray(base[:pixel_count])
        raise ValueError(f"{entry.name} is not an indexed texture.")

    def decode_rgba(self, entry: HP2TextureEntry) -> bytes:
        image = bytes(self.data[self.image_slice(entry)])
        pixel_count = entry.width * entry.height

        if entry.compression_type in (4, 8):
            palette = self.current_palette(entry)
            required = 16 if entry.compression_type == 4 else 256
            if len(palette) < required:
                raise ValueError(f"{entry.name} has an incomplete {entry.compression_type}-bit palette.")
            indices = self.decode_indices(entry)
            out = bytearray(pixel_count * 4)
            for p, idx in enumerate(indices):
                out[p * 4:p * 4 + 4] = bytes(palette[idx])
            return bytes(out)

        if entry.compression_type == 32:
            if entry.swizzled:
                raise ValueError(f"{entry.name} uses an unverified swizzled 32-bit layout.")
            expected = pixel_count * 4
            if entry.image_size < expected:
                raise ValueError(f"{entry.name} has an incomplete 32-bit image buffer.")
            return image[:expected]

        raise ValueError(
            f"{entry.name} uses {entry.format_label}. This editor supports verified linear/PS2-swizzled "
            "4-bit and 8-bit textures plus linear 32-bit textures."
        )

    @staticmethod
    def _indices_for_rgba(pixels: Sequence[RGBA], palette: Sequence[RGBA]) -> List[int]:
        cache: dict[RGBA, int] = {}
        indices: List[int] = []
        for color in pixels:
            idx = cache.get(color)
            if idx is None:
                idx = nearest_palette_index(color, palette)
                cache[color] = idx
            indices.append(idx)
        return indices

    def _encode_indexed_level(
        self,
        entry: HP2TextureEntry,
        indices: Sequence[int],
        width: int,
        height: int,
    ) -> bytes:
        if entry.compression_type == 4:
            if entry.swizzled and _psmt4_layout_supported(width, height):
                return bytes(swizzle_psmt4_indices(indices, width, height))
            return bytes(pack_4bit_indices(indices))
        if entry.compression_type == 8:
            if entry.swizzled and _psmt8_layout_supported(width, height):
                return bytes(swizzle_psmt8_indices(indices, width, height))
            return bytes(int(index) & 0xFF for index in indices)
        raise ValueError(f"Unsupported indexed texture type {entry.compression_type}.")

    def _encode_image_with_mips(
        self,
        entry: HP2TextureEntry,
        rgba: bytes,
        palette: Sequence[RGBA],
    ) -> bytes:
        """Encode the base level and any sequential fixed-size mip tail.

        Retail HP2 normally stores only the base level in these TexturePacks.
        TRACK_BARRIER_FRAME is the known exception: its image slot contains a
        complete 4-bit chain down through 16x8. Levels that are too small for
        the GS PSMT4 page layout are stored as ordinary packed nibbles.
        """
        result = bytearray()
        level_rgba = rgba
        width = entry.width
        height = entry.height
        remaining = entry.image_size
        while remaining > 0:
            level_size = _base_image_size(width, height, entry.compression_type)
            if level_size <= 0 or level_size > remaining:
                break
            pixels = [tuple(level_rgba[i:i + 4]) for i in range(0, len(level_rgba), 4)]  # type: ignore[list-item]
            indices = self._indices_for_rgba(pixels, palette)
            encoded = self._encode_indexed_level(entry, indices, width, height)
            if len(encoded) != level_size:
                raise AssertionError(
                    f"Encoded {width}x{height} level is {len(encoded)} bytes; expected {level_size}."
                )
            result.extend(encoded)
            remaining -= level_size
            if remaining <= 0:
                break
            next_width = max(1, width // 2)
            next_height = max(1, height // 2)
            next_size = _base_image_size(next_width, next_height, entry.compression_type)
            if next_size <= 0 or next_size > remaining:
                break
            level_rgba = _resize_box_rgba(level_rgba, width, height, next_width, next_height)
            width, height = next_width, next_height

        if len(result) < entry.image_size:
            # Unknown trailing bytes are preserved. This is defensive for future
            # TexturePacks whose slots contain metadata rather than a pure mip chain.
            original = bytes(self.data[self.image_slice(entry)])
            result.extend(original[len(result):entry.image_size])
        if len(result) != entry.image_size:
            raise ValueError(
                f"Encoded image size {len(result)} does not match fixed texture slot {entry.image_size}."
            )
        return bytes(result)

    def replace_from_rgba(
        self,
        entry: HP2TextureEntry,
        rgba: bytes,
        width: int,
        height: int,
        palette_mode: str = "new",
    ) -> List[RGBA]:
        if not entry.editable:
            reason = (
                "unsupported PS2 swizzle dimensions"
                if entry.swizzled and not entry.swizzle_supported
                else entry.format_label
            )
            raise ValueError(f"{entry.name} is read-only in this build ({reason}).")
        if width != entry.width or height != entry.height:
            raise ValueError(
                f"PNG dimensions must match exactly. Texture is {entry.width}x{entry.height}; PNG is {width}x{height}."
            )
        if len(rgba) != width * height * 4:
            raise ValueError("RGBA buffer length does not match the PNG dimensions.")

        if entry.compression_type == 32:
            expected = width * height * 4
            if entry.image_size < expected:
                raise ValueError(
                    f"{entry.name} has an incomplete 32-bit slot: {entry.image_size} bytes, expected {expected}."
                )
            image_raw = bytearray(self.data[self.image_slice(entry)])
            image_raw[:expected] = rgba
            self.data[self.image_slice(entry)] = image_raw
            if len(self.data) != self.original_size:
                raise AssertionError("Texture replacement changed the container size.")
            return []

        pixels = [tuple(rgba[i:i + 4]) for i in range(0, len(rgba), 4)]  # type: ignore[list-item]
        required_slots = 16 if entry.compression_type == 4 else 256
        palette_slots = min(required_slots, entry.palette_size // 4)
        if palette_slots < required_slots:
            raise ValueError(
                f"The selected texture does not have a full {required_slots}-color palette slot."
            )

        if palette_mode == "existing":
            palette = self.current_palette(entry)[:palette_slots]
        elif palette_mode == "new":
            palette = quantize_palette(pixels, palette_slots)
        else:
            raise ValueError("palette_mode must be 'existing' or 'new'.")

        if not palette:
            palette = [(0, 0, 0, 0)]
        while len(palette) < palette_slots:
            palette.append(palette[-1])

        encoded_image = self._encode_image_with_mips(entry, rgba, palette)

        logical_palette_raw = bytearray(entry.palette_size)
        current_logical = self.current_palette(entry)
        for i in range(entry.palette_size // 4):
            if i < len(current_logical):
                r, g, b, a = current_logical[i]
                logical_palette_raw[i * 4:i * 4 + 4] = bytes((r, g, b, min(0x80, (a + 1) // 2)))
        for i, (r, g, b, a) in enumerate(palette[:palette_slots]):
            ps2_alpha = min(0x80, max(0, (int(a) + 1) // 2))
            logical_palette_raw[i * 4:i * 4 + 4] = bytes((r, g, b, ps2_alpha))

        # As above, every retail PSMT8 palette is stored in GS CSM1 order,
        # independently of whether the pixel indices are linear or swizzled.
        if entry.compression_type == 8:
            palette_raw = swizzle_clut8(bytes(logical_palette_raw))
        else:
            palette_raw = bytes(logical_palette_raw)

        self.data[self.image_slice(entry)] = encoded_image
        self.data[self.palette_slice(entry)] = palette_raw
        if len(self.data) != self.original_size:
            raise AssertionError("Texture replacement changed the container size.")
        return palette[:palette_slots]

    def restore_entry_bytes(self, entry: HP2TextureEntry, original_pack: "HP2TexturePack") -> None:
        original_entry = original_pack.entries[entry.index]
        if original_entry.name != entry.name:
            raise ValueError("Original pack record order does not match the current pack.")
        self.data[self.image_slice(entry)] = original_pack.data[original_pack.image_slice(original_entry)]
        if entry.palette_size and entry.palette_offset >= 0:
            self.data[self.palette_slice(entry)] = original_pack.data[original_pack.palette_slice(original_entry)]

    def to_bytes(self) -> bytes:
        if len(self.data) != self.original_size:
            raise ValueError("Refusing to save: HP2 texture container size changed.")
        return bytes(self.data)


def nearest_palette_index(color: RGBA, palette: Sequence[RGBA]) -> int:
    cr, cg, cb, ca = color
    best_i = 0
    best_d = 1 << 62
    for i, (r, g, b, a) in enumerate(palette):
        # Alpha differences matter more at cutout edges; otherwise RGB dominates.
        d = (cr - r) ** 2 + (cg - g) ** 2 + (cb - b) ** 2 + 2 * (ca - a) ** 2
        if d < best_d:
            best_d = d
            best_i = i
    return best_i


def quantize_palette(pixels: Sequence[RGBA], max_colors: int) -> List[RGBA]:
    """Deterministic weighted median-cut quantizer for small PS2 palettes."""
    if max_colors <= 0:
        return []
    counts = Counter(pixels)
    if len(counts) <= max_colors:
        # Stable and useful ordering: most common first, then lexical color.
        return [color for color, _count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    boxes: List[List[Tuple[RGBA, int]]] = [list(counts.items())]

    def box_score(box: List[Tuple[RGBA, int]]) -> Tuple[int, int]:
        ranges = [max(c[ch] for c, _ in box) - min(c[ch] for c, _ in box) for ch in range(4)]
        return max(ranges), sum(n for _c, n in box)

    while len(boxes) < max_colors:
        candidates = [(box_score(box), i) for i, box in enumerate(boxes) if len(box) > 1]
        if not candidates:
            break
        _score, index = max(candidates)
        box = boxes.pop(index)
        ranges = [max(c[ch] for c, _ in box) - min(c[ch] for c, _ in box) for ch in range(4)]
        channel = max(range(4), key=lambda ch: (ranges[ch], ch != 3))
        box.sort(key=lambda item: item[0][channel])
        total = sum(n for _c, n in box)
        half = total / 2
        running = 0
        split = 1
        for j, (_color, count) in enumerate(box):
            running += count
            if running >= half:
                split = max(1, min(len(box) - 1, j + 1))
                break
        boxes.append(box[:split])
        boxes.append(box[split:])

    palette: List[RGBA] = []
    for box in boxes:
        total = sum(n for _c, n in box)
        channels = []
        for ch in range(4):
            channels.append(round(sum(c[ch] * n for c, n in box) / total))
        palette.append(tuple(channels))  # type: ignore[arg-type]
    return palette[:max_colors]


# ---------------------------
# Minimal PNG reader/writer (stdlib only)
# ---------------------------

def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)


def encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    if width <= 0 or height <= 0 or len(rgba) != width * height * 4:
        raise ValueError("Invalid RGBA image dimensions/buffer.")
    scanlines = bytearray()
    stride = width * 4
    for y in range(height):
        scanlines.append(0)  # no filter
        scanlines.extend(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(scanlines), 9)) + _png_chunk(b"IEND", b"")


def write_png_rgba(path: Path, width: int, height: int, rgba: bytes) -> None:
    path.write_bytes(encode_png_rgba(width, height, rgba))


def decode_png_rgba(raw: bytes) -> Tuple[int, int, bytes]:
    if not raw.startswith(PNG_SIGNATURE):
        raise ValueError("Selected file is not a PNG.")
    pos = len(PNG_SIGNATURE)
    width = height = bit_depth = color_type = interlace = None
    idat = bytearray()
    palette: List[Tuple[int, int, int]] = []
    transparency = b""

    while pos + 12 <= len(raw):
        length = struct.unpack_from(">I", raw, pos)[0]
        kind = raw[pos + 4:pos + 8]
        payload = raw[pos + 8:pos + 8 + length]
        if pos + 12 + length > len(raw):
            raise ValueError("PNG chunk extends beyond end of file.")
        pos += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filter, interlace = struct.unpack(">IIBBBBB", payload)
        elif kind == b"PLTE":
            palette = [tuple(payload[i:i + 3]) for i in range(0, len(payload), 3)]  # type: ignore[list-item]
        elif kind == b"tRNS":
            transparency = payload
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            break

    if width is None or height is None or bit_depth is None or color_type is None:
        raise ValueError("PNG is missing IHDR.")
    if bit_depth != 8:
        raise ValueError("Only 8-bit PNG images are supported for import.")
    if interlace != 0:
        raise ValueError("Interlaced PNG images are not supported. Re-save as a normal PNG.")

    channels_by_type = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in channels_by_type:
        raise ValueError(f"Unsupported PNG color type {color_type}.")
    channels = channels_by_type[color_type]
    stride = width * channels
    decompressed = zlib.decompress(bytes(idat))
    expected = height * (stride + 1)
    if len(decompressed) != expected:
        raise ValueError(f"Unexpected PNG data size {len(decompressed)}; expected {expected}.")

    rows: List[bytearray] = []
    offset = 0
    previous = bytearray(stride)
    for _y in range(height):
        filter_type = decompressed[offset]
        offset += 1
        scan = bytearray(decompressed[offset:offset + stride])
        offset += stride
        recon = bytearray(stride)
        for x in range(stride):
            left = recon[x - channels] if x >= channels else 0
            up = previous[x]
            up_left = previous[x - channels] if x >= channels else 0
            value = scan[x]
            if filter_type == 0:
                recon[x] = value
            elif filter_type == 1:
                recon[x] = (value + left) & 0xFF
            elif filter_type == 2:
                recon[x] = (value + up) & 0xFF
            elif filter_type == 3:
                recon[x] = (value + ((left + up) // 2)) & 0xFF
            elif filter_type == 4:
                p = left + up - up_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                predictor = left if pa <= pb and pa <= pc else (up if pb <= pc else up_left)
                recon[x] = (value + predictor) & 0xFF
            else:
                raise ValueError(f"Unsupported PNG filter type {filter_type}.")
        rows.append(recon)
        previous = recon

    out = bytearray(width * height * 4)
    dst = 0
    for row in rows:
        for x in range(width):
            src = x * channels
            if color_type == 6:
                r, g, b, a = row[src:src + 4]
            elif color_type == 2:
                r, g, b = row[src:src + 3]
                a = 255
            elif color_type == 0:
                r = g = b = row[src]
                a = 255
            elif color_type == 4:
                r = g = b = row[src]
                a = row[src + 1]
            else:  # indexed
                index = row[src]
                if index >= len(palette):
                    raise ValueError("PNG references a palette entry that does not exist.")
                r, g, b = palette[index]
                a = transparency[index] if index < len(transparency) else 255
            out[dst:dst + 4] = bytes((r, g, b, a))
            dst += 4
    return width, height, bytes(out)


def read_png_rgba(path: Path) -> Tuple[int, int, bytes]:
    return decode_png_rgba(path.read_bytes())


def resize_nearest_rgba(rgba: bytes, width: int, height: int, new_width: int, new_height: int) -> bytes:
    if new_width <= 0 or new_height <= 0:
        raise ValueError("Invalid output dimensions.")
    if width == new_width and height == new_height:
        return rgba
    out = bytearray(new_width * new_height * 4)
    for y in range(new_height):
        sy = min(height - 1, y * height // new_height)
        for x in range(new_width):
            sx = min(width - 1, x * width // new_width)
            src = (sy * width + sx) * 4
            dst = (y * new_width + x) * 4
            out[dst:dst + 4] = rgba[src:src + 4]
    return bytes(out)
