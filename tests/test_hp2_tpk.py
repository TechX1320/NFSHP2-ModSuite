from __future__ import annotations

from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from hp2_tpk import HP2TexturePack, decode_png_rgba, encode_png_rgba, read_png_rgba
from main import SUPPORTED_DIRECT_PATCH_NAMES


FIXTURE_CANDIDATES = [fixture_path('TEXTURES(6).BIN'), fixture_path('TEXTURES(2).BIN'), fixture_path('TEXTURES(1).BIN')]


def _fixture() -> Path:
    for candidate in FIXTURE_CANDIDATES:
        if candidate.exists():
            return candidate
    pytest.skip(f"uploaded texture fixture is unavailable: {FIXTURE_CANDIDATES}")


def test_hp2_car_texture_pack_parses_uploaded_fixture() -> None:
    pack = HP2TexturePack.from_file(_fixture())
    assert pack.info_name == 'CARTEXTURES'
    assert pack.info_path == r'Global\CarTextures.tpk'
    assert len(pack.entries) == 783
    assert pack.data_start == 0x1F680

    vauxhall = next(entry for entry in pack.entries if entry.name == 'VAUXHALL_SKIN1')
    assert (vauxhall.width, vauxhall.height) == (512, 320)
    assert vauxhall.compression_type == 4
    assert vauxhall.swizzled is False
    assert vauxhall.editable is True


def test_export_png_and_same_size_import_restore_roundtrip() -> None:
    original_raw = _fixture().read_bytes()
    pack = HP2TexturePack.from_bytes(original_raw)
    original = HP2TexturePack.from_bytes(original_raw)
    entry = next(entry for entry in pack.entries if entry.name == 'VAUXHALL_SKIN1')

    rgba = bytearray(pack.decode_rgba(entry))
    png = encode_png_rgba(entry.width, entry.height, bytes(rgba))
    width, height, decoded = decode_png_rgba(png)
    assert (width, height) == (entry.width, entry.height)
    assert decoded == bytes(rgba)

    # Make a clearly different opaque test patch while preserving dimensions.
    for y in range(32):
        for x in range(32):
            off = (y * entry.width + x) * 4
            rgba[off:off + 4] = bytes((255, 0, 255, 255))

    pack.replace_from_rgba(entry, bytes(rgba), entry.width, entry.height, palette_mode='new')
    modified_raw = pack.to_bytes()
    assert len(modified_raw) == len(original_raw)
    assert modified_raw != original_raw

    reopened = HP2TexturePack.from_bytes(modified_raw)
    reopened_entry = reopened.entries[entry.index]
    assert len(reopened.decode_rgba(reopened_entry)) == entry.width * entry.height * 4

    pack.restore_entry_bytes(entry, original)
    assert pack.to_bytes() == original_raw


def test_texture_bin_is_fast_iso_patch_candidate() -> None:
    assert 'TEXTURES.BIN' in SUPPORTED_DIRECT_PATCH_NAMES


def test_uploaded_vauxhall_shadow_png_changes_saved_container_bytes() -> None:
    png_path = fixture_path("VAUXHALL_SHADOWIG(1).png")
    if not png_path.exists():
        pytest.skip(f"uploaded PNG fixture is unavailable: {png_path}")
    original_raw = _fixture().read_bytes()
    pack = HP2TexturePack.from_bytes(original_raw)
    entry = next(item for item in pack.entries if item.name == "VAUXHALL_SHADOWIG")
    width, height, rgba = read_png_rgba(png_path)
    assert (width, height) == (128, 64)
    before = pack.to_bytes()
    pack.replace_from_rgba(entry, rgba, width, height, palette_mode="new")
    after = pack.to_bytes()
    changed = sum(a != b for a, b in zip(before, after))
    assert changed > 4000
    assert len(after) == len(before)
    assert after != before

    reopened = HP2TexturePack.from_bytes(after)
    reopened_entry = reopened.entry_by_index(entry.index)
    assert len(reopened.decode_rgba(reopened_entry)) == width * height * 4


def test_psmt4_swizzled_car_skin_is_previewable_and_editable() -> None:
    path = fixture_path('TEXTURES(6).BIN')
    if not path.exists():
        pytest.skip(f'uploaded texture fixture is unavailable: {path}')
    original_raw = path.read_bytes()
    pack = HP2TexturePack.from_bytes(original_raw)
    entry = next(item for item in pack.entries if item.name == '4DR_SEDAN02_SKIN1')

    assert entry.swizzled is True
    assert entry.compression_type == 4
    assert entry.editable is True
    rgba = bytearray(pack.decode_rgba(entry))
    assert len(rgba) == entry.width * entry.height * 4
    # The decoded atlas has visible wheel/body art rather than swizzle noise.
    assert len(set(rgba)) > 8

    for y in range(8):
        for x in range(8):
            off = (y * entry.width + x) * 4
            rgba[off:off + 4] = bytes((255, 0, 255, 255))
    pack.replace_from_rgba(entry, bytes(rgba), entry.width, entry.height, palette_mode='new')
    modified = pack.to_bytes()
    assert len(modified) == len(original_raw)
    assert modified != original_raw
    reopened = HP2TexturePack.from_bytes(modified)
    decoded = reopened.decode_rgba(reopened.entries[entry.index])
    assert len(decoded) == len(rgba)


def test_psmt8_swizzled_shadow_uses_linearized_clut() -> None:
    path = fixture_path('TEXTURES(6).BIN')
    if not path.exists():
        pytest.skip(f'uploaded texture fixture is unavailable: {path}')
    pack = HP2TexturePack.from_file(path)
    entry = next(item for item in pack.entries if item.name == '911TURBO_SHADOWFE')

    assert entry.swizzled is True
    assert entry.compression_type == 8
    assert entry.editable is True
    rgba = pack.decode_rgba(entry)
    alpha = rgba[3::4]
    assert min(alpha) == 0
    assert max(alpha) >= 250
    # The center of the shadow is opaque while the outer corner is clear.
    center = rgba[((entry.height // 2) * entry.width + entry.width // 2) * 4 + 3]
    corner = rgba[3]
    assert center > corner


def test_swizzled_texture_identity_import_preserves_exact_storage() -> None:
    path = fixture_path('TEXTURES(6).BIN')
    if not path.exists():
        pytest.skip(f'uploaded texture fixture is unavailable: {path}')
    for texture_name in ('4DR_SEDAN02_SKIN1', '911TURBO_SHADOWFE'):
        raw = path.read_bytes()
        pack = HP2TexturePack.from_bytes(raw)
        entry = next(item for item in pack.entries if item.name == texture_name)
        rgba = pack.decode_rgba(entry)
        pack.replace_from_rgba(entry, rgba, entry.width, entry.height, palette_mode='existing')
        assert pack.to_bytes() == raw


def test_psmt8_linear_dyntex_uses_gs_clut_order() -> None:
    path = fixture_path('global_inspect/DYNTEX.BIN')
    if not path.exists():
        pytest.skip(f'uploaded DYNAMIC texture fixture is unavailable: {path}')
    raw = path.read_bytes()
    pack = HP2TexturePack.from_bytes(raw)
    entry = next(item for item in pack.entries if item.name == 'LOADING')

    assert entry.compression_type == 8
    assert entry.swizzled is False
    stored_palette = bytes(pack.data[pack.palette_slice(entry)])
    logical_palette = pack.current_palette(entry)

    # GS CSM1 swaps the 8..15 and 16..23 groups inside each 32-entry block.
    # The image itself is linear, but the palette still needs that permutation.
    stored_16 = tuple(stored_palette[16 * 4:16 * 4 + 4])
    expected_8 = (stored_16[0], stored_16[1], stored_16[2], min(255, stored_16[3] * 2))
    assert logical_palette[8] == expected_8

    # Identity import must restore both the linear image and GS-ordered palette.
    rgba = pack.decode_rgba(entry)
    pack.replace_from_rgba(entry, rgba, entry.width, entry.height, palette_mode='existing')
    assert pack.to_bytes() == raw
