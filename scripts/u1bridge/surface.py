"""Allocate opaque, gloss-compatible PS2 skins and retain the source UVs."""
import numpy as np
from PIL import Image
from . import core
from car_art import read_picture, indexed


def skin_pair(pack, base, key, number, image):
    entries = {e.name: e for e in pack.entries}
    result = {}
    for suffix in ('', 'B'):
        src = base+'_SKIN1'+suffix
        if src not in entries:
            raise ValueError(f"Missing {src}. Choose another visual template.")
        e = entries[src]
        template = read_picture(pack, e)
        if e.compression_type != 4 or e.swizzled or e.mip_tail_size or any(template.record[64:68]):
            raise ValueError(f"{src} is not a supported independent linear 4-bit skin. Try BMWM5.")
        palette = np.array(image.getpalette()[:48], dtype=np.uint8).reshape(-1, 3)
        clut = [(*c, 127) for c in palette.tolist()]
        small = image.resize((e.width, e.height), Image.Resampling.NEAREST)
        for i in sorted({1, number}):
            name = f"{key}_SKIN{i}{suffix}"
            result[name] = indexed(template, name, small, clut)
    # The showroom and the track look up these textures by the new model name.
    for suffix in ('_SHADOWFE', '_SHADOWIG', '_TIRE', '_WHEEL_BLUR'):
        if base+suffix in entries:
            pic = read_picture(pack, entries[base+suffix])
            if not any(pic.record[64:68]):
                result[key+suffix] = pic.named(key+suffix)
    return result


def wheel_texture(pack, base, key, image):
    from car_art import Picture
    template = next((e for e in pack.entries if e.name == base+'_TIRE'), None)
    if not template or template.compression_type != 4 or template.mip_tail_size:
        raise ValueError("Choose a template with an independent 4-bit tire, such as BMWM5.")
    size = template.width, template.height
    from .tires import wheel_page
    mapped = wheel_page(image).resize(size, Image.Resampling.NEAREST)
    pixels = pack._encode_indexed_level(template, mapped.tobytes(), *size)
    rgb = np.asarray(mapped.getpalette()[:48], np.uint8).reshape(-1, 3)
    palette = b''.join(bytes(c)+bytes([127]) for c in rgb).ljust(64, b'\0')
    return Picture(template.raw_record, pixels, palette).named(key+'_TIRE')


def preview_bank(pack, base, art):
    """Decode exactly the quantized pixels the new model will reference."""
    result = {}
    for e in pack.entries:
        if e.name.startswith(base+'_') and '_SKIN' not in e.name and e.editable:
            result[e.name_hash] = np.frombuffer(pack.decode_rgba(e), np.uint8).reshape(e.height, e.width, 4)
    # Use the actual private hashes, including swizzled rims and light aliases.
    from car_materials import PARTS
    from hp2_tpk import unswizzle_psmt4_indices
    for name, pic in art.items():
        if name.endswith('_SKIN1') or (name.endswith(PARTS) and pic.record[40] == 4):
            from hp2_tpk import unpack_4bit_indices
            import struct
            w, h = struct.unpack_from('<HH', pic.record, 36)
            pixels = (unswizzle_psmt4_indices(pic.image, w, h) if pic.record[0x55]
                      else unpack_4bit_indices(pic.image, w*h))
            ids = np.asarray(pixels).reshape(h, w)
            result[core.bhash(name)] = np.frombuffer(pic.palette, np.uint8).reshape(-1, 4)[ids]
    for prefix in ('_HEADLIGHT', '_BRAKELIGHT'):
        for s in art:
            if s.endswith(prefix) and core.bhash(s) in result:
                for suffix in ('_LEFT', '_RIGHT'):
                    result.setdefault(core.bhash(s+suffix), result[core.bhash(s)])
    return result


class Atlas:
    # Top 256 rows hold six source maps. Keep flat swatches well away from
    # other materials, including on the 120 x 80 distant texture.
    def __init__(self, name, textures, paint):
        self.paint = core.bhash(name+'_SKIN1')
        swatches = [paint, (31, 49, 68), (23, 24, 28), (171, 180, 190),
                    (190, 22, 27), (220, 234, 245), (63, 66, 73), (111, 119, 132)]
        palette = swatches+[(7, 9, 12), (38, 39, 44), (82, 85, 89), (245, 242, 232),
                            (142, 144, 150), (245, 86, 47), (100, 11, 17), (206, 141, 54)]
        flat = [v for c in palette for v in c]
        canvas = Image.new('RGB', (512, 320), swatches[2])
        self.tiles = {}
        preferred = [core.bhash(name+'_'+s) for s in
                     ('TIRE', 'SIDELIGHT', 'INTERIOR', 'BADGING', 'BADGING_EU', 'LOGO')]
        keys = sorted(textures, key=lambda k: preferred.index(k) if k in preferred else 99)
        for h, (x, y, w) in zip(keys, [(0, 0, 256), (256, 0, 128), (384, 0, 128),
                                      (256, 128, 128), (384, 128, 64), (448, 128, 64)]):
            data = Image.fromarray(textures[h][:, :, :3]).resize((w, w), Image.Resampling.LANCZOS)
            canvas.paste(data, (x, y))
            self.tiles[h] = (x, y, w)
        pal = Image.new('P', (1, 1))
        pal.putpalette(flat + flat[:3]*240)
        self.image = canvas.quantize(palette=pal, dither=Image.Dither.NONE)
        for i in range(8):
            self.image.paste(i, (64*i, 256, 64*i+64, 320))

    @staticmethod
    def swatch(index):
        return ((index+.5)/8, .90)

    def attributes(self, p, mat, wheel, glass):
        n, h = p.name.upper(), mat.texture
        shade = np.ones_like(p.pos, dtype=float)
        if p.colour is not None:
            shade *= np.clip(p.colour[:, :3], .35, 1)
        if h in self.tiles and p.uv is not None:
            if not np.isfinite(p.uv).all():
                raise ValueError(f"Invalid UVs on {n}.")
            x, y, w = self.tiles[h]
            uv = p.uv.astype(float)
            uv = np.where((uv < -.001) | (uv > 1.001), uv % 1, uv.clip(0, 1))
            st = (uv * (w-4) + (x+2, y+2)) / (512, 320)
        else:
            if h == self.paint:
                index = 0
            elif glass and 'LIGHT' not in n:
                index = 1
            elif wheel:
                radius = np.linalg.norm(p.pos[:, [0, 2]], axis=1)
                index = 3
                shade[radius > radius.max()*.77] *= .14
            elif 'BRAKELIGHT' in n:
                index = 4
            elif 'HEADLIGHT' in n:
                index = 5
            elif 'EXHAUST' in n or h == core.bhash('CHROME'):
                index = 7
            else:
                index = 2
            st = np.tile(self.swatch(index), (len(shade), 1))
        return np.column_stack((shade * (16/31), st))


def bind_skins(geo, base, key, mirrors=False):
    for s in geo.solids():
        old = core.bhash(base+'_SKIN1')
        if old not in s.textures:
            continue
        s.textures = [core.bhash(key+'_SKIN1') if h == old else h for h in s.textures]
        s.raw_tex_table = None
        if mirrors and '_SIDE_MIRROR_' in s.full_name:
            for i, st in enumerate(s.strips):
                for v in st.verts:
                    v.st = Atlas.swatch(0)
                    v.rgba = 0xc210
                s.packets[i] = core.encode_strip(st)
