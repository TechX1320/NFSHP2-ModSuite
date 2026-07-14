#!/usr/bin/env python3
"""Route-spline and road-corridor extraction for NFS Hot Pursuit 2 PS2 tracks.

The retail PS2 track bundle contains a compact 2D route spline in chunk
0x80034147 and a 3D road-corridor/road-quad table in chunk 0x80034800.
This module preserves the raw chunks and exports small artist-friendly
OBJ/CSV/JSON/SVG guides without requiring the complete flattened track OBJ.
"""

from __future__ import annotations

import csv
import json
import math
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class _Chunk:
    offset: int
    chunk_id: int
    payload_size: int
    payload_offset: int
    end_offset: int

    @property
    def total_size(self) -> int:
        return self.payload_size + 8


@dataclass(frozen=True)
class RouteSplineHeader:
    version: int
    point_count_a: int
    point_count_b: int
    start_distance: float
    nominal_length: float
    scale: float
    header_start_x: float
    header_start_y: float
    header_finish_x: float
    header_finish_y: float
    trailing_value: float
    root_chunk_offset: int
    header_chunk_offset: int
    points_chunk_offset: int


@dataclass(frozen=True)
class RouteSplinePoint:
    index: int
    distance: float
    x: float
    y: float
    flag_a: int
    flag_b: int
    projected_z: Optional[float] = None
    nearest_road_quad_index: Optional[int] = None
    nearest_road_distance_2d: Optional[float] = None


@dataclass(frozen=True)
class RoadQuad:
    source_index: int
    a: Tuple[float, float, float]
    b: Tuple[float, float, float]
    c: Tuple[float, float, float]
    d: Tuple[float, float, float]
    extra_a: float
    extra_b: float
    extra_c: float
    extra_d: float
    center_x: float
    center_y: float
    center_z: float
    start_center_x: float
    start_center_y: float
    start_center_z: float
    end_center_x: float
    end_center_y: float
    end_center_z: float
    width_start: float
    width_end: float
    segment_length: float
    maximum_edge: float
    accepted: bool
    rejection_reason: str


@dataclass(frozen=True)
class SplineParseResult:
    header: RouteSplineHeader
    points: Tuple[RouteSplinePoint, ...]
    road_quad_declared_count: int
    road_quads: Tuple[RoadQuad, ...]
    valid_road_quads: Tuple[RoadQuad, ...]
    related_chunks: Tuple[Tuple[int, int, bytes], ...]


def _iter_chunks(data: bytes, start: int = 0, size: Optional[int] = None) -> Iterator[_Chunk]:
    end = len(data) if size is None else start + size
    if start < 0 or end > len(data) or start > end:
        raise ValueError("Invalid chunk range.")
    pos = start
    while pos + 8 <= end:
        chunk_id, payload_size = struct.unpack_from("<II", data, pos)
        payload_offset = pos + 8
        next_pos = payload_offset + payload_size
        if next_pos > end:
            raise ValueError(
                f"Chunk 0x{chunk_id:08X} at 0x{pos:X} overruns parent range ending at 0x{end:X}."
            )
        yield _Chunk(pos, chunk_id, payload_size, payload_offset, next_pos)
        pos = next_pos
    if pos != end:
        raise ValueError(f"Chunk range ended at 0x{pos:X}; expected 0x{end:X}.")


def _root_chunk_map(data: bytes) -> Dict[int, _Chunk]:
    result: Dict[int, _Chunk] = {}
    for chunk in _iter_chunks(data):
        result.setdefault(chunk.chunk_id, chunk)
    return result


def _child_chunk_map(data: bytes, parent: _Chunk) -> Dict[int, _Chunk]:
    return {chunk.chunk_id: chunk for chunk in _iter_chunks(data, parent.payload_offset, parent.payload_size)}


def _chunk_bytes(data: bytes, chunk: _Chunk) -> bytes:
    return data[chunk.offset:chunk.end_offset]


def _distance3(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((float(a[index]) - float(b[index])) ** 2 for index in range(3)))


def _distance2(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _midpoint(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return tuple((float(a[index]) + float(b[index])) * 0.5 for index in range(3))  # type: ignore[return-value]


def _parse_route_spline(data: bytes, root: _Chunk) -> Tuple[RouteSplineHeader, List[RouteSplinePoint]]:
    children = _child_chunk_map(data, root)
    header_chunk = children.get(0x00034148)
    points_chunk = children.get(0x00034149)
    if header_chunk is None or points_chunk is None:
        raise ValueError("Route spline chunk 0x80034147 is missing 0x34148 or 0x34149.")
    if header_chunk.payload_size < 40:
        raise ValueError("Route spline header is shorter than 40 bytes.")

    values = struct.unpack_from("<IHH8f", data, header_chunk.payload_offset)
    header = RouteSplineHeader(
        version=values[0],
        point_count_a=values[1],
        point_count_b=values[2],
        start_distance=values[3],
        nominal_length=values[4],
        scale=values[5],
        header_start_x=values[6],
        header_start_y=values[7],
        header_finish_x=values[8],
        header_finish_y=values[9],
        trailing_value=values[10],
        root_chunk_offset=root.offset,
        header_chunk_offset=header_chunk.offset,
        points_chunk_offset=points_chunk.offset,
    )

    payload = data[points_chunk.payload_offset:points_chunk.end_offset]
    if len(payload) < 20:
        raise ValueError("Route spline point payload is too short.")
    # The point payload begins with a 16-byte endpoint/flag preamble and ends
    # with a 4-byte zero sentinel in the retail tracks examined so far.
    available = max(0, (len(payload) - 20) // 20)
    requested = min(header.point_count_a, header.point_count_b)
    point_count = min(requested, available)
    if point_count <= 0:
        raise ValueError("Route spline reports no usable points.")

    points: List[RouteSplinePoint] = []
    for index in range(point_count):
        offset = 16 + index * 20
        distance, x, y, flag_a, flag_b = struct.unpack_from("<3f2I", payload, offset)
        if not all(math.isfinite(value) for value in (distance, x, y)):
            raise ValueError(f"Route spline point {index} contains a non-finite value.")
        points.append(RouteSplinePoint(index, distance, x, y, flag_a, flag_b))
    return header, points


def _parse_road_quads(
    data: bytes,
    root: _Chunk,
    *,
    maximum_accepted_edge: float = 100.0,
) -> Tuple[int, List[RoadQuad]]:
    children = _child_chunk_map(data, root)
    header_chunk = children.get(0x00034801)
    records_chunk = children.get(0x00034802)
    if records_chunk is None:
        raise ValueError("Road corridor chunk 0x80034800 is missing 0x34802.")
    declared_count = 0
    if header_chunk is not None and header_chunk.payload_size >= 4:
        declared_count = struct.unpack_from("<I", data, header_chunk.payload_offset)[0]

    record_count = records_chunk.payload_size // 64
    quads: List[RoadQuad] = []
    for index in range(record_count):
        values = struct.unpack_from("<16f", data, records_chunk.payload_offset + index * 64)
        a = (values[0], values[1], values[2])
        b = (values[4], values[5], values[6])
        c = (values[8], values[9], values[10])
        d = (values[12], values[13], values[14])
        all_values = (*a, *b, *c, *d)
        reason = ""
        accepted = True
        if not all(math.isfinite(value) for value in all_values):
            accepted = False
            reason = "non-finite coordinate"

        edges = (_distance3(a, b), _distance3(b, c), _distance3(c, d), _distance3(d, a))
        maximum_edge = max(edges)
        if accepted and maximum_edge > maximum_accepted_edge:
            accepted = False
            reason = f"maximum edge {maximum_edge:.3f} exceeds {maximum_accepted_edge:.3f}"

        start_center = _midpoint(a, d)
        end_center = _midpoint(b, c)
        center = tuple((a[n] + b[n] + c[n] + d[n]) * 0.25 for n in range(3))
        width_start = _distance3(a, d)
        width_end = _distance3(b, c)
        segment_length = _distance3(start_center, end_center)
        quads.append(RoadQuad(
            source_index=index,
            a=a,
            b=b,
            c=c,
            d=d,
            extra_a=values[3],
            extra_b=values[7],
            extra_c=values[11],
            extra_d=values[15],
            center_x=center[0],
            center_y=center[1],
            center_z=center[2],
            start_center_x=start_center[0],
            start_center_y=start_center[1],
            start_center_z=start_center[2],
            end_center_x=end_center[0],
            end_center_y=end_center[1],
            end_center_z=end_center[2],
            width_start=width_start,
            width_end=width_end,
            segment_length=segment_length,
            maximum_edge=maximum_edge,
            accepted=accepted,
            rejection_reason=reason,
        ))
    return declared_count, quads


def _project_route_to_road(
    points: Sequence[RouteSplinePoint],
    road_quads: Sequence[RoadQuad],
) -> List[RouteSplinePoint]:
    if not road_quads:
        return list(points)
    projected: List[RouteSplinePoint] = []
    for point in points:
        nearest = min(
            road_quads,
            key=lambda quad: math.hypot(point.x - quad.center_x, point.y - quad.center_y),
        )
        distance = math.hypot(point.x - nearest.center_x, point.y - nearest.center_y)
        projected.append(RouteSplinePoint(
            index=point.index,
            distance=point.distance,
            x=point.x,
            y=point.y,
            flag_a=point.flag_a,
            flag_b=point.flag_b,
            projected_z=nearest.center_z,
            nearest_road_quad_index=nearest.source_index,
            nearest_road_distance_2d=distance,
        ))
    return projected


def parse_track_spline_data(data: bytes, *, maximum_accepted_edge: float = 100.0) -> SplineParseResult:
    roots = _root_chunk_map(data)
    route_root = roots.get(0x80034147)
    road_root = roots.get(0x80034800)
    if route_root is None:
        raise ValueError("Track does not contain the expected route spline chunk 0x80034147.")
    if road_root is None:
        raise ValueError("Track does not contain the expected road corridor chunk 0x80034800.")

    header, points = _parse_route_spline(data, route_root)
    declared_count, quads = _parse_road_quads(
        data,
        road_root,
        maximum_accepted_edge=maximum_accepted_edge,
    )
    valid = [quad for quad in quads if quad.accepted]
    points = _project_route_to_road(points, valid)

    related: List[Tuple[int, int, bytes]] = []
    for chunk_id in (0x00034146, 0x80034147, 0x80034800):
        chunk = roots.get(chunk_id)
        if chunk is not None:
            related.append((chunk_id, chunk.offset, _chunk_bytes(data, chunk)))

    return SplineParseResult(
        header=header,
        points=tuple(points),
        road_quad_declared_count=declared_count,
        road_quads=tuple(quads),
        valid_road_quads=tuple(valid),
        related_chunks=tuple(related),
    )


def _write_csv(path: Path, rows: Sequence[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({key for row in rows for key in row}) if rows else []
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if fields:
            writer.writeheader()
            writer.writerows(rows)


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def _route_rows(points: Sequence[RouteSplinePoint]) -> List[dict]:
    return [{
        "index": point.index,
        "distance_along_route": point.distance,
        "world_x": point.x,
        "world_y": point.y,
        "projected_world_z": point.projected_z,
        "flag_a": point.flag_a,
        "flag_a_hex": f"0x{point.flag_a:08X}",
        "flag_b": point.flag_b,
        "flag_b_hex": f"0x{point.flag_b:08X}",
        "nearest_road_quad_index": point.nearest_road_quad_index,
        "nearest_road_distance_2d": point.nearest_road_distance_2d,
    } for point in points]


def _road_rows(quads: Sequence[RoadQuad]) -> List[dict]:
    rows: List[dict] = []
    for quad in quads:
        row = asdict(quad)
        for label in ("a", "b", "c", "d"):
            value = row.pop(label)
            row[f"{label}_x"], row[f"{label}_y"], row[f"{label}_z"] = value
        rows.append(row)
    return rows


def _write_route_obj(path: Path, points: Sequence[RouteSplinePoint], *, projected: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# NFS Hot Pursuit 2 PS2 route spline",
        "# Coordinate system: X/Y horizontal, Z up",
        "o Main_Route_Spline",
    ]
    for point in points:
        z = float(point.projected_z or 0.0) if projected else 0.0
        lines.append(f"v {point.x:.9g} {point.y:.9g} {z:.9g}")
    if points:
        lines.append("l " + " ".join(str(index) for index in range(1, len(points) + 1)))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_route_ribbon_obj(
    path: Path,
    points: Sequence[RouteSplinePoint],
    *,
    half_width: float = 1.5,
    vertical_offset: float = 0.5,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Thin visible ribbon generated from the main route spline",
        "# Useful in viewers that do not display OBJ line primitives",
        "o Main_Route_Spline_Ribbon",
    ]
    if len(points) < 2:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return

    for index, point in enumerate(points):
        previous = points[index - 1] if index > 0 else points[index]
        following = points[index + 1] if index + 1 < len(points) else points[index]
        dx = following.x - previous.x
        dy = following.y - previous.y
        length = math.hypot(dx, dy) or 1.0
        nx = -dy / length
        ny = dx / length
        z = float(point.projected_z or 0.0) + vertical_offset
        lines.append(f"v {point.x + nx * half_width:.9g} {point.y + ny * half_width:.9g} {z:.9g}")
        lines.append(f"v {point.x - nx * half_width:.9g} {point.y - ny * half_width:.9g} {z:.9g}")
    for index in range(len(points) - 1):
        left_a = index * 2 + 1
        right_a = left_a + 1
        left_b = left_a + 2
        right_b = left_a + 3
        lines.append(f"f {left_a} {right_a} {right_b} {left_b}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_road_corridor_obj(path: Path, quads: Sequence[RoadQuad]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Filtered HP2 PS2 road-corridor guide",
        "# Each face is one accepted 0x34802 road quad",
        "o Road_Corridor_Guide",
    ]
    vertex_index = 1
    for quad in quads:
        lines.append(f"g RoadQuad_{quad.source_index:04d}")
        for point in (quad.a, quad.b, quad.c, quad.d):
            lines.append(f"v {point[0]:.9g} {point[1]:.9g} {point[2]:.9g}")
        lines.append(f"f {vertex_index} {vertex_index + 1} {vertex_index + 2} {vertex_index + 3}")
        vertex_index += 4
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_road_centerlines_obj(path: Path, quads: Sequence[RoadQuad]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Independent road-segment centerlines from accepted 0x34802 quads",
        "o Road_Centerline_Segments",
    ]
    vertex_index = 1
    for quad in quads:
        lines.append(
            f"v {quad.start_center_x:.9g} {quad.start_center_y:.9g} {quad.start_center_z:.9g}"
        )
        lines.append(
            f"v {quad.end_center_x:.9g} {quad.end_center_y:.9g} {quad.end_center_z:.9g}"
        )
        lines.append(f"l {vertex_index} {vertex_index + 1}")
        vertex_index += 2
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_svg(path: Path, points: Sequence[RouteSplinePoint], quads: Sequence[RoadQuad]) -> None:
    xy: List[Tuple[float, float]] = [(point.x, point.y) for point in points]
    for quad in quads:
        xy.extend((point[0], point[1]) for point in (quad.a, quad.b, quad.c, quad.d))
    if not xy:
        return
    min_x = min(point[0] for point in xy)
    max_x = max(point[0] for point in xy)
    min_y = min(point[1] for point in xy)
    max_y = max(point[1] for point in xy)
    margin = 40.0
    width = max_x - min_x or 1.0
    height = max_y - min_y or 1.0
    view_x = min_x - margin
    view_y = -(max_y + margin)
    view_w = width + margin * 2.0
    view_h = height + margin * 2.0

    road_polygons = []
    for quad in quads:
        coords = " ".join(f"{p[0]:.5f},{-p[1]:.5f}" for p in (quad.a, quad.b, quad.c, quad.d))
        road_polygons.append(
            f'<polygon points="{coords}" fill="#263746" fill-opacity="0.62" stroke="#70869a" stroke-width="0.55" />'
        )
    route_coords = " ".join(f"{point.x:.5f},{-point.y:.5f}" for point in points)
    endpoints = ""
    if points:
        endpoints = (
            f'<circle cx="{points[0].x:.5f}" cy="{-points[0].y:.5f}" r="6" fill="#3ee27a" />'
            f'<circle cx="{points[-1].x:.5f}" cy="{-points[-1].y:.5f}" r="6" fill="#ff5c69" />'
        )
    svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_x:.5f} {view_y:.5f} {view_w:.5f} {view_h:.5f}">
  <rect x="{view_x:.5f}" y="{view_y:.5f}" width="{view_w:.5f}" height="{view_h:.5f}" fill="#0d141d" />
  <g>{''.join(road_polygons)}</g>
  <polyline points="{route_coords}" fill="none" stroke="#ffbf2f" stroke-width="3.0" stroke-linejoin="round" stroke-linecap="round" />
  {endpoints}
</svg>
'''
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, encoding="utf-8")


def export_track_splines(
    data: bytes,
    output_dir: Path,
    *,
    maximum_accepted_edge: float = 100.0,
) -> dict:
    """Export the track route and road-corridor guides into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    result = parse_track_spline_data(data, maximum_accepted_edge=maximum_accepted_edge)

    route_rows = _route_rows(result.points)
    road_rows = _road_rows(result.road_quads)
    _write_csv(output_dir / "Main_Route_Spline.csv", route_rows)
    _write_json(output_dir / "Main_Route_Spline.json", {
        "header": asdict(result.header),
        "coordinate_system": "X/Y horizontal; Z up. The native route records are 2D.",
        "projection_note": "projected_z is approximated from the nearest accepted 3D road quad in X/Y.",
        "points": route_rows,
    })
    _write_route_obj(output_dir / "Main_Route_Spline_2D.obj", result.points, projected=False)
    _write_route_obj(output_dir / "Main_Route_Spline_Projected_3D.obj", result.points, projected=True)
    _write_route_ribbon_obj(output_dir / "Main_Route_Spline_Visible_Ribbon.obj", result.points)

    _write_csv(output_dir / "Road_Corridor_Quads.csv", road_rows)
    _write_json(output_dir / "Road_Corridor_Quads.json", {
        "declared_record_count": result.road_quad_declared_count,
        "parsed_record_count": len(result.road_quads),
        "accepted_record_count": len(result.valid_road_quads),
        "maximum_accepted_edge": maximum_accepted_edge,
        "coordinate_system": "X/Y horizontal; Z up",
        "records": road_rows,
    })
    _write_road_corridor_obj(output_dir / "Road_Corridor_Guide.obj", result.valid_road_quads)
    _write_road_centerlines_obj(output_dir / "Road_Centerline_Segments.obj", result.valid_road_quads)
    _write_svg(output_dir / "Spline_and_Road_Corridor_Preview.svg", result.points, result.valid_road_quads)

    raw_dir = output_dir / "Raw_Spline_Chunks"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_rows = []
    for chunk_id, offset, raw in result.related_chunks:
        filename = f"0x{chunk_id:08X}_offset_0x{offset:08X}.bin"
        (raw_dir / filename).write_bytes(raw)
        raw_rows.append({
            "chunk_id": f"0x{chunk_id:08X}",
            "offset": offset,
            "size": len(raw),
            "file": f"Raw_Spline_Chunks/{filename}",
        })
    _write_csv(raw_dir / "chunk_index.csv", raw_rows)

    distances = [point.nearest_road_distance_2d for point in result.points if point.nearest_road_distance_2d is not None]
    summary = {
        "main_route_point_count": len(result.points),
        "nominal_route_length": result.header.nominal_length,
        "last_point_distance": result.points[-1].distance if result.points else None,
        "road_quad_declared_count": result.road_quad_declared_count,
        "road_quad_parsed_count": len(result.road_quads),
        "road_quad_accepted_count": len(result.valid_road_quads),
        "road_quad_rejected_count": len(result.road_quads) - len(result.valid_road_quads),
        "projection_average_distance_2d": sum(distances) / len(distances) if distances else None,
        "projection_maximum_distance_2d": max(distances) if distances else None,
        "maximum_accepted_edge": maximum_accepted_edge,
        "files": [
            "Main_Route_Spline.csv",
            "Main_Route_Spline.json",
            "Main_Route_Spline_2D.obj",
            "Main_Route_Spline_Projected_3D.obj",
            "Main_Route_Spline_Visible_Ribbon.obj",
            "Road_Corridor_Quads.csv",
            "Road_Corridor_Quads.json",
            "Road_Corridor_Guide.obj",
            "Road_Centerline_Segments.obj",
            "Spline_and_Road_Corridor_Preview.svg",
        ],
    }
    _write_json(output_dir / "spline_summary.json", summary)

    readme = f"""# Track Splines and Road Guides

This folder contains the small route-following data extracted from the HP2 PS2 track bundle. It is intended as a practical reference for rebuilding or tracing the course without loading the enormous flattened scenery OBJ.

## Best files to open

- `Main_Route_Spline_Visible_Ribbon.obj` — thin visible 3D ribbon following the main route; easiest general viewer file.
- `Main_Route_Spline_Projected_3D.obj` — OBJ line using an approximate road-surface elevation.
- `Main_Route_Spline_2D.obj` — the native 2D spline at Z=0, without inferred elevation.
- `Road_Corridor_Guide.obj` — {len(result.valid_road_quads):,} filtered 3D road quads that outline the usable road surface.
- `Road_Centerline_Segments.obj` — independent centerline segments calculated from the road quads.
- `Spline_and_Road_Corridor_Preview.svg` — lightweight scalable top-down preview.
- CSV/JSON files — coordinates, cumulative distances, widths, flags and source indexes for scripts or conversion tools.

## What was found

- Main route points: {len(result.points):,}
- Header nominal length: {result.header.nominal_length:.3f}
- Final point distance: {result.points[-1].distance if result.points else 0.0:.3f}
- Road records declared: {result.road_quad_declared_count:,}
- Road quads accepted: {len(result.valid_road_quads):,}
- Road records rejected as giant/special connectors: {len(result.road_quads) - len(result.valid_road_quads):,}

## Coordinate notes

The native main-route table stores cumulative distance plus X/Y coordinates; it does not include a verified height value per point. The projected 3D OBJ and visible ribbon estimate Z from the nearest accepted road quad. That is useful as a guide, but crossings, bridges or shortcuts may require manual correction.

The road-corridor table is fully 3D and uses X/Y as the horizontal plane with Z as height. The raw related chunks are preserved under `Raw_Spline_Chunks` for deeper research.
"""
    (output_dir / "README.md").write_text(readme, encoding="utf-8")
    return summary
