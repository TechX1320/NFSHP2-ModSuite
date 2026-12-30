"""HP2 PC EAGL model data to a new PS2 car. No object code is loaded.

The supported car.o variant stores interleaved 40-byte vertices and unsigned
short strips. Its geometry symbols identify draw commands in .data. Read only
their first pair of local data offsets, with no linking or execution.
"""
from dataclasses import dataclass
import re
import struct


@dataclass(frozen=True)
class Source:
    geometry: bytes
    textures: bytes
    parts: tuple
    title: str
    key: str
    make: str


def source(viv, geomdata, ini):
    from hp2_pc_paint import _members
    objects = dict(_members(viv))
    if not {'car.o', 'car.fsh'} <= objects.keys():
        raise ValueError("A PC model needs car.o and car.fsh inside car.viv.")
    parts = tuple(n.strip() for n in re.findall(r'(?m)^\s*\[([^\]\r\n]+)\]', geomdata)
                  if n.lower() != 'geomdata')
    title = next((l.strip('/ \t') for l in ini.splitlines() if l.startswith('///')), '')
    key = 'PCCAR'
    make = ''
    if 'CORVETTE Z06' in title.upper():
        make, key = 'Chevrolet', 'C7Z06'
    elif title:
        words = re.sub(r'^\d{4}\s+', '', title).split()
        if len(words) >= 2:
            make = words[0]
            key = ('PC'+re.sub('[^A-Z0-9]', '', ''.join(words[1:]).upper()))[:12]
    return Source(objects['car.o'], objects['car.fsh'], parts, title, key, make)


def _tables(raw):
    if (len(raw) < 52 or len(raw) > 32 << 20 or raw[:7] != b'\x7fELF\x01\x01\x01'
            or struct.unpack_from('<HH', raw, 16) != (1, 8)):
        raise ValueError("Expected a little-endian HP2 PC EAGL car.o.")
    start = struct.unpack_from('<I', raw, 32)[0]
    stride, count, names = struct.unpack_from('<3H', raw, 46)
    if stride != 40 or not 1 <= names < count <= 64 or start+count*40 > len(raw):
        raise ValueError("Invalid car.o section directory.")
    sections = []
    total = 0
    for i in range(count):
        name, kind, _, _, off, size = struct.unpack_from('<6I', raw, start+40*i)
        total += size
        if off+size > len(raw) or total > len(raw):
            raise ValueError("Truncated car.o section.")
        sections.append((name, kind, raw[off:off+size]))

    def string(table, at):
        end = table.find(b'\0', at, at+256)
        if end < 0:
            raise ValueError("Invalid EAGL string offset.")
        return table[at:end]

    sections_by_name = {string(sections[names][2], a): (i, b, c)
                        for i, (a, b, c) in enumerate(sections)}
    wanted = {b'.data': 1, b'.symtab': 2, b'.strtab': 3, b'.rel.data': 9}
    if any(n not in sections_by_name or sections_by_name[n][1] != k for n,k in wanted.items()):
        raise ValueError("Missing HP2 geometry sections.")
    index, _, data = sections_by_name[b'.data']
    syms, strings, rel = (sections_by_name[n][2] for n in (b'.symtab', b'.strtab', b'.rel.data'))
    if len(syms) % 16 or len(rel) % 8 or len(syms) > 1 << 20 or len(rel) > 4 << 20:
        raise ValueError("Invalid car.o object tables.")
    primitives, local = {}, set()
    for i, (at, value, _, flags, _, sec) in enumerate(struct.iter_unpack('<IIIBBH', syms)):
        if sec != index:
            continue
        if flags & 15 == 3 and value == 0:
            local.add(i)
        m = re.fullmatch(rb'__geoprimdatabuffer_(\d{1,4})_\d+', string(strings, at))
        if m:
            number = int(m[1])
            if number in primitives or value >= len(data):
                raise ValueError("Ambiguous PC geometry section.")
            primitives[number] = value
    if not 1 <= len(primitives) <= 256 or sorted(primitives) != list(range(len(primitives))):
        raise ValueError("Unsupported EAGL geometry numbering.")
    offsets = {p for p, kind in struct.iter_unpack('<II', rel)
               if kind & 255 == 2 and kind >> 8 in local}
    return data, primitives, offsets


def _mesh(data, command, offsets):
    import numpy as np
    # Geometry commands carry stride, vertex offset/count, then index offset/count.
    p = next((i for i in range(command, min(command+512, len(data)-47), 4)
              if i in offsets and i+40 in offsets), None)
    if p is None or p < 16 or struct.unpack_from('<I', data, p-16)[0] != 40:
        raise ValueError("Unsupported PC vertex layout. Expected 40-byte EAGL vertices.")
    start, count, pos, length = struct.unpack_from('<II32xII', data, p)
    if (not 1 <= count <= 65535 or not 3 <= length <= 500000 or
            start+40*count > pos or pos+2*length > command):
        raise ValueError("Invalid PC vertex or strip range.")
    v = np.frombuffer(data, '<f4', count*10, start).reshape(-1,10)
    strip = np.frombuffer(data, '<u2', length, pos).astype(np.int32)
    if (strip.max() >= count or not np.isfinite(v).all() or abs(v[:, :3]).max() > 10
            or abs(v[:, 4:7]).max() > 1.01 or abs(v[:, 8:]).max() > 32):
        raise ValueError("Invalid PC geometry values or indices.")
    faces = np.column_stack((strip[2:], strip[1:-1], strip[:-2]))
    # Degenerates between strips affect parity even though they never draw.
    faces[1::2] = faces[1::2, ::-1]
    faces = faces[(np.diff(np.sort(faces, axis=1), axis=1) > 0).all(axis=1)]
    # PC right/up/back to PS2 forward/left/up, both measured in metres.
    return v[:, [2,0,1]]*(-1.,-1.,1.), v[:, [6,4,5]]*(-1.,-1.,1.), v[:, 8:10], faces


def read_parts(src, addons=False):
    data, prim, offsets = _tables(src.geometry)
    # The same part names in the wrong order would silently swap wheels
    # and body panels. The supported object stores a contiguous name list.
    if (len(src.parts) != len(prim) or not all(src.parts)
            or b''.join(n.encode('latin1')+b'\0' for n in src.parts) not in data):
        raise ValueError("The geomdata.ini part list must match car.o in order.")
    body, wheels = [], {}
    total = 0
    for i, part in enumerate(src.parts):
        name = part.upper().split('~')[0]
        if ('_LOD' in name or 'MIDLOD' in name or '_BRAKE_' in name or 'DAMAGE' in name
                or ('ADDON' in name and not addons)):
            continue
        mesh = _mesh(data, prim[i], offsets)
        if not len(mesh[3]):
            continue
        total += len(mesh[0])+len(mesh[3])
        if total > 350000:
            raise ValueError("This model exceeds the PC import budget.")
        match = re.search(r'WHEEL_(FRONT|REAR)_(LEFT|RIGHT)', name)
        if match:
            axle = match.groups()
            if axle in wheels:
                raise ValueError("Multiple meshes per PC wheel are unsupported.")
            wheels[axle] = mesh
        else:
            body.append((name, mesh))
    if not body or len(wheels) != 4:
        raise ValueError("Expected a PC body and four positioned wheel meshes.")
    return body, wheels


def fit_wheels(wheels, template):
    from u1bridge.config import Config, Wheel
    import numpy as np
    result = {}
    for axle in ('FRONT', 'REAR'):
        pair = []
        for side in ('LEFT', 'RIGHT'):
            xyz = wheels[axle, side][0]
            hi, lo = xyz.max(0), xyz.min(0)
            center = (hi+lo)/2
            length, width, height = hi-lo
            if (not .13 <= height/2 <= .65 or not .08 <= width <= .55
                    or abs(height-length) > .05 or not .35 < abs(center[1]) < 1.4
                    or (center[1] > 0) != (side == 'LEFT')):
                raise ValueError("The PC wheels are not in supported body coordinates.")
            pair.append((center[0], abs(center[1]), center[2], height/2, width))
        if abs(np.subtract(*pair)).max() > .04:
            raise ValueError("The left and right PC wheel centers disagree.")
        x, y, z, radius, width = np.mean(pair, axis=0)
        for side, sign in (('LEFT', 1), ('RIGHT', -1)):
            result[axle,side] = Wheel(x, sign*y, z, radius, width, sign*(y+width/2))
    cfg = Config('', '', '', tuple(result[k] for k in
                 (('FRONT','LEFT'), ('FRONT','RIGHT'), ('REAR','RIGHT'), ('REAR','LEFT'))), b'')
    if not 1.5 <= cfg.wheelbase <= 4.5:
        raise ValueError("Unexpected PC wheelbase.")
    return cfg.fit(template)


def compile_model(roster, design, key, log=print, *, base=19, make='', addons=False):
    import numpy as np
    from car_addition import template_for, finish
    from hp2_pc_paint import image_from_fsh
    from u1bridge import core, assemble
    from PIL import Image
    folder, raw = template_for(roster, base, key)
    src = design.model
    log('Reading PC car.o body, wheel centers and UVs…')
    body, wheels = read_parts(src, addons)
    fit = fit_wheels(wheels, roster.rows[base])
    geo = core.read_geometry(raw)
    if core.write_geometry(geo) != raw or not geo.solid(folder+'_A'):
        raise ValueError("Choose a supported PS2 visual template.")
    # Reserve a dark blue-grey texel region for otherwise transparent glass.
    skin = design.decode().resize((512, 320), Image.Resampling.LANCZOS)
    image = skin.quantize(15, dither=Image.Dither.NONE)
    # Leave room for showroom highlights on bright PC colors.
    colors = np.asarray(image.getpalette()[:45], float).reshape(-1, 3)
    colors *= 212 / colors.max(1, keepdims=True).clip(212)
    palette = np.rint(colors).astype(int).ravel().tolist()
    image.putpalette(palette+[30, 45, 58])
    used = np.zeros((20, 32), bool)
    for name, (xyz, normal, uv, faces) in body:
        if 'TRANS' not in name:
            low = np.floor(uv.min(0)*[32,20]).astype(int)
            high = np.floor(uv.max(0)*[32,20]).astype(int)
            used[max(0,low[1]):high[1]+1, max(0,low[0]):high[0]+1] = True
    # If there is no spare tile use the source glass coordinates instead.
    free = np.argwhere(~used)
    if len(free):
        y, x = free[0]*16
        image.paste(15, (x,y,x+16,y+16))
    wheel_image = image_from_fsh(src.textures, 'wlhp' if design.name=='skinhp' else 'wl00')
    groups = []
    for name, (xyz, normal, uv, faces) in body:
        if 'TRANS' in name and len(free):
            uv = np.broadcast_to(((x+8)/512, (y+8)/320), uv.shape)
        data = np.column_stack((np.full_like(xyz, 16/31), uv, normal))
        groups.append((xyz+(0,0,fit.shift), data, faces))
    built, caches = {}, {}
    for solid in geo.solids():
        suffix = solid.full_name[len(folder)+1:]
        if suffix in ('A','B','C','D'):
            selected = groups
            cache = caches.setdefault('body', {})
        elif re.fullmatch(r'TIRE_(FRONT|REAR)_[ABC]', suffix):
            axle = suffix.split('_')[1]
            xyz, normal, uv, faces = wheels[axle,'RIGHT']
            pos = xyz-(xyz.max(0)+xyz.min(0))/2
            selected = [(pos, np.column_stack((np.full_like(pos,16/31),uv,normal)),faces)]
            cache = caches.setdefault(axle, {})
        else:
            continue
        built[solid.full_name] = (selected, max(12, solid.counts()[3]), cache)
    label = f'PC model • {fit.wheels[0].x-fit.wheels[2].x:.3f} m • {design.name}'
    out, info, preview = assemble.emit(raw, folder, key, built, label, log, separate_tire=True)
    result = finish(roster, base, folder, key, out, info, preview, image, make or src.make, log,
                    wheel_image=wheel_image)
    result.fit = fit
    return result
