"""Read-only HP2 ISO, small per-source editor cache and verified ISO writes."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import sys
import shutil
import struct
import tempfile
from typing import Callable

from ea_comp_lzc import decompress_lzc_bytes
from hp2_growing_archive import _group_physical_ranges
from iso9660_tail_growth import PrimaryIso9660, align_up, build_tail_grown_hp2_iso
from zzdata_index import normalize_archive_path, nfs_filename_hash, parse_hp2_zdir_bytes, SECTOR_SIZE


PAIRS = {"GLOBALB": "BUN", "FRONTB": "BUN", "INGAMEB": "BUN", "GEOMETRY": "BIN"}
SLUS = "SLUS_203.62"
CAR_PATH = re.compile(rb"CARS[\\/]([A-Z0-9_-]+)[\\/]GEOMETRY\.", re.I)
CAR_FILES = ("GEOMETRY.BIN", "GEOMETRY.LZC", "TEXTURES.BIN", "DRIVTEX.BIN", "DYNTEX.BIN")


def _candidates():
    for folder in ("", "GLOBAL/", "FRONTEND/", "INGAME/", "CARS/", "TRACKS/", "LANGUAGES/"):
        for name in ("GLOBALB.BUN", "GLOBALB.LZC", "FRONTB.BUN", "FRONTB.LZC",
                     "INGAMEB.BUN", "INGAMEB.LZC", "DRIVTEX.BIN", "DYNTEX.BIN",
                     "HUDTEX.BIN", "TSELECT.BIN", "TEXTURES.BIN", "ENGLISH_FRONTEND.BIN",
                     "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN"):
            yield folder + name
    for lang in ("ENGLISH", "FRENCH", "GERMAN", "SPANISH", "ITALIAN", "JAPANESE",
                 "DUTCH", "SWEDISH", "KOREAN", "US", "UK", "ENG", "USA"):
        for prefix in ("LANGUAGES/", "FRONTEND/LANGUAGES/"):
            yield f"{prefix}FE_{lang}.BIN"
    for number in range(100):
        for ext in ("BUN", "LZC"):
            yield f"TRACKS/TRACKB{number:02}.{ext}"
            yield f"TRACKS/TRACK{number:02}/TRACKB{number:02}.{ext}"


def _reserved(piece):
    if sys.version_info >= (3, 13):
        import ntpath
        return ntpath.isreserved(piece)
    return PureWindowsPath(piece).is_reserved()


def _stamp(path):
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read(stream, offset, size):
    stream.seek(offset)
    result = stream.read(size)
    if len(result) != size:
        raise OSError(f"Short ISO read at offset {offset:,} ({size:,} bytes expected)")
    return result


@dataclass(frozen=True)
class BuildResult:
    mode: str
    files: tuple[str, ...]
    written: int
    output: Path


class ISOIndex:
    """Read an image independently of the editing cache, including after relocation."""

    def __init__(self, source: Path, names=()):
        self.source = source.resolve(strict=True)
        self.stamp = _stamp(self.source)
        with PrimaryIso9660(self.source) as iso:
            tree = iso.walk()
        self.disc_entries = tuple(tree)

        def locate(name, optional=False):
            hits = [x for x in tree if x.path.upper() == name]
            if not hits and optional:
                return None
            if len(hits) != 1:
                raise ValueError(f"Expected one {name} in the HP2 primary ISO tree.")
            item = hits[0]
            if (item.is_dir or item.is_multi_extent or item.file_unit_size or item.interleave_gap_size
                    or not item.size or item.offset < 18 * SECTOR_SIZE
                    or item.offset + item.size > self.stamp[2]):
                raise ValueError(f"Unsupported or truncated ISO extent for {name}.")
            for other in tree:
                if (other is not item and other.size and other.offset < item.offset + item.size
                        and other.offset + other.size > item.offset):
                    raise ValueError(f"Overlapping ISO extents: {name} and {other.path}")
            return item

        self.zdir = locate("NFSHP2/ZDIR.BIN")
        self.data = locate("NFSHP2/ZZDATA.BIN")
        self.slus = locate(SLUS, True)
        with self.source.open("rb") as f:
            self.index = _read(f, self.zdir.offset, self.zdir.size)
        self.rows = parse_hp2_zdir_bytes(self.index)
        self.ranges = _group_physical_ranges(self.rows, self.data.size)
        self.by_hash = defaultdict(list)
        for row in self.rows:
            if row.size:
                self.by_hash[row.name_hash].append(row)
        self.key = _digest(json.dumps([str(self.source), self.stamp, _digest(self.index)]).encode())
        self.files = {}
        self._register(_candidates())
        self._register(names)
        self.check_source()

    def _register(self, names):
        reverse = {rows[0].name_hash: name for name, rows in self.files.items()}
        for value in names:
            path = str(value).strip().upper().replace("\\", "/").removeprefix("ZZDATA/")
            # Never use directory components from an untrusted filename list verbatim.
            if not re.fullmatch(r"[A-Z0-9_-]+(?:/[A-Z0-9_-]+)*\.(BIN|LZC|BUN|MSB)", path):
                continue
            if any(_reserved(piece) for piece in path.split("/")):
                continue
            key = nfs_filename_hash(normalize_archive_path(path))
            if key in self.by_hash:
                if reverse.setdefault(key, path) != path:
                    raise ValueError(f"Ambiguous ZDIR name hash: {path} and {reverse[key]}")
                self.files[path] = self.by_hash[key]

    def check_source(self):
        if self.stamp != _stamp(self.source):
            raise RuntimeError("Source ISO changed during this session. Reopen the clean image.")

    def original(self, name):
        self.check_source()
        with self.source.open("rb") as f:
            if name == SLUS:
                return _read(f, self.slus.offset, self.slus.size)
            rows = self.files[name]
            first = rows[0]
            data = _read(f, self.data.offset + first.offset, first.size)
            for row in rows[1:]:
                if row.size != first.size or _read(f, self.data.offset + row.offset, row.size) != data:
                    raise ValueError(f"Conflicting ZDIR mirrors for {name}. No unique source.")
            return data

    def resolve_car_paths(self):
        # GLOBALB contains the vehicle paths, including regional and traffic cars.
        cars = {"OPEL", "BMWM5", "DIABLO", "VAUXHALL"}
        for name in list(self.files):
            if Path(name).name == "GLOBALB.BUN":
                cars.update(m[1].decode().upper() for m in CAR_PATH.finditer(self.original(name)))
        self._register(f"CARS/{car}/{file}" for car in sorted(cars) for file in CAR_FILES)


class DirectISO(ISOIndex):
    """Only materialized files are eligible for editing. All offsets come from the ISO."""

    def __init__(self, source: Path, home: Path, extra_names=()):
        super().__init__(source)
        self.workspace = home.resolve() / ("direct-" + self.key[:24])
        self.root = self.workspace / "zzdata_extracted" / "ZZDATA"
        self.root.mkdir(parents=True, exist_ok=True)
        self.resolve_car_paths()
        # Remember resolved names independently of an optional external list.
        # Otherwise removing that list could silently drop edits on a later save.
        resolved = self.workspace / "resolved.txt"
        if resolved.is_file():
            self._register(resolved.read_text("utf-8").splitlines())
        self._register(extra_names)
        self.check_source()
        _atomic(resolved, "\n".join(sorted(self.files)).encode())

    def report(self):
        """Metadata for diagnosing unresolved names, without local paths or game bytes."""
        known = {rows[0].name_hash: name for name, rows in self.files.items()}
        return {
            "source_bytes": self.stamp[2],
            "index_sha256": _digest(self.index),
            "index_lba": self.zdir.extent_lba,
            "archive_lba": self.data.extent_lba,
            "archive_bytes": self.data.size,
            "executable": self.slus.name if self.slus else None,
            "resolved_paths": len(self.files),
            "records": [
                {"hash": f"{r.name_hash:08X}", "path": known.get(r.name_hash),
                 "sector": r.local_sector, "bytes": r.size} for r in self.rows
            ],
        }

    def path(self, name):
        if name == SLUS and self.slus:
            path = self.workspace / "iso_archives" / SLUS
        elif name in self.files:
            path = self.root / name
        else:
            raise KeyError(name)
        if path.resolve() != path:
            raise ValueError(f"Linked cache path is unsafe: {path}")
        return path

    def companions(self, name):
        p = Path(name)
        if p.stem in PAIRS:
            for ext in ("LZC", PAIRS[p.stem]):
                sibling = p.with_suffix("." + ext).as_posix()
                if sibling in self.files:
                    yield sibling
        else:
            yield name

    def stage(self, name):
        """Give existing file-based editors just their selected file and companions."""
        self.check_source()
        for candidate in self.companions(name):
            dest = self.path(candidate)
            if not dest.exists():
                _atomic(dest, self.original(candidate))
        return self.path(name)

    def stage_named(self, *basenames):
        for name in self.files:
            if Path(name).name in basenames:
                self.stage(name)

    def changes(self):
        self.check_source()
        changes = {}
        for name in [*self.files, *([SLUS] if self.slus else [])]:
            if name != SLUS and not (self.root / name).is_file():
                continue
            path = self.path(name)
            if not path.is_file():
                continue
            data = path.read_bytes()
            if data != self.original(name):
                if not data:
                    raise ValueError(f"Empty replacement: {name}")
                changes[name] = data
        if (self.workspace / "roster.assets").is_file():
            from roster import read_assets
            changes.update(read_assets(self))
        return changes

    def _validate(self, changes):
        if SLUS in changes or (self.workspace / "roster.assets").is_file() or any(n not in self.files for n in changes):
            from roster import verify_workspace
            verify_workspace(self, changes)
        checked = set()
        for name, payload in changes.items():
            if name == SLUS:
                if len(payload) != self.slus.size:
                    raise ValueError("SLUS length must remain unchanged.")
                continue
            p = Path(name)
            if p.stem not in PAIRS or p.with_suffix("") in checked:
                continue
            checked.add(p.with_suffix(""))
            raw = p.with_suffix("." + PAIRS[p.stem]).as_posix()
            lzc = p.with_suffix(".LZC").as_posix()
            if (raw not in self.files or lzc not in self.files) and not (raw in changes and lzc in changes):
                raise ValueError(f"Incomplete ISO pair for {name}. Check your filename list.")
            def data_for(key):
                return changes[key] if key in changes else self.original(key)
            if decompress_lzc_bytes(data_for(lzc)) != data_for(raw):
                raise ValueError(f"{lzc} and {raw} disagree. Save the synchronized pair before building.")

    def _extra(self, start, old_size, new_size):
        allocated = min(align_up(old_size), self.data.size - start)
        return max(0, align_up(new_size) - allocated) if new_size > allocated else 0

    def _layout(self, changes):
        """Keep slots where possible. Shift subsequent sectors only for overflow."""
        index = bytearray(self.index)
        updates = {}
        for name, payload in changes.items():
            if name == SLUS:
                continue
            for row in self.files.get(name, ()):
                updates[row.offset] = payload
        shift = 0
        edits = []
        for part in self.ranges:
            start = part.old_offset
            data = updates.get(start)
            size = len(data) if data is not None else part.old_size
            if data is not None:
                hashes = {self.rows[i].name_hash for i in part.entry_indices}
                if len(hashes) > 1:
                    raise ValueError(f"Shared ZDIR extent at {start:,} has different filenames. Refusing to change aliases.")
                edits.append((start, part.old_size, data))
            if shift or size != part.old_size:
                for i in part.entry_indices:
                    struct.pack_into("<Ii", index, i * 12 + 4, (start + shift) // SECTOR_SIZE, size)
            if data is not None:
                shift += self._extra(start, part.old_size, size)
        # The NTSC-U loader reads the directory size from the disc and
        # scans all twelve-byte rows. Append unique names after originals.
        used = {row.name_hash for row in self.rows}
        for name in sorted(changes):
            if name in self.files or name == SLUS:
                continue
            key = nfs_filename_hash(normalize_archive_path(name))
            if key in used:
                raise ValueError(f"Archive name already exists or collides: {name}")
            used.add(key)
            start = align_up(self.data.size + shift)
            index.extend(struct.pack("<IIi", key, start // SECTOR_SIZE, len(changes[name])))
            shift = start + align_up(len(changes[name])) - self.data.size
        if self.data.size + shift > 0xFFFFFFFF:
            raise ValueError("Result exceeds the ISO9660 single-extent size limit.")
        return bytes(index), edits, shift

    def _grow(self, output, changes, index, edits, shift, log):
        # Stream unmodified spans directly out of the source ISO into the final image.
        # No intermediate ZZDATA file is created, even for a larger model.
        def write_archive(source, target):
            digest = hashlib.sha256()
            cursor = 0

            def emit(data):
                target.write(data)
                digest.update(data)

            def copy_until(end):
                nonlocal cursor
                source.seek(self.data.offset + cursor)
                while cursor < end:
                    chunk = source.read(min(4 << 20, end - cursor))
                    if not chunk:
                        raise OSError("Truncated ZZDATA")
                    emit(chunk)
                    cursor += len(chunk)

            for start, old_size, payload in edits:
                copy_until(start)
                emit(payload)
                extra = self._extra(start, old_size, len(payload))
                allocated = min(align_up(old_size), self.data.size - start)
                padding = allocated + extra - len(payload)
                if padding < 0:
                    raise ValueError("Insufficient space in the final partial sector.")
                emit(bytes(padding))
                cursor = start + allocated
            copy_until(self.data.size)
            for name in sorted(changes):
                if name not in self.files and name != SLUS:
                    emit(bytes(-target.tell() % SECTOR_SIZE))
                    emit(changes[name])
                    emit(bytes(-target.tell() % SECTOR_SIZE))
            self.check_source()
            return digest.hexdigest()

        if self.zdir.offset > self.data.offset:
            raise ValueError("Growth requires ZDIR to precede ZZDATA.")
        with tempfile.TemporaryDirectory(dir=self.workspace) as temp:
            zdir = Path(temp) / "ZDIR.BIN"
            zdir.write_bytes(index)
            extra = []
            if SLUS in changes:
                exe = Path(temp) / SLUS
                exe.write_bytes(changes[SLUS])
                extra.append((SLUS, exe))
            build_tail_grown_hp2_iso(
                source_iso=self.source, output_iso=output, rebuilt_zdir=zdir,
                rebuilt_zzdata=None, extra_replacements=extra, log=log,
                archive_stream=(self.data.size + shift, write_archive),
                extend_directory=len(index) > self.zdir.size,
            )

    def _receipt(self, output):
        return self.workspace / "outputs" / (_digest(str(output).encode()) + ".json")

    def output_status(self, output):
        """Return a trusted build receipt or the specific reason to open Save As."""
        if not output:
            return None, "This source has no working copy yet. The open ISO stays read-only."
        output = Path(output)
        if output.is_symlink():
            return None, "The previous output is now a symbolic link."
        output = output.resolve()
        if output == self.source:
            return None, "This image is open as the read-only source."
        if not output.is_file():
            return None, f"The last working copy was moved or deleted.\n{output}"
        if output.stat().st_nlink != 1:
            return None, "The previous output has multiple hard links."
        record = self._receipt(output)
        if not record.is_file():
            return None, "No verification record was found for this output in the current workspace."
        try:
            meta = json.loads(record.read_text("utf-8"))
            if (not isinstance(meta, dict) or not isinstance(meta.get("regions"), dict)
                    or not isinstance(meta.get("grown"), bool)
                    or not isinstance(meta.get("stamp"), list)
                    or any(not k.isdecimal() or not isinstance(v, list) or len(v) != 2
                           or type(v[0]) is not int or v[0] <= 0 or not isinstance(v[1], str)
                           or not re.fullmatch("[0-9a-f]{64}", v[1])
                           for k, v in meta["regions"].items())):
                raise ValueError("Invalid record")
        except (OSError, ValueError):
            return None, "The verification record for the previous output is unreadable or incomplete."
        if meta.get("source") != self.key or meta.get("path") != str(output):
            return None, "The verification record belongs to another source or output path."
        stamp = _stamp(output)
        if meta["stamp"] != stamp:
            reason = ("The previous output was replaced or moved to another volume."
                      if meta["stamp"][:2] != stamp[:2] else
                      "The previous output changed size outside this project."
                      if meta["stamp"][2:3] != stamp[2:3] else
                      "The previous output's timestamp changed since the last verified save.")
            return None, f"{reason}\n{output}"
        return meta, ""

    def _verified_receipt(self, output):
        return self.output_status(output)[0]

    def can_update(self, output):
        return self._verified_receipt(output) is not None

    def layout_reason(self, receipt):
        """Fast preview using file sizes only. Build checks the actual payloads again."""
        assets = self.workspace / "roster.assets"
        if assets.is_file() and assets.stat().st_size:
            if receipt and receipt.get("model_files"):
                if self._fits_models(receipt, self.changes()):
                    return ""
                return ("The set of edited files or their sector requirements changed since "
                        "the model build. The archive must be laid out again.")
            return ("New car models need their own archive files and a larger ZDIR file index. "
                    "Rebuild the working ISO to include them.")
        for name, rows in self.files.items():
            path = self.root / name
            if path.is_file():
                length = path.stat().st_size
                for row in rows:
                    extra = self._extra(row.offset, row.size, length)
                    if extra:
                        return (f"{name} needs {extra:,} extra bytes of archive space. "
                                "Later files must move to new sectors.")
        if receipt and receipt["grown"]:
            return "The last build moved files to new sectors. This save must restore the original layout."
        return ""

    def _regions(self, index, edits, changes):
        # (ISO offset, clean length, replacement). Include the index for resized entries.
        regions = {self.data.offset + start: (old, payload) for start, old, payload in edits}
        if index != self.index:
            regions[self.zdir.offset] = (len(self.index), index)
        if SLUS in changes:
            regions[self.slus.offset] = (self.slus.size, changes[SLUS])
        return regions

    def _patch(self, path, regions, prior):
        """Validate all preimages before the first write. Undo on exceptions."""
        allowed = {self.data.offset + part.old_offset: part.old_size for part in self.ranges}
        allowed[self.zdir.offset] = self.zdir.size
        if self.slus:
            allowed[self.slus.offset] = self.slus.size
        writes = []
        with self.source.open("rb") as original, path.open("r+b") as out:
            for offset in sorted(set(regions) | {int(key) for key in prior}):
                size = allowed[offset]
                previous = prior.get(str(offset))
                data = regions[offset][1] if offset in regions else b""
                length = max(size, previous[0] if previous else 0, len(data))
                if length > align_up(size) or offset + length > self.stamp[2]:
                    raise ValueError("Invalid saved patch range.")
                clean = _read(original, offset, length)
                current = _read(out, offset, length)
                if previous:
                    if (_digest(current[:previous[0]]) != previous[1]
                            or current[previous[0]:] != clean[previous[0]:]):
                        raise RuntimeError("Previous build contents changed. Save to a new filename.")
                elif current != clean:
                    raise RuntimeError("Output no longer matches this ISO. Save to a new filename.")
                wanted = data + clean[len(data):]
                if current != wanted:
                    # Only dirty sectors need writes, even in a large raw bundle.
                    for i in range(0, length, SECTOR_SIZE):
                        prev = current[i:i + SECTOR_SIZE]
                        new = wanted[i:i + SECTOR_SIZE]
                        if prev != new:
                            writes.append((offset + i, prev, new))
            return self._write_sectors(out, writes)

    def _write_sectors(self, out, writes):
        self.check_source()
        try:
            for offset, _, wanted in writes:
                out.seek(offset)
                out.write(wanted)
            out.flush()
            os.fsync(out.fileno())
            for offset, _, wanted in writes:
                if _read(out, offset, len(wanted)) != wanted:
                    raise OSError(f"ISO read-back verification failed at {offset:,}")
            self.check_source()
        except BaseException:
            for offset, before, _ in writes:
                out.seek(offset)
                out.write(before)
            out.flush()
            os.fsync(out.fileno())
            raise
        return sum(len(data) for _, _, data in writes)

    @staticmethod
    def _fits_models(receipt, changes):
        # Conservative: require the same set of edited paths in the same
        # allocation classes. Removing a file needs a rebuild from the source.
        saved = receipt.get("model_files") if receipt and receipt["grown"] else None
        return (isinstance(saved, dict) and saved.keys() == changes.keys() and
                all(isinstance(v, list) and len(v) == 2 and type(v[0]) is int and v[0] > 0
                    and align_up(v[0]) == align_up(len(changes[name])) for name, v in saved.items()))

    def _patch_models(self, output, receipt, changes, index, shift):
        # Use only the parsed output's verified physical addresses. The
        # original SLUS and ZDIR locations may now hold different files.
        image = ISOIndex(output, changes)
        if (image.stamp != receipt["stamp"] or image.data.size != self.data.size + shift or
                _digest(image.index) != receipt.get("model_index")):
            raise ValueError("Working ISO layout changed. Save to a new filename.")
        wanted_index = bytearray(image.index)
        lengths = {nfs_filename_hash(normalize_archive_path(name)): len(value)
                   for name, value in changes.items() if name != SLUS}
        for i, row in enumerate(image.rows):
            if row.name_hash in lengths and row.size:
                struct.pack_into("<i", wanted_index, 12*i + 8, lengths[row.name_hash])
        if wanted_index != index:
            raise ValueError("Model archive offsets changed. Use Save ISO As to rebuild.")
        writes = []
        def queue(out, offset, old_size, digest, payload):
            size = max(old_size, len(payload))
            current = _read(out, offset, size)
            if _digest(current[:old_size]) != digest:
                raise RuntimeError("Previous model build contents changed. Save to a new filename.")
            wanted = payload.ljust(size, b"\0")
            for i in range(0, size, SECTOR_SIZE):
                old, new = current[i:i+SECTOR_SIZE], wanted[i:i+SECTOR_SIZE]
                if old != new:
                    writes.append((offset+i, old, new))

        with output.open("r+b") as out:
            for name, data in changes.items():
                size, digest = receipt["model_files"][name]
                if name == SLUS:
                    if not image.slus or image.slus.size != size or size != len(data):
                        raise ValueError("Working executable layout changed.")
                    queue(out, image.slus.offset, size, digest, data)
                    continue
                seen = set()
                for row in image.files[name]:
                    if row.offset in seen:
                        continue
                    if row.size != size or row.offset + max(size, len(data)) > image.data.size:
                        raise ValueError(f"Working model layout changed for {name}.")
                    seen.add(row.offset)
                    queue(out, image.data.offset + row.offset, size, digest, data)
            queue(out, image.zdir.offset, image.zdir.size, receipt["model_index"], index)
            image.check_source()
            return self._write_sectors(out, writes)

    def build(self, output: Path, *, log: Callable = print, overwrite=False, quick_only=False):
        """A first build is transactional. Only our own verified copy is updated in place."""
        if output.is_symlink():
            raise ValueError("Select a standalone ISO output, not a symbolic link.")
        output = output.resolve()
        if (output.suffix.lower() != ".iso" or output == self.source
                or (output.exists() and (output.samefile(self.source) or output.stat().st_nlink != 1))):
            raise ValueError("Choose a separate .iso file. The clean source and hard links are protected.")
        output.parent.mkdir(parents=True, exist_ok=True)
        if self.workspace in output.parents:
            raise ValueError("Save the ISO outside the direct cache.")
        lock = output.with_suffix(".iso.hp2-lock")
        try:
            handle = lock.open("x")
        except FileExistsError:
            raise RuntimeError(f"Build locked. Close other builders before removing a stale lock: {lock}") from None
        with handle:
            handle.write(str(os.getpid()))
        try:
            return self._build(output, log, overwrite, quick_only)
        finally:
            lock.unlink(missing_ok=True)

    def _build(self, output, log, overwrite, quick_only=False):
        before = _stamp(output) if output.exists() else None
        receipt, reason = self.output_status(output)
        if not receipt and (quick_only or (before and not overwrite)):
            raise ValueError(f"Output is new to this project or changed externally. {reason} Use Save ISO As.")
        changes = self.changes()
        if not changes and not receipt:
            raise ValueError("No saved edits. Save the file in its editor before building the ISO.")
        self._validate(changes)
        index, edits, shift = self._layout(changes)
        regions = self._regions(index, edits, changes)
        log(f"{len(changes)} changed files: {', '.join(sorted(changes)) or 'restore stock'}")
        models = len(index) > self.zdir.size
        if models and self._fits_models(receipt, changes):
            written = self._patch_models(output, receipt, changes, index, shift)
            mode = "Incremental" if written else "Already current"
        elif receipt and not shift and not receipt["grown"]:
            written = self._patch(output, regions, receipt["regions"])
            mode = "Incremental" if written else "Already current"
        else:
            if quick_only:
                raise ValueError("The archive layout changed during save. Retry to review the full rebuild.")
            if not receipt:
                log(f"Full copy • {reason}" if before else "Full copy • Creating a separate output image.")
            if shift:
                log(f"Archive growth • {shift:,} extra bytes. Later files must move.")
            elif receipt and receipt["grown"]:
                log("Full copy • Restoring the original sector layout.")
            # Isolate temporary names from existing user files and publish only after verification.
            with tempfile.TemporaryDirectory(dir=output.parent, prefix=".hp2-") as folder:
                tmp = Path(folder) / "image.iso"
                if shift:
                    log("Streaming resized archive into new ISO…")
                    self._grow(tmp, changes, index, edits, shift, log)
                    mode = "Resized"
                    if len(index) > self.zdir.size:
                        image = ISOIndex(tmp, changes)
                        if image.index != index or any(image.original(name) != value
                                                       for name, value in changes.items()):
                            raise RuntimeError("New car archive verification failed.")
                else:
                    log("Copying original ISO once…")
                    shutil.copyfile(self.source, tmp)
                    self._patch(tmp, regions, {})
                    mode = "Fresh copy"
                self.check_source()
                if before != (_stamp(output) if output.exists() else None):
                    raise RuntimeError("Output changed during build. Close other programs and retry.")
                written = tmp.stat().st_size
                os.replace(tmp, output)
        meta = dict(source=self.key, path=str(output), stamp=_stamp(output),
                    files=sorted(changes), grown=bool(shift),
                    regions={str(pos): [len(data), _digest(data)] for pos, (_, data) in regions.items()})
        if models:
            meta["model_index"] = _digest(index)
            meta["model_files"] = {name: [len(data), _digest(data)] for name, data in changes.items()}
        _atomic(self._receipt(output), json.dumps(meta, indent=2).encode())
        log(f"{mode}: {written:,} bytes written. Verified {output}")
        return BuildResult(mode, tuple(sorted(changes)), written, output)
