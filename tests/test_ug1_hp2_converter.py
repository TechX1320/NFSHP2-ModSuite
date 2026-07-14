from pathlib import Path
from tests.fixture_paths import fixture_path
import tempfile
import zipfile

import pytest

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from hp2_mesh import parse_track_model_library
from ug1_hp2_converter import (
    PACKET_MODE_SINGLE_STRIP,
    PACKET_MODE_TRIANGLE_SAFE,
    build_exact_component_conversion,
    build_experimental_lod_chain,
    build_experimental_lod_chain_fitting_bin_slot,
    load_ug1_mesh,
)

UG1_GEOMETRY = fixture_path('GEOMETRY(7).BIN')
OPEL_ARCHIVE = fixture_path('OPEL.zip')


def test_uploaded_focus_base_mesh_decodes_to_indexed_triangles():
    if not UG1_GEOMETRY.exists():
        pytest.skip('uploaded UG1 Focus GEOMETRY.BIN fixture is unavailable')
    mesh = load_ug1_mesh(UG1_GEOMETRY, 'FOCUS_BASE_A')
    assert len(mesh.vertices) == 20676
    assert mesh.declared_face_records == 21395
    assert len(mesh.faces) == 12734
    assert mesh.material_count == 5


def test_focus_compiles_into_opel_abcd_chain_for_growing_archive():
    if not UG1_GEOMETRY.exists() or not OPEL_ARCHIVE.exists():
        pytest.skip('uploaded UG1 or HP2 Opel fixture is unavailable')
    with tempfile.TemporaryDirectory() as temp_name:
        root = Path(temp_name)
        with zipfile.ZipFile(OPEL_ARCHIVE) as archive:
            archive.extractall(root)
        geometry_bin = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.BIN')
        geometry_lzc = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.LZC')
        original_data = geometry_bin.read_bytes()
        original_lzc = geometry_lzc.read_bytes()
        rebuilt, results = build_experimental_lod_chain(
            ug1_geometry_path=UG1_GEOMETRY,
            source_mesh_name='FOCUS_BASE_A',
            hp2_geometry_data=original_data,
            target_budgets=[
                ('OPEL_A', 2400),
                ('OPEL_B', 1200),
                ('OPEL_C', 750),
                ('OPEL_D', 600),
            ],
        )
        assert [row.target_component_name for row in results] == ['OPEL_A', 'OPEL_B', 'OPEL_C', 'OPEL_D']
        assert all(row.packet_count > 0 for row in results)
        assert results[0].simplified_triangles > results[1].simplified_triangles
        library = parse_track_model_library(rebuilt, strict=True)
        names = {model.name for model in library.models}
        assert {'OPEL_A', 'OPEL_B', 'OPEL_C', 'OPEL_D'}.issubset(names)
        # Auxiliary donor parts must remain present.
        assert {'OPEL_SIDE_MIRROR_LEFT', 'OPEL_BRAKE_FRONT', 'OPEL_LICENSE_PLATE_REAR'}.issubset(names)
        # The topology-safe packet compiler intentionally emits more data than
        # the original donor. Growing-ZZDATA mode must therefore permit a
        # variable-size LZC while still proving exact BIN/LZC synchronization.
        packed = build_lzc_bytes(rebuilt, template=original_lzc, preserve_template_size=False)
        assert decompress_lzc_bytes(packed) == rebuilt


def test_focus_exact_single_strip_preserves_full_source_mesh_and_donor_lods():
    if not UG1_GEOMETRY.exists() or not OPEL_ARCHIVE.exists():
        pytest.skip('uploaded UG1 or HP2 Opel fixture is unavailable')
    with tempfile.TemporaryDirectory() as temp_name:
        root = Path(temp_name)
        with zipfile.ZipFile(OPEL_ARCHIVE) as archive:
            archive.extractall(root)
        geometry_bin = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.BIN')
        original_data = geometry_bin.read_bytes()
        original_library = parse_track_model_library(original_data, strict=True)
        original_names = {model.name for model in original_library.models}

        rebuilt, results = build_exact_component_conversion(
            ug1_geometry_path=UG1_GEOMETRY,
            source_mesh_name='FOCUS_BASE_A',
            hp2_geometry_data=original_data,
            target_component_name='OPEL_A',
            packet_mode=PACKET_MODE_SINGLE_STRIP,
        )
        assert len(results) == 1
        result = results[0]
        assert result.packet_mode == PACKET_MODE_SINGLE_STRIP
        assert result.source_vertices == 20676
        assert result.source_triangles == 12734
        assert result.simplified_vertices == 20676
        assert result.simplified_triangles == 12734
        assert result.packet_primitives == 12734
        assert result.packet_count > 0
        assert len(rebuilt) > len(original_data)

        rebuilt_library = parse_track_model_library(rebuilt, strict=True)
        rebuilt_names = {model.name for model in rebuilt_library.models}
        assert rebuilt_names == original_names
        # Only A is replaced in exact mode. Lower LOD and auxiliary names stay.
        assert {'OPEL_B', 'OPEL_C', 'OPEL_D', 'OPEL_SIDE_MIRROR_LEFT', 'OPEL_BRAKE_FRONT'}.issubset(rebuilt_names)


def test_focus_exact_triangle_safe_emits_one_packet_per_source_triangle():
    if not UG1_GEOMETRY.exists() or not OPEL_ARCHIVE.exists():
        pytest.skip('uploaded UG1 or HP2 Opel fixture is unavailable')
    with tempfile.TemporaryDirectory() as temp_name:
        root = Path(temp_name)
        with zipfile.ZipFile(OPEL_ARCHIVE) as archive:
            archive.extractall(root)
        geometry_bin = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.BIN')
        original_data = geometry_bin.read_bytes()

        rebuilt, results = build_exact_component_conversion(
            ug1_geometry_path=UG1_GEOMETRY,
            source_mesh_name='FOCUS_BASE_A',
            hp2_geometry_data=original_data,
            target_component_name='OPEL_A',
            packet_mode=PACKET_MODE_TRIANGLE_SAFE,
        )
        result = results[0]
        assert result.packet_mode == PACKET_MODE_TRIANGLE_SAFE
        assert result.packet_count == result.source_triangles == 12734
        assert result.packet_primitives == result.source_triangles
        assert len(rebuilt) > len(original_data)
        parse_track_model_library(rebuilt, strict=True)


def test_focus_auto_fits_original_bin_and_lzc_slots():
    if not UG1_GEOMETRY.exists() or not OPEL_ARCHIVE.exists():
        pytest.skip('uploaded UG1 or HP2 Opel fixture is unavailable')
    with tempfile.TemporaryDirectory() as temp_name:
        root = Path(temp_name)
        with zipfile.ZipFile(OPEL_ARCHIVE) as archive:
            archive.extractall(root)
        geometry_bin = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.BIN')
        geometry_lzc = next(path for path in root.rglob('*') if path.is_file() and path.name.upper() == 'GEOMETRY.LZC')
        original_data = geometry_bin.read_bytes()
        original_lzc = geometry_lzc.read_bytes()
        rebuilt, results, scale, fitted_budgets = build_experimental_lod_chain_fitting_bin_slot(
            ug1_geometry_path=UG1_GEOMETRY,
            source_mesh_name='FOCUS_BASE_A',
            hp2_geometry_data=original_data,
            target_budgets=[
                ('OPEL_A', 2400),
                ('OPEL_B', 1200),
                ('OPEL_C', 750),
                ('OPEL_D', 600),
            ],
            target_geometry_size=len(original_data),
        )
        assert len(rebuilt) == len(original_data)
        assert scale < 1.0
        assert len(fitted_budgets) == 4
        assert all(row.packet_count > 0 for row in results)
        parse_track_model_library(rebuilt, strict=True)
        packed = build_lzc_bytes(rebuilt, template=original_lzc, preserve_template_size=True)
        assert len(packed) == len(original_lzc)
        assert decompress_lzc_bytes(packed) == rebuilt
