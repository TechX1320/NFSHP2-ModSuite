"""HP2 resolves wheel and lamp materials by model ID, separately from paint."""
import struct
from u1bridge import core

LAMPS = tuple('_'+kind+state for kind in ('HEADLIGHT', 'BRAKELIGHT')
              for state in ('', '_ON', '_DAMAGE0', '_LEFT', '_RIGHT'))
PARTS = ('_TIRE', '_WHEEL_BLUR', '_WHEEL_BLUR_F', '_WHEEL_BLUR_R') + LAMPS


def texture_name(record):
    # The PS2 stores only 23 printable bytes but hashes the full identifier.
    name = record[8:32].split(b'\0')[0].decode('ascii', 'replace')
    if len(name) == 23:
        h = struct.unpack_from('<I', record, 32)[0]
        if core.bhash(name) != h:
            for suffix in PARTS:
                for length in range(max(1, 24-len(suffix)), 13):
                    full = name[:length]+suffix
                    if full.startswith(name) and core.bhash(full) == h:
                        return full
    return name


def bind_parts(geo, base, key):
    # Left/right are runtime aliases on some cars and palette children on others.
    remap = {core.bhash(base+s): core.bhash(key+s) for s in PARTS}
    for solid in geo.solids():
        hashes = [remap.get(h, h) for h in solid.textures]
        if hashes != solid.textures:
            solid.textures = hashes
            solid.raw_tex_table = None


def lights(pack, base, key):
    from car_art import read_picture, Picture
    entries = {e.name_hash: e for e in pack.entries}
    remap = {core.bhash(base+s): core.bhash(key+s) for s in LAMPS}
    out = {}
    for suffix in LAMPS:
        e = entries.get(core.bhash(base+suffix))
        if not e:
            continue
        pic = read_picture(pack, e).named(key+suffix)
        record = bytearray(pic.record)
        parent = struct.unpack_from('<I', record, 64)[0]
        if parent:
            if parent not in remap or parent not in entries:
                raise ValueError(f"Unknown lamp palette parent on {base}.")
            struct.pack_into('<I', record, 64, remap[parent])
        out[key+suffix] = Picture(bytes(record), pic.image, pic.palette)
    return out


def legacy_paints(rows, bases, assets, owned):
    """Recognize earlier M5/XKR paint clones by active donor tire references.
    Rebuilt Underground wheels instead use the new car's skin.
    """
    for row, donor in zip(rows[64:], bases):
        if donor not in (19, 27):
            continue
        key = row[32:64].split(b'\0')[0].decode('ascii')
        if key+'_SKIN1' not in owned or key+'_BRAKELIGHT' in owned:
            continue
        raw = assets.get('CARS/'+key+'/GEOMETRY.BIN')
        base = rows[donor][32:64].split(b'\0')[0].decode('ascii')
        if not raw or raw[:4] != struct.pack('<I', 0x34013):
            continue
        tire = next((s for s in core.read_geometry(raw).solids()
                     if s.full_name == key+'_TIRE_FRONT_A'), None)
        if tire and any(0 <= e.texture < len(tire.textures) and
                        tire.textures[e.texture] == core.bhash(base+'_TIRE') for e in tire.entries):
            yield key, base


def update_mesh(raw, base, key):
    geo = core.read_geometry(raw)
    if core.write_geometry(geo) != raw:
        raise ValueError(f"Cannot safely update {key} wheel materials.")
    bind_parts(geo, base, key)
    result = core.write_geometry(geo)
    if len(result) != len(raw) or core.write_geometry(core.read_geometry(result)) != result:
        raise ValueError(f"Material verification failed for {key}.")
    return result
