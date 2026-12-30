"""Small, local preview of the final PS2 triangles. No browser or GPU needed."""
import math
import struct
import numpy as np
from PIL import Image, ImageDraw
from . import core


def render(raw, record, azimuth=32, width=560, height=268):
    geometry = core.read_geometry(raw)
    names = {s.full_name: s for s in geometry.solids()}
    base = next(n[:-2] for n in names if n.endswith("_A") and "_TIRE" not in n)
    points, colors = [], []

    def add(s):
        for packet in s.strips:
            for triangle in packet.triangles():
                points.append([packet.verts[k].pos for k in triangle])
                colors.append([packet.verts[k].rgba for k in triangle])
        return len(points)

    end = add(names[base+"_A"])
    tire = names.get(base+"_TIRE_FRONT_A")
    if tire:
        for i in range(4):
            position = struct.unpack_from("<3f", record, 288+32*i)
            new_end = add(tire)
            wheel = np.asarray(points[end:new_end])
            if position[1] > 0:
                wheel[:, :, 1] *= -1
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
    light = .56 + .64*np.abs(normals @ np.array([.14, -.4, .9]))
    rgb = ((np.asarray(colors)[:, :, None] >> [0, 5, 10]) & 31).mean(1)
    rgb = np.clip(rgb*8.22*light[:, None], 0, 255).astype(int)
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
        tile[visible] = depth[visible]
        pixels[y0:y1, x0:x1][visible] = rgb[i]
    return Image.fromarray(pixels).resize((width, height), Image.Resampling.LANCZOS)
