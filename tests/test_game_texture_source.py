from __future__ import annotations

import shutil
from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from ea_comp_lzc import decompress_lzc_bytes
from game_texture_source import open_texture_source, save_texture_source
from hp2_tpk import HP2TexturePack


FRONTB_FIXTURE = fixture_path('frontend_inspect/FRONTB.BUN')
FRONTB_LZC_FIXTURE = fixture_path('frontend_inspect/FRONTB.LZC')
DYNTEX_FIXTURE = fixture_path('global_inspect/DYNTEX.BIN')


def _require(*paths: Path) -> None:
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        pytest.skip('uploaded game-texture fixture(s) unavailable: ' + ', '.join(missing))


def test_frontb_embedded_texture_save_keeps_bun_lzc_synchronized(tmp_path: Path) -> None:
    _require(FRONTB_FIXTURE, FRONTB_LZC_FIXTURE)
    bun = tmp_path / 'FRONTB.BUN'
    lzc = tmp_path / 'FRONTB.LZC'
    shutil.copy2(FRONTB_FIXTURE, bun)
    shutil.copy2(FRONTB_LZC_FIXTURE, lzc)

    document = open_texture_source(bun)
    assert document.pack_name == 'FRONTEND'
    assert document.pack_offset > 0
    pack = HP2TexturePack.from_bytes(document.pack_bytes())
    entry = next(item for item in pack.entries if item.name == 'LOGO_NFS')
    assert entry.editable and entry.compression_type == 4

    rgba = bytearray(pack.decode_rgba(entry))
    for offset in range(0, len(rgba), 4):
        if rgba[offset + 3]:
            rgba[offset:offset + 4] = bytes((0, 255, 0, 255))
            break
    pack.replace_from_rgba(entry, bytes(rgba), entry.width, entry.height, palette_mode='new')
    saved = save_texture_source(document, pack.to_bytes())

    assert saved.bun_path and saved.lzc_path
    assert saved.bun_path.read_bytes() == decompress_lzc_bytes(saved.lzc_path.read_bytes())
    assert saved.pack_bytes() == pack.to_bytes()
    assert saved.bun_path.with_suffix('.BUN.bak').is_file()
    assert saved.lzc_path.with_suffix('.LZC.bak').is_file()


def test_standalone_dyntex_8bit_and_frontb_32bit_are_editable(tmp_path: Path) -> None:
    _require(DYNTEX_FIXTURE, FRONTB_FIXTURE, FRONTB_LZC_FIXTURE)
    dyntex = tmp_path / 'DYNTEX.BIN'
    shutil.copy2(DYNTEX_FIXTURE, dyntex)
    document = open_texture_source(dyntex)
    pack = HP2TexturePack.from_bytes(document.pack_bytes())
    loading = next(item for item in pack.entries if item.name == 'LOADING')
    assert loading.compression_type == 8 and loading.editable
    rgba = bytearray(pack.decode_rgba(loading))
    rgba[0:4] = bytes((255, 0, 255, 255))
    pack.replace_from_rgba(loading, bytes(rgba), loading.width, loading.height, palette_mode='new')
    saved = save_texture_source(document, pack.to_bytes())
    assert saved.pack_bytes() == pack.to_bytes()

    frontb = open_texture_source(FRONTB_FIXTURE)
    front_pack = HP2TexturePack.from_bytes(frontb.pack_bytes())
    splash = next(item for item in front_pack.entries if item.name == 'SPLASH_SCREEN')
    assert splash.compression_type == 32 and splash.editable
    splash_rgba = bytearray(front_pack.decode_rgba(splash))
    splash_rgba[0:4] = bytes((255, 0, 0, 127))
    front_pack.replace_from_rgba(splash, bytes(splash_rgba), splash.width, splash.height)
    assert front_pack.decode_rgba(splash)[:4] == bytes((255, 0, 0, 127))
