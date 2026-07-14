from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from hp2_mesh import parse_track_model_library
from ug1_geometry import build_comparison_report, inspect_ug1_package, parse_ug1_geometry


UG1_ARCHIVE = fixture_path('FocusSedanUG1.7z')
UG1_GEOMETRY = fixture_path('focus_ug1/FOCUS/GEOMETRY.BIN')
HP2_GEOMETRY = fixture_path('GEOMETRY(6).BIN')


def test_uploaded_ug1_focus_geometry_inventory():
    if not UG1_GEOMETRY.exists():
        pytest.skip('extracted UG1 Focus fixture is unavailable')
    summary = parse_ug1_geometry(UG1_GEOMETRY)
    assert summary.mesh_count == 15
    assert summary.total_vertices == 86981
    assert summary.total_faces == 103546
    names = {mesh.name for mesh in summary.meshes}
    assert 'FOCUS_BASE_A' in names
    assert 'FOCUS_KITW01_BODY_A' in names
    assert 'FOCUS_KIT00_WHEEL_A' in names


def test_uploaded_7z_package_inspection_and_hp2_comparison():
    if not UG1_ARCHIVE.exists() or not HP2_GEOMETRY.exists():
        pytest.skip('UG1 archive or HP2 geometry fixture is unavailable')
    package = inspect_ug1_package(UG1_ARCHIVE)
    assert package.geometry.mesh_count == 15
    assert package.textures_magic == 0xB3300000
    assert package.textures_path and package.textures_path.upper().endswith('TEXTURES.BIN')
    hp2 = parse_track_model_library(HP2_GEOMETRY.read_bytes(), strict=True)
    report = build_comparison_report(package, hp2.models, 'VAUXHALL')
    comparison = report['format_comparison']
    assert comparison['direct_file_swap_supported'] is False
    assert comparison['ug1_geometry_magic'] == '0x80134000'
    assert comparison['hp2_model_container'].startswith('0x80034002')
    assert report['converter_feasibility']['missing_building_blocks']

from ug1_geometry import build_normalized_car_project_manifest, parse_u1car


def test_u1car_cfg1_header_and_manifest_provenance(tmp_path):
    cfg = tmp_path / 'focus.u1car'
    cfg.write_bytes(b'CFG1' + (1).to_bytes(4, 'little') + b'NFS-CfgEd by nfsu360\0'.ljust(32, b'\0') + b'encoded')
    summary = parse_u1car(cfg)
    assert summary.magic == 'CFG1'
    assert summary.format_version == 1
    assert summary.producer == 'NFS-CfgEd by nfsu360'
    assert summary.payload_decoded is False

from ug1_geometry import parse_ug1_textures


def test_uploaded_ug1_texture_pack_outer_structure():
    fixture = fixture_path('TEXTURES(5).BIN')
    if not fixture.exists():
        pytest.skip('uploaded UG1 TEXTURES.BIN fixture is unavailable')
    summary = parse_ug1_textures(fixture)
    assert summary.magic == 0xB3300000
    assert summary.file_size == 422104
    assert summary.chunk_count >= 2
    assert '0xB3310000' in summary.chunk_ids
    assert '0xB3320000' in summary.chunk_ids
