from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from hp2_mesh import parse_track_model_library, write_material_library, write_model_obj_shared
from track_extractor import load_track_data


TRACK = fixture_path('TRACKB11.LZC')


def _library():
    if not TRACK.exists():
        pytest.skip('uploaded Track 11 fixture is unavailable')
    data, _ = load_track_data(TRACK)
    return parse_track_model_library(data, strict=True)


def test_simple_sign_exports_as_real_obj(tmp_path: Path) -> None:
    library = _library()
    model = next(item for item in library.models if item.name == 'XS_CORNERARROW_1_00')
    mtl = tmp_path / 'materials.mtl'
    write_material_library([model], mtl)
    obj = tmp_path / 'arrow.obj'
    _, vertices, triangles = write_model_obj_shared(model, obj, mtl)

    text = obj.read_text(encoding='utf-8')
    assert vertices == 4
    assert triangles == 2
    assert sum(1 for line in text.splitlines() if line.startswith('v ')) == 4
    assert sum(1 for line in text.splitlines() if line.startswith('vt ')) == 4
    assert sum(1 for line in text.splitlines() if line.startswith('f ')) == 2
    assert 'mtllib materials.mtl' in text
