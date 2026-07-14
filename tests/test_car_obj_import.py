from pathlib import Path
from tests.fixture_paths import fixture_path
import struct

import pytest

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from hp2_mesh import parse_model_container, parse_track_model_library, write_model_obj
from hp2_obj_import import OBJImportError, read_obj, replace_model_container_from_obj, validate_obj_for_model

BMW_LZC = fixture_path('GEOMETRY(4).LZC')
VAUXHALL_LZC = fixture_path('GEOMETRY(3).LZC')


def _fixture(path: Path):
    if not path.exists():
        pytest.skip(f'geometry fixture unavailable: {path}')
    lzc = path.read_bytes()
    data = decompress_lzc_bytes(lzc)
    library = parse_track_model_library(data, strict=True)
    return lzc, data, library


def _container(data: bytes, model) -> bytes:
    size = struct.unpack_from('<I', data, model.source_offset + 4)[0]
    return data[model.source_offset:model.source_offset + 8 + size]


def _move_first_vertex(obj: Path, amount: float = 0.125) -> None:
    lines = obj.read_text(encoding='utf-8').splitlines()
    for index, line in enumerate(lines):
        if line.startswith('v '):
            fields = line.split()
            fields[1] = str(float(fields[1]) + amount)
            lines[index] = ' '.join(fields)
            break
    else:
        raise AssertionError('OBJ has no vertex')
    obj.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def test_exported_obj_is_true_noop_roundtrip(tmp_path: Path) -> None:
    _, data, library = _fixture(BMW_LZC)
    model = library.models[-1]
    raw = _container(data, model)
    obj = tmp_path / f'{model.name}.obj'
    write_model_obj(model, obj)

    result = replace_model_container_from_obj(raw, model, obj)

    assert result.container == raw
    assert result.changed_position_count == 0
    assert result.changed_uv_count == 0


def test_moved_vertex_rebuilds_fixed_size_component(tmp_path: Path) -> None:
    _, data, library = _fixture(BMW_LZC)
    model = library.models[-1]
    raw = _container(data, model)
    obj = tmp_path / f'{model.name}.obj'
    write_model_obj(model, obj)
    _move_first_vertex(obj)

    result = replace_model_container_from_obj(raw, model, obj)
    reparsed = parse_model_container(result.container)

    assert len(result.container) == len(raw)
    assert result.changed_position_count == 1
    assert result.changed_uv_count == 0
    assert reparsed.name == model.name
    assert reparsed.object_hash == model.object_hash
    assert reparsed.vertex_count == model.vertex_count
    assert reparsed.triangle_count == model.triangle_count
    assert reparsed.packets[0].positions[0][0] == pytest.approx(
        model.packets[0].positions[0][0] + 0.125, abs=2e-6
    )


def test_changed_component_reparses_in_complete_geometry_and_lzc(tmp_path: Path) -> None:
    template, data, library = _fixture(VAUXHALL_LZC)
    model = library.models[-1]
    raw = _container(data, model)
    obj = tmp_path / f'{model.name}.obj'
    write_model_obj(model, obj)
    _move_first_vertex(obj, 0.05)
    result = replace_model_container_from_obj(raw, model, obj)

    working = bytearray(data)
    working[model.source_offset:model.source_offset + len(raw)] = result.container
    rebuilt_data = bytes(working)
    reparsed = parse_track_model_library(rebuilt_data, strict=True)
    rebuilt_lzc = build_lzc_bytes(rebuilt_data, template=template, preserve_template_size=True)

    assert len(reparsed.models) == len(library.models)
    assert len(rebuilt_lzc) == len(template)
    assert decompress_lzc_bytes(rebuilt_lzc) == rebuilt_data



def _move_first_uv(obj: Path, amount: float = 0.03125) -> None:
    lines = obj.read_text(encoding='utf-8').splitlines()
    for index, line in enumerate(lines):
        if line.startswith('vt '):
            fields = line.split()
            fields[1] = str(float(fields[1]) + amount)
            lines[index] = ' '.join(fields)
            break
    else:
        raise AssertionError('OBJ has no UV')
    obj.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def test_body_lod_position_and_uv_edit_roundtrip(tmp_path: Path) -> None:
    _, data, library = _fixture(VAUXHALL_LZC)
    model = next(item for item in library.models if item.name == 'VAUXHALL_A')
    raw = _container(data, model)
    obj = tmp_path / f'{model.name}.obj'
    write_model_obj(model, obj)
    _move_first_vertex(obj, 0.02)
    _move_first_uv(obj, 0.015625)

    result = replace_model_container_from_obj(raw, model, obj)
    reparsed = parse_model_container(result.container)

    assert len(result.container) == len(raw)
    assert result.changed_position_count == 1
    assert result.changed_uv_count == 1
    assert reparsed.packets[0].positions[0][0] == pytest.approx(
        model.packets[0].positions[0][0] + 0.02, abs=2e-6
    )
    assert reparsed.packets[0].uvs[0][0] == pytest.approx(
        model.packets[0].uvs[0][0] + 0.015625, abs=2e-6
    )

def test_topology_change_is_rejected(tmp_path: Path) -> None:
    _, data, library = _fixture(BMW_LZC)
    model = library.models[-1]
    obj = tmp_path / f'{model.name}.obj'
    write_model_obj(model, obj)
    lines = obj.read_text(encoding='utf-8').splitlines()
    removed = False
    output = []
    for line in lines:
        if line.startswith('f ') and not removed:
            removed = True
            continue
        output.append(line)
    obj.write_text('\n'.join(output) + '\n', encoding='utf-8')

    mesh = read_obj(obj)
    with pytest.raises(OBJImportError, match='Triangle count mismatch'):
        validate_obj_for_model(mesh, model)
