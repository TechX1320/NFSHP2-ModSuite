"""Stock PC assembly to independent PS2 solid list, using the 0.16 packet codec."""
from collections import Counter
import re
import struct
import numpy as np
from . import core, donor, model
from .surface import Atlas, bind_skins

GLASS = {0x834B8017, 0x7B220DDF, 0x1B0763A0, 0xE7E4EF49, 0x4CDEBFCA, 0x60F8B13C, 0x0AB88F5D}


def _stock(parts):
    # Pick the stock assembly. Some community names are truncated after 27 characters.
    count = Counter(p.name.upper().split("_KIT00_")[0] for p in parts if "_KIT00_" in p.name.upper())
    if not count:
        raise ValueError("No PC Underground 1 stock KIT00 assembly found.")
    name = count.most_common(1)[0][0]
    levels = {}
    for p in parts:
        n = p.name.upper()
        if not n.startswith((name+"_KIT00_", name+"_BASE")) or not p.materials:
            continue
        if any(word in n for word in ("_ENGINE", "_DECAL", "_DRIVER", "_NEON", "_SHADOW")):
            continue
        if not np.isfinite(p.pos).all() or np.abs(p.pos).max() > 30:
            raise ValueError(f"{p.name} has invalid positions.")
        family = re.sub(r"_[ABCD]$", "", n)
        levels.setdefault(family, {})[n[-1] if family != n else "A"] = p
    if not levels:
        raise ValueError("No usable stock car parts.")
    return name, levels


def _nearest(parts, level):
    return min(parts.items(), key=lambda pair: (abs(ord(pair[0])-ord(level)), pair[0]))[1]


def _bounds(points):
    return points.min(0), points.max(0)


def _original(s):
    return np.asarray([v.pos for st in s.strips for v in st.verts])


def _triangles(part, mat):
    if len(mat.indices) % 3 or len(mat.indices) and int(mat.indices.max()) >= len(part.pos):
        raise ValueError(f"Invalid triangle indices in {part.name}.")
    return mat.indices.reshape(-1, 3)


def _planes(groups):
    # Keep panel seams closed. Share the position error metric across parts,
    # while retaining separate colors and triangle lists per material.
    triangles = np.concatenate([v[f] for v, c, f in groups])
    a, b, c = triangles.transpose(1, 0, 2)
    normal = np.cross(b-a, c-a)
    area = np.linalg.norm(normal, axis=1)
    normal /= np.maximum(area, 1e-15)[:, None]
    plane = np.column_stack((normal, -np.sum(normal*a, axis=1)))
    q = plane[:, :3, None]*plane[:, None, :]*area[:, None, None]
    xyz, ids = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    ids = ids.ravel()
    error = np.stack([np.bincount(ids, weights=w.repeat(3)) for w in q.reshape(-1, 12).T], axis=1)
    begins = np.cumsum([len(f)*3 for v, c, f in groups])[:-1]
    return xyz, error, np.split(ids, begins)


def _reduce(groups, target, cache):
    """Collapse only connected edges, preserving material splits for shading."""
    if 'current' in cache and len(cache['current'][3]) >= target:
        pos, q, remap, tris, ids = cache['current']
    else:
        pos, error, ids = _planes(groups)
        q = error.reshape(-1, 3, 4)
        tris = np.concatenate(ids).reshape(-1, 3)
        remap = np.arange(len(pos))
    # Use fixed indices for the original ties between parts. Each round
    # selects disjoint edges, then removes only the resulting degenerate faces.
    while len(tris) > target:
        x, y = tris.ravel(), tris[:, [1, 2, 0]].ravel()
        n = len(pos)
        index, counts = np.unique(np.minimum(x, y)*n + np.maximum(x, y), return_counts=True)
        a, b = np.divmod(index, n)
        edge = pos[b]-pos[a]
        mid = (pos[b]+pos[a])*.5
        both = q[a] + q[b]
        h = both[:, :, :3]
        weight = np.trace(h, axis1=1, axis2=2)*.001 + 1e-12
        residual = (h @ mid[:, :, None])[:, :, 0]+both[:, :, 3]
        shift = np.linalg.solve(h + np.eye(3)*weight[:, None, None], residual[:, :, None])[:, :, 0]
        length = np.linalg.norm(edge, axis=1)
        # Bound the minimizer on nearly flat and very thin surfaces.
        shift *= np.minimum(1., .55*length/np.maximum(np.linalg.norm(shift, axis=1), 1e-9))[:, None]
        new = mid-shift
        def cost(i):
            delta = new-pos[i]
            return np.einsum('ij,ijk,ik->i', delta, q[i, :, :3], delta)
        score = cost(a)+cost(b) + .00013*length**2
        score[counts == 1] *= 4
        # An edge can collapse if neither vertex has a cheaper incident edge.
        order = np.argsort(score)
        rank = np.empty_like(order)
        rank[order] = np.arange(len(order))
        minimum = np.full(n, len(order))
        np.minimum.at(minimum, a, rank)
        np.minimum.at(minimum, b, rank)
        chosen = order[(minimum[a[order]] == rank[order]) & (minimum[b[order]] == rank[order])]
        chosen = chosen[:max(1, (len(tris)-target)//2)]
        if not len(chosen):
            break
        src, dst = b[chosen], a[chosen]
        transfer = np.arange(n)
        transfer[src] = dst
        pos[dst] = new[chosen]
        q[dst] += q[src]
        remap = transfer[remap]
        tris = transfer[tris]
        u, v, w = tris.T
        tris = tris[(u != v) & (u != w) & (v != w)]
    cache['current'] = pos, q, remap, tris, ids
    result = [_collapse(pos, c, f, remap[i]) for (_, c, f), i in zip(groups, ids)]
    if not any(len(f) for _, _, f in result):
        raise ValueError("No triangles fit the template.")
    return result


def _collapse(pos, rgb, faces, clusters):
    ids, faces = np.unique(faces.ravel(), return_inverse=True)
    # A source vertex belongs to exactly one common cluster.
    mapped = np.empty(len(rgb), dtype=np.int64)
    mapped[ids[faces]] = clusters
    used, inverse = np.unique(mapped[ids], return_inverse=True)
    count = np.bincount(inverse)

    def mean(v):
        return np.stack([np.bincount(inverse, weights=c)/count for c in v.T], axis=1)

    verts = pos[used]
    tris = inverse[faces].reshape(-1, 3)
    a, b, c = tris.T
    tris = tris[(a != b) & (b != c) & (c != a)]
    if len(tris):
        sorted_ids = np.sort(tris, axis=1).astype(np.int64)
        key = (sorted_ids[:, 0]*1000000 + sorted_ids[:, 1])*1000000 + sorted_ids[:, 2]
        tris = tris[np.sort(np.unique(key, return_index=True)[1])]
    return verts, mean(rgb[ids]), tris


def _mesh(groups, target, solid, cache, skin):
    mesh, faces = model.ObjMesh(), []
    light = solid.light_materials.index(core.bhash("CARSKIN")) if core.bhash("CARSKIN") in solid.light_materials else (0 if solid.light_materials else -1)
    label = model.material_name(f"H{core.bhash(skin):08X}", 0x4180, light, True)
    for xyz, colors, tri in _reduce(groups, target, cache):
        if not len(tri):
            continue
        start = len(mesh.v)
        mesh.v.extend(map(tuple, xyz.astype(np.float32)))
        mesh.vc.extend(map(tuple, colors[:, :3]))
        mesh.vt.extend((u, 1-v) for u, v in colors[:, 3:5])
        normals = colors[:, 5:8]
        mesh.vn.extend(map(tuple, normals))
        valid = np.linalg.norm(normals, axis=1) > .25
        for row in tri:
            faces.append((label, tuple((start+int(k), start+int(k), start+int(k) if valid[k] else None)
                                       for k in row)))
    return mesh, faces


def _signature(points):
    return tuple(sorted(struct.pack("<fff", *p) for p in points))


def _rebuild(geo, solid, groups, target, cache, skin):
    mesh, faces = _mesh(groups, target, solid, cache, skin)
    expected = Counter(_signature([mesh.v[x[0]] for x in t]) for _, t in faces)
    model.rebuild_solid(geo, solid, faces, mesh, {skin: core.bhash(skin)}, lambda _: None)
    actual = Counter()
    for entry, packet in zip(solid.entries, solid.packets):
        if solid.textures[entry.texture] != core.bhash(skin):
            raise ValueError(f"{solid.name}: wrong skin after packet encoding.")
        strip = core.decode_strip(packet)
        for tri in strip.triangles():
            actual[_signature([strip.verts[i].pos for i in tri])] += 1
    if expected != actual:
        raise ValueError(f"{solid.name}: PS2 strip restart verification failed.")
    return len(faces)


def _alias(s, old, new):
    if not s.startswith(old+"_") or "@" in s:
        raise ValueError(f"Unknown template solid {s}. Try a different HP2 car.")
    return new+s[len(old):]


def _rename(geo, old, new):
    # Names are fixed fields. Change the model keys only. Material hashes
    # still refer to the original global texture and lighting libraries.
    for s in geo.solids():
        name = _alias(s.full_name, old, new)
        h = bytearray(s.header)
        struct.pack_into("<I", h, 8, core.bhash(name))
        h[16:40] = name.encode()[:23].ljust(24, b"\0")
        s.header = bytes(h)
    for d in geo.damage():
        name = _alias(d.name, old, new)
        h = bytearray(d.raw)
        h[8:40] = name.encode()[:31].ljust(32, b"\0")
        if struct.unpack_from("<I", h, 40)[0] == core.bhash(d.name):
            struct.pack_into("<I", h, 40, core.bhash(name))
        d.raw = bytes(h)
    for i, item in enumerate(geo.items):
        if item[0] == "solids":
            header = bytearray(item[1])
            path = f"..\\Psx2\\CD\\CARS\\{new}\\GEOMETRY.BIN".encode()
            if len(header) >= 48 and b"GEOMETRY" in header[:48] and len(path) < 48:
                header[:48] = path.ljust(48, b"\0")
            geo.items[i] = ("solids", bytes(header), item[2])
        if item[0] != "raw":
            continue
        buf = bytearray(item[1])
        tag = struct.unpack_from("<I", buf)[0]
        if tag == 0x34013:
            for off in range(28, len(buf)-3, 32):
                if struct.unpack_from("<I", buf, off)[0] == core.bhash(old):
                    struct.pack_into("<I", buf, off, core.bhash(new))
        if tag == 0x80034020:
            start = buf.find((old+"_CV\0").encode())
            if start < 4 or struct.unpack_from("<I", buf, start-4)[0] != core.bhash(old+"_CV"):
                raise ValueError("Unknown collision name layout.")
            key = (new+"_CV").encode()
            width = max(len(key)+1, len(old)+4)
            if any(buf[start+len(old)+3:start+width]):
                raise ValueError("Use a shorter model ID for this collision record.")
            buf[start:start+width] = key.ljust(width, b"\0")
            struct.pack_into("<I", buf, start-4, core.bhash(new+"_CV"))
        geo.items[i] = ("raw", bytes(buf))


def _preview(geometry, key):
    body = geometry.solid(key+"_A")
    return [(tuple(st.verts[k].pos for k in tri), st.verts[tri[0]].rgba)
            for st in body.strips for tri in st.triangles()]


def build(pc, tex, template_name, raw, key, color, log=print, *, surface=None, cfg=None, fit=None):
    if pc[:4] != b"\0@\x13\x80":
        raise ValueError("Expected an Underground 1 PC GEOMETRY.BIN.")
    name, levels = _stock(donor.read_solids(pc))
    if cfg and cfg.model != name:
        raise ValueError(f"The .u1car names {cfg.model} but the model is {name}. Choose the matching files.")
    textures = {}
    if tex:
        wanted = {m.texture for group in levels.values() for p in group.values() for m in p.materials}
        for h, picture in donor.read_textures(tex).items():
            if h in wanted:
                if not 0 < picture.width <= 4096 or not 0 < picture.height <= 4096:
                    raise ValueError("Unsupported source texture size.")
                image = picture.rgba()
                if image is not None:
                    textures[h] = image
    atlas = Atlas(name, textures, color)
    if surface is not None:
        surface.append(atlas.image)
    geo = core.read_geometry(raw)
    if core.write_geometry(geo) != raw or geo.solid(template_name+"_A") is None:
        raise ValueError("This template cannot be round-tripped. Try the standard M5.")
    body = {k: g for k, g in levels.items() if "_WHEEL" not in k}
    wheels = [g for k, g in levels.items() if "_WHEEL" in k]
    if not body:
        raise ValueError("The car has no stock body.")
    log(f"{name} • {len(body)} body parts, {len(textures)} source maps")
    a, b = _bounds(_original(geo.solid(template_name+"_A")))
    lo, hi = _bounds(np.concatenate([_nearest(v, "A").pos for v in body.values()]))
    if np.any(hi-lo < .1):
        raise ValueError("Invalid source body bounds.")
    if fit:
        if not wheels:
            raise ValueError("No stock wheel to fit. Choose HP2 template only.")
        if any(not lo[0] < w.x < hi[0] or abs(w.y) > max(abs(lo[1]), abs(hi[1]))+.1 for w in fit.wheels):
            raise ValueError("Configured wheels fall outside the model.")
        # Keep the source body's dimensions. Translate body and wheels
        # together to the PS2 template's ground plane, without stretching.
        a = lo + (0, 0, fit.shift)
        b = hi + (0, 0, fit.shift)
    built, counts, caches = {}, {}, {}
    mirror_names = [template_name+"_SIDE_MIRROR_"+side for side in ("LEFT", "RIGHT")]
    can_fit_mirrors = all(n in {s.full_name for s in geo.solids()} for n in mirror_names)
    for solid in geo.solids():
        suffix = solid.full_name[len(template_name)+1:]
        wheel = suffix.startswith("TIRE_")
        if suffix not in ("A", "B", "C", "D") and not (wheel and wheels):
            continue
        level = suffix[-1]
        groups, sources = [], []
        for group in (wheels[:1] if wheel else body.values()):
            part = _nearest(group, level)
            sources.append(part.name)
            pos = part.pos.astype(float)
            if wheel:
                if fit:
                    w = fit.wheels[2 if "REAR" in suffix else 0]
                    v = np.array((w.radius, w.width/2, w.radius))
                    u = -v
                else:
                    u, v = _bounds(_original(solid))
                sources.append((tuple(u), tuple(v)))
                mi, ma = _bounds(pos)
                scale = (v-u)/np.maximum(ma-mi, 1e-5)
                pos = (pos-mi)*scale+u
            else:
                scale = (b-a)/(hi-lo)
                pos = (pos-lo)*scale+a
            # Inverse transpose of the nonuniform fit. Keep the PC shading
            # normals at material boundaries before the positional collapse.
            normals = np.zeros_like(pos)
            if part.normal is not None and np.isfinite(part.normal).all():
                normals = part.normal / np.maximum(scale, 1e-6)
                normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)
            for mat in part.materials:
                tris = _triangles(part, mat)
                if len(tris):
                    attributes = atlas.attributes(part, mat, wheel, mat.texture in GLASS)
                    data = np.column_stack((attributes, normals))
                    # M2011 includes the housings in the body. The two separate
                    # panes use a shared material. Rebuild the PS2 attachments
                    # from those panes instead of drawing another pair of mirrors.
                    if (can_fit_mirrors and suffix == "A" and part.name.upper() == "SKYLINE_KIT00_SKIRT_A"
                            and mat.texture == 0x32283A11 and len(tris) == 44):
                        y = part.pos[tris, 1]
                        split = (tris[(y > .75).all(1)], tris[(y < -.75).all(1)])
                        if all(len(faces) == 22 for faces in split):
                            data[:, 3:5] = atlas.swatch(3)
                            sources.append("separate mirror panes")
                            for mirror, faces in zip(mirror_names, split):
                                built[mirror] = ([(pos, data, faces)], 64, {})
                            continue
                    groups.append((pos, data, tris))
        built[solid.full_name] = (groups, max(12, solid.counts()[3]), caches.setdefault(tuple(sources), {}))
    # Stay within the existing PS2 streaming budget. Retry smaller as needed.
    for factor in (1., .86, .62, .42, .28):
        geo = core.read_geometry(raw)
        bind_skins(geo, template_name, key, mirrors=True)
        for solid in sorted(geo.solids(), key=lambda s: -s.counts()[3]):
            if solid.full_name in built:
                groups, budget, cache = built[solid.full_name]
                log(f"Compiling {solid.full_name}…")
                counts[solid.full_name] = _rebuild(geo, solid, groups, max(12, int(budget*factor)), cache, key+"_SKIN1")
        _rename(geo, template_name, key)
        while geo.items[-1][0] == "raw" and geo.items[-1][1][:4] == bytes(4) and not any(geo.items[-1][1][8:]):
            geo.items.pop()
        out = core.write_geometry(geo)
        left = len(raw)-len(out)
        if left == 0 or left >= 8:
            if left:
                out += struct.pack("<II", 0, left-8)+bytes(left-8)
            check = core.read_geometry(out)
            if core.write_geometry(check) != out or any(s.name_hash != core.bhash(s.full_name) for s in check.solids()):
                raise ValueError("The compiled car failed model-name or geometry verification.")
            preview = _preview(check, key)
            return out, (f"{name} • {len(body)} parts • {len(counts)} meshes • "
                         f"{len(preview):,} close-up triangles • {len(textures)} source maps • PS2 skin"), preview
    raise ValueError("Could not fit this vehicle within the PS2 template budget. Try a larger template.")
