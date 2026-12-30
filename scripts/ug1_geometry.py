#!/usr/bin/env python3
"""Research parser and comparison helpers for NFS Underground 1 PC cars.

This is intentionally an inspector, not an HP2 compiler.  It recognizes the
UG1 PC chunk layout sufficiently to inventory a community car package and
compare it with a selected HP2 PS2 target.  The results define the conversion
work that remains instead of pretending the two GEOMETRY.BIN files are directly
interchangeable.
"""
from __future__ import annotations

import json
import shutil
import struct
import tempfile
import zipfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable, Optional

UG1_GEOMETRY_MAGIC = 0x80134000
UG1_METADATA_CHUNK = 0x80134001
UG1_MESH_CHUNK = 0x80134010
UG1_MESH_META_CHUNK = 0x00134011
UG1_GEOMETRY_CHUNK = 0x80134100
UG1_GEOMETRY_META_CHUNK = 0x00134900
UG1_VERTEX_CHUNK = 0x00134B01
UG1_MATERIAL_CHUNK = 0x00134B02
UG1_FACE_CHUNK = 0x00134B03
UG1_TEXTURE_MAGIC = 0xB3300000
HP2_TEXTURE_MAGIC = 0xB0300001
U1CAR_MAGIC = b"CFG1"
U1CAR_HEADER_SIZE = 40


@dataclass(frozen=True)
class Chunk:
    offset: int
    chunk_id: int
    payload_size: int
    payload_offset: int
    end_offset: int


@dataclass(frozen=True)
class UG1MeshSummary:
    name: str
    source_offset: int
    chunk_size: int
    vertex_count: int
    face_count: int
    material_count: int
    vertex_prefix_size: Optional[int]
    face_prefix_size: Optional[int]


@dataclass(frozen=True)
class UG1GeometrySummary:
    path: str
    file_size: int
    declared_size: int
    mesh_count: int
    total_vertices: int
    total_faces: int
    meshes: tuple[UG1MeshSummary, ...]
    metadata_chunks: int
    padding_chunks: int


@dataclass(frozen=True)
class U1CarSummary:
    path: str
    file_size: int
    magic: str
    format_version: Optional[int]
    producer: Optional[str]
    payload_offset: int
    payload_size: int
    payload_decoded: bool
    status: str
    wheels: tuple = ()
    performance: Optional[dict] = None


@dataclass(frozen=True)
class UG1TextureSummary:
    path: str
    file_size: int
    magic: int
    declared_size: int
    chunk_count: int
    chunk_ids: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class UG1PackageSummary:
    source: str
    geometry: UG1GeometrySummary
    textures_path: Optional[str]
    textures_size: Optional[int]
    textures_magic: Optional[int]
    vinyls_path: Optional[str]
    vinyls_size: Optional[int]
    config: Optional[U1CarSummary]
    package_files: tuple[str, ...]


def iter_chunks(data: bytes, start: int, end: int) -> Iterable[Chunk]:
    pos = start
    while pos + 8 <= end:
        chunk_id, payload_size = struct.unpack_from("<II", data, pos)
        next_pos = pos + 8 + payload_size
        if next_pos > end:
            raise ValueError(
                f"UG1 chunk 0x{chunk_id:08X} at 0x{pos:X} overruns 0x{end:X}."
            )
        yield Chunk(pos, chunk_id, payload_size, pos + 8, next_pos)
        pos = next_pos
    if pos != end:
        raise ValueError(f"UG1 chunk range ended at 0x{pos:X}; expected 0x{end:X}.")


def _cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def parse_ug1_geometry(path: Path) -> UG1GeometrySummary:
    data = path.read_bytes()
    if len(data) < 16:
        raise ValueError("UG1 GEOMETRY.BIN is too small.")
    magic, declared_size = struct.unpack_from("<II", data, 0)
    if magic != UG1_GEOMETRY_MAGIC:
        raise ValueError(
            f"Unsupported geometry magic 0x{magic:08X}; expected UG1 PC 0x{UG1_GEOMETRY_MAGIC:08X}."
        )
    # CarToolkit files normally declare the complete bytes after the 8-byte
    # identifier/size fields; tolerate either common convention while still
    # requiring the chunk stream to fit the file.
    stream_end = len(data)
    meshes: list[UG1MeshSummary] = []
    metadata_chunks = 0
    padding_chunks = 0
    for chunk in iter_chunks(data, 16, stream_end):
        if chunk.chunk_id == UG1_METADATA_CHUNK:
            metadata_chunks += 1
            continue
        if chunk.chunk_id == 0:
            padding_chunks += 1
            continue
        if chunk.chunk_id != UG1_MESH_CHUNK:
            continue
        children = list(iter_chunks(data, chunk.payload_offset, chunk.end_offset))
        name = ""
        geom: Optional[Chunk] = None
        for child in children:
            if child.chunk_id == UG1_MESH_META_CHUNK:
                tail = data[max(child.payload_offset, child.end_offset - 28):child.end_offset]
                name = _cstr(tail)
            elif child.chunk_id == UG1_GEOMETRY_CHUNK:
                geom = child
        vertex_count = face_count = material_count = 0
        vertex_prefix: Optional[int] = None
        face_prefix: Optional[int] = None
        if geom is not None:
            for part in iter_chunks(data, geom.payload_offset, geom.end_offset):
                if part.chunk_id == UG1_GEOMETRY_META_CHUNK and part.payload_size >= 0x38:
                    material_count = struct.unpack_from("<I", data, part.payload_offset + 0x10)[0]
                    face_count = struct.unpack_from("<I", data, part.payload_offset + 0x24)[0]
                    vertex_count = struct.unpack_from("<I", data, part.payload_offset + 0x34)[0]
                elif part.chunk_id == UG1_VERTEX_CHUNK and vertex_count:
                    candidate = part.payload_size - vertex_count * 36
                    vertex_prefix = candidate if candidate >= 0 else None
                elif part.chunk_id == UG1_FACE_CHUNK and face_count:
                    candidate = part.payload_size - face_count * 6
                    face_prefix = candidate if candidate >= 0 else None
        meshes.append(UG1MeshSummary(
            name=name or f"mesh_0x{chunk.offset:X}",
            source_offset=chunk.offset,
            chunk_size=chunk.payload_size + 8,
            vertex_count=vertex_count,
            face_count=face_count,
            material_count=material_count,
            vertex_prefix_size=vertex_prefix,
            face_prefix_size=face_prefix,
        ))
    return UG1GeometrySummary(
        path=str(path),
        file_size=len(data),
        declared_size=declared_size,
        mesh_count=len(meshes),
        total_vertices=sum(item.vertex_count for item in meshes),
        total_faces=sum(item.face_count for item in meshes),
        meshes=tuple(meshes),
        metadata_chunks=metadata_chunks,
        padding_chunks=padding_chunks,
    )



def parse_ug1_textures(path: Path) -> UG1TextureSummary:
    """Validate the outer UG1 PC TexturePack and inventory top-level chunks."""
    data = Path(path).read_bytes()
    if len(data) < 16:
        raise ValueError("UG1 TEXTURES.BIN is too small.")
    magic, declared_size = struct.unpack_from("<II", data, 0)
    if magic != UG1_TEXTURE_MAGIC:
        raise ValueError(
            f"Unsupported texture magic 0x{magic:08X}; expected UG1 PC 0x{UG1_TEXTURE_MAGIC:08X}."
        )
    chunks = list(iter_chunks(data, 8, len(data)))
    if not chunks:
        raise ValueError("UG1 TEXTURES.BIN contains no top-level chunks.")
    return UG1TextureSummary(
        path=str(path),
        file_size=len(data),
        magic=magic,
        declared_size=declared_size,
        chunk_count=len(chunks),
        chunk_ids=tuple(f"0x{chunk.chunk_id:08X}" for chunk in chunks),
        status=(
            "Recognized UG1 PC TexturePack. Outer chunks are structurally valid; "
            "pixel/palette conversion to the shared HP2 PS2 texture pack remains experimental."
        ),
    )


def parse_u1car(path: Path, display_path: Optional[str] = None) -> U1CarSummary:
    """Inspect CFG1, retaining header information on unsupported variants."""
    from u1bridge import config
    with path.open("rb") as f:
        data = f.read(config.MAX_FILE+1)
    if len(data) < 8 or data[:4] != U1CAR_MAGIC:
        raise ValueError(f"Unsupported .u1car header in {path.name}; expected CFG1.")
    version = struct.unpack_from("<I", data, 4)[0]
    producer = _cstr(data[8:40]) or None
    payload_offset = min(U1CAR_HEADER_SIZE, len(data))
    wheels, performance = (), None
    try:
        cfg = config.decode(data)
        wheels = tuple(asdict(w) for w in cfg.wheels)
        status = f"{cfg.car} • {cfg.wheelbase:.3f} m wheelbase • four U1 wheel records"
        cfg.powertrain()
        performance = cfg.specs()
    except ValueError as exc:
        status = str(exc)
    size = path.stat().st_size
    return U1CarSummary(display_path or path.name, size, "CFG1", version, producer,
                        payload_offset, size-payload_offset, bool(wheels), status, wheels, performance)


def _find_case_insensitive(root: Path, name: str) -> Optional[Path]:
    upper = name.upper()
    return next((p for p in root.rglob("*") if p.is_file() and p.name.upper() == upper), None)


def _extract_package(source: Path, destination: Path) -> Path:
    if source.is_dir():
        return source
    suffix = source.suffix.lower()
    from mod_archive import read_mod, seven_zip, MiB
    if suffix == ".rar" or (suffix == ".7z" and seven_zip()):
        # The legacy inspector expects files. Materialize only its inputs,
        # using fixed filenames inside its private temporary directory.
        limits = {"geometry.bin": 64*MiB, "textures.bin": 64*MiB,
                  "vinyls.bin": 64*MiB, ".u1car": 16384}
        data = read_mod(source, limits)
        for member, value in data.items():
            label = "car.u1car" if member.suffix == ".u1car" else member.name.upper()
            target = destination / label
            if target.exists():
                raise ValueError("Choose a single-car archive for comparison.")
            target.write_bytes(value)
        return destination
    if suffix == ".zip":
        with zipfile.ZipFile(source) as archive:
            archive.extractall(destination)
        return destination
    if suffix == ".7z":
        try:
            import py7zr  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Opening .7z UG1 packages requires py7zr. Install the project requirements or extract the package first."
            ) from exc
        with py7zr.SevenZipFile(source, mode="r") as archive:
            archive.extractall(path=destination)
        return destination
    if source.name.upper() == "GEOMETRY.BIN":
        return source.parent
    raise ValueError("Select a UG1 ZIP, RAR or 7z package, extracted folder, or GEOMETRY.BIN.")


def inspect_ug1_package(source: Path) -> UG1PackageSummary:
    source = Path(source)
    with tempfile.TemporaryDirectory(prefix="hp2_ug1_inspect_") as temp_name:
        root = _extract_package(source, Path(temp_name))
        geometry_path = source if source.is_file() and source.name.upper() == "GEOMETRY.BIN" else _find_case_insensitive(root, "GEOMETRY.BIN")
        if geometry_path is None:
            raise FileNotFoundError("The selected UG1 package contains no GEOMETRY.BIN.")
        geometry = parse_ug1_geometry(geometry_path)
        try:
            geometry_label = str(geometry_path.relative_to(root)).replace("\\", "/")
        except ValueError:
            geometry_label = geometry_path.name
        geometry = replace(geometry, path=geometry_label)
        textures = _find_case_insensitive(root, "TEXTURES.BIN")
        vinyls = _find_case_insensitive(root, "VINYLS.BIN")
        config_path = next((p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".u1car"), None)
        texture_magic = None
        if textures and textures.stat().st_size >= 4:
            texture_magic = struct.unpack("<I", textures.read_bytes()[:4])[0]
        files = tuple(sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file()))
        config = None
        if config_path is not None:
            config_label = str(config_path.relative_to(root)).replace("\\", "/")
            config = parse_u1car(config_path, config_label)
        return UG1PackageSummary(
            source=source.name if source.is_file() else str(source),
            geometry=geometry,
            textures_path=str(textures.relative_to(root)).replace("\\", "/") if textures else None,
            textures_size=textures.stat().st_size if textures else None,
            textures_magic=texture_magic,
            vinyls_path=str(vinyls.relative_to(root)).replace("\\", "/") if vinyls else None,
            vinyls_size=vinyls.stat().st_size if vinyls else None,
            config=config,
            package_files=files,
        )


def build_comparison_report(package: UG1PackageSummary, hp2_models: Iterable[object], target_name: str) -> dict:
    hp2_models = list(hp2_models)
    hp2_rows = []
    for model in hp2_models:
        hp2_rows.append({
            "name": getattr(model, "name", ""),
            "vertices": int(getattr(model, "vertex_count", 0)),
            "triangles": int(getattr(model, "triangle_count", 0)),
            "materials": len(getattr(model, "materials", [])),
            "draw_packets": len(getattr(model, "packets", [])),
            "object_hash": f"0x{int(getattr(model, 'object_hash', 0)):08X}",
        })
    ug = package.geometry
    candidate_body_parts = [m.name for m in ug.meshes if "BODY_A" in m.name or m.name.endswith("BASE_A")]
    hp2_body_lods = [row["name"] for row in hp2_rows if row["name"].upper().endswith(("_A", "_B", "_C", "_D"))]
    return {
        "source_package": asdict(package),
        "hp2_target": {
            "name": target_name,
            "model_count": len(hp2_rows),
            "total_vertices": sum(row["vertices"] for row in hp2_rows),
            "total_triangles": sum(row["triangles"] for row in hp2_rows),
            "models": hp2_rows,
        },
        "format_comparison": {
            "ug1_geometry_magic": "0x80134000",
            "hp2_model_container": "0x80034002 inside 0x80034000",
            "ug1_vertex_storage": "Interleaved 36-byte PC vertices (position, normal, RGBA, UV)",
            "hp2_vertex_storage": "PS2 VIF1 UNPACK streams, structure-of-arrays, per-draw packets",
            "ug1_faces": "16-bit indexed triangle-list records",
            "hp2_faces": "Per-packet triangle strips encoded for the PS2 VU program",
            "ug1_texture_magic": f"0x{package.textures_magic:08X}" if package.textures_magic is not None else None,
            "hp2_texture_magic": f"0x{HP2_TEXTURE_MAGIC:08X}",
            "ug1_texture_location": "Per-car TEXTURES.BIN plus VINYLS.BIN",
            "hp2_texture_location": "Shared ZZDATA/CARS/TEXTURES.BIN car texture pack",
            "direct_file_swap_supported": False,
        },
        "candidate_mapping": {
            "ug1_body_candidates": candidate_body_parts,
            "hp2_body_lods": hp2_body_lods,
            "recommended_first_source": next((name for name in candidate_body_parts if "BASE_A" in name), candidate_body_parts[0] if candidate_body_parts else None),
            "recommended_first_target": next((name for name in hp2_body_lods if name.upper().endswith("_A")), None),
        },
        "converter_feasibility": {
            "verdict": "Plausible through a real mesh compiler; not by copying or lightly rewriting GEOMETRY.BIN.",
            "completed_building_blocks": [
                "UG1 package and mesh inventory",
                "HP2 PS2 model/VIF decoding",
                "HP2 component OBJ export",
                "HP2 same-topology OBJ writeback",
                "Verified GEOMETRY.LZC/BIN pair compression and synchronization",
            ],
            "missing_building_blocks": [
                "Arbitrary-topology HP2 PS2 draw-packet and triangle-strip compiler",
                "Automatic material/texture-hash mapping into the shared HP2 car texture pack",
                "LOD generation or source-to-target LOD assignment",
                "Part/pivot mapping for mirrors, wheels, brakes, scuffs, plate and wipers",
                "Bounds, collision expectations and wheel-fitment normalization",
                "Texture conversion from UG1 PC TexturePack/Vinyl layouts to HP2 PS2 formats",
            ],
        },
    }



def build_normalized_car_project_manifest(package: UG1PackageSummary, report: dict, target_name: str) -> dict:
    """Create the non-destructive project contract used by future wizard stages."""
    def provenance(field):
        c = package.config
        value = getattr(c,field,None) or None
        return {"value":value, "source":c.path if value else None,
                "status":"decoded" if value else ("not_decoded" if c else "not_found")}
    mapping = report["candidate_mapping"]
    source_mesh = mapping.get("recommended_first_source")
    target_mesh = mapping.get("recommended_first_target")
    return {
        "schema": "nfs-hp2-mod-suite.normalized-car-project",
        "schema_version": 1,
        "project_state": "inspection_only",
        "source": {
            "game": "NFS Underground 1 PC",
            "package": package.source,
            "geometry": package.geometry.path,
            "textures": package.textures_path,
            "vinyls": package.vinyls_path,
            "configuration": asdict(package.config) if package.config else None,
        },
        "target": {
            "game": "NFS Hot Pursuit 2 PS2",
            "donor_car": target_name,
            "primary_body_component": target_mesh,
        },
        "provenance": {
            "body_mesh": {"value": source_mesh, "source": package.geometry.path},
            "wheel_positions": provenance("wheels"),
            "performance": provenance("performance"),
        },
        "component_mapping": [
            {
                "source": source_mesh,
                "target": target_mesh,
                "operation": "compile_arbitrary_topology",
                "status": "blocked_missing_hp2_packet_compiler",
            }
        ] if source_mesh and target_mesh else [],
        "policies": {
            "retain_unmapped_donor_components": True,
            "retain_donor_performance": True,
            "replace_existing_texture_records_only": True,
            "transactional_apply_required": True,
        },
        "validation": {
            "source_inventory_complete": True,
            "u1car_payload_decoded": bool(package.config and package.config.payload_decoded),
            "geometry_compiler_ready": False,
            "texture_converter_ready": False,
            "safe_to_apply": False,
        },
    }


def write_normalized_car_project_manifest(manifest: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path

def write_comparison_report(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return path
