from __future__ import annotations

import struct
from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from track_extractor import (
    ExtractionOptions,
    detect_track_identity,
    extract_track_assets,
    find_companion_texture_packs,
    load_track_data,
)


def make_chunk(chunk_id: int, payload: bytes) -> bytes:
    return struct.pack('<II', chunk_id, len(payload)) + payload


def test_embedded_track_name_and_folder_name_are_detected():
    payload = bytearray(0xA4)
    payload[:len(b'Coastal Parklands T11')] = b'Coastal Parklands T11'
    payload[0x20:0x20 + len(b'track, NFS')] = b'track, NFS'
    payload[0x84:0x84 + len(b'Parkland')] = b'Parkland'
    data = make_chunk(0x34200, bytes(payload))

    identity = detect_track_identity(data, Path('TRACKB11.BUN'))
    assert identity.track_number == 11
    assert identity.embedded_name == 'Coastal Parklands T11'
    assert identity.friendly_name == 'Coastal Parklands'
    assert identity.location_name == 'Parkland'
    assert identity.folder_name == 'Track11_Coastal_Parklands_Extracted'


def test_track11_real_file_identity_and_companions():
    track = fixture_path('TRACKB11.LZC')
    location = fixture_path('TEX11LOCATION.BIN')
    track_textures = fixture_path('TEX11TRACK.BIN')
    if not (track.exists() and location.exists() and track_textures.exists()):
        pytest.skip('uploaded Track 11 fixtures are unavailable')

    data, header = load_track_data(track)
    identity = detect_track_identity(data, track)
    companions = find_companion_texture_packs(track, identity, Path('/mnt/data'))

    assert header is not None
    assert identity.embedded_name == 'Coastal Parklands T11'
    assert identity.friendly_name == 'Coastal Parklands'
    assert identity.location_name == 'Parkland'
    assert companions['location'] == location
    assert companions['track'] == track_textures


def test_track11_organized_extraction_smoke(tmp_path: Path):
    track = fixture_path('TRACKB11.LZC')
    location = fixture_path('TEX11LOCATION.BIN')
    track_textures = fixture_path('TEX11TRACK.BIN')
    if not (track.exists() and location.exists() and track_textures.exists()):
        pytest.skip('uploaded Track 11 fixtures are unavailable')

    output, summary = extract_track_assets(
        track,
        tmp_path,
        search_root=Path('/mnt/data'),
        options=ExtractionOptions(
            export_png_textures=False,
            export_raw_textures=False,
            export_obj_models=False,
            export_section_objs=False,
            export_complete_obj=False,
            export_raw_models=False,
            export_root_chunks=False,
            create_zip_archive=True,
        ),
    )

    assert output.name == 'Track11_Coastal_Parklands_Extracted'
    assert (output / 'README.md').exists()
    assert output.with_suffix('.zip').exists()
    assert (output / '00_Source_Files' / 'TRACKB11.LZC').exists()
    assert (output / '00_Source_Files' / 'TRACKB11.BUN').exists()
    assert (output / '00_Source_Files' / 'TEX11LOCATION.BIN').exists()
    assert (output / '00_Source_Files' / 'TEX11TRACK.BIN').exists()
    assert (output / '02_Models' / 'named_models.csv').exists()
    assert (output / '03_Track_Scene' / 'scenery_instances.csv').exists()
    assert (output / '04_Splines' / 'Main_Route_Spline_Visible_Ribbon.obj').exists()
    assert (output / '04_Splines' / 'Road_Corridor_Guide.obj').exists()
    assert summary['identity']['friendly_name'] == 'Coastal Parklands'
    assert summary['shareable_zip'].endswith('.zip')
    assert summary['inventory']['named_models'] == 1104
    assert summary['inventory']['scenery_instances'] == 8407
    assert summary['inventory']['spline_export']['main_route_point_count'] == 83
    assert summary['inventory']['spline_export']['road_quad_accepted_count'] == 551


def test_track11_mesh_decoder_finds_every_named_model():
    from hp2_mesh import parse_track_model_library

    track = fixture_path('TRACKB11.LZC')
    if not track.exists():
        pytest.skip('uploaded Track 11 fixture is unavailable')
    data, _header = load_track_data(track)
    library = parse_track_model_library(data, strict=True)
    assert len(library.models) == 1104
    assert not library.warnings
    assert sum(model.vertex_count for model in library.models) == 237119
    assert sum(model.triangle_count for model in library.models) == 133493

    arrow = next(model for model in library.models if model.name == 'XS_CORNERARROW_1_00')
    assert arrow.vertex_count == 4
    assert arrow.triangle_count == 2
    assert arrow.packets[0].uvs == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)]
