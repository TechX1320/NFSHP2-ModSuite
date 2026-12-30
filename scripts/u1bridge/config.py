"""NFS-CfgEd CFG1 v19 car records and their supported PS2 fields.

U1 CarTypeInfo field layout follows the measurements in ZloiKILLER's
hp2donor.py and hp2physics.py (MIT, see LICENSE). Never copy an entire U1
record into HP2. Wheel strides and engine data differ between the games.
"""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import re
import struct
from .jdlz import tokens

SIZE = 3216
MAX_FILE = 16384
LABELS = ('Front left', 'Front right', 'Rear right', 'Rear left')
MODES = ('Auto • U1 wheels', 'U1 wheels + powertrain', 'HP2 template only')
_SYMBOLS = bytes((i+37) % 256 for i in range(256))


@dataclass(frozen=True)
class Wheel:
    x: float
    y: float
    z: float
    radius: float
    width: float
    face: float

    @property
    def draw_y(self):
        # U1 stores an absolute outer face. HP2 adds an offset to the hub.
        return self.face - self.y - (self.width/2 if self.y > 0 else -self.width/2)


@dataclass(frozen=True)
class Config:
    car: str
    model: str
    make: str
    wheels: tuple
    raw: bytes

    @property
    def wheelbase(self):
        return self.wheels[0].x - self.wheels[2].x

    def ground_shift(self, template):
        ground = 0.0
        for i, w in enumerate(self.wheels):
            z, radius = struct.unpack_from('<ff', template, 296+i*32)
            ground += (z-radius) - (w.z-w.radius)
        if not isfinite(ground) or abs(ground/4) > 1:
            raise ValueError("Unexpected HP2 template wheel height.")
        return ground/4

    def fit(self, template):
        return Fit(self.wheels, self.ground_shift(template))

    def powertrain(self):
        # U1 704..819 and HP2 624..739 share their gearbox and engine layout.
        # Keep suspension, inertia tensor, brakes, sound and handling from HP2.
        p = bytearray(self.raw[704:820])
        values = struct.unpack('<6fif8f4f9f', p)
        boost = struct.unpack_from('<9f', self.raw, 820)
        ratios = values[8:16]
        gears = values[6]
        idle, red, limit, inertia = values[16:20]
        curve = tuple(a+b for a,b in zip(values[20:], boost))
        if not (all(isfinite(v) for v in (*values, *boost)) and
                0 < values[0] <= 1.5 and 0 <= values[1] <= red and
                all(.1 <= r <= 15 for r in values[2:4]) and 0 <= values[4] <= 1 and
                0 < values[5] <= 10 and 1 <= gears <= 6 and 0 < values[7] <= 100 and
                -15 <= ratios[0] < 0 and abs(ratios[1]) < .001 and
                all(.05 <= r <= 15 for r in ratios[2:2+gears]) and
                all(0 <= r <= 15 for r in ratios[2:]) and
                100 <= idle < red <= limit <= 25000 and 0 < inertia <= 1 and
                all(0 <= x <= 10 for x in curve) and max(curve) > 0):
            raise ValueError("Invalid U1 powertrain. Use Auto for wheels only.")
        struct.pack_into('<9f', p, 80, *curve)
        return bytes(p)

    def specs(self):
        return dict(zip(('final_front','final_rear','rear_share','gears','idle','redline','limit'),
                        struct.unpack_from('<3f4xi36x3f', self.raw, 712)))

    def describe(self):
        x = self.specs()
        lines = [f"{self.make} {self.car}   •   CFG1 v19",
                 f"Wheelbase {self.wheelbase:.3f} m   •   Tire width {self.wheels[0].width*1000:.0f} mm",
                 "", "Wheel centers in source coordinates (X, Y, Z in m)"]
        for label, w in zip(LABELS, self.wheels):
            lines.append(f"{label}    {w.x:+.3f}    {w.y:+.3f}    {w.z:+.3f}    radius {w.radius:.4f}")
        lines += ["", f"{x['gears']} gears   •   Front / rear final drive {x['final_front']:.3f} / {x['final_rear']:.3f}",
                  f"Rear torque share {x['rear_share']:.0%}   •   Redline {x['redline']:,.0f} rpm",
                  f"Idle {x['idle']:,.0f} rpm   •   Maximum {x['limit']:,.0f} rpm"]
        return '\n'.join(lines)


@dataclass(frozen=True)
class Fit:
    wheels: tuple
    shift: float

    def apply(self, row):
        for i, w in enumerate(self.wheels):
            base = 288+i*32
            struct.pack_into('<5f', row, base, w.x, w.y, w.z+self.shift, w.radius, w.width)
            struct.pack_into('<f', row, base+24, w.draw_y)


def parse_record(raw):
    if len(raw) != SIZE:
        raise ValueError("Incomplete Underground CarTypeInfo.")
    def text(off, width=32):
        return raw[off:off+width].split(b'\0',1)[0].decode('ascii', 'replace').strip().upper()
    car, model, make = text(0), text(32), text(192, 16)
    if (not all(re.fullmatch(r'[A-Z0-9_-]{1,24}', n) for n in (car,model))
            or text(64).replace('/', '\\') != f'CARS\\{model}\\GEOMETRY.BIN'):
        raise ValueError("Invalid .u1car model name or geometry path.")
    wheels = []
    for i, sign in enumerate((1, -1, -1, 1)):
        w = Wheel(*struct.unpack_from('<3f4x2f4xf', raw, 288+i*48))
        if not (-4 <= w.x <= 4 and .25 <= sign*w.y <= 1.6 and -.6 <= w.z <= 1 and
                .12 <= w.radius <= .8 and .05 <= w.width <= .65 and abs(w.draw_y) <= .25):
            raise ValueError(f"Invalid {LABELS[i].lower()} wheel in .u1car.")
        wheels.append(w)
    for a,b in ((wheels[0],wheels[1]),(wheels[2],wheels[3])):
        if max(abs(a.x-b.x),abs(a.y+b.y),abs(a.z-b.z),abs(a.radius-b.radius),
               abs(a.width-b.width),abs(a.face+b.face)) > .015:
            raise ValueError("Asymmetric .u1car wheel pair.")
    c = Config(car, model, make if make.isascii() and make.isprintable() else '', tuple(wheels), raw)
    if not 1.2 <= c.wheelbase <= 5.5:
        raise ValueError("Implausible .u1car wheelbase.")
    return c


def decode(data):
    if (not 40 < len(data) <= MAX_FILE or data[:8] != b'CFG1\x13\0\0\0'
            or data[8:40].split(b'\0',1)[0] != b'NFS-CfgEd by nfsu360'):
        raise ValueError("Expected an NFS-CfgEd .u1car (CFG1 v19).")
    # CFG1 uses a fixed byte alphabet and a headerless JDLZ stream.
    stream = data[40:].translate(_SYMBOLS)
    raw, consumed = tokens(stream, 0, SIZE, len(stream))
    if stream[consumed:] not in (b'', b'\0'):
        raise ValueError("Unrecognized trailing .u1car records.")
    return parse_record(raw)


def load(path):
    with Path(path).open('rb') as f:
        return decode(f.read(MAX_FILE+1))
