"""Portable NFS HP2 Mod Suite patch packages.

The .hp2patch format is a ZIP container with a JSON manifest and one payload per
selected workspace file. Logical same-size edits use a sparse old/new byte-run
payload so they can merge with unrelated edits when every touched source byte
still matches. Physical assets such as texture and geometry packs are stored as
complete raw files, as requested by the mod-sharing workflow.

Import never edits an ISO directly. It updates the selected extracted workspace,
creates/validates the clean .bak baselines needed by the Fast Test ISO builder,
and leaves ISO creation as an explicit follow-up action.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from ea_comp_lzc import decompress_lzc_bytes
except ImportError:  # package-style import for tests/tools
    from .ea_comp_lzc import decompress_lzc_bytes

PATCH_FORMAT_VERSION = 1
PATCH_EXTENSION = ".hp2patch"
RANDOMIZER_MANIFEST_NAMES = (
    "FRONTB_CHAMPIONSHIP_RANDOMIZER.json",
    "FRONTB_HOT_PURSUIT_RANDOMIZER.json",
)
SPARSE_MAGIC = b"HP2SP01\0"
SPARSE_HEADER = struct.Struct("<8sQQI")
SPARSE_RUN_HEADER = struct.Struct("<QI")
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024 * 1024
MAX_SPARSE_SOURCE_BYTES = 128 * 1024 * 1024

BASELINE_SUFFIXES: Tuple[str, ...] = (
    ".bak",
    ".championship_editor.bak",
    ".championship_event.bak",
    ".traffic_patch.bak",
    ".game_patches.bak",
)

_BACKUP_NAME_RE = re.compile(
    r"(?:\.bak|\.championship_editor\.bak|\.championship_event\.bak|"
    r"\.traffic_patch\.bak|\.game_patches\.bak)$",
    re.IGNORECASE,
)

PHYSICAL_NAMES = {
    "TEXTURES.BIN",
    "GEOMETRY.BIN",
    "GEOMETRY.LZC",
}
PHYSICAL_SUFFIXES = {".MSB", ".WAV", ".OBJ", ".GLB", ".FBX"}
PAIR_STEMS = {"GLOBALB", "FRONTB", "INGAMEB", "GEOMETRY"}
FAST_TEST_SUPPORTED_NAMES = {
    "GLOBALB.LZC", "GLOBALB.BUN", "FRONTB.LZC", "FRONTB.BUN",
    "INGAMEB.LZC", "INGAMEB.BUN", "TEXTURES.BIN",
    "GEOMETRY.LZC", "GEOMETRY.BIN",
}


class PatchFormatError(RuntimeError):
    """Raised when a patch archive is malformed or unsafe."""


class PatchConflictError(RuntimeError):
    """Raised when selected patch components cannot be safely applied."""


@dataclass(frozen=True)
class DiffRun:
    offset: int
    old: bytes
    new: bytes


@dataclass
class WorkspaceModification:
    component_id: str
    scope: str
    relative_path: str
    current_path: Path
    baseline_path: Path
    category: str
    group_id: Optional[str]
    baseline_size: int
    modified_size: int
    baseline_sha256: str
    modified_sha256: str
    changed_bytes: int
    physical: bool
    suggested_payload: str
    required_group_paths: Tuple[str, ...] = ()

    @property
    def display_path(self) -> str:
        if self.scope == "slus":
            return f"SLUS/{self.relative_path}"
        return self.relative_path


@dataclass
class ImportComponent:
    component_id: str
    scope: str
    relative_path: str
    category: str
    group_id: Optional[str]
    payload_type: str
    payload_path: str
    baseline_size: int
    modified_size: int
    baseline_sha256: str
    modified_sha256: str
    changed_bytes: int
    physical: bool
    target_path: Path
    baseline_path: Optional[Path]
    status: str
    status_detail: str
    applicable: bool
    requires_full_rebuild: bool = False
    fast_test_supported: bool = True
    required_group_paths: Tuple[str, ...] = ()

    @property
    def display_path(self) -> str:
        if self.scope == "slus":
            return f"SLUS/{self.relative_path}"
        return self.relative_path


@dataclass
class PatchInspection:
    patch_path: Path
    manifest: dict
    components: List[ImportComponent]
    warnings: List[str] = field(default_factory=list)


@dataclass
class PatchApplyResult:
    patch_id: str
    applied: List[str]
    merged: List[str]
    already_applied: List[str]
    backup_root: Path
    report_json: Path
    report_text: Path
    stored_patch: Path
    requires_full_rebuild: bool


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_patch_member(name: str) -> str:
    normalized = name.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise PatchFormatError(f"Unsafe path inside patch archive: {name!r}")
    return pure.as_posix()


def _safe_relative_target(value: str) -> str:
    normalized = value.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise PatchFormatError(f"Unsafe target path in patch manifest: {value!r}")
    return pure.as_posix()


def find_baseline(path: Path) -> Optional[Path]:
    standard = path.with_suffix(path.suffix + ".bak")
    if standard.is_file():
        return standard
    for suffix in BASELINE_SUFFIXES[1:]:
        candidate = Path(str(path) + suffix)
        if candidate.is_file():
            return candidate
    return None


def _category_for(scope: str, relative_path: str) -> str:
    upper = relative_path.upper().replace("\\", "/")
    name = PurePosixPath(relative_path).name.upper()
    if scope == "slus":
        return "Executable / game patches"
    if name == "TEXTURES.BIN":
        return "Car textures / wraps"
    if name.startswith("GEOMETRY."):
        return "Car geometry / 3D models"
    if name.startswith("FRONTB."):
        return "Campaign / frontend"
    if "/LANGUAGES/" in f"/{upper}" or name.startswith("FE_"):
        return "Language / visible text"
    if name.startswith("GLOBALB."):
        return "Global car data"
    if name.startswith("INGAMEB."):
        return "In-game database"
    if name.endswith(".MSB"):
        return "Audio"
    if re.fullmatch(r"TRACKB\d+\.(?:BIN|BUN|LZC)", name):
        return "Tracks"
    return "Other workspace data"


def _group_for(scope: str, relative_path: str) -> Optional[str]:
    if scope != "zzdata":
        return None
    pure = PurePosixPath(relative_path)
    name = pure.name.upper()
    if "." not in name:
        return None
    stem = name.rsplit(".", 1)[0]
    if stem not in PAIR_STEMS:
        return None
    return f"{scope}:{pure.parent.as_posix().upper()}:{stem}"


def _is_fast_test_supported(scope: str, relative_path: str) -> bool:
    if scope == "slus":
        return True
    pure = PurePosixPath(relative_path)
    name = pure.name.upper()
    if name in FAST_TEST_SUPPORTED_NAMES or pure.suffix.upper() == ".MSB":
        return True
    parts = {part.upper() for part in pure.parts}
    return name.startswith("FE_") and name.endswith(".BIN") and "LANGUAGES" in parts


def _is_physical(relative_path: str) -> bool:
    pure = PurePosixPath(relative_path)
    name = pure.name.upper()
    if name in PHYSICAL_NAMES:
        return True
    if pure.suffix.upper() in PHYSICAL_SUFFIXES:
        return True
    if re.fullmatch(r"TRACKB\d+\.(?:BIN|BUN|LZC)", name):
        return True
    return False


def _count_changed_bytes(a: Path, b: Path, chunk_size: int = 1024 * 1024) -> int:
    changed = 0
    with a.open("rb") as fa, b.open("rb") as fb:
        while True:
            ca = fa.read(chunk_size)
            cb = fb.read(chunk_size)
            if not ca and not cb:
                break
            common = min(len(ca), len(cb))
            changed += sum(x != y for x, y in zip(ca[:common], cb[:common]))
            changed += abs(len(ca) - len(cb))
    return changed


def _component_id(scope: str, relative_path: str) -> str:
    digest = hashlib.sha256(f"{scope}:{relative_path.lower()}".encode("utf-8")).hexdigest()[:16]
    return f"c_{digest}"


def _iter_workspace_candidates(extracted_root: Path) -> Iterable[Tuple[str, str, Path, Path]]:
    if extracted_root.is_dir():
        for path in extracted_root.rglob("*"):
            if not path.is_file() or _BACKUP_NAME_RE.search(path.name):
                continue
            baseline = find_baseline(path)
            if baseline is None:
                continue
            rel = path.relative_to(extracted_root).as_posix()
            yield "zzdata", rel, path, baseline


def _iter_slus_candidates(workspace: Path) -> Iterable[Tuple[str, str, Path, Path]]:
    archives = workspace / "iso_archives"
    if not archives.is_dir():
        return
    for pattern in ("SLUS_*", "SLES_*", "SCUS_*", "SCES_*"):
        for path in archives.glob(pattern):
            if not path.is_file() or _BACKUP_NAME_RE.search(path.name):
                continue
            baseline = find_baseline(path)
            if baseline is None:
                continue
            yield "slus", path.name, path, baseline


def _apply_randomizer_required_bundle(
    modifications: List[WorkspaceModification],
    extracted_root: Path,
    log: Optional[Callable[[str], None]] = None,
) -> None:
    """Make special-car randomized campaigns and runtime patches inseparable."""
    manifests = [
        path
        for manifest_name in RANDOMIZER_MANIFEST_NAMES
        for path in Path(extracted_root).rglob(manifest_name)
        if path.is_file()
    ]
    if not manifests:
        return
    manifest_path = max(manifests, key=lambda path: path.stat().st_mtime_ns)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        if log:
            log(f"Patch discovery warning: could not read {manifest_path.name}: {exc}")
        return
    compatibility = manifest.get("required_compatibility_patches") or {}
    groups = tuple(str(item) for item in compatibility.get("groups", ()) if item)
    if compatibility.get("policy") != "required-auto-apply" or not groups:
        return

    language_changed = manifest.get("old_language_sha256") != manifest.get("new_language_sha256")
    required_paths = {
        "ZZDATA/FRONTEND/FRONTB.BUN",
        "ZZDATA/FRONTEND/FRONTB.LZC",
        "ZZDATA/GLOBAL/GLOBALB.BUN",
        "ZZDATA/GLOBAL/GLOBALB.LZC",
        "SLUS/SLUS_203.62",
    }
    if language_changed:
        required_paths.add("ZZDATA/LANGUAGES/FE_ENGLISH.BIN")

    aliases: Dict[str, WorkspaceModification] = {}
    for item in modifications:
        key = item.display_path.upper().replace("\\", "/")
        aliases[key] = item
        if key.startswith("ZZDATA/"):
            aliases[key[7:]] = item
        elif item.scope == "zzdata":
            aliases["ZZDATA/" + key] = item

    selected: List[WorkspaceModification] = []
    missing: List[str] = []
    for expected in sorted(required_paths):
        item = aliases.get(expected.upper())
        if item is None:
            missing.append(expected)
        elif item not in selected:
            selected.append(item)

    seed = str(manifest.get("seed") or "campaign")
    token = hashlib.sha256((seed + ":" + ",".join(groups)).encode("utf-8")).hexdigest()[:12]
    group_id = f"required-randomizer:{token}"
    required_tuple = tuple(sorted(required_paths))
    for item in selected:
        item.group_id = group_id
        item.required_group_paths = required_tuple

    if log:
        if missing:
            log(
                "Patch discovery warning: randomized campaign requires an atomic compatibility bundle, "
                "but these modified components/baselines were not found: " + ", ".join(missing)
            )
        else:
            log(
                f"Patch discovery: grouped {len(selected)} required randomized-campaign components "
                f"as one atomic bundle ({', '.join(groups)})."
            )


def discover_workspace_modifications(
    extracted_root: Path,
    workspace: Path,
    log: Optional[Callable[[str], None]] = None,
) -> List[WorkspaceModification]:
    """Find every modified workspace file with a clean baseline."""

    found: List[WorkspaceModification] = []
    candidates = list(_iter_workspace_candidates(extracted_root))
    candidates.extend(_iter_slus_candidates(workspace) or [])

    for scope, rel, current, baseline in candidates:
        baseline_size = baseline.stat().st_size
        modified_size = current.stat().st_size
        baseline_hash = sha256_file(baseline)
        modified_hash = sha256_file(current)
        if baseline_hash == modified_hash and baseline_size == modified_size:
            continue
        changed = _count_changed_bytes(baseline, current)
        physical = _is_physical(rel)
        suggested = "raw" if physical or baseline_size != modified_size or max(baseline_size, modified_size) > MAX_SPARSE_SOURCE_BYTES else "sparse"
        item = WorkspaceModification(
            component_id=_component_id(scope, rel),
            scope=scope,
            relative_path=rel,
            current_path=current,
            baseline_path=baseline,
            category=_category_for(scope, rel),
            group_id=_group_for(scope, rel),
            baseline_size=baseline_size,
            modified_size=modified_size,
            baseline_sha256=baseline_hash,
            modified_sha256=modified_hash,
            changed_bytes=changed,
            physical=physical,
            suggested_payload=suggested,
        )
        found.append(item)
        if log:
            log(
                f"Patch discovery: {item.display_path} | changed={changed:,} | "
                f"payload={suggested} | baseline={baseline_hash[:12]} | modified={modified_hash[:12]}"
            )

    _apply_randomizer_required_bundle(found, extracted_root, log)
    found.sort(key=lambda item: (item.category.lower(), item.display_path.lower()))
    return found


def build_diff_runs(old: bytes, new: bytes, merge_gap: int = 16) -> List[DiffRun]:
    if len(old) != len(new):
        raise ValueError("Sparse byte-run patches require equal-size inputs.")
    raw_ranges: List[Tuple[int, int]] = []
    start: Optional[int] = None
    for index, (a, b) in enumerate(zip(old, new)):
        if a != b and start is None:
            start = index
        elif a == b and start is not None:
            raw_ranges.append((start, index))
            start = None
    if start is not None:
        raw_ranges.append((start, len(old)))
    if not raw_ranges:
        return []

    merged: List[Tuple[int, int]] = []
    for start, end in raw_ranges:
        if merged and start - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return [DiffRun(offset=start, old=old[start:end], new=new[start:end]) for start, end in merged]


def encode_sparse_patch(old: bytes, new: bytes) -> bytes:
    runs = build_diff_runs(old, new)
    out = io.BytesIO()
    out.write(SPARSE_HEADER.pack(SPARSE_MAGIC, len(old), len(new), len(runs)))
    for run in runs:
        out.write(SPARSE_RUN_HEADER.pack(run.offset, len(run.old)))
        out.write(run.old)
        out.write(run.new)
    return out.getvalue()


def decode_sparse_patch(data: bytes) -> Tuple[int, int, List[DiffRun]]:
    if len(data) < SPARSE_HEADER.size:
        raise PatchFormatError("Sparse patch payload is truncated.")
    magic, old_size, new_size, run_count = SPARSE_HEADER.unpack_from(data, 0)
    if magic != SPARSE_MAGIC:
        raise PatchFormatError("Sparse patch payload has an invalid signature.")
    if old_size != new_size:
        raise PatchFormatError("Sparse patch payload unexpectedly changes file size.")
    if old_size > MAX_PAYLOAD_BYTES:
        raise PatchFormatError("Sparse patch target is unreasonably large.")
    offset = SPARSE_HEADER.size
    runs: List[DiffRun] = []
    last_end = 0
    for _ in range(run_count):
        if offset + SPARSE_RUN_HEADER.size > len(data):
            raise PatchFormatError("Sparse patch run header is truncated.")
        run_offset, length = SPARSE_RUN_HEADER.unpack_from(data, offset)
        offset += SPARSE_RUN_HEADER.size
        if length <= 0 or run_offset < last_end or run_offset + length > old_size:
            raise PatchFormatError("Sparse patch contains an invalid or overlapping run.")
        required = length * 2
        if offset + required > len(data):
            raise PatchFormatError("Sparse patch run data is truncated.")
        old = data[offset:offset + length]
        new = data[offset + length:offset + required]
        offset += required
        runs.append(DiffRun(offset=int(run_offset), old=old, new=new))
        last_end = int(run_offset + length)
    if offset != len(data):
        raise PatchFormatError("Sparse patch payload has trailing bytes.")
    return int(old_size), int(new_size), runs


def _human_readme(manifest: dict) -> str:
    lines = [
        "NFS Hot Pursuit 2 PS2 Mod Suite Patch",
        "",
        f"Title: {manifest.get('title', '')}",
        f"Version: {manifest.get('patch_version', '')}",
        f"Author: {manifest.get('author', '')}",
        f"Patch ID: {manifest.get('patch_id', '')}",
        f"Created: {manifest.get('created_at', '')}",
        "",
        str(manifest.get("description", "")).strip(),
        "",
        "Included components:",
    ]
    for comp in manifest.get("components", []):
        lines.append(
            f"- {comp.get('scope')}/{comp.get('relative_path')} | "
            f"{comp.get('payload_type')} | {int(comp.get('changed_bytes', 0)):,} changed byte(s)"
        )
    lines.extend([
        "",
        "Import this file from Patches -> Import a Patch in the Mod Suite.",
        "The importer validates the selected extracted workspace before changing anything.",
        "An ISO is never included in this patch package.",
    ])
    return "\n".join(lines) + "\n"


def create_patch_archive(
    modifications: Sequence[WorkspaceModification],
    selected_ids: Sequence[str],
    output_path: Path,
    metadata: dict,
    suite_version: str,
    log: Optional[Callable[[str], None]] = None,
) -> dict:
    selected_set = set(selected_ids)
    chosen = [item for item in modifications if item.component_id in selected_set]
    if not chosen:
        raise ValueError("Select at least one modified component for the patch.")

    # Randomized campaigns that use special vehicles are inseparable from the
    # GLOBALB/SLUS runtime compatibility bundle recorded by the randomizer.
    available_paths = {item.display_path.upper().replace("\\", "/") for item in modifications}
    for item in chosen:
        if not item.required_group_paths:
            continue
        missing_required = [
            path for path in item.required_group_paths
            if path.upper().replace("\\", "/") not in available_paths
            and path.upper().removeprefix("ZZDATA/") not in available_paths
        ]
        if missing_required:
            raise ValueError(
                "This randomized campaign requires compatibility files that are not discoverable with clean baselines. "
                "Refresh the workspace after applying the randomizer, then include: "
                + ", ".join(missing_required)
            )

    # Linked and required component groups present in discovery are all-or-nothing.
    by_group: Dict[str, List[WorkspaceModification]] = {}
    for item in modifications:
        if item.group_id:
            by_group.setdefault(item.group_id, []).append(item)
    for group_id, members in by_group.items():
        picked = [item for item in members if item.component_id in selected_set]
        if picked and len(picked) != len(members):
            missing = ", ".join(item.display_path for item in members if item.component_id not in selected_set)
            raise ValueError(f"Linked archive pair or required component group is incomplete. Also select: {missing}")

    output_path = output_path.with_suffix(PATCH_EXTENSION) if output_path.suffix.lower() != PATCH_EXTENSION else output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    patch_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest = {
        "format": "NFSHP2_MOD_SUITE_PATCH",
        "format_version": PATCH_FORMAT_VERSION,
        "game": "Need for Speed: Hot Pursuit 2 (PS2)",
        "patch_id": patch_id,
        "title": str(metadata.get("title") or output_path.stem),
        "patch_version": str(metadata.get("patch_version") or "1.0"),
        "author": str(metadata.get("author") or "Unknown"),
        "description": str(metadata.get("description") or ""),
        "created_at": created_at,
        "created_with": suite_version,
        "components": [],
        "required_component_groups": {},
    }

    temp_path = output_path.with_name(output_path.name + ".tmp")
    if temp_path.exists():
        temp_path.unlink()
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9, allowZip64=True) as archive:
            for item in chosen:
                payload_path = f"payloads/{item.component_id}.bin"
                payload_type = item.suggested_payload
                if payload_type == "sparse":
                    old = item.baseline_path.read_bytes()
                    new = item.current_path.read_bytes()
                    sparse = encode_sparse_patch(old, new)
                    # If old+new run data is not useful, use the raw replacement.
                    if len(sparse) >= int(len(new) * 0.90):
                        payload_type = "raw"
                        archive.write(item.current_path, payload_path)
                    else:
                        archive.writestr(payload_path, sparse)
                else:
                    archive.write(item.current_path, payload_path)

                component_manifest = {
                    "id": item.component_id,
                    "scope": item.scope,
                    "relative_path": item.relative_path,
                    "category": item.category,
                    "group_id": item.group_id,
                    "payload_type": payload_type,
                    "payload_path": payload_path,
                    "physical": item.physical,
                    "baseline_size": item.baseline_size,
                    "modified_size": item.modified_size,
                    "baseline_sha256": item.baseline_sha256,
                    "modified_sha256": item.modified_sha256,
                    "changed_bytes": item.changed_bytes,
                    "same_size": item.baseline_size == item.modified_size,
                    "fast_test_supported": _is_fast_test_supported(item.scope, item.relative_path),
                    "required_group_paths": list(item.required_group_paths),
                }
                manifest["components"].append(component_manifest)
                if log:
                    log(
                        f"Patch component added: {item.display_path} | payload={payload_type} | "
                        f"changed={item.changed_bytes:,}"
                    )

            for item in chosen:
                if item.group_id and item.required_group_paths:
                    manifest["required_component_groups"][item.group_id] = {
                        "type": "required-randomizer-runtime-bundle",
                        "label": "Randomized Championship + required special-vehicle compatibility",
                        "paths": list(item.required_group_paths),
                    }
            manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            archive.writestr("manifest.json", manifest_bytes)
            archive.writestr("README.txt", _human_readme(manifest).encode("utf-8"))
        os.replace(temp_path, output_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()

    if log:
        log(f"Created patch package: {output_path}")
        log(f"Patch ID: {patch_id} | components={len(chosen)} | size={output_path.stat().st_size:,} bytes")
    manifest["output_path"] = str(output_path)
    manifest["archive_size"] = output_path.stat().st_size
    return manifest


def _read_manifest(archive: zipfile.ZipFile) -> dict:
    try:
        info = archive.getinfo("manifest.json")
    except KeyError as exc:
        raise PatchFormatError("Patch archive does not contain manifest.json.") from exc
    if info.file_size > MAX_MANIFEST_BYTES:
        raise PatchFormatError("Patch manifest is unreasonably large.")
    try:
        manifest = json.loads(archive.read(info).decode("utf-8"))
    except Exception as exc:
        raise PatchFormatError(f"Patch manifest could not be decoded: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PatchFormatError("Patch manifest root must be an object.")
    if manifest.get("format") != "NFSHP2_MOD_SUITE_PATCH":
        raise PatchFormatError("This is not an NFS HP2 Mod Suite patch.")
    if int(manifest.get("format_version", -1)) != PATCH_FORMAT_VERSION:
        raise PatchFormatError(
            f"Unsupported patch format version {manifest.get('format_version')}; expected {PATCH_FORMAT_VERSION}."
        )
    components = manifest.get("components")
    if not isinstance(components, list) or not components:
        raise PatchFormatError("Patch contains no components.")
    return manifest


def _resolve_target(scope: str, relative_path: str, extracted_root: Path, workspace: Path) -> Path:
    rel = _safe_relative_target(relative_path)
    if scope == "zzdata":
        base = extracted_root.resolve(strict=False)
        target = (base / Path(*PurePosixPath(rel).parts)).resolve(strict=False)
        if base != target and base not in target.parents:
            raise PatchFormatError(f"ZZDATA target escapes extracted root: {relative_path}")
        return target
    if scope == "slus":
        if len(PurePosixPath(rel).parts) != 1:
            raise PatchFormatError("SLUS patch targets must be a single executable filename.")
        base = (workspace / "iso_archives").resolve(strict=False)
        return (base / PurePosixPath(rel).name).resolve(strict=False)
    raise PatchFormatError(f"Unknown patch component scope: {scope!r}")


def _payload_bytes(archive: zipfile.ZipFile, payload_path: str) -> bytes:
    safe = _safe_patch_member(payload_path)
    try:
        info = archive.getinfo(safe)
    except KeyError as exc:
        raise PatchFormatError(f"Patch payload is missing: {safe}") from exc
    if info.file_size > MAX_PAYLOAD_BYTES:
        raise PatchFormatError(f"Patch payload is too large: {safe}")
    return archive.read(info)


def _sparse_compatibility(current: bytes, old_size: int, runs: Sequence[DiffRun]) -> Tuple[bool, bool, str]:
    if len(current) != old_size:
        return False, False, f"size mismatch: workspace={len(current):,}, expected={old_size:,}"
    all_old = True
    all_new = True
    for run in runs:
        actual = current[run.offset:run.offset + len(run.old)]
        if actual != run.old:
            all_old = False
        if actual != run.new:
            all_new = False
    if all_new:
        return True, True, "all touched ranges already contain the patch bytes"
    if all_old:
        return True, False, "all touched source ranges match; unrelated workspace edits can be preserved"
    return False, False, "one or more touched ranges differ from both the expected original and patch bytes"


def inspect_patch_archive(
    patch_path: Path,
    extracted_root: Path,
    workspace: Path,
    log: Optional[Callable[[str], None]] = None,
) -> PatchInspection:
    patch_path = patch_path.resolve(strict=True)
    warnings: List[str] = []
    components: List[ImportComponent] = []
    with zipfile.ZipFile(patch_path, "r") as archive:
        # Reject path traversal even though we never extract members wholesale.
        for info in archive.infolist():
            _safe_patch_member(info.filename)
        manifest = _read_manifest(archive)
        seen_ids: set[str] = set()
        for raw in manifest["components"]:
            if not isinstance(raw, dict):
                raise PatchFormatError("Patch component entry is not an object.")
            component_id = str(raw.get("id") or "")
            if not component_id or component_id in seen_ids:
                raise PatchFormatError("Patch component IDs must be present and unique.")
            seen_ids.add(component_id)
            scope = str(raw.get("scope") or "")
            relative_path = _safe_relative_target(str(raw.get("relative_path") or ""))
            payload_type = str(raw.get("payload_type") or "")
            if payload_type not in {"raw", "sparse"}:
                raise PatchFormatError(f"Unsupported payload type for {relative_path}: {payload_type}")
            payload_path = _safe_patch_member(str(raw.get("payload_path") or ""))
            target = _resolve_target(scope, relative_path, extracted_root, workspace)
            baseline_size = int(raw.get("baseline_size", -1))
            modified_size = int(raw.get("modified_size", -1))
            baseline_hash = str(raw.get("baseline_sha256") or "").lower()
            modified_hash = str(raw.get("modified_sha256") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{64}", baseline_hash) or not re.fullmatch(r"[0-9a-f]{64}", modified_hash):
                raise PatchFormatError(f"Invalid component hash for {relative_path}.")
            baseline_path = find_baseline(target) if target.is_file() else None
            status = "missing"
            detail = "target file was not found in the selected workspace"
            applicable = False

            if target.is_file():
                current_size = target.stat().st_size
                current_hash = sha256_file(target)
                if current_size == modified_size and current_hash == modified_hash:
                    if baseline_path and sha256_file(baseline_path) == baseline_hash:
                        status = "already-applied"
                        detail = "workspace already contains this exact component and has the matching clean baseline"
                        applicable = True
                    else:
                        status = "needs-clean-backup"
                        detail = (
                            "workspace already contains the patched bytes, but no matching clean .bak baseline exists; "
                            "re-extract the clean file before using Fast Test ISO"
                        )
                elif current_size == baseline_size and current_hash == baseline_hash:
                    status = "clean"
                    detail = "workspace matches the patch's clean baseline"
                    applicable = True
                elif payload_type == "sparse":
                    payload = _payload_bytes(archive, payload_path)
                    old_size, _new_size, runs = decode_sparse_patch(payload)
                    current = target.read_bytes()
                    compatible, already_ranges, sparse_detail = _sparse_compatibility(current, old_size, runs)
                    if compatible and already_ranges:
                        if baseline_path and sha256_file(baseline_path) == baseline_hash:
                            status = "already-applied-ranges"
                            detail = sparse_detail + "; matching clean .bak is present"
                            applicable = True
                        else:
                            status = "needs-clean-backup"
                            detail = sparse_detail + "; no matching clean .bak baseline exists"
                    elif compatible:
                        if baseline_path and sha256_file(baseline_path) == baseline_hash:
                            status = "merge-compatible"
                            detail = sparse_detail
                            applicable = True
                        else:
                            status = "needs-clean-backup"
                            detail = (
                                sparse_detail + "; however, no matching clean .bak baseline exists for later ISO patching"
                            )
                    else:
                        status = "conflict"
                        detail = sparse_detail
                else:
                    status = "conflict"
                    detail = (
                        "raw replacement requires the selected file to match either the clean baseline "
                        "or the complete patched file"
                    )

            if baseline_path and baseline_path.is_file():
                baseline_actual = sha256_file(baseline_path)
                if baseline_actual != baseline_hash:
                    status = "baseline-conflict"
                    detail = (
                        f"existing backup {baseline_path.name} does not match the patch's clean baseline; "
                        "restore/extract the correct game revision first"
                    )
                    applicable = False

            fast_test_supported = bool(raw.get("fast_test_supported", _is_fast_test_supported(scope, relative_path)))
            requires_full = baseline_size != modified_size or not fast_test_supported
            if baseline_size != modified_size:
                warnings.append(
                    f"{relative_path} changes size and cannot use the current same-size Fast Test ISO patcher."
                )
            elif not fast_test_supported:
                warnings.append(
                    f"{relative_path} is not supported by the Fast Test ISO direct patch list and requires a full ZZDATA rebuild."
                )
            component = ImportComponent(
                component_id=component_id,
                scope=scope,
                relative_path=relative_path,
                category=str(raw.get("category") or _category_for(scope, relative_path)),
                group_id=str(raw.get("group_id")) if raw.get("group_id") else None,
                payload_type=payload_type,
                payload_path=payload_path,
                baseline_size=baseline_size,
                modified_size=modified_size,
                baseline_sha256=baseline_hash,
                modified_sha256=modified_hash,
                changed_bytes=int(raw.get("changed_bytes", 0)),
                physical=bool(raw.get("physical", False)),
                target_path=target,
                baseline_path=baseline_path,
                status=status,
                status_detail=detail,
                applicable=applicable,
                requires_full_rebuild=requires_full,
                fast_test_supported=fast_test_supported,
                required_group_paths=tuple(str(path) for path in raw.get("required_group_paths", ()) if path),
            )
            components.append(component)
            if log:
                log(f"Patch inspection: {component.display_path} | {status} | {detail}")

    return PatchInspection(patch_path=patch_path, manifest=manifest, components=components, warnings=warnings)


def _standard_backup(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".bak")


def _ensure_clean_backup(component: ImportComponent) -> Path:
    standard = _standard_backup(component.target_path)
    if standard.is_file():
        if sha256_file(standard) != component.baseline_sha256:
            raise PatchConflictError(
                f"The existing clean backup does not match this patch:\n{standard}\n"
                "Restore or re-extract the correct game revision first."
            )
        return standard
    current_hash = sha256_file(component.target_path)
    if current_hash != component.baseline_sha256:
        raise PatchConflictError(
            f"Cannot create a clean .bak for {component.display_path} because the current file is already modified."
        )
    shutil.copy2(component.target_path, standard)
    return standard


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


def _validate_selected_groups(components: Sequence[ImportComponent], selected: set[str]) -> None:
    groups: Dict[str, List[ImportComponent]] = {}
    for component in components:
        if component.group_id:
            groups.setdefault(component.group_id, []).append(component)
    for group_id, members in groups.items():
        chosen = [item for item in members if item.component_id in selected]
        if chosen and len(chosen) != len(members):
            missing = ", ".join(item.display_path for item in members if item.component_id not in selected)
            raise PatchConflictError(f"Linked archive pair or required component group is incomplete. Also select: {missing}")


def _validate_pair_files(components: Sequence[ImportComponent], selected: set[str]) -> None:
    groups: Dict[str, List[ImportComponent]] = {}
    for component in components:
        if component.group_id and component.component_id in selected:
            groups.setdefault(component.group_id, []).append(component)
    for members in groups.values():
        pairs: Dict[Tuple[str, str], Dict[str, Path]] = {}
        for item in members:
            suffix = item.target_path.suffix.upper()
            if suffix not in {".LZC", ".BUN"}:
                continue
            key = (str(item.target_path.parent).lower(), item.target_path.stem.upper())
            pairs.setdefault(key, {})[suffix] = item.target_path
        for pair in pairs.values():
            lzc = pair.get(".LZC")
            bun = pair.get(".BUN")
            if not lzc or not bun or not lzc.is_file() or not bun.is_file():
                continue
            try:
                decoded = decompress_lzc_bytes(lzc.read_bytes())
            except Exception as exc:
                raise PatchConflictError(f"Could not verify {lzc.name} after patch import: {exc}") from exc
            if decoded != bun.read_bytes():
                raise PatchConflictError(
                    f"Imported linked pair is not synchronized:\n{lzc}\n{bun}\n"
                    "The import was backed up, but the pair must be restored before building an ISO."
                )


def apply_patch_archive(
    inspection: PatchInspection,
    selected_ids: Sequence[str],
    workspace: Path,
    log: Optional[Callable[[str], None]] = None,
) -> PatchApplyResult:
    """Apply selected components transactionally to the extracted workspace.

    Every target is backed up before the first write. If any payload, hash, or
    linked BUN/LZC verification fails, all files changed during this import are
    restored automatically from those pre-import backups.
    """

    selected = set(selected_ids)
    if not selected:
        raise PatchConflictError("Select at least one compatible patch component.")
    known_ids = {item.component_id for item in inspection.components}
    unknown = selected - known_ids
    if unknown:
        raise PatchConflictError(f"Unknown component IDs selected: {sorted(unknown)}")
    _validate_selected_groups(inspection.components, selected)

    chosen = [item for item in inspection.components if item.component_id in selected]
    blocked = [item for item in chosen if not item.applicable]
    if blocked:
        lines = [f"{item.display_path}: {item.status_detail}" for item in blocked]
        raise PatchConflictError("Selected components are not safe to apply:\n\n" + "\n".join(lines))

    patch_id = str(inspection.manifest.get("patch_id") or "unknown_patch")
    safe_patch_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", patch_id)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = workspace / "patch_backups" / safe_patch_id / timestamp
    report_root = workspace / "patches" / "applied"
    report_root.mkdir(parents=True, exist_ok=True)

    applied: List[str] = []
    merged: List[str] = []
    already: List[str] = []
    report_components: List[dict] = []
    rollback_map: Dict[Path, Path] = {}

    # Validate/create the clean baseline and preserve each exact pre-import file
    # before any payload is written. This keeps the operation all-or-nothing.
    for item in chosen:
        if item.status in {"already-applied", "already-applied-ranges"}:
            continue
        if item.status == "clean":
            item.baseline_path = _ensure_clean_backup(item)
        elif item.status == "merge-compatible":
            if not item.baseline_path or sha256_file(item.baseline_path) != item.baseline_sha256:
                raise PatchConflictError(f"A matching clean .bak is required to merge {item.display_path}.")

        backup_path = backup_root / item.scope / Path(*PurePosixPath(item.relative_path).parts)
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item.target_path, backup_path)
        rollback_map[item.target_path] = backup_path

    try:
        with zipfile.ZipFile(inspection.patch_path, "r") as archive:
            for item in chosen:
                before_hash = sha256_file(item.target_path)
                before_size = item.target_path.stat().st_size

                if item.status in {"already-applied", "already-applied-ranges"}:
                    already.append(item.display_path)
                    report_components.append({
                        "component_id": item.component_id,
                        "path": item.display_path,
                        "result": "already-applied",
                        "before_sha256": before_hash,
                        "after_sha256": before_hash,
                    })
                    if log:
                        log(f"Patch import skipped already-applied component: {item.display_path}")
                    continue

                payload = _payload_bytes(archive, item.payload_path)
                if item.payload_type == "raw":
                    replacement = payload
                    if len(replacement) != item.modified_size or sha256_bytes(replacement) != item.modified_sha256:
                        raise PatchFormatError(f"Raw payload verification failed for {item.display_path}.")
                    _atomic_write(item.target_path, replacement)
                    result_name = "applied"
                else:
                    old_size, new_size, runs = decode_sparse_patch(payload)
                    current = bytearray(item.target_path.read_bytes())
                    compatible, already_ranges, detail = _sparse_compatibility(bytes(current), old_size, runs)
                    if not compatible:
                        raise PatchConflictError(f"Sparse patch became incompatible for {item.display_path}: {detail}")
                    if already_ranges:
                        result_name = "already-applied"
                    else:
                        for run in runs:
                            current[run.offset:run.offset + len(run.new)] = run.new
                        if len(current) != new_size:
                            raise PatchFormatError(f"Sparse output size mismatch for {item.display_path}.")
                        _atomic_write(item.target_path, bytes(current))
                        result_name = "merged" if item.status == "merge-compatible" else "applied"

                after_hash = sha256_file(item.target_path)
                after_size = item.target_path.stat().st_size
                if item.status == "clean" and (after_hash != item.modified_sha256 or after_size != item.modified_size):
                    raise PatchConflictError(f"Post-import verification failed for {item.display_path}.")
                if item.payload_type == "sparse":
                    _old_size, _new_size, runs = decode_sparse_patch(payload)
                    final = item.target_path.read_bytes()
                    for run in runs:
                        if final[run.offset:run.offset + len(run.new)] != run.new:
                            raise PatchConflictError(f"Sparse range verification failed for {item.display_path}.")

                if result_name == "merged":
                    merged.append(item.display_path)
                elif result_name == "already-applied":
                    already.append(item.display_path)
                else:
                    applied.append(item.display_path)

                report_components.append({
                    "component_id": item.component_id,
                    "path": item.display_path,
                    "result": result_name,
                    "before_size": before_size,
                    "after_size": after_size,
                    "before_sha256": before_hash,
                    "after_sha256": after_hash,
                    "clean_baseline_sha256": item.baseline_sha256,
                    "patch_modified_sha256": item.modified_sha256,
                    "workspace_backup": str(rollback_map.get(item.target_path, "")),
                })
                if log:
                    log(
                        f"Patch import {result_name}: {item.display_path} | "
                        f"before={before_hash[:12]} | after={after_hash[:12]}"
                    )

        _validate_pair_files(inspection.components, selected)
    except Exception:
        rollback_errors: List[str] = []
        for target, backup in rollback_map.items():
            try:
                shutil.copy2(backup, target)
                if log:
                    log(f"Patch import rollback restored: {target}")
            except Exception as rollback_exc:  # pragma: no cover - catastrophic filesystem failure
                rollback_errors.append(f"{target}: {rollback_exc}")
        if rollback_errors:
            raise PatchConflictError(
                "Patch import failed and one or more rollback files could not be restored:\n"
                + "\n".join(rollback_errors)
            )
        raise

    report_json = report_root / f"{safe_patch_id}_{timestamp}.json"
    report_text = report_root / f"{safe_patch_id}_{timestamp}.txt"
    requires_full = any(item.requires_full_rebuild for item in chosen)
    report = {
        "patch_id": patch_id,
        "patch_title": inspection.manifest.get("title"),
        "patch_version": inspection.manifest.get("patch_version"),
        "patch_file": str(inspection.patch_path),
        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "backup_root": str(backup_root),
        "requires_full_zzdata_rebuild": requires_full,
        "components": report_components,
    }
    report_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    text_lines = [
        "NFS HP2 Mod Suite Patch Import Report",
        f"Patch: {inspection.manifest.get('title')} {inspection.manifest.get('patch_version')}",
        f"Patch ID: {patch_id}",
        f"Source: {inspection.patch_path}",
        f"Backup root: {backup_root}",
        "",
    ]
    for entry in report_components:
        text_lines.append(f"{entry['result'].upper():16} {entry['path']}")
    text_lines.extend([
        "",
        "The extracted workspace was updated. The ISO was not modified automatically.",
        "Use Create ISO after reviewing the imported files."
        if not requires_full else
        "At least one selected file changed size or is outside Fast Test support; use a full ZZDATA rebuild instead.",
    ])
    report_text.write_text("\n".join(text_lines) + "\n", encoding="utf-8")

    imported_root = workspace / "patches" / "imported"
    imported_root.mkdir(parents=True, exist_ok=True)
    stored_patch = imported_root / f"{safe_patch_id}_{inspection.patch_path.name}"
    if inspection.patch_path.resolve(strict=False) != stored_patch.resolve(strict=False):
        shutil.copy2(inspection.patch_path, stored_patch)

    return PatchApplyResult(
        patch_id=patch_id,
        applied=applied,
        merged=merged,
        already_applied=already,
        backup_root=backup_root,
        report_json=report_json,
        report_text=report_text,
        stored_patch=stored_patch,
        requires_full_rebuild=requires_full,
    )
