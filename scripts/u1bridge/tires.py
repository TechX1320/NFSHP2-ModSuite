"""Keep the source wheel face and wrap the running surface independently."""
import numpy as np
from PIL import Image


def wheel_page(source):
    # The PS2 wheel is only 128 square and has one 16-entry CLUT.
    # Keep 11 colors for the source, one alloy and four rubber shades.
    face = source.convert('RGB').resize((128, 92), Image.Resampling.LANCZOS)
    face = face.quantize(11, dither=Image.Dither.NONE)
    palette = face.getpalette()[:33]
    palette += [0]*(33-len(palette))+[155,163,172]
    for value in (12, 26, 41, 54):
        palette += [value, value+1, value+3]
    # Circumferential channels and staggered diagonal cuts. Both ends tile.
    v, u = np.indices((32, 128))
    r = np.abs(v-15.5)
    cut = (u+np.floor(.57*r)+(v>15)*4) % 8
    pattern = np.where((cut == 0) & (r > 1), 12, np.where(cut == 1, 15, 14))
    pattern[(r == 4.5) | (r == 10.5)] = 12
    pattern[(r == 5.5) | (r > 13)] = 13
    page = Image.new('P', (128,128))
    page.putpalette(palette)
    page.paste(face, (0,0))
    page.paste(11, (0,92,128,96))  # fallback for single-texel rim materials
    page.paste(Image.frombytes('P', (128,32), pattern.astype('uint8').tobytes()), (0,96))
    return page


def map_tread(mesh, faces):
    """Cylindrical tread coordinates after decimation. Split only the UV seam."""
    if not faces:
        return
    pos = np.array(mesh.v)
    radial = np.linalg.norm(pos[:, [0,2]], axis=1)
    half = np.max(np.abs(pos[:,1]))
    if half < .001 or radial.max() < .01:
        return
    angle = np.arctan2(pos[:,2],pos[:,0])/(2*np.pi)+.5
    # Coordinates in ObjMesh have V upwards. Keep the source in the top 92 rows.
    radius = np.quantile(radial, .99)
    uv = np.asarray(mesh.vt)
    rim = uv[(radial < radius*.73) & (pos[:,1] < 0)]
    # Some models assign nearly every spoke to one texel. Only substitute
    # the unmapped region. A badge with its own UVs stays on the source map.
    flat = None
    if len(rim) > 12 and np.ptp(np.quantile(rim, [.1,.9], axis=0), axis=0).max() < .012:
        flat = np.median(rim, axis=0)
    mesh.vt[:] = [(u, 1-(.5+91*np.clip(1-v,0,1))/128) for u,v in mesh.vt]
    alloy = len(mesh.vt)
    mesh.vt.append((.5,34/128))
    rubber = len(mesh.vt)
    mesh.vt.append((.5,1.5/128))
    chart = {}
    for i, (label, tri) in enumerate(faces):
        ids = [corner[0] for corner in tri]
        if radial[ids].mean() < radius*.80 or min(radial[ids]) < radius*.66:
            if flat is not None and np.abs(uv[ids]-flat).max() < .012:
                faces[i] = (label, tuple((vi,alloy,ni) for vi,_,ni in tri))
            continue
        a, b, c = pos[ids]
        normal = np.cross(b-a, c-a)
        if min(radial[ids]) < radius*.89 or abs(normal[1]) > .68*np.linalg.norm(normal):
            faces[i] = (label, tuple((vi,rubber,ni) for vi,_,ni in tri))
            for vi in ids:
                mesh.vc[vi] = (16/31,)*3
            continue
        split = np.ptp(angle[ids]) > .5
        corners = []
        for vi, _, ni in tri:
            wrap = int(split and angle[vi] < .5)
            if (vi,wrap) not in chart:
                chart[vi,wrap] = len(mesh.vt)
                mesh.vt.append((angle[vi]+wrap, (16-13*pos[vi,1]/half)/128))
            mesh.vc[vi] = (16/31,)*3
            corners.append((vi,chart[vi,wrap],ni))
        faces[i] = (label,tuple(corners))
