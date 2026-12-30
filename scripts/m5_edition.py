"""Isolated BMW edition exports for the original NTSC-U roster.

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


# Verified standard model IDs, internal skin IDs and corresponding paint names.
BASES = {
    19: (b"BMWM5", 6, b"Imola Red"),
    20: (b"BMWZ8", 4, b"Topaz Blue"),
}


def add_editions(data: bytes, options) -> bytes:
    if not options.bases:
        return data
    chunks = _chunks(data)
    i, rows, paints = _tables(chunks)
    for base_id in options.bases:
        name = BASES[base_id][0] + b"HP"
        if any(_text(row, 0) == name for row in rows):
            raise ValueError(f"{name.decode()} already exists. Open the original 64-car source.")
    if len(rows) != SLOT or any(_word(row, 0x534) != n for n, row in enumerate(rows)):
        raise ValueError("This test expects the original 64 sequential internal car IDs.")
    if any(row[0xe5] > 10 for row in rows):
        raise ValueError("This roster exceeds the menu limit of ten skins per car.")
    if any(_word(color, 0) >= SLOT for color in paints):
        raise ValueError("Unexpected paint owner. The new car ID may be occupied.")
    cars_out, colors_out = [], []
    for slot, base_id in enumerate(options.bases, SLOT):
        model, skin, paint_name = BASES[base_id]
        base = rows[base_id]
        path = b"CARS\\" + model + b"\\GEOMETRY."
        if ([_text(base, k) for k in (0, 32, 64, 96)] !=
                [model, model, path + b"BIN", path + b"LZC"] or base[0xe4] or
                skin not in base[0x544:0x544+base[0xe5]] or _word(base, 0x538)):
            raise ValueError(f"{model.decode()} model, geometry or paint list differs from the tested layout.")
        paint = [p for p in paints if _word(p, 0) == base_id and _word(p, 4) == skin
                 and _text(p, 8) == paint_name]
        if len(paint) != 1:
            raise ValueError(f"Expected one {model.decode()} {paint_name.decode()} paint.")
        car = bytearray(base)
        car[:32] = (model + b"HP").ljust(32, bytes(1))
        car[0xe4:0xe6] = bytes((1, 1))
        car[0x520:0x534] = bytes(20)  # no automatic AI entry
        struct.pack_into("<I", car, 0x534, slot)
        struct.pack_into("<I", car, 0x53c, STARTER)
        car[0x544:0x554] = bytes([skin]) + bytes(15)
        struct.pack_into("<I", car, 0x554, 1)
        for offset in range(0x2c0, 0x2f0, 4):
            value, = struct.unpack_from("<f", base, offset)
            if not math.isfinite(value):
                raise ValueError("Invalid BMW power curve.")
            struct.pack_into("<f", car, offset, value * (1 + options.boost / 100))
        cars_out.append(bytes(car))
        colors_out.append(struct.pack("<I", slot) + paint[0][4:])

    # Preserve the alignment after the two tables, then restore the exact size.
    tail = next((n for n in range(i+3, len(chunks)) if chunks[n] == (0, bytes(4096))), None)
    if tail is None or chunks[i+2] != (0, bytes(32)):
        raise ValueError("No verified padding available for a size-neutral addition.")
    increase = (STRIDE + 64) * len(cars_out)
    pad = (32 - increase) % 128
    chunks[i] = CAR, chunks[i][1] + b"".join(cars_out)
    chunks[i+1] = PAINT, chunks[i+1][1] + b"".join(colors_out)
    chunks[i+2] = 0, bytes(pad)
    chunks[tail] = 0, bytes(4096 - (increase + pad - 32))
    result = b"".join(struct.pack("<II", tag, len(buf)) + buf for tag, buf in chunks)
    parsed = _chunks(result)
    _, cars2, colors2 = _tables(parsed)
    if (len(result) != len(data) or parsed != chunks or cars2 != rows + cars_out
            or colors2 != paints + colors_out):
        raise ValueError("Expanded roster round-trip verification failed.")
    return result


def add_m5(data: bytes) -> bytes:
    from edition_slus import TrialOptions
    return add_editions(data, TrialOptions((19,)))


def build_m5_trial(disc: DirectISO, output: Path, log=print):
    """Original data-only baseline for comparison with the patched trial."""
    return build_edition_trial(disc, output, None, log)


def _pair_paths(disc):
    paths = {name: [n for n in disc.files if Path(n).name == name]
             for name in ("GLOBALB.BUN", "GLOBALB.LZC")}
    if any(len(hits) != 1 for hits in paths.values()):
        raise ValueError("Both GLOBALB paths must be resolved exactly once.")
    raw, packed = (hits[0] for hits in paths.values())
    if Path(raw).parent != Path(packed).parent:
        raise ValueError("The GLOBALB paths do not form a pair.")
    return raw, packed


def menu_estimate(rows):
    """Ordinary free selection, before rewards, cheats or mode overrides.

    0x183C70 populates the player table. 0x194548 skips status 3, tracks
    total and unlocked nodes separately, then 0x197C28 displays that pair.
    """
    statuses = [_word(row, 0x53c) for row in rows if row[0x40]]
    return statuses.count(STARTER), len(statuses) - statuses.count(3)


def roster_preview(disc):
    """Read the saved roster without staging more files or writing an ISO."""
    raw, _ = _pair_paths(disc)
    staged = disc.path(raw)
    _, rows, _ = _tables(_chunks(staged.read_bytes() if staged.is_file() else disc.original(raw)))
    if len(rows) != SLOT:
        raise ValueError(f"Found {len(rows)} cars. Open the original 64-car source, "
                         "not an earlier experimental image.")
    road = {_text(r, 0) for r in rows if not r[0xe4] and _word(r, 0x538) == 0}
    hp = {_text(r, 0) for r in rows if r[0xe4]}
    return (sum(name+b"HP" in hp for name in road), len(road),
            *menu_estimate(rows))


def build_edition_trial(disc: DirectISO, output: Path, options, log=print):
    from edition_slus import patch_executable, TrialOptions, trial_signature
    baseline = options is None
    options = options or TrialOptions((19,))
    if output.exists() or output.is_symlink():
        raise ValueError("The experiment needs a new output filename.")
    if not disc.slus:
        raise ValueError("This test requires the NTSC-U SLUS_203.62 layout.")
    raw, packed = _pair_paths(disc)
    changes = disc.changes()

    def current(name):
        return changes[name] if name in changes else disc.original(name)

    bun, lzc = current(raw), current(packed)
    if decompress_lzc_bytes(lzc) != bun:
        raise ValueError("Synchronize the existing GLOBALB pair before exporting.")
    if not options.bases and len(_tables(_chunks(bun))[1]) != SLOT:
        raise ValueError("Start a race-only test from the original 64-car source.")
    expected_slus = current(SLUS)
    if not baseline:
        expected_slus = patch_executable(expected_slus, options)
        if options.bases:
            log(f"SLUS test • {options.count} car slots, compact selection table and separate BMW curves.")
        log(f"Debug HUD {options.debug_hud}, Super easy AI {options.easy_ai}")
        changes[SLUS] = expected_slus
    enlarged = add_editions(bun, options)
    if options.bases:
        for n, car_id in enumerate(options.ids, 65):
            log(f"{car_id} • slot {n}, {100 + options.boost}% of the saved base power curve.")
        changes[raw] = enlarged
        changes[packed] = build_lzc_bytes(enlarged, template=lzc)
    disc.check_source()
    # A disposable overlay keeps both the normal cache and its incremental
    # build receipt intact, including when an export fails.
    with tempfile.TemporaryDirectory(dir=disc.workspace, prefix="m5-") as temp:
        trial = DirectISO(disc.source, Path(temp), disc.files)
        if trial.key != disc.key:
            raise RuntimeError("Source changed during test export.")
        for name, payload in changes.items():
            path = trial.path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        result = trial.build(output, log=log)
    image = ISOIndex(output, disc.files)
    if (image.original(raw) != enlarged or decompress_lzc_bytes(image.original(packed)) != enlarged
            or not image.slus or image.original(SLUS) != expected_slus):
        raise RuntimeError("Test output failed read-back. Discard the experimental image.")
    _, records, _ = _tables(_chunks(image.original(raw)))
    if not baseline:
        actual = trial_signature(image.original(SLUS))
        if actual is None or (actual.bases, actual.debug_hud, actual.easy_ai) != (
                options.bases, options.debug_hud, options.easy_ai):
            raise RuntimeError("Exported SLUS does not match the edition plan.")
    if len(records) != options.count:
        raise RuntimeError("Exported car count does not match the edition plan.")
    for n, expected in enumerate(options.ids, SLOT):
        row = records[n]
        if (_text(row, 0).decode() != expected or row[0xe4] != 1 or
                _word(row, 0x534) != n or _word(row, 0x53c) != STARTER):
            raise RuntimeError(f"{expected} failed the starter eligibility check.")
    log(f"Verified {len(records)} database records and the selected executable. "
        "Check menu and race behavior in PCSX2.")
    return result
