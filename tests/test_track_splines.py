from __future__ import annotations

import json
from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from track_extractor import load_track_data
from track_splines import export_track_splines, parse_track_spline_data


def _track11_data() -> bytes:
    path = fixture_path('TRACKB11.LZC')
    if not path.exists():
        pytest.skip('uploaded Track 11 fixture is unavailable')
    data, _header = load_track_data(path)
    return data


def test_track11_route_spline_and_road_corridor_are_decoded() -> None:
    result = parse_track_spline_data(_track11_data())

    assert result.header.version == 0x100
    assert result.header.point_count_a == 83
    assert result.header.point_count_b == 83
    assert result.header.nominal_length == pytest.approx(6488.41357421875)
    assert len(result.points) == 83
    assert result.points[0].distance == pytest.approx(0.0)
    assert result.points[0].x == pytest.approx(69.7250747680664)
    assert result.points[0].y == pytest.approx(-760.442626953125)
    assert result.points[-1].distance == pytest.approx(6444.28515625)

    assert result.road_quad_declared_count == 566
    assert len(result.road_quads) == 566
    assert len(result.valid_road_quads) == 551
    assert len(result.related_chunks) == 3


def test_track11_spline_handoff_files_are_created(tmp_path: Path) -> None:
    summary = export_track_splines(_track11_data(), tmp_path)

    expected = {
        'Main_Route_Spline.csv',
        'Main_Route_Spline.json',
        'Main_Route_Spline_2D.obj',
        'Main_Route_Spline_Projected_3D.obj',
        'Main_Route_Spline_Visible_Ribbon.obj',
        'Road_Corridor_Quads.csv',
        'Road_Corridor_Quads.json',
        'Road_Corridor_Guide.obj',
        'Road_Centerline_Segments.obj',
        'Spline_and_Road_Corridor_Preview.svg',
        'spline_summary.json',
        'README.md',
    }
    assert expected.issubset({path.name for path in tmp_path.iterdir() if path.is_file()})
    assert len(list((tmp_path / 'Raw_Spline_Chunks').glob('*.bin'))) == 3
    assert summary['main_route_point_count'] == 83
    assert summary['road_quad_accepted_count'] == 551

    route = json.loads((tmp_path / 'Main_Route_Spline.json').read_text(encoding='utf-8'))
    assert route['points'][0]['projected_world_z'] is not None
    assert route['coordinate_system'].startswith('X/Y horizontal')

    corridor_text = (tmp_path / 'Road_Corridor_Guide.obj').read_text(encoding='utf-8')
    assert corridor_text.count('\nf ') == 551
    ribbon_text = (tmp_path / 'Main_Route_Spline_Visible_Ribbon.obj').read_text(encoding='utf-8')
    assert ribbon_text.count('\nf ') == 82
