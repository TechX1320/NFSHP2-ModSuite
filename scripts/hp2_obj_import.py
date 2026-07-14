#!/usr/bin/env python3
"""Safe same-topology OBJ importer for NFS HP2 PS2 model containers.

This is deliberately not a general mesh compiler.  It updates the float32
position and UV streams inside an existing 0x80034002 model container while
preserving its draw packets, triangle strips, material slots, vertex colours,
name, hash and byte size.  That provides a controlled first step toward full
custom OBJ replacement without pretending arbitrary topology is supported.
"""
from __future__ import annotations

import math
import struct
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from hp2_mesh import HP2Model, Vec2, Vec3, parse_model_container, parse_vif_commands
from track_extractor import iter_chunks, strip_1111_words

Face = Tuple[int, int, int]


class OBJImportError(ValueError):
    """Raised when an OBJ cannot safely fit the selected HP2 component slot."""


@dataclass(frozen=True)
class OBJMesh:
    positions: List[Vec3]
    uvs: List[Vec2]
    faces: List[Face]


@dataclass(frozen=True)
class OBJReplacementResult:
    container: bytes
    model: HP2Model
    changed_position_count: int
    changed_uv_count: int
    original_size: int


def _resolve_index(value: str, count: int, label: str) -> int:
    try:
        raw = int(value)
    except ValueError as exc:
        raise OBJImportError(f"Invalid {label} index {value!r}.") from exc
    if raw == 0:
        raise OBJImportError(f"OBJ {label} indices are 1-based; zero is invalid.")
    index = raw - 1 if raw > 0 else count + raw
    if not 0 <= index < count:
        raise OBJImportError(f"OBJ {label} index {raw} is outside the available range.")
    return index


def read_obj(path: Path) -> OBJMesh:
    """Read the conservative OBJ subset required by the HP2 component importer."""
    positions: List[Vec3] = []
    raw_uvs: List[Vec2] = []
    faces: List[Face] = []
    vertex_uv: Dict[int, int] = {}

    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError as exc:
        raise OBJImportError(f"Could not read OBJ: {exc}") from exc

    for line_number, source in enumerate(lines, 1):
        line = source.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        tag = parts[0].lower()
        if tag == "v":
            if len(parts) < 4:
                raise OBJImportError(f"Line {line_number}: vertex requires X Y Z.")
            try:
                value = (float(parts[1]), float(parts[2]), float(parts[3]))
            except ValueError as exc:
                raise OBJImportError(f"Line {line_number}: invalid vertex coordinates.") from exc
            if not all(math.isfinite(item) for item in value):
                raise OBJImportError(f"Line {line_number}: vertex contains NaN or infinity.")
            positions.append(value)
        elif tag == "vt":
            if len(parts) < 3:
                raise OBJImportError(f"Line {line_number}: texture coordinate requires U V.")
            try:
                value = (float(parts[1]), float(parts[2]))
            except ValueError as exc:
                raise OBJImportError(f"Line {line_number}: invalid texture coordinates.") from exc
            if not all(math.isfinite(item) for item in value):
                raise OBJImportError(f"Line {line_number}: UV contains NaN or infinity.")
            raw_uvs.append(value)
        elif tag == "f":
            if len(parts) != 4:
                raise OBJImportError(
                    f"Line {line_number}: only triangulated faces are supported; found {len(parts) - 1} corners."
                )
            vertex_indices: List[int] = []
            for token in parts[1:]:
                fields = token.split("/")
                vertex_index = _resolve_index(fields[0], len(positions), "vertex")
                vertex_indices.append(vertex_index)
                if len(fields) < 2 or not fields[1]:
                    raise OBJImportError(
                        f"Line {line_number}: every face corner needs a texture-coordinate index."
                    )
                uv_index = _resolve_index(fields[1], len(raw_uvs), "UV")
                previous = vertex_uv.setdefault(vertex_index, uv_index)
                if previous != uv_index:
                    raise OBJImportError(
                        f"Line {line_number}: vertex {vertex_index + 1} uses multiple UVs. "
                        "Split UV vertices are not supported by the same-topology importer."
                    )
            faces.append(tuple(vertex_indices))  # type: ignore[arg-type]

    if not positions:
        raise OBJImportError("OBJ contains no vertices.")
    if not faces:
        raise OBJImportError("OBJ contains no triangle faces.")
    if not raw_uvs:
        raise OBJImportError("OBJ contains no texture coordinates.")

    uvs: List[Vec2] = []
    for index in range(len(positions)):
        uv_index = vertex_uv.get(index)
        if uv_index is None:
            if len(raw_uvs) == len(positions):
                uv_index = index
            else:
                raise OBJImportError(
                    f"Vertex {index + 1} is not associated with a UV coordinate."
                )
        uvs.append(raw_uvs[uv_index])
    return OBJMesh(positions, uvs, faces)


def expected_model_faces(model: HP2Model) -> List[Face]:
    faces: List[Face] = []
    vertex_base = 0
    for packet in model.packets:
        faces.extend(
            (a + vertex_base, b + vertex_base, c + vertex_base)
            for a, b, c in packet.triangle_faces()
        )
        vertex_base += packet.vertex_count
    return faces


def validate_obj_for_model(mesh: OBJMesh, model: HP2Model) -> None:
    if len(mesh.positions) != model.vertex_count:
        raise OBJImportError(
            f"Vertex count mismatch. {model.name} requires exactly {model.vertex_count:,} vertices; "
            f"the OBJ contains {len(mesh.positions):,}."
        )
    if len(mesh.uvs) != model.vertex_count:
        raise OBJImportError(
            f"UV count mismatch. Expected one UV for each of {model.vertex_count:,} vertices."
        )
    expected = expected_model_faces(model)
    if len(mesh.faces) != len(expected):
        raise OBJImportError(
            f"Triangle count mismatch. {model.name} requires exactly {len(expected):,} triangles; "
            f"the OBJ contains {len(mesh.faces):,}."
        )
    # Winding and face order may change during a harmless OBJ round trip, but
    # the vertex-index connectivity must remain identical because the game
    # still uses the original PS2 triangle strips.
    imported_connectivity = Counter(tuple(sorted(face)) for face in mesh.faces)
    expected_connectivity = Counter(tuple(sorted(face)) for face in expected)
    if imported_connectivity != expected_connectivity:
        raise OBJImportError(
            "OBJ topology or vertex order changed. The current importer can move existing vertices and edit UVs, "
            "but it cannot add/remove/reorder vertices or change triangle connectivity yet."
        )


def _command_count(num: int) -> int:
    return 256 if num == 0 else num


def _pack_vectors(kind: int, vectors: Sequence[Sequence[float]], payload_size: int) -> bytes:
    formats = {0x0: "<f", 0x4: "<2f", 0x8: "<3f", 0xC: "<4f"}
    if kind not in formats:
        raise OBJImportError(f"Cannot encode unsupported float UNPACK type 0x{kind:X}.")
    fmt = formats[kind]
    expected_width = {0x0: 1, 0x4: 2, 0x8: 3, 0xC: 4}[kind]
    raw = bytearray()
    for vector in vectors:
        if len(vector) != expected_width:
            raise OBJImportError("Internal OBJ encoder vector-width mismatch.")
        raw.extend(struct.pack(fmt, *vector))
    if len(raw) > payload_size:
        raise OBJImportError("Encoded VIF payload is larger than its original fixed-size slot.")
    raw.extend(b"\0" * (payload_size - len(raw)))
    return bytes(raw)


def _position_vectors(positions: Sequence[Vec3]) -> Dict[int, List[Tuple[float, ...]]]:
    pools: Dict[int, List[Tuple[float, ...]]] = {0xC: [], 0x8: [], 0x4: [], 0x0: []}
    full, remainder = divmod(len(positions), 4)
    cursor = 0
    for _ in range(full):
        group = positions[cursor:cursor + 4]
        cursor += 4
        pools[0xC].extend([
            tuple(item[0] for item in group),
            tuple(item[1] for item in group),
            tuple(item[2] for item in group),
        ])
    tail = positions[cursor:]
    if remainder == 3:
        pools[0x8].extend([
            tuple(item[0] for item in tail),
            tuple(item[1] for item in tail),
            tuple(item[2] for item in tail),
        ])
    elif remainder == 2:
        pools[0x4].extend([
            tuple(item[0] for item in tail),
            tuple(item[1] for item in tail),
            tuple(item[2] for item in tail),
        ])
    elif remainder == 1:
        pools[0x0].extend([(tail[0][0],), (tail[0][1],), (tail[0][2],)])
    return pools


def _uv_vectors(uvs: Sequence[Vec2]) -> Dict[int, List[Tuple[float, ...]]]:
    pools: Dict[int, List[Tuple[float, ...]]] = {0xC: [], 0x4: []}
    full, remainder = divmod(len(uvs), 4)
    cursor = 0
    for _ in range(full):
        group = uvs[cursor:cursor + 4]
        cursor += 4
        pools[0xC].extend([
            (group[0][0], group[1][0], group[2][0], group[0][1]),
            (group[1][1], group[2][1], group[3][0], group[3][1]),
        ])
    tail = uvs[cursor:]
    if remainder == 3:
        pools[0xC].append((tail[0][0], tail[1][0], tail[2][0], tail[0][1]))
        pools[0x4].append((tail[1][1], tail[2][1]))
    elif remainder == 2:
        pools[0xC].append((tail[0][0], tail[1][0], tail[0][1], tail[1][1]))
    elif remainder == 1:
        pools[0x4].append((tail[0][0], tail[0][1]))
    return pools


def _patch_packet_stream(packet_data: bytes, positions: Sequence[Vec3], uvs: Sequence[Vec2]) -> bytes:
    commands = parse_vif_commands(packet_data)
    output = bytearray(packet_data)
    position_pools = _position_vectors(positions)
    uv_pools = _uv_vectors(uvs)
    position_cursor = {kind: 0 for kind in position_pools}
    uv_cursor = {kind: 0 for kind in uv_pools}

    for command in commands:
        if not (0x60 <= command.cmd <= 0x7F):
            continue
        kind = command.unpack_type
        count = _command_count(command.num)
        pool: List[Tuple[float, ...]] | None = None
        cursor_map: Dict[int, int] | None = None
        if 2 <= command.address < 0x20 and kind in position_pools:
            pool = position_pools[kind]
            cursor_map = position_cursor
        elif 0x20 <= command.address < 0x34 and kind in uv_pools:
            pool = uv_pools[kind]
            cursor_map = uv_cursor
        if pool is None or cursor_map is None:
            continue
        start = cursor_map[kind]
        end = start + count
        if end > len(pool):
            raise OBJImportError(
                f"Existing VIF command requests {count} vectors of type 0x{kind:X}, "
                "but the imported mesh does not provide a compatible fixed layout."
            )
        payload = _pack_vectors(kind, pool[start:end], len(command.payload))
        payload_start = command.offset + 4
        output[payload_start:payload_start + len(command.payload)] = payload
        cursor_map[kind] = end

    for kind, pool in position_pools.items():
        if position_cursor[kind] != len(pool):
            raise OBJImportError(f"Position encoder did not consume all type 0x{kind:X} vectors.")
    for kind, pool in uv_pools.items():
        if uv_cursor[kind] != len(pool):
            raise OBJImportError(f"UV encoder did not consume all type 0x{kind:X} vectors.")
    return bytes(output)


def _padded_bounds(positions: Sequence[Vec3], padding: float = 0.01) -> Tuple[Vec3, Vec3]:
    if not positions:
        raise OBJImportError("Cannot calculate bounds for an empty packet.")
    minimum = tuple(min(value[axis] for value in positions) - padding for axis in range(3))
    maximum = tuple(max(value[axis] for value in positions) + padding for axis in range(3))
    return minimum, maximum  # type: ignore[return-value]


def _close_tuple(a: Sequence[float], b: Sequence[float], tolerance: float = 2e-6) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b))


def replace_model_container_from_obj(
    container: bytes,
    model: HP2Model,
    obj_path: Path,
    *,
    flip_v: bool = True,
) -> OBJReplacementResult:
    """Replace positions/UVs in an existing fixed-size HP2 model container."""
    mesh = read_obj(obj_path)
    validate_obj_for_model(mesh, model)
    internal_uvs = [(u, 1.0 - v if flip_v else v) for u, v in mesh.uvs]

    roots = list(iter_chunks(container))
    if len(roots) != 1 or roots[0].chunk_id != 0x80034002:
        raise OBJImportError("Selected bytes are not one HP2 0x80034002 model container.")
    root = roots[0]
    subchunks = {chunk.chunk_id: chunk for chunk in iter_chunks(container, root.payload_offset, root.payload_size)}
    header_chunk = subchunks.get(0x00034003)
    metadata_chunk = subchunks.get(0x00034004)
    vif_chunk = subchunks.get(0x00034005)
    if not header_chunk or not metadata_chunk or not vif_chunk:
        raise OBJImportError("Model container is missing required header/metadata/VIF chunks.")

    header_start, _ = strip_1111_words(container, header_chunk.payload_offset, header_chunk.payload_size)
    metadata_start, metadata_size = strip_1111_words(container, metadata_chunk.payload_offset, metadata_chunk.payload_size)
    vif_start, _ = strip_1111_words(container, vif_chunk.payload_offset, vif_chunk.payload_size)
    if metadata_size < len(model.packets) * 0x40:
        raise OBJImportError("Model metadata table is shorter than the decoded packet list.")

    output = bytearray(container)
    vertex_cursor = 0
    packet_positions: List[List[Vec3]] = []
    packet_uvs: List[List[Vec2]] = []
    for packet_index, packet in enumerate(model.packets):
        count = packet.vertex_count
        positions = mesh.positions[vertex_cursor:vertex_cursor + count]
        uvs = internal_uvs[vertex_cursor:vertex_cursor + count]
        vertex_cursor += count
        packet_positions.append(positions)
        packet_uvs.append(uvs)

        packet_start = vif_start + packet.vif_offset
        if packet_index + 1 < len(model.packets):
            packet_end = vif_start + model.packets[packet_index + 1].vif_offset
        else:
            packet_end = vif_chunk.end_offset
        original_packet = bytes(output[packet_start:packet_end])
        patched_packet = _patch_packet_stream(original_packet, positions, uvs)
        if len(patched_packet) != len(original_packet):
            raise OBJImportError("Internal VIF rewrite changed a packet size.")
        output[packet_start:packet_end] = patched_packet

        bounds_min, bounds_max = _padded_bounds(positions)
        record = metadata_start + packet_index * 0x40
        struct.pack_into("<3f", output, record + 0x10, *bounds_min)
        struct.pack_into("<3f", output, record + 0x20, *bounds_max)

    all_positions = [position for packet in packet_positions for position in packet]
    model_min, model_max = _padded_bounds(all_positions)
    struct.pack_into("<3f", output, header_start + 0x40, *model_min)
    struct.pack_into("<3f", output, header_start + 0x50, *model_max)

    rebuilt = bytes(output)
    if len(rebuilt) != len(container):
        raise OBJImportError("OBJ replacement changed the model-container byte size.")
    try:
        candidate = parse_model_container(rebuilt, source_offset=0, pack_index=model.pack_index)
    except Exception as exc:
        raise OBJImportError(f"Rebuilt model failed HP2 validation: {exc}") from exc
    if candidate.name != model.name or candidate.object_hash != model.object_hash:
        raise OBJImportError("Rebuilt model identity changed unexpectedly.")
    if candidate.vertex_count != model.vertex_count or candidate.triangle_count != model.triangle_count:
        raise OBJImportError("Rebuilt model counts changed unexpectedly.")

    decoded_positions = [value for packet in candidate.packets for value in packet.positions]
    decoded_uvs = [value for packet in candidate.packets for value in packet.uvs]
    for index, (expected, actual) in enumerate(zip(mesh.positions, decoded_positions)):
        if not _close_tuple(expected, actual):
            raise OBJImportError(f"Position verification failed at vertex {index + 1}.")
    for index, (expected, actual) in enumerate(zip(internal_uvs, decoded_uvs)):
        if not _close_tuple(expected, actual):
            raise OBJImportError(f"UV verification failed at vertex {index + 1}.")

    original_positions = [value for packet in model.packets for value in packet.positions]
    original_uvs = [value for packet in model.packets for value in packet.uvs]
    changed_positions = sum(not _close_tuple(before, after) for before, after in zip(original_positions, decoded_positions))
    changed_uvs = sum(not _close_tuple(before, after) for before, after in zip(original_uvs, decoded_uvs))
    # Recalculated padded bounds can differ by a float32 rounding bit even when
    # the exported OBJ is completely unchanged. Preserve the exact original
    # container for a true no-op round trip.
    if changed_positions == 0 and changed_uvs == 0:
        return OBJReplacementResult(container, model, 0, 0, len(container))
    return OBJReplacementResult(rebuilt, candidate, changed_positions, changed_uvs, len(container))
