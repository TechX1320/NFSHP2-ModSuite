#!/usr/bin/env python3
"""
NFS Hot Pursuit 2 PS2 GLOBALB.BUN/GLOBALB.LZC experimental car editor

First-pass research/modding tool for the 0x560-byte car records found in GLOBALB.BUN.
It is intentionally conservative: it edits only known/interesting fixed offsets.
This LZC edition opens and saves GLOBALB.LZC with the built-in native HP2 EA COMP codec.
It does not repack ZZDATA/ZDIR by itself.

Run:
    python hp2_globalb_car_editor_lzc.py

Optional command-line tests:
    python hp2_globalb_car_editor_lzc.py --scan GLOBALB.BUN
    python hp2_globalb_car_editor_lzc.py --extract-lzc GLOBALB.LZC GLOBALB.BUN --quickbms C:\\Tools\\quickbms.exe
    python hp2_globalb_car_editor_lzc.py --pack-lzc GLOBALB.BUN GLOBALB.LZC --template GLOBALB.original.LZC --quickbms C:\\Tools\\quickbms.exe

Notes:
- This is an experimental reverse-engineering helper, not a complete HP2 modding tool.
- Keep backups. Test patched files in PCSX2 first.
- The curve fields are not proven HP/TQ. They are displayed as a normalized curve.
- LZC support uses the suite's native EA COMP decoder/encoder; QuickBMS is not required.
- Every packed LZC is decoded and compared byte-for-byte before it is accepted.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SUITE_ROOT = Path(__file__).resolve().parent.parent
if str(SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(SUITE_ROOT))

from ea_comp_lzc import decompress_lzc_bytes, pack_lzc_file

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # Allows --scan to work on headless systems without Tk.
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

RECORD_SIZE = 0x560
GEOM_PATH_RE = re.compile(rb"CARS[\\/][A-Za-z0-9_]+[\\/]GEOMETRY\.BIN")


LZC_BMS_SCRIPT = r"""
# NFS HP2 PS2 EA COMP/LZC single-file helper.
# Extracts the decompressed payload as GLOBALB.BUN.
idstring "COMP"
get FLAGS long
get SIZE long
get ZSIZE long
math ZSIZE -= 0x10
comtype ea_comp
clog "GLOBALB.BUN" 0x10 ZSIZE SIZE
"""


def find_quickbms_candidate() -> Optional[Path]:
    env = os.environ.get("QUICKBMS_EXE") or os.environ.get("QUICKBMS")
    candidates: List[Path] = []
    if env:
        candidates.append(Path(env))
    script_dir = Path(__file__).resolve().parent
    candidates.extend([
        script_dir / "quickbms.exe",
        script_dir / "quickbms_4gb_files.exe",
        Path.cwd() / "quickbms.exe",
        Path.cwd() / "quickbms_4gb_files.exe",
    ])
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    path_hit = shutil.which("quickbms") or shutil.which("quickbms.exe") or shutil.which("quickbms_4gb_files.exe")
    return Path(path_hit) if path_hit else None


def _write_temp_lzc_bms(temp_dir: Path) -> Path:
    script = temp_dir / "hp2_lzc_single_file.bms"
    script.write_text(LZC_BMS_SCRIPT.strip() + "\n", encoding="ascii")
    return script


def validate_comp_lzc(path: Path) -> Tuple[int, int, int]:
    data = path.read_bytes()
    if len(data) < 16:
        raise ValueError("File is too small to be an HP2 PS2 LZC/COMP file.")
    magic, flags, unpacked_size, packed_size = struct.unpack_from("<4sIII", data, 0)
    if magic != b"COMP":
        raise ValueError("Not a COMP/LZC file. Expected magic 'COMP'.")
    return flags, unpacked_size, packed_size


def quickbms_extract_lzc(
    lzc_path: Path,
    out_bun_path: Path,
    quickbms_exe: Optional[Path] = None,
) -> None:
    """Compatibility name: extraction now uses the native EA COMP decoder."""
    unpacked = decompress_lzc_bytes(lzc_path.read_bytes())
    out_bun_path.parent.mkdir(parents=True, exist_ok=True)
    out_bun_path.write_bytes(unpacked)


def quickbms_pack_lzc_from_bun(
    bun_path: Path,
    out_lzc_path: Path,
    quickbms_exe: Optional[Path] = None,
    template_lzc_path: Optional[Path] = None,
) -> None:
    """Compatibility name: packing now uses the native EA COMP encoder."""
    if template_lzc_path is None:
        if out_lzc_path.exists():
            template_lzc_path = out_lzc_path
        else:
            raise ValueError("A template/original LZC is required for packing.")
    pack_lzc_file(
        bun_path,
        out_lzc_path,
        template_lzc_path=template_lzc_path,
        preserve_template_size=True,
        max_chain=256,
    )


def read_c_string(data: bytes | bytearray, offset: int, max_len: int) -> str:
    raw = bytes(data[offset: offset + max_len])
    raw = raw.split(b"\x00", 1)[0]
    return raw.decode("ascii", errors="replace")


def write_c_string(data: bytearray, offset: int, max_len: int, value: str) -> None:
    encoded = value.encode("ascii", errors="strict")
    if len(encoded) >= max_len:
        raise ValueError(f"String is too long: max {max_len - 1} ASCII chars for this field")
    data[offset: offset + max_len] = b"\x00" * max_len
    data[offset: offset + len(encoded)] = encoded


def read_f32(data: bytes | bytearray, offset: int) -> float:
    return struct.unpack_from("<f", data, offset)[0]


def write_f32(data: bytearray, offset: int, value: float) -> None:
    struct.pack_into("<f", data, offset, float(value))


def read_u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def write_u32(data: bytearray, offset: int, value: int) -> None:
    if value < 0 or value > 0xFFFFFFFF:
        raise ValueError("u32 value out of range")
    struct.pack_into("<I", data, offset, int(value))


def hexdump(data: bytes | bytearray, start: int, length: int = 0x180, width: int = 16) -> str:
    out: List[str] = []
    end = min(len(data), start + length)
    for pos in range(start, end, width):
        chunk = bytes(data[pos: pos + width])
        hx = " ".join(f"{b:02X}" for b in chunk)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append(f"{pos:08X}  {hx:<{width * 3}}  {asc}")
    return "\n".join(out)


@dataclass
class CarRecord:
    index: int
    offset: int
    car_id: str
    base_id: str
    manufacturer: str
    geom_bin_path: str
    geom_lzc_path: str


def detect_car_records(data: bytes | bytearray) -> List[CarRecord]:
    """Detect HP2 PS2 GLOBALB 0x560-byte car records by the GEOMETRY.BIN path at +0x40."""
    records: List[CarRecord] = []
    seen: set[int] = set()

    for match in GEOM_PATH_RE.finditer(bytes(data)):
        rec_off = match.start() - 0x40
        if rec_off < 0 or rec_off + RECORD_SIZE > len(data):
            continue
        if rec_off in seen:
            continue

        car_id = read_c_string(data, rec_off + 0x000, 0x20)
        base_id = read_c_string(data, rec_off + 0x020, 0x20)
        geom_bin_path = read_c_string(data, rec_off + 0x040, 0x20)
        geom_lzc_path = read_c_string(data, rec_off + 0x060, 0x60)
        manufacturer = read_c_string(data, rec_off + 0x0C0, 0x20)

        # Sanity checks. Keep this loose because this is a research tool.
        if not car_id or not base_id:
            continue
        if "GEOMETRY.BIN" not in geom_bin_path.upper():
            continue
        if "CARS" not in geom_bin_path.upper():
            continue

        seen.add(rec_off)
        records.append(CarRecord(
            index=len(records),
            offset=rec_off,
            car_id=car_id,
            base_id=base_id,
            manufacturer=manufacturer,
            geom_bin_path=geom_bin_path,
            geom_lzc_path=geom_lzc_path,
        ))

    records.sort(key=lambda r: r.offset)
    for i, r in enumerate(records):
        r.index = i
    return records


@dataclass
class FieldSpec:
    key: str
    label: str
    rel_offset: int
    kind: str  # str, f32, u32
    max_len: Optional[int] = None
    note: str = ""


FIELD_SPECS: List[FieldSpec] = [
    FieldSpec("car_id", "Car/variant ID", 0x000, "str", 0x20,
              "Keep coordinated with geometry ID and paths during model swaps."),
    FieldSpec("base_id", "Base geometry ID", 0x020, "str", 0x20,
              "Change with both geometry paths. Mismatches can make the car invisible."),
    FieldSpec("geom_bin_path", "Geometry BIN path", 0x040, "str", 0x20,
              "Do not change alone; use the matching base geometry ID."),
    FieldSpec("geom_lzc_path", "Geometry LZC path", 0x060, "str", 0x60,
              "Do not change alone; use the matching base geometry ID."),
    FieldSpec("manufacturer", "Manufacturer/display group", 0x0C0, "str", 0x20),

    FieldSpec("gear_count", "Forward gear count (experimental)", 0x288, "u32",
              note="The game may infer usable gears from non-zero ratio slots."),
    FieldSpec("reverse_ratio", "Reverse ratio", 0x290, "f32"),
    FieldSpec("gear_1", "1st gear", 0x298, "f32"),
    FieldSpec("gear_2", "2nd gear", 0x29C, "f32"),
    FieldSpec("gear_3", "3rd gear", 0x2A0, "f32"),
    FieldSpec("gear_4", "4th gear", 0x2A4, "f32"),
    FieldSpec("gear_5", "5th gear", 0x2A8, "f32"),
    FieldSpec("gear_6", "6th gear", 0x2AC, "f32",
              note="QA confirmed a non-zero sixth ratio produces a usable sixth gear."),

    FieldSpec("curve_00", "Power curve 00", 0x2C0, "f32"),
    FieldSpec("curve_01", "Power curve 01", 0x2C4, "f32"),
    FieldSpec("curve_02", "Power curve 02", 0x2C8, "f32"),
    FieldSpec("curve_03", "Power curve 03", 0x2CC, "f32"),
    FieldSpec("curve_04", "Power curve 04", 0x2D0, "f32"),
    FieldSpec("curve_05", "Power curve 05", 0x2D4, "f32"),
    FieldSpec("curve_06", "Power curve 06", 0x2D8, "f32"),
    FieldSpec("curve_07", "Power curve 07", 0x2DC, "f32"),
    FieldSpec("curve_08", "Power curve 08", 0x2E0, "f32"),
    FieldSpec("curve_09", "Power curve 09", 0x2E4, "f32"),
    FieldSpec("curve_10", "Power curve 10", 0x2E8, "f32"),
    FieldSpec("curve_11", "Power curve 11", 0x2EC, "f32",
              note="QA confirmed the curve affects engine output."),

    FieldSpec("top_speed", "Top Speed Bonus target (MPH)", 0x320, "f32",
              note="Confirmed bonus threshold; not a physical speed limiter."),
    FieldSpec("engine_sound", "Engine sound/name", 0x330, "str", 0x20),
]

SPEC_BY_KEY = {spec.key: spec for spec in FIELD_SPECS}
CURVE_KEYS = [f"curve_{i:02d}" for i in range(12)]


def read_field(data: bytes | bytearray, rec_off: int, spec: FieldSpec) -> Any:
    off = rec_off + spec.rel_offset
    if spec.kind == "str":
        assert spec.max_len is not None
        return read_c_string(data, off, spec.max_len)
    if spec.kind == "f32":
        return read_f32(data, off)
    if spec.kind == "u32":
        return read_u32(data, off)
    raise ValueError(f"Unknown field kind: {spec.kind}")


def write_field(data: bytearray, rec_off: int, spec: FieldSpec, value: str) -> None:
    off = rec_off + spec.rel_offset
    if spec.kind == "str":
        assert spec.max_len is not None
        write_c_string(data, off, spec.max_len, value)
    elif spec.kind == "f32":
        # Allow commas to be pasted, but save as normal float.
        cleaned = value.strip().replace(",", "")
        write_f32(data, off, float(cleaned))
    elif spec.kind == "u32":
        cleaned = value.strip().replace(",", "")
        write_u32(data, off, int(cleaned, 0))
    else:
        raise ValueError(f"Unknown field kind: {spec.kind}")


def get_record_values(data: bytes | bytearray, rec: CarRecord) -> Dict[str, Any]:
    return {spec.key: read_field(data, rec.offset, spec) for spec in FIELD_SPECS}


def scan_command(path: Path) -> int:
    data = path.read_bytes()
    records = detect_car_records(data)
    print(f"File: {path}")
    print(f"Size: {len(data)} bytes / 0x{len(data):X}")
    print(f"Detected car records: {len(records)}")
    print()
    for rec in records:
        values = get_record_values(data, rec)
        print(
            f"#{rec.index:02d} 0x{rec.offset:06X} "
            f"{rec.car_id:<16} base={rec.base_id:<14} maker={rec.manufacturer:<12} "
            f"fd={values['final_drive_a']:.3g} gears={values['gear_count']} "
            f"top={values['top_speed']:.0f} redline={values['redline_rpm']:.0f}"
        )
    return 0


if tk is not None:
    class ScrollFrame(ttk.Frame):
        def __init__(self, parent: tk.Widget) -> None:
            super().__init__(parent)
            self.canvas = tk.Canvas(self, highlightthickness=0)
            self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
            self.inner = ttk.Frame(self.canvas)
            self.inner.bind("<Configure>", self._on_frame_configure)
            self.canvas_window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
            self.canvas.configure(yscrollcommand=self.scrollbar.set)
            self.canvas.pack(side="left", fill="both", expand=True)
            self.scrollbar.pack(side="right", fill="y")
            self.canvas.bind("<Configure>", self._on_canvas_configure)
            self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        def _on_frame_configure(self, _event: tk.Event) -> None:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

        def _on_canvas_configure(self, event: tk.Event) -> None:
            self.canvas.itemconfigure(self.canvas_window, width=event.width)

        def _on_mousewheel(self, event: tk.Event) -> None:
            # Only scroll when cursor is over this canvas.
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget is None:
                return
            if str(widget).startswith(str(self)):
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


    class GlobalBEditorApp(tk.Tk):
        def __init__(self) -> None:
            super().__init__()
            self.title("NFS HP2 PS2 GLOBALB.BUN/LZC Car Editor - Experimental")
            self.geometry("1260x820")
            self.minsize(1050, 650)

            self.file_path: Optional[Path] = None
            self.data = bytearray()
            self.records: List[CarRecord] = []
            self.current_index: Optional[int] = None
            self.entry_vars: Dict[str, tk.StringVar] = {}
            self.curve_step_var = tk.StringVar(value="0.01")
            self.status_var = tk.StringVar(value="Open GLOBALB.BUN or GLOBALB.LZC to begin.")
            self.dirty = False
            self._suspend_var_trace = False
            self.quickbms_path: Optional[Path] = find_quickbms_candidate()
            self.source_lzc_path: Optional[Path] = None
            self.decompressed_from_lzc = False

            self._build_menu()
            self._build_layout()

        def _build_menu(self) -> None:
            menubar = tk.Menu(self)
            file_menu = tk.Menu(menubar, tearoff=False)
            file_menu.add_command(label="Open GLOBALB.BUN/LZC...", command=self.open_file)
            file_menu.add_separator()
            file_menu.add_command(label="Apply current edits", command=self.apply_current_edits)
            file_menu.add_command(label="Save patched copy as...", command=self.save_as)
            file_menu.add_separator()
            file_menu.add_command(label="Exit", command=self.destroy)
            menubar.add_cascade(label="File", menu=file_menu)

            tools_menu = tk.Menu(menubar, tearoff=False)
            tools_menu.add_command(label="Rescan records", command=self.rescan_records)
            tools_menu.add_command(label="Extract LZC to BUN...", command=self.extract_lzc_dialog)
            tools_menu.add_command(label="Pack BUN to LZC...", command=self.pack_lzc_dialog)
            tools_menu.add_command(label="Export car list CSV...", command=self.export_csv)
            menubar.add_cascade(label="Tools", menu=tools_menu)

            help_menu = tk.Menu(menubar, tearoff=False)
            help_menu.add_command(label="About / Safety notes", command=self.show_about)
            menubar.add_cascade(label="Help", menu=help_menu)
            self.config(menu=menubar)

        def _build_layout(self) -> None:
            root = ttk.Frame(self, padding=8)
            root.pack(fill="both", expand=True)

            top = ttk.Frame(root)
            top.pack(fill="x")
            ttk.Label(top, text="File:").pack(side="left")
            self.file_label = ttk.Label(top, text="No file opened", foreground="#666")
            self.file_label.pack(side="left", padx=6)

            body = ttk.PanedWindow(root, orient="horizontal")
            body.pack(fill="both", expand=True, pady=(8, 6))

            # Left: list
            left = ttk.Frame(body, width=280)
            body.add(left, weight=1)
            ttk.Label(left, text="Car records").pack(anchor="w")
            search_frame = ttk.Frame(left)
            search_frame.pack(fill="x", pady=(4, 4))
            ttk.Label(search_frame, text="Filter:").pack(side="left")
            self.filter_var = tk.StringVar()
            self.filter_var.trace_add("write", lambda *_: self.populate_list())
            ttk.Entry(search_frame, textvariable=self.filter_var).pack(side="left", fill="x", expand=True, padx=(4, 0))
            self.listbox = tk.Listbox(left, exportselection=False, width=38)
            self.listbox.pack(side="left", fill="both", expand=True)
            list_scroll = ttk.Scrollbar(left, orient="vertical", command=self.listbox.yview)
            list_scroll.pack(side="right", fill="y")
            self.listbox.config(yscrollcommand=list_scroll.set)
            self.listbox.bind("<<ListboxSelect>>", self.on_select_record)
            self.list_index_map: List[int] = []

            # Middle: fields
            middle = ttk.Frame(body)
            body.add(middle, weight=3)
            header = ttk.Frame(middle)
            header.pack(fill="x")
            self.record_title = ttk.Label(header, text="No car selected", font=("Segoe UI", 12, "bold"))
            self.record_title.pack(side="left", anchor="w")
            ttk.Button(header, text="Apply edits", command=self.apply_current_edits).pack(side="right")

            self.scroll = ScrollFrame(middle)
            self.scroll.pack(fill="both", expand=True, pady=(6, 0))
            self._build_field_form(self.scroll.inner)

            # Right: graph and raw data
            right = ttk.Frame(body, width=340)
            body.add(right, weight=2)
            ttk.Label(right, text="Estimated curve viewer").pack(anchor="w")
            self.graph_canvas = tk.Canvas(right, height=280, background="white", highlightthickness=1, highlightbackground="#bbb")
            self.graph_canvas.pack(fill="x", pady=(4, 8))

            graph_controls = ttk.Frame(right)
            graph_controls.pack(fill="x", pady=(0, 8))
            ttk.Button(graph_controls, text="Refresh graph", command=self.draw_graph).pack(side="left")
            ttk.Button(graph_controls, text="+10% curve", command=lambda: self.scale_curve(1.10)).pack(side="left", padx=4)
            ttk.Button(graph_controls, text="-10% curve", command=lambda: self.scale_curve(0.90)).pack(side="left")

            ttk.Label(right, text="Raw record preview").pack(anchor="w")
            self.raw_text = tk.Text(right, height=18, width=46, font=("Consolas", 9), wrap="none")
            self.raw_text.pack(fill="both", expand=True)
            raw_scroll = ttk.Scrollbar(right, orient="vertical", command=self.raw_text.yview)
            self.raw_text.configure(yscrollcommand=raw_scroll.set)

            status = ttk.Label(root, textvariable=self.status_var, relief="sunken", anchor="w", padding=4)
            status.pack(fill="x")

        def _add_section(self, parent: tk.Widget, title: str, row: int) -> int:
            label = ttk.Label(parent, text=title, font=("Segoe UI", 10, "bold"))
            label.grid(row=row, column=0, columnspan=6, sticky="ew", pady=(12, 3))
            return row + 1

        def _build_field_form(self, parent: tk.Widget) -> None:
            for col, weight in enumerate([0, 1, 1, 0, 0, 2]):
                parent.columnconfigure(col, weight=weight)
            row = 0
            sections = [
                ("Identity / paths", ["car_id", "base_id", "geom_bin_path", "geom_lzc_path", "manufacturer", "engine_sound"]),
                ("Gearing / RPM", ["final_drive_a", "final_drive_b", "gear_count", "reverse_ratio", "gear_1", "gear_2", "gear_3", "gear_4", "gear_5", "gear_6", "idle_rpm", "redline_rpm", "limiter_rpm", "top_speed"]),
                ("Normalized curve fields", CURVE_KEYS),
                ("Wheel/contact fields", [
                    "wheel0_x", "wheel0_y", "wheel0_r1", "wheel0_r2", "wheel0_w",
                    "wheel1_x", "wheel1_y", "wheel1_r1", "wheel1_r2", "wheel1_w",
                    "wheel2_x", "wheel2_y", "wheel2_r1", "wheel2_r2", "wheel2_w",
                    "wheel3_x", "wheel3_y", "wheel3_r1", "wheel3_r2", "wheel3_w",
                ]),
                ("Dimensions / bounds, unconfirmed", ["dim_a", "dim_b", "dim_c", "dim_d"]),
            ]
            for title, keys in sections:
                row = self._add_section(parent, title, row)
                if title == "Normalized curve fields":
                    ttk.Label(parent, text="Per-point +/- step").grid(row=row, column=1, sticky="w", padx=(0, 6), pady=2)
                    ttk.Combobox(
                        parent,
                        textvariable=self.curve_step_var,
                        values=("0.001", "0.005", "0.01", "0.025", "0.05", "0.10"),
                        width=12,
                    ).grid(row=row, column=2, sticky="w", padx=(0, 6), pady=2)
                    row += 1
                for key in keys:
                    spec = SPEC_BY_KEY[key]
                    ttk.Label(parent, text=f"+0x{spec.rel_offset:03X}").grid(row=row, column=0, sticky="w", padx=(0, 6), pady=2)
                    ttk.Label(parent, text=spec.label).grid(row=row, column=1, sticky="w", padx=(0, 6), pady=2)
                    var = tk.StringVar()
                    var.trace_add("write", lambda *_: self.on_field_changed())
                    self.entry_vars[key] = var
                    entry = ttk.Entry(parent, textvariable=var, width=18)
                    entry.grid(row=row, column=2, sticky="ew", padx=(0, 6), pady=2)
                    if key in CURVE_KEYS:
                        ttk.Button(parent, text="-", width=3, command=lambda k=key: self.adjust_curve_point(k, -1)).grid(row=row, column=3, padx=(0, 2), pady=2)
                        ttk.Button(parent, text="+", width=3, command=lambda k=key: self.adjust_curve_point(k, 1)).grid(row=row, column=4, padx=(0, 6), pady=2)
                    note = spec.note or spec.kind
                    ttk.Label(parent, text=note, foreground="#666").grid(row=row, column=5, sticky="w", pady=2)
                    row += 1

        def show_about(self) -> None:
            messagebox.showinfo(
                "About",
                "Experimental NFS Hot Pursuit 2 PS2 GLOBALB.BUN car-record editor.\n\n"
                "It detects 0x560-byte car records by CARS\\...\\GEOMETRY.BIN paths and edits selected known offsets.\n\n"
                "Use Save patched copy as..., keep backups, and test in PCSX2. LZC save uses the built-in native EA COMP encoder. This does not repack ZZDATA/ZDIR."
            )

        def ensure_quickbms_path(self) -> Optional[Path]:
            if self.quickbms_path and self.quickbms_path.exists():
                return self.quickbms_path
            path = filedialog.askopenfilename(
                title="Select quickbms.exe or quickbms_4gb_files.exe",
                filetypes=[("QuickBMS executable", "quickbms*.exe"), ("Executable files", "*.exe"), ("All files", "*.*")],
            )
            if not path:
                return None
            self.quickbms_path = Path(path)
            return self.quickbms_path

        def set_quickbms_path(self) -> None:
            path = filedialog.askopenfilename(
                title="Select quickbms.exe or quickbms_4gb_files.exe",
                filetypes=[("QuickBMS executable", "quickbms*.exe"), ("Executable files", "*.exe"), ("All files", "*.*")],
            )
            if not path:
                return
            self.quickbms_path = Path(path)
            self.status_var.set(f"QuickBMS set to: {self.quickbms_path}")

        def extract_lzc_dialog(self) -> None:
            lzc = filedialog.askopenfilename(
                title="Open GLOBALB.LZC to extract",
                filetypes=[("LZC files", "*.LZC"), ("All files", "*.*")],
            )
            if not lzc:
                return
            out = filedialog.asksaveasfilename(
                title="Save decompressed BUN as",
                defaultextension=".BUN",
                initialfile="GLOBALB.from_lzc.BUN",
                filetypes=[("BUN files", "*.BUN"), ("All files", "*.*")],
            )
            if not out:
                return
            try:
                quickbms_extract_lzc(Path(lzc), Path(out))
                messagebox.showinfo("Extracted", f"Extracted:\n{lzc}\n\nto:\n{out}")
            except Exception as exc:
                messagebox.showerror("Extract LZC failed", str(exc))

        def pack_lzc_dialog(self) -> None:
            bun = filedialog.askopenfilename(
                title="Open edited GLOBALB.BUN to pack",
                filetypes=[("BUN files", "*.BUN"), ("All files", "*.*")],
            )
            if not bun:
                return
            template = filedialog.askopenfilename(
                title="Select original/template GLOBALB.LZC",
                filetypes=[("LZC files", "*.LZC"), ("All files", "*.*")],
            )
            if not template:
                return
            out = filedialog.asksaveasfilename(
                title="Save patched GLOBALB.LZC as",
                defaultextension=".LZC",
                initialfile="GLOBALB.patched.LZC",
                filetypes=[("LZC files", "*.LZC"), ("All files", "*.*")],
            )
            if not out:
                return
            try:
                quickbms_pack_lzc_from_bun(Path(bun), Path(out), None, Path(template))
                messagebox.showinfo("Packed", f"Packed:\n{bun}\n\ninto:\n{out}")
            except Exception as exc:
                messagebox.showerror("Pack LZC failed", str(exc))

        def open_file(self) -> None:
            path = filedialog.askopenfilename(
                title="Open GLOBALB.BUN or GLOBALB.LZC",
                filetypes=[("BUN/LZC files", "*.BUN *.LZC"), ("BUN files", "*.BUN"), ("LZC files", "*.LZC"), ("All files", "*.*")],
            )
            if not path:
                return
            try:
                self.file_path = Path(path)
                self.source_lzc_path = None
                self.decompressed_from_lzc = False

                if self.file_path.suffix.upper() == ".LZC":
                    self.data = bytearray(decompress_lzc_bytes(self.file_path.read_bytes()))
                    self.source_lzc_path = self.file_path
                    self.decompressed_from_lzc = True
                else:
                    self.data = bytearray(self.file_path.read_bytes())

                self.records = detect_car_records(self.data)
                self.dirty = False
                source_note = "decompressed from LZC" if self.decompressed_from_lzc else "BUN"
                self.file_label.config(text=f"{self.file_path} ({source_note})")
                self.populate_list()
                self.status_var.set(f"Opened {self.file_path.name}; detected {len(self.records)} car records.")
                if self.records:
                    self.listbox.selection_clear(0, "end")
                    self.listbox.selection_set(0)
                    self.listbox.activate(0)
                    self.load_record(0)
            except Exception as exc:
                messagebox.showerror("Open failed", str(exc))

        def rescan_records(self) -> None:
            if not self.data:
                return
            self.records = detect_car_records(self.data)
            self.populate_list()
            self.status_var.set(f"Rescanned; detected {len(self.records)} car records.")

        def populate_list(self) -> None:
            self.listbox.delete(0, "end")
            self.list_index_map.clear()
            filt = self.filter_var.get().strip().lower() if hasattr(self, "filter_var") else ""
            for i, rec in enumerate(self.records):
                text = f"{rec.car_id:<14}  {rec.manufacturer:<10}  {rec.base_id}"
                if filt and filt not in text.lower():
                    continue
                self.list_index_map.append(i)
                self.listbox.insert("end", text)

        def on_select_record(self, _event: tk.Event) -> None:
            selection = self.listbox.curselection()
            if not selection:
                return
            list_idx = int(selection[0])
            if list_idx >= len(self.list_index_map):
                return
            record_idx = self.list_index_map[list_idx]
            self.load_record(record_idx)

        def load_record(self, index: int) -> None:
            if index < 0 or index >= len(self.records):
                return
            self.current_index = index
            rec = self.records[index]
            self._suspend_var_trace = True
            try:
                for spec in FIELD_SPECS:
                    val = read_field(self.data, rec.offset, spec)
                    if isinstance(val, float):
                        text = f"{val:.7g}"
                    else:
                        text = str(val)
                    self.entry_vars[spec.key].set(text)
            finally:
                self._suspend_var_trace = False
            self.record_title.config(text=f"#{rec.index:02d} {rec.car_id}  @ 0x{rec.offset:X}")
            self.raw_text.delete("1.0", "end")
            self.raw_text.insert("1.0", hexdump(self.data, rec.offset, 0x380))
            self.draw_graph()
            self.status_var.set(f"Loaded {rec.car_id} at 0x{rec.offset:X}.")

        def on_field_changed(self) -> None:
            if self._suspend_var_trace:
                return
            self.dirty = True
            # Redraw graph on curve/gearing edits, but don't be noisy with errors while typing.
            self.after_idle(self.draw_graph)

        def parse_entry_value(self, key: str) -> Any:
            spec = SPEC_BY_KEY[key]
            value = self.entry_vars[key].get().strip()
            if spec.kind == "f32":
                return float(value.replace(",", ""))
            if spec.kind == "u32":
                return int(value.replace(",", ""), 0)
            return value

        def apply_current_edits(self) -> bool:
            if self.current_index is None or not self.records:
                return False
            rec = self.records[self.current_index]
            try:
                for spec in FIELD_SPECS:
                    write_field(self.data, rec.offset, spec, self.entry_vars[spec.key].get())
                # Refresh record metadata after edits.
                self.records[self.current_index] = CarRecord(
                    index=rec.index,
                    offset=rec.offset,
                    car_id=read_c_string(self.data, rec.offset + 0x000, 0x20),
                    base_id=read_c_string(self.data, rec.offset + 0x020, 0x20),
                    manufacturer=read_c_string(self.data, rec.offset + 0x0C0, 0x20),
                    geom_bin_path=read_c_string(self.data, rec.offset + 0x040, 0x20),
                    geom_lzc_path=read_c_string(self.data, rec.offset + 0x060, 0x60),
                )
                self.raw_text.delete("1.0", "end")
                self.raw_text.insert("1.0", hexdump(self.data, rec.offset, 0x380))
                self.populate_list()
                self.draw_graph()
                self.dirty = True
                self.status_var.set(f"Applied edits to {self.records[self.current_index].car_id}. Save a patched copy when ready.")
                return True
            except Exception as exc:
                messagebox.showerror("Apply failed", str(exc))
                return False

        def save_as(self) -> None:
            if not self.data:
                messagebox.showwarning("No file", "Open a GLOBALB.BUN or GLOBALB.LZC first.")
                return
            if self.current_index is not None:
                if not self.apply_current_edits():
                    return

            if self.file_path and self.file_path.suffix.upper() == ".LZC":
                suggested = f"{self.file_path.stem}.patched.LZC"
                default_ext = ".LZC"
                filetypes = [("LZC files", "*.LZC"), ("BUN files", "*.BUN"), ("All files", "*.*")]
                title = "Save patched GLOBALB.LZC or decompressed BUN copy"
            else:
                suggested = "GLOBALB.patched.BUN"
                if self.file_path:
                    suggested = f"{self.file_path.stem}.patched{self.file_path.suffix}"
                default_ext = ".BUN"
                filetypes = [("BUN files", "*.BUN"), ("LZC files", "*.LZC"), ("All files", "*.*")]
                title = "Save patched GLOBALB.BUN or LZC copy"

            out = filedialog.asksaveasfilename(
                title=title,
                defaultextension=default_ext,
                initialfile=suggested,
                filetypes=filetypes,
            )
            if not out:
                return

            out_path = Path(out)
            try:
                if out_path.suffix.upper() == ".LZC":
                    template = self.source_lzc_path
                    if template is None:
                        template_str = filedialog.askopenfilename(
                            title="Select original/template GLOBALB.LZC",
                            filetypes=[("LZC files", "*.LZC"), ("All files", "*.*")],
                        )
                        if not template_str:
                            return
                        template = Path(template_str)

                    with tempfile.TemporaryDirectory(prefix="hp2_globalb_save_lzc_") as td:
                        temp_bun = Path(td) / "GLOBALB.BUN"
                        temp_bun.write_bytes(bytes(self.data))
                        quickbms_pack_lzc_from_bun(temp_bun, out_path, None, template)
                    self.status_var.set(f"Saved patched LZC: {out_path}")
                    messagebox.showinfo(
                        "Saved",
                        f"Saved patched LZC:\n{out_path}\n\n"
                        "Replace GLOBALB.LZC in your unpacked ZZDATA tree, repack ZZDATA/ZDIR, rebuild ISO, then test in PCSX2."
                    )
                else:
                    out_path.write_bytes(bytes(self.data))
                    self.status_var.set(f"Saved patched BUN: {out_path}")
                    messagebox.showinfo(
                        "Saved",
                        f"Saved patched BUN:\n{out_path}\n\n"
                        "For retail/runtime testing, you probably still need to pack this back into GLOBALB.LZC."
                    )

                self.dirty = False
            except Exception as exc:
                messagebox.showerror("Save failed", str(exc))


        def export_csv(self) -> None:
            if not self.records:
                messagebox.showwarning("No records", "Open GLOBALB first.")
                return
            out = filedialog.asksaveasfilename(
                title="Export car list CSV",
                defaultextension=".csv",
                initialfile="globalb_car_records.csv",
                filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
            )
            if not out:
                return
            import csv
            with open(out, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["index", "offset_hex", "car_id", "base_id", "manufacturer", "geom_bin_path", "geom_lzc_path"])
                for r in self.records:
                    writer.writerow([r.index, f"0x{r.offset:X}", r.car_id, r.base_id, r.manufacturer, r.geom_bin_path, r.geom_lzc_path])
            self.status_var.set(f"Exported CSV: {out}")

        def adjust_curve_point(self, key: str, direction: int) -> None:
            if key not in CURVE_KEYS:
                return
            try:
                current = float(self.entry_vars[key].get().strip())
                step = abs(float(self.curve_step_var.get().strip()))
                if step <= 0 or step >= 1000:
                    raise ValueError
            except Exception:
                messagebox.showerror("Invalid curve adjustment", "Enter a valid curve value and positive step, such as 0.01.")
                return
            self.entry_vars[key].set(f"{current + (step if direction > 0 else -step):.7g}")
            self.draw_graph()

        def scale_curve(self, factor: float) -> None:
            if self.current_index is None:
                return
            for key in CURVE_KEYS:
                val = self.current_float(key, 0.0) * factor
                # Keep values sane-ish for accidental repeated clicks. This is arbitrary.
                val = max(-10.0, min(10.0, val))
                self.entry_vars[key].set(f"{val:.7g}")
            self.draw_graph()

        def draw_graph(self) -> None:
            if not hasattr(self, "graph_canvas"):
                return
            canvas = self.graph_canvas
            canvas.delete("all")
            w = max(canvas.winfo_width(), 320)
            h = max(canvas.winfo_height(), 240)
            pad_l, pad_r, pad_t, pad_b = 48, 18, 22, 42
            x0, y0 = pad_l, h - pad_b
            x1, y1 = w - pad_r, pad_t

            # Background and axes.
            canvas.create_rectangle(0, 0, w, h, fill="white", outline="")
            canvas.create_line(x0, y0, x1, y0, fill="#333")
            canvas.create_line(x0, y0, x0, y1, fill="#333")
            for i in range(5):
                y = y0 - (y0 - y1) * i / 4
                canvas.create_line(x0, y, x1, y, fill="#eee")
                canvas.create_text(x0 - 6, y, text=f"{i / 4:.2g}", anchor="e", fill="#555", font=("Segoe UI", 8))

            idle = self.current_float("idle_rpm", 1000.0)
            redline = self.current_float("redline_rpm", 6500.0)
            if redline <= idle:
                redline = idle + 1000
            curve = [self.current_float(key, 0.0) for key in CURVE_KEYS]
            if not curve:
                return
            max_curve = max(max(curve), 0.001)
            rpms = [idle + (redline - idle) * i / (len(curve) - 1) for i in range(len(curve))]
            powerish = [max(0.0, curve[i]) * (rpms[i] / redline) for i in range(len(curve))]
            max_power = max(max(powerish), 0.001)

            def point(i: int, val: float, max_val: float) -> Tuple[float, float]:
                x = x0 + (x1 - x0) * i / (len(curve) - 1)
                y = y0 - (y0 - y1) * (val / max_val)
                return x, y

            curve_pts: List[float] = []
            power_pts: List[float] = []
            for i, val in enumerate(curve):
                curve_pts.extend(point(i, max(0.0, val), max_curve))
                power_pts.extend(point(i, powerish[i], max_power))

            if len(curve_pts) >= 4:
                canvas.create_line(*curve_pts, fill="#2563eb", width=2, smooth=True)
                canvas.create_line(*power_pts, fill="#dc2626", width=2, smooth=True)
                for i in range(len(curve)):
                    cx, cy = point(i, max(0.0, curve[i]), max_curve)
                    canvas.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, fill="#2563eb", outline="")

            for label_i, rpm in enumerate([idle, (idle + redline) / 2, redline]):
                x = x0 + (x1 - x0) * label_i / 2
                canvas.create_text(x, y0 + 16, text=f"{rpm:.0f}", anchor="n", fill="#555", font=("Segoe UI", 8))
            canvas.create_text((x0 + x1) / 2, h - 12, text="RPM range from idle to redline", anchor="s", fill="#555", font=("Segoe UI", 8))
            canvas.create_text(x0, 8, text="Blue: raw curve   Red: RPM-weighted power-ish", anchor="nw", fill="#333", font=("Segoe UI", 9))


def main() -> int:
    parser = argparse.ArgumentParser(description="Experimental NFS HP2 PS2 GLOBALB.BUN/LZC car editor")
    parser.add_argument("path", nargs="?", help="Optional GLOBALB.BUN path for --scan")
    parser.add_argument("--scan", action="store_true", help="Scan a GLOBALB.BUN and print detected car records")
    parser.add_argument("--extract-lzc", nargs=2, metavar=("GLOBALB.LZC", "OUT.BUN"), help="Extract/decompress an LZC to BUN with the native EA COMP decoder, then exit.")
    parser.add_argument("--pack-lzc", nargs=2, metavar=("GLOBALB.BUN", "OUT.LZC"), help="Pack a BUN into an LZC with the native EA COMP encoder, then exit.")
    parser.add_argument("--template", metavar="ORIGINAL.LZC", help="Template/original LZC for --pack-lzc.")
    args = parser.parse_args()

    if args.scan:
        if not args.path:
            print("--scan requires a GLOBALB.BUN path", file=sys.stderr)
            return 2
        return scan_command(Path(args.path))

    if args.extract_lzc:
        lzc, out_bun = map(Path, args.extract_lzc)
        quickbms_extract_lzc(lzc, out_bun)
        print(f"Extracted {lzc} -> {out_bun}")
        return 0

    if args.pack_lzc:
        bun, out_lzc = map(Path, args.pack_lzc)
        template = Path(args.template) if args.template else None
        quickbms_pack_lzc_from_bun(bun, out_lzc, None, template)
        print(f"Packed {bun} -> {out_lzc}")
        return 0

    if tk is None:
        print("Tkinter is not available in this Python installation. Try --scan, --extract-lzc, or --pack-lzc.", file=sys.stderr)
        return 1

    app = GlobalBEditorApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
