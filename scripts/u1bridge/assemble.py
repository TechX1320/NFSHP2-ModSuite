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
    # Give the open borders around wheel arches, vents and glass a second
    # plane perpendicular to the panel. A flat panel alone costs nothing
    # to collapse even when doing so cuts across a visible curved outline.
    tri = ids.reshape(-1, 3)
    src, dst = tri.ravel(), tri[:, [1, 2, 0]].ravel()
    _, first, counts = np.unique(np.minimum(src,dst)*len(xyz)+np.maximum(src,dst),
                                 return_index=True, return_counts=True)
    edges = first[counts == 1]
    a, b = src[edges], dst[edges]
    border = np.cross(xyz[b]-xyz[a], normal[edges//3])
    length = np.linalg.norm(border, axis=1)
    border /= np.maximum(length, 1e-14)[:,None]
    plane = np.column_stack((border, -np.sum(border*xyz[a], axis=1)))
    rim = border[:,:,None] * plane[:,None,:] * (length**2 * .45)[:,None,None]
    for ends in (a, b):
        np.add.at(error, ends, rim.reshape(-1,12))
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
    # A geometric point can occur on opposite sides of a UV seam. Group
    # attributes only along actually collapsed edges in this material.
    local = faces.reshape(-1, 3)
    point = mapped[ids]
    left, right = local.ravel(), local[:, [1, 2, 0]].ravel()
    mask = point[left] == point[right]
    left, right = left[mask], right[mask]
    chart = np.arange(len(ids))
    while len(left):
        a, b = chart[left], chart[right]
        if np.array_equal(a, b):
            break
        np.minimum.at(chart, np.maximum(a,b), np.minimum(a,b))
        chart = chart[chart]
    components, inverse = np.unique(chart, return_inverse=True)
    used = point[components]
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
    if skin.endswith('_TIRE'):
        from .tires import map_tread
        map_tread(mesh, faces)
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
    # Rename fixed-length model keys after rebinding private materials.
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
    if (name == "SKYLINE" and "SKYLINE_KIT00_ROOF" in body and
            "SKYLINE_KIT00_ROOF_A" == _nearest(body["SKYLINE_KIT00_ROOF"], "A").name.upper()):
        # In the M2011 package the ROOF slot is seats and steering wheel.
        # The outer roof belongs to the TRUNK part. Our glazing is opaque.
        roof = _nearest(body["SKYLINE_KIT00_ROOF"], "A")
        if {m.texture for m in roof.materials} == {core.bhash("SKYLINE_BADGING"), core.bhash("SKYLINE_INTERIOR")} and len(roof.pos) == 7723:
            del body["SKYLINE_KIT00_ROOF"]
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
    built, caches = {}, {}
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
                # M2011 uses a translucent lens over its detailed reflector.
                # The target skin is opaque, so drawing the lens as white paint
                # completely hides the source headlight.
                if (part.name.upper().removesuffix('_A') == 'SKYLINE_KIT00_HEADLIGHT' and mat.texture in GLASS
                        and any(m.texture == core.bhash('SKYLINE_TIRE') for m in part.materials)):
                    continue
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
    label = f"{name} • {len(body)} parts • {len(textures)} source maps"
    separate = bool(surface is not None and wheels and geo.solid(template_name+"_TIRE_FRONT_A"))
    if separate:
        surface.append(atlas.image)
    return emit(raw, template_name, key, built, label, log, separate_tire=separate)


def emit(raw, template_name, key, built, label, log, *, separate_tire=False):
    from car_materials import bind_parts
    counts = {}
    # Stay within the existing PS2 streaming budget. Retry smaller as needed.
    factor = 1.
    for attempt in range(7):
        geo = core.read_geometry(raw)
        bind_skins(geo, template_name, key, mirrors=True)
        bind_parts(geo, template_name, key)
        for solid in sorted(geo.solids(), key=lambda s: -s.counts()[3]):
            if solid.full_name in built:
                groups, budget, cache = built[solid.full_name]
                log(f"Compiling {solid.full_name}…")
                wheel = separate_tire and "_TIRE_" in solid.full_name
                skin = key+("_TIRE" if wheel else "_SKIN1")
                # Spend the most triangles on the close-up car. Retain all
                # distance meshes and keep the original streaming allocation.
                scale = {'A': 1.46, 'B': .68, 'C': .62, 'D': .64}.get(solid.full_name[-1], 1.)
                if '_TIRE_' in solid.full_name and scale > 1:
                    scale = 1.18
                limit = max(12, int(budget*scale*factor))
                counts[solid.full_name] = _rebuild(geo, solid, groups, limit, cache, skin)
            elif any(t in solid.full_name for t in ('_SIDE_MIRROR_', '_LICENSE_PLATE_')):
                # The source already contains these parts. Keep the named
                # attachment for the engine but retire its template geometry.
                points = np.array([[0.,0.,.2], [.001,0.,.2], [0.,.001,.2]])
                data = np.tile((.5,.5,.5,.5,.5,0.,0.,1.), (3,1))
                _rebuild(geo, solid, [(points, data, np.array([[0,1,2]]))], 1, {}, key+'_SKIN1')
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
            return out, (f"{label} • {len(counts)} meshes • "
                         f"{len(preview):,} close-up triangles • PS2 skin"), preview
        # Measure actual PS2 packet use before retrying. Avoid recompiling
        # every larger preset for a car that is well over budget.
        factor *= min(.955, .955*len(raw)/len(out))
    raise ValueError("Could not fit this vehicle within the PS2 template budget. Try a larger template.")
