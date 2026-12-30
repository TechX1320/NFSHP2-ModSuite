#!/usr/bin/env python3
"""HP2 PS2 track model decoder and OBJ exporter.

Decodes the VIF1 UNPACK streams used by TRACKB## model chunks 0x34004/
0x34005. The format stores each draw packet as a triangle strip with:

* positions packed structure-of-arrays in V4/V3/V2/S-32 UNPACK commands
* UVs packed structure-of-arrays in V4/V2-32 UNPACK commands
* RGB5A1 vertex colours in V4-5 UNPACK commands
* per-packet material slots which reference hashes in chunk 0x34006

The implementation is intentionally read-only. It exports conventional OBJ/MTL
files and does not rebuild game geometry.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from track_extractor import Chunk, iter_chunks, read_c_string, safe_filename, strip_1111_words

Vec2 = Tuple[float, float]
Vec3 = Tuple[float, float, float]
Color4 = Tuple[float, float, float, float]
Face = Tuple[int, int, int]


@dataclass(frozen=True)
class VIFCommand:
    offset: int
    cmd: int
    num: int
    immediate: int
    payload: bytes

    @property
    def unpack_type(self) -> int:
        return self.cmd & 0x0F

    @property
    def address(self) -> int:
        return self.immediate & 0x03FF


@dataclass(frozen=True)
class MaterialRef:
    slot: int
    texture_hash: int
    texture_name: str = ""
    png_path: Optional[Path] = None

    @property
    def material_name(self) -> str:
        # Include the hash so two texture packs cannot silently collide when
        # they contain records with the same display name.
        if self.texture_hash:
            stem = safe_filename(self.texture_name) if self.texture_name else "Texture"
            return f"{stem}_{self.texture_hash:08X}"
        return safe_filename(self.texture_name or f"Material_{self.slot}")


@dataclass
class MeshPacket:
    index: int
    material_slot: int
    vif_offset: int
    vertex_count: int
    triangle_count: int
    positions: List[Vec3]
    uvs: List[Vec2]
    colors: List[Color4]
    source_bounds_min: Vec3
    source_bounds_max: Vec3
    metadata_flags_0c: int = 0
    metadata_flags_2c: int = 0
    metadata_words: Tuple[int, int, int] = (0, 0, 0)

    decoded_faces: Optional[List[Face]] = None

    def triangle_faces(self) -> List[Face]:
        """Use the VU restart masks, with a fallback for older packet formats."""
        if self.decoded_faces is not None:
            return self.decoded_faces
        maximum = max(0, min(self.triangle_count, self.vertex_count - 2))
        faces: List[Face] = []
        for strip_triangle in range(maximum):
            i = strip_triangle + 2
            if i & 1:
                faces.append((i - 1, i - 2, i))
            else:
                faces.append((i - 2, i - 1, i))
        return faces


@dataclass
class HP2Model:
    name: str
    object_hash: int
    track_id: int
    bbox_min: Vec3
    bbox_max: Vec3
    pivot: Tuple[float, ...]
    header_counts: Tuple[int, int, int, int]
    materials: List[MaterialRef]
    packets: List[MeshPacket]
    source_offset: int = 0
    pack_index: int = -1

    @property
    def vertex_count(self) -> int:
        return sum(len(packet.positions) for packet in self.packets)

    @property
    def triangle_count(self) -> int:
        return sum(len(packet.triangle_faces()) for packet in self.packets)


@dataclass(frozen=True)
class ModelParseWarning:
    model_name: str
    message: str


@dataclass
class ModelLibrary:
    models: List[HP2Model] = field(default_factory=list)
    by_hash: Dict[int, HP2Model] = field(default_factory=dict)
    warnings: List[ModelParseWarning] = field(default_factory=list)


def _round4(value: int) -> int:
    return (value + 3) & ~3


def _unpack_payload_size(cmd: int, num: int) -> int:
    count = 256 if num == 0 else num
    element_sizes = {
        0x0: 4,   # S-32
        0x1: 2,   # S-16
        0x2: 1,   # S-8
        0x4: 8,   # V2-32
        0x5: 4,   # V2-16
        0x6: 2,   # V2-8
        0x8: 12,  # V3-32
        0x9: 6,   # V3-16
        0xA: 3,   # V3-8
        0xC: 16,  # V4-32
        0xD: 8,   # V4-16
        0xE: 4,   # V4-8
        0xF: 2,   # V4-5 / RGB5A1
    }
    try:
        return _round4(element_sizes[cmd & 0x0F] * count)
    except KeyError as exc:
        raise ValueError(f"Unsupported VIF UNPACK command 0x{cmd:02X}.") from exc


def parse_vif_commands(data: bytes) -> List[VIFCommand]:
    commands: List[VIFCommand] = []
    pos = 0
    while pos + 4 <= len(data):
        start = pos
        word = struct.unpack_from("<I", data, pos)[0]
        immediate = word & 0xFFFF
        num = (word >> 16) & 0xFF
        cmd = (word >> 24) & 0x7F
        pos += 4
        payload_size = 0
        if 0x60 <= cmd <= 0x7F:
            payload_size = _unpack_payload_size(cmd, num)
        elif cmd == 0x20:  # STMASK
            payload_size = 4
        elif cmd in (0x30, 0x31):  # STROW/STCOL
            payload_size = 16
        elif cmd == 0x4A:  # MPG
            payload_size = (256 if num == 0 else num) * 8
        elif cmd in (0x50, 0x51):  # DIRECT/DIRECTHL
            payload_size = (65536 if immediate == 0 else immediate) * 16
        if pos + payload_size > len(data):
            raise ValueError(
                f"VIF command 0x{cmd:02X} at 0x{start:X} requests {payload_size} bytes "
                f"but only {len(data) - pos} remain."
            )
        payload = data[pos:pos + payload_size]
        pos += payload_size
        commands.append(VIFCommand(start, cmd, num, immediate, payload))
    if pos != len(data):
        trailing = data[pos:]
        if any(trailing):
            raise ValueError(f"VIF packet has {len(trailing)} non-zero trailing bytes.")
    return commands


def _float_vectors(command: VIFCommand) -> List[List[float]]:
    count = 256 if command.num == 0 else command.num
    kind = command.unpack_type
    formats = {0x0: ("<f", 4), 0x4: ("<2f", 8), 0x8: ("<3f", 12), 0xC: ("<4f", 16)}
    if kind not in formats:
        raise ValueError(f"UNPACK 0x{command.cmd:02X} is not a supported float vector.")
    fmt, size = formats[kind]
    return [list(struct.unpack_from(fmt, command.payload, index * size)) for index in range(count)]


def _signed_v4_8(command: VIFCommand) -> List[List[int]]:
    count = 256 if command.num == 0 else command.num
    return [list(struct.unpack_from("<4b", command.payload, index * 4)) for index in range(count)]


def _rgb5a1(command: VIFCommand) -> List[Color4]:
    count = 256 if command.num == 0 else command.num
    colors: List[Color4] = []
    for index in range(count):
        packed = struct.unpack_from("<H", command.payload, index * 2)[0]
        colors.append((
            (packed & 0x1F) / 31.0,
            ((packed >> 5) & 0x1F) / 31.0,
            ((packed >> 10) & 0x1F) / 31.0,
            float((packed >> 15) & 1),
        ))
    return colors


def _decode_positions(commands: Sequence[VIFCommand], vertex_count: int) -> List[Vec3]:
    result: List[Vec3] = []
    for command in commands:
        if not (0x60 <= command.cmd <= 0x7F and 2 <= command.address < 0x20):
            continue
        kind = command.unpack_type
        values = _float_vectors(command)
        if kind == 0xC:  # Full groups of four: x[4], y[4], z[4]
            if len(values) % 3:
                raise ValueError("V4-32 position stream is not divisible into XYZ planes.")
            for index in range(0, len(values), 3):
                xs, ys, zs = values[index:index + 3]
                result.extend((xs[i], ys[i], zs[i]) for i in range(4))
        elif kind == 0x8:  # Remainder group of three: x[3], y[3], z[3]
            if len(values) != 3:
                raise ValueError("V3-32 position remainder must contain three XYZ planes.")
            xs, ys, zs = values
            result.extend((xs[i], ys[i], zs[i]) for i in range(3))
        elif kind == 0x4:  # Remainder group of two: x[2], y[2], z[2]
            if len(values) != 3:
                raise ValueError("V2-32 position remainder must contain three XYZ planes.")
            xs, ys, zs = values
            result.extend((xs[i], ys[i], zs[i]) for i in range(2))
        elif kind == 0x0:  # Remainder group of one: x, y, z
            if len(values) != 3:
                raise ValueError("S-32 position remainder must contain X, Y and Z.")
            result.append((values[0][0], values[1][0], values[2][0]))
        else:
            raise ValueError(f"Unsupported position UNPACK type 0x{kind:X}.")
    if len(result) < vertex_count:
        raise ValueError(f"Decoded {len(result)} positions for {vertex_count} vertices.")
    return result[:vertex_count]


def _decode_uvs(commands: Sequence[VIFCommand], vertex_count: int) -> List[Vec2]:
    vectors4: List[List[float]] = []
    vectors2: List[List[float]] = []
    for command in commands:
        if not (0x60 <= command.cmd <= 0x7F and 0x20 <= command.address < 0x34):
            continue
        kind = command.unpack_type
        if kind == 0xC:
            vectors4.extend(_float_vectors(command))
        elif kind == 0x4:
            vectors2.extend(_float_vectors(command))
        else:
            raise ValueError(f"Unsupported UV UNPACK type 0x{kind:X}.")

    result: List[Vec2] = []
    full_groups, remainder = divmod(vertex_count, 4)
    cursor = 0
    for _ in range(full_groups):
        if cursor + 1 >= len(vectors4):
            raise ValueError("UV stream ended before all groups of four were decoded.")
        first, second = vectors4[cursor], vectors4[cursor + 1]
        cursor += 2
        # SPEED's VU layout is optimized for the microprogram rather than a
        # conventional U-plane/V-plane arrangement:
        #   first  = U0 U1 U2 V0
        #   second = V1 V2 U3 V3
        result.extend(((first[0], first[3]), (first[1], second[0]),
                       (first[2], second[1]), (second[2], second[3])))
    if remainder == 1:
        if not vectors2:
            raise ValueError("UV stream is missing its one-vertex remainder.")
        result.append((vectors2[-1][0], vectors2[-1][1]))
    elif remainder == 2:
        if cursor >= len(vectors4):
            raise ValueError("UV stream is missing its two-vertex remainder.")
        packed = vectors4[cursor]
        result.extend(((packed[0], packed[2]), (packed[1], packed[3])))
    elif remainder == 3:
        if cursor >= len(vectors4) or not vectors2:
            raise ValueError("UV stream is missing its three-vertex remainder.")
        packed = vectors4[cursor]
        tail = vectors2[-1]
        result.extend(((packed[0], packed[3]), (packed[1], tail[0]), (packed[2], tail[1])))
    if len(result) != vertex_count:
        raise ValueError(f"Decoded {len(result)} UVs for {vertex_count} vertices.")
    return result


def _decode_colors(commands: Sequence[VIFCommand], vertex_count: int) -> List[Color4]:
    result: List[Color4] = []
    for command in commands:
        if 0x60 <= command.cmd <= 0x7F and command.address == 0x34 and command.unpack_type == 0xF:
            result.extend(_rgb5a1(command))
    if not result:
        return [(1.0, 1.0, 1.0, 1.0)] * vertex_count
    if len(result) < vertex_count:
        raise ValueError(f"Decoded {len(result)} colours for {vertex_count} vertices.")
    return result[:vertex_count]


def _parse_packet(
    packet_index: int,
    packet_data: bytes,
    material_slot: int,
    vif_offset: int,
    record: bytes,
) -> MeshPacket:
    commands = parse_vif_commands(packet_data)
    header: Optional[List[int]] = None
    for command in commands:
        if 0x60 <= command.cmd <= 0x7F and command.address == 0 and command.unpack_type == 0xE:
            vectors = _signed_v4_8(command)
            if vectors:
                header = vectors[0]
                break
    if not header:
        raise ValueError("VIF draw packet has no V4-8 header at VU address 0.")
    vertex_count = header[0] & 0xFF
    packed_counts = struct.unpack_from("<I", record, 0x1C)[0]
    record_vertex_count = (packed_counts >> 8) & 0xFF
    triangle_count = (packed_counts >> 16) & 0xFF
    if record_vertex_count and record_vertex_count != vertex_count:
        raise ValueError(
            f"VIF header has {vertex_count} vertices, metadata says {record_vertex_count}."
        )
    positions = _decode_positions(commands, vertex_count)
    uvs = _decode_uvs(commands, vertex_count)
    colors = _decode_colors(commands, vertex_count)
    # A draw packet can contain several strips. Taking the first N
    # triangles would bridge unrelated panels with long, spiky faces.
    decoded_faces = None
    from u1bridge.core import decode_strip
    try:
        native = decode_strip(packet_data)
        triangles = native.triangles()
        if len(triangles) == triangle_count and len(native.verts) == vertex_count:
            decoded_faces = triangles
    except (IndexError, ValueError, struct.error):
        pass
    return MeshPacket(
        decoded_faces=decoded_faces,
        index=packet_index,
        material_slot=material_slot,
        vif_offset=vif_offset,
        vertex_count=vertex_count,
        triangle_count=triangle_count,
        positions=positions,
        uvs=uvs,
        colors=colors,
        source_bounds_min=struct.unpack_from("<3f", record, 0x10),
        source_bounds_max=struct.unpack_from("<3f", record, 0x20),
        metadata_flags_0c=struct.unpack_from("<I", record, 0x0C)[0],
        metadata_flags_2c=struct.unpack_from("<I", record, 0x2C)[0],
        metadata_words=struct.unpack_from("<3I", record, 0x30),
    )


def parse_model_container(
    data: bytes,
    *,
    source_offset: int = 0,
    pack_index: int = -1,
    texture_names: Optional[Dict[int, str]] = None,
    texture_pngs: Optional[Dict[int, Path]] = None,
) -> HP2Model:
    root_chunks = list(iter_chunks(data))
    if len(root_chunks) != 1 or root_chunks[0].chunk_id != 0x80034002:
        raise ValueError("Expected exactly one 0x80034002 model container.")
    root = root_chunks[0]
    subchunks = {chunk.chunk_id: chunk for chunk in iter_chunks(data, root.payload_offset, root.payload_size)}
    header_chunk = subchunks.get(0x00034003)
    metadata_chunk = subchunks.get(0x00034004)
    vif_chunk = subchunks.get(0x00034005)
    material_chunk = subchunks.get(0x00034006)
    if not header_chunk or not metadata_chunk or not vif_chunk:
        raise ValueError("Model is missing required 0x34003/0x34004/0x34005 chunks.")

    header, header_size = strip_1111_words(data, header_chunk.payload_offset, header_chunk.payload_size)
    if header_size < 0xA0:
        raise ValueError("Model header is shorter than 0xA0 bytes.")
    _ptr0, _ptr1, object_hash, track_id = struct.unpack_from("<4I", data, header)
    name = read_c_string(data, header + 0x10, 0x20)
    counts = struct.unpack_from("<4H", data, header + 0x34)
    bbox_min = struct.unpack_from("<3f", data, header + 0x40)
    bbox_max = struct.unpack_from("<3f", data, header + 0x50)
    pivot = struct.unpack_from("<16f", data, header + 0x60)

    material_hashes: List[int] = []
    if material_chunk:
        material_start, material_size = strip_1111_words(data, material_chunk.payload_offset, material_chunk.payload_size)
        if material_size % 8:
            raise ValueError("0x34006 material table is not aligned to 8-byte records.")
        for offset in range(material_start, material_chunk.end_offset, 8):
            material_hashes.append(struct.unpack_from("<I", data, offset)[0])
    texture_names = texture_names or {}
    texture_pngs = texture_pngs or {}
    materials = [
        MaterialRef(index, texture_hash, texture_names.get(texture_hash, ""), texture_pngs.get(texture_hash))
        for index, texture_hash in enumerate(material_hashes)
    ]

    metadata_start, metadata_size = strip_1111_words(data, metadata_chunk.payload_offset, metadata_chunk.payload_size)
    draw_count = counts[0]
    if metadata_size < draw_count * 0x40:
        raise ValueError(
            f"Model declares {draw_count} draw packets but 0x34004 contains only {metadata_size} bytes."
        )
    records = [data[metadata_start + i * 0x40:metadata_start + (i + 1) * 0x40] for i in range(draw_count)]

    vif_start, vif_size = strip_1111_words(data, vif_chunk.payload_offset, vif_chunk.payload_size)
    vif_data = data[vif_start:vif_chunk.end_offset]
    offsets = [struct.unpack_from("<I", record, 8)[0] for record in records]
    if offsets != sorted(offsets):
        raise ValueError("0x34004 VIF offsets are not sorted.")

    packets: List[MeshPacket] = []
    for index, record in enumerate(records):
        start = offsets[index]
        end = offsets[index + 1] if index + 1 < len(offsets) else len(vif_data)
        if not (0 <= start < end <= len(vif_data)):
            raise ValueError(f"Draw packet {index} has invalid VIF range 0x{start:X}-0x{end:X}.")
        material_slot = struct.unpack_from("<I", record, 0)[0]
        packets.append(_parse_packet(index, vif_data[start:end], material_slot, start, record))

    model = HP2Model(
        name=name,
        object_hash=object_hash,
        track_id=track_id,
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        pivot=pivot,
        header_counts=counts,
        materials=materials,
        packets=packets,
        source_offset=source_offset,
        pack_index=pack_index,
    )
    if len(packets) != counts[0]:
        raise ValueError(f"Decoded {len(packets)} packets; header declares {counts[0]}.")
    if model.vertex_count != counts[2]:
        raise ValueError(f"Decoded {model.vertex_count} vertices; header declares {counts[2]}.")
    # header count_1 matches triangle totals for many models but not all.
    # The per-draw count in 0x34004 is the authoritative rendered strip count.
    return model


def parse_track_model_library(
    track_data: bytes,
    *,
    texture_names: Optional[Dict[int, str]] = None,
    texture_pngs: Optional[Dict[int, Path]] = None,
    strict: bool = False,
) -> ModelLibrary:
    library = ModelLibrary()
    pack_index = 0
    for pack in (chunk for chunk in iter_chunks(track_data) if chunk.chunk_id == 0x80034000):
        for child in iter_chunks(track_data, pack.payload_offset, pack.payload_size):
            if child.chunk_id != 0x80034002:
                continue
            raw = track_data[child.offset:child.end_offset]
            try:
                model = parse_model_container(
                    raw,
                    source_offset=child.offset,
                    pack_index=pack_index,
                    texture_names=texture_names,
                    texture_pngs=texture_pngs,
                )
                library.models.append(model)
                library.by_hash[model.object_hash] = model
            except Exception as exc:
                name = f"0x{child.offset:X}"
                try:
                    root = next(iter_chunks(raw))
                    subs = {c.chunk_id: c for c in iter_chunks(raw, root.payload_offset, root.payload_size)}
                    header_chunk = subs.get(0x00034003)
                    if header_chunk:
                        q, remain = strip_1111_words(raw, header_chunk.payload_offset, header_chunk.payload_size)
                        if remain >= 0x30:
                            name = read_c_string(raw, q + 0x10, 0x20) or name
                except Exception:
                    pass
                library.warnings.append(ModelParseWarning(name, str(exc)))
                if strict:
                    raise
        pack_index += 1
    return library


def _axis_position(value: Vec3, blender_axes: bool) -> Vec3:
    # HP2 PS2 track/model data is already Z-up: scenery heading rotations
    # occur in the XY plane and the third placement coordinate is elevation.
    # Blender is also Z-up, so preserving coordinates is the least surprising
    # and keeps world-space road chunks aligned with scenery placements.
    return value


def _relative_texture_path(obj_dir: Path, png_path: Path) -> str:
    try:
        return os.path.relpath(png_path, obj_dir).replace("\\", "/")
    except ValueError:
        return png_path.as_posix()


def write_model_obj(
    model: HP2Model,
    obj_path: Path,
    *,
    blender_axes: bool = True,
    flip_v: bool = True,
    include_vertex_colors: bool = True,
    copy_textures: bool = False,
) -> Tuple[Path, Path]:
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    mtl_path = obj_path.with_suffix(".mtl")
    material_by_slot = {material.slot: material for material in model.materials}
    texture_output_dir = obj_path.parent / "Textures"

    mtl_lines = [f"# NFS HP2 PS2 material library for {model.name}", ""]
    used_slots = sorted({packet.material_slot for packet in model.packets})
    for slot in used_slots:
        material = material_by_slot.get(slot, MaterialRef(slot, 0, f"Material_{slot}"))
        mtl_lines.extend([
            f"newmtl {material.material_name}",
            "Ka 1.000000 1.000000 1.000000",
            "Kd 1.000000 1.000000 1.000000",
            "Ks 0.000000 0.000000 0.000000",
            "d 1.000000",
            "illum 1",
        ])
        if material.png_path and material.png_path.exists():
            texture_path = material.png_path
            if copy_textures:
                texture_output_dir.mkdir(parents=True, exist_ok=True)
                copied = texture_output_dir / texture_path.name
                if not copied.exists():
                    shutil.copy2(texture_path, copied)
                texture_path = copied
            mtl_lines.append(f"map_Kd {_relative_texture_path(obj_path.parent, texture_path)}")
        mtl_lines.append("")
    mtl_path.write_text("\n".join(mtl_lines), encoding="utf-8")

    lines = [
        f"# NFS Hot Pursuit 2 PS2 model: {model.name}",
        f"# Object hash: 0x{model.object_hash:08X}",
        f"# Vertices: {model.vertex_count}; triangles: {model.triangle_count}",
        f"mtllib {mtl_path.name}",
        f"o {safe_filename(model.name)}",
    ]
    vertex_base = 1
    uv_base = 1
    for packet in model.packets:
        material = material_by_slot.get(packet.material_slot, MaterialRef(packet.material_slot, 0, f"Material_{packet.material_slot}"))
        lines.append(f"g Packet_{packet.index:04d}")
        lines.append(f"usemtl {material.material_name}")
        for position, color in zip(packet.positions, packet.colors):
            x, y, z = _axis_position(position, blender_axes)
            if include_vertex_colors:
                lines.append(f"v {x:.9g} {y:.9g} {z:.9g} {color[0]:.6g} {color[1]:.6g} {color[2]:.6g}")
            else:
                lines.append(f"v {x:.9g} {y:.9g} {z:.9g}")
        for u, v in packet.uvs:
            lines.append(f"vt {u:.9g} {(1.0 - v if flip_v else v):.9g}")
        for a, b, c in packet.triangle_faces():
            a += vertex_base; b += vertex_base; c += vertex_base
            ta = uv_base + (a - vertex_base)
            tb = uv_base + (b - vertex_base)
            tc = uv_base + (c - vertex_base)
            lines.append(f"f {a}/{ta} {b}/{tb} {c}/{tc}")
        vertex_base += len(packet.positions)
        uv_base += len(packet.uvs)
    obj_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return obj_path, mtl_path


def write_model_manifest(model: HP2Model, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "name": model.name,
        "object_hash": model.object_hash,
        "object_hash_hex": f"0x{model.object_hash:08X}",
        "track_id": model.track_id,
        "source_offset": model.source_offset,
        "pack_index": model.pack_index,
        "bbox_min": model.bbox_min,
        "bbox_max": model.bbox_max,
        "pivot": list(model.pivot),
        "header_counts": list(model.header_counts),
        "vertex_count": model.vertex_count,
        "triangle_count": model.triangle_count,
        "materials": [
            {
                "slot": material.slot,
                "texture_hash": material.texture_hash,
                "texture_hash_hex": f"0x{material.texture_hash:08X}",
                "texture_name": material.texture_name,
                "png_path": str(material.png_path) if material.png_path else "",
            }
            for material in model.materials
        ],
        "packets": [
            {
                "index": packet.index,
                "material_slot": packet.material_slot,
                "vif_offset": packet.vif_offset,
                "vertex_count": packet.vertex_count,
                "triangle_count": packet.triangle_count,
                "bounds_min": packet.source_bounds_min,
                "bounds_max": packet.source_bounds_max,
                "flags_0c": f"0x{packet.metadata_flags_0c:08X}",
                "flags_2c": f"0x{packet.metadata_flags_2c:08X}",
                "metadata_words": [f"0x{x:08X}" for x in packet.metadata_words],
            }
            for packet in model.packets
        ],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _material_for_packet(model: HP2Model, packet: MeshPacket) -> MaterialRef:
    if 0 <= packet.material_slot < len(model.materials):
        return model.materials[packet.material_slot]
    return MaterialRef(
        packet.material_slot,
        0,
        f"Model_{model.object_hash:08X}_Slot_{packet.material_slot}",
    )


def collect_materials(models: Iterable[HP2Model]) -> Dict[str, MaterialRef]:
    materials: Dict[str, MaterialRef] = {}
    for model in models:
        for packet in model.packets:
            material = _material_for_packet(model, packet)
            materials.setdefault(material.material_name, material)
    return materials


def write_material_library(models: Iterable[HP2Model], mtl_path: Path) -> Path:
    """Write one reusable material library for a model/scene collection."""
    mtl_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# NFS Hot Pursuit 2 PS2 decoded material library",
        "# PNG links are included only for texture layouts decoded by the suite.",
        "",
    ]
    for name, material in sorted(collect_materials(models).items()):
        lines.extend([
            f"newmtl {name}",
            "Ka 1.000000 1.000000 1.000000",
            "Kd 1.000000 1.000000 1.000000",
            "Ks 0.000000 0.000000 0.000000",
            "d 1.000000",
            "illum 1",
        ])
        if material.png_path and material.png_path.exists():
            rel = _relative_texture_path(mtl_path.parent, material.png_path)
            lines.append(f"map_Kd {rel}")
            # The exported PNG retains its alpha channel. Programs that honor
            # map_d can use it for trees, signs, light beams and other cutouts.
            lines.append(f"map_d {rel}")
        lines.append("")
    mtl_path.write_text("\n".join(lines), encoding="utf-8")
    return mtl_path


def _write_packet_obj(
    handle,
    model: HP2Model,
    packet: MeshPacket,
    *,
    vertex_base: int,
    uv_base: int,
    transform: Optional[Callable[[Vec3], Vec3]] = None,
    flip_v: bool = True,
    include_vertex_colors: bool = True,
) -> Tuple[int, int, int]:
    material = _material_for_packet(model, packet)
    handle.write(f"usemtl {material.material_name}\n")
    transform = transform or (lambda value: value)
    for position, color in zip(packet.positions, packet.colors):
        x, y, z = transform(position)
        if include_vertex_colors:
            handle.write(
                f"v {x:.9g} {y:.9g} {z:.9g} "
                f"{color[0]:.6g} {color[1]:.6g} {color[2]:.6g}\n"
            )
        else:
            handle.write(f"v {x:.9g} {y:.9g} {z:.9g}\n")
    for u, v in packet.uvs:
        handle.write(f"vt {u:.9g} {(1.0 - v if flip_v else v):.9g}\n")
    triangle_count = 0
    for a, b, c in packet.triangle_faces():
        va, vb, vc = vertex_base + a, vertex_base + b, vertex_base + c
        ta, tb, tc = uv_base + a, uv_base + b, uv_base + c
        handle.write(f"f {va}/{ta} {vb}/{tb} {vc}/{tc}\n")
        triangle_count += 1
    return (
        vertex_base + len(packet.positions),
        uv_base + len(packet.uvs),
        triangle_count,
    )


def write_model_obj_shared(
    model: HP2Model,
    obj_path: Path,
    shared_mtl_path: Path,
    *,
    flip_v: bool = True,
    include_vertex_colors: bool = True,
) -> Tuple[Path, int, int]:
    """Write a conventional model OBJ that references a shared MTL file."""
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    mtl_ref = _relative_texture_path(obj_path.parent, shared_mtl_path)
    with obj_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"# NFS Hot Pursuit 2 PS2 model: {model.name}\n")
        handle.write(f"# Object hash: 0x{model.object_hash:08X}\n")
        handle.write(f"# Source coordinate system: right-handed Z-up\n")
        handle.write(f"mtllib {mtl_ref}\n")
        handle.write(f"o {safe_filename(model.name)}\n")
        handle.write("s 1\n")
        vertex_base = 1
        uv_base = 1
        triangle_total = 0
        for packet in model.packets:
            handle.write(f"g Packet_{packet.index:04d}\n")
            vertex_base, uv_base, triangles = _write_packet_obj(
                handle,
                model,
                packet,
                vertex_base=vertex_base,
                uv_base=uv_base,
                flip_v=flip_v,
                include_vertex_colors=include_vertex_colors,
            )
            triangle_total += triangles
    return obj_path, vertex_base - 1, triangle_total


def export_model_library_obj(
    library: ModelLibrary,
    output_root: Path,
    *,
    mtl_path: Optional[Path] = None,
) -> List[dict]:
    """Export every unique named model to an OBJ grouped by source model pack."""
    output_root.mkdir(parents=True, exist_ok=True)
    mtl_path = mtl_path or (output_root / "HP2_Track_Materials.mtl")
    write_material_library(library.models, mtl_path)
    rows: List[dict] = []
    per_pack_index: Dict[int, int] = {}
    for model in library.models:
        model_index = per_pack_index.get(model.pack_index, 0)
        per_pack_index[model.pack_index] = model_index + 1
        pack_dir = output_root / f"Pack_{model.pack_index:02d}"
        obj_path = pack_dir / (
            f"{model_index:04d}_{safe_filename(model.name)}_{model.object_hash:08X}.obj"
        )
        _path, vertices, triangles = write_model_obj_shared(model, obj_path, mtl_path)
        rows.append({
            "pack_index": model.pack_index,
            "model_index": model_index,
            "name": model.name,
            "object_hash": model.object_hash,
            "object_hash_hex": f"0x{model.object_hash:08X}",
            "vertices": vertices,
            "triangles": triangles,
            "materials": len({p.material_slot for p in model.packets}),
            "obj_file": str(obj_path.relative_to(output_root.parent)),
        })
    return rows


def _instance_transform(instance: dict) -> Callable[[Vec3], Vec3]:
    """Return an HP2 scenery placement transform.

    The nine signed 1.14 values are matrix columns in the PS2 scene record.
    Translation is stored as three ordinary floats. Track/model coordinates are
    already Z-up, so no additional axis swap is applied.
    """
    matrix = [float(instance.get(f"rotation_{index}", 0.0)) for index in range(9)]
    px = float(instance.get("position_x", 0.0))
    py = float(instance.get("position_y", 0.0))
    pz = float(instance.get("position_z", 0.0))

    def transform(value: Vec3) -> Vec3:
        x, y, z = value
        return (
            matrix[0] * x + matrix[3] * y + matrix[6] * z + px,
            matrix[1] * x + matrix[4] * y + matrix[7] * z + py,
            matrix[2] * x + matrix[5] * y + matrix[8] * z + pz,
        )

    return transform


def write_scene_obj(
    library: ModelLibrary,
    instances: Sequence[dict],
    obj_path: Path,
    shared_mtl_path: Path,
    *,
    scene_name: str,
    flip_v: bool = True,
    include_vertex_colors: bool = True,
) -> dict:
    """Flatten HP2 model instances into one directly importable OBJ scene."""
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    mtl_ref = _relative_texture_path(obj_path.parent, shared_mtl_path)
    vertex_base = 1
    uv_base = 1
    triangle_total = 0
    exported_instances = 0
    unresolved_instances = 0
    with obj_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"# NFS Hot Pursuit 2 PS2 decoded track scene: {scene_name}\n")
        handle.write("# Source coordinate system: right-handed Z-up; units preserved from game data.\n")
        handle.write(f"mtllib {mtl_ref}\n")
        handle.write(f"o {safe_filename(scene_name)}\n")
        handle.write("s 1\n")
        for ordinal, instance in enumerate(instances):
            try:
                object_hash = int(instance.get("object_hash", ""))
            except (TypeError, ValueError):
                unresolved_instances += 1
                continue
            model = library.by_hash.get(object_hash)
            if model is None:
                unresolved_instances += 1
                continue
            section_id = instance.get("section_id", -1)
            instance_index = instance.get("instance_index", ordinal)
            group = safe_filename(
                f"Section_{section_id}_Instance_{instance_index}_{model.name}_{model.object_hash:08X}"
            )
            handle.write(f"g {group}\n")
            transform = _instance_transform(instance)
            for packet in model.packets:
                vertex_base, uv_base, triangles = _write_packet_obj(
                    handle,
                    model,
                    packet,
                    vertex_base=vertex_base,
                    uv_base=uv_base,
                    transform=transform,
                    flip_v=flip_v,
                    include_vertex_colors=include_vertex_colors,
                )
                triangle_total += triangles
            exported_instances += 1
    return {
        "obj_file": str(obj_path),
        "exported_instances": exported_instances,
        "unresolved_instances": unresolved_instances,
        "vertices": vertex_base - 1,
        "triangles": triangle_total,
    }


def export_section_scene_objs(
    library: ModelLibrary,
    instances: Sequence[dict],
    output_root: Path,
    shared_mtl_path: Path,
    *,
    scene_stem: str,
) -> List[dict]:
    """Export one manageable OBJ scene per streaming/scenery section."""
    output_root.mkdir(parents=True, exist_ok=True)
    grouped: Dict[int, List[dict]] = {}
    for instance in instances:
        section_id = int(instance.get("section_id", -1))
        grouped.setdefault(section_id, []).append(instance)
    rows: List[dict] = []
    for section_id, section_instances in sorted(grouped.items()):
        obj_path = output_root / f"Section_{section_id:03d}.obj"
        result = write_scene_obj(
            library,
            section_instances,
            obj_path,
            shared_mtl_path,
            scene_name=f"{scene_stem} Section {section_id}",
        )
        result["section_id"] = section_id
        result["instance_records"] = len(section_instances)
        result["obj_file"] = str(obj_path.relative_to(output_root.parent))
        rows.append(result)
    return rows
