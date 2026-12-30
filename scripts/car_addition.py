"""Build a separate PS2 geometry pair, car skins, shadows and menu art."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import re
import zipfile

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from m5_edition import _text
from roster import names_for, check_names
from u1bridge import config

PAINTS = {"Bayside blue": (37, 84, 196), "Silver": (185, 193, 205),
          "Midnight": (35, 32, 57), "White": (238, 236, 224),
          "Red": (200, 35, 36), "Yellow": (248, 190, 44)}


@dataclass
class Compiled:
    base: int
    key: str
    raw: bytes
    packed: bytes
    summary: str
    preview: list
    art: dict = field(default_factory=dict)
    pictures: dict = field(default_factory=dict)
    make: str = ""
    skin: int = 0
    fit: config.Fit | None = None
    powertrain: bytes = b''

    def preview_row(self, template):
        row = bytearray(template)
        if self.fit:
            self.fit.apply(row)
        return row


def read_package(path, *, with_config=False):
    """Read the model, optional textures and optional matching config. No installer."""
    def result(geo, tex, cfg=None):
        return (geo, tex, cfg) if with_config else (geo, tex)
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            paths = [(PurePosixPath(z.filename.replace("\\", "/")), z) for z in archive.infolist()]
            matches = [(n, z) for n, z in paths if n.name.upper() == "GEOMETRY.BIN"]
            if len(matches) != 1:
                raise ValueError("Choose a single-car ZIP containing one GEOMETRY.BIN.")
            name, geom = matches[0]
            tex = [z for n, z in paths if n.parent == name.parent and n.name.upper() == "TEXTURES.BIN"]
            if len(tex) > 1 or any(z.file_size > 64 << 20 for z in [geom]+tex):
                raise ValueError("Duplicate textures or source file above 64 MiB.")
            cfg = None
            if with_config:
                configs = [z for n, z in paths if n.suffix.lower() == ".u1car"]
                if len(configs) > 1 or any(z.file_size > config.MAX_FILE for z in configs):
                    raise ValueError("Ambiguous or oversized .u1car. Select a single configuration file.")
                if configs:
                    cfg = config.decode(archive.read(configs[0]))
            return result(archive.read(geom), archive.read(tex[0]) if tex else None, cfg)
    cfg = None
    if path.suffix.lower() == ".u1car":
        cfg = config.load(path)
        options = [d/"GEOMETRY.BIN" for d in (path.parent, path.parent/cfg.model)]
        path = next((p for p in options if p.is_file()), None)
        if path is None:
            raise ValueError("Keep the matching GEOMETRY.BIN beside the config or in its car folder.")
    if path.is_dir():
        path = path / "GEOMETRY.BIN"
    if path.name.upper() != "GEOMETRY.BIN":
        raise ValueError("Select PC Underground 1 GEOMETRY.BIN or a car ZIP.")
    texture = next((f for f in path.parent.iterdir() if f.name.upper() == "TEXTURES.BIN"), None)
    if any(p and p.stat().st_size > 64 << 20 for p in (path, texture)):
        raise ValueError("Source files must be at most 64 MiB each.")
    if with_config and cfg is None:
        configs = [p for p in path.parent.iterdir() if p.suffix.lower() == '.u1car']
        if len(configs) > 1:
            raise ValueError("More than one config. Select the .u1car file directly.")
        cfg = config.load(configs[0]) if configs else None
    return result(path.read_bytes(), texture.read_bytes() if texture else None, cfg)


def template_for(roster, base, key):
    if not re.fullmatch("[A-Z][A-Z0-9_]{0,11}", key) or key in roster.stock or base not in range(64):
        raise ValueError("Select an original template and a unique model ID of 1–12 characters.")
    check_names(roster.disc, names_for(key))
    row = roster.rows[base]
    folder = _text(row, 32).decode("ascii")
    source = _text(row, 64).decode("ascii").replace("\\", "/")
    if source not in roster.disc.files:
        raise ValueError(f"Template geometry {source} unresolved. Choose a different vehicle.")
    from car_art import CARS, FRONT, PACKED
    for f in (CARS, FRONT, PACKED):
        if f not in roster.disc.files:
            raise ValueError(f"Missing {f} in the source ISO. No model was staged.")
    return folder, roster.disc.original(source)


def compile_import(roster, base, key, path, color="Bayside blue", log=print, make="", mode=0):
    folder, template = template_for(roster, base, key)
    try:
        import numpy
        import PIL
        from u1bridge.assemble import build
    except ImportError as exc:
        raise ValueError("Install NumPy and Pillow for model imports. Run INSTALL_MODEL_TOOLS.bat.") from exc
    log("Reading Underground assets…")
    if mode not in range(len(config.MODES)):
        raise ValueError("Select a car data mode.")
    fit, cfg, power = None, None, b''
    if mode == 2:
        model, textures = read_package(path)
    else:
        model, textures, cfg = read_package(path, with_config=True)
    if mode == 1:
        if cfg is None:
            raise ValueError("A matching .u1car is required for powertrain import.")
        if any(s.key == key for s in roster.current):
            raise ValueError("Use Auto to refresh and preserve the current tune. Import a powertrain into a new slot.")
        power = cfg.powertrain()
    if cfg:
        log(f"{cfg.model} • CFG1 v19 • {cfg.wheelbase:.3f} m wheelbase")
        fit = cfg.fit(roster.rows[base])
        make = make or cfg.make
    surface = []
    raw, info, preview = build(model, textures, folder, template, key, PAINTS[color], log, surface=surface, cfg=cfg, fit=fit)
    if fit:
        info = f".u1car • {cfg.wheelbase:.3f} m wheelbase • "+("U1 powertrain" if power else "HP2 tune")+" • "+info
    else:
        info = "HP2 template wheels and tune • "+info
    result = finish(roster, base, folder, key, raw, info, preview, surface[0], make, log)
    result.fit, result.powertrain = fit, power
    return result


def finish(roster, base, folder, key, raw, info, preview, image, make, log, *, paint_clone=False, wheel_image=None):
    from car_art import CARS, FRONT, labels
    from hp2_tpk import HP2TexturePack
    from u1bridge.surface import preview_bank, skin_pair
    from u1bridge.core import read_geometry, write_geometry
    if write_geometry(read_geometry(raw)) != raw:
        raise ValueError("New model failed byte verification.")
    saved = next((s for s in roster.current if s.key == key and s.base == base), None)
    skin = saved.skin if saved else next(iter(roster.skins(base)), None)
    if skin is None:
        raise ValueError("Choose a donor with a selectable paint.")
    make = (make.strip() or _text(roster.rows[base], 192).decode('ascii')).upper()
    if not make.isascii() or not make.isprintable() or len(make) > 31:
        raise ValueError("Use up to 31 ASCII characters for the manufacturer.")
    log("Building car skins, shadows and menu artwork…")
    pack = HP2TexturePack.from_bytes(roster.disc.original(CARS))
    cars = skin_pair(pack, folder, key, skin, image)
    if paint_clone:
        from car_materials import lights
        cars.update(lights(pack, folder, key))
    if wheel_image is not None:
        from u1bridge.surface import wheel_texture
        cars[key+'_TIRE'] = wheel_texture(pack, folder, key, wheel_image)
    menu = labels(roster.disc.original(FRONT), key, make)
    pictures = preview_bank(pack, folder, cars)
    log("Checking the compressed model…")
    packed = build_lzc_bytes(raw)
    if decompress_lzc_bytes(packed) != raw:
        raise ValueError("New geometry compression failed verification.")
    return Compiled(base, key, raw, packed, info, preview, {CARS: cars, FRONT: menu}, pictures, make, skin)
