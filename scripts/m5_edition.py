"""One isolated GLOBALB experiment for the NTSC-U 64-car layout.

The frontend and game runtime may still enforce the original roster size.
Neither a working ISO nor the user's saved pair is modified by this export.
"""
from __future__ import annotations

import math
from pathlib import Path
import struct
import tempfile

from direct_iso import DirectISO, ISOIndex, SLUS
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes

CAR = 0x34600
PAINT = 0x34601
STRIDE = 0x560
SLOT = 64
NAME = b"BMWM5HP"
M5 = 19
RED = 6
STARTER = 0  # Same eligibility as the retail M5 and the playable-traffic patch.


def _chunks(data):
    result = []
    offset = 0
    while offset < len(data):
        if offset + 8 > len(data):
            raise ValueError("Truncated GLOBALB chunk header.")
        tag, size = struct.unpack_from("<II", data, offset)
        end = offset + 8 + size
        if end > len(data):
            raise ValueError("GLOBALB chunk exceeds bundle size.")
        result.append((tag, data[offset + 8:end]))
        offset = end
    return result


def _tables(chunks):
    tags = [tag for tag, _ in chunks]
    if tags.count(CAR) != 1 or tags.count(PAINT) != 1 or tags.index(PAINT) != tags.index(CAR) + 1:
        raise ValueError("Missing or ambiguous GLOBALB vehicle and paint tables.")
    i = tags.index(CAR)
    cars, colors = chunks[i][1], chunks[i+1][1]
    if cars[:8] != b"\x11"*8 or (len(cars)-8) % STRIDE or len(colors) % 64:
        raise ValueError("Unsupported vehicle or paint record layout.")
    rows = [cars[o:o+STRIDE] for o in range(8, len(cars), STRIDE)]
    paints = [colors[o:o+64] for o in range(0, len(colors), 64)]
    return i, rows, paints


def _word(payload, offset):
    return struct.unpack_from("<I", payload, offset)[0]


def _text(payload, offset):
    return payload[offset:offset+32].split(b"\x00", 1)[0]


def add_m5(data: bytes) -> bytes:
    chunks = _chunks(data)
    i, rows, paints = _tables(chunks)
    if any(_text(row, 0) == NAME for row in rows):
        raise ValueError("BMWM5HP already exists. Open the original 64-car source.")
    if len(rows) != SLOT or any(_word(row, 0x534) != n for n, row in enumerate(rows)):
        raise ValueError("This test expects the original 64 sequential internal car IDs.")
    if any(_word(color, 0) >= SLOT for color in paints):
        raise ValueError("Unexpected paint owner. The new car ID may be occupied.")
    base = rows[M5]
    if ([_text(base, k) for k in (0, 32, 64, 96)] !=
            [b"BMWM5", b"BMWM5", b"CARS\\BMWM5\\GEOMETRY.BIN", b"CARS\\BMWM5\\GEOMETRY.LZC"]
            or base[0xe4] or RED not in base[0x544:0x544+base[0xe5]]):
        raise ValueError("The standard BMW M5 record, geometry or paint list differs from the tested layout.")
    paint = [p for p in paints if _word(p, 0) == M5 and _word(p, 4) == RED and _text(p, 8) == b"Imola Red"]
    if len(paint) != 1:
        raise ValueError("Expected one BMW M5 Imola Red paint record.")

    # Match the observed single-skin HP layout. Preserve the BMW base ID, both
    # geometry paths, wheels, engine sound, camera and existing transmission tune.
    car = bytearray(base)
    car[:32] = NAME.ljust(32, b"\0")
    car[0xe4:0xe6] = b"\x01\x01"
    car[0x520:0x534] = bytes(20)  # native HP opponent weights
    struct.pack_into("<I", car, 0x534, SLOT)
    # Eligibility is separate from the HP marker at +0xe4. No changes to
    # existing car IDs, career rewards, executable or player profile here.
    struct.pack_into("<I", car, 0x53c, STARTER)
    car[0x544:0x554] = bytes([RED]) + bytes(15)
    struct.pack_into("<I", car, 0x554, 1)
    for offset in range(0x2c0, 0x2f0, 4):
        value, = struct.unpack_from("<f", base, offset)
        if not math.isfinite(value):
            raise ValueError("Invalid M5 power curve.")
        struct.pack_into("<f", car, offset, value * 1.10)
    color = struct.pack("<I", SLOT) + paint[0][4:]

    # Two verified zero-filled chunks absorb the extra data. Keep the following
    # chunks' 128-byte alignment and the total BUN length exactly as found.
    tail = next((n for n in range(i+3, len(chunks)) if chunks[n] == (0, bytes(4096))), None)
    if tail is None or chunks[i+2] != (0, bytes(32)):
        raise ValueError("No verified padding available for a size-neutral addition.")
    chunks[i] = CAR, chunks[i][1] + car
    chunks[i+1] = PAINT, chunks[i+1][1] + color
    chunks[i+2] = 0, b""
    chunks[tail] = 0, bytes(4096 - (STRIDE + 64 - 32))
    result = b"".join(struct.pack("<II", tag, len(buf)) + buf for tag, buf in chunks)
    parsed = _chunks(result)
    _, cars2, colors2 = _tables(parsed)
    if (len(result) != len(data) or parsed != chunks or cars2 != rows + [bytes(car)]
            or colors2 != paints + [color] or _word(cars2[-1], 0x534) != SLOT):
        raise ValueError("Expanded roster round-trip verification failed.")
    return result


def build_m5_trial(disc: DirectISO, output: Path, log=print):
    if output.exists() or output.is_symlink():
        raise ValueError("The M5 experiment needs a new output filename.")
    if not disc.slus:
        raise ValueError("This test requires the NTSC-U SLUS_203.62 layout.")
    paths = {name: [n for n in disc.files if Path(n).name == name]
             for name in ("GLOBALB.BUN", "GLOBALB.LZC")}
    if any(len(hits) != 1 for hits in paths.values()):
        raise ValueError("Both GLOBALB paths must be resolved exactly once.")
    raw, packed = (hits[0] for hits in paths.values())
    if Path(raw).parent != Path(packed).parent:
        raise ValueError("The GLOBALB paths do not form a pair.")
    changes = disc.changes()
    def current(name):
        return changes[name] if name in changes else disc.original(name)
    bun, lzc = current(raw), current(packed)
    if decompress_lzc_bytes(lzc) != bun:
        raise ValueError("Synchronize the existing GLOBALB pair before exporting.")
    enlarged = add_m5(bun)
    log("BMWM5HP • slot 65, Imola Red, 110% of the saved M5 power curve.")
    changes[raw] = enlarged
    changes[packed] = build_lzc_bytes(enlarged, template=lzc)
    disc.check_source()
    # A disposable overlay keeps both the normal cache and its incremental
    # build receipt intact, including when an export fails.
    with tempfile.TemporaryDirectory(dir=disc.workspace, prefix="m5-") as temp:
        trial = DirectISO(disc.source, Path(temp), disc.files)
        if trial.key != disc.key:
            raise RuntimeError("Source changed during M5 export.")
        for name, payload in changes.items():
            path = trial.path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        result = trial.build(output, log=log)
    image = ISOIndex(output, disc.files)
    if (image.original(raw) != enlarged or decompress_lzc_bytes(image.original(packed)) != enlarged
            or not image.slus or image.original(SLUS) != current(SLUS)):
        raise RuntimeError("M5 output failed read-back. Discard the experimental image.")
    _, records, _ = _tables(_chunks(image.original(raw)))
    added = records[-1]
    if (len(records) != SLOT + 1 or _text(added, 0) != NAME or added[0xe4] != 1
            or _word(added, 0x53c) != STARTER):
        raise RuntimeError("BMWM5HP failed the starter eligibility check.")
    log("Verified 65 records, BMWM5HP edition flag and starter eligibility 0. Test on a new profile.")
    return result
