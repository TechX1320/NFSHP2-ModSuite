"""Additive NTSC-U roster patches for the direct ISO workspace."""
from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
import math
import re
import struct

from direct_iso import SLUS, _atomic
from hp2_profiles import roster_code
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from edition_slus import (MAX_ADDITIONS, RosterPlan, TrialOptions, patch_executable,
                          texture_read_limit, trial_signature, unstage_executable)
from m5_edition import (CAR, PAINT, STRIDE, SLOT, _chunks, _tables, _text, _word,
                        _pair_paths, menu_estimate)
from zzdata_index import nfs_filename_hash, normalize_archive_path


def names_for(key):
    return tuple(f"CARS/{key}/GEOMETRY.{ext}" for ext in ("BIN", "LZC"))


@dataclass(frozen=True)
class Addition:
    base: int
    key: str
    skin: int
    boost: int = 10
    hp: bool = True
    model: str = ""
    keep: int | None = None
    make: str = ""
    clone_of: int | None = None


def _asset_key(name):
    return re.fullmatch(r"CARS/([A-Z0-9_]{1,12})/GEOMETRY\.(?:BIN|LZC)", name)


def check_names(disc, names):
    used = {row.name_hash for row in disc.rows}
    for name in names:
        key = nfs_filename_hash(normalize_archive_path(name))
        if not _asset_key(name) or key in used:
            raise ValueError(f"Invalid or existing model path {name}. Choose a different ID.")
        used.add(key)


def read_assets(disc):
    target = disc.workspace / "roster.assets"
    if not target.is_file() or not target.stat().st_size:
        return {}
    with ZipFile(target) as archive:
        if len(archive.infolist()) > MAX_ADDITIONS * 2 or any(
                not 0 < z.file_size <= 8 << 20 for z in archive.infolist()):
            raise ValueError("Unexpected new geometry files.")
        check_names(disc, archive.namelist())
        return {name: archive.read(name) for name in archive.namelist()}


def _encode_assets(files):
    if not files:
        return b""
    stream = BytesIO()
    with ZipFile(stream, "w") as out:
        for name, data in sorted(files.items()):
            out.writestr(name, data)
    return stream.getvalue()


def _check_assets(rows, files, disc):
    required = set()
    for row in rows[SLOT:]:
        name = _text(row, 64).decode("ascii").replace("\\", "/")
        if name in disc.files:
            continue
        # Some projects do not yet resolve all original locations.
        if any(_text(row, 64) == _text(old, 64) for old in rows[:SLOT]):
            continue
        model = _text(row, 32).decode("ascii")
        raw, packed = names_for(model)
        if name != raw or _text(row, 96).decode("ascii").replace("\\", "/") != packed:
            raise ValueError(f"Model paths for {model} do not match.")
        required.update((raw, packed))
    if required != set(files):
        raise ValueError("Model files and roster disagree. Check the workspace before saving.")


def verify_workspace(disc, changes):
    exe = changes.get(SLUS)
    if exe is None and disc.slus:
        exe = disc.original(SLUS)
    plan = trial_signature(exe) if exe else None
    files = {n: v for n, v in changes.items() if n != SLUS and n not in disc.files}
    if not plan:
        if (disc.workspace / "roster.assets").is_file():
            raw, _ = _pair_paths(disc)
            _, rows, _ = _tables(_chunks(changes[raw] if raw in changes else disc.original(raw)))
            if len(rows) != SLOT:
                raise ValueError("The new slots are missing their selector. Reapply the roster.")
        if files:
            raise ValueError("Added models require a verified expanded selector.")
        return
    raw, _ = _pair_paths(disc)
    _, rows, _ = _tables(_chunks(changes[raw] if raw in changes else disc.original(raw)))
    if len(rows) != plan.count or any(_word(r, 0x534) != i for i, r in enumerate(rows)):
        raise ValueError("The saved selector and GLOBALB slot counts disagree.")
    if plan.bases and roster_code(rows, plan.bases) != plan.save_code:
        raise ValueError("The saved roster lacks its matching isolated save folder. Reapply the wizard.")
    from car_art import CARS, check_limit, verify
    if CARS in changes:
        check_limit(changes[CARS], plan)
    verify(disc, changes, rows)
    if SLUS in changes or files:
        _check_assets(rows, files, disc)


def _padding(count):
    delta = count * (STRIDE + 64)
    pad = (32 - delta) % 128
    return pad, max(0, 4096 - (delta + pad - 32))


def _commit(disc, updates):
    # Preflight every path. A concurrent Car Data sync must never be lost.
    disc.check_source()
    for path, (old, new) in updates.items():
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != old:
            raise RuntimeError(f"{path.name} changed. Reopen the wizard.")
    written = []
    try:
        for path, (old, new) in updates.items():
            if old == new:
                continue
            _atomic(path, new)
            written.append(path)
            if path.read_bytes() != new:
                raise RuntimeError(f"Read-back failed for {path.name}.")
    except Exception:
        for path in reversed(written):
            before = updates[path][0]
            if before is None:
                path.unlink(missing_ok=True)
            else:
                _atomic(path, before)
        raise


class Roster:
    """One consistent snapshot. Keep edited addition rows when appending or removing."""

    def __init__(self, disc):
        if not disc.slus:
            raise ValueError("Open an NTSC-U PS2 image first.")
        self.disc = disc
        self.raw, self.packed = _pair_paths(disc)
        self.previous = {}

        def read(name):
            path = disc.path(name)
            old = path.read_bytes() if path.is_file() else None
            self.previous[path] = old
            return old if old is not None else disc.original(name)

        self.exe, self.plan = unstage_executable(read(SLUS))
        self.bun, self.lzc = read(self.raw), read(self.packed)
        if decompress_lzc_bytes(self.lzc) != self.bun:
            raise ValueError("Save / Sync BUN + LZC before opening the wizard.")
        self.chunks = _chunks(self.bun)
        self.index, self.rows, self.colors = _tables(self.chunks)
        n = len(self.rows) - SLOT
        if n != len(self.plan.bases) or any(_word(r, 0x534) != k for k, r in enumerate(self.rows)):
            raise ValueError("Selector and roster disagree. Start with the original 64-car source.")
        if any(r[0xe5] > 10 for r in self.rows):
            raise ValueError("The menu supports up to ten skins per car.")
        a, b = _padding(n)
        if self.chunks[self.index+2] != (0, bytes(a)):
            raise ValueError("Unsupported vehicle table alignment.")
        self.tail = next((j for j in range(self.index+3, len(self.chunks))
                          if self.chunks[j] == (0, bytes(b))), None)
        if self.tail is None:
            raise ValueError("Missing the expected GLOBALB padding.")
        self.path = disc.workspace / "roster.assets"
        self.previous[self.path] = self.path.read_bytes() if self.path.is_file() else None
        self.assets = read_assets(disc)
        art = disc.workspace / "roster.art"
        self.previous[art] = art.read_bytes() if art.is_file() else None
        for name in ("CARS/TEXTURES.BIN", "FRONTEND/FRONTB.BUN", "FRONTEND/FRONTB.LZC"):
            if name in disc.files:
                path = disc.path(name)
                self.previous[path] = path.read_bytes() if path.is_file() else None
        from car_art import CARS, index_end
        bank = self.previous.get(disc.path(CARS)) if CARS in disc.files else None
        self.texture_bytes = index_end(bank) if self.previous[art] and bank else 0
        self.repair_textures = self.texture_bytes > texture_read_limit(self.plan)
        from car_materials import legacy_paints
        import json
        owned = json.loads(self.previous[art])[CARS] if self.previous[art] else {}
        self.paint_repairs = dict(legacy_paints(self.rows, self.plan.bases, self.assets, owned))
        self.stock = [_text(row, 0).decode("ascii") for row in self.rows[:SLOT]]
        self.paints = [c for c in self.colors if _word(c, 0) < SLOT]
        if [_word(c, 0) for c in self.colors[len(self.paints):]] != list(range(SLOT, SLOT+n)):
            raise ValueError("Expected one paint per added vehicle.")
        self.current = [Addition(base, _text(self.rows[k], 0).decode("ascii"),
                                 self.rows[k][0x544], 0, bool(self.rows[k][0xe4]), keep=k)
                        for k, base in enumerate(self.plan.bases, SLOT)]
        self.starters, self.visible = menu_estimate(self.rows[:SLOT])

    def skins(self, base):
        row = self.rows[base]
        available = row[0x544:0x544+row[0xe5]]
        return {k: _text(c, 8).decode("latin1") for k in available for c in self.paints
                if _word(c, 0) == base and _word(c, 4) == k}

    def _record(self, spec, slot, assets, imports):
        if spec.keep is not None or spec.clone_of is not None:
            old = spec.keep if spec.keep is not None else spec.clone_of
            if not (SLOT <= old < len(self.rows)) or self.plan.bases[old-SLOT] != spec.base:
                raise ValueError("Unknown source slot.")
            if spec.keep is not None and spec not in self.current:
                raise ValueError("Unknown retained addition.")
            row = bytearray(self.rows[old])
            paint = self.colors[len(self.paints)+old-SLOT]
            model = _text(row, 32).decode("ascii")
            update = imports.get(model)
            if update:
                if update.powertrain:
                    raise ValueError("A visual refresh must preserve existing tunes.")
                if (update.key != model or update.base != spec.base or row[0x544] != update.skin
                        or not all(p in self.assets for p in names_for(model))):
                    raise ValueError("Refresh needs the same imported model, template and skin.")
                if update.fit:
                    update.fit.apply(row)
                else:
                    # Geometry was fit back to the template. Restore only the
                    # wheel fields that the U1 mode can have changed.
                    for start in range(288, 416, 32):
                        for a, b in ((start, start+20), (start+24, start+28)):
                            row[a:b] = self.rows[spec.base][a:b]
                row[0xc0:0xe0] = update.make.encode("ascii").ljust(32, b"\0")
            for i, name in enumerate(names_for(model)):
                if name in self.assets:
                    assets[name] = (update.raw, update.packed)[i] if update else self.assets[name]
        else:
            if spec.skin not in self.skins(spec.base):
                raise ValueError(f"Choose a valid paint for {spec.key}.")
            row = bytearray(self.rows[spec.base])
            paint = next(c for c in self.paints if _word(c, 0) == spec.base and _word(c, 4) == spec.skin)
        if spec.keep is None:
            row[:32] = spec.key.encode("ascii").ljust(32, b"\0")
            row[0xe4:0xe6] = bytes((int(spec.hp), 1))
            row[0x520:0x534] = bytes(20)
            # Free-selection road entry even when the template was traffic or police.
            struct.pack_into("<III", row, 0x538, 0, 0, 3)
            row[0x544:0x554] = bytes([spec.skin]) + bytes(15)
            struct.pack_into("<I", row, 0x554, 1)  # one-based selection in a one-paint list
            bundle = imports.get(spec.model)
            if bundle:
                if bundle.fit:
                    bundle.fit.apply(row)
                if bundle.powertrain:
                    if len(bundle.powertrain) != 116:
                        raise ValueError("Invalid U1 engine and gearbox record.")
                    row[624:740] = bundle.powertrain
            if type(spec.boost) is not int or not 0 <= spec.boost <= 100:
                raise ValueError("Use a whole power increase from 0 to 100%.")
            # Scale the first nine samples. Preserve the last three as in the retail Corvette HP pair.
            for offset in range(0x2c0, 0x2e4, 4):
                v = struct.unpack_from("<f", row, offset)[0]
                if not math.isfinite(v):
                    raise ValueError("Invalid power curve.")
                struct.pack_into("<f", row, offset, v * (1 + spec.boost / 100))
            if spec.model:
                if spec.model not in imports:
                    raise ValueError("The import needs its own compiled model.")
                bundle = imports[spec.model]
                if bundle.base != spec.base or bundle.key != spec.model:
                    raise ValueError("The model template changed. Compile it again.")
                paths = names_for(spec.model)
                check_names(self.disc, paths)
                for name, data in zip(paths, (bundle.raw, bundle.packed)):
                    assets[name] = data
                row[32:64] = spec.model.encode("ascii").ljust(32, b"\0")
                for i, name in enumerate(paths, 2):
                    row[32*i:32*(i+1)] = name.replace("/", "\\").encode().ljust(32, b"\0")
                if spec.make:
                    row[0xc0:0xe0] = spec.make.encode("ascii")[:31].ljust(32, b"\0")
        struct.pack_into("<I", row, 0x534, slot)
        return bytes(row), struct.pack("<I", slot) + paint[4:]

    def apply(self, specs, hud=False, easy=False, imports=None):
        plan = RosterPlan(tuple(s.base for s in specs), hud, easy)
        ids = set(self.stock)
        rows, paints, assets = self.rows[:SLOT], self.paints.copy(), {}
        for k, spec in enumerate(specs, SLOT):
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,11}", spec.key) or spec.key in ids:
                raise ValueError(f"Choose a unique ID (1–12 uppercase letters, digits or underscores): {spec.key}")
            ids.add(spec.key)
            row, color = self._record(spec, k, assets, imports or {})
            rows.append(row)
            paints.append(color)
        from car_materials import update_mesh
        for key, base in self.paint_repairs.items():
            raw_path, packed_path = names_for(key)
            if raw_path in assets and key not in (imports or {}):
                assets[raw_path] = update_mesh(assets[raw_path], base, key)
                assets[packed_path] = build_lzc_bytes(assets[raw_path])
        _check_assets(rows, assets, self.disc)
        for name, data in assets.items():
            if name.endswith(".LZC") and decompress_lzc_bytes(data) != assets[name[:-3]+"BIN"]:
                raise ValueError("Imported geometry pair does not match.")
        i, chunks = self.index, self.chunks.copy()
        chunks[i] = CAR, b"\x11"*8 + b"".join(rows)
        chunks[i+1] = PAINT, b"".join(paints)
        first, tail = _padding(len(specs))
        chunks[i+2] = 0, bytes(first)
        chunks[self.tail] = 0, bytes(tail)
        bun = b"".join(struct.pack("<II", tag, len(body))+body for tag, body in chunks)
        if _tables(_chunks(bun))[1:] != (rows, paints):
            raise ValueError("Expanded roster failed verification.")
        lzc = self.lzc if bun == self.bun else build_lzc_bytes(bun, template=self.lzc)
        if bun == self.disc.original(self.raw) and decompress_lzc_bytes(self.disc.original(self.packed)) == bun:
            lzc = self.disc.original(self.packed)
        if decompress_lzc_bytes(lzc) != bun:
            raise ValueError("GLOBALB compression failed verification.")
        from car_art import CARS, check_limit, index_end, stage
        artwork = stage(self, rows, imports or {})
        bank = artwork.get(self.disc.path(CARS)) if CARS in self.disc.files else None
        used = index_end(bank) if bank is not None else 0
        if specs and used > texture_read_limit(plan):
            plan = replace(plan, large_textures=True)
        if bank is not None:
            check_limit(bank, plan)
        # Keep the exact, already play-tested BMW runtime when applicable.
        if (not plan.large_textures and plan.bases in ((19,), (20,), (19, 20)) and
                tuple(s.key for s in specs) == TrialOptions(plan.bases).ids):
            plan = TrialOptions(plan.bases, 0, hud, easy)
        plan = replace(plan, save_code=roster_code(rows, plan.bases))
        slus = patch_executable(self.exe, plan)
        if specs or hud or easy:
            check = trial_signature(slus)
            if (not check or texture_read_limit(check) != texture_read_limit(plan) or
                    (check.bases, check.debug_hud, check.easy_ai, check.save_code) !=
                    (plan.bases, hud, easy, plan.save_code)):
                raise ValueError("Expanded selector verification failed.")
        changes = {self.disc.path(self.raw): bun, self.disc.path(self.packed): lzc,
                   self.disc.path(SLUS): slus, self.path: _encode_assets(assets)}
        changes.update(artwork)
        _commit(self.disc, {p: (self.previous[p], value) for p, value in changes.items()})
        self.texture_status = (f"Car texture index {used:,} / {texture_read_limit(plan):,} bytes"
                               if used and specs else "")
        return len(rows), menu_estimate(rows)
