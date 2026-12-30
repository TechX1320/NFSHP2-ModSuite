"""Build a separate PS2 car geometry pair, never editing the donor archive.

The stock PC assembly is fitted to the existing HP2 wheelbase and bounding
box. Sampled colors use the game's global GREYMAP material so these imports
do not overwrite another car's skins or require a larger shared texture bank.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import zipfile

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from m5_edition import _text
from roster import names_for, check_names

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


def read_package(path):
    """Read only the two data files. No archive extraction or executable launch."""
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
            return archive.read(geom), archive.read(tex[0]) if tex else None
    if path.is_dir():
        path = path / "GEOMETRY.BIN"
    if path.name.upper() != "GEOMETRY.BIN":
        raise ValueError("Select PC Underground 1 GEOMETRY.BIN or a car ZIP.")
    texture = next((f for f in path.parent.iterdir() if f.name.upper() == "TEXTURES.BIN"), None)
    if any(p and p.stat().st_size > 64 << 20 for p in (path, texture)):
        raise ValueError("Source files must be at most 64 MiB each.")
    return path.read_bytes(), texture.read_bytes() if texture else None


def compile_import(roster, base, key, path, color="Bayside blue", log=print):
    if not re.fullmatch("[A-Z][A-Z0-9_]{0,11}", key) or key in roster.stock or base not in range(64):
        raise ValueError("Select an original template and a unique model ID of 1–12 characters.")
    check_names(roster.disc, names_for(key))
    row = roster.rows[base]
    folder = _text(row, 32).decode("ascii")
    source = _text(row, 64).decode("ascii").replace("\\", "/")
    if source not in roster.disc.files:
        raise ValueError(f"Template geometry {source} unresolved. Choose a different vehicle.")
    try:
        import numpy
        import PIL
        from u1bridge.assemble import build
    except ImportError as exc:
        raise ValueError("Install NumPy and Pillow for model imports. Run INSTALL_MODEL_TOOLS.bat.") from exc
    log("Reading Underground assets…")
    model, textures = read_package(path)
    template = roster.disc.original(source)
    raw, info, preview = build(model, textures, folder, template, key, PAINTS[color], log)
    log("Checking the compressed model…")
    packed = build_lzc_bytes(raw)
    if decompress_lzc_bytes(packed) != raw:
        raise ValueError("New geometry compression failed verification.")
    return Compiled(base, key, raw, packed, info, preview)
