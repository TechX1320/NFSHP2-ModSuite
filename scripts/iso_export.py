"""Read selected ISO or ZDIR entries without reading from or writing to the edit cache."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath
import re
import shutil
import zipfile

from direct_iso import ISOIndex, SLUS, _read, _reserved
from ea_comp_lzc import decompress_lzc_bytes
from m5_edition import menu_estimate, _chunks, _tables, _text, _word, SLOT
from edition_slus import trial_signature
from traffic_unlocker import CLEAN_SLUS_SHA256, analyze_slus

FRONT = {"FRONTB.BUN", "FRONTB.LZC"}
BLOCK = 2 * 1024 * 1024


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    offsets: tuple[int, ...]

    @property
    def filename(self):
        return PurePosixPath(self.path).name


def _safe(path):
    return all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*", part)
               and part[-1] not in ". " and not _reserved(part) for part in path.split("/"))


def catalog(image: ISOIndex):
    """Use separate roots and keep unresolved hashes selectable by physical extent."""
    result = {}
    for item in image.disc_entries:
        if (item.is_dir or item.is_multi_extent or item.file_unit_size or item.interleave_gap_size
                or item.offset + item.size > image.stamp[2] or not _safe(item.path)):
            continue
        name = "ISO/" + item.path
        if name in result:
            raise ValueError(f"Duplicate ISO file {name}")
        result[name] = Entry(name, item.size, (item.offset,))
    known = {rows[0].name_hash: name for name, rows in image.files.items()}
    for key, rows in image.by_hash.items():
        if key in known and all(row.size == rows[0].size for row in rows):
            name = "ZZDATA/" + known[key]
            offsets = tuple(sorted({image.data.offset + row.offset for row in rows}))
            result[name] = Entry(name, rows[0].size, offsets)
        else:
            for row in rows:
                name = f"Unresolved/{key:08X}-sector-{row.local_sector:08X}-{row.size}.bin"
                result[name] = Entry(name, row.size, (image.data.offset + row.offset,))
    return dict(sorted(result.items(), key=lambda kv: (kv[0].startswith("Unresolved/"), kv[0])))


def roster_selection(entries):
    return [key for key, file in entries.items()
            if key.upper() == "ISO/" + SLUS or (key.startswith("ZZDATA/") and file.filename in FRONT)]


# Fingerprints of the NTSC-U instruction ranges studied in the supplied traffic
# build. Addresses are EE virtual addresses. No executable bytes are bundled.
_ROSTER_CHECKS = (
    ("initialization", 0x187F98, 0x188000, "e88889cc71d56549d7a99067beb127b35972e743aad2a69d097e93ef3a619ce1"),
    ("eligibility", 0x183C70, 0x183D4C, "f921e96fbd1fb81d2fc3e0f36bf9114120ddfed4273b90b1cda344eb9c842eb3"),
    ("selector", 0x1944E8, 0x19461C, "7fd20377946c9384d8fc4eb8a27379d202ca3517bb1d4a9f67ba2daf5b130969"),
    ("counters", 0x24B2A0, 0x24B380, "3bf3933a322ad6750a4547949d3f644fc1eed65c16be75dd477b9b2667628a1f"),
    ("table", 0x187928, 0x187958, "a769134c9c161aff18ca8bd05229f5cf625570254b82a7bf09f9c659b18039a3"),
    ("next field", 0x187D10, 0x187D28, "390297007aeef3efc0e69f43725695ad12cf5c508fa8564866f1307b8566a782"),
)


def check_limits(exe: bytes):
    matches = []
    for name, start, end, digest in _ROSTER_CHECKS:
        block = exe[start - 0xFF000:end - 0xFF000]
        if hashlib.sha256(block).hexdigest() == digest:
            matches.append(name)
    if len(matches) == len(_ROSTER_CHECKS):
        return "64-car selector and counters confirmed (6/6 code checks)"
    return f"Capacity unconfirmed ({len(matches)}/6 code checks match)"


def roster_summary(image):
    """Report the observed flags separately from the game's unknown runtime capacity."""
    from hp2_profiles import folder
    details = []
    plan = None
    if image.slus:
        exe = image.original(SLUS)
        digest = hashlib.sha256(exe).hexdigest()
        details.append("SLUS matches clean NTSC-U" if digest == CLEAN_SLUS_SHA256
                       else "SLUS differs from clean NTSC-U")
        details.append(f"Traffic executable patch {analyze_slus(exe)['status'].lower()}")
        plan = trial_signature(exe)
        if plan:
            if plan.bases:
                details.append("Isolated card folder " + folder(plan.save_code) if plan.save_code else
                               "WARNING • older roster uses the stock card folder. Test on a spare card.")
            details.append(f"ModSuite test • {plan.count} selector slots • HUD {plan.debug_hud} • Easy AI {plan.easy_ai}")
        else:
            details.append(check_limits(exe))
    else:
        details.append("SLUS_203.62 missing")
    from car_art import CARS, index_end
    from edition_slus import SUPPORTED, texture_read_limit
    if CARS in image.files and image.slus and (plan or digest in SUPPORTED):
        try:
            used, limit = index_end(image.original(CARS)), texture_read_limit(plan)
            state = "fits" if used <= limit else "OVER LIMIT — reapply the roster"
            details.append(f"Car texture index {used:,} / {limit:,} bytes ({state})")
        except ValueError as exc:
            details.append(str(exc))
    pair = {}
    for name in image.files:
        base = PurePosixPath(name).name
        if base in ("GLOBALB.BUN", "GLOBALB.LZC"):
            if base in pair:
                raise ValueError("Ambiguous GLOBALB paths.")
            pair[base] = name
    if len(pair) != 2:
        return "  •  ".join(details + ["GLOBALB pair missing"])
    bun = image.original(pair["GLOBALB.BUN"])
    if bun != decompress_lzc_bytes(image.original(pair["GLOBALB.LZC"])):
        return "  •  ".join(details + ["GLOBALB copies differ"])
    _, cars, _ = _tables(_chunks(bun))
    flags = [_word(row, 0x53c) == 0 for row in cars]
    details.append(f"{len(cars)} GLOBALB cars, {sum(flags)} with eligibility 0")
    ids = tuple(_text(c, 0).decode("ascii", "replace") for c in cars[SLOT:])
    if plan and (len(cars) != plan.count or (hasattr(plan, "ids") and ids != plan.ids)):
        details.append("WARNING • executable and roster disagree")
    elif plan:
        starters, visible = menu_estimate(cars)
        details.append(f"Estimated new player menu {starters}/{visible}")
    if len(cars) > SLOT and not plan:
        details.append(f"{sum(flags[:SLOT])} in first {SLOT}")
    for row in cars[SLOT:]:
        if _text(row, 0):
            details.append(f"{_text(row, 0).decode('ascii', 'replace')} ID {_word(row, 0x534)}, HP flag {row[0xe4]}, eligibility {_word(row, 0x53c)}")
    image.check_source()
    return "  •  ".join(details)


def _copy_entry(source, target, entry):
    for start in range(0, entry.size, BLOCK):
        size = min(BLOCK, entry.size - start)
        chunk = _read(source, entry.offsets[0] + start, size)
        if any(_read(source, offset + start, size) != chunk for offset in entry.offsets[1:]):
            raise ValueError(f"Conflicting mirror data in {entry.path}.")
        target.write(chunk)


def export_files(image, selection, destination: Path, mode: str):
    """Write a new file, ZIP or directory. Validate selections against this image."""
    image.check_source()
    entries = catalog(image)
    items = [entries[k] for k in dict.fromkeys(selection)]
    if not items or mode not in ("file", "zip", "folder") or (mode == "file" and len(items) != 1):
        raise ValueError("Select one file for Save file, or use ZIP or folder for multiple files.")
    if mode == "zip" and destination.suffix.lower() != ".zip":
        raise ValueError("Use a .zip filename.")
    if destination.is_symlink() or destination.exists() or destination.suffix.lower() == ".iso":
        raise ValueError("Choose a new output name. Existing files and ISO images are protected.")
    if len({item.path.casefold() for item in items}) != len(items) or any(not _safe(i.path) for i in items):
        raise ValueError("Unsafe or conflicting export names.")
    with image.source.open("rb") as source:
        if mode == "folder":
            destination.mkdir()
            try:
                for item in items:
                    path = destination / item.path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as target:
                        _copy_entry(source, target, item)
                image.check_source()
            except BaseException:
                shutil.rmtree(destination)
                raise
        else:
            stream = destination.open("xb")
            try:
                with stream:
                    if mode == "zip":
                        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                            for item in items:
                                with archive.open(item.path, "w", force_zip64=item.size >= (1 << 31)) as target:
                                    _copy_entry(source, target, item)
                    else:
                        _copy_entry(source, stream, items[0])
                image.check_source()
            except BaseException:
                destination.unlink(missing_ok=True)
                raise
    return sum(item.size for item in items)
