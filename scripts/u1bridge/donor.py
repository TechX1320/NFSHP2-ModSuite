# Adapted from ZloiKILLER/nfshp2-moddingtool 0.16 (MIT). See LICENSE.
"""NFS Underground 1 PC, derived from hp2donor.py and NFS-ModTools formats."""
import io
import struct
from dataclasses import dataclass, field
import numpy as np
from .jdlz import decompress

def chunks(buf, off, end):
    while off + 8 <= end:
        if buf[off:off+4] == b"JDLZ":  # separate texture payloads after a zero-length data tag
            return
        cid, size = struct.unpack_from("<II", buf, off)
        if size > end - off - 8:
            raise ValueError("Invalid U1 chunk size")
        yield cid, off + 8, size
        off += 8 + size


def align(p, a):
    return (p + a - 1) & ~(a - 1)


# ---- solids -------------------------------------------------------------------------------------------------------------

@dataclass
class Material:
    texture: int            # texture hash, or None
    indices: np.ndarray     # triangle list into the solid's vertices
    flags: int = 0
    light: int = None       # the light material's name hash (CARSKIN, DULLPLASTIC, CHROME...), or None


@dataclass
class DonorSolid:
    name: str
    hash: int
    pos: np.ndarray                     # (n, 3)
    normal: np.ndarray = None           # (n, 3) or None
    colour: np.ndarray = None           # (n, 4) 0..1, or None
    uv: np.ndarray = None               # (n, 2)
    materials: list = field(default_factory=list)
    pivot: np.ndarray = None
    markers: list = field(default_factory=list)     # (name hash, (x, y, z))
    frames: list = field(default_factory=list)      # (name hash, 4x4): the markers' whole matrices (rows: axes, place)

    def triangles(self):
        return sum(len(m.indices) // 3 for m in self.materials)


def _read_u1_object(buf, off, end):
    name, h, pivot = "", 0, None
    textures, markers, lights, frames = [], [], [], []
    vb, nverts, mats_raw, idx_at = None, 0, [], None
    for cid, p, size in chunks(buf, off, end):
        e = p + size
        if cid == 0x134011:
            q = align(p, 16)
            h = struct.unpack_from("<I", buf, q + 16)[0]
            pivot = np.array(struct.unpack_from("<16f", buf, q + 64), np.float32)
            name = buf[q + 148:q + 148 + 28].split(b"\0")[0].decode("latin-1")
        elif cid == 0x134012:
            textures = [struct.unpack_from("<I", buf, p + 8 * i)[0] for i in range(size // 8)]
        elif cid == 0x134013:
            # the solid's light materials, 8 bytes each (u32 name hash first); a material record's s32 at +32 indexes it
            lights = [struct.unpack_from("<I", buf, p + 8 * i)[0] for i in range(size // 8)]
        elif cid == 0x13401A:
            q = align(p, 16)
            for i in range((e - q) // 80):
                r = q + 80 * i
                markers.append((struct.unpack_from("<I", buf, r)[0], struct.unpack_from("<3f", buf, r + 64)))
                frames.append((markers[-1][0], np.array(struct.unpack_from("<16f", buf, r + 16), np.float64).reshape(4, 4)))
        elif cid == 0x80134100:
            for c2, p2, s2 in chunks(buf, p, e):
                if c2 == 0x134900:
                    q = align(p2, 16)
                    nverts = struct.unpack_from("<H", buf, q + 52)[0]
                elif c2 == 0x134b01:
                    q = align(p2, 0x80)
                    vb = buf[q:p2 + s2]
                elif c2 == 0x134b02:
                    q = align(p2, 16)
                    for i in range((p2 + s2 - q) // 60):
                        r = struct.unpack_from("<3fI3fii4III", buf, q + 60 * i)
                        mats_raw.append((r[3], r[7], r[8], r[14]))    # indices, texture, light material, flags
                elif c2 == 0x134b03:
                    idx_at = align(p2, 16)
    s = DonorSolid(name, h, np.zeros((0, 3), np.float32), pivot=pivot, markers=markers, frames=frames)
    if vb is None or not nverts:
        return s
    stride = len(vb) // nverts
    a = np.frombuffer(vb[:stride * nverts], np.uint8).reshape(nverts, stride)
    f = lambda o, n: a[:, o:o + 4 * n].copy().view("<f4").reshape(nverts, n)
    if stride in (36, 60):
        s.pos, s.normal = f(0, 3), f(12, 3)
        col, s.uv = a[:, 24:28], f(28, 2)
    elif stride == 24:
        s.pos = f(0, 3)
        col, s.uv = a[:, 12:16], f(16, 2)
    else:
        raise ValueError("%s: vertices of %d bytes" % (name, stride))
    s.colour = col[:, [2, 1, 0, 3]].astype(np.float32) / 255.0      # BGRA
    p = idx_at
    for n, tex, light, flags in mats_raw:
        ind = np.frombuffer(buf, "<u2", n, p).astype(np.int64)
        p += 2 * n
        s.materials.append(Material(textures[tex] if 0 <= tex < len(textures) else None, ind, flags,
                                    lights[light] if 0 <= light < len(lights) else None))
    return s


def read_solids(buf, game="Underground"):
    """[DonorSolid] of every solid list in the file."""
    if game != "Underground":
        raise ValueError("%s cars are not read yet" % game)
    out = []
    for cid, p, size in chunks(buf, 0, len(buf)):
        if cid != 0x80134000:
            continue
        for c2, p2, s2 in chunks(buf, p, p + size):
            if c2 == 0x80134010:
                out.append(_read_u1_object(buf, p2, p2 + s2))
    return out


# ---- textures -----------------------------------------------------------------------------------------------------------

@dataclass
class DonorTexture:
    name: str
    hash: int
    width: int
    height: int
    format: int
    compression: int
    data: bytes
    palette: bytes = b""

    def rgba(self):
        """The top mip as (h, w, 4) uint8, or None for a format not known."""
        w, h = self.width, self.height
        fmt = self.format
        fourcc = struct.pack("<I", fmt)
        if fourcc in (b"DXT1", b"DXT3", b"DXT5"):
            from PIL import Image
            bs = 8 if fourcc == b"DXT1" else 16
            size = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * bs
            head = struct.pack("<4sIIIIIII44sIIIIIIIIIIIII", b"DDS ", 124, 0x81007, h, w, size, 0, 1, bytes(44),
                               32, 4, fmt, 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0)
            img = Image.open(io.BytesIO(head + self.data[:size]))
            img.load()
            return np.asarray(img.convert("RGBA")).copy()
        if self.palette and len(self.data) >= w * h:
            pal = np.frombuffer(self.palette, np.uint8).reshape(-1, 4)[:, [2, 1, 0, 3]]
            idx = np.frombuffer(self.data[:w * h], np.uint8).reshape(h, w)
            return pal[idx].copy()
        if fmt in (21, 22) and len(self.data) >= w * h * 4:       # A8R8G8B8, X8R8G8B8
            a = np.frombuffer(self.data[:w * h * 4], np.uint8).reshape(h, w, 4)[:, :, [2, 1, 0, 3]].copy()
            if fmt == 22:
                a[:, :, 3] = 255
            return a
        return None


def read_textures(buf, game="Underground"):
    """{hash: DonorTexture} of every texture pack (0xb3300000) in the file."""
    out = {}
    budget = [64 << 20]
    for cid, p, size in chunks(buf, 0, len(buf)):
        if cid == 0xB3300000:
            out.update(_read_tpk_v1(buf, p, p + size, budget))
    return out


def _walk(buf, p, end, found):
    for cid, q, size in chunks(buf, p, end):
        if cid & 0x80000000:
            _walk(buf, q, q + size, found)
        else:
            found.append((cid, q, size))


def _read_tpk_v1(buf, p, end, budget):
    leaves = []
    _walk(buf, p, end, leaves)
    infos, formats, base, comp = [], [], None, None
    for cid, q, size in leaves:
        if cid == 0x33310004:
            if len(infos) + size // 124 > 1024:
                raise ValueError("Too many car textures.")
            for i in range(size // 124):
                r = q + 124 * i
                name = buf[r + 12:r + 36].split(b"\0")[0].decode("latin-1")
                h, cls, parent, doff, poff, dsize, psize, bsize = struct.unpack_from("<8I", buf, r + 36)
                w, hh = struct.unpack_from("<HH", buf, r + 68)
                compression = buf[r + 74]
                infos.append((name, h, doff, poff, dsize, psize, w, hh, compression))
        elif cid == 0x33310005:
            formats = [struct.unpack_from("<I", buf, q + 32 * i + 20)[0] for i in range(size // 32)]
        elif cid == 0x33310003:
            comp = {}
            for i in range(size // 20):
                hh_, off_, lc_, l_, fl_ = struct.unpack_from("<5I", buf, q + 20 * i)
                comp[hh_] = (off_, lc_)
        elif cid == 0x33320002:
            base = align(q, 0x80)
    out = {}
    if base is None and not comp:
        return out
    for k, (name, h, doff, poff, dsize, psize, w, hh, compression) in enumerate(infos):
        budget[0] -= max(w*hh*4, dsize + psize)
        if budget[0] < 0:
            raise ValueError("Expanded texture pack exceeds 64 MiB.")
        fmt = formats[k] if k < len(formats) else 0
        if comp:
            # each texture packed on its own (JDLZ) at a place of the file: its pixels, then its palette
            if h not in comp:
                continue
            off_, lc_ = comp[h]
            blob = decompress(buf[off_:off_ + lc_])
            data = blob[:dsize]
            pal = blob[poff - doff:poff - doff + psize] if psize else b""
        else:
            data = bytes(buf[base + doff:base + doff + dsize])
            pal = bytes(buf[base + poff:base + poff + psize]) if psize else b""
        out[h] = DonorTexture(name, h, w, hh, fmt, compression, data, pal)
    return out
