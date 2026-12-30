"""Independent, bounded traffic verification against the selected ISO, without staging."""
from dataclasses import dataclass
from pathlib import Path

from direct_iso import ISOIndex, SLUS
from ea_comp_lzc import decompress_lzc_bytes
from traffic_unlocker import PATCH_GROUP_DATA, OPTION_INFO, analyze_globalb_group, analyze_slus


@dataclass(frozen=True)
class TrafficReport:
    path: Path
    counts: dict[str, dict]
    matches: bool | None

    @property
    def ready(self):
        return all(self.counts[name]["status"] == "Applied"
                   for name in ("traffic_core", "slus_runtime"))

    @property
    def summary(self):
        def describe(name):
            entry = self.counts[name]
            total = sum(entry[k] for k in ("stock", "patched", "conflict", "missing"))
            return f"{entry['patched']}/{total} · {entry['status']}"
        return f"Traffic {describe('traffic_core')}  |  SLUS {describe('slus_runtime')}"

    def detail(self):
        rows = [str(self.path), "", self.summary, "GLOBALB.BUN and decoded LZC match."]
        if self.matches is not None:
            rows.append("Matches workspace files." if self.matches else "Different from workspace files.")
        rows.append("")
        rows.extend(f"{OPTION_INFO[key][0]} — {self.counts[key]['status']}" for key in PATCH_GROUP_DATA)
        return "\n".join(rows)


def verify_image(path: Path, *, names=(), expected=None) -> TrafficReport:
    """Read both GLOBALB entries (including every mirror) and the current SLUS extent."""
    iso = ISOIndex(path, names)
    def locate(filename):
        hits = [name for name in iso.files if Path(name).name == filename]
        if len(hits) != 1:
            raise ValueError(f"Expected one {filename} path in the ISO, found {len(hits)}.")
        return hits[0]

    if not iso.slus:
        raise ValueError("The ISO has no SLUS_203.62. Check the disc region.")
    bun_name = locate("GLOBALB.BUN")
    lzc_name = locate("GLOBALB.LZC")
    if Path(bun_name).parent != Path(lzc_name).parent:
        raise ValueError("GLOBALB companions have different archive paths.")
    bun, lzc, exe = (iso.original(key) for key in (bun_name, lzc_name, SLUS))
    iso.check_source()
    if decompress_lzc_bytes(lzc) != bun:
        raise ValueError("GLOBALB.BUN and decoded GLOBALB.LZC differ inside the ISO.")
    counts = {key: analyze_globalb_group(bun, key) for key in PATCH_GROUP_DATA}
    counts["slus_runtime"] = analyze_slus(exe)
    return TrafficReport(path, counts, None if expected is None else (bun, lzc, exe) == expected)


def verify_saved_traffic(disc, output: Path):
    """Use the actual output directory and ZDIR, never workspace offsets or a patch receipt."""
    if not disc.slus or not disc.path(SLUS).is_file():
        return None
    pair = [name for name in disc.files if Path(name).name in ("GLOBALB.BUN", "GLOBALB.LZC")
            and disc.path(name).is_file()]
    if not pair:
        return None
    if len(pair) != 2:
        raise ValueError("Cannot verify an incomplete or ambiguous GLOBALB pair.")
    bun, lzc = sorted(pair)
    expected = tuple(disc.path(key).read_bytes() for key in (bun, lzc, SLUS))
    report = verify_image(output, names=pair, expected=expected)
    if not report.matches:
        raise RuntimeError("Saved ISO differs from workspace GLOBALB or SLUS. Check the selected image.")
    return report
