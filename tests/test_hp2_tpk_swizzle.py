from __future__ import annotations

from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from game_texture_source import find_texture_pack_regions
from hp2_tpk import (
    HP2TexturePack,
    swizzle_clut8,
    swizzle_psmt4_indices,
    swizzle_psmt8_indices,
    unswizzle_clut8,
    unswizzle_psmt4_indices,
    unswizzle_psmt8_indices,
)


@pytest.mark.parametrize('width,height', [(128, 128), (256, 128), (512, 512)])
def test_psmt4_swizzle_roundtrip(width: int, height: int) -> None:
    indices = bytearray(((x * 3 + y * 5) & 0x0F) for y in range(height) for x in range(width))
    stored = swizzle_psmt4_indices(indices, width, height)
    assert unswizzle_psmt4_indices(stored, width, height) == indices


@pytest.mark.parametrize('width,height', [(128, 64), (128, 128), (256, 256), (512, 256)])
def test_psmt8_swizzle_roundtrip(width: int, height: int) -> None:
    indices = bytearray(((x * 11 + y * 17) & 0xFF) for y in range(height) for x in range(width))
    stored = swizzle_psmt8_indices(indices, width, height)
    assert unswizzle_psmt8_indices(stored, width, height) == indices


def test_psmt8_clut_roundtrip() -> None:
    logical = bytes((i * 29 + 7) & 0xFF for i in range(1024))
    assert unswizzle_clut8(swizzle_clut8(logical)) == logical


def test_all_uploaded_retail_swizzled_records_decode() -> None:
    candidates = [
        fixture_path('TEXTURES(6).BIN'),
        fixture_path('global_inspect/DRIVTEX.BIN'),
        fixture_path('global_inspect/HUDTEX.BIN'),
        fixture_path('frontend_inspect/TSELECT.BIN'),
        fixture_path('global_inspect/GLOBALB.BUN'),
        fixture_path('global_inspect/INGAMEB.BUN'),
        fixture_path('frontend_inspect/FRONTB.BUN'),
    ]
    available = [path for path in candidates if path.is_file()]
    if not available:
        pytest.skip('retail TexturePack fixtures are unavailable')

    decoded_count = 0
    for path in available:
        raw = path.read_bytes()
        for offset, size, _name in find_texture_pack_regions(raw):
            pack = HP2TexturePack.from_bytes(raw[offset:offset + size])
            for entry in pack.entries:
                if not entry.swizzled:
                    continue
                rgba = pack.decode_rgba(entry)
                assert len(rgba) == entry.width * entry.height * 4
                assert entry.editable is True
                decoded_count += 1
    assert decoded_count >= 173


def test_mipmapped_swizzled_record_keeps_fixed_slot() -> None:
    path = fixture_path('global_inspect/INGAMEB.BUN')
    if not path.is_file():
        pytest.skip(f'fixture unavailable: {path}')
    raw = path.read_bytes()
    offset, size, _name = find_texture_pack_regions(raw)[0]
    pack = HP2TexturePack.from_bytes(raw[offset:offset + size])
    entry = next(item for item in pack.entries if item.name == 'TRACK_BARRIER_FRAME')
    assert entry.mip_tail_size > 0
    rgba = bytearray(pack.decode_rgba(entry))
    for y in range(12):
        for x in range(12):
            pos = (y * entry.width + x) * 4
            rgba[pos:pos + 4] = bytes((255, 0, 255, 255))
    before_size = len(pack.to_bytes())
    pack.replace_from_rgba(entry, bytes(rgba), entry.width, entry.height, palette_mode='new')
    assert len(pack.to_bytes()) == before_size
    reopened = HP2TexturePack.from_bytes(pack.to_bytes())
    assert len(reopened.decode_rgba(reopened.entries[entry.index])) == entry.width * entry.height * 4
