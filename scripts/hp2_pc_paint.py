"""Read HP2 PC BIGF / SHPI paint data, remap supported designs to PS2 UVs."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import struct
import zipfile

# Only templates measured against PS2 solid UVs are allowed to write.
TARGETS = {'m5': (19, 'BMWM5', 8), 'xkr': (27, 'JAGUAR', 4)}


@dataclass(frozen=True)
class Design:
    car: str
    name: str
    fsh: bytes
    color: tuple | None
    title: str
    model: object = None

    @property
    def label(self):
        kind = 'Patrol' if self.name == 'skincop' else self.title
        if self.model:
            return f'3D • {self.model.key} / {self.name} {kind}'
        status = '' if self.car in TARGETS else '   (view only)'
        return f'{self.car.upper()}   /   {self.name}   {kind}{status}'

    def decode(self):
        return image_from_fsh(self.fsh, 'skin')


def image_from_fsh(b, name):
    from u1bridge.donor import DonorTexture
    from PIL import Image
    if len(b) < 48 or b[:4] != b'SHPI':
        raise ValueError("Expected a PC SHPI texture.")
    count = struct.unpack_from('<I', b, 8)[0] or 1
    if count > 64 or 16+8*count > len(b):
        raise ValueError("Invalid PC image table.")
    offsets = [struct.unpack_from('<I', b, i+4)[0] for i in range(16, 16+count*8, 8)
               if b[i:i+4] == name.encode('ascii')]
    if len(offsets) != 1:
        raise ValueError(f"Expected one {name} texture.")
    pos = offsets[0]
    if pos < 16+8*count or pos+16 > len(b) or b[pos] != 0x61:
        raise ValueError("Only PC DXT3 textures are supported.")
    w, h = struct.unpack_from('<HH', b, pos+4)
    if w != h or w not in (128,256,512,1024) or pos+16+w*h > len(b):
        raise ValueError("Invalid PC texture dimensions or pixels.")
    tex = DonorTexture(name, 0, w, h, int.from_bytes(b'DXT3', 'little'), 0, b[pos+16:pos+16+w*h])
    return Image.fromarray(tex.rgba()[:, :, :3])


def _members(b):
    if len(b) < 16 or b[:4] != b'BIGF':
        raise ValueError("Expected a PC BIGF archive.")
    count, offset = struct.unpack_from('>II', b, 8)
    if count > 128 or not 16 <= offset <= len(b):
        raise ValueError("Invalid BIGF directory.")
    cursor = 16
    seen = set()
    total = 0
    for _ in range(count):
        end = b.find(b'\0', cursor+8, offset+1)
        if end < 0:
            raise ValueError("Truncated BIGF directory.")
        start, size = struct.unpack_from('>II', b, cursor)
        name = b[cursor+8:end].decode('ascii').lower()
        cursor = end+1
        total += size
        if start < offset or start+size > len(b) or total > len(b)-offset:
            raise ValueError("PC data extends past the BIGF archive.")
        if name in seen:
            raise ValueError("Duplicate BIGF entry.")
        seen.add(name)
        yield name, b[start:start+size]


def _files(b):
    for name, data in _members(b):
        if re.fullmatch('skin(?:[0-9]{2}|cop|hp)[.]fsh', name):
            yield name[:-4], data


def _paints(ini):
    sections = re.split(r'(?im)^\s*\[(skin\w+)\]', ini)
    for key, text in zip(sections[1::2], sections[2::2]):
        fields = dict(re.findall(r'(?im)^\s*(\w+)\s*=\s*([\w-]+)', text.lower()))
        rgb = None
        for names in (('paintr', 'paintg', 'paintb'), ('specular_red', 'specular_green', 'specular_blue')):
            if all(fields.get(k, '').isdigit() and int(fields[k]) <= 255 for k in names):
                rgb = tuple(int(fields[k]) for k in names)
                break
        yield key.lower(), (rgb, fields.get('color_id', '').title())


def catalog(path):
    """Read model and skin data in memory without installing the mod."""
    out, files, size = [], {}, 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            p = PurePosixPath(info.filename.replace('\\', '/').lower())
            if p.name not in ('skin.viv', 'vehicle.ini', 'car.viv', 'geomdata.ini'):
                continue
            size += info.file_size
            if (p in files or size > 128 << 20 or
                    info.file_size > (32 << 20 if p.name.endswith('.viv') else 1 << 20)):
                raise ValueError("Duplicate or oversized PC mod files.")
            files[p] = info
        for p, info in files.items():
            if p.name != 'skin.viv':
                continue
            ini = files.get(p.with_name('vehicle.ini'))
            text = z.read(ini).decode('latin1') if ini else ''
            paints = dict(_paints(text))
            obj = files.get(p.with_name('car.viv'))
            geom = files.get(p.with_name('geomdata.ini'))
            model = None
            if obj and geom:
                from hp2_pc_model import source
                model = source(z.read(obj), z.read(geom).decode('latin1'), text)
            elif obj and p.parent.name not in TARGETS:
                raise ValueError("Include geomdata.ini beside car.viv and skin.viv.")
            for name, fsh in _files(z.read(info)):
                color, title = paints.get(name, (None, ''))
                if model:
                    out.append(Design(p.parent.name, name, fsh, color, title, model))
                if not model or p.parent.name in TARGETS:
                    out.append(Design(p.parent.name, name, fsh, color, title))
    if not out:
        raise ValueError("Choose a PC ZIP containing skin.viv. Full models also need car.viv and geomdata.ini.")
    return sorted(out, key=lambda d: (d.car not in TARGETS, d.model is not None, d.car, d.name != ('skin02' if d.model else 'skincop'), d.name))


def adapt(design, pack):
    import numpy as np
    from PIL import Image
    _, base, number = TARGETS[design.car]
    source = design.decode()
    e = next(e for e in pack.entries if e.name == f'{base}_SKIN{number}')
    if (e.width, e.height) != (512, 320) or source.size != (512, 512):
        raise ValueError("Unsupported PC or PS2 paint layout.")
    indices = np.asarray(pack.decode_indices(e)).reshape(320, 512)
    body = indices == np.bincount(indices.ravel()).argmax()
    if body.mean() < .65:
        raise ValueError("Could not isolate this template's body paint.")
    pixels = np.array(pack.current_palette(e), np.uint8)[indices, :3]
    if design.name == 'skincop':
        # Native sides share a mirrored texture. Transfer the doors, not the
        # PC wheels, glass, lamp, trunk and engine islands around them.
        pixels[body] = (12, 14, 19)
        if design.car == 'm5':
            doors = source.crop((156, 73, 363, 159)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            box = (155, 100, 365, 160)
            pixels[:66][body[:66]] = (125, 125, 128)
        else:
            doors = source.crop((226, 186, 405, 274))
            box = (181, 99, 320, 166)
        x, y, r, b = box
        patch = np.asarray(doors.resize((r-x, b-y), Image.Resampling.LANCZOS))
        region = body[y:b, x:r]
        pixels[y:b, x:r][region] = (patch[region]*.65).astype(np.uint8)
        # Keep the small gold crest when reducing the monochrome majority.
        fixed = Image.new("P", (1, 1))
        palette = [(i, i, i) for i in (0, 8, 16, 26, 36, 54, 75, 100, 125, 146, 166)]
        palette += [(11, 14, 20), (115, 79, 18), (162, 131, 20), (70, 51, 17), (160, 28, 14)]
        fixed.putpalette([c for color in palette for c in color]+[0]*720)
        return Image.fromarray(pixels).quantize(palette=fixed, dither=Image.Dither.NONE)
    else:
        if design.color is None:
            raise ValueError("This PC design has no paint swatch in vehicle.ini.")
        pixels[body] = np.maximum(6, np.rint(np.asarray(design.color)*.56))
    return Image.fromarray(pixels).quantize(16, dither=Image.Dither.NONE)


def compile_paint(roster, design, key, log=print):
    if design.car not in TARGETS:
        raise ValueError("Only M5 and XKR have calibrated PS2 paint layouts.")
    from car_addition import template_for, finish
    from car_art import CARS
    from hp2_tpk import HP2TexturePack
    from u1bridge import core
    from u1bridge.assemble import _rename, _preview
    from u1bridge.surface import bind_skins
    base, expected, _ = TARGETS[design.car]
    folder, raw = template_for(roster, base, key)
    geo = core.read_geometry(raw)
    if expected != folder or core.write_geometry(geo) != raw:
        raise ValueError("PS2 model does not match the paint profile.")
    log("Matching the PC paint to PS2 body panels…")
    image = adapt(design, HP2TexturePack.from_bytes(roster.disc.original(CARS)))
    bind_skins(geo, folder, key)
    from car_materials import bind_parts
    bind_parts(geo, folder, key)
    _rename(geo, folder, key)
    result = core.write_geometry(geo)
    if len(result) != len(raw):
        raise ValueError("Unexpected geometry size after paint remap.")
    return finish(roster, base, folder, key, result, design.label+' • PS2 road car',
                  _preview(geo, key), image, '', log, paint_clone=True)
