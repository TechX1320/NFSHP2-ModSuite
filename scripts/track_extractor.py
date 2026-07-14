#!/usr/bin/env python3
"""Organized track asset extractor for NFS Hot Pursuit 2 PS2.

This module extracts HP2 PS2 tracks into ordinary artist-facing assets:

* native TRACKB##.LZC decompression
* embedded track/display name detection from chunk 0x34200
* real OBJ/MTL export for every named model
* complete-track and per-streaming-section OBJ scene export
* scenery placement CSV/JSON manifests
* companion location/track TexturePack inventories and decoded PNGs
* optional raw developer chunks for continued reverse engineering
* optional shareable ZIP archive of the organized folder

The extractor is read-only. It never changes source game files.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import shutil
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from ea_comp_lzc import decompress_lzc_bytes, parse_lzc_header
from hp2_tpk import HP2TexturePack, write_png_rgba
from track_splines import export_track_splines, parse_track_spline_data

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - CLI/core still works without Tk
    tk = None
    filedialog = None
    messagebox = None
    ttk = None


TRACK_FILE_RE = re.compile(r"TRACKB(\d+)\.(LZC|BUN)$", re.I)
INVALID_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class TrackIdentity:
    track_number: Optional[int]
    embedded_name: str
    friendly_name: str
    location_name: str
    source_tag: str
    identity_chunk_offset: Optional[int]

    @property
    def folder_name(self) -> str:
        prefix = f"Track{self.track_number:02d}" if self.track_number is not None else "Track"
        suffix = safe_filename(self.friendly_name or self.embedded_name or self.location_name or "Unknown")
        return f"{prefix}_{suffix}_Extracted"


@dataclass(frozen=True)
class ExtractionOptions:
    export_png_textures: bool = True
    export_raw_textures: bool = False
    export_obj_models: bool = True
    export_section_objs: bool = True
    export_complete_obj: bool = True
    export_splines: bool = True
    export_raw_models: bool = False
    export_root_chunks: bool = False
    create_zip_archive: bool = True


@dataclass(frozen=True)
class Chunk:
    offset: int
    chunk_id: int
    payload_size: int
    payload_offset: int
    end_offset: int

    @property
    def total_size(self) -> int:
        return self.payload_size + 8


def safe_filename(value: str, fallback: str = "unnamed") -> str:
    value = value.strip().replace(" ", "_")
    value = INVALID_FILENAME_RE.sub("_", value)
    value = re.sub(r"_+", "_", value).strip("._-")
    return value or fallback


def read_c_string(data: bytes, offset: int, max_len: int) -> str:
    raw = data[offset: offset + max_len].split(b"\0", 1)[0]
    return raw.decode("ascii", "replace").strip()


def iter_chunks(data: bytes, start: int = 0, size: Optional[int] = None) -> Iterator[Chunk]:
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
        yield Chunk(pos, chunk_id, payload_size, payload_offset, next_pos)
        pos = next_pos
    if pos != end:
        raise ValueError(f"Chunk range ended at 0x{pos:X}; expected 0x{end:X}.")


def strip_1111_words(data: bytes, offset: int, size: int) -> Tuple[int, int]:
    end = offset + size
    pos = offset
    while pos + 4 <= end and struct.unpack_from("<I", data, pos)[0] == 0x11111111:
        pos += 4
    return pos, end - pos


def parse_track_number(path: Path, embedded_name: str = "") -> Optional[int]:
    match = TRACK_FILE_RE.search(path.name)
    if match:
        return int(match.group(1))
    match = re.search(r"\bT(\d+)\b", embedded_name, re.I)
    if match:
        return int(match.group(1))
    return None


def detect_track_identity(data: bytes, source_path: Path) -> TrackIdentity:
    embedded_name = ""
    location_name = ""
    source_tag = ""
    identity_offset: Optional[int] = None

    try:
        for chunk in iter_chunks(data):
            if chunk.chunk_id != 0x00034200:
                continue
            identity_offset = chunk.offset
            embedded_name = read_c_string(data, chunk.payload_offset, min(0x40, chunk.payload_size))
            if chunk.payload_size > 0x20:
                source_tag = read_c_string(data, chunk.payload_offset + 0x20, min(0x40, chunk.payload_size - 0x20))
            # HP2's track identity block stores the environment/location label
            # at payload + 0x84 in the PS2 tracks examined so far.
            if chunk.payload_size > 0x84:
                location_name = read_c_string(data, chunk.payload_offset + 0x84, min(0x20, chunk.payload_size - 0x84))
            break
    except ValueError:
        # Keep a useful fallback even for a partially understood/corrupt file.
        pass

    track_number = parse_track_number(source_path, embedded_name)
    friendly_name = re.sub(r"\s+T\d+\s*$", "", embedded_name, flags=re.I).strip()
    if not friendly_name:
        friendly_name = location_name or (f"Track {track_number}" if track_number is not None else "Unknown Track")

    return TrackIdentity(
        track_number=track_number,
        embedded_name=embedded_name,
        friendly_name=friendly_name,
        location_name=location_name,
        source_tag=source_tag,
        identity_chunk_offset=identity_offset,
    )


def load_track_data(path: Path) -> Tuple[bytes, Optional[dict]]:
    raw = path.read_bytes()
    if path.suffix.upper() == ".LZC" or raw[:4] == b"COMP":
        header = parse_lzc_header(raw)
        data = decompress_lzc_bytes(raw)
        return data, {
            "flags": f"0x{header.flags:08X}",
            "unpacked_size": header.unpacked_size,
            "packed_size": header.packed_size,
            "padding_size": header.padding_size,
        }
    return raw, None


def find_companion_texture_packs(
    track_path: Path,
    identity: TrackIdentity,
    search_root: Optional[Path] = None,
) -> Dict[str, Optional[Path]]:
    number = identity.track_number
    if number is None:
        return {"location": None, "track": None}

    wanted = {
        "location": f"TEX{number}LOCATION.BIN".upper(),
        "track": f"TEX{number}TRACK.BIN".upper(),
    }
    result: Dict[str, Optional[Path]] = {"location": None, "track": None}

    roots: List[Path] = [track_path.parent]
    if search_root and search_root.exists() and search_root.resolve() != track_path.parent.resolve():
        roots.append(search_root)

    # Check close siblings first; then perform one recursive workspace search.
    for role, filename in wanted.items():
        for child in track_path.parent.iterdir() if track_path.parent.exists() else []:
            if child.is_file() and child.name.upper() == filename:
                result[role] = child
                break

    if search_root and search_root.exists() and any(v is None for v in result.values()):
        name_map = {value: key for key, value in wanted.items()}
        for candidate in search_root.rglob("*.BIN"):
            role = name_map.get(candidate.name.upper())
            if role and result[role] is None:
                result[role] = candidate
                if all(result.values()):
                    break
    return result


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_csv(path: Path, rows: Sequence[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({key for row in rows for key in row.keys()}) if rows else []
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if fields:
            writer.writeheader()
            writer.writerows(rows)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def unique_output_folder(parent: Path, base_name: str) -> Path:
    candidate = parent / base_name
    if not candidate.exists():
        return candidate
    index = 2
    while True:
        candidate = parent / f"{base_name}_{index}"
        if not candidate.exists():
            return candidate
        index += 1


def _raw_chunk_bytes(data: bytes, chunk: Chunk) -> bytes:
    return data[chunk.offset:chunk.end_offset]


def _object_manifest(data: bytes, model_pack_chunks: Sequence[Chunk], raw_models_root: Optional[Path]) -> Tuple[List[dict], List[dict]]:
    pack_rows: List[dict] = []
    object_rows: List[dict] = []

    for pack_index, pack in enumerate(model_pack_chunks):
        children = list(iter_chunks(data, pack.payload_offset, pack.payload_size))
        source_path = ""
        if children and children[0].chunk_id == 0x00034001:
            source_path = read_c_string(data, children[0].payload_offset, children[0].payload_size)

        model_count = 0
        for model_index, child in enumerate(c for c in children if c.chunk_id == 0x80034002):
            subchunks = {c.chunk_id: c for c in iter_chunks(data, child.payload_offset, child.payload_size)}
            header = subchunks.get(0x00034003)
            if not header:
                continue
            q, remain = strip_1111_words(data, header.payload_offset, header.payload_size)
            if remain < 0x60:
                continue

            _ptr0, _ptr1, object_hash, track_id = struct.unpack_from("<IIII", data, q)
            name = read_c_string(data, q + 0x10, 0x20)
            raw_30 = struct.unpack_from("<I", data, q + 0x30)[0] if remain >= 0x34 else 0
            counts = struct.unpack_from("<4H", data, q + 0x34) if remain >= 0x3C else (0, 0, 0, 0)
            bbox_min = struct.unpack_from("<3f", data, q + 0x40) if remain >= 0x4C else (0.0, 0.0, 0.0)
            bbox_max = struct.unpack_from("<3f", data, q + 0x50) if remain >= 0x5C else (0.0, 0.0, 0.0)
            pivot = struct.unpack_from("<16f", data, q + 0x60) if remain >= 0xA0 else tuple()

            row = {
                "pack_index": pack_index,
                "model_index": model_count,
                "pack_source": source_path,
                "container_offset": child.offset,
                "container_size": child.total_size,
                "header_offset": header.offset,
                "object_hash": object_hash,
                "object_hash_hex": f"0x{object_hash:08X}",
                "track_id": track_id,
                "name": name,
                "chunk_34003_size": subchunks.get(0x00034003).payload_size if subchunks.get(0x00034003) else 0,
                "chunk_34006_size": subchunks.get(0x00034006).payload_size if subchunks.get(0x00034006) else 0,
                "chunk_34004_size": subchunks.get(0x00034004).payload_size if subchunks.get(0x00034004) else 0,
                "chunk_34005_size": subchunks.get(0x00034005).payload_size if subchunks.get(0x00034005) else 0,
                "bbox_min_x": bbox_min[0], "bbox_min_y": bbox_min[1], "bbox_min_z": bbox_min[2],
                "bbox_max_x": bbox_max[0], "bbox_max_y": bbox_max[1], "bbox_max_z": bbox_max[2],
                "header_raw_30": f"0x{raw_30:08X}",
                "count_0": counts[0], "count_1": counts[1], "count_2": counts[2], "count_3": counts[3],
            }
            if pivot:
                for i, value in enumerate(pivot):
                    row[f"pivot_{i // 4}{i % 4}"] = value

            if raw_models_root is not None:
                pack_dir = raw_models_root / f"Pack_{pack_index:02d}"
                pack_dir.mkdir(parents=True, exist_ok=True)
                model_file = pack_dir / (
                    f"{model_count:04d}_{safe_filename(name, 'unnamed')}_{object_hash:08X}_MODEL_80034002.bin"
                )
                model_file.write_bytes(_raw_chunk_bytes(data, child))
                row["raw_model_file"] = str(model_file.relative_to(raw_models_root.parent.parent))

            object_rows.append(row)
            model_count += 1

        pack_rows.append({
            "pack_index": pack_index,
            "offset": pack.offset,
            "payload_size": pack.payload_size,
            "total_size": pack.total_size,
            "source_path": source_path,
            "model_count": model_count,
        })

    return pack_rows, object_rows


def _scene_manifest(data: bytes, section_chunks: Sequence[Chunk]) -> Tuple[List[dict], List[dict], Dict[int, str]]:
    # Build model hash lookup first from all model headers.
    object_names: Dict[int, str] = {}
    for pack in (c for c in iter_chunks(data) if c.chunk_id == 0x80034000):
        for child in iter_chunks(data, pack.payload_offset, pack.payload_size):
            if child.chunk_id != 0x80034002:
                continue
            subchunks = {c.chunk_id: c for c in iter_chunks(data, child.payload_offset, child.payload_size)}
            header = subchunks.get(0x00034003)
            if not header:
                continue
            q, remain = strip_1111_words(data, header.payload_offset, header.payload_size)
            if remain >= 0x30:
                object_hash = struct.unpack_from("<I", data, q + 8)[0]
                object_names[object_hash] = read_c_string(data, q + 0x10, 0x20)

    sections: List[dict] = []
    instances: List[dict] = []
    for section in section_chunks:
        children = {c.chunk_id: c for c in iter_chunks(data, section.payload_offset, section.payload_size)}
        header = children.get(0x00034101)
        section_id = -1
        if header:
            q, remain = strip_1111_words(data, header.payload_offset, header.payload_size)
            if remain >= 12:
                section_id = struct.unpack_from("<I", data, q + 8)[0]

        info_chunk = children.get(0x00034102)
        instance_chunk = children.get(0x00034103)
        extra_chunk = children.get(0x00034104)
        infos: List[Tuple[int, Tuple[int, ...]]] = []
        if info_chunk:
            if info_chunk.payload_size % 0x28:
                raise ValueError(f"Section 0x{section.offset:X} has unexpected 0x34102 size.")
            for i in range(info_chunk.payload_size // 0x28):
                offset = info_chunk.payload_offset + i * 0x28
                values = struct.unpack_from("<10I", data, offset)
                infos.append((values[0], values))

        section_match_count = 0
        instance_count = 0
        if instance_chunk:
            if instance_chunk.payload_size % 0x30:
                raise ValueError(f"Section 0x{section.offset:X} has unexpected 0x34103 size.")
            instance_count = instance_chunk.payload_size // 0x30
            for index in range(instance_count):
                offset = instance_chunk.payload_offset + index * 0x30
                packed_bounds = struct.unpack_from("<6h", data, offset)
                info_index, flags = struct.unpack_from("<HH", data, offset + 12)
                x, y, z = struct.unpack_from("<3f", data, offset + 16)
                rotation = struct.unpack_from("<9h", data, offset + 28)
                trailing = struct.unpack_from("<H", data, offset + 46)[0]
                object_hash: Optional[int] = None
                object_name = ""
                if info_index < len(infos):
                    object_hash = infos[info_index][0]
                    object_name = object_names.get(object_hash, "")
                    if object_name:
                        section_match_count += 1

                row = {
                    "section_id": section_id,
                    "section_container_offset": section.offset,
                    "instance_index": index,
                    "info_index": info_index,
                    "flags": flags,
                    "object_hash": object_hash if object_hash is not None else "",
                    "object_hash_hex": f"0x{object_hash:08X}" if object_hash is not None else "",
                    "object_name": object_name,
                    "position_x": x, "position_y": y, "position_z": z,
                    "bbox_min_x": packed_bounds[0], "bbox_min_y": packed_bounds[1], "bbox_min_z": packed_bounds[2],
                    "bbox_max_x": packed_bounds[3], "bbox_max_y": packed_bounds[4], "bbox_max_z": packed_bounds[5],
                    "trailing_u16": trailing,
                }
                for rot_index, value in enumerate(rotation):
                    row[f"rotation_i16_{rot_index}"] = value
                    row[f"rotation_{rot_index}"] = value / 16384.0
                instances.append(row)

        sections.append({
            "section_id": section_id,
            "container_offset": section.offset,
            "payload_size": section.payload_size,
            "total_size": section.total_size,
            "object_info_count": len(infos),
            "instance_count": instance_count,
            "matched_instance_count": section_match_count,
            "chunk_34101_size": header.payload_size if header else 0,
            "chunk_34102_size": info_chunk.payload_size if info_chunk else 0,
            "chunk_34103_size": instance_chunk.payload_size if instance_chunk else 0,
            "chunk_34104_size": extra_chunk.payload_size if extra_chunk else 0,
        })

    return sections, instances, object_names


def _write_top_down_preview(path: Path, instances: Sequence[dict], width: int = 1400, height: int = 900) -> None:
    points = [
        (float(row["position_x"]), float(row["position_z"]), int(row["section_id"]))
        for row in instances
        if math.isfinite(float(row["position_x"])) and math.isfinite(float(row["position_z"]))
    ]
    if not points:
        return
    min_x = min(p[0] for p in points)
    max_x = max(p[0] for p in points)
    min_z = min(p[1] for p in points)
    max_z = max(p[1] for p in points)
    margin = 30
    scale_x = (width - 2 * margin) / max(1e-6, max_x - min_x)
    scale_z = (height - 2 * margin) / max(1e-6, max_z - min_z)
    scale = min(scale_x, scale_z)

    rgba = bytearray([12, 17, 24, 255] * (width * height))

    def set_pixel(px: int, py: int, color: Tuple[int, int, int, int]) -> None:
        if 0 <= px < width and 0 <= py < height:
            offset = (py * width + px) * 4
            rgba[offset:offset + 4] = bytes(color)

    for x, z, section_id in points:
        px = margin + int((x - min_x) * scale)
        py = height - margin - int((z - min_z) * scale)
        # Deterministic section color; this is only an orientation preview.
        color = (
            80 + (section_id * 53) % 160,
            80 + (section_id * 97) % 160,
            80 + (section_id * 29) % 160,
            255,
        )
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                set_pixel(px + dx, py + dy, color)

    path.parent.mkdir(parents=True, exist_ok=True)
    write_png_rgba(path, width, height, bytes(rgba))


def _extract_texture_pack(
    role: str,
    source_path: Path,
    output_dir: Path,
    options: ExtractionOptions,
    log: Callable[[str], None],
) -> dict:
    pack = HP2TexturePack.from_file(source_path)
    role_dir = output_dir / ("Location_Pack" if role == "location" else "Track_Pack")
    png_dir = role_dir / "PNG_Decoded"
    raw_image_dir = role_dir / "Raw_Images"
    raw_palette_dir = role_dir / "Raw_Palettes"
    rows: List[dict] = []
    png_count = 0

    for entry in pack.entries:
        linked_count = len(pack.linked_entries(entry))
        safe_name = safe_filename(entry.name, f"texture_{entry.index:04d}")
        base_name = f"{entry.index:04d}_{safe_name}_{entry.width}x{entry.height}"
        decodable = not entry.swizzled and entry.compression_type in (4, 32)
        row = {
            "index": entry.index,
            "name": entry.name,
            "name_hash": entry.name_hash,
            "name_hash_hex": f"0x{entry.name_hash:08X}",
            "width": entry.width,
            "height": entry.height,
            "compression_type": entry.compression_type,
            "format": entry.format_label,
            "swizzled": entry.swizzled,
            "currently_decodable": decodable,
            "currently_editable": entry.editable,
            "image_offset": entry.image_offset,
            "palette_offset": entry.palette_offset,
            "image_size": entry.image_size,
            "palette_size": entry.palette_size,
            "linked_record_count": linked_count,
        }

        if options.export_raw_textures:
            raw_image_dir.mkdir(parents=True, exist_ok=True)
            image_path = raw_image_dir / f"{base_name}.img.bin"
            image_path.write_bytes(bytes(pack.data[pack.image_slice(entry)]))
            row["raw_image_file"] = str(image_path.relative_to(output_dir))
            if entry.palette_offset >= 0 and entry.palette_size > 0:
                raw_palette_dir.mkdir(parents=True, exist_ok=True)
                palette_path = raw_palette_dir / f"{base_name}.pal.bin"
                palette_path.write_bytes(bytes(pack.data[pack.palette_slice(entry)]))
                row["raw_palette_file"] = str(palette_path.relative_to(output_dir))

        if options.export_png_textures and decodable:
            try:
                rgba = pack.decode_rgba(entry)
                png_dir.mkdir(parents=True, exist_ok=True)
                png_path = png_dir / f"{base_name}.png"
                write_png_rgba(png_path, entry.width, entry.height, rgba)
                row["png_file"] = str(png_path.relative_to(output_dir))
                png_count += 1
            except Exception as exc:
                row["decode_error"] = str(exc)
        rows.append(row)

    write_csv(role_dir / "textures.csv", rows)
    write_json(role_dir / "pack_info.json", {
        "role": role,
        "source_file": source_path.name,
        "source_size": source_path.stat().st_size,
        "source_sha256": sha256_file(source_path),
        "pack_name": pack.info_name,
        "original_source_path": pack.info_path,
        "record_count": len(pack.entries),
        "png_exported": png_count,
        "raw_images_exported": len(pack.entries) if options.export_raw_textures else 0,
        "swizzled_count": sum(1 for entry in pack.entries if entry.swizzled),
    })
    log(f"{role.title()} texture pack: {len(pack.entries):,} records, {png_count:,} PNGs exported.")
    return {
        "role": role,
        "file": source_path.name,
        "size": source_path.stat().st_size,
        "sha256": sha256_file(source_path),
        "pack_name": pack.info_name,
        "source_path": pack.info_path,
        "record_count": len(pack.entries),
        "png_exported": png_count,
        "swizzled_count": sum(1 for entry in pack.entries if entry.swizzled),
    }


def _texture_maps_from_exports(
    companions: Dict[str, Optional[Path]],
    textures_dir: Path,
) -> Tuple[Dict[int, str], Dict[int, Path]]:
    names: Dict[int, str] = {}
    pngs: Dict[int, Path] = {}
    for role in ("location", "track"):
        source = companions.get(role)
        if not source:
            continue
        pack = HP2TexturePack.from_file(source)
        role_dir = textures_dir / ("Location_Pack" if role == "location" else "Track_Pack")
        png_dir = role_dir / "PNG_Decoded"
        for entry in pack.entries:
            names[entry.name_hash] = entry.name
            expected = png_dir / (
                f"{entry.index:04d}_{safe_filename(entry.name, f'texture_{entry.index:04d}')}_"
                f"{entry.width}x{entry.height}.png"
            )
            if expected.exists():
                pngs[entry.name_hash] = expected
    return names, pngs


def extract_track_assets(
    track_path: Path,
    output_parent: Path,
    *,
    search_root: Optional[Path] = None,
    options: ExtractionOptions = ExtractionOptions(),
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[Path, dict]:
    log = log or (lambda _message: None)
    track_path = track_path.resolve()
    output_parent = output_parent.resolve()
    if not track_path.exists():
        raise FileNotFoundError(track_path)

    log(f"Reading track file: {track_path}")
    data, lzc_header = load_track_data(track_path)
    identity = detect_track_identity(data, track_path)
    output_dir = unique_output_folder(output_parent, identity.folder_name)
    output_dir.mkdir(parents=True, exist_ok=False)
    log(f"Detected track: {identity.embedded_name or identity.friendly_name}")
    log(f"Creating usable track extraction: {output_dir}")

    source_dir = output_dir / "00_Source_Files"
    overview_dir = output_dir / "01_Overview"
    models_dir = output_dir / "02_Models"
    model_obj_dir = models_dir / "OBJ_Decoded"
    scene_dir = output_dir / "03_Track_Scene"
    section_obj_dir = scene_dir / "OBJ_Sections"
    splines_dir = output_dir / "04_Splines"
    textures_dir = output_dir / "04_Textures"
    manifests_dir = output_dir / "05_Manifests"
    developer_dir = output_dir / "06_Reverse_Engineering_Raw"
    for directory in (source_dir, overview_dir, models_dir, scene_dir, splines_dir, textures_dir, manifests_dir):
        directory.mkdir(parents=True, exist_ok=True)

    shutil.copy2(track_path, source_dir / track_path.name)
    bun_name = f"TRACKB{identity.track_number}.BUN" if identity.track_number is not None else f"{track_path.stem}.BUN"
    bun_path = source_dir / bun_name
    bun_path.write_bytes(data)

    companions = find_companion_texture_packs(track_path, identity, search_root)
    for companion in companions.values():
        if companion:
            shutil.copy2(companion, source_dir / companion.name)

    root_chunks = list(iter_chunks(data))
    model_pack_chunks = [chunk for chunk in root_chunks if chunk.chunk_id == 0x80034000]
    section_chunks = [chunk for chunk in root_chunks if chunk.chunk_id == 0x80034100]

    spline_summary: Optional[dict] = None
    spline_error: Optional[str] = None
    if options.export_splines:
        try:
            log("Extracting main route spline and 3D road-corridor guides...")
            spline_summary = export_track_splines(data, splines_dir)
            log(
                f"Spline export: {spline_summary['main_route_point_count']:,} route points, "
                f"{spline_summary['road_quad_accepted_count']:,} accepted road quads."
            )
        except (ValueError, struct.error) as exc:
            spline_error = str(exc)
            log(f"Spline export unavailable for this track: {exc}")

    raw_model_root = None
    if options.export_raw_models:
        raw_model_root = developer_dir / "Raw_Named_Model_Containers"
    pack_rows, model_rows = _object_manifest(data, model_pack_chunks, raw_model_root)
    section_rows, instance_rows, object_names = _scene_manifest(data, section_chunks)

    if options.export_root_chunks:
        raw_root_dir = developer_dir / "Root_Chunks"
        raw_root_dir.mkdir(parents=True, exist_ok=True)
        for index, chunk in enumerate(root_chunks):
            path = raw_root_dir / f"{index:04d}_0x{chunk.chunk_id:08X}_off_{chunk.offset:08X}_size_{chunk.total_size:08X}.bin"
            path.write_bytes(_raw_chunk_bytes(data, chunk))

    if options.export_raw_models:
        raw_pack_dir = developer_dir / "Raw_Model_Packs"
        raw_pack_dir.mkdir(parents=True, exist_ok=True)
        for index, chunk in enumerate(model_pack_chunks):
            source_path = pack_rows[index].get("source_path", "") if index < len(pack_rows) else ""
            source_leaf = safe_filename(Path(str(source_path).replace("\\", "/")).name, f"pack_{index:02d}")
            path = raw_pack_dir / f"Pack_{index:02d}_{source_leaf}_80034000.bin"
            path.write_bytes(_raw_chunk_bytes(data, chunk))
            if index < len(pack_rows):
                pack_rows[index]["raw_pack_file"] = str(path.relative_to(output_dir))

        raw_section_dir = developer_dir / "Raw_Scenery_Sections"
        raw_section_dir.mkdir(parents=True, exist_ok=True)
        for index, chunk in enumerate(section_chunks):
            section_id = section_rows[index].get("section_id", -1) if index < len(section_rows) else -1
            path = raw_section_dir / f"{index:03d}_Section_{section_id}_80034100.bin"
            path.write_bytes(_raw_chunk_bytes(data, chunk))
            if index < len(section_rows):
                section_rows[index]["raw_section_file"] = str(path.relative_to(output_dir))

    root_rows = [{
        "index": index,
        "offset": chunk.offset,
        "chunk_id": f"0x{chunk.chunk_id:08X}",
        "payload_size": chunk.payload_size,
        "total_size": chunk.total_size,
    } for index, chunk in enumerate(root_chunks)]

    texture_summaries: List[dict] = []
    for role in ("location", "track"):
        companion = companions.get(role)
        if companion:
            texture_summaries.append(_extract_texture_pack(role, companion, textures_dir, options, log))
        else:
            log(f"Companion {role} texture pack was not found.")
    texture_names, texture_pngs = _texture_maps_from_exports(companions, textures_dir)

    # Import locally to avoid a module cycle: hp2_mesh reuses the chunk helpers
    # above, while the extractor owns the complete folder workflow.
    from hp2_mesh import (
        export_model_library_obj,
        export_section_scene_objs,
        parse_track_model_library,
        write_material_library,
        write_scene_obj,
    )

    log("Decoding PS2 VIF model packets into vertices, UVs, colours and triangle strips...")
    library = parse_track_model_library(
        data,
        texture_names=texture_names,
        texture_pngs=texture_pngs,
        strict=False,
    )
    decoded_by_hash = {model.object_hash: model for model in library.models}
    for row in model_rows:
        model = decoded_by_hash.get(int(row["object_hash"]))
        if model:
            row["decoded_vertices"] = model.vertex_count
            row["decoded_triangles"] = model.triangle_count
            row["decoded_draw_packets"] = len(model.packets)
            row["decoded_material_slots"] = len(model.materials)
            row["obj_status"] = "decoded"
        else:
            row["obj_status"] = "decode failed"

    shared_mtl = model_obj_dir / "HP2_Track_Materials.mtl"
    model_export_rows: List[dict] = []
    if options.export_obj_models:
        log(f"Exporting {len(library.models):,} named models as OBJ...")
        model_export_rows = export_model_library_obj(library, model_obj_dir, mtl_path=shared_mtl)
        export_by_hash = {int(row["object_hash"]): row for row in model_export_rows}
        for row in model_rows:
            exported = export_by_hash.get(int(row["object_hash"]))
            if exported:
                row["obj_file"] = exported["obj_file"]
    else:
        # Scene OBJ files still require one material library.
        write_material_library(library.models, shared_mtl)

    scene_stem = safe_filename(
        f"Track{identity.track_number:02d}_{identity.friendly_name}"
        if identity.track_number is not None else identity.friendly_name
    )
    section_export_rows: List[dict] = []
    if options.export_section_objs:
        log(f"Exporting {len(section_rows):,} streaming sections as OBJ scenes...")
        section_export_rows = export_section_scene_objs(
            library,
            instance_rows,
            section_obj_dir,
            shared_mtl,
            scene_stem=scene_stem,
        )

    complete_scene_result: Optional[dict] = None
    if options.export_complete_obj:
        complete_obj = scene_dir / f"{scene_stem}_COMPLETE.obj"
        log(f"Exporting complete flattened track OBJ: {complete_obj.name}")
        complete_scene_result = write_scene_obj(
            library,
            instance_rows,
            complete_obj,
            shared_mtl,
            scene_name=f"{identity.friendly_name} Complete Track",
        )
        complete_scene_result["obj_file"] = str(complete_obj.relative_to(output_dir))

    write_csv(overview_dir / "root_chunks.csv", root_rows)
    write_csv(models_dir / "model_packs.csv", pack_rows)
    write_csv(models_dir / "named_models.csv", model_rows)
    write_json(models_dir / "named_models.json", model_rows)
    write_csv(scene_dir / "scenery_sections.csv", section_rows)
    write_csv(scene_dir / "scenery_instances.csv", instance_rows)
    write_json(scene_dir / "scenery_sections.json", section_rows)
    _write_top_down_preview(scene_dir / "top_down_placement_preview.png", instance_rows)
    if model_export_rows:
        write_csv(manifests_dir / "obj_model_exports.csv", model_export_rows)
    if section_export_rows:
        write_csv(manifests_dir / "obj_section_exports.csv", section_export_rows)
    write_json(manifests_dir / "mesh_decode_warnings.json", [asdict(w) for w in library.warnings])

    source_hashes = []
    for source_file in sorted(source_dir.iterdir()):
        if source_file.is_file():
            source_hashes.append(f"{sha256_file(source_file)}  {source_file.name}")
    (source_dir / "SHA256SUMS.txt").write_text("\n".join(source_hashes) + "\n", encoding="utf-8")

    matched_instances = sum(1 for row in instance_rows if row.get("object_name"))
    decoded_vertices = sum(model.vertex_count for model in library.models)
    decoded_triangles = sum(model.triangle_count for model in library.models)
    used_texture_hashes = {
        material.texture_hash
        for model in library.models
        for material in model.materials
        if material.texture_hash
    }
    summary = {
        "extractor_version": "0.12.6",
        "identity": asdict(identity),
        "source": {
            "input_file": str(track_path),
            "input_size": track_path.stat().st_size,
            "input_sha256": sha256_file(track_path),
            "decompressed_bun_size": len(data),
            "decompressed_bun_sha256": sha256_bytes(data),
            "lzc_header": lzc_header,
        },
        "companions": {role: str(path) if path else None for role, path in companions.items()},
        "inventory": {
            "top_level_chunks": len(root_chunks),
            "model_packs": len(pack_rows),
            "named_models": len(model_rows),
            "decoded_obj_models": len(library.models),
            "mesh_decode_warnings": len(library.warnings),
            "unique_model_hashes": len(object_names),
            "decoded_library_vertices": decoded_vertices,
            "decoded_library_triangles": decoded_triangles,
            "scenery_sections": len(section_rows),
            "scenery_instances": len(instance_rows),
            "instances_with_named_model": matched_instances,
            "used_texture_hashes": len(used_texture_hashes),
            "used_textures_with_decoded_png": len(used_texture_hashes.intersection(texture_pngs)),
            "texture_packs": texture_summaries,
            "spline_export": spline_summary,
            "spline_export_error": spline_error,
        },
        "obj_exports": {
            "individual_models": len(model_export_rows),
            "section_scenes": len(section_export_rows),
            "complete_scene": complete_scene_result,
            "material_library": str(shared_mtl.relative_to(output_dir)) if shared_mtl.exists() else None,
            "coordinate_system": "right-handed Z-up; original game units preserved",
        },
        "options": asdict(options),
        "limitations": [
            "OBJ export contains geometry, UVs, material assignments and vertex colours, but no explicit source normals; 3D software should recalculate normals on import.",
            "Only currently verified linear 4-bit and 32-bit textures are decoded to PNG; materials without PNGs still retain texture names and hashes.",
            "The complete OBJ flattens repeated instances, so the file is larger than an instanced GLB would be.",
            "The native main-route spline is 2D; its 3D projection estimates height from the nearest accepted road quad.",
            "This is a read-only extractor and does not import or replace tracks.",
        ],
    }
    if options.create_zip_archive:
        summary["shareable_zip"] = str(output_dir.with_suffix(".zip"))
    write_json(overview_dir / "track_summary.json", summary)

    complete_line = (
        f"- `03_Track_Scene/{scene_stem}_COMPLETE.obj` — the complete flattened track scene, ready to import.\n"
        if complete_scene_result else ""
    )
    readme = f"""# {identity.friendly_name} — NFS Hot Pursuit 2 PS2 Track Export

Source track: `{track_path.name}`  
Embedded name: `{identity.embedded_name or 'not found'}`  
Environment/location label: `{identity.location_name or 'not found'}`  
Track number: `{identity.track_number if identity.track_number is not None else 'unknown'}`

## Start here

These are real Wavefront OBJ files, not renamed game binary chunks. OBJ is directly importable by Blender, 3ds Max, Maya, Unity, Unreal and most general 3D tools.

{complete_line}- `03_Track_Scene/OBJ_Sections` — one smaller scene OBJ per streaming section.
- `04_Splines/Main_Route_Spline_Visible_Ribbon.obj` — small, easy-to-follow route guide.
- `04_Splines/Road_Corridor_Guide.obj` — filtered 3D road surface reference.
- `02_Models/OBJ_Decoded` — {len(library.models):,} reusable named model OBJ files and one shared MTL material library.
- `04_Splines` — lightweight main-route spline and 3D road-corridor guides in OBJ/CSV/JSON/SVG.
- `04_Textures` — decoded PNG textures and complete texture indexes.

When importing into Blender, keep the original coordinates. HP2 track data is already Z-up. Enable image search if Blender asks for missing texture locations, or point it at this extraction's `04_Textures` folder.

## Folder guide

- `00_Source_Files` — original LZC/BUN and companion texture packs, plus SHA-256 hashes.
- `01_Overview` — summary and top-level chunk inventory.
- `02_Models` — model indexes and individually decoded OBJ files.
- `03_Track_Scene` — complete/per-section OBJ scenes, placements and top-down preview.
- `04_Textures` — texture manifests and every currently decoded PNG.
- `05_Manifests` — OBJ export indexes and any mesh decoder warnings.
- `06_Reverse_Engineering_Raw` — optional raw game chunks only when developer options were selected.

## Decode result

- Named models found: {len(model_rows):,}
- Models decoded to OBJ: {len(library.models):,}
- Model-library vertices: {decoded_vertices:,}
- Model-library triangles: {decoded_triangles:,}
- Scene placements: {len(instance_rows):,}
- Mesh decode warnings: {len(library.warnings):,}

## Known limitations

The OBJ files do not contain explicit source normals because the VIF packets decoded so far expose positions, UVs, colours and strips but not a verified normal stream. Blender and other tools can recalculate normals. Materials whose PS2 texture layout is not decoded yet appear without a linked PNG, but their original texture names and hashes are retained in the manifests and MTL names.
"""
    (output_dir / "README.md").write_text(readme, encoding="utf-8")

    archive_path: Optional[Path] = None
    if options.create_zip_archive:
        archive_base = output_dir.parent / output_dir.name
        archive_path = Path(shutil.make_archive(
            str(archive_base),
            "zip",
            root_dir=output_dir.parent,
            base_dir=output_dir.name,
        ))
        log(f"Created shareable ZIP: {archive_path}")

    log(
        f"Extraction complete: {len(library.models):,} real OBJ models, "
        f"{len(instance_rows):,} placements, "
        f"{sum(item['png_exported'] for item in texture_summaries):,} PNG textures, "
        f"{(spline_summary or {}).get('main_route_point_count', 0):,} route-spline points."
    )
    return output_dir, summary


if ttk is not None:
    class TrackExtractorFrame(ttk.Frame):
        def __init__(
            self,
            master,
            *,
            log: Callable[[str], None],
            get_active_extracted_root: Callable[[], Optional[Path]],
            run_background: Optional[Callable[[str, Callable[[], None]], None]] = None,
        ):
            super().__init__(master)
            self.log = log
            self.get_active_extracted_root = get_active_extracted_root
            self.run_background = run_background
            self.track_path: Optional[Path] = None
            self.track_data: Optional[bytes] = None
            self.identity: Optional[TrackIdentity] = None
            self.companions: Dict[str, Optional[Path]] = {"location": None, "track": None}
            self.output_parent_var = tk.StringVar(value=str(Path.home() / "Documents"))
            self.png_var = tk.BooleanVar(value=True)
            self.obj_models_var = tk.BooleanVar(value=True)
            self.section_objs_var = tk.BooleanVar(value=True)
            self.complete_obj_var = tk.BooleanVar(value=True)
            self.splines_var = tk.BooleanVar(value=True)
            self.raw_textures_var = tk.BooleanVar(value=False)
            self.raw_models_var = tk.BooleanVar(value=False)
            self.root_chunks_var = tk.BooleanVar(value=False)
            self.zip_var = tk.BooleanVar(value=True)
            self.identity_var = tk.StringVar(value="Open a TRACKB##.LZC or TRACKB##.BUN file.")
            self.source_var = tk.StringVar(value="No track opened")
            self.location_pack_var = tk.StringVar(value="Not searched")
            self.track_pack_var = tk.StringVar(value="Not searched")
            self.inventory_var = tk.StringVar(value="")
            self._build_ui()

        def _build_ui(self) -> None:
            self.columnconfigure(0, weight=1)
            self.rowconfigure(3, weight=1)

            source = ttk.LabelFrame(self, text="Track source")
            source.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
            source.columnconfigure(1, weight=1)
            ttk.Button(source, text="Open TRACKB LZC / BUN", command=self.open_dialog).grid(row=0, column=0, padx=6, pady=6)
            ttk.Label(source, textvariable=self.source_var, anchor="w").grid(row=0, column=1, sticky="ew", padx=6)

            identity = ttk.LabelFrame(self, text="Detected identity")
            identity.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
            identity.columnconfigure(1, weight=1)
            ttk.Label(identity, text="Track").grid(row=0, column=0, sticky="nw", padx=6, pady=3)
            ttk.Label(identity, textvariable=self.identity_var, font=("TkDefaultFont", 10, "bold"), anchor="w").grid(row=0, column=1, sticky="ew", padx=6, pady=3)
            ttk.Label(identity, text="Location textures").grid(row=1, column=0, sticky="w", padx=6, pady=3)
            ttk.Label(identity, textvariable=self.location_pack_var, anchor="w").grid(row=1, column=1, sticky="ew", padx=6, pady=3)
            ttk.Label(identity, text="Track textures").grid(row=2, column=0, sticky="w", padx=6, pady=3)
            ttk.Label(identity, textvariable=self.track_pack_var, anchor="w").grid(row=2, column=1, sticky="ew", padx=6, pady=3)
            ttk.Label(identity, textvariable=self.inventory_var, anchor="w").grid(row=3, column=0, columnspan=2, sticky="ew", padx=6, pady=(4, 6))

            options = ttk.LabelFrame(self, text="3D and texture export options")
            options.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
            options.columnconfigure(0, weight=1)
            options.columnconfigure(1, weight=1)
            options.columnconfigure(2, weight=1, minsize=340)

            useful = ttk.LabelFrame(options, text="Ready for 3D software")
            useful.grid(row=0, column=0, sticky="nsew", padx=6, pady=5)
            ttk.Checkbutton(useful, text="Route splines / road guides (small OBJ/CSV)", variable=self.splines_var).grid(row=0, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(useful, text="Individual named models (OBJ)", variable=self.obj_models_var).grid(row=1, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(useful, text="Streaming sections (OBJ)", variable=self.section_objs_var).grid(row=2, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(useful, text="Complete flattened track (OBJ)", variable=self.complete_obj_var).grid(row=3, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(useful, text="Decoded textures (PNG)", variable=self.png_var).grid(row=4, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(useful, text="ZIP the finished handoff", variable=self.zip_var).grid(row=5, column=0, sticky="w", padx=6, pady=2)

            developer = ttk.LabelFrame(options, text="Optional developer/raw data")
            developer.grid(row=0, column=1, sticky="nsew", padx=6, pady=5)
            ttk.Checkbutton(developer, text="Raw texture image/palette bytes", variable=self.raw_textures_var).grid(row=0, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(developer, text="Raw model packs and containers", variable=self.raw_models_var).grid(row=1, column=0, sticky="w", padx=6, pady=2)
            ttk.Checkbutton(developer, text="Every top-level track chunk", variable=self.root_chunks_var).grid(row=2, column=0, sticky="w", padx=6, pady=2)
            ttk.Label(developer, text="These .bin files are for reverse engineering,\nnot normal 3D editing.", justify="left").grid(row=3, column=0, sticky="w", padx=6, pady=(5, 2))

            output_row = ttk.Frame(options)
            output_row.grid(row=0, column=2, sticky="nsew", padx=10, pady=6)
            output_row.columnconfigure(0, weight=1)
            ttk.Label(output_row, text="Output parent folder").grid(row=0, column=0, sticky="w")
            ttk.Entry(output_row, textvariable=self.output_parent_var).grid(row=1, column=0, sticky="ew", pady=(4, 2))
            ttk.Button(output_row, text="Browse...", width=12, command=self.choose_output_parent).grid(row=2, column=0, sticky="e", pady=(2, 7))
            self.extract_button = ttk.Button(output_row, text="Export Usable Track Assets", command=self.extract)
            self.extract_button.grid(row=3, column=0, sticky="ew", pady=(2, 2), ipady=4)

            explanation = tk.Text(self, wrap="word", height=12, font=("TkDefaultFont", 9))
            explanation.grid(row=3, column=0, sticky="nsew", padx=8, pady=(4, 8))
            explanation.insert("1.0", (
                "This is a read-only 3D exporter. It decodes the PS2 VIF model packets and creates real Wavefront OBJ/MTL "
                "files—not renamed game .bin chunks. The complete OBJ can be imported directly into Blender, while the "
                "section OBJ files are easier to work with on slower computers.\n\n"
                "The export also includes a lightweight Splines folder with the main route, road corridor, CSV/JSON coordinates, "
                "individual reusable objects, scene placement data, decoded PNG textures, "
                "model/material hashes, and an automatic README for the person receiving the folder.\n\n"
                "Normals are not yet recovered from a verified source stream, so Blender should recalculate normals on import. "
                "Some PS2-swizzled textures remain unlinked, but the geometry and UVs still export correctly."
            ))
            explanation.configure(state="disabled")

        def open_dialog(self) -> None:
            path = filedialog.askopenfilename(
                title="Open HP2 PS2 track bundle",
                filetypes=[
                    ("HP2 track LZC", "TRACKB*.LZC"),
                    ("HP2 track BUN", "TRACKB*.BUN"),
                    ("All files", "*.*"),
                ],
            )
            if path:
                self.open_path(Path(path))

        def open_path(self, path: Path) -> None:
            data, _header = load_track_data(path)
            identity = detect_track_identity(data, path)
            root = self.get_active_extracted_root()
            companions = find_companion_texture_packs(path, identity, root)
            root_chunks = list(iter_chunks(data))
            model_count = 0
            section_count = 0
            spline_point_count = 0
            road_quad_count = 0
            for chunk in root_chunks:
                if chunk.chunk_id == 0x80034000:
                    model_count += sum(1 for child in iter_chunks(data, chunk.payload_offset, chunk.payload_size) if child.chunk_id == 0x80034002)
                elif chunk.chunk_id == 0x80034100:
                    section_count += 1

            try:
                spline_result = parse_track_spline_data(data)
                spline_point_count = len(spline_result.points)
                road_quad_count = len(spline_result.valid_road_quads)
            except (ValueError, struct.error):
                pass

            self.track_path = path
            self.track_data = data
            self.identity = identity
            self.companions = companions
            self.source_var.set(str(path))
            number = f"Track {identity.track_number}" if identity.track_number is not None else "Track number unknown"
            details = f"{number} — {identity.friendly_name}"
            if identity.location_name:
                details += f"  |  Environment: {identity.location_name}"
            self.identity_var.set(details)
            self.location_pack_var.set(str(companions["location"]) if companions["location"] else "Not found (OBJ geometry still exports; textures may be missing)")
            self.track_pack_var.set(str(companions["track"]) if companions["track"] else "Not found (OBJ geometry still exports; textures may be missing)")
            self.inventory_var.set(
                f"Quick inventory: {len(root_chunks):,} top-level chunks, {model_count:,} named model containers, "
                f"{section_count:,} scenery sections, {spline_point_count:,} route points, "
                f"{road_quad_count:,} usable road quads."
            )
            self.log(f"Track extractor opened: {identity.embedded_name or identity.friendly_name} ({path})")

        def choose_output_parent(self) -> None:
            value = filedialog.askdirectory(title="Choose parent folder for extracted track")
            if value:
                self.output_parent_var.set(value)

        def extract(self) -> None:
            if not self.track_path:
                messagebox.showwarning("No track", "Open a TRACKB##.LZC or TRACKB##.BUN first.")
                return
            output_parent = Path(self.output_parent_var.get()).expanduser()
            options = ExtractionOptions(
                export_png_textures=self.png_var.get(),
                export_raw_textures=self.raw_textures_var.get(),
                export_obj_models=self.obj_models_var.get(),
                export_section_objs=self.section_objs_var.get(),
                export_complete_obj=self.complete_obj_var.get(),
                export_splines=self.splines_var.get(),
                export_raw_models=self.raw_models_var.get(),
                export_root_chunks=self.root_chunks_var.get(),
                create_zip_archive=self.zip_var.get(),
            )

            def task() -> None:
                output_parent.mkdir(parents=True, exist_ok=True)
                output_dir, _summary = extract_track_assets(
                    self.track_path,
                    output_parent,
                    search_root=self.get_active_extracted_root(),
                    options=options,
                    log=self.log,
                )
                if self.winfo_exists():
                    zip_path = output_dir.with_suffix(".zip") if options.create_zip_archive else None
                    detail = f"Created folder:\n{output_dir}"
                    if zip_path and zip_path.exists():
                        detail += f"\n\nCreated shareable ZIP:\n{zip_path}"
                    else:
                        detail += "\n\nThe folder is ready to pass to another modder."
                    self.after(0, lambda: messagebox.showinfo(
                        "Track extraction complete",
                        detail,
                    ))

            if self.run_background:
                self.run_background("Track extraction", task)
            else:
                task()
else:  # pragma: no cover
    TrackExtractorFrame = object
