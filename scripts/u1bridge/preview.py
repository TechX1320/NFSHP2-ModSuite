"""Small, local preview of the final PS2 triangles. No browser or GPU needed."""
import math
import struct
import numpy as np
from PIL import Image, ImageDraw
from . import core


def render(raw, record, azimuth=32, width=560, height=268, pictures=None):
    geometry = core.read_geometry(raw)
    names = {s.full_name: s for s in geometry.solids()}
    base = next(n[:-2] for n in names if n.endswith("_A") and "_TIRE" not in n)
    pictures = pictures or {}
    points, colors, materials, uvs, shading = [], [], [], [], []

    def add(s):
        for entry, packet in zip(s.entries, s.strips):
            texture = s.textures[entry.texture] if 0 <= entry.texture < len(s.textures) else None
            for triangle in packet.triangles():
                # A flat contact quad belongs on the wheel's ground plane.
                # The preview already draws a separate floor shadow.
                if s.full_name.endswith(("_TIRE_FRONT_A", "_TIRE_REAR_A")) and entry.flags == 0:
                    continue
                shading.append([packet.verts[k].normal or (0, 0, 0) for k in triangle])
                materials.append(texture)
                uvs.append([packet.verts[k].st for k in triangle])
                points.append([packet.verts[k].pos for k in triangle])
                colors.append([packet.verts[k].rgba for k in triangle])
        return len(points)

    end = add(names[base+"_A"])
    for suffix in ("SIDE_MIRROR_LEFT", "SIDE_MIRROR_RIGHT", "LICENSE_PLATE_REAR"):
        accessory = names.get(base+"_"+suffix)
        if accessory:
            end = add(accessory)
    tire = names.get(base+"_TIRE_FRONT_A")
    if tire:
        for i in range(4):
            x, y, z = struct.unpack_from("<3f", record, 288+32*i)
            position = (x, y+struct.unpack_from("<f", record, 312+32*i)[0], z)
            new_end = add(names.get(base+"_TIRE_REAR_A", tire) if i >= 2 else tire)
            wheel = np.asarray(points[end:new_end])
            if position[1] > 0:
                wheel[:, :, :2] *= -1
                for i_tri in range(end, new_end):
                    shading[i_tri] = [(-x, -y, z) for x, y, z in shading[i_tri]]
            points[end:new_end] = (wheel+position).tolist()
            end = new_end
    a = math.radians(azimuth)
    side = np.array([math.cos(a), math.sin(a), 0])
    eye = np.array([math.sin(a), -math.cos(a), .28])
    eye /= np.linalg.norm(eye)
    up = np.cross(side, eye)
    coords = np.array(points)
    p = coords @ np.array([side, up, eye]).T
    lo, hi = p.min(axis=(0, 1)), p.max(axis=(0, 1))
    W, H = width*2, height*2
    vertices = (p[:, :, :2] - ((lo+hi)*.5)[:2]) * min(.93*W/(hi[0]-lo[0]), .88*H/(hi[1]-lo[1])) + (W/2, H/2)
    normals = np.cross(coords[:, 1]-coords[:, 0], coords[:, 2]-coords[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None].clip(1e-12)
    smooth = np.asarray(shading, dtype=float)/127
    smooth = np.where(np.linalg.norm(smooth, axis=2, keepdims=True) > .1, smooth, normals[:, None, :])
    light = .6 + .6*np.abs(smooth @ np.array([.14, -.4, .9]))
    rgb = ((np.asarray(colors)[:, :, None] >> [0, 5, 10]) & 31).astype(float)
    uvs = np.array(uvs)
    frame = Image.new("RGB", (W, H), "#18272e")
    draw = ImageDraw.Draw(frame)
    draw.ellipse((W*.085,H*.74,W*.915,H*.96), fill="#101b20")
    # A depth buffer keeps the interior and wheel wells behind thin panels.
    pixels = np.array(frame)
    z = np.full((H, W), -np.inf)
    for i, (v0, v1, v2) in enumerate(vertices):
        x0, y0 = np.floor(vertices[i].min(0)).astype(int).clip(0)
        x1, y1 = np.ceil(vertices[i].max(0)).astype(int)
        dx, dy = v1-v0
        ex, ey = v2-v0
        det = dx*ey - dy*ex
        if abs(det) < .01:
            continue
        x = np.arange(x0, min(x1, W)) - v0[0]
        y = np.arange(y0, min(y1, H))[:, None] - v0[1]
        u, v = (x*ey-y*ex)/det, (y*dx-x*dy)/det
        a, b, c = p[i, :, 2]
        depth = a + u*(b-a) + v*(c-a)
        tile = z[y0:y1, x0:x1]
        visible = (u >= 0) & (v >= 0) & (u+v <= 1) & (depth > tile)
        if not visible.any():
            continue
        us, vs = u[visible], v[visible]
        weights = np.stack((1-us-vs, us, vs), axis=1)
        material = materials[i]
        tex = pictures.get(material)
        if tex is not None:
            h, w = tex.shape[:2]
            coord = (weights @ uvs[i]) % 1
            texel = tex[np.minimum((coord[:, 1]*h).astype(int), h-1),
                        np.minimum((coord[:, 0]*w).astype(int), w-1), :3]
        elif material in {0x834b8017, 0x7b220ddf, 0x1b0763a0, 0xe7e4ef49, 0x4cdebfca, 0x60f8b13c, 0xab88f5d}:
            texel = np.array([45, 61, 79])
        elif material == core.bhash("TIRE"):
            texel = 26
        else:
            texel = 127
        value = texel * ((weights @ rgb[i])/15.5)
        pixels[y0:y1, x0:x1][visible] = np.clip(value * (weights @ light[i])[:, None], 0, 255).astype(np.uint8)
        tile[visible] = depth[visible]
    return Image.fromarray(pixels).resize((width, height), Image.Resampling.LANCZOS)
