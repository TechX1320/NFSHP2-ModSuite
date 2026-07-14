from pathlib import Path
from tests.fixture_paths import fixture_path

import pytest

from car_assembly import build_assembly_scene, load_globalb_wheels
from car_geometry import parse_globalb_refs
from ea_comp_lzc import decompress_lzc_bytes
from hp2_mesh import parse_track_model_library

GLOBALB = fixture_path('GLOBALB(3).LZC')
VAUXHALL_GEOMETRY = fixture_path('GEOMETRY(3).LZC')
BMW_GEOMETRY = fixture_path('GEOMETRY(4).LZC')


def _wheel_fixture(car_id: str):
    if not GLOBALB.exists():
        pytest.skip('uploaded GLOBALB fixture unavailable')
    ref = next(ref for ref in parse_globalb_refs(GLOBALB) if ref.car_id == car_id)
    return ref, load_globalb_wheels(GLOBALB, ref.record_offset)


def _library(path: Path):
    if not path.exists():
        pytest.skip(f'geometry fixture unavailable: {path}')
    return parse_track_model_library(decompress_lzc_bytes(path.read_bytes()), strict=True)


def test_vauxhall_globalb_wheel_records_are_decoded() -> None:
    ref, wheels = _wheel_fixture('VAUXHALL')

    assert [wheel.record_relative_offset for wheel in wheels] == [0x120, 0x140, 0x160, 0x180]
    assert [wheel.wheel_index for wheel in wheels] == [0, 1, 2, 3]
    assert wheels[0].label == 'Front left'
    assert wheels[0].position == pytest.approx((1.108, 0.734, 0.140), abs=1e-5)
    assert wheels[1].position == pytest.approx((1.108, -0.734, 0.140), abs=1e-5)
    assert wheels[2].position == pytest.approx((-1.223, -0.740, 0.150), abs=1e-5)
    assert wheels[3].position == pytest.approx((-1.223, 0.740, 0.150), abs=1e-5)
    assert wheels[0].radius == pytest.approx(0.312, abs=1e-5)
    assert wheels[0].full_width == pytest.approx(0.350, abs=1e-5)
    assert wheels[0].absolute_offset == ref.record_offset + 0x120


def test_bmwm5_wheelbase_and_track_are_plausible() -> None:
    _, wheels = _wheel_fixture('BMWM5')
    front_x = (wheels[0].x + wheels[1].x) / 2.0
    rear_x = (wheels[2].x + wheels[3].x) / 2.0

    assert abs(front_x - rear_x) == pytest.approx(2.931, abs=1e-5)
    assert abs(wheels[0].y - wheels[1].y) == pytest.approx(1.590, abs=1e-5)
    assert abs(wheels[2].y - wheels[3].y) == pytest.approx(1.590, abs=1e-5)
    assert wheels[0].radius == pytest.approx(0.326, abs=1e-5)
    assert wheels[2].radius == pytest.approx(0.324, abs=1e-5)


def test_assembly_scene_instances_tires_and_brakes_at_all_four_wheels() -> None:
    _, wheels = _wheel_fixture('VAUXHALL')
    library = _library(VAUXHALL_GEOMETRY)
    scene = build_assembly_scene(library, wheels, 'A')

    body = [instance for instance in scene.instances if instance.category == 'Body']
    tires = [instance for instance in scene.instances if instance.category == 'Wheels / tires']
    brakes = [instance for instance in scene.instances if instance.category == 'Brakes']

    assert len(body) == 1
    assert body[0].model.name == 'VAUXHALL_A'
    assert len(tires) == 4
    assert len(brakes) == 4
    assert [instance.translation for instance in tires] == pytest.approx([wheel.position for wheel in wheels], abs=1e-6)
    assert scene.world_bounds[0][0] < -1.8
    assert scene.world_bounds[1][0] > 1.8


def test_globalb_radius_and_width_match_decoded_tire_mesh_scale() -> None:
    _, wheels = _wheel_fixture('VAUXHALL')
    library = _library(VAUXHALL_GEOMETRY)
    tire = next(model for model in library.models if model.name == 'VAUXHALL_TIRE_FRONT_A')
    mesh_radius = max(
        abs(tire.bbox_min[0]), abs(tire.bbox_max[0]),
        abs(tire.bbox_min[2]), abs(tire.bbox_max[2]),
    )
    mesh_width = tire.bbox_max[1] - tire.bbox_min[1]

    assert mesh_radius == pytest.approx(wheels[0].radius, abs=0.015)
    assert mesh_width == pytest.approx(wheels[0].full_width, abs=0.05)

from dataclasses import replace

from car_assembly import parse_globalb_wheels, replace_globalb_wheels, validate_wheel_fitments
from ea_comp_lzc import build_lzc_bytes


def test_wheel_fitment_replacement_changes_only_selected_record_fields() -> None:
    if not GLOBALB.exists():
        pytest.skip('uploaded GLOBALB fixture unavailable')
    raw = GLOBALB.read_bytes()
    data = decompress_lzc_bytes(raw)
    ref = next(ref for ref in parse_globalb_refs(GLOBALB) if ref.car_id == 'VAUXHALL')
    original = parse_globalb_wheels(data, ref.record_offset)
    edited = list(original)
    edited[0] = replace(edited[0], z=edited[0].z + 0.25, radius=edited[0].radius + 0.02)
    edited[1] = replace(edited[1], z=edited[1].z + 0.25, radius=edited[1].radius + 0.02)

    validate_wheel_fitments(edited)
    updated = replace_globalb_wheels(data, ref.record_offset, edited)
    decoded = parse_globalb_wheels(updated, ref.record_offset)

    assert decoded[0].z == pytest.approx(original[0].z + 0.25, abs=1e-6)
    assert decoded[1].radius == pytest.approx(original[1].radius + 0.02, abs=1e-6)
    assert decoded[0].wheel_index == original[0].wheel_index
    assert decoded[0].unknown_side_value == original[0].unknown_side_value
    assert decoded[0].unknown_last_value == original[0].unknown_last_value

    start = ref.record_offset + 0x120
    end = ref.record_offset + 0x1A0
    assert updated[:start] == data[:start]
    assert updated[end:] == data[end:]


def test_edited_globalb_wheels_recompress_to_original_slot_size() -> None:
    if not GLOBALB.exists():
        pytest.skip('uploaded GLOBALB fixture unavailable')
    raw = GLOBALB.read_bytes()
    data = decompress_lzc_bytes(raw)
    ref = next(ref for ref in parse_globalb_refs(GLOBALB) if ref.car_id == 'VAUXHALL')
    wheels = parse_globalb_wheels(data, ref.record_offset)
    edited = [replace(wheel, radius=wheel.radius * 1.05) for wheel in wheels]
    updated = replace_globalb_wheels(data, ref.record_offset, edited)

    rebuilt = build_lzc_bytes(updated, template=raw, preserve_template_size=True)

    assert len(rebuilt) == len(raw)
    assert decompress_lzc_bytes(rebuilt) == updated
