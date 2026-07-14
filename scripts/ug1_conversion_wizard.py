#!/usr/bin/env python3
"""Three-page experimental UG1 PC -> HP2 PS2 car import wizard."""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from geometry_pair import save_geometry_pair
from hp2_mesh import HP2Model, parse_track_model_library, write_model_obj
from ug1_geometry import parse_ug1_geometry, parse_ug1_textures, parse_u1car
from ug1_hp2_converter import (
    PACKET_MODE_SINGLE_STRIP,
    PACKET_MODE_TRIANGLE_SAFE,
    ConversionBuildResult,
    build_exact_component_conversion,
    build_experimental_lod_chain,
    build_experimental_lod_chain_fitting_bin_slot,
)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    filedialog = None
    messagebox = None
    ttk = None


class UG1ConversionWizard(tk.Toplevel if tk else object):
    """Guide selection, validation, conversion, transactional save, and ISO build."""

    def __init__(
        self,
        parent,
        *,
        host,
        log: Callable[[str], None],
        create_fast_iso: Optional[Callable[[], None]] = None,
        create_growing_iso: Optional[Callable[[], None]] = None,
    ) -> None:
        if tk is None or ttk is None:
            raise RuntimeError("Tkinter is required for the UG1 import wizard.")
        super().__init__(parent)
        self.host = host
        self.log = log
        self.create_fast_iso = create_fast_iso
        self.create_growing_iso = create_growing_iso
        self.title("Import NFS Underground 1 Car")
        self.geometry("990x720")
        self.minsize(850, 620)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self.page_index = 0
        self.analysis_ok = False
        self.analysis_geometry = None
        self.analysis_textures = None
        self.analysis_config = None
        self.body_candidates: list[str] = []
        self.donor_lods: list[HP2Model] = []

        current_label = host.current_asset.label if host.current_asset else ""
        self.donor_var = tk.StringVar(value=current_label)
        self.geometry_var = tk.StringVar()
        self.textures_var = tk.StringVar()
        self.config_var = tk.StringVar()
        self.source_mesh_var = tk.StringVar()
        self.geometry_mode_var = tk.StringVar(value="exact_strips")
        self.output_mode_var = tk.StringVar(value="growing")
        self.step_var = tk.StringVar()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._build_header()
        self.container = ttk.Frame(self)
        self.container.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        self.container.rowconfigure(0, weight=1)
        self.container.columnconfigure(0, weight=1)
        self.pages = [self._build_page_select(), self._build_page_analysis(), self._build_page_convert()]
        self._show_page(0)

    def _build_header(self) -> None:
        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        header.columnconfigure(0, weight=1)
        ttk.Label(
            header,
            text="UG1 → HP2 PS2 Car Replacement",
            font=("Segoe UI", 15, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(header, textvariable=self.step_var).grid(row=1, column=0, sticky="w", pady=(2, 0))

    def _build_page_select(self):
        page = ttk.Frame(self.container)
        page.grid(row=0, column=0, sticky="nsew")
        page.columnconfigure(1, weight=1)
        intro = (
            "Choose the HP2 donor slot and the three UG1 inputs. The .u1car file is optional; "
            "when present, it is inspected separately and no undecoded values are guessed."
        )
        ttk.Label(page, text=intro, wraplength=900, justify="left").grid(
            row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=(8, 16)
        )
        ttk.Label(page, text="HP2 car to replace").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        self.donor_combo = ttk.Combobox(
            page,
            textvariable=self.donor_var,
            values=[asset.label for asset in self.host.assets],
            state="readonly",
        )
        self.donor_combo.grid(row=1, column=1, columnspan=2, sticky="ew", padx=8, pady=6)

        self._file_row(page, 2, "UG1 GEOMETRY.BIN", self.geometry_var, self._browse_geometry)
        self._file_row(page, 3, "UG1 TEXTURES.BIN", self.textures_var, self._browse_textures)
        self._file_row(page, 4, "UG1 .u1car patch (optional)", self.config_var, self._browse_config)

        policy = ttk.LabelFrame(page, text="Geometry preservation / HP2 packet strategy")
        policy.grid(row=5, column=0, columnspan=3, sticky="ew", padx=8, pady=(16, 8))
        ttk.Radiobutton(
            policy,
            text=(
                "Keep the full decoded UG1 body (A only, no simplification) — recommended first test; "
                "re-encode it as one uninterrupted HP2 strip per packet"
            ),
            variable=self.geometry_mode_var,
            value="exact_strips",
            command=self._sync_mode_controls,
        ).pack(anchor="w", padx=8, pady=(7, 3))
        ttk.Radiobutton(
            policy,
            text=(
                "Keep the full decoded UG1 body (A only, one source triangle per packet) — largest/slowest "
                "diagnostic fallback"
            ),
            variable=self.geometry_mode_var,
            value="exact_triangles",
            command=self._sync_mode_controls,
        ).pack(anchor="w", padx=8, pady=3)
        ttk.Radiobutton(
            policy,
            text=(
                "Generate reduced A/B/C/D bodies — smaller archive, but simplification and four generated "
                "components add more variables"
            ),
            variable=self.geometry_mode_var,
            value="reduced_lods",
            command=self._sync_mode_controls,
        ).pack(anchor="w", padx=8, pady=(3, 7))

        mode = ttk.LabelFrame(page, text="Archive / ISO output mode")
        mode.grid(row=6, column=0, columnspan=3, sticky="ew", padx=8, pady=8)
        self.fast_mode_button = ttk.Radiobutton(
            mode,
            text="Fast Test exact slots — reduced A/B/C/D mode only; BIN and LZC cannot grow",
            variable=self.output_mode_var,
            value="fast",
        )
        self.fast_mode_button.pack(anchor="w", padx=8, pady=(7, 3))
        ttk.Radiobutton(
            mode,
            text=(
                "Growing ZZDATA — rebuild ZDIR + ZZDATA with new entry sizes, then extend/rebuild the ISO; "
                "required for no-simplification modes"
            ),
            variable=self.output_mode_var,
            value="growing",
        ).pack(anchor="w", padx=8, pady=(3, 7))

        note = ttk.Label(
            page,
            text=(
                "All modes retain donor mirrors, wheels, brakes, plate, scuffs, wiper, gameplay data and "
                "texture hashes. The source model cannot be copied byte-for-byte: it must be repacketized "
                "for HP2's PS2 VIF renderer. The two 'Keep full body' modes retain all decoded vertices, "
                "normals, UVs, colours and non-degenerate triangles instead of reducing the model."
            ),
            wraplength=900,
            justify="left",
        )
        note.grid(row=7, column=0, columnspan=3, sticky="ew", padx=8, pady=(4, 6))

        nav = ttk.Frame(page)
        nav.grid(row=8, column=0, columnspan=3, sticky="ew", padx=8, pady=12)
        ttk.Button(nav, text="Cancel", command=self.destroy).pack(side="left")
        ttk.Button(nav, text="Next: Analyze inputs", command=self._go_analysis).pack(side="right")
        self._sync_mode_controls()
        return page

    def _sync_mode_controls(self) -> None:
        exact_mode = self.geometry_mode_var.get() in {"exact_strips", "exact_triangles"}
        if exact_mode:
            self.output_mode_var.set("growing")
        if hasattr(self, "fast_mode_button"):
            self.fast_mode_button.configure(state="disabled" if exact_mode else "normal")

    def _file_row(self, parent, row: int, label: str, variable, command) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=6)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=8, pady=6)
        ttk.Button(parent, text="Browse...", command=command).grid(row=row, column=2, padx=8, pady=6)

    def _build_page_analysis(self):
        page = ttk.Frame(self.container)
        page.grid(row=0, column=0, sticky="nsew")
        page.rowconfigure(1, weight=1)
        page.columnconfigure(0, weight=1)
        choice = ttk.Frame(page)
        choice.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        choice.columnconfigure(1, weight=1)
        ttk.Label(choice, text="UG1 body mesh to compile").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.source_mesh_combo = ttk.Combobox(choice, textvariable=self.source_mesh_var, state="readonly")
        self.source_mesh_combo.grid(row=0, column=1, sticky="ew")
        ttk.Button(choice, text="Run analysis again", command=self._run_analysis).grid(row=0, column=2, padx=(8, 0))

        text_frame = ttk.Frame(page)
        text_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self.analysis_text = tk.Text(text_frame, wrap="word", font=("Consolas", 10), state="disabled")
        self.analysis_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.analysis_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.analysis_text.configure(yscrollcommand=scroll.set)

        nav = ttk.Frame(page)
        nav.grid(row=2, column=0, sticky="ew", padx=8, pady=10)
        ttk.Button(nav, text="Back", command=lambda: self._show_page(0)).pack(side="left")
        self.analysis_next = ttk.Button(nav, text="Next: Conversion", command=lambda: self._show_page(2), state="disabled")
        self.analysis_next.pack(side="right")
        return page

    def _build_page_convert(self):
        page = ttk.Frame(self.container)
        page.grid(row=0, column=0, sticky="nsew")
        page.rowconfigure(1, weight=1)
        page.columnconfigure(0, weight=1)
        ttk.Label(
            page,
            text=(
                "Nothing is written until Start Conversion is clicked. GEOMETRY.BIN and GEOMETRY.LZC "
                "are saved as one transaction and rolled back together if verification fails."
            ),
            wraplength=900,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))
        frame = ttk.Frame(page)
        frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.convert_text = tk.Text(frame, wrap="word", font=("Consolas", 10), state="disabled")
        self.convert_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.convert_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.convert_text.configure(yscrollcommand=scroll.set)
        self.progress = ttk.Progressbar(page, mode="determinate", maximum=100)
        self.progress.grid(row=2, column=0, sticky="ew", padx=8, pady=(6, 4))
        nav = ttk.Frame(page)
        nav.grid(row=3, column=0, sticky="ew", padx=8, pady=10)
        self.convert_back = ttk.Button(nav, text="Back", command=lambda: self._show_page(1))
        self.convert_back.pack(side="left")
        self.convert_start = ttk.Button(nav, text="Start Conversion and Build FAST TEST ISO", command=self._start_conversion)
        self.convert_start.pack(side="right")
        return page

    def _show_page(self, index: int) -> None:
        self.page_index = index
        for page in self.pages:
            page.grid_remove()
        self.pages[index].grid()
        labels = (
            "Page 1 of 3 — Select donor and UG1 files",
            "Page 2 of 3 — Analyze and choose source body",
            "Page 3 of 3 — Compile, verify, apply, and build test ISO",
        )
        self.step_var.set(labels[index])
        if index == 2:
            growing = self.output_mode_var.get() == "growing"
            if growing:
                self.convert_start.configure(text="Start Conversion and Build GROWING ZZDATA ISO")
                self._set_convert_text(
                    "Ready. The converter will generate the donor body LOD chain at the initial detail budgets, "
                    "validate every rebuilt HP2 model container, save a synchronized size-changing GEOMETRY pair, "
                    "and then launch the experimental ZDIR/ZZDATA rebuild.\n"
                )
            else:
                self.convert_start.configure(text="Start Conversion and Build FAST TEST ISO")
                self._set_convert_text(
                    "Ready. The converter will generate the donor body LOD chain, validate every rebuilt "
                    "HP2 model container, enforce the original compressed archive-slot size, and then save "
                    "the synchronized GEOMETRY pair.\n"
                )

    def _browse_geometry(self) -> None:
        name = filedialog.askopenfilename(
            parent=self,
            title="Select UG1 GEOMETRY.BIN",
            filetypes=[("UG1 geometry", "GEOMETRY.BIN"), ("BIN files", "*.BIN"), ("All files", "*.*")],
        )
        if name:
            self.geometry_var.set(name)
            folder = Path(name).parent
            textures = next((p for p in folder.iterdir() if p.is_file() and p.name.upper() == "TEXTURES.BIN"), None)
            config = next((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".u1car"), None)
            if textures and not self.textures_var.get():
                self.textures_var.set(str(textures))
            if config and not self.config_var.get():
                self.config_var.set(str(config))

    def _browse_textures(self) -> None:
        name = filedialog.askopenfilename(
            parent=self,
            title="Select UG1 TEXTURES.BIN",
            filetypes=[("UG1 textures", "TEXTURES.BIN"), ("BIN files", "*.BIN"), ("All files", "*.*")],
        )
        if name:
            self.textures_var.set(name)

    def _browse_config(self) -> None:
        name = filedialog.askopenfilename(
            parent=self,
            title="Select UG1 .u1car patch",
            filetypes=[("NFS-CfgEd UG1 car patch", "*.u1car"), ("All files", "*.*")],
        )
        if name:
            self.config_var.set(name)

    def _select_donor(self) -> None:
        asset = self.host.asset_by_label.get(self.donor_var.get())
        if asset is None:
            raise ValueError("Select an HP2 donor car from the current workspace.")
        if self.host.current_asset is not asset:
            self.host.car_var.set(asset.label)
            self.host._set_asset(asset)

    def _go_analysis(self) -> None:
        self._show_page(1)
        self.after_idle(self._run_analysis)

    @staticmethod
    def _find_body_lod_chain(models: Sequence[HP2Model], preferred_key: str) -> list[HP2Model]:
        excluded = ("TIRE", "WHEEL", "BRAKE", "MIRROR", "SCUFF", "PLATE", "WIPER")
        groups: dict[str, dict[str, HP2Model]] = {}
        for model in models:
            upper = model.name.upper()
            if any(token in upper for token in excluded):
                continue
            match = re.match(r"^(.+)_([ABCD])$", upper)
            if not match:
                continue
            groups.setdefault(match.group(1), {})[match.group(2)] = model
        if not groups:
            return []
        preferred = preferred_key.upper()
        stem, rows = max(
            groups.items(),
            key=lambda item: (
                1 if preferred in item[0] else 0,
                1 if "A" in item[1] else 0,
                sum(model.vertex_count for model in item[1].values()),
            ),
        )
        return [rows[level] for level in "ABCD" if level in rows]

    def _run_analysis(self) -> None:
        lines: list[str] = []
        self.analysis_ok = False
        self.analysis_next.configure(state="disabled")
        try:
            self._select_donor()
            geometry_path = Path(self.geometry_var.get().strip())
            textures_path = Path(self.textures_var.get().strip())
            config_text = self.config_var.get().strip()
            if not geometry_path.is_file():
                raise FileNotFoundError("Select an existing UG1 GEOMETRY.BIN.")
            if not textures_path.is_file():
                raise FileNotFoundError("Select an existing UG1 TEXTURES.BIN.")

            lines.append("[1/3] GEOMETRY.BIN")
            self.analysis_geometry = parse_ug1_geometry(geometry_path)
            ug = self.analysis_geometry
            lines.extend([
                "  SUCCESS: UG1 PC geometry decoded.",
                f"  Magic: 0x80134000",
                f"  Meshes: {ug.mesh_count:,}",
                f"  Declared vertices: {ug.total_vertices:,}",
                f"  Declared face records: {ug.total_faces:,}",
            ])
            self.body_candidates = [
                mesh.name for mesh in ug.meshes
                if "BODY_A" in mesh.name.upper() or mesh.name.upper().endswith("BASE_A")
            ]
            if not self.body_candidates:
                self.body_candidates = [mesh.name for mesh in ug.meshes if mesh.vertex_count and mesh.face_count]
            if not self.body_candidates:
                raise ValueError("No compilable mesh candidate was found in UG1 GEOMETRY.BIN.")
            recommended = next(
                (name for name in self.body_candidates if name.upper().endswith("BASE_A")),
                self.body_candidates[0],
            )
            self.source_mesh_combo["values"] = self.body_candidates
            if self.source_mesh_var.get() not in self.body_candidates:
                self.source_mesh_var.set(recommended)
            lines.append(f"  Body candidates: {', '.join(self.body_candidates)}")
            lines.append(f"  Selected source body: {self.source_mesh_var.get()}")

            lines.extend(["", "[2/3] TEXTURES.BIN"])
            self.analysis_textures = parse_ug1_textures(textures_path)
            tx = self.analysis_textures
            lines.extend([
                "  SUCCESS: UG1 PC TexturePack outer structure decoded.",
                f"  Magic: 0x{tx.magic:08X}",
                f"  Size: {tx.file_size:,} bytes",
                f"  Top-level chunks: {tx.chunk_count} ({', '.join(tx.chunk_ids)})",
                "  Conversion policy: validate source now; retain donor HP2 records for the first geometry boot test.",
            ])

            lines.extend(["", "[3/3] .u1car configuration"])
            self.analysis_config = None
            if config_text:
                config_path = Path(config_text)
                if not config_path.is_file():
                    raise FileNotFoundError("The selected .u1car path does not exist.")
                self.analysis_config = parse_u1car(config_path)
                cfg = self.analysis_config
                lines.extend([
                    "  PARTIAL SUCCESS: recognized NFS-CfgEd container.",
                    f"  Magic/version: {cfg.magic} v{cfg.format_version}",
                    f"  Producer: {cfg.producer or 'not declared'}",
                    f"  Encoded payload: {cfg.payload_size:,} bytes",
                    "  Understood values: container identity and producer metadata.",
                    "  Not yet decoded: wheel positions, performance, drivetrain, and installer edits.",
                ])
            else:
                lines.append("  OPTIONAL INPUT NOT PROVIDED: donor wheel fitment and performance will be retained.")

            if not self.host.library or not self.host.current_asset:
                raise RuntimeError("The selected HP2 donor could not be decoded.")
            self.donor_lods = self._find_body_lod_chain(self.host.library.models, self.host.current_asset.key)
            if not self.donor_lods or not self.donor_lods[0].name.upper().endswith("_A"):
                raise ValueError("No usable HP2 body A/B/C/D chain was found in the donor.")
            lines.extend(["", f"HP2 donor: {self.host.current_asset.key}", "Detected body LOD chain:"])
            for model in self.donor_lods:
                lines.append(
                    f"  {model.name}: {model.vertex_count:,} decoded packet vertices, "
                    f"{model.triangle_count:,} strip primitives, {len(model.packets):,} draw packets"
                )
            geometry_mode = self.geometry_mode_var.get()
            lines.extend(["", "Selected conversion strategy:"])
            if geometry_mode == "exact_strips":
                lines.extend([
                    "  Preserve source mesh: YES — no vertex-cluster simplification.",
                    f"  Replace: {self.donor_lods[0].name} only; donor B/C/D remain unchanged for isolation.",
                    "  HP2 packets: one uninterrupted strip per packet; no degenerate bridges/restart table.",
                    "  Normals: converted into the retail signed V4-8 stream at VU address 0x5C.",
                    "  Archive: Growing ZZDATA required.",
                ])
            elif geometry_mode == "exact_triangles":
                lines.extend([
                    "  Preserve source mesh: YES — no vertex-cluster simplification.",
                    f"  Replace: {self.donor_lods[0].name} only; donor B/C/D remain unchanged for isolation.",
                    "  HP2 packets: one visible source triangle per packet using a retail four-vertex strip shape.",
                    "  Warning: this is the largest and slowest diagnostic output.",
                    "  Archive: Growing ZZDATA required.",
                ])
            else:
                lines.extend([
                    "  Preserve source mesh: NO — generate reduced A/B/C/D bodies.",
                    "  HP2 packets: one uninterrupted strip per packet; no in-packet strip restarts.",
                    "  Archive: Fast exact-slot or Growing ZZDATA may be used.",
                ])
            lines.extend([
                "",
                "Analysis verdict: READY FOR EXPERIMENTAL CONVERSION.",
                "All non-body donor components and all donor gameplay data remain unchanged.",
                "The model must be PS2-repacketized; preserve mode means the decoded shape/triangles are retained, not a byte copy.",
            ])
            self.analysis_ok = True
            self.analysis_next.configure(state="normal")
            self.log(
                f"UG1 import analysis ready: {geometry_path.name}, {textures_path.name}, "
                f"source={self.source_mesh_var.get()}, donor={self.host.current_asset.key}"
            )
        except Exception as exc:
            lines.extend(["", f"ANALYSIS FAILED: {exc}"])
            self.log(f"UG1 import analysis failed: {exc}")
        self._set_analysis_text("\n".join(lines))

    def _set_analysis_text(self, value: str) -> None:
        self.analysis_text.configure(state="normal")
        self.analysis_text.delete("1.0", "end")
        self.analysis_text.insert("1.0", value)
        self.analysis_text.configure(state="disabled")

    def _set_convert_text(self, value: str) -> None:
        self.convert_text.configure(state="normal")
        self.convert_text.delete("1.0", "end")
        self.convert_text.insert("1.0", value)
        self.convert_text.see("end")
        self.convert_text.configure(state="disabled")

    def _append_convert(self, value: str, progress: Optional[int] = None) -> None:
        self.convert_text.configure(state="normal")
        self.convert_text.insert("end", value.rstrip() + "\n")
        self.convert_text.see("end")
        self.convert_text.configure(state="disabled")
        if progress is not None:
            self.progress["value"] = progress
        self.update_idletasks()
        self.log(value.rstrip())

    @staticmethod
    def _lod_budgets(lods: Sequence[HP2Model]) -> list[Tuple[str, int]]:
        caps = {"A": 2400, "B": 1200, "C": 750, "D": 600}
        floors = {"A": 1600, "B": 800, "C": 450, "D": 300}
        rows: list[Tuple[str, int]] = []
        for model in lods:
            level = model.name.rsplit("_", 1)[-1].upper()
            cap = caps.get(level, 800)
            floor = floors.get(level, 400)
            budget = max(floor, min(cap, int(round(model.triangle_count * 0.68))))
            rows.append((model.name, budget))
        return rows

    @staticmethod
    def _clean_geometry_baseline(asset, current_data: bytes, current_lzc: Optional[bytes]) -> tuple[bytes, Optional[bytes], str]:
        """Prefer the clean .bak pair so repeated conversions never compound edits."""
        bin_backup = (
            asset.geometry_bin.with_suffix(asset.geometry_bin.suffix + ".bak")
            if asset.geometry_bin is not None else None
        )
        lzc_backup = (
            asset.geometry_lzc.with_suffix(asset.geometry_lzc.suffix + ".bak")
            if asset.geometry_lzc is not None else None
        )
        clean_bin = bin_backup.read_bytes() if bin_backup is not None and bin_backup.is_file() else None
        clean_lzc = lzc_backup.read_bytes() if lzc_backup is not None and lzc_backup.is_file() else None

        if clean_lzc is not None:
            decoded = decompress_lzc_bytes(clean_lzc)
            if clean_bin is not None and decoded != clean_bin:
                raise RuntimeError(
                    "The clean GEOMETRY.BIN.bak does not match the decompressed "
                    "GEOMETRY.LZC.bak. Restore a synchronized donor pair before converting."
                )
            return decoded, clean_lzc, "clean .bak donor pair"
        if clean_bin is not None:
            return clean_bin, current_lzc, "clean GEOMETRY.BIN.bak with current LZC template"
        return current_data, current_lzc, "currently loaded donor pair"

    @staticmethod
    def _result_row(result: ConversionBuildResult) -> dict:
        return {
            "target_component": result.target_component_name,
            "source_mesh": result.source_mesh_name,
            "source_vertices": result.source_vertices,
            "source_triangles": result.source_triangles,
            "simplified_vertices": result.simplified_vertices,
            "simplified_triangles": result.simplified_triangles,
            "packet_vertices": result.packet_vertices,
            "packet_primitives": result.packet_primitives,
            "packet_count": result.packet_count,
            "clustering_resolution": result.clustering_resolution,
            "material_slot": result.material_slot,
            "donor_container_size": result.donor_container_size,
            "compiled_container_size": result.compiled_container_size,
            "packet_mode": result.packet_mode,
            "source_mesh_preserved": result.clustering_resolution == 0,
        }

    def _start_conversion(self) -> None:
        if not self.analysis_ok:
            messagebox.showerror("UG1 conversion", "Run a successful analysis first.", parent=self)
            return
        try:
            self._select_donor()
            if not self.host.current_asset or self.host.current_data is None or not self.host.library:
                raise RuntimeError("The selected HP2 donor is not loaded.")
            if not self.source_mesh_var.get():
                raise ValueError("Choose the UG1 body mesh to compile.")
            self.convert_start.configure(state="disabled")
            self.convert_back.configure(state="disabled")
            self.progress["value"] = 0
            self._set_convert_text("")

            asset = self.host.current_asset
            loaded_data = bytes(self.host.current_data)
            loaded_lzc = bytes(self.host.original_lzc) if self.host.original_lzc is not None else None
            original_data, original_lzc, baseline_source = self._clean_geometry_baseline(
                asset, loaded_data, loaded_lzc
            )
            geometry_path = Path(self.geometry_var.get())
            textures_path = Path(self.textures_var.get())
            source_mesh = self.source_mesh_var.get()
            original_library = parse_track_model_library(original_data, strict=True)
            lods = self._find_body_lod_chain(original_library.models, asset.key)
            if not lods or not lods[0].name.upper().endswith("_A"):
                raise RuntimeError("The clean donor baseline has no usable A/B/C/D body chain.")
            budgets = self._lod_budgets(lods)
            geometry_mode = self.geometry_mode_var.get()
            growing_mode = self.output_mode_var.get() == "growing"
            if geometry_mode in {"exact_strips", "exact_triangles"} and not growing_mode:
                raise RuntimeError("No-simplification conversion requires Growing ZZDATA output.")

            self._append_convert(f"[1/8] Donor resolved: {asset.key}", 5)
            self._append_convert(
                f"      Baseline: {baseline_source}; BIN slot={len(original_data):,} bytes; "
                f"LZC slot={len(original_lzc):,} bytes" if original_lzc is not None else
                f"      Baseline: {baseline_source}; BIN slot={len(original_data):,} bytes; no LZC template",
            )
            self._append_convert(f"[2/8] Decoding UG1 mesh: {source_mesh}", 15)

            if geometry_mode == "exact_strips":
                packet_mode = PACKET_MODE_SINGLE_STRIP
                expected = {lods[0].name.upper()}
                self._append_convert(
                    f"      Preserve mode: {lods[0].name} only; no source simplification; "
                    "one uninterrupted strip per packet."
                )
                rebuilt_data, results = build_exact_component_conversion(
                    ug1_geometry_path=geometry_path,
                    source_mesh_name=source_mesh,
                    hp2_geometry_data=original_data,
                    target_component_name=lods[0].name,
                    packet_mode=packet_mode,
                )
                budget_scale = 1.0
                fitted_budgets: Tuple[Tuple[str, int], ...] = tuple()
            elif geometry_mode == "exact_triangles":
                packet_mode = PACKET_MODE_TRIANGLE_SAFE
                expected = {lods[0].name.upper()}
                self._append_convert(
                    f"      Triangle-safe diagnostic: {lods[0].name} only; no source simplification; "
                    "one visible source triangle per packet."
                )
                rebuilt_data, results = build_exact_component_conversion(
                    ug1_geometry_path=geometry_path,
                    source_mesh_name=source_mesh,
                    hp2_geometry_data=original_data,
                    target_component_name=lods[0].name,
                    packet_mode=packet_mode,
                )
                budget_scale = 1.0
                fitted_budgets = tuple()
            else:
                packet_mode = PACKET_MODE_SINGLE_STRIP
                expected = {name.upper() for name, _budget in budgets}
                self._append_convert(
                    "      Reduced body targets: "
                    + ", ".join(f"{name}≤{budget} source triangles" for name, budget in budgets),
                    20,
                )
                if growing_mode:
                    rebuilt_data, results = build_experimental_lod_chain(
                        ug1_geometry_path=geometry_path,
                        source_mesh_name=source_mesh,
                        hp2_geometry_data=original_data,
                        target_budgets=budgets,
                        packet_mode=packet_mode,
                    )
                    budget_scale = 1.0
                    fitted_budgets = tuple(budgets)
                    self._append_convert(
                        f"      Growing reduced-LOD output: decoded BIN size {len(rebuilt_data):,} bytes "
                        f"({len(rebuilt_data) - len(original_data):+,} vs donor)."
                    )
                else:
                    rebuilt_data, results, budget_scale, fitted_budgets = build_experimental_lod_chain_fitting_bin_slot(
                        ug1_geometry_path=geometry_path,
                        source_mesh_name=source_mesh,
                        hp2_geometry_data=original_data,
                        target_budgets=budgets,
                        target_geometry_size=len(original_data),
                    )
                    self._append_convert(
                        f"      Auto-fit detail scale: {budget_scale:.2f}; exact decoded BIN size: "
                        f"{len(rebuilt_data):,} / {len(original_data):,} bytes"
                    )

            self._append_convert(
                f"      Rebuilt BIN size: {len(rebuilt_data):,} bytes "
                f"({len(rebuilt_data) - len(original_data):+,} vs donor)."
            )
            for result in results:
                preserve_text = "preserved" if result.clustering_resolution == 0 else "simplified"
                self._append_convert(
                    f"      {result.target_component_name}: {result.simplified_vertices:,} vertices, "
                    f"{result.simplified_triangles:,} triangles ({preserve_text}), "
                    f"{result.packet_count:,} VIF packets [{result.packet_mode}]",
                )
            self._append_convert("[3/8] Validating rebuilt HP2 model containers", 45)
            rebuilt_library = parse_track_model_library(rebuilt_data, strict=True)
            found = {model.name.upper() for model in rebuilt_library.models}
            if not expected.issubset(found):
                raise RuntimeError("One or more generated body components disappeared during full-file validation.")

            root = self.host.get_active_extracted_root()
            report_root = (root.parent if root else asset.folder) / "research" / "UG1_TO_HP2"
            preflight_root = report_root / "preflight_obj"
            preflight_root.mkdir(parents=True, exist_ok=True)
            preflight_objs: list[str] = []
            for result in results:
                generated_model = next(
                    (model for model in rebuilt_library.models if model.name.upper() == result.target_component_name.upper()),
                    None,
                )
                if generated_model is None:
                    continue
                obj_path, _mtl_path = write_model_obj(
                    generated_model,
                    preflight_root / f"{generated_model.name}_{result.packet_mode}.obj",
                    copy_textures=False,
                )
                preflight_objs.append(str(obj_path))
            self._append_convert(
                f"      Preflight OBJ export: {len(preflight_objs)} generated component(s) in {preflight_root}"
            )

            self._append_convert("[4/8] Compressing and verifying GEOMETRY.LZC", 55)
            if growing_mode:
                packed = (
                    build_lzc_bytes(rebuilt_data, template=original_lzc, preserve_template_size=False)
                    if original_lzc is not None
                    else build_lzc_bytes(rebuilt_data, preserve_template_size=False)
                )
                if decompress_lzc_bytes(packed) != rebuilt_data:
                    raise RuntimeError("Growing LZC test did not reproduce the rebuilt GEOMETRY bytes.")
                self._append_convert(
                    f"      Growing output accepted: BIN={len(rebuilt_data):,} bytes; "
                    f"LZC={len(packed):,} bytes. Both archive records will receive new sizes."
                )
            else:
                slot_status = "No original LZC slot; normal compressed output allowed."
                if original_lzc is not None:
                    packed = build_lzc_bytes(rebuilt_data, template=original_lzc, preserve_template_size=True)
                    if len(packed) != len(original_lzc):
                        raise RuntimeError(
                            f"Generated GEOMETRY.LZC needs {len(packed):,} bytes but the donor slot is "
                            f"{len(original_lzc):,} bytes. Lower-detail retry is required."
                        )
                    if decompress_lzc_bytes(packed) != rebuilt_data:
                        raise RuntimeError("Compressed-slot test did not reproduce the rebuilt GEOMETRY bytes.")
                    slot_status = f"Fits fixed donor slot exactly: {len(original_lzc):,} bytes."
                self._append_convert(f"      {slot_status}")
                if len(rebuilt_data) != len(original_data):
                    raise RuntimeError(
                        "Converted GEOMETRY.BIN did not retain the original archive-entry size."
                    )

            self._append_convert("[5/8] Texture stage", 62)
            self._append_convert(
                "      UG1 TEXTURES.BIN validated. Donor HP2 material hashes and shared texture records retained "
                "for this first geometry boot test."
            )
            self._append_convert("[6/8] Configuration / fitment stage", 68)
            self._append_convert(
                "      Donor GLOBALB wheel positions, performance, drivetrain, audio, and naming retained."
            )

            self._append_convert("[7/8] Saving synchronized GEOMETRY.BIN + GEOMETRY.LZC transaction", 75)
            save_result = save_geometry_pair(
                decoded_data=rebuilt_data,
                lzc_path=asset.geometry_lzc,
                bin_path=asset.geometry_bin,
                template_lzc=original_lzc,
                preserve_lzc_size=(original_lzc is not None and not growing_mode),
            )
            self.host.current_data = rebuilt_data
            self.host.original_data = bytes(rebuilt_data)
            self.host.original_lzc = save_result.lzc_path.read_bytes()
            self.host.library = parse_track_model_library(rebuilt_data, strict=False)
            self.host.modified_components.clear()
            self.host.populate_models()
            self.host._refresh_geometry_pair_status(log_result=True)

            report_root.mkdir(parents=True, exist_ok=True)
            report_path = report_root / f"{geometry_path.stem}_to_{asset.key}_experimental_conversion.json"
            report = {
                "schema": "nfs-hp2-mod-suite.ug1-experimental-conversion",
                "schema_version": 2,
                "state": "applied_and_verified_structurally",
                "source": {
                    "geometry": str(geometry_path),
                    "textures": str(textures_path),
                    "u1car": self.config_var.get().strip() or None,
                    "body_mesh": source_mesh,
                },
                "target": {
                    "donor_car": asset.key,
                    "geometry_lzc": str(save_result.lzc_path),
                    "geometry_bin": str(save_result.bin_path),
                },
                "component_results": [self._result_row(result) for result in results],
                "preflight_obj_exports": preflight_objs,
                "texture_analysis": asdict(self.analysis_textures) if self.analysis_textures else None,
                "configuration_analysis": asdict(self.analysis_config) if self.analysis_config else None,
                "policies": {
                    "donor_texture_records_retained": True,
                    "donor_auxiliary_components_retained": True,
                    "donor_globalb_fitment_and_performance_retained": True,
                    "transactional_geometry_pair_save": True,
                    "geometry_mode": geometry_mode,
                    "packet_mode": packet_mode,
                    "source_mesh_preserved_without_simplification": all(
                        result.clustering_resolution == 0 for result in results
                    ),
                    "donor_lower_lods_retained": geometry_mode in {"exact_strips", "exact_triangles"},
                    "in_packet_strip_restarts_used": False,
                    "normal_stream_emitted": True,
                    "output_mode": "growing_zzdata" if growing_mode else "fast_test_exact_slots",
                    "fixed_lzc_slot_preserved": original_lzc is not None and not growing_mode,
                    "fixed_bin_slot_preserved": not growing_mode,
                },
                "verification": {
                    "decoded_sha256": save_result.decoded_sha256,
                    "lzc_sha256": save_result.lzc_sha256,
                    "bin_sha256": save_result.bin_sha256,
                    "lzc_size": save_result.lzc_size,
                    "bin_size": save_result.bin_size,
                    "original_bin_slot_size": len(original_data),
                    "original_lzc_slot_size": len(original_lzc) if original_lzc is not None else None,
                    "lod_budget_scale": budget_scale,
                    "fitted_lod_budgets": [
                        {"component": name, "source_triangle_budget": budget}
                        for name, budget in fitted_budgets
                    ],
                    "structural_decoder_passed": True,
                    "source_triangle_set_roundtrip_passed": True,
                    "preflight_obj_exported": bool(preflight_objs),
                    "pcsx2_runtime_test_required": True,
                },
            }
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            self.host.last_ug1_report = report_path
            self.host.status_var.set(
                f"Experimental UG1 conversion applied to {asset.key}: "
                f"{', '.join(result.target_component_name for result in results)} rebuilt and verified. "
                f"{'GROWING ZZDATA ISO' if growing_mode else 'FAST TEST ISO'} generation started; "
                "PCSX2 runtime verification is still required."
            )
            self._append_convert(f"      Report: {report_path}", 88)
            self._append_convert(
                "[8/8] GEOMETRY pair verified. Starting "
                + ("GROWING ZZDATA ISO workflow." if growing_mode else "FAST TEST ISO workflow."),
                100,
            )
            self.log(
                f"UG1 conversion applied: source={source_mesh}; donor={asset.key}; "
                f"components={','.join(result.target_component_name for result in results)}; "
                f"geometry_mode={geometry_mode}; packet_mode={packet_mode}; report={report_path}"
            )

            next_build = "Experimental Growing ZZDATA ISO" if growing_mode else "Create ISO"
            messagebox.showinfo(
                "UG1 conversion applied",
                "The experimental body conversion was written and the GEOMETRY pair verified.\n\n"
                f"The wizard will close and start {next_build}. The first PCSX2 run is "
                "the required runtime test of the generated PS2 VIF packets. Source texture conversion is "
                "not enabled yet, so donor textures/material hashes remain in use.",
                parent=self,
            )
            self.destroy()
            callback = self.create_growing_iso if growing_mode else self.create_fast_iso
            if callback is not None:
                self.host.after(100, callback)
        except Exception as exc:
            self._append_convert(f"CONVERSION FAILED: {exc}")
            self.convert_start.configure(state="normal")
            self.convert_back.configure(state="normal")
            messagebox.showerror("UG1 conversion failed", str(exc), parent=self)
