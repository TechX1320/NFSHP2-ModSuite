"""Append private car textures to retail packs without moving any original UVs.

Only the record table and chunk sizes change before the retail pixel stream.
Offsets are relative to its aligned start. Keep ownership outside the ISO so
removing the last model can restore even the original compressed FRONTB.
"""
from dataclasses import dataclass
import json
import struct

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from hp2_tpk import (HP2_MAIN_MAGIC, HP2_INFO_MAGIC, HP2_INDEX_MAGIC, HP2_DATA_MAGIC, HP2_RECORD_SIZE,
                     HP2TexturePack, pack_4bit_indices, swizzle_clut8)
from m5_edition import _chunks, _text
from u1bridge.core import bhash
from car_materials import texture_name, lights

CARS = "CARS/TEXTURES.BIN"
FRONT = "FRONTEND/FRONTB.BUN"
PACKED = "FRONTEND/FRONTB.LZC"


def index_end(data):
    """Last byte (exclusive) required by HP2's streaming index reader."""
    if len(data) < 108:
        raise ValueError("Truncated car texture header.")
    main, length, info, header = struct.unpack_from("<4I", data)
    tag, size = struct.unpack_from("<II", data, 100)
    if (main != HP2_MAIN_MAGIC or info != HP2_INFO_MAGIC or header != 84 or
            tag != HP2_INDEX_MAGIC or not size or size % HP2_RECORD_SIZE or
            116+size > length+8 or length+8 > len(data)):
        raise ValueError("Unexpected car texture table. Reopen the original NTSC-U workspace.")
    return 108+size


def check_limit(data, plan):
    from edition_slus import texture_read_limit
    needed, limit = index_end(data), texture_read_limit(plan)
    if needed > limit:
        raise ValueError(f"Car texture index needs {needed:,} bytes but this executable reads {limit:,}. "
                         "Open Mods → NFS Edition wizard and Apply to workspace before saving. "
                         "If the table still exceeds the limit, remove an imported model.")


@dataclass(frozen=True)
class Picture:
    record: bytes
    image: bytes
    palette: bytes

    @property
    def name(self):
        return texture_name(self.record)

    def named(self, name):
        if not 0 < len(name) <= 32:
            raise ValueError(f"Texture name too long for PS2: {name}")
        r = bytearray(self.record)
        r[8:32] = name.encode('ascii')[:23].ljust(24, b'\0')
        struct.pack_into('<I', r, 32, bhash(name))
        if texture_name(r) != name:
            raise ValueError(f"Unsupported long texture name {name}.")
        return Picture(bytes(r), self.image, self.palette)


def read_picture(pack, e):
    return Picture(e.raw_record, bytes(pack.data[pack.image_slice(e)]),
                   bytes(pack.data[pack.palette_slice(e)]))


def indexed(template, name, image, palette):
    """Encode an indexed PIL image with native GS alpha values (0..128)."""
    w, h = struct.unpack_from('<HH', template.record, 36)
    depth = template.record[40]
    if (template.record[0x55] or image.size != (w, h) or image.mode != 'P'
            or depth not in (4, 8) or image.getextrema()[1] >= 1 << depth):
        raise ValueError(f"Unsupported indexed image layout for {name}.")
    pixels = image.tobytes()
    if depth == 4:
        pixels = bytes(pack_4bit_indices(pixels))
    clut = bytes(c for color in palette for c in color).ljust(4 << depth, b'\0')
    if depth == 8:
        clut = swizzle_clut8(clut)
    if (len(pixels), len(clut)) != (len(template.image), len(template.palette)):
        raise ValueError(f"Unexpected texture size for {name}.")
    return Picture(template.record, pixels, clut).named(name)


def _locate(data):
    offset = 0
    for tag, body in _chunks(data):
        end = offset + 8 + len(body)
        if tag == HP2_MAIN_MAGIC:
            if offset % 128 or end % 128:
                raise ValueError("Unsupported PS2 texture pack alignment.")
            return offset, end, HP2TexturePack.from_bytes(data[offset:end])
        offset = end
    raise ValueError("Missing PS2 texture pack.")


def _pack(header, records, payload):
    result = bytearray(header[:104])
    result.extend(struct.pack('<I', len(records)))
    result.extend(records)
    pad = -(len(result)+8) % 128
    result.extend(struct.pack('<II', HP2_DATA_MAGIC, pad+len(payload)))
    result.extend(b'\x11' * pad)
    result.extend(payload)
    struct.pack_into('<I', result, 4, len(result)-8)
    return bytes(result)


def rebuild(original, current, owned, additions):
    """Strip our previous suffix, keeping edits to retail images and palettes."""
    start, end, pack = _locate(current)
    _, _, base = _locate(original)
    n = len(base.entries)
    if (pack.data[8:100] != base.data[8:100] or
            [e.name_hash for e in pack.entries[:n]] != [e.name_hash for e in base.entries] or
            [texture_name(e.raw_record) for e in pack.entries[n:]] != owned):
        raise ValueError("Texture table changed outside the wizard. Reopen the original source workspace.")
    length = len(base.data)-base.data_start
    records = bytearray(pack.data[108:108+n*HP2_RECORD_SIZE])
    pixels = bytearray(pack.data[pack.data_start:pack.data_start+length])
    if len(pixels) != length or _pack(base.data, base.data[108:108+n*HP2_RECORD_SIZE],
                                      base.data[base.data_start:]) != bytes(base.data):
        raise ValueError("Unsupported original texture padding.")
    hashes = {e.name_hash for e in base.entries}
    offsets = {}
    def store(block):
        if block not in offsets:
            offsets[block] = len(pixels)
            pixels.extend(block)
            pixels.extend(bytes(-len(pixels) % 128))
        return offsets[block]

    for art in additions:
        if (bhash(art.name) in hashes or len(art.record) != HP2_RECORD_SIZE or
                struct.unpack_from('<II', art.record, 56) != (len(art.image), len(art.palette))):
            raise ValueError(f"Duplicate or invalid texture {art.name}. Choose another model ID.")
        hashes.add(bhash(art.name))
        record = bytearray(art.record)
        struct.pack_into('<II', record, 48, store(art.image), store(art.palette))
        records.extend(record)
    blob = _pack(pack.data, records, pixels)
    check = HP2TexturePack.from_bytes(blob)
    if bytes(check.data[check.data_start:check.data_start+length]) != pixels[:length]:
        raise ValueError("Retail texture data changed during relocation.")
    for e, art in zip(check.entries[n:], additions):
        got = read_picture(check, e)
        if got.name != art.name or got.image != art.image or got.palette != art.palette:
            raise ValueError(f"Image read-back failed for {art.name}.")
    return current[:start]+blob+current[end:]


def _label(template, name, title, subtitle=None):
    from PIL import Image, ImageDraw, ImageFont
    w, h = struct.unpack_from('<HH', template.record, 36)
    logo = subtitle is not None
    img = Image.new("P", (w, h), 0 if logo else 1)
    draw = ImageDraw.Draw(img)
    def line(text, x, y, size, limit):
        while size >= 7:
            for face in ("arialbd.ttf", "DejaVuSans-Bold.ttf"):
                try:
                    font = ImageFont.truetype(face, size)
                    break
                except OSError:
                    pass
            else:
                font = ImageFont.load_default()
            if draw.textlength(text, font=font) <= limit:
                break
            size -= 1
        draw.text((x, y), text, fill=2, font=font)
    if logo:
        line(title, 6, 0, 21, 234)
        draw.rectangle((6, 28, 83, 31), fill=3)
        line(subtitle, 3, 32, 37, 245)
    else:
        draw.rectangle((0, 0, w-1, h-1), outline=3, width=2)
        line(title, 4, 10, 15, w-8)
    return indexed(template, name, img, [(0, 0, 0, 0), (14, 29, 49, 127),
                                         (239, 245, 251, 110), (50, 200, 214, 127)])


def labels(front, key, make):
    _, _, pack = _locate(front)
    entries = {e.name: e for e in pack.entries}
    logo = "CARLOGO_"+key
    out = {}
    if logo not in entries:
        out[logo] = _label(read_picture(pack, entries['CARLOGO_BMWM5']), logo, make, key)
    badge = "THUMBNAIL_"+make
    if make and len(badge) < 24 and badge not in entries:
        out[badge] = _label(read_picture(pack, entries['THUMBNAIL_BMW']), badge, make)
    return out


def stage(roster, rows, imports):
    """Include both texture banks and ownership in the roster transaction."""
    disc = roster.disc
    path = disc.workspace / 'roster.art'
    previous = roster.previous[path]
    manifest = json.loads(previous) if previous else {}
    if not manifest and not any(getattr(b, 'art', None) for b in imports.values()):
        return {}
    updates, catalog = {}, {}
    def read(name):
        dest = disc.path(name)
        before = roster.previous[dest]
        return before if before is not None else disc.original(name)

    for name in (CARS, FRONT):
        current = read(name)
        original = disc.original(name)
        _, _, pack = _locate(current)
        owned = manifest.get(name, {})
        entries = {texture_name(e.raw_record): e for e in pack.entries}
        wanted, owners = {}, {}
        for row in rows[64:]:
            model = _text(row, 32).decode('ascii')
            key = _text(row, 0).decode('ascii')
            bundle = imports.get(model)
            if bundle and bundle.art:
                art = bundle.art[name]
            else:
                art = {s: read_picture(pack, entries[s]) for s, models in owned.items() if model in models}
            if name == CARS and model in roster.paint_repairs and not bundle:
                art.update(lights(pack, roster.paint_repairs[model], model))
            for s, pic in art.items():
                if s.startswith('CARLOGO_') and s != 'CARLOGO_'+model:
                    continue
                wanted[s] = pic
                owners.setdefault(s, set()).add(model)
            logo = 'CARLOGO_'+model
            if name == FRONT and model != key and logo in art:
                twin = 'CARLOGO_'+key
                wanted[twin] = art[logo].named(twin)
                owners[twin] = {model}
        # Stable ownership order, also when two cars share a manufacturer.
        catalog[name] = {s: sorted(owners[s]) for s in sorted(wanted)}
        result = rebuild(original, current, list(owned), [wanted[s] for s in catalog[name]])
        updates[disc.path(name)] = result
        if name == FRONT and result != current:
            packed = read(PACKED)
            if decompress_lzc_bytes(packed) != current:
                raise ValueError("Synchronize FRONTB.BUN and FRONTB.LZC first.")
            compressed = disc.original(PACKED) if result == original else build_lzc_bytes(
                result, template=packed, max_chain=16)
            if decompress_lzc_bytes(compressed) != result:
                raise ValueError("Menu artwork compression failed verification.")
            updates[disc.path(PACKED)] = compressed
    updates[path] = json.dumps(catalog).encode() if any(catalog.values()) else b''
    return updates


def verify(disc, changes, rows):
    """A missing or externally reset bank must not yield a successful save."""
    marker = disc.workspace / 'roster.art'
    if not marker.is_file() or not marker.stat().st_size:
        return
    manifest = json.loads(marker.read_bytes())
    for path in (CARS, FRONT):
        if path == FRONT and not manifest[FRONT]:
            continue  # A matching retail logo needed no new frontend records.
        if path not in changes:
            raise ValueError(f"Missing staged {path}. Reapply the car wizard.")
        entries = _locate(changes[path])[2].entries
        names = {texture_name(e.raw_record) for e in entries
                 if e.name_hash == bhash(texture_name(e.raw_record))}
        missing = set(manifest[path]) - names
        if missing:
            raise ValueError(f"Missing artwork in {path}: {', '.join(sorted(missing))}")
        if path == CARS:
            for row in rows[64:]:
                model = _text(row, 32).decode('ascii')
                if model+'_SKIN1' in manifest[CARS]:
                    for number in (1, row[0x544]):
                        if any(f'{model}_SKIN{number}{suffix}' not in names for suffix in ('', 'B')):
                            raise ValueError(f"Missing distance or selected paint for {model}.")
