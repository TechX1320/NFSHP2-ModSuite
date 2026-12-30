#!/usr/bin/env python3
"""Car geometry explorer and controlled OBJ replacement for NFS HP2 PS2.

v0.12.1 keeps the verified GLOBALB wheel-fitment editor and adds a responsive adaptive Car Assembly Preview to the assembled-car
preview. Geometry and same-topology OBJ writes remain independently verified.
Only the five confirmed wheel fields are editable; index and unknown values are
preserved byte-for-byte.
"""
from __future__ import annotations

from globalb_pair import pair_revision, save_synchronized_globalb_pair

import csv
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from geometry_pair import inspect_geometry_pair, save_geometry_pair
from ug1_geometry import (
    inspect_ug1_package, build_comparison_report, write_comparison_report,
    build_normalized_car_project_manifest, write_normalized_car_project_manifest,
)
from hp2_mesh import HP2Model, ModelLibrary, parse_model_container, parse_track_model_library, write_model_manifest, write_model_obj
from hp2_obj_import import OBJImportError, replace_model_container_from_obj
from ug1_conversion_wizard import UG1ConversionWizard
from car_assembly import (
    CarAssemblyViewer, WheelFitment, load_globalb_wheels, parse_globalb_wheels,
    replace_globalb_wheels, validate_wheel_fitments,
)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

RECORD_SIZE = 0x560
GEOM_PATH_RE = re.compile(rb"CARS[\\/][A-Za-z0-9_]+[\\/]GEOMETRY\.BIN", re.I)


def _cstr(data: bytes, offset: int, size: int) -> str:
    return data[offset:offset + size].split(b"\0", 1)[0].decode("ascii", errors="replace")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return value or "unnamed"


def classify_component(name: str) -> str:
    upper = name.upper()
    if re.search(r"(?:^|_)TIRE|WHEEL_BLUR", upper):
        return "Wheels / tires"
    if "BRAKE" in upper:
        return "Brakes"
    if "MIRROR" in upper:
        return "Mirrors"
    if "WIPER" in upper:
        return "Wipers"
    if "PLATE" in upper:
        return "License plate"
    if "SCUFF" in upper or "DAMAGE" in upper:
        return "Damage / scuffs"
    if "WINDOW" in upper or "GLASS" in upper or "WINDSHIELD" in upper:
        return "Glass / windows"
    if re.search(r"_[ABCD]$", upper):
        return "Body LOD"
    return "Other"


@dataclass(frozen=True)
class GlobalBCarRef:
    car_id: str
    base_id: str
    manufacturer: str
    bin_path: str
    lzc_path: str
    record_offset: int


def parse_globalb_refs(path: Path) -> List[GlobalBCarRef]:
    raw = path.read_bytes()
    data = decompress_lzc_bytes(raw) if path.suffix.upper() == ".LZC" else raw
    refs: List[GlobalBCarRef] = []
    seen = set()
    for match in GEOM_PATH_RE.finditer(data):
        rec = match.start() - 0x40
        if rec < 0 or rec + RECORD_SIZE > len(data) or rec in seen:
            continue
        car_id = _cstr(data, rec, 0x20)
        base_id = _cstr(data, rec + 0x20, 0x20)
        bin_path = _cstr(data, rec + 0x40, 0x20)
        lzc_path = _cstr(data, rec + 0x60, 0x60)
        manufacturer = _cstr(data, rec + 0xC0, 0x20)
        if car_id and base_id and "GEOMETRY.BIN" in bin_path.upper():
            refs.append(GlobalBCarRef(car_id, base_id, manufacturer, bin_path, lzc_path, rec))
            seen.add(rec)
    return refs


@dataclass
class CarAsset:
    key: str
    folder: Path
    geometry_lzc: Optional[Path]
    geometry_bin: Optional[Path]
    textures_bin: Optional[Path]
    global_refs: List[GlobalBCarRef]
    globalb_path: Optional[Path] = None

    @property
    def label(self) -> str:
        ids = ", ".join(ref.car_id for ref in self.global_refs[:3])
        suffix = f" — {ids}" if ids else ""
        return f"{self.key}{suffix}"


def discover_car_assets(root: Path) -> List[CarAsset]:
    root = root.resolve()
    global_path = next((p for p in root.rglob("GLOBALB.LZC") if p.is_file()), None)
    refs = parse_globalb_refs(global_path) if global_path else []
    refs_by_folder: Dict[str, List[GlobalBCarRef]] = {}
    for ref in refs:
        parts = re.split(r"[\\/]", ref.bin_path)
        if len(parts) >= 2:
            refs_by_folder.setdefault(parts[-2].upper(), []).append(ref)

    folders: Dict[Path, Dict[str, Path]] = {}
    for pattern in ("GEOMETRY.LZC", "GEOMETRY.BIN", "TEXTURES.BIN"):
        for path in root.rglob(pattern):
            if path.is_file() and "CARS" in {part.upper() for part in path.parts}:
                folders.setdefault(path.parent, {})[pattern] = path
    assets = []
    for folder, files in folders.items():
        key = folder.name.upper()
        assets.append(CarAsset(
            key=key,
            folder=folder,
            geometry_lzc=files.get("GEOMETRY.LZC"),
            geometry_bin=files.get("GEOMETRY.BIN"),
            textures_bin=files.get("TEXTURES.BIN"),
            global_refs=refs_by_folder.get(key, []),
            globalb_path=global_path,
        ))
    return sorted(assets, key=lambda item: item.key)


def load_geometry(asset: CarAsset) -> Tuple[bytes, ModelLibrary, str]:
    if asset.geometry_lzc and asset.geometry_lzc.exists():
        compressed = asset.geometry_lzc.read_bytes()
        data = decompress_lzc_bytes(compressed)
        source = str(asset.geometry_lzc)
    elif asset.geometry_bin and asset.geometry_bin.exists():
        data = asset.geometry_bin.read_bytes()
        source = str(asset.geometry_bin)
    else:
        raise FileNotFoundError("This car folder has no GEOMETRY.LZC or GEOMETRY.BIN.")
    library = parse_track_model_library(data, strict=False)
    if not library.models:
        details = "; ".join(f"{w.model_name}: {w.message}" for w in library.warnings[:5])
        raise ValueError("No supported model containers were decoded." + (f" {details}" if details else ""))
    return data, library, source


def export_car_inventory(asset: CarAsset, data: bytes, library: ModelLibrary, output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    source_dir = output / "00_Source"
    raw_dir = output / "01_Raw_Components"
    obj_dir = output / "02_OBJ_Components"
    manifest_dir = output / "03_Manifests"
    for folder in (source_dir, raw_dir, obj_dir, manifest_dir):
        folder.mkdir(parents=True, exist_ok=True)

    copied = []
    for path in (asset.geometry_lzc, asset.geometry_bin, asset.textures_bin):
        if path and path.exists():
            target = source_dir / path.name
            shutil.copy2(path, target)
            copied.append({"name": path.name, "sha256": _sha256(target), "size": target.stat().st_size})
    decompressed = source_dir / "GEOMETRY.decompressed.BIN"
    decompressed.write_bytes(data)
    copied.append({"name": decompressed.name, "sha256": _sha256(decompressed), "size": len(data)})

    rows = []
    for model in library.models:
        category = classify_component(model.name)
        stem = _safe_name(model.name)
        raw_path = raw_dir / f"{stem}.model.bin"
        # source_offset points at the model container and each container has an ordinary chunk header.
        chunk_size = struct.unpack_from("<I", data, model.source_offset + 4)[0]
        raw_path.write_bytes(data[model.source_offset:model.source_offset + 8 + chunk_size])
        obj_path, _mtl_path = write_model_obj(model, obj_dir / f"{stem}.obj", copy_textures=False)
        write_model_manifest(model, manifest_dir / f"{stem}.json")
        rows.append({
            "name": model.name,
            "category": category,
            "hash": f"0x{model.object_hash:08X}",
            "vertices": model.vertex_count,
            "triangles": model.triangle_count,
            "draw_packets": len(model.packets),
            "materials": len(model.materials),
            "bbox_min_x": model.bbox_min[0], "bbox_min_y": model.bbox_min[1], "bbox_min_z": model.bbox_min[2],
            "bbox_max_x": model.bbox_max[0], "bbox_max_y": model.bbox_max[1], "bbox_max_z": model.bbox_max[2],
            "source_offset": f"0x{model.source_offset:X}",
            "obj": str(obj_path.relative_to(output)),
            "raw": str(raw_path.relative_to(output)),
        })
    with (manifest_dir / "components.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    summary = {
        "car_folder": asset.key,
        "globalb_records": [ref.__dict__ for ref in asset.global_refs],
        "source_files": copied,
        "decoded_components": len(library.models),
        "warnings": [w.__dict__ for w in library.warnings],
        "totals": {
            "vertices": sum(model.vertex_count for model in library.models),
            "triangles": sum(model.triangle_count for model in library.models),
        },
        "components": rows,
    }
    (manifest_dir / "car_geometry_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (output / "README.txt").write_text(
        "NFS Hot Pursuit 2 PS2 car geometry export\n\n"
        "This is a read-only Phase 1 export. OBJ files are decoded from the original PS2 VIF geometry.\n"
        "No model importer or GEOMETRY rebuild is included yet. Keep the source files and manifests together.\n",
        encoding="utf-8",
    )
    return output


class CarGeometryExplorerFrame(ttk.Frame if ttk else object):
    def __init__(
        self,
        parent,
        *,
        log: Callable[[str], None],
        get_active_extracted_root: Callable[[], Optional[Path]],
        create_fast_iso: Optional[Callable[[], None]] = None,
        create_growing_iso: Optional[Callable[[], None]] = None,
    ):
        if ttk is None:
            raise RuntimeError("Tkinter is required")
        super().__init__(parent)
        self.log = log
        self.get_active_extracted_root = get_active_extracted_root
        self.create_fast_iso = create_fast_iso
        self.create_growing_iso = create_growing_iso
        self.assets: List[CarAsset] = []
        self.asset_by_label: Dict[str, CarAsset] = {}
        self.current_asset: Optional[CarAsset] = None
        self.current_data: Optional[bytes] = None
        self.original_data: Optional[bytes] = None
        self.original_lzc: Optional[bytes] = None
        self.library: Optional[ModelLibrary] = None
        self.modified_components: set[str] = set()
        self.model_by_iid: Dict[str, HP2Model] = {}
        self.wheels: List[WheelFitment] = []
        self.globalb_path: Optional[Path] = None
        self.globalb_data: Optional[bytes] = None
        self.original_globalb_data: Optional[bytes] = None
        self.original_globalb_lzc: Optional[bytes] = None
        self.loaded_globalb_path: Optional[Path] = None
        self.modified_wheel_records: set[int] = set()
        self.viewer_windows: List[CarAssemblyViewer] = []
        self.axle_vars: Dict[Tuple[str, str], tk.StringVar] = {}
        self.individual_vars: Dict[str, tk.StringVar] = {}
        self.symmetry_var = tk.BooleanVar(value=True)
        self.live_preview_var = tk.BooleanVar(value=True)
        self.geometry_pair_var = tk.StringVar(value="GEOMETRY pair: no car loaded")
        self.last_ug1_report: Optional[Path] = None
        self._build_ui()

    def _build_ui(self) -> None:
        self.rowconfigure(1, weight=1); self.columnconfigure(0, weight=1)
        top = ttk.LabelFrame(self, text="Car selection and resolved files")
        top.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="Existing car").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        self.car_var = tk.StringVar()
        self.car_combo = ttk.Combobox(top, textvariable=self.car_var, state="readonly")
        self.car_combo.grid(row=0, column=1, sticky="ew", padx=4, pady=4)
        self.car_combo.bind("<<ComboboxSelected>>", lambda _e: self.load_selected_car())
        ttk.Button(top, text="Refresh cars", command=self.refresh_cars).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Open...", command=self.open_geometry_dialog).grid(row=0, column=3, padx=4)
        ttk.Button(top, text="Export all", command=self.export_all).grid(row=0, column=4, padx=4)
        self.paths_var = tk.StringVar(value="Open/unpack an ISO, then refresh the car list.")
        ttk.Label(top, textvariable=self.paths_var, anchor="w").grid(row=1, column=0, columnspan=5, sticky="ew", padx=6, pady=(0, 3))
        roundtrip = ttk.Frame(top)
        roundtrip.grid(row=2, column=0, columnspan=5, sticky="ew", padx=4, pady=(0, 5))
        ttk.Label(roundtrip, text="Round-trip tools:").pack(side="left", padx=(2, 6))
        ttk.Button(roundtrip, text="Verify GEOMETRY round trip", command=self.verify_round_trip).pack(side="left", padx=2)
        ttk.Button(roundtrip, text="Verify / repair BIN-LZC pair", command=self.verify_or_repair_geometry_pair).pack(side="left", padx=2)
        ttk.Button(roundtrip, text="Save / Replace Source", command=self.save_replace_source).pack(side="left", padx=2)
        ttk.Button(roundtrip, text="Open assembled 3D preview", command=self.open_assembly_preview).pack(side="left", padx=2)
        # Arbitrary UG1 -> HP2 geometry compilation remains research-only. The
        # retail game accepts the rebuilt container, but the current generated
        # VIF/strip control data does not reproduce the source topology in-game.
        # Keep the entry point visible so the paused feature is discoverable,
        # but do not let users accidentally generate another broken car.
        self.ug1_import_button = ttk.Button(
            roundtrip,
            text="Import UG1 Car... (paused)",
            command=self.open_ug1_conversion_wizard,
            state="disabled",
        )
        self.ug1_import_button.pack(side="left", padx=2)
        pair_row = ttk.Frame(top)
        pair_row.grid(row=3, column=0, columnspan=5, sticky="ew", padx=6, pady=(0, 5))
        ttk.Label(pair_row, textvariable=self.geometry_pair_var, anchor="w").pack(side="left", fill="x", expand=True)

        pane = ttk.PanedWindow(self, orient="horizontal")
        pane.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        left = ttk.LabelFrame(pane, text="Decoded car components")
        right = ttk.LabelFrame(pane, text="Selected component")
        pane.add(left, weight=3); pane.add(right, weight=2)
        left.rowconfigure(1, weight=1); left.columnconfigure(0, weight=1)
        filter_row = ttk.Frame(left); filter_row.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="Filter").grid(row=0, column=0, padx=(0,4))
        self.filter_var = tk.StringVar(); self.filter_var.trace_add("write", lambda *_: self.populate_models())
        ttk.Entry(filter_row, textvariable=self.filter_var).grid(row=0, column=1, sticky="ew")
        columns = ("category", "verts", "tris", "packets", "materials")
        self.tree = ttk.Treeview(left, columns=columns, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Component"); self.tree.column("#0", width=250, stretch=True)
        for key, title, width in (("category","Type",125),("verts","Vertices",70),("tris","Triangles",70),("packets","Draws",55),("materials","Materials",65)):
            self.tree.heading(key, text=title); self.tree.column(key, width=width, anchor="e" if key != "category" else "w")
        self.tree.grid(row=1, column=0, sticky="nsew")
        ys = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview); ys.grid(row=1,column=1,sticky="ns")
        xs = ttk.Scrollbar(left, orient="horizontal", command=self.tree.xview); xs.grid(row=2,column=0,sticky="ew")
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.show_selected_model())

        right.rowconfigure(1, weight=1); right.columnconfigure(0, weight=1)
        buttons = ttk.Frame(right); buttons.grid(row=0,column=0,sticky="ew",padx=4,pady=4)
        for column in range(3):
            buttons.columnconfigure(column, weight=1)
        ttk.Button(buttons,text="Export editable OBJ",command=self.export_selected_obj).grid(row=0,column=0,sticky="ew",padx=2,pady=2)
        ttk.Button(buttons,text="Import edited OBJ...",command=self.import_selected_obj).grid(row=0,column=1,sticky="ew",padx=2,pady=2)
        ttk.Button(buttons,text="Restore selected",command=self.restore_selected).grid(row=0,column=2,sticky="ew",padx=2,pady=2)
        ttk.Button(buttons,text="Export raw",command=self.export_selected_raw).grid(row=1,column=0,sticky="ew",padx=2,pady=2)
        ttk.Button(buttons,text="Replace raw...",command=self.replace_selected_raw).grid(row=1,column=1,sticky="ew",padx=2,pady=2)
        ttk.Button(buttons,text="Open export folder",command=self.open_last_export).grid(row=1,column=2,sticky="ew",padx=2,pady=2)
        self.detail_notebook = ttk.Notebook(right)
        self.detail_notebook.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=4, pady=(0,4))
        details_tab = ttk.Frame(self.detail_notebook)
        self.wheels_tab = ttk.Frame(self.detail_notebook)
        wheels_tab = self.wheels_tab
        self.detail_notebook.add(details_tab, text="Component details")
        self.detail_notebook.add(wheels_tab, text="GLOBALB wheel fitment")
        details_tab.rowconfigure(0, weight=1); details_tab.columnconfigure(0, weight=1)
        self.details = tk.Text(details_tab, wrap="word", font=("Consolas", 9), state="disabled")
        self.details.grid(row=0,column=0,sticky="nsew")
        dscroll = ttk.Scrollbar(details_tab, orient="vertical", command=self.details.yview); dscroll.grid(row=0,column=1,sticky="ns")
        self.details.configure(yscrollcommand=dscroll.set)

        wheels_tab.rowconfigure(0, weight=1); wheels_tab.columnconfigure(0, weight=1)
        wheel_canvas = tk.Canvas(wheels_tab, highlightthickness=0)
        self.wheel_canvas = wheel_canvas
        wheel_canvas.grid(row=0, column=0, sticky="nsew")
        wheel_page_scroll = ttk.Scrollbar(wheels_tab, orient="vertical", command=wheel_canvas.yview)
        wheel_page_scroll.grid(row=0, column=1, sticky="ns")
        wheel_canvas.configure(yscrollcommand=wheel_page_scroll.set)
        wheel_content = ttk.Frame(wheel_canvas)
        wheel_window = wheel_canvas.create_window((0, 0), window=wheel_content, anchor="nw")
        wheel_content.bind("<Configure>", lambda _e: wheel_canvas.configure(scrollregion=wheel_canvas.bbox("all")))
        wheel_canvas.bind("<Configure>", lambda e: wheel_canvas.itemconfigure(wheel_window, width=e.width))
        wheel_canvas.bind("<MouseWheel>", lambda e: wheel_canvas.yview_scroll(int(-e.delta / 120), "units"))
        wheel_content.columnconfigure(0, weight=1)

        ref_row = ttk.Frame(wheel_content); ref_row.grid(row=0,column=0,sticky="ew",padx=4,pady=4)
        ref_row.columnconfigure(1, weight=1)
        ttk.Label(ref_row,text="GLOBALB car record").grid(row=0,column=0,sticky="w",padx=(0,5))
        self.global_ref_var = tk.StringVar()
        self.global_ref_combo = ttk.Combobox(ref_row,textvariable=self.global_ref_var,state="readonly")
        self.global_ref_combo.grid(row=0,column=1,sticky="ew")
        self.global_ref_combo.bind("<<ComboboxSelected>>", lambda _e: self.load_selected_wheel_record())
        wheel_actions = ttk.Frame(wheel_content); wheel_actions.grid(row=1,column=0,sticky="ew",padx=4,pady=(0,4))
        ttk.Button(wheel_actions,text="Open assembled 3D preview",command=self.open_assembly_preview).pack(side="left",padx=(0,3))
        ttk.Button(wheel_actions,text="Export wheel report",command=self.export_wheel_report).pack(side="left",padx=3)
        ttk.Button(wheel_actions,text="Fitment controls ↓",command=lambda: self.wheel_canvas.yview_moveto(1.0)).pack(side="left",padx=3)
        ttk.Button(wheel_actions,text="Save GLOBALB",command=self.save_globalb_wheel_edits).pack(side="left",padx=3)
        ttk.Checkbutton(wheel_actions,text="Update preview after Apply",variable=self.live_preview_var).pack(side="right",padx=3)

        wheel_columns=("x","y","z","radius","width","index","offset")
        self.wheel_tree=ttk.Treeview(wheel_content,columns=wheel_columns,show="tree headings",height=5,selectmode="browse")
        self.wheel_tree.heading("#0",text="Wheel"); self.wheel_tree.column("#0",width=82,stretch=True)
        for key,title,width in (("x","X/front",58),("y","Y/left",58),("z","Z/up",58),("radius","Radius",58),("width","Width",62),("index","#",36),("offset","Offset",66)):
            self.wheel_tree.heading(key,text=title); self.wheel_tree.column(key,width=width,anchor="e")
        self.wheel_tree.grid(row=2,column=0,sticky="nsew",padx=4)
        wheel_scroll=ttk.Scrollbar(wheel_content,orient="vertical",command=self.wheel_tree.yview); wheel_scroll.grid(row=2,column=1,sticky="ns")
        self.wheel_tree.configure(yscrollcommand=wheel_scroll.set)
        self.wheel_tree.bind("<<TreeviewSelect>>", lambda _e: self._load_individual_fields())
        self.wheel_summary_var=tk.StringVar(value="Load a car with a matching GLOBALB record to inspect wheel placement.")
        ttk.Label(wheel_content,textvariable=self.wheel_summary_var,wraplength=560,justify="left").grid(row=3,column=0,columnspan=2,sticky="ew",padx=4,pady=4)

        axle_editor = ttk.LabelFrame(wheel_content, text="Axle fitment — values are staged until GLOBALB is saved")
        axle_editor.grid(row=4,column=0,columnspan=2,sticky="ew",padx=4,pady=(0,4))
        headers=("Axle","X center","Z height","Track width","Radius","Full width")
        for col,title in enumerate(headers):
            ttk.Label(axle_editor,text=title).grid(row=0,column=col,sticky="w",padx=3,pady=(3,1))
            axle_editor.columnconfigure(col, weight=1 if col else 0)
        for row,axle in enumerate(("Front","Rear"),start=1):
            ttk.Label(axle_editor,text=axle).grid(row=row,column=0,sticky="w",padx=3,pady=2)
            for col,key in enumerate(("x","z","track","radius","width"),start=1):
                variable=tk.StringVar()
                self.axle_vars[(axle,key)]=variable
                entry=ttk.Entry(axle_editor,textvariable=variable,width=9)
                entry.grid(row=row,column=col,sticky="ew",padx=2,pady=2)
                entry.bind("<Return>", lambda _e: self.apply_axle_fitment())
        axle_buttons=ttk.Frame(axle_editor); axle_buttons.grid(row=3,column=0,columnspan=6,sticky="ew",padx=2,pady=(3,4))
        ttk.Button(axle_buttons,text="Apply axle values",command=self.apply_axle_fitment).pack(side="left",padx=2)
        ttk.Button(axle_buttons,text="Reset this record",command=self.reset_current_wheel_record).pack(side="left",padx=2)
        ttk.Button(axle_buttons,text="Reset all wheel edits",command=self.reset_all_wheel_edits).pack(side="left",padx=2)

        individual = ttk.LabelFrame(wheel_content, text="Selected wheel fine adjustment")
        individual.grid(row=5,column=0,columnspan=2,sticky="ew",padx=4,pady=(0,4))
        for column in range(6):
            individual.columnconfigure(column, weight=1 if column in (1,3,5) else 0)
        ttk.Label(individual,text="Wheel").grid(row=0,column=0,sticky="w",padx=3,pady=2)
        self.individual_wheel_var=tk.StringVar()
        self.individual_wheel_combo=ttk.Combobox(individual,textvariable=self.individual_wheel_var,state="readonly",width=13)
        self.individual_wheel_combo.grid(row=0,column=1,sticky="ew",padx=2,pady=2)
        self.individual_wheel_combo.bind("<<ComboboxSelected>>", lambda _e: self._load_individual_fields())
        for row,col,key,title in ((0,2,"x","X"),(0,4,"y","Y"),(1,0,"z","Z"),(1,2,"radius","Radius"),(1,4,"width","Full width")):
            ttk.Label(individual,text=title).grid(row=row,column=col,sticky="w",padx=(4 if col else 3,1),pady=2)
            variable=tk.StringVar(); self.individual_vars[key]=variable
            entry=ttk.Entry(individual,textvariable=variable,width=9)
            entry.grid(row=row,column=col+1,sticky="ew",padx=1,pady=2)
            entry.bind("<Return>", lambda _e: self.apply_individual_wheel())
        ttk.Checkbutton(individual,text="Mirror matching wheel",variable=self.symmetry_var).grid(row=2,column=0,columnspan=3,sticky="w",padx=3,pady=2)
        ttk.Button(individual,text="Apply selected wheel",command=self.apply_individual_wheel).grid(row=2,column=3,columnspan=3,sticky="ew",padx=3,pady=2)
        ttk.Label(individual,text="Wheel index and the two unknown values are preserved.").grid(row=3,column=0,columnspan=6,sticky="w",padx=3,pady=(1,3))

        save_row=ttk.Frame(wheel_content); save_row.grid(row=6,column=0,columnspan=2,sticky="ew",padx=4,pady=(0,4))
        save_row.columnconfigure(0, weight=1)
        self.wheel_stage_var=tk.StringVar(value="No staged wheel edits.")
        ttk.Label(save_row,textvariable=self.wheel_stage_var).grid(row=0,column=0,sticky="ew")
        ttk.Button(save_row,text="Save GLOBALB",command=self.save_globalb_wheel_edits).grid(row=0,column=1,sticky="e",padx=(4,0))

        self.status_var = tk.StringVar(value="Wheel Fitment Editor: stage, preview, verify and save confirmed GLOBALB wheel fields.")
        ttk.Label(self,textvariable=self.status_var,anchor="w").grid(row=2,column=0,sticky="ew",padx=6,pady=(0,5))
        self.last_export: Optional[Path] = None
        self.after_idle(self.refresh_cars)

    def refresh_cars(self) -> None:
        root = self.get_active_extracted_root()
        if not root or not root.exists():
            self.assets=[]; self.asset_by_label={}; self.car_combo["values"]=[]
            self.status_var.set("No active unpacked ZZDATA workspace.")
            return
        try:
            self.assets = discover_car_assets(root)
            self.asset_by_label = {asset.label: asset for asset in self.assets}
            self.car_combo["values"] = list(self.asset_by_label)
            self.status_var.set(f"Found {len(self.assets)} car geometry folders.")
            if self.assets and self.car_var.get() not in self.asset_by_label:
                self.car_var.set(self.assets[0].label)
        except Exception as exc:
            self.status_var.set(f"Car scan failed: {exc}")
            self.log(f"Car geometry scan failed: {exc}")

    def _load_globalb_working_source(self) -> None:
        if self.globalb_path is None or not self.globalb_path.exists():
            self.globalb_data = None
            self.original_globalb_data = None
            self.original_globalb_lzc = None
            self.loaded_globalb_path = None
            self.modified_wheel_records.clear()
            return
        resolved = self.globalb_path.resolve()
        if self.loaded_globalb_path == resolved and self.globalb_data is not None:
            return
        raw = self.globalb_path.read_bytes()
        data = decompress_lzc_bytes(raw) if self.globalb_path.suffix.upper() == ".LZC" else raw
        self.globalb_data = bytes(data)
        self.original_globalb_data = bytes(data)
        self.original_globalb_lzc = bytes(raw) if self.globalb_path.suffix.upper() == ".LZC" else None
        self.loaded_globalb_path = resolved
        self.modified_wheel_records.clear()

    def _set_asset(self, asset: CarAsset) -> None:
        self.current_asset = asset
        data, library, source = load_geometry(asset)
        self.current_data = data; self.original_data = bytes(data); self.library = library
        self.original_lzc = asset.geometry_lzc.read_bytes() if asset.geometry_lzc and asset.geometry_lzc.exists() else None
        self.modified_components.clear()
        self._refresh_geometry_pair_status(log_result=True)
        self.globalb_path = asset.globalb_path
        if self.globalb_path is None:
            root = self.get_active_extracted_root()
            if root and root.exists():
                self.globalb_path = next((p for p in root.rglob("GLOBALB.LZC") if p.is_file()), None)
                if self.globalb_path is None:
                    self.globalb_path = next((p for p in root.rglob("GLOBALB.BUN") if p.is_file()), None)
                if self.globalb_path is None:
                    self.globalb_path = next((p for p in root.rglob("GLOBALB.BIN") if p.is_file()), None)
        self._load_globalb_working_source()
        refs = ", ".join(ref.car_id for ref in asset.global_refs) or "no matching GLOBALB record"
        self.paths_var.set(
            f"{refs} | Geometry: {source} | Textures: {asset.textures_bin or 'not found'}"
        )
        ref_names = [ref.car_id for ref in asset.global_refs]
        self.global_ref_combo["values"] = ref_names
        self.global_ref_var.set(ref_names[0] if ref_names else "")
        self.load_selected_wheel_record(show_errors=False)
        self.populate_models()
        self.status_var.set(
            f"Decoded {len(library.models)} components, "
            f"{sum(m.vertex_count for m in library.models):,} vertices and "
            f"{sum(m.triangle_count for m in library.models):,} triangles. "
            f"Warnings: {len(library.warnings)}. Wheel records: {len(self.wheels)}. No unsaved component replacements."
        )
        self.log(f"Car geometry: decoded {asset.key} ({len(library.models)} components) from {source}")

    def load_selected_car(self) -> None:
        asset = self.asset_by_label.get(self.car_var.get())
        if not asset: return
        try: self._set_asset(asset)
        except Exception as exc:
            messagebox.showerror("Car geometry", str(exc)); self.log(f"Car geometry load failed: {exc}")

    def open_geometry_dialog(self) -> None:
        name = filedialog.askopenfilename(title="Open car GEOMETRY.LZC or GEOMETRY.BIN", filetypes=[("HP2 geometry", "GEOMETRY.LZC GEOMETRY.BIN"),("All files","*.*")])
        if name:
            self.open_geometry_dialog_path(Path(name))

    def open_geometry_dialog_path(self, path: Path) -> None:
        path = Path(path)
        folder=path.parent
        refs = []
        root = self.get_active_extracted_root()
        if root:
            global_path = next((p for p in root.rglob("GLOBALB.LZC") if p.is_file()), None)
            if global_path:
                try:
                    refs = [r for r in parse_globalb_refs(global_path) if folder.name.upper() in re.split(r"[\\/]", r.bin_path.upper())]
                except Exception:
                    refs = []
        global_path = None
        if root:
            global_path = next((p for p in root.rglob("GLOBALB.LZC") if p.is_file()), None)
            if global_path is None:
                global_path = next((p for p in root.rglob("GLOBALB.BUN") if p.is_file()), None)
            if global_path is None:
                global_path = next((p for p in root.rglob("GLOBALB.BIN") if p.is_file()), None)
        asset=CarAsset(folder.name.upper(),folder,path if path.suffix.upper()==".LZC" else next(iter(folder.glob("GEOMETRY.LZC")),None),path if path.suffix.upper()==".BIN" else next(iter(folder.glob("GEOMETRY.BIN")),None),next(iter(folder.glob("TEXTURES.BIN")),None),refs,global_path)
        try: self._set_asset(asset)
        except Exception as exc: messagebox.showerror("Car geometry", str(exc))

    def populate_models(self) -> None:
        self.tree.delete(*self.tree.get_children()); self.model_by_iid.clear()
        if not self.library: return
        needle=self.filter_var.get().strip().lower()
        for model in self.library.models:
            category=classify_component(model.name)
            if needle and needle not in model.name.lower() and needle not in category.lower(): continue
            iid=self.tree.insert("","end",text=model.name,values=(category,f"{model.vertex_count:,}",f"{model.triangle_count:,}",len(model.packets),len(model.materials)))
            self.model_by_iid[iid]=model

    def selected_model(self) -> Optional[HP2Model]:
        selection=self.tree.selection()
        return self.model_by_iid.get(selection[0]) if selection else None

    def show_selected_model(self) -> None:
        model=self.selected_model()
        if not model: return
        sx=model.bbox_max[0]-model.bbox_min[0]; sy=model.bbox_max[1]-model.bbox_min[1]; sz=model.bbox_max[2]-model.bbox_min[2]
        pivot=model.pivot
        lines=[
            f"Name: {model.name}", f"Category: {classify_component(model.name)}",
            f"Object hash: 0x{model.object_hash:08X}", f"Source offset: 0x{model.source_offset:X}",
            f"Vertices: {model.vertex_count:,}", f"Triangles: {model.triangle_count:,}",
            f"Draw packets: {len(model.packets)}", f"Material slots: {len(model.materials)}", "",
            f"Bounds minimum: {model.bbox_min}", f"Bounds maximum: {model.bbox_max}",
            f"Dimensions: X={sx:.4f}, Y={sy:.4f}, Z={sz:.4f}", "",
            f"Pivot translation candidate: X={pivot[12]:.5f}, Y={pivot[13]:.5f}, Z={pivot[14]:.5f}",
            "", "Material hashes:",
        ]
        lines.extend(f"  slot {mat.slot}: 0x{mat.texture_hash:08X} {mat.texture_name}" for mat in model.materials)
        lines.extend(["", "OBJ replacement notes:", "• Export this component with Export editable OBJ before changing it.", "• You may move/scale existing vertices and edit their UV coordinates.", "• Do not add, remove or reorder vertices; do not change triangle connectivity.", "• Materials, draw packets, colours, component name and object hash are preserved from the game.", f"• GLOBALB wheel placement records decoded: {len(self.wheels)} (offsets 0x120–0x180).", "• Advanced raw replacement remains strict same-size with the same name/hash.", f"• Unsaved replacement: {'yes' if model.name in self.modified_components else 'no'}"])
        self.details.configure(state="normal"); self.details.delete("1.0","end"); self.details.insert("1.0","\n".join(lines)); self.details.configure(state="disabled")

    def _selected_global_ref(self) -> Optional[GlobalBCarRef]:
        if not self.current_asset:
            return None
        selected = self.global_ref_var.get()
        return next((ref for ref in self.current_asset.global_refs if ref.car_id == selected), None)

    @staticmethod
    def _wheel_metrics(wheels: List[WheelFitment], axle: str) -> Dict[str, float]:
        pair = [wheel for wheel in wheels if wheel.axle == axle]
        if len(pair) != 2:
            raise ValueError(f"{axle} axle does not contain exactly two wheel records.")
        return {
            "x": sum(wheel.x for wheel in pair) / 2.0,
            "z": sum(wheel.z for wheel in pair) / 2.0,
            "track": abs(pair[0].y - pair[1].y),
            "radius": sum(wheel.radius for wheel in pair) / 2.0,
            "width": sum(wheel.full_width for wheel in pair) / 2.0,
        }

    def _populate_wheel_edit_fields(self) -> None:
        if len(self.wheels) != 4:
            for variable in list(self.axle_vars.values()) + list(self.individual_vars.values()):
                variable.set("")
            self.individual_wheel_combo["values"] = []
            self.individual_wheel_var.set("")
            return
        for axle in ("Front", "Rear"):
            metrics = self._wheel_metrics(self.wheels, axle)
            for key, value in metrics.items():
                self.axle_vars[(axle, key)].set(f"{value:.5f}")
        labels = [wheel.label for wheel in self.wheels]
        self.individual_wheel_combo["values"] = labels
        if self.individual_wheel_var.get() not in labels:
            self.individual_wheel_var.set(labels[0])
        self._load_individual_fields()

    def _load_individual_fields(self) -> None:
        if not self.wheels:
            return
        selected = self.wheel_tree.selection()
        if selected:
            label = self.wheel_tree.item(selected[0], "text")
            if any(wheel.label == label for wheel in self.wheels):
                self.individual_wheel_var.set(label)
        label = self.individual_wheel_var.get()
        wheel = next((item for item in self.wheels if item.label == label), None)
        if wheel is None:
            return
        self.individual_vars["x"].set(f"{wheel.x:.5f}")
        self.individual_vars["y"].set(f"{wheel.y:.5f}")
        self.individual_vars["z"].set(f"{wheel.z:.5f}")
        self.individual_vars["radius"].set(f"{wheel.radius:.5f}")
        self.individual_vars["width"].set(f"{wheel.full_width:.5f}")
        for iid in self.wheel_tree.get_children():
            if self.wheel_tree.item(iid, "text") == label:
                current = self.wheel_tree.selection()
                if not current or current[0] != iid:
                    self.wheel_tree.selection_set(iid)
                self.wheel_tree.see(iid)
                break

    @staticmethod
    def _read_float(variable: tk.StringVar, label: str) -> float:
        text = variable.get().strip()
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError(f"{label} must be a number.") from exc
        if not (-1000000.0 < value < 1000000.0):
            raise ValueError(f"{label} is outside a reasonable numeric range.")
        return value

    def _sync_modified_wheel_record(self, ref: GlobalBCarRef) -> None:
        if self.globalb_data is None or self.original_globalb_data is None:
            return
        start = ref.record_offset + 0x120
        end = ref.record_offset + 0x1A0
        if self.globalb_data[start:end] == self.original_globalb_data[start:end]:
            self.modified_wheel_records.discard(ref.record_offset)
        else:
            self.modified_wheel_records.add(ref.record_offset)
        count = len(self.modified_wheel_records)
        self.wheel_stage_var.set(
            "No staged wheel edits." if count == 0 else
            f"{count} GLOBALB car record(s) have staged wheel-fitment edits."
        )

    def _refresh_wheel_tree(self) -> None:
        self.wheel_tree.delete(*self.wheel_tree.get_children())
        for wheel in self.wheels:
            iid = f"wheel_{wheel.wheel_index}"
            self.wheel_tree.insert(
                "", "end", iid=iid, text=wheel.label,
                values=(
                    f"{wheel.x:.4f}", f"{wheel.y:.4f}", f"{wheel.z:.4f}",
                    f"{wheel.radius:.4f}", f"{wheel.full_width:.4f}",
                    wheel.wheel_index, f"0x{wheel.record_relative_offset:03X}",
                ),
            )
        self._populate_wheel_edit_fields()

    def _refresh_open_assembly_viewers(self) -> None:
        if not self.live_preview_var.get():
            return
        alive: List[CarAssemblyViewer] = []
        for viewer in self.viewer_windows:
            try:
                if viewer.winfo_exists():
                    alive.append(viewer)
                    if viewer.library is self.library:
                        viewer.update_wheels(self.wheels)
            except Exception:
                continue
        self.viewer_windows = alive

    def _stage_wheels(self, wheels: List[WheelFitment], description: str) -> None:
        ref = self._selected_global_ref()
        if ref is None or self.globalb_data is None:
            raise RuntimeError("No editable GLOBALB car record is loaded.")
        validate_wheel_fitments(wheels)
        self.globalb_data = replace_globalb_wheels(self.globalb_data, ref.record_offset, wheels)
        self.wheels = list(wheels)
        self._sync_modified_wheel_record(ref)
        self._refresh_wheel_tree()
        self._refresh_open_assembly_viewers()
        self.status_var.set(description + " Save GLOBALB / Replace Source to commit it.")

    def load_selected_wheel_record(self, *, show_errors: bool = True) -> None:
        self.wheels = []
        self.wheel_tree.delete(*self.wheel_tree.get_children())
        ref = self._selected_global_ref()
        if ref is None or self.globalb_path is None or not self.globalb_path.exists():
            self.wheel_summary_var.set(
                "No matching GLOBALB record is available. The assembly viewer can still show decoded body components, "
                "but it cannot place the four tire/brake instances."
            )
            self._populate_wheel_edit_fields()
            return
        try:
            self._load_globalb_working_source()
            if self.globalb_data is None:
                raise RuntimeError("GLOBALB could not be loaded into the wheel editor.")
            self.wheels = parse_globalb_wheels(self.globalb_data, ref.record_offset)
            self._refresh_wheel_tree()
            front = [wheel for wheel in self.wheels if wheel.axle == "Front"]
            rear = [wheel for wheel in self.wheels if wheel.axle == "Rear"]
            wheelbase = abs(sum(w.x for w in front) / len(front) - sum(w.x for w in rear) / len(rear)) if front and rear else 0.0
            front_track = abs(front[0].y - front[1].y) if len(front) == 2 else 0.0
            rear_track = abs(rear[0].y - rear[1].y) if len(rear) == 2 else 0.0
            staged = " This record has unsaved edits." if ref.record_offset in self.modified_wheel_records else ""
            self.wheel_summary_var.set(
                f"Four wheel records from {ref.car_id} in {self.globalb_path.name}. "
                f"X is front/rear, Y is left/right and Z is up. Wheelbase {wheelbase:.3f}; "
                f"front track {front_track:.3f}; rear track {rear_track:.3f}.{staged} "
                "Radius and width are editable. Wheel index and the final two unknown values are preserved."
            )
            self._sync_modified_wheel_record(ref)
        except Exception as exc:
            self.wheel_summary_var.set(f"Wheel record decode failed: {exc}")
            if show_errors:
                messagebox.showerror("GLOBALB wheel fitment", str(exc))

    def apply_axle_fitment(self) -> None:
        if len(self.wheels) != 4:
            messagebox.showinfo("Wheel fitment", "Load a car with four GLOBALB wheel records first.")
            return
        try:
            updated = list(self.wheels)
            for axle in ("Front", "Rear"):
                x = self._read_float(self.axle_vars[(axle, "x")], f"{axle} X center")
                z = self._read_float(self.axle_vars[(axle, "z")], f"{axle} Z height")
                track = self._read_float(self.axle_vars[(axle, "track")], f"{axle} track width")
                radius = self._read_float(self.axle_vars[(axle, "radius")], f"{axle} radius")
                width = self._read_float(self.axle_vars[(axle, "width")], f"{axle} full width")
                if track <= 0.0:
                    raise ValueError(f"{axle} track width must be greater than zero.")
                if width <= 0.0:
                    raise ValueError(f"{axle} full width must be greater than zero.")
                for index, wheel in enumerate(updated):
                    if wheel.axle != axle:
                        continue
                    y = track / 2.0 if wheel.side == "Left" else -track / 2.0
                    updated[index] = replace(
                        wheel, x=x, y=y, z=z, radius=radius, half_width=width / 2.0,
                    )
            self._stage_wheels(updated, "Applied front and rear axle fitment to the staged GLOBALB data.")
        except Exception as exc:
            messagebox.showerror("Apply axle fitment", str(exc))

    def apply_individual_wheel(self) -> None:
        if len(self.wheels) != 4:
            messagebox.showinfo("Wheel fitment", "Load a car with four GLOBALB wheel records first.")
            return
        label = self.individual_wheel_var.get()
        index = next((i for i, wheel in enumerate(self.wheels) if wheel.label == label), None)
        if index is None:
            messagebox.showinfo("Wheel fitment", "Select a wheel first.")
            return
        try:
            x = self._read_float(self.individual_vars["x"], f"{label} X")
            y = self._read_float(self.individual_vars["y"], f"{label} Y")
            z = self._read_float(self.individual_vars["z"], f"{label} Z")
            radius = self._read_float(self.individual_vars["radius"], f"{label} radius")
            width = self._read_float(self.individual_vars["width"], f"{label} full width")
            updated = list(self.wheels)
            selected = replace(updated[index], x=x, y=y, z=z, radius=radius, half_width=width / 2.0)
            updated[index] = selected
            if self.symmetry_var.get():
                counterpart = {
                    "Front left": "Front right", "Front right": "Front left",
                    "Rear left": "Rear right", "Rear right": "Rear left",
                }[label]
                opposite = next(i for i, wheel in enumerate(updated) if wheel.label == counterpart)
                updated[opposite] = replace(
                    updated[opposite], x=x, y=-y, z=z, radius=radius, half_width=width / 2.0,
                )
            self._stage_wheels(updated, f"Applied {label} fine adjustment" + (" with mirrored counterpart." if self.symmetry_var.get() else "."))
        except Exception as exc:
            messagebox.showerror("Apply selected wheel", str(exc))

    def reset_current_wheel_record(self) -> None:
        ref = self._selected_global_ref()
        if ref is None or self.globalb_data is None or self.original_globalb_data is None:
            messagebox.showinfo("Wheel fitment", "No GLOBALB wheel record is loaded.")
            return
        try:
            original = parse_globalb_wheels(self.original_globalb_data, ref.record_offset)
            self.globalb_data = replace_globalb_wheels(self.globalb_data, ref.record_offset, original)
            self.wheels = original
            self._sync_modified_wheel_record(ref)
            self._refresh_wheel_tree()
            self._refresh_open_assembly_viewers()
            self.status_var.set(f"Restored staged wheel values for {ref.car_id} to the loaded source values.")
        except Exception as exc:
            messagebox.showerror("Reset wheel record", str(exc))

    def reset_all_wheel_edits(self) -> None:
        if self.original_globalb_data is None:
            messagebox.showinfo("Wheel fitment", "No GLOBALB source is loaded.")
            return
        if self.modified_wheel_records and not messagebox.askyesno(
            "Reset all wheel edits", "Discard all staged wheel-fitment edits in the loaded GLOBALB file?"
        ):
            return
        self.globalb_data = bytes(self.original_globalb_data)
        self.modified_wheel_records.clear()
        self.wheel_stage_var.set("No staged wheel edits.")
        self.load_selected_wheel_record(show_errors=False)
        self._refresh_open_assembly_viewers()
        self.status_var.set("Discarded all staged GLOBALB wheel-fitment edits.")

    def save_globalb_wheel_edits(self) -> None:
        if self.globalb_path is None or self.globalb_data is None:
            messagebox.showinfo("Wheel fitment", "No editable GLOBALB source is loaded.")
            return
        if not self.modified_wheel_records:
            messagebox.showinfo("Wheel fitment", "There are no staged wheel edits to save.")
            return
        try:
            # Parse every modified record before any disk write.
            refs_by_offset = {ref.record_offset: ref for asset in self.assets for ref in asset.global_refs}
            for offset in sorted(self.modified_wheel_records):
                validate_wheel_fitments(parse_globalb_wheels(self.globalb_data, offset))
            changed_bytes = sum(
                1 for a, b in zip(self.globalb_data, self.original_globalb_data or b"") if a != b
            )
            saved_lzc: Optional[bytes] = None
            if (self.globalb_path.stem.upper() == "GLOBALB"
                    and self.globalb_path.with_suffix(".BUN").is_file()
                    and self.globalb_path.with_suffix(".LZC").is_file()):
                revision = pair_revision(self.globalb_path)
                bun = self.globalb_path.with_suffix(".BUN").read_bytes()
                lzc = self.globalb_path.with_suffix(".LZC").read_bytes()
                if bun != self.original_globalb_data or decompress_lzc_bytes(lzc) != bun:
                    raise RuntimeError("GLOBALB changed since wheel data was loaded. Reopen the car before saving.")
                save_synchronized_globalb_pair(self.globalb_data, self.globalb_path, expected_revision=revision)
                saved_lzc = self.globalb_path.with_suffix(".LZC").read_bytes()
            elif self.globalb_path.suffix.upper() == ".LZC":
                if self.original_globalb_lzc is None:
                    raise RuntimeError("The original GLOBALB.LZC template is unavailable.")
                saved_lzc = build_lzc_bytes(
                    self.globalb_data,
                    template=self.original_globalb_lzc,
                    preserve_template_size=True,
                )
                if len(saved_lzc) != len(self.original_globalb_lzc):
                    raise RuntimeError("Recompressed GLOBALB.LZC did not preserve the original fixed slot size.")
                if decompress_lzc_bytes(saved_lzc) != self.globalb_data:
                    raise RuntimeError("GLOBALB.LZC verification failed before writing.")
                self._backup_once(self.globalb_path)
                self.globalb_path.write_bytes(saved_lzc)
                disk = self.globalb_path.read_bytes()
                if disk != saved_lzc or decompress_lzc_bytes(disk) != self.globalb_data:
                    raise RuntimeError("GLOBALB.LZC write verification failed.")
            else:
                self._backup_once(self.globalb_path)
                self.globalb_path.write_bytes(self.globalb_data)
                if self.globalb_path.read_bytes() != self.globalb_data:
                    raise RuntimeError("GLOBALB write verification failed.")

            committed = len(self.modified_wheel_records)
            names = [refs_by_offset[offset].car_id for offset in sorted(self.modified_wheel_records) if offset in refs_by_offset]
            self.original_globalb_data = bytes(self.globalb_data)
            if saved_lzc is not None:
                self.original_globalb_lzc = saved_lzc
            self.modified_wheel_records.clear()
            self.wheel_stage_var.set("No staged wheel edits.")
            self.load_selected_wheel_record(show_errors=False)
            description = ", ".join(names) if names else f"{committed} record(s)"
            self.status_var.set(
                f"Saved and verified GLOBALB wheel fitment for {description}; {changed_bytes:,} payload bytes changed. "
                "Create ISO to test in PCSX2."
            )
            self.log(
                f"Wheel fitment: saved {committed} GLOBALB record(s) to {self.globalb_path}; "
                f"{changed_bytes} decompressed bytes changed"
            )
            messagebox.showinfo("GLOBALB wheel fitment saved", self.status_var.get())
        except Exception as exc:
            messagebox.showerror("Save GLOBALB wheel fitment", str(exc))

    def open_assembly_preview(self) -> None:
        if not self.library or not self.current_asset:
            messagebox.showinfo("Car assembly preview", "Load a car first.")
            return
        try:
            viewer = CarAssemblyViewer(
                self.winfo_toplevel(), self.library, self.wheels, car_name=self.global_ref_var.get() or self.current_asset.key,
                on_status=self.status_var.set,
            )
            self.viewer_windows.append(viewer)
            viewer.bind("<Destroy>", lambda _e, window=viewer: self.viewer_windows.remove(window) if window in self.viewer_windows else None)
            self.status_var.set(
                f"Opened assembled preview for {self.global_ref_var.get() or self.current_asset.key}: "
                f"{len(self.library.models)} decoded components and {len(self.wheels)} GLOBALB wheel records."
            )
        except Exception as exc:
            messagebox.showerror("Car assembly preview", str(exc))

    def export_wheel_report(self) -> None:
        if not self.wheels or not self.current_asset:
            messagebox.showinfo("Wheel report", "Load a car with a matching GLOBALB wheel record first.")
            return
        target = filedialog.asksaveasfilename(
            title="Export GLOBALB wheel fitment report",
            defaultextension=".csv",
            initialfile=f"{_safe_name(self.global_ref_var.get() or self.current_asset.key)}_wheel_fitment.csv",
            filetypes=[("CSV report", "*.csv")],
        )
        if not target:
            return
        try:
            with Path(target).open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(("wheel","x_front","y_left","z_up","radius","half_width","full_width","wheel_index","record_relative_offset","absolute_file_offset","unknown_side_value","unknown_last_value"))
                for wheel in self.wheels:
                    writer.writerow((wheel.label,wheel.x,wheel.y,wheel.z,wheel.radius,wheel.half_width,wheel.full_width,wheel.wheel_index,f"0x{wheel.record_relative_offset:X}",f"0x{wheel.absolute_offset:X}",wheel.unknown_side_value,wheel.unknown_last_value))
            self.last_export = Path(target).parent
            self.status_var.set(f"Exported wheel-fitment report to {target}")
        except Exception as exc:
            messagebox.showerror("Wheel report", str(exc))

    def export_selected_obj(self) -> None:
        model=self.selected_model()
        if not model: messagebox.showinfo("Car geometry","Select a component first."); return
        target=filedialog.asksaveasfilename(title="Export component OBJ",defaultextension=".obj",initialfile=f"{_safe_name(model.name)}.obj",filetypes=[("Wavefront OBJ","*.obj")])
        if not target:return
        try:
            obj,_=write_model_obj(model,Path(target),copy_textures=False); write_model_manifest(model,obj.with_suffix(".json")); self.last_export=obj.parent
            self.status_var.set(f"Exported {model.name} to {obj}")
        except Exception as exc: messagebox.showerror("OBJ export",str(exc))

    def import_selected_obj(self) -> None:
        model = self.selected_model()
        if not model or self.current_data is None:
            messagebox.showinfo("Car geometry", "Select a component first.")
            return
        name = filedialog.askopenfilename(
            title=f"Import edited same-topology OBJ for {model.name}",
            filetypes=[("Wavefront OBJ", "*.obj"), ("All files", "*.*")],
        )
        if not name:
            return
        try:
            original = self._raw_container(model)
            result = replace_model_container_from_obj(original, model, Path(name), flip_v=True)
            if result.container == original:
                self.status_var.set(
                    f"{model.name}: OBJ validated and rebuilt byte-identically; no geometry edit was staged."
                )
                messagebox.showinfo(
                    "OBJ component round trip",
                    "The OBJ has the required topology and rebuilt byte-identically. No edit was staged.",
                )
                return
            working = bytearray(self.current_data)
            start = model.source_offset
            working[start:start + len(original)] = result.container
            previous = self.current_data
            self.current_data = bytes(working)
            try:
                self._reparse_working_geometry()
            except Exception:
                self.current_data = previous
                self._reparse_working_geometry()
                raise
            self.modified_components.add(result.model.name)
            self.status_var.set(
                f"Staged OBJ replacement for {result.model.name}: "
                f"{result.changed_position_count:,} position(s), {result.changed_uv_count:,} UV(s) changed. "
                "Use Verify GEOMETRY round trip, then Save / Replace Source."
            )
            self.log(
                f"Car geometry: staged same-topology OBJ replacement for {result.model.name}; "
                f"positions={result.changed_position_count}, uvs={result.changed_uv_count}"
            )
            messagebox.showinfo(
                "OBJ replacement staged",
                self.status_var.get() +
                "\n\nThe importer preserved the original PS2 packets, materials, vertex colours, name, hash and container size.",
            )
        except OBJImportError as exc:
            messagebox.showerror(
                "OBJ replacement rejected",
                str(exc) +
                "\n\nStart from Export editable OBJ and keep its vertex order and topology unchanged.",
            )
        except Exception as exc:
            messagebox.showerror("OBJ replacement", str(exc))

    def export_selected_raw(self) -> None:
        model=self.selected_model()
        if not model or self.current_data is None: messagebox.showinfo("Car geometry","Select a component first."); return
        target=filedialog.asksaveasfilename(title="Export raw model container",defaultextension=".bin",initialfile=f"{_safe_name(model.name)}.model.bin",filetypes=[("Raw model container","*.bin")])
        if not target:return
        size=struct.unpack_from("<I",self.current_data,model.source_offset+4)[0]
        Path(target).write_bytes(self.current_data[model.source_offset:model.source_offset+8+size]); self.last_export=Path(target).parent
        self.status_var.set(f"Exported raw model container to {target}")

    def export_all(self) -> None:
        if not self.current_asset or self.current_data is None or not self.library:
            messagebox.showinfo("Car geometry","Load a car first."); return
        parent=filedialog.askdirectory(title="Choose parent folder for the car geometry export")
        if not parent:return
        output=Path(parent)/f"{self.current_asset.key}_Car_Geometry_Export"
        try:
            export_car_inventory(self.current_asset,self.current_data,self.library,output); self.last_export=output
            self.status_var.set(f"Exported complete car geometry folder: {output}"); messagebox.showinfo("Car geometry export",f"Export complete.\n\n{output}")
        except Exception as exc: messagebox.showerror("Car geometry export",str(exc))


    def _raw_container(self, model: HP2Model, data: Optional[bytes] = None) -> bytes:
        source = data if data is not None else self.current_data
        if source is None:
            raise RuntimeError("No geometry is loaded.")
        if model.source_offset + 8 > len(source):
            raise ValueError("Model source offset is outside the geometry file.")
        size = struct.unpack_from("<I", source, model.source_offset + 4)[0]
        end = model.source_offset + 8 + size
        if end > len(source):
            raise ValueError("Model container extends beyond the geometry file.")
        return source[model.source_offset:end]

    def _validate_replacement_container(self, model: HP2Model, replacement: bytes) -> HP2Model:
        original = self._raw_container(model)
        if len(replacement) != len(original):
            raise ValueError(
                f"Advanced raw replacement requires an exact-size container. Expected {len(original):,} bytes, "
                f"received {len(replacement):,} bytes."
            )
        if replacement[:4] != original[:4]:
            raise ValueError("Chunk type does not match the selected component.")
        declared = struct.unpack_from("<I", replacement, 4)[0]
        if declared + 8 != len(replacement):
            raise ValueError("Replacement chunk header size does not match the file length.")
        try:
            candidate = parse_model_container(replacement, source_offset=0, pack_index=model.pack_index)
        except Exception as exc:
            raise ValueError(f"Replacement model container could not be decoded: {exc}") from exc
        if candidate.name != model.name or candidate.object_hash != model.object_hash:
            raise ValueError(
                "Component identity mismatch. Raw replacement requires the same model name and object hash "
                f"({model.name}, 0x{model.object_hash:08X})."
            )
        return candidate

    def _reparse_working_geometry(self) -> None:
        if self.current_data is None:
            raise RuntimeError("No geometry is loaded.")
        library = parse_track_model_library(self.current_data, strict=False)
        if not library.models:
            raise ValueError("Rebuilt geometry did not contain any decodable components.")
        self.library = library
        self.populate_models()

    def replace_selected_raw(self) -> None:
        model = self.selected_model()
        if not model or self.current_data is None:
            messagebox.showinfo("Car geometry", "Select a component first.")
            return
        name = filedialog.askopenfilename(
            title=f"Replace {model.name} with an exported raw model container",
            filetypes=[("Raw model container", "*.bin"), ("All files", "*.*")],
        )
        if not name:
            return
        try:
            replacement = Path(name).read_bytes()
            candidate = self._validate_replacement_container(model, replacement)
            original = self._raw_container(model)
            if replacement == original:
                self.status_var.set(f"{model.name}: replacement is byte-identical; round-trip input is valid.")
                messagebox.showinfo("Raw component round trip", "The exported component is byte-identical and valid. No edit was staged.")
                return
            working = bytearray(self.current_data)
            start = model.source_offset
            working[start:start + len(replacement)] = replacement
            previous = self.current_data
            self.current_data = bytes(working)
            try:
                self._reparse_working_geometry()
            except Exception:
                self.current_data = previous
                self._reparse_working_geometry()
                raise
            self.modified_components.add(candidate.name)
            self.status_var.set(f"Staged strict same-size raw replacement for {candidate.name}. Save / Replace Source to write it.")
            self.log(f"Car geometry: staged raw replacement for {candidate.name}")
        except Exception as exc:
            messagebox.showerror("Raw component replacement", str(exc))

    def restore_selected(self) -> None:
        model = self.selected_model()
        if not model or self.current_data is None or self.original_data is None:
            messagebox.showinfo("Car geometry", "Select a component first.")
            return
        original_library = parse_track_model_library(self.original_data, strict=False)
        original_model = next((item for item in original_library.models if item.name == model.name and item.object_hash == model.object_hash), None)
        if original_model is None:
            messagebox.showerror("Restore component", "The selected component could not be found in the original geometry.")
            return
        current_raw = self._raw_container(model)
        original_raw = self._raw_container(original_model, self.original_data)
        if len(current_raw) != len(original_raw):
            messagebox.showerror("Restore component", "The current and original container sizes differ.")
            return
        working = bytearray(self.current_data)
        working[model.source_offset:model.source_offset + len(original_raw)] = original_raw
        self.current_data = bytes(working)
        self.modified_components.discard(model.name)
        self._reparse_working_geometry()
        self.status_var.set(f"Restored {model.name} from the original loaded geometry.")

    def _build_verified_lzc(self) -> bytes:
        if self.current_data is None:
            raise RuntimeError("No geometry is loaded.")
        template = self.original_lzc
        if template is None:
            return build_lzc_bytes(self.current_data, preserve_template_size=False)
        rebuilt = build_lzc_bytes(self.current_data, template=template, preserve_template_size=True)
        if len(rebuilt) != len(template):
            raise ValueError(
                f"Recompressed GEOMETRY.LZC is {len(rebuilt):,} bytes but the original slot is {len(template):,}. "
                "Fast Test ISO requires the same size."
            )
        if decompress_lzc_bytes(rebuilt) != self.current_data:
            raise RuntimeError("GEOMETRY.LZC verification failed after recompression.")
        return rebuilt

    def verify_round_trip(self) -> None:
        if self.current_data is None:
            messagebox.showinfo("Car geometry", "Load a car first.")
            return
        try:
            rebuilt = self._build_verified_lzc()
            reparsed = parse_track_model_library(decompress_lzc_bytes(rebuilt), strict=False)
            if len(reparsed.models) != len(self.library.models if self.library else []):
                raise RuntimeError("Component count changed during verified round trip.")
            changed = sum(1 for a, b in zip(self.current_data, self.original_data or b"") if a != b)
            self.status_var.set(
                f"Verified geometry round trip: {len(reparsed.models)} components, {len(rebuilt):,}-byte LZC, "
                f"{changed:,} working BIN byte changes."
            )
            messagebox.showinfo("Verified geometry round trip", self.status_var.get())
        except Exception as exc:
            messagebox.showerror("Geometry round trip", str(exc))

    @staticmethod
    def _backup_once(path: Path) -> Path:
        backup = path.with_suffix(path.suffix + ".bak")
        if path.exists() and not backup.exists():
            shutil.copy2(path, backup)
        return backup

    def _refresh_geometry_pair_status(self, *, log_result: bool = False):
        if not self.current_asset:
            self.geometry_pair_var.set("GEOMETRY pair: no car loaded")
            return None
        try:
            status = inspect_geometry_pair(self.current_asset.geometry_lzc, self.current_asset.geometry_bin)
            if status.synchronized:
                label = (
                    f"GEOMETRY pair: SYNCHRONIZED | decoded {status.decoded_size:,} bytes | "
                    f"BIN SHA-256 {status.bin_sha256[:12]}…"
                )
            else:
                label = f"GEOMETRY pair: ATTENTION — {status.detail}"
            self.geometry_pair_var.set(label)
            if log_result:
                self.log(f"Car geometry pair [{self.current_asset.key}]: {status.detail}")
            return status
        except Exception as exc:
            self.geometry_pair_var.set(f"GEOMETRY pair: verification failed — {exc}")
            if log_result:
                self.log(f"Car geometry pair verification failed: {exc}")
            return None

    def verify_or_repair_geometry_pair(self) -> None:
        if not self.current_asset or self.current_data is None:
            messagebox.showinfo("GEOMETRY pair", "Load a car first.")
            return
        status = self._refresh_geometry_pair_status(log_result=True)
        if status is None:
            return
        if status.synchronized and not self.modified_components:
            messagebox.showinfo(
                "GEOMETRY pair verified",
                "GEOMETRY.BIN is byte-for-byte identical to decompressed GEOMETRY.LZC.",
            )
            return
        extra = "\n\nThis will also commit the staged component changes." if self.modified_components else ""
        if not messagebox.askyesno(
            "Repair GEOMETRY pair",
            f"{status.detail}\n\nRegenerate both GEOMETRY.LZC and GEOMETRY.BIN from the currently loaded geometry?{extra}",
        ):
            return
        self.save_replace_source()

    def save_replace_source(self) -> None:
        if not self.current_asset or self.current_data is None:
            messagebox.showinfo("Car geometry", "Load a car first.")
            return
        if not self.current_asset.geometry_lzc and not self.current_asset.geometry_bin:
            messagebox.showerror("Car geometry", "No workspace GEOMETRY source file is available.")
            return
        try:
            count = len(self.modified_components)
            result = save_geometry_pair(
                decoded_data=self.current_data,
                lzc_path=self.current_asset.geometry_lzc,
                bin_path=self.current_asset.geometry_bin,
                template_lzc=self.original_lzc,
                preserve_lzc_size=self.original_lzc is not None,
            )
            self.current_asset.geometry_lzc = result.lzc_path
            self.current_asset.geometry_bin = result.bin_path
            self.original_data = bytes(self.current_data)
            self.original_lzc = result.lzc_path.read_bytes()
            self.modified_components.clear()
            status = self._refresh_geometry_pair_status(log_result=True)
            if status is None or not status.synchronized:
                raise RuntimeError("Post-save GEOMETRY pair verification did not report a synchronized pair.")
            self.status_var.set(
                f"Saved and verified GEOMETRY.LZC + GEOMETRY.BIN as one synchronized pair. "
                f"{count} staged component replacement(s) committed; decoded SHA-256 "
                f"{result.decoded_sha256[:16]}…. Create ISO to test in PCSX2."
            )
            self.log(
                f"Car geometry: transactional pair save verified for {self.current_asset.key}; "
                f"LZC={result.lzc_size:,} bytes; BIN={result.bin_size:,} bytes; "
                f"decoded_sha256={result.decoded_sha256}; committed={count}"
            )
            messagebox.showinfo("Car geometry pair saved", self.status_var.get())
        except Exception as exc:
            self._refresh_geometry_pair_status(log_result=True)
            messagebox.showerror("Save car geometry", str(exc))

    def open_ug1_conversion_wizard(self) -> None:
        if not self.assets:
            self.refresh_cars()
        if not self.assets:
            messagebox.showinfo("Import UG1 Car", "Open/unpack an HP2 workspace before starting the converter.")
            return
        if self.current_asset is None:
            asset = self.asset_by_label.get(self.car_var.get())
            if asset is None:
                asset = self.assets[0]
                self.car_var.set(asset.label)
            try:
                self._set_asset(asset)
            except Exception as exc:
                messagebox.showerror("Import UG1 Car", str(exc))
                return
        try:
            wizard = UG1ConversionWizard(
                self,
                host=self,
                log=self.log,
                create_fast_iso=self.create_fast_iso,
                create_growing_iso=self.create_growing_iso,
            )
            wizard.focus_set()
        except Exception as exc:
            messagebox.showerror("Import UG1 Car", str(exc))

    def analyze_ug1_package(self) -> None:
        if not self.current_asset or not self.library:
            messagebox.showinfo("UG1 package comparison", "Load the HP2 car you want to replace first.")
            return
        name = filedialog.askopenfilename(
            title="Select an NFS Underground 1 car package or GEOMETRY.BIN",
            filetypes=[
                ("UG1 car packages", "*.7z *.zip"),
                ("UG1 GEOMETRY.BIN", "GEOMETRY.BIN"),
                ("All files", "*.*"),
            ],
        )
        if not name:
            return
        try:
            source = Path(name)
            package = inspect_ug1_package(source)
            report = build_comparison_report(package, self.library.models, self.current_asset.key)
            root = self.get_active_extracted_root()
            base = (root.parent if root else self.current_asset.folder) / "research" / "UG1_TO_HP2"
            report_path = base / f"{source.stem}_to_{self.current_asset.key}_comparison.json"
            write_comparison_report(report, report_path)
            manifest = build_normalized_car_project_manifest(package, report, self.current_asset.key)
            manifest_path = base / f"{source.stem}_to_{self.current_asset.key}_conversion_project.json"
            write_normalized_car_project_manifest(manifest, manifest_path)
            self.last_ug1_report = report_path

            ug = package.geometry
            hp2_vertices = sum(model.vertex_count for model in self.library.models)
            hp2_triangles = sum(model.triangle_count for model in self.library.models)
            mapping = report["candidate_mapping"]
            lines = [
                f"UG1 source: {source}",
                f"UG1 PC geometry: {ug.mesh_count} meshes, {ug.total_vertices:,} vertices, {ug.total_faces:,} faces",
                f"HP2 PS2 target {self.current_asset.key}: {len(self.library.models)} components, "
                f"{hp2_vertices:,} vertices, {hp2_triangles:,} triangles",
                "",
                "Direct GEOMETRY.BIN replacement: NOT COMPATIBLE",
                "• UG1 uses 0x80134000 PC chunks with interleaved 36-byte vertices and indexed faces.",
                "• HP2 PS2 uses 0x80034002 components with VIF1 streams and triangle strips.",
                "• UG1 stores per-car TEXTURES.BIN/VINYLS.BIN; HP2 uses the shared CARS/TEXTURES.BIN pack.",
                (f"• Configuration metadata: {package.config.path} ({package.config.magic} v{package.config.format_version}; encoded payload not decoded)"
                 if package.config else "• Configuration metadata: no .u1car file found in the selected package."),
                "",
                f"UG1 body candidates: {', '.join(mapping['ug1_body_candidates'][:6]) or 'none detected'}",
                f"HP2 body/LOD targets: {', '.join(mapping['hp2_body_lods']) or 'none detected'}",
                "",
                "Converter verdict: feasible as a real source-mesh -> HP2 PS2 compiler, not as a file copy.",
                "The current importer remains same-topology only; arbitrary UG1 topology needs a new VIF packet compiler, "
                "material/texture remapping, LOD generation, and part/pivot mapping.",
                "",
                f"Full evidence report: {report_path}",
                f"Normalized conversion project: {manifest_path}",
            ]
            window = tk.Toplevel(self)
            window.title(f"UG1 -> HP2 comparison: {source.name} to {self.current_asset.key}")
            window.geometry("920x650")
            window.rowconfigure(0, weight=1); window.columnconfigure(0, weight=1)
            text = tk.Text(window, wrap="word", font=("Consolas", 10))
            text.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
            scroll = ttk.Scrollbar(window, orient="vertical", command=text.yview)
            scroll.grid(row=0, column=1, sticky="ns", pady=8)
            text.configure(yscrollcommand=scroll.set)
            text.insert("1.0", "\n".join(lines))
            text.configure(state="disabled")
            actions = ttk.Frame(window); actions.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 8))
            ttk.Button(actions, text="Open report folder", command=lambda: self._open_path(report_path.parent)).pack(side="left")
            ttk.Button(actions, text="Close", command=window.destroy).pack(side="right")
            self.log(
                f"UG1 comparison: {source.name} -> {self.current_asset.key}; "
                f"UG1 meshes={ug.mesh_count}, vertices={ug.total_vertices}, faces={ug.total_faces}; "
                f"config={package.config.path if package.config else 'none'}; report={report_path}; project={manifest_path}"
            )
        except Exception as exc:
            messagebox.showerror("UG1 package comparison", str(exc))

    @staticmethod
    def _open_path(path: Path) -> None:
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            messagebox.showerror("Open folder", str(exc))

    def open_last_export(self) -> None:
        if not self.last_export or not self.last_export.exists():
            messagebox.showinfo("Car geometry", "No export folder has been created in this session.")
            return
        self._open_path(self.last_export)
