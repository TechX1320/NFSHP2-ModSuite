from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from hp2_tpk import HP2TexturePack, read_png_rgba, resize_nearest_rgba
from texture_diagnostics import analyze_texture_usage, inspect_fast_test_texture_status


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_fast_test_status_detects_current_and_out_of_date_texture(tmp_path: Path) -> None:
    workspace = tmp_path / "game_work"
    extracted = workspace / "zzdata_extracted"
    texture = extracted / "ZZDATA" / "CARS" / "TEXTURES.BIN"
    texture.parent.mkdir(parents=True)
    payload = b"TEXTURE-CURRENT" * 13
    texture.write_bytes(payload)

    output_iso = tmp_path / "game_FAST_TEST.iso"
    offset_a = 128
    offset_b = 1024
    image = bytearray(2048)
    image[offset_a:offset_a + len(payload)] = payload
    image[offset_b:offset_b + len(payload)] = payload
    output_iso.write_bytes(image)

    manifest = workspace / "build" / "FAST_TEST" / "FAST_TEST_MANIFEST.json"
    manifest.parent.mkdir(parents=True)
    digest = hashlib.sha256(payload).hexdigest()
    manifest.write_text(json.dumps({
        "last_written": {
            "ZZDATA/CARS/TEXTURES.BIN": {
                "current_sha256": digest,
                "iso_offsets": [offset_a, offset_b],
            }
        },
        "output_iso": str(output_iso),
    }), encoding="utf-8")

    current = inspect_fast_test_texture_status(texture, extracted)
    assert current.state == "current"
    assert current.verified_slots == 2

    texture.write_bytes(payload[:-1] + b"X")
    stale = inspect_fast_test_texture_status(texture, extracted)
    assert stale.state == "out-of-date"
    assert "OUT OF DATE" in stale.summary


def test_uploaded_skin_build_report_is_for_shadow_only_revision() -> None:
    manifest = fixture_path("FAST_TEST_MANIFEST.json")
    shadow_only = fixture_path("TEXTURES(3).BIN")
    skin_modified = fixture_path("TEXTURES(4).BIN")
    if not all(path.exists() for path in (manifest, shadow_only, skin_modified)):
        pytest.skip("uploaded texture/manifest fixtures are unavailable")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    record = data["last_written"]["ZZDATA/CARS/TEXTURES.BIN"]
    assert record["current_sha256"] == _sha(shadow_only)
    assert record["current_sha256"] != _sha(skin_modified)


def test_vauxhall_geometry_references_skin1_not_skin2(tmp_path: Path) -> None:
    texture_path = fixture_path("TEXTURES.BIN.bak")
    geometry_lzc = fixture_path("GEOMETRY(5).LZC")
    if not texture_path.exists() or not geometry_lzc.exists():
        pytest.skip("uploaded Vauxhall texture/geometry fixtures are unavailable")

    extracted = tmp_path / "zzdata_extracted"
    car_dir = extracted / "ZZDATA" / "CARS" / "VAUXHALL"
    car_dir.mkdir(parents=True)
    shutil.copyfile(geometry_lzc, car_dir / "GEOMETRY.LZC")

    pack = HP2TexturePack.from_file(texture_path)
    skin2 = next(entry for entry in pack.entries if entry.name == "VAUXHALL_SKIN2")
    usage = analyze_texture_usage(pack, skin2, extracted)
    assert usage.geometry_path is not None
    assert usage.direct_reference_count == 0
    assert usage.base_texture_name == "VAUXHALL_SKIN1"
    assert usage.base_reference_count == 6
    assert usage.companion_name == "VAUXHALL_SKIN2B"
    assert "VAUXHALL_A" in usage.base_models


def test_skin_pair_import_changes_full_and_companion_slots() -> None:
    texture_path = fixture_path("TEXTURES.BIN.bak")
    png_path = fixture_path("VAUXHALL_SKIN2.png")
    if not texture_path.exists() or not png_path.exists():
        pytest.skip("uploaded skin fixtures are unavailable")

    original = texture_path.read_bytes()
    pack = HP2TexturePack.from_bytes(original)
    main = next(entry for entry in pack.entries if entry.name == "VAUXHALL_SKIN2")
    companion = next(entry for entry in pack.entries if entry.name == "VAUXHALL_SKIN2B")
    width, height, rgba = read_png_rgba(png_path)
    assert (width, height) == (main.width, main.height)

    before_main = bytes(pack.data[pack.image_slice(main)])
    before_companion = bytes(pack.data[pack.image_slice(companion)])
    pack.replace_from_rgba(main, rgba, width, height, palette_mode="new")
    small = resize_nearest_rgba(rgba, width, height, companion.width, companion.height)
    pack.replace_from_rgba(companion, small, companion.width, companion.height, palette_mode="new")

    assert bytes(pack.data[pack.image_slice(main)]) != before_main
    assert bytes(pack.data[pack.image_slice(companion)]) != before_companion
    assert len(pack.to_bytes()) == len(original)
