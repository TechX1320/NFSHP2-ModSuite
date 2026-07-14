#!/usr/bin/env python3
"""Experimental NFS Underground 1 PC -> NFS HP2 PS2 body compiler.

The first milestone deliberately targets one body component.  It parses an
arbitrary indexed UG1 mesh, reduces it to a PS2-friendly budget, creates short
triangle strips, emits HP2's VIF1 structure-of-arrays packets, and replaces the
selected donor's highest-detail body component while preserving donor identity,
materials, pivots, auxiliary components and lower LODs.

This is intentionally conservative: the source UVs are carried into the new
packets, but donor texture hashes remain in use until the separate TexturePack
converter is verified.
"""
from __future__ import annotations

import math
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from hp2_mesh import HP2Model, parse_model_container, parse_track_model_library, parse_vif_commands
from track_extractor import iter_chunks, strip_1111_words
from ug1_geometry import (
    UG1_FACE_CHUNK,
    UG1_GEOMETRY_CHUNK,
    UG1_GEOMETRY_META_CHUNK,
    UG1_MATERIAL_CHUNK,
    UG1_MESH_CHUNK,
    UG1_MESH_META_CHUNK,
    UG1_VERTEX_CHUNK,
    iter_chunks as iter_ug1_chunks,
)

Vec2 = Tuple[float, float]
Vec3 = Tuple[float, float, float]
Color4B = Tuple[int, int, int, int]
Face = Tuple[int, int, int]

PACKET_MODE_COMPACT = "compact_bridged"
PACKET_MODE_SINGLE_STRIP = "single_strip"
PACKET_MODE_TRIANGLE_SAFE = "triangle_safe"
VALID_PACKET_MODES = {PACKET_MODE_COMPACT, PACKET_MODE_SINGLE_STRIP, PACKET_MODE_TRIANGLE_SAFE}

# Retail HP2 uses this control vector for many packets that contain one
# uninterrupted strip.  Avoiding in-packet strip restarts lets us use a
# control pattern observed directly in the donor rather than guessing the
# game's packed restart/ADC table.
SIMPLE_STRIP_CONTROL = b"\x00\x60" + b"\x00" * 14


class UG1ConversionError(RuntimeError):
    """Raised when an experimental conversion cannot be built safely."""


@dataclass(frozen=True)
class UG1Vertex:
    position: Vec3
    normal: Vec3
    color: Color4B
    uv: Vec2


@dataclass(frozen=True)
class UG1MeshData:
    name: str
    vertices: Tuple[UG1Vertex, ...]
    faces: Tuple[Face, ...]
    declared_face_records: int
    material_count: int
    source_offset: int

    @property
    def bounds_min(self) -> Vec3:
        return tuple(min(vertex.position[axis] for vertex in self.vertices) for axis in range(3))  # type: ignore[return-value]

    @property
    def bounds_max(self) -> Vec3:
        return tuple(max(vertex.position[axis] for vertex in self.vertices) for axis in range(3))  # type: ignore[return-value]


@dataclass(frozen=True)
class SimplifiedMesh:
    vertices: Tuple[UG1Vertex, ...]
    faces: Tuple[Face, ...]
    source_vertex_count: int
    source_face_count: int
    clustering_resolution: int


@dataclass(frozen=True)
class CompiledPacket:
    material_slot: int
    indices: Tuple[int, ...]
    positions: Tuple[Vec3, ...]
    normals: Tuple[Vec3, ...]
    uvs: Tuple[Vec2, ...]
    colors: Tuple[Color4B, ...]
    vif_data: bytes
    primitive_count: int
    rendered_triangle_count: int
    bounds_min: Vec3
    bounds_max: Vec3


@dataclass(frozen=True)
class ConversionBuildResult:
    geometry_data: bytes
    compiled_container: bytes
    source_mesh_name: str
    target_component_name: str
    material_slot: int
    source_vertices: int
    source_triangles: int
    simplified_vertices: int
    simplified_triangles: int
    packet_vertices: int
    packet_primitives: int
    packet_count: int
    clustering_resolution: int
    donor_container_size: int
    compiled_container_size: int
    donor_geometry_size: int
    compiled_geometry_size: int
    lower_lods_retained: Tuple[str, ...]
    textures_retained_from_donor: bool
    packet_mode: str


@dataclass(frozen=True)
class PacketTemplate:
    material_slot: int
    control_vector: bytes
    header_flags: int
    metadata_flags: int
    metadata_words: Tuple[int, int, int]
    metadata_word1: int
    emits_normals: bool


def _cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def load_ug1_mesh(path: Path, mesh_name: str) -> UG1MeshData:
    """Decode one UG1 PC mesh into conventional indexed vertices/triangles."""
    data = Path(path).read_bytes()
    wanted = mesh_name.upper()
    for mesh_chunk in iter_ug1_chunks(data, 16, len(data)):
        if mesh_chunk.chunk_id != UG1_MESH_CHUNK:
            continue
        name = ""
        geometry_chunk = None
        for child in iter_ug1_chunks(data, mesh_chunk.payload_offset, mesh_chunk.end_offset):
            if child.chunk_id == UG1_MESH_META_CHUNK:
                name = _cstr(data[max(child.payload_offset, child.end_offset - 28):child.end_offset])
            elif child.chunk_id == UG1_GEOMETRY_CHUNK:
                geometry_chunk = child
        if name.upper() != wanted:
            continue
        if geometry_chunk is None:
            raise UG1ConversionError(f"{name} has no 0x80134100 geometry chunk.")
        parts = {
            part.chunk_id: part
            for part in iter_ug1_chunks(data, geometry_chunk.payload_offset, geometry_chunk.end_offset)
        }
        metadata = parts.get(UG1_GEOMETRY_META_CHUNK)
        vertex_chunk = parts.get(UG1_VERTEX_CHUNK)
        face_chunk = parts.get(UG1_FACE_CHUNK)
        if metadata is None or vertex_chunk is None or face_chunk is None:
            raise UG1ConversionError(f"{name} is missing geometry metadata, vertices, or faces.")
        if metadata.payload_size < 0x38:
            raise UG1ConversionError(f"{name} geometry metadata is too short.")
        material_count = struct.unpack_from("<I", data, metadata.payload_offset + 0x10)[0]
        face_count = struct.unpack_from("<I", data, metadata.payload_offset + 0x24)[0]
        vertex_count = struct.unpack_from("<I", data, metadata.payload_offset + 0x34)[0]
        vertex_prefix = vertex_chunk.payload_size - vertex_count * 36
        face_prefix = face_chunk.payload_size - face_count * 6
        if vertex_prefix < 0 or face_prefix < 0:
            raise UG1ConversionError(f"{name} has invalid vertex/face payload sizes.")

        vertices: List[UG1Vertex] = []
        vertex_start = vertex_chunk.payload_offset + vertex_prefix
        for index in range(vertex_count):
            raw = data[vertex_start + index * 36:vertex_start + (index + 1) * 36]
            if len(raw) != 36:
                raise UG1ConversionError(f"{name} vertex {index} is truncated.")
            x, y, z, nx, ny, nz, r, g, b, a, u, v = struct.unpack("<3f3f4B2f", raw)
            vertices.append(UG1Vertex((x, y, z), (nx, ny, nz), (r, g, b, a), (u, v)))

        faces: List[Face] = []
        face_start = face_chunk.payload_offset + face_prefix
        for index in range(face_count):
            a, b, c = struct.unpack_from("<3H", data, face_start + index * 6)
            # UG1 geometry commonly stores degenerate strip/restart records.
            # They are not visible triangles and should not enter simplification.
            if a == b or b == c or a == c:
                continue
            if max(a, b, c) >= vertex_count:
                raise UG1ConversionError(
                    f"{name} face record {index} references vertex {max(a, b, c)}; "
                    f"only {vertex_count} vertices exist."
                )
            faces.append((a, b, c))
        if not faces:
            raise UG1ConversionError(f"{name} contains no non-degenerate triangles.")
        return UG1MeshData(
            name=name,
            vertices=tuple(vertices),
            faces=tuple(faces),
            declared_face_records=face_count,
            material_count=material_count,
            source_offset=mesh_chunk.offset,
        )
    raise UG1ConversionError(f"UG1 mesh {mesh_name!r} was not found in {path}.")


def _normal_octant(normal: Vec3) -> Tuple[int, int, int]:
    return tuple(1 if value >= 0.0 else 0 for value in normal)  # type: ignore[return-value]


def _cluster_mesh(mesh: UG1MeshData, resolution: int) -> SimplifiedMesh:
    if resolution < 4:
        raise ValueError("clustering resolution must be at least 4")
    minimum = mesh.bounds_min
    maximum = mesh.bounds_max
    largest_extent = max(maximum[axis] - minimum[axis] for axis in range(3))
    if largest_extent <= 0:
        raise UG1ConversionError("Source mesh has zero-size bounds.")
    cell = largest_extent / float(resolution)

    cluster_index: Dict[Tuple[int, ...], int] = {}
    accumulators: List[List[float]] = []
    remap: List[int] = []
    for vertex in mesh.vertices:
        x, y, z = vertex.position
        key = (
            int(math.floor((x - minimum[0]) / cell)),
            int(math.floor((y - minimum[1]) / cell)),
            int(math.floor((z - minimum[2]) / cell)),
            *_normal_octant(vertex.normal),
        )
        target = cluster_index.get(key)
        if target is None:
            target = len(accumulators)
            cluster_index[key] = target
            # position(3), normal(3), color(4), uv(2), count
            accumulators.append([0.0] * 13)
        acc = accumulators[target]
        for axis, value in enumerate(vertex.position):
            acc[axis] += value
        for axis, value in enumerate(vertex.normal, start=3):
            acc[axis] += value
        for axis, value in enumerate(vertex.color, start=6):
            acc[axis] += float(value)
        acc[10] += vertex.uv[0]
        acc[11] += vertex.uv[1]
        acc[12] += 1.0
        remap.append(target)

    vertices: List[UG1Vertex] = []
    for acc in accumulators:
        count = max(1.0, acc[12])
        position = (acc[0] / count, acc[1] / count, acc[2] / count)
        normal_raw = (acc[3] / count, acc[4] / count, acc[5] / count)
        length = math.sqrt(sum(value * value for value in normal_raw)) or 1.0
        normal = tuple(value / length for value in normal_raw)  # type: ignore[assignment]
        color = tuple(max(0, min(255, int(round(acc[index] / count)))) for index in range(6, 10))
        uv = (acc[10] / count, acc[11] / count)
        vertices.append(UG1Vertex(position, normal, color, uv))  # type: ignore[arg-type]

    faces: List[Face] = []
    seen: set[Face] = set()
    for source_face in mesh.faces:
        face = tuple(remap[index] for index in source_face)  # type: ignore[assignment]
        if len(set(face)) < 3 or face in seen:
            continue
        seen.add(face)
        faces.append(face)  # type: ignore[arg-type]
    if not faces:
        raise UG1ConversionError("Simplification removed every source triangle.")
    return SimplifiedMesh(
        vertices=tuple(vertices),
        faces=tuple(faces),
        source_vertex_count=len(mesh.vertices),
        source_face_count=len(mesh.faces),
        clustering_resolution=resolution,
    )


def _simplification_candidates(mesh: UG1MeshData) -> List[SimplifiedMesh]:
    """Build one reusable detail ladder for a source mesh."""
    candidates: List[SimplifiedMesh] = []
    # Dense sampling at low resolutions is important for C/D LODs; larger
    # resolutions can be sampled more coarsely for the A/B body meshes.
    resolutions = list(range(4, 13)) + list(range(14, 61, 2)) + list(range(64, 121, 8))
    for resolution in resolutions:
        candidates.append(_cluster_mesh(mesh, resolution))
    return candidates


def _pick_simplification(candidates: Sequence[SimplifiedMesh], target_faces: int) -> SimplifiedMesh:
    if target_faces <= 0:
        raise ValueError("target_faces must be positive")
    under = [item for item in candidates if len(item.faces) <= target_faces]
    if under:
        return max(under, key=lambda item: (len(item.faces), len(item.vertices)))
    return min(candidates, key=lambda item: (len(item.faces), len(item.vertices)))


def simplify_ug1_mesh(mesh: UG1MeshData, target_faces: int) -> SimplifiedMesh:
    """Choose a deterministic vertex-cluster resolution near the requested budget."""
    return _pick_simplification(_simplification_candidates(mesh), target_faces)


def preserve_ug1_mesh(mesh: UG1MeshData) -> SimplifiedMesh:
    """Return the decoded UG1 mesh without geometric simplification.

    The source still has to be repacketized for HP2's PS2 renderer, but every
    decoded non-degenerate source triangle and every source vertex attribute is
    retained.  ``clustering_resolution`` is zero to make the no-simplification
    policy explicit in reports.
    """
    return SimplifiedMesh(
        vertices=mesh.vertices,
        faces=mesh.faces,
        source_vertex_count=len(mesh.vertices),
        source_face_count=len(mesh.faces),
        clustering_resolution=0,
    )


def simplify_ug1_mesh_ladder(
    mesh: UG1MeshData, target_faces: Sequence[int]
) -> Dict[int, SimplifiedMesh]:
    """Resolve several LOD budgets from one clustering pass."""
    candidates = _simplification_candidates(mesh)
    return {budget: _pick_simplification(candidates, budget) for budget in target_faces}


def fit_mesh_to_donor(mesh: SimplifiedMesh, donor: HP2Model) -> SimplifiedMesh:
    """Fit source XYZ bounds to the donor body box so existing wheels remain usable."""
    source_min = tuple(min(vertex.position[axis] for vertex in mesh.vertices) for axis in range(3))
    source_max = tuple(max(vertex.position[axis] for vertex in mesh.vertices) for axis in range(3))
    source_extent = tuple(source_max[axis] - source_min[axis] for axis in range(3))
    donor_extent = tuple(donor.bbox_max[axis] - donor.bbox_min[axis] for axis in range(3))
    if any(value <= 1e-9 for value in source_extent):
        raise UG1ConversionError("Cannot fit a source mesh with a zero-size axis.")
    scales = tuple((donor_extent[axis] / source_extent[axis]) * 0.985 for axis in range(3))
    source_center = tuple((source_min[axis] + source_max[axis]) * 0.5 for axis in range(3))
    donor_center = tuple((donor.bbox_min[axis] + donor.bbox_max[axis]) * 0.5 for axis in range(3))
    vertices: List[UG1Vertex] = []
    for vertex in mesh.vertices:
        position = tuple(
            (vertex.position[axis] - source_center[axis]) * scales[axis] + donor_center[axis]
            for axis in range(3)
        )
        # Non-uniform scale requires inverse-transpose normal correction.
        normal_raw = tuple(vertex.normal[axis] / scales[axis] for axis in range(3))
        normal_length = math.sqrt(sum(value * value for value in normal_raw)) or 1.0
        normal = tuple(value / normal_length for value in normal_raw)
        vertices.append(UG1Vertex(position, normal, vertex.color, vertex.uv))  # type: ignore[arg-type]
    return SimplifiedMesh(
        vertices=tuple(vertices),
        faces=mesh.faces,
        source_vertex_count=mesh.source_vertex_count,
        source_face_count=mesh.source_face_count,
        clustering_resolution=mesh.clustering_resolution,
    )


def _cyclic_face(face: Face) -> Face:
    return min(face, (face[1], face[2], face[0]), (face[2], face[0], face[1]))


def _triangle_strips(faces: Sequence[Face]) -> List[List[int]]:
    """Build deterministic short oriented strips from an indexed triangle list."""
    edge_map: Dict[Tuple[int, int], List[Tuple[int, int]]] = defaultdict(list)
    for index, (a, b, c) in enumerate(faces):
        edge_map[(a, b)].append((index, c))
        edge_map[(b, c)].append((index, a))
        edge_map[(c, a)].append((index, b))
    used: set[int] = set()
    strips: List[List[int]] = []

    def grow(seed: int, sequence: Sequence[int]) -> Tuple[List[int], set[int]]:
        output = list(sequence)
        local = {seed}
        while True:
            next_index = len(output)
            desired_edge = (
                (output[-2], output[-1])
                if next_index % 2 == 0
                else (output[-1], output[-2])
            )
            options = [
                (face_index, third)
                for face_index, third in edge_map.get(desired_edge, ())
                if face_index not in used and face_index not in local
            ]
            if not options:
                break
            # Prefer a candidate that itself has an onward neighbor.
            best: Optional[Tuple[int, int]] = None
            best_score = -1
            for face_index, third in options:
                future_index = len(output) + 1
                future_edge = (
                    (output[-1], third)
                    if future_index % 2 == 0
                    else (third, output[-1])
                )
                score = sum(
                    1
                    for other_index, _other_third in edge_map.get(future_edge, ())
                    if other_index not in used and other_index not in local and other_index != face_index
                )
                if score > best_score:
                    best = (face_index, third)
                    best_score = score
            assert best is not None
            local.add(best[0])
            output.append(best[1])
        return output, local

    for seed in range(len(faces)):
        if seed in used:
            continue
        a, b, c = faces[seed]
        choices = [grow(seed, order) for order in ((a, b, c), (b, c, a), (c, a, b))]
        strip, consumed = max(choices, key=lambda item: (len(item[1]), len(item[0])))
        used.update(consumed)
        strips.append(strip)
    return strips


def _split_strips(strips: Iterable[Sequence[int]], max_vertices: int) -> List[List[int]]:
    pieces: List[List[int]] = []
    for source in strips:
        current = list(source)
        while len(current) > max_vertices:
            pieces.append(current[:max_vertices])
            # A 30-vertex split restarts on original indices 28/29. Since 30
            # is even, strip winding remains aligned in the next packet.
            current = current[max_vertices - 2:]
        pieces.append(current)
    return pieces


def _pack_strips(strips: Iterable[Sequence[int]], max_vertices: int = 30) -> List[List[int]]:
    """Combine short strips with degenerate bridges while respecting VU limits."""
    pieces = _split_strips(strips, max_vertices)
    packets: List[List[int]] = []
    current: List[int] = []
    # Larger connected strips first; deterministic ordering for equal lengths.
    for strip in sorted(pieces, key=lambda item: (-len(item), tuple(item))):
        if not current:
            current = list(strip)
            continue
        # End current strip, duplicate the next strip's first vertex, and add
        # one parity duplicate when required. All bridge primitives degenerate.
        bridge = [current[-1], strip[0], strip[0]]
        if len(current) % 2 == 1:
            bridge.append(strip[0])
        candidate = current + bridge + list(strip[1:])
        if len(candidate) <= max_vertices:
            current = candidate
        else:
            packets.append(current)
            current = list(strip)
    if current:
        packets.append(current)
    return packets


def _pack_vif_word(cmd: int, num: int, immediate: int) -> bytes:
    return struct.pack("<I", (immediate & 0xFFFF) | ((num & 0xFF) << 16) | ((cmd & 0x7F) << 24))


def _append_unpack(output: bytearray, *, cmd: int, vectors: Sequence[Sequence[float]], immediate: int) -> None:
    widths = {0x60: 1, 0x64: 2, 0x68: 3, 0x6C: 4}
    formats = {1: "<f", 2: "<2f", 3: "<3f", 4: "<4f"}
    width = widths[cmd]
    output.extend(_pack_vif_word(cmd, len(vectors), immediate))
    for vector in vectors:
        if len(vector) != width:
            raise UG1ConversionError("Internal VIF vector-width mismatch.")
        output.extend(struct.pack(formats[width], *vector))
    while len(output) % 4:
        output.append(0)


def _append_unpack_v4_8(
    output: bytearray, *, vectors: Sequence[Sequence[int]], immediate: int
) -> None:
    """Append a signed V4-8 UNPACK stream.

    Retail HP2 body packets commonly upload normals at VU address 0x5C as
    structure-of-arrays groups of four signed bytes.
    """
    output.extend(_pack_vif_word(0x6E, len(vectors), immediate))
    for vector in vectors:
        if len(vector) != 4:
            raise UG1ConversionError("Internal V4-8 vector-width mismatch.")
        output.extend(struct.pack("<4b", *(max(-127, min(127, int(value))) for value in vector)))
    while len(output) % 4:
        output.append(0)


def _position_vectors(positions: Sequence[Vec3]) -> Tuple[List[Tuple[float, ...]], Optional[Tuple[int, List[Tuple[float, ...]]]]]:
    full, remainder = divmod(len(positions), 4)
    main: List[Tuple[float, ...]] = []
    cursor = 0
    for _ in range(full):
        group = positions[cursor:cursor + 4]
        cursor += 4
        main.extend([
            tuple(item[0] for item in group),
            tuple(item[1] for item in group),
            tuple(item[2] for item in group),
        ])
    tail = positions[cursor:]
    if remainder == 3:
        return main, (0x68, [tuple(item[0] for item in tail), tuple(item[1] for item in tail), tuple(item[2] for item in tail)])
    if remainder == 2:
        return main, (0x64, [tuple(item[0] for item in tail), tuple(item[1] for item in tail), tuple(item[2] for item in tail)])
    if remainder == 1:
        return main, (0x60, [(tail[0][0],), (tail[0][1],), (tail[0][2],)])
    return main, None


def _uv_vectors(uvs: Sequence[Vec2]) -> Tuple[List[Tuple[float, ...]], List[Tuple[int, List[Tuple[float, ...]]]]]:
    full, remainder = divmod(len(uvs), 4)
    main: List[Tuple[float, ...]] = []
    cursor = 0
    for _ in range(full):
        group = uvs[cursor:cursor + 4]
        cursor += 4
        main.extend([
            (group[0][0], group[1][0], group[2][0], group[0][1]),
            (group[1][1], group[2][1], group[3][0], group[3][1]),
        ])
    tail = uvs[cursor:]
    extras: List[Tuple[int, List[Tuple[float, ...]]]] = []
    if remainder == 3:
        extras.append((0x6C, [(tail[0][0], tail[1][0], tail[2][0], tail[0][1])]))
        extras.append((0x64, [(tail[1][1], tail[2][1])]))
    elif remainder == 2:
        extras.append((0x6C, [(tail[0][0], tail[1][0], tail[0][1], tail[1][1])]))
    elif remainder == 1:
        extras.append((0x64, [(tail[0][0], tail[0][1])]))
    return main, extras


def _normal_vectors(normals: Sequence[Vec3]) -> List[Tuple[int, int, int, int]]:
    """Pack normals in the same 3-plane groups-of-four layout used by HP2."""
    vectors: List[Tuple[int, int, int, int]] = []
    for start in range(0, len(normals), 4):
        group = list(normals[start:start + 4])
        while len(group) < 4:
            group.append((0.0, 0.0, 0.0))
        encoded = [
            tuple(max(-127, min(127, int(round(component * 127.0)))) for component in normal)
            for normal in group
        ]
        vectors.extend([
            tuple(item[0] for item in encoded),
            tuple(item[1] for item in encoded),
            tuple(item[2] for item in encoded),
        ])
    return vectors


def _rgb5a1(color: Color4B) -> int:
    r, g, b, a = color
    return (
        (int(round(r * 31 / 255)) & 0x1F)
        | ((int(round(g * 31 / 255)) & 0x1F) << 5)
        | ((int(round(b * 31 / 255)) & 0x1F) << 10)
        | ((1 if a >= 128 else 0) << 15)
    )


def _compile_vif_packet(
    positions: Sequence[Vec3],
    normals: Sequence[Vec3],
    uvs: Sequence[Vec2],
    colors: Sequence[Color4B],
    template: PacketTemplate,
    *,
    control_vector: Optional[bytes] = None,
) -> bytes:
    vertex_count = len(positions)
    if not (3 <= vertex_count <= 30):
        raise UG1ConversionError(f"HP2 packet vertex count {vertex_count} is outside 3..30.")
    if not (len(normals) == len(uvs) == len(colors) == vertex_count):
        raise UG1ConversionError("VIF packet attribute counts do not match its position count.")
    output = bytearray()
    header = bytes((vertex_count, (vertex_count - 1) // 4, vertex_count * 3, template.header_flags & 0xFF))
    output.extend(_pack_vif_word(0x6E, 1, 0x8000))
    output.extend(header)
    output.extend(_pack_vif_word(0x6C, 1, 0xC001))
    selected_control = template.control_vector if control_vector is None else control_vector
    output.extend(selected_control[:16].ljust(16, b"\0"))

    position_main, position_tail = _position_vectors(positions)
    address = 2
    if position_main:
        _append_unpack(output, cmd=0x6C, vectors=position_main, immediate=0xC000 | address)
        address += len(position_main)
    if position_tail:
        command, vectors = position_tail
        _append_unpack(output, cmd=command, vectors=vectors, immediate=0xC000 | address)

    uv_main, uv_extras = _uv_vectors(uvs)
    uv_address = 0x20
    if uv_main:
        _append_unpack(output, cmd=0x6C, vectors=uv_main, immediate=0xC000 | uv_address)
        uv_address += len(uv_main)
    for command, vectors in uv_extras:
        _append_unpack(output, cmd=command, vectors=vectors, immediate=0xC000 | uv_address)
        uv_address += len(vectors)

    output.extend(_pack_vif_word(0x6F, vertex_count, 0xC034))
    for color in colors:
        output.extend(struct.pack("<H", _rgb5a1(color)))
    while len(output) % 4:
        output.append(0)

    if template.emits_normals:
        _append_unpack_v4_8(output, vectors=_normal_vectors(normals), immediate=0x805C)

    output.extend(_pack_vif_word(0x14, 0, 0))
    while len(output) % 16:
        output.append(0)
    return bytes(output)


def _bounds(positions: Sequence[Vec3], padding: float = 0.01) -> Tuple[Vec3, Vec3]:
    minimum = tuple(min(value[axis] for value in positions) - padding for axis in range(3))
    maximum = tuple(max(value[axis] for value in positions) + padding for axis in range(3))
    return minimum, maximum  # type: ignore[return-value]


def _position_f32_signature(position: Vec3) -> bytes:
    """Return the exact float32 bytes that the generated VIF stream stores."""
    return struct.pack("<3f", *position)


def _oriented_triangle_signature(points: Sequence[Vec3]) -> Tuple[bytes, bytes, bytes]:
    """Canonicalize cyclic rotations without treating reversed winding as equal."""
    if len(points) != 3:
        raise ValueError("A triangle signature requires exactly three points.")
    quantized = tuple(_position_f32_signature(point) for point in points)
    rotations = (
        quantized,
        (quantized[1], quantized[2], quantized[0]),
        (quantized[2], quantized[0], quantized[1]),
    )
    return min(rotations)


def _validate_decoded_topology(mesh: SimplifiedMesh, decoded: HP2Model) -> None:
    """Compare source triangles with triangles decoded back from generated VIF.

    The old prototype only checked the compiler's own index sequences. That
    could not catch a broken VIF structure-of-arrays layout. This second pass
    reparses the finished model container and compares the resulting triangle
    geometry, including winding, against the transformed source mesh.
    """
    source = Counter(
        _oriented_triangle_signature(tuple(mesh.vertices[index].position for index in face))
        for face in mesh.faces
    )
    recovered: Counter[Tuple[bytes, bytes, bytes]] = Counter()
    for packet in decoded.packets:
        for face in packet.triangle_faces():
            recovered[_oriented_triangle_signature(tuple(packet.positions[index] for index in face))] += 1
    if recovered == source:
        return

    missing = sum((source - recovered).values())
    extra = sum((recovered - source).values())
    # A reversed-winding comparison makes the diagnostic more actionable.
    recovered_unoriented = Counter(tuple(sorted(signature)) for signature, count in recovered.items() for _ in range(count))
    source_unoriented = Counter(tuple(sorted(signature)) for signature, count in source.items() for _ in range(count))
    winding_only = recovered_unoriented == source_unoriented
    reason = "triangle winding differs" if winding_only else "triangle connectivity/positions differ"
    raise UG1ConversionError(
        "Generated HP2 VIF topology failed decoder round-trip validation: "
        f"{missing} source triangle(s) missing, {extra} unexpected; {reason}."
    )


def _raw_model_container(geometry_data: bytes, model: HP2Model) -> bytes:
    size = struct.unpack_from("<I", geometry_data, model.source_offset + 4)[0]
    return geometry_data[model.source_offset:model.source_offset + 8 + size]


def _packet_template(container: bytes, model: HP2Model, material_slot: int) -> PacketTemplate:
    """Choose a donor packet template that already uses one plain strip.

    The previous prototype copied the first packet from the dominant material,
    even when that packet contained HP2's packed strip-restart/ADC control data.
    For generated packets that contain exactly one uninterrupted strip we prefer
    a retail packet using the observed ``00 60 00...`` control vector.
    """
    root = list(iter_chunks(container))[0]
    chunks = {chunk.chunk_id: chunk for chunk in iter_chunks(container, root.payload_offset, root.payload_size)}
    vif_chunk = chunks[0x00034005]
    vif_start, _ = strip_1111_words(container, vif_chunk.payload_offset, vif_chunk.payload_size)

    candidates = [packet for packet in model.packets if packet.material_slot == material_slot]
    if not candidates:
        candidates = list(model.packets)
    if not candidates:
        raise UG1ConversionError(f"Donor model {model.name} has no VIF packets to use as a template.")

    decoded_candidates = []
    for packet in candidates:
        packet_start = vif_start + packet.vif_offset
        if packet.index + 1 < len(model.packets):
            packet_end = vif_start + model.packets[packet.index + 1].vif_offset
        else:
            packet_end = vif_chunk.end_offset
        commands = parse_vif_commands(container[packet_start:packet_end])
        control = commands[1].payload if len(commands) > 1 and len(commands[1].payload) == 16 else b"\0" * 16
        header_flags = commands[0].payload[3] if commands and len(commands[0].payload) >= 4 else 0
        emits_normals = any(
            command.cmd == 0x6E and command.address == 0x5C
            for command in commands[2:]
        )
        is_plain_strip = (
            packet.triangle_count == max(0, packet.vertex_count - 2)
            and control == SIMPLE_STRIP_CONTROL
        )
        decoded_candidates.append((
            (1 if is_plain_strip else 0, 1 if emits_normals else 0, packet.vertex_count, -packet.index),
            packet,
            control,
            header_flags,
            emits_normals,
        ))

    _score, candidate, control_vector, header_flags, emits_normals = max(decoded_candidates, key=lambda row: row[0])
    return PacketTemplate(
        material_slot=material_slot,
        control_vector=control_vector,
        header_flags=header_flags,
        metadata_flags=candidate.metadata_flags_2c,
        metadata_words=candidate.metadata_words,
        metadata_word1=0x80008000,
        emits_normals=emits_normals,
    )


def _choose_donor_material(model: HP2Model) -> int:
    totals: Dict[int, int] = defaultdict(int)
    for packet in model.packets:
        totals[packet.material_slot] += packet.triangle_count
    if not totals:
        return 0
    return max(totals, key=lambda slot: (totals[slot], -slot))


def _packet_sequences(mesh: SimplifiedMesh, packet_mode: str) -> List[List[int]]:
    if packet_mode not in VALID_PACKET_MODES:
        raise ValueError(f"Unknown HP2 packet mode: {packet_mode}")
    if packet_mode == PACKET_MODE_TRIANGLE_SAFE:
        # Four vertices give the retail microprogram a normal two-triangle strip.
        # The repeated final vertex makes the second triangle degenerate, so each
        # packet contributes exactly one visible source triangle without any
        # restart/control-table interpretation.
        return [[a, b, c, c] for a, b, c in mesh.faces]

    strips = _triangle_strips(mesh.faces)
    if packet_mode == PACKET_MODE_SINGLE_STRIP:
        # One uninterrupted strip per packet. No degenerate bridges and no
        # packed restart/ADC table are required. Retail donor components use
        # four vertices as their smallest observed packet, so pad a lone
        # triangle with one repeated final vertex rather than inventing an
        # unobserved three-vertex packet layout.
        pieces = _split_strips(strips, max_vertices=30)
        return [piece if len(piece) != 3 else piece + [piece[-1]] for piece in pieces]
    return _pack_strips(strips, max_vertices=30)


def _compile_packets(
    mesh: SimplifiedMesh,
    template: PacketTemplate,
    *,
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> List[CompiledPacket]:
    packet_indices = _packet_sequences(mesh, packet_mode)
    packets: List[CompiledPacket] = []
    source_faces = {_cyclic_face(face) for face in mesh.faces}
    for sequence in packet_indices:
        positions = tuple(mesh.vertices[index].position for index in sequence)
        normals = tuple(mesh.vertices[index].normal for index in sequence)
        uvs = tuple(mesh.vertices[index].uv for index in sequence)
        colors = tuple(mesh.vertices[index].color for index in sequence)
        primitive_count = len(sequence) - 2
        rendered = 0
        for index in range(2, len(sequence)):
            face = (
                (sequence[index - 1], sequence[index - 2], sequence[index])
                if index & 1
                else (sequence[index - 2], sequence[index - 1], sequence[index])
            )
            if len(set(face)) == 3 and _cyclic_face(face) in source_faces:
                rendered += 1
        minimum, maximum = _bounds(positions)
        safe_control = None if packet_mode == PACKET_MODE_COMPACT else SIMPLE_STRIP_CONTROL
        packets.append(CompiledPacket(
            material_slot=template.material_slot,
            indices=tuple(sequence),
            positions=positions,
            normals=normals,
            uvs=uvs,
            colors=colors,
            vif_data=_compile_vif_packet(
                positions, normals, uvs, colors, template, control_vector=safe_control
            ),
            primitive_count=primitive_count,
            rendered_triangle_count=rendered,
            bounds_min=minimum,
            bounds_max=maximum,
        ))
    rendered_faces: set[Face] = set()
    for packet in packets:
        sequence = packet.indices
        for index in range(2, len(sequence)):
            face = (
                (sequence[index - 1], sequence[index - 2], sequence[index])
                if index & 1
                else (sequence[index - 2], sequence[index - 1], sequence[index])
            )
            if len(set(face)) == 3:
                rendered_faces.add(_cyclic_face(face))
    if rendered_faces != source_faces:
        missing = len(source_faces - rendered_faces)
        extra = len(rendered_faces - source_faces)
        raise UG1ConversionError(
            f"Triangle strip validation mismatch: {missing} source triangle(s) missing, {extra} unexpected."
        )
    return packets


def _chunk(chunk_id: int, payload: bytes) -> bytes:
    return struct.pack("<II", chunk_id, len(payload)) + payload


def compile_hp2_model_container(
    donor_container: bytes,
    donor_model: HP2Model,
    mesh: SimplifiedMesh,
    *,
    material_slot: Optional[int] = None,
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> Tuple[bytes, List[CompiledPacket], int]:
    """Compile arbitrary topology into the donor model identity."""
    material_slot = _choose_donor_material(donor_model) if material_slot is None else material_slot
    template = _packet_template(donor_container, donor_model, material_slot)
    packets = _compile_packets(mesh, template, packet_mode=packet_mode)

    roots = list(iter_chunks(donor_container))
    if len(roots) != 1 or roots[0].chunk_id != 0x80034002:
        raise UG1ConversionError("Donor bytes are not one HP2 model container.")
    root = roots[0]
    subchunks = list(iter_chunks(donor_container, root.payload_offset, root.payload_size))
    by_id = {chunk.chunk_id: chunk for chunk in subchunks}
    header_chunk = by_id.get(0x00034003)
    metadata_chunk = by_id.get(0x00034004)
    vif_chunk = by_id.get(0x00034005)
    if header_chunk is None or metadata_chunk is None or vif_chunk is None:
        raise UG1ConversionError("Donor model is missing required header/metadata/VIF chunks.")

    header_payload = bytearray(donor_container[header_chunk.payload_offset:header_chunk.end_offset])
    header_start, _ = strip_1111_words(donor_container, header_chunk.payload_offset, header_chunk.payload_size)
    header_relative = header_start - header_chunk.payload_offset
    all_positions = [position for packet in packets for position in packet.positions]
    model_min, model_max = _bounds(all_positions)
    total_primitives = sum(packet.rendered_triangle_count for packet in packets)
    total_packet_vertices = sum(len(packet.positions) for packet in packets)
    unique_vertices = len(mesh.vertices)
    struct.pack_into(
        "<4H",
        header_payload,
        header_relative + 0x34,
        len(packets),
        min(0xFFFF, total_primitives),
        min(0xFFFF, total_packet_vertices),
        min(0xFFFF, unique_vertices),
    )
    struct.pack_into("<3f", header_payload, header_relative + 0x40, *model_min)
    struct.pack_into("<3f", header_payload, header_relative + 0x50, *model_max)

    metadata_prefix_start, _ = strip_1111_words(
        donor_container, metadata_chunk.payload_offset, metadata_chunk.payload_size
    )
    metadata_prefix = donor_container[metadata_chunk.payload_offset:metadata_prefix_start]
    vif_prefix_start, _ = strip_1111_words(donor_container, vif_chunk.payload_offset, vif_chunk.payload_size)
    vif_prefix = donor_container[vif_chunk.payload_offset:vif_prefix_start]

    vif_payload = bytearray(vif_prefix)
    metadata_payload = bytearray(metadata_prefix)
    vif_offset = 0
    for packet in packets:
        qwc = len(packet.vif_data) // 16
        if qwc > 0xFFFF:
            raise UG1ConversionError("One compiled VIF packet exceeds the metadata QWC field.")
        packed_counts = (
            (packet.material_slot & 0xFF)
            | ((len(packet.positions) & 0xFF) << 8)
            | ((packet.rendered_triangle_count & 0xFF) << 16)
            | ((packet.material_slot & 0xFF) << 24)
        )
        record = bytearray(0x40)
        struct.pack_into("<I", record, 0x00, packet.material_slot)
        struct.pack_into("<I", record, 0x04, template.metadata_word1)
        struct.pack_into("<I", record, 0x08, vif_offset)
        struct.pack_into("<I", record, 0x0C, ((template.metadata_flags & 0xFFFF) << 16) | qwc)
        struct.pack_into("<3f", record, 0x10, *packet.bounds_min)
        struct.pack_into("<I", record, 0x1C, packed_counts)
        struct.pack_into("<3f", record, 0x20, *packet.bounds_max)
        struct.pack_into("<I", record, 0x2C, template.metadata_flags)
        struct.pack_into("<3I", record, 0x30, *template.metadata_words)
        metadata_payload.extend(record)
        vif_payload.extend(packet.vif_data)
        vif_offset += len(packet.vif_data)

    replacements = {
        0x00034003: _chunk(0x00034003, bytes(header_payload)),
        0x00034004: _chunk(0x00034004, bytes(metadata_payload)),
        0x00034005: _chunk(0x00034005, bytes(vif_payload)),
    }
    rebuilt_children = bytearray()
    for subchunk in subchunks:
        rebuilt_children.extend(
            replacements.get(
                subchunk.chunk_id,
                donor_container[subchunk.offset:subchunk.end_offset],
            )
        )
    rebuilt = _chunk(0x80034002, bytes(rebuilt_children))
    try:
        decoded = parse_model_container(rebuilt, source_offset=0, pack_index=donor_model.pack_index)
    except Exception as exc:
        raise UG1ConversionError(f"Compiled HP2 model failed decoder validation: {exc}") from exc
    if decoded.name != donor_model.name or decoded.object_hash != donor_model.object_hash:
        raise UG1ConversionError("Compiled model did not preserve donor name/hash identity.")
    if decoded.vertex_count != total_packet_vertices:
        raise UG1ConversionError("Compiled model vertex count did not survive VIF validation.")
    _validate_decoded_topology(mesh, decoded)
    return rebuilt, packets, material_slot


def replace_model_container_variable(
    geometry_data: bytes,
    donor_model: HP2Model,
    replacement: bytes,
) -> bytes:
    """Splice a variable-size model container and update its parent pack size."""
    old_size = struct.unpack_from("<I", geometry_data, donor_model.source_offset + 4)[0] + 8
    old_end = donor_model.source_offset + old_size
    if old_end > len(geometry_data):
        raise UG1ConversionError("Donor model container extends beyond GEOMETRY.BIN.")
    parent = next(
        (
            chunk
            for chunk in iter_chunks(geometry_data)
            if chunk.chunk_id == 0x80034000
            and chunk.payload_offset <= donor_model.source_offset < chunk.end_offset
        ),
        None,
    )
    if parent is None:
        raise UG1ConversionError("Could not find the donor model's 0x80034000 parent pack.")
    delta = len(replacement) - old_size
    output = bytearray(geometry_data[:donor_model.source_offset])
    output.extend(replacement)
    output.extend(geometry_data[old_end:])
    struct.pack_into("<I", output, parent.offset + 4, parent.payload_size + delta)
    rebuilt = bytes(output)
    library = parse_track_model_library(rebuilt, strict=True)
    candidate = next(
        (
            model
            for model in library.models
            if model.name == donor_model.name and model.object_hash == donor_model.object_hash
        ),
        None,
    )
    if candidate is None:
        raise UG1ConversionError("Rebuilt GEOMETRY.BIN no longer contains the target donor component.")
    return rebuilt


def resize_geometry_with_terminal_padding(geometry_data: bytes, target_size: int) -> bytes:
    """Resize GEOMETRY.BIN to an exact archive-slot size using its final padding chunk.

    Retail HP2 car geometry files end with a top-level ``0x00000000`` padding
    chunk.  Size-changing component replacement may consume more or less of
    that reserve.  Rebuilding the terminal padding chunk lets the decoded BIN
    remain exactly the original archive-entry size without changing any model
    container or inventing bytes outside the chunk stream.
    """
    if target_size <= 0:
        raise ValueError("target_size must be positive")
    chunks = list(iter_chunks(geometry_data))
    if not chunks:
        raise UG1ConversionError("GEOMETRY.BIN has no top-level chunks.")

    last = chunks[-1]
    content_end = last.offset if last.chunk_id == 0x00000000 else len(geometry_data)
    minimum_size = content_end + 8
    if minimum_size > target_size:
        raise UG1ConversionError(
            f"Compiled GEOMETRY content needs at least {minimum_size:,} bytes, "
            f"but the original BIN archive slot is {target_size:,} bytes."
        )

    padding_payload_size = target_size - minimum_size
    resized = geometry_data[:content_end] + _chunk(0x00000000, b"\0" * padding_payload_size)
    if len(resized) != target_size:
        raise UG1ConversionError("Internal GEOMETRY padding calculation produced the wrong size.")
    parse_track_model_library(resized, strict=True)
    return resized


def build_experimental_lod_chain_fitting_bin_slot(
    *,
    ug1_geometry_path: Path,
    source_mesh_name: str,
    hp2_geometry_data: bytes,
    target_budgets: Sequence[Tuple[str, int]],
    target_geometry_size: int,
) -> Tuple[bytes, Tuple[ConversionBuildResult, ...], float, Tuple[Tuple[str, int], ...]]:
    """Compile A/B/C/D and automatically reduce detail until GEOMETRY.BIN fits.

    The validated Fast Test and Full Verified workflows patch archive entries
    in place, so both GEOMETRY.BIN and GEOMETRY.LZC must retain their clean
    archive-entry sizes.  This helper tries progressively smaller source-face
    budgets, then consumes or restores the retail file's terminal padding
    chunk to make the decoded BIN exactly the original size.
    """
    if not target_budgets:
        raise ValueError("At least one HP2 target component is required.")
    if target_geometry_size <= 0:
        raise ValueError("target_geometry_size must be positive")

    scales = (1.00, 0.95, 0.90, 0.85, 0.80, 0.75, 0.70, 0.65, 0.60, 0.55, 0.50, 0.45, 0.40, 0.35, 0.30, 0.25)
    failures: List[str] = []
    for scale in scales:
        scaled_budgets = tuple(
            (name, max(64, int(round(budget * scale))))
            for name, budget in target_budgets
        )
        try:
            rebuilt, results = build_experimental_lod_chain(
                ug1_geometry_path=ug1_geometry_path,
                source_mesh_name=source_mesh_name,
                hp2_geometry_data=hp2_geometry_data,
                target_budgets=scaled_budgets,
            )
            exact = resize_geometry_with_terminal_padding(rebuilt, target_geometry_size)
            return exact, results, scale, scaled_budgets
        except UG1ConversionError as exc:
            failures.append(f"{scale:.2f}: {exc}")

    detail = "\n".join(failures[-5:])
    raise UG1ConversionError(
        "Could not reduce the converted body chain enough to fit the original "
        f"{target_geometry_size:,}-byte GEOMETRY.BIN slot.\n\nLast attempts:\n{detail}"
    )


def _build_from_simplified(
    *,
    source_mesh: UG1MeshData,
    simplified: SimplifiedMesh,
    hp2_geometry_data: bytes,
    donor_model: HP2Model,
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> ConversionBuildResult:
    fitted = fit_mesh_to_donor(simplified, donor_model)
    donor_container = _raw_model_container(hp2_geometry_data, donor_model)
    compiled_container, packets, material_slot = compile_hp2_model_container(
        donor_container, donor_model, fitted, packet_mode=packet_mode
    )
    rebuilt_geometry = replace_model_container_variable(
        hp2_geometry_data, donor_model, compiled_container
    )
    lower_lods = tuple(
        model.name
        for model in parse_track_model_library(hp2_geometry_data, strict=False).models
        if model.name.startswith(donor_model.name[:-1])
        and model.name != donor_model.name
        and model.name.upper().endswith(("_B", "_C", "_D"))
    )
    return ConversionBuildResult(
        geometry_data=rebuilt_geometry,
        compiled_container=compiled_container,
        source_mesh_name=source_mesh.name,
        target_component_name=donor_model.name,
        material_slot=material_slot,
        source_vertices=len(source_mesh.vertices),
        source_triangles=len(source_mesh.faces),
        simplified_vertices=len(fitted.vertices),
        simplified_triangles=len(fitted.faces),
        packet_vertices=sum(len(packet.positions) for packet in packets),
        packet_primitives=sum(packet.rendered_triangle_count for packet in packets),
        packet_count=len(packets),
        clustering_resolution=fitted.clustering_resolution,
        donor_container_size=len(donor_container),
        compiled_container_size=len(compiled_container),
        donor_geometry_size=len(hp2_geometry_data),
        compiled_geometry_size=len(rebuilt_geometry),
        lower_lods_retained=lower_lods,
        textures_retained_from_donor=True,
        packet_mode=packet_mode,
    )


def build_experimental_lod_chain(
    *,
    ug1_geometry_path: Path,
    source_mesh_name: str,
    hp2_geometry_data: bytes,
    target_budgets: Sequence[Tuple[str, int]],
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> Tuple[bytes, Tuple[ConversionBuildResult, ...]]:
    """Compile the same UG1 body into an HP2 A/B/C/D body chain."""
    if not target_budgets:
        raise ValueError("At least one HP2 target component is required.")
    source_mesh = load_ug1_mesh(ug1_geometry_path, source_mesh_name)
    ladder = simplify_ug1_mesh_ladder(source_mesh, [budget for _name, budget in target_budgets])
    current = hp2_geometry_data
    results: List[ConversionBuildResult] = []
    for target_name, budget in target_budgets:
        library = parse_track_model_library(current, strict=True)
        donor_model = next((model for model in library.models if model.name.upper() == target_name.upper()), None)
        if donor_model is None:
            raise UG1ConversionError(f"HP2 target component {target_name!r} was not found.")
        result = _build_from_simplified(
            source_mesh=source_mesh,
            simplified=ladder[budget],
            hp2_geometry_data=current,
            donor_model=donor_model,
            packet_mode=packet_mode,
        )
        current = result.geometry_data
        results.append(result)
    return current, tuple(results)


def build_exact_component_conversion(
    *,
    ug1_geometry_path: Path,
    source_mesh_name: str,
    hp2_geometry_data: bytes,
    target_component_name: str,
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> Tuple[bytes, Tuple[ConversionBuildResult, ...]]:
    """Repacketize one full-resolution UG1 mesh into one HP2 component.

    This preserves the decoded source vertices, UVs, normals and all
    non-degenerate source triangles.  It intentionally leaves donor B/C/D and
    auxiliary components untouched so the first runtime test isolates OPEL_A.
    """
    if packet_mode not in (PACKET_MODE_SINGLE_STRIP, PACKET_MODE_TRIANGLE_SAFE):
        raise ValueError("Exact conversion requires single-strip or triangle-safe packet mode.")
    source_mesh = load_ug1_mesh(ug1_geometry_path, source_mesh_name)
    exact_mesh = preserve_ug1_mesh(source_mesh)
    library = parse_track_model_library(hp2_geometry_data, strict=True)
    donor_model = next(
        (model for model in library.models if model.name.upper() == target_component_name.upper()),
        None,
    )
    if donor_model is None:
        raise UG1ConversionError(f"HP2 target component {target_component_name!r} was not found.")
    result = _build_from_simplified(
        source_mesh=source_mesh,
        simplified=exact_mesh,
        hp2_geometry_data=hp2_geometry_data,
        donor_model=donor_model,
        packet_mode=packet_mode,
    )
    return result.geometry_data, (result,)



def build_experimental_conversion(
    *,
    ug1_geometry_path: Path,
    source_mesh_name: str,
    hp2_geometry_data: bytes,
    donor_model: HP2Model,
    target_faces: int,
    packet_mode: str = PACKET_MODE_SINGLE_STRIP,
) -> ConversionBuildResult:
    source_mesh = load_ug1_mesh(ug1_geometry_path, source_mesh_name)
    simplified = simplify_ug1_mesh(source_mesh, target_faces)
    return _build_from_simplified(
        source_mesh=source_mesh,
        simplified=simplified,
        hp2_geometry_data=hp2_geometry_data,
        donor_model=donor_model,
        packet_mode=packet_mode,
    )
