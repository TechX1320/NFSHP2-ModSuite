"""NTSC-U HP road-car experiment. Only accepts the two identified inputs.

The caller supplies its own executable. Constants below describe specific HP2
data structures, EE virtual addresses and the ModSuite additions. No game
executable or general-purpose binary editing interface is distributed.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import struct

from traffic_unlocker import CLEAN_SLUS_SHA256
from hp2_profiles import CODE_AT, STOCK, read_code, change_code

TRAFFIC_SHA256 = "01c35b1414f19ecf8fed94c448f1239f4044c08e2207d5595476a25fb5d1be8e"
SUPPORTED = frozenset((CLEAN_SLUS_SHA256, TRAFFIC_SHA256))
BIAS = 0xFF000
SAMPLES = 32
CURVE_SIZE = 0x94
CURVE_BASE = 0x2AAE00
LOOKUP = 0x2AA9A0
LANG = LOOKUP + 0x40
HEADER = struct.Struct("<8I")
OLD_RX = (1, 0x1000, 0x100000, 0x100000, 0x1AA9A0, 0x1AA9A0, 5, 4096)
OLD_RW = (1, 0x1AC000, 0x2AB000, 0x2AB000, 0x8741B, 0x928FC, 6, 4096)
# Only touch the verified empty interval between the two existing load ranges.
# Keep the writable end (including BSS), permissions, file size and offset bias.
NEW_RX = (1, 0x1000, 0x100000, 0x100000, 0x1AAA20, 0x1AAA20, 5, 4096)
NEW_RW = (1, 0x1ABE00, CURVE_BASE, CURVE_BASE, 0x8761B, 0x92AFC, 6, 4096)
MENU_STRIDE = 20
MENU_BOUNDARY = 0x600
FLAG = 14

# The streaming loader at 0x1AC608 reads min(file size, limit) and skips
# registration at 0x1AC6B8 when the index end exceeds that temporary read.
# Allocation, read and bounds check all use s1. Keep the original instruction
# for packs that fit and change only its immediate on recognized US builds.
TEXTURE_READ = 0x1AC630
READ_128K = 0x3C110002
READ_192K = 0x3C110003


def texture_read_limit(plan):
    return 0x30000 if getattr(plan, 'large_textures', False) else 0x20000


@dataclass(frozen=True)
class TrialOptions:
    # Source record IDs, in append order.
    bases: tuple[int, ...] = (19, 20)
    boost: int = 10
    debug_hud: bool = False
    easy_ai: bool = False
    save_code: str = ""

    def __post_init__(self):
        if self.bases not in ((19,), (20,), (19, 20), ()):
            raise ValueError("Choose the standard M5, Z8 or both.")
        if type(self.boost) is not int or self.boost not in range(0, 31):
            raise ValueError("Choose a whole power increase from 0 to 30 percent.")
        if not self.bases and not (self.debug_hud or self.easy_ai):
            raise ValueError("Select a car or an optional experiment.")

    @property
    def count(self):
        return 64 + len(self.bases)

    @property
    def ids(self):
        return tuple("BMWM5HP" if n == 19 else "BMWZ8HP" for n in self.bases)


def _menu_plan(count, *, extended=False):
    # The original 0x18 entry uses a word at +20 only for a boolean.
    # Two unused bytes follow the maximum of ten skin IDs at +4..+13.
    # Move the boolean to byte 14. Skin count remains a word at +16.
    # The player name at +0x600 and the player-to-player stride never move.
    size = count * MENU_STRIDE
    if count not in (range(65, 75) if extended else (65, 66)) or size > MENU_BOUNDARY:
        raise ValueError("Roster exceeds reserved menu memory.")
    plan = {}
    for address in (0x1837C8, 0x1878E0, 0x187934, 0x187958, 0x1879B8,
                    0x187A04, 0x187A20, 0x194618):
        plan[address] = (24, MENU_STRIDE)
    for address in (0x187D50, 0x187D68, 0x247F80, 0x247F98):
        plan[address] = (0xFFE8, 0x10000 - MENU_STRIDE)
    for address in (0x18792C, 0x187D44, 0x247F74):
        plan[address] = (MENU_BOUNDARY, size)
    for address in (0x1837A8, 0x188CC0, 0x196100, 0x24B350):
        plan[address] = (63, count - 1)
    # Championship/event eligibility and random AI pools retain their own
    # rules. Extend free selection, curve setup, names and actual counters.
    for address in (0x183BD4, 0x183C5C, 0x183D30, 0x187FF4, 0x188D40,
                    0x194610, 0x24B318):
        plan[address] = (64, count)
    return plan


def _curve_lookup(base=CURVE_BASE):
    # HP2 calls the same function during initialization and vehicle physics.
    # v0 enters with the original table's high part. Select a different
    # base for the extra descriptors and keep the original 148-byte stride.
    # The EE multiply also returns the low product in a0.
    adjusted = base + 0x80 - 64 * CURVE_SIZE
    return (
        0x2C830040,             # sltiu v1,a0,64
        0x14600006,             # bnez v1,original (word 8)
        0x24030094,             # delay slot, row size for either path
        0x3C020000 | ((adjusted + 0x8000) >> 16),
        0x24420000 | (adjusted & 0xffff),
        0x00832018,             # mult a0,a0,v1
        0x03E00008,             # jr ra
        0x00821021,             # addu v0,a0,v0
        0x08000000 | (0x188DE0 >> 2), 0,  # original multiply and return
    )


def _language_lookup(bases):
    # Use the original localized model names for the new IDs. Preserve
    # the actual car ID, logo, thumbnail and model reference in GLOBALB.
    return (
        0x2C820040,                 # sltiu v0,a0,64
        0x14400004, 0,               # bnez v0,original (word 6)
        0x2484FFC0,                  # addiu a0,a0,-64
        0x24840000 | bases[0],       # addiu a0,a0,source ID
        0,
        0x08000000 | (0x187E80 >> 2), 0,  # use native CarLanguageInfo search
    )


# For a custom roster, keep a per-slot language map in the unused part of
# the lookup area. Ten 148-byte descriptors fit between the code and old RW.
MAP = LANG + 32
EXTRA = NEW_RX[2] + NEW_RX[5]
MAX_ADDITIONS = (OLD_RW[2] - EXTRA) // CURVE_SIZE
EXT_RW = (1, EXTRA - BIAS, EXTRA, EXTRA, OLD_RW[4] + OLD_RW[2] - EXTRA,
          OLD_RW[5] + OLD_RW[2] - EXTRA, 6, 4096)


@dataclass(frozen=True)
class RosterPlan:
    bases: tuple[int, ...]
    debug_hud: bool = False
    easy_ai: bool = False
    save_code: str = ""
    large_textures: bool = False

    def __post_init__(self):
        if self.large_textures and not self.bases:
            raise ValueError("Extended texture reads require an expanded roster.")
        if len(self.bases) > MAX_ADDITIONS or any(type(n) is not int or n not in range(64)
                                                 for n in self.bases):
            raise ValueError("Select up to ten additions from the original roster.")

    @property
    def count(self):
        return 64 + len(self.bases)


def _mapped_names():
    # Leave all retail IDs alone. Map only the language lookup to its
    # original car while retaining the new physical ID and separate curve.
    return (0x2C820040, 0x14400004, 0x3C02002B, 0x00441021,
            0x90440000 | ((MAP - 64) & 0xffff), 0, 0x08000000 | (0x187E80 >> 2), 0)


def _write_plan(exe, options):
    """Produce a deterministic result from an already authenticated baseline."""
    data = bytearray(exe)
    extended = isinstance(options, RosterPlan)
    base = EXTRA if extended else CURVE_BASE

    def replace(address, old, new):
        where = address - BIAS
        if struct.unpack_from("<I", data, where)[0] != old:
            raise ValueError(f"Unexpected NTSC-U instruction at 0x{address:X}.")
        struct.pack_into("<I", data, where, new)

    if options.bases:
        if options.save_code:
            change_code(data, options.save_code)
        if (HEADER.unpack_from(data, 52) != OLD_RX or HEADER.unpack_from(data, 84) != OLD_RW
                or any(data[LOOKUP - BIAS:OLD_RW[1]])):
            raise ValueError("The expected NTSC-U segment layout or empty interval is missing.")
        HEADER.pack_into(data, 52, *NEW_RX)
        HEADER.pack_into(data, 84, *(EXT_RW if extended else NEW_RW))
        for address, (old, new) in _menu_plan(options.count, extended=extended).items():
            where = address - BIAS
            if struct.unpack_from("<H", data, where)[0] != old:
                raise ValueError(f"Unexpected roster layout at 0x{address:X}.")
            struct.pack_into("<H", data, where, new)
        replace(0x1837C4, 0xAC400014, 0xA0400000 | FLAG)  # clear entry flag
        replace(0x1878F4, 0xAC880014, 0xA0880000 | FLAG)  # write flag
        replace(0x187A2C, 0x8C430014, 0x90430000 | FLAG)  # read flag
        replace(0x188DD8, 0x24030094, 0x08000000 | (LOOKUP >> 2))
        replace(0x188D34, 0x0C061FA0, 0x0C000000 | (LANG >> 2))
        if extended and options.large_textures:
            replace(TEXTURE_READ, READ_128K, READ_192K)
        if extended:
            data[MAP-BIAS:MAP-BIAS+len(options.bases)] = bytes(options.bases)
        names = _mapped_names() if extended else _language_lookup(options.bases)
        for address, routine in ((LOOKUP, _curve_lookup(base)), (LANG, names)):
            struct.pack_into(f"<{len(routine)}I", data, address - BIAS, *routine)
        # Initialize descriptors as the retail 32-sample constructor does.
        # The original GLOBALB loader computes the real samples at load time.
        for i in range(len(options.bases)):
            row = base + i * CURVE_SIZE
            struct.pack_into("<32fIIfff", data, row - BIAS, *([4.] * 31 + [0.]),
                             row, SAMPLES, 0., 1., float(SAMPLES - 1))
    if options.debug_hud:
        for site in (0x1812C8, 0x1812E4):
            replace(site, 0x8F82AF24, 0x24020001)
    if options.easy_ai:
        replace(0x193350, 0x8F82B168, 0x24020001)
    return bytes(data)


def patch_executable(exe: bytes, options: TrialOptions | RosterPlan) -> bytes:
    if sha256(exe).hexdigest() not in SUPPORTED:
        raise ValueError("Use a clean NTSC-U SLUS_203.62 or that exact executable with only "
                         "the suite's traffic patch. Other builds and repeated expansions are unsupported.")
    result = _write_plan(exe, options)
    if len(result) != len(exe):
        raise ValueError("SLUS size changed.")
    return result


def _retail_image(exe, plan):
    """Undo only this suite's known sites, then authenticate and reproduce."""
    data = bytearray(exe)
    if plan.bases:
        if isinstance(plan, RosterPlan) and plan.large_textures:
            struct.pack_into("<I", data, TEXTURE_READ-BIAS, READ_128K)
        if plan.save_code:
            data[CODE_AT:CODE_AT+10] = STOCK.encode("ascii")
        HEADER.pack_into(data, 52, *OLD_RX)
        HEADER.pack_into(data, 84, *OLD_RW)
        data[LOOKUP-BIAS:OLD_RW[1]] = bytes(OLD_RW[2]-LOOKUP)
        for addr, (old, _) in _menu_plan(plan.count, extended=True).items():
            struct.pack_into("<H", data, addr-BIAS, old)
        for addr, value in ((0x1837C4, 0xAC400014), (0x1878F4, 0xAC880014),
                            (0x187A2C, 0x8C430014), (0x188DD8, 0x24030094),
                            (0x188D34, 0x0C061FA0)):
            struct.pack_into("<I", data, addr-BIAS, value)
    if plan.debug_hud:
        for addr in (0x1812C8, 0x1812E4):
            struct.pack_into("<I", data, addr-BIAS, 0x8F82AF24)
    if plan.easy_ai:
        struct.pack_into("<I", data, 0x193350-BIAS, 0x8F82B168)
    clean = bytes(data)
    if sha256(clean).hexdigest() not in SUPPORTED or patch_executable(clean, plan) != exe:
        raise ValueError("Unrecognized SLUS changes. Open a clean US project.")
    return clean


def unstage_executable(exe):
    if sha256(exe).hexdigest() in SUPPORTED:
        return exe, RosterPlan(())
    current = trial_signature(exe)
    if current is None:
        raise ValueError("Unsupported executable. Use the clean NTSC-U SLUS or the suite's traffic patch.")
    return _retail_image(exe, current), current


def trial_signature(exe):
    """Report only recognized ModSuite experiments, including the two optional controls."""
    if len(exe) != 2321608:
        return None
    has_extra = HEADER.unpack_from(exe, 52) == NEW_RX
    hud = all(struct.unpack_from("<I", exe, x-BIAS)[0] == 0x24020001 for x in (0x1812C8, 0x1812E4))
    ai = struct.unpack_from("<I", exe, 0x193350-BIAS)[0] == 0x24020001
    if not has_extra and not (hud or ai):
        return None
    bases = ()
    if has_extra:
        try:
            save_code = read_code(exe)
        except ValueError:
            return None
        first = exe[LANG + 16 - BIAS]
        count = exe[0x194610 - BIAS]
        if HEADER.unpack_from(exe, 84) == EXT_RW:
            if not 65 <= count <= 64 + MAX_ADDITIONS:
                return None
            try:
                enlarged = struct.unpack_from("<I", exe, TEXTURE_READ-BIAS)[0] == READ_192K
                plan = RosterPlan(tuple(exe[MAP-BIAS:MAP-BIAS+count-64]), hud, ai, save_code, enlarged)
                _retail_image(exe, plan)
                return plan
            except ValueError:
                return None
        bases = (19, 20) if count == 66 and first == 19 else (first,)
        if count != 64 + len(bases) or first not in (19, 20):
            return None
    if has_extra and save_code:
        try:
            options = TrialOptions(bases, 0, hud, ai, save_code)
            _retail_image(exe, options)
            return options
        except ValueError:
            return None
    options = TrialOptions(bases, 0, hud, ai)
    digest = sha256(exe).hexdigest()
    return options if digest in BUILDS.get((bases, hud, ai), ()) else None


# SHA-256 references for independently identifying outputs without a clean ISO.
BUILDS = {
    ((19,), False, False): (
        "16a8f404b14f89e935992b9ff0b3c731eacc919c8da77f5efd3ac7c59d9a3a61",
        "89a383a1162b0cd931c42302ec66a860064b4806b2276d325f90842ea211225b",
    ),
    ((19,), False, True): (
        "90b2c887c0f935e4ef794e7122916f1a68c0ecf933f1358e2d3d664afc324638",
        "93f0d6579fe4573a9109e73c6bb8fce4a49687d69efd67ffb8d1fcf83d0eba61",
    ),
    ((19,), True, False): (
        "ddb73eff9d35bac82deb96f0352b5ee4872042b267ac8991649438aed21c21df",
        "7008b0523f29826350cf07dadba73d0ed5a98d02bd11737c52f07235b02a3172",
    ),
    ((19,), True, True): (
        "54db29bd80cf59512063579b8cc31a1de22a1887c3950c7d060ac2a6ad4e4927",
        "e03645a33be5ff72ccd9e30bdd11d4511a1406ddb91767a9e7a5273b1025fa3d",
    ),
    ((20,), False, False): (
        "5072331ad3ef969001332563c779c907a1fe03207c2c9c99bead3ab3b8c74e2b",
        "ae9727ba2fc02d635f492a3bbc0b8580510b0fda6eae53d8d872ce2e6fe4a54e",
    ),
    ((20,), False, True): (
        "31257d6bfcc968532760f45b1d2e305ef5b62d768ba27d3d84ff55111b52a28b",
        "5bee66d699a6ce22de888c516c86ce7d04578b94b33e6abe4fbad59acdd0865c",
    ),
    ((20,), True, False): (
        "71fb921cca68faf3ed469d723fcd643e4b12021ffb9f9ec2456b5643a11a2136",
        "4098a1da1283eac316ec85beca38c2c1fe738e7a33f888a188eb54c0c66696c8",
    ),
    ((20,), True, True): (
        "53d7c67d81214cba534c140da091302cc354efcd0391a12e60685c6ed71c450c",
        "e2960cc12482e60b20ccec4e14c2adae85efb9b8df762a55308252bdd331ab95",
    ),
    ((19, 20), False, False): (
        "c2fe61f05fb316b2c32880bff8e4fe99c019b9c1805b577522c864d41ed4c5d5",
        "4bd6974f430177cc58d8725a21244410767832b0a20531bb85bb1e66f06d6559",
    ),
    ((19, 20), False, True): (
        "a98ba4490505fec1d4d9055a3e276802192977bb830b9a03a1b4740c807478fb",
        "87f73b259005181d8387324183d7ef831ca05b112aec580353f98a570ebadec4",
    ),
    ((19, 20), True, False): (
        "43bd77e82b220c30221725fef98e32c7cdefe02029e1ab505ab5f6e14b2101af",
        "79ea9b1837f6d0d8f2ab6494eafbae21db85e115ec678f3dc95cd550114bea9b",
    ),
    ((19, 20), True, True): (
        "7de03ac6aeeb2f838da87d3a91fbe411a2937af016289d34e7745521914d3653",
        "4059b216808216712b02ad09b21647c339305696e472e4467af683f3d5a9b773",
    ),
    ((), False, True): (
        "d5cbae3c1e7a9730edfeedf86d62ef6c9f327c5aa87e71de26f8eb02b325cde7",
        "7e34fee2244972464999146925bd1e7e97c28ed691a91f5ebf01f00c3f39cc6f",
    ),
    ((), True, False): (
        "fdf49beafd1ad4de3e85baed2a00f1929e42b823d86f3bda329ab0cca32f9a80",
        "9c8a6865977201b783e071238b674b27fdf18c31dd0551cc10eb3b19c6221f8a",
    ),
    ((), True, True): (
        "9cc3d5d9dc440283372fe218570e37a3c8ff41ec7c547ba1bbf3ab688d3332a9",
        "cc922e12942fcf1631edab1c7a34954761f95433c9cd16b71a9f93c1e1d0acad",
    ),
}
