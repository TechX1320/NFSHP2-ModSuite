#!/usr/bin/env python3
"""Tk editor for NFS Hot Pursuit 2 PS2 game texture libraries.

The editor opens standalone TexturePack BIN files and TexturePacks embedded in
FRONTB/GLOBALB/INGAMEB. Exact-size PNG replacement preserves each record slot;
embedded bundle saves also rebuild and verify the matching LZC/BUN pair.
Verified PS2 PSMT4 and PSMT8 swizzled records can be previewed, exported,
and imported while retaining their exact TexturePack slots.
"""

from __future__ import annotations

import base64
import hashlib
import re
import shutil
from pathlib import Path
from typing import Callable, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from hp2_tpk import (
    HP2TextureEntry,
    HP2TexturePack,
    encode_png_rgba,
    read_png_rgba,
    resize_nearest_rgba,
    write_png_rgba,
)
from texture_diagnostics import analyze_texture_usage, inspect_fast_test_texture_status
from game_texture_source import (
    TextureSourceDocument,
    open_original_texture_source,
    open_texture_source,
    save_texture_source,
)


def _path_is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _byte_difference_count(left: bytes, right: bytes) -> int:
    shared = sum(a != b for a, b in zip(left, right))
    return shared + abs(len(left) - len(right))


def _checkerboard_preview(rgba: bytes, width: int, height: int, cell: int = 8) -> bytes:
    """Composite alpha over a checkerboard so black shadows remain visible."""
    out = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            off = (y * width + x) * 4
            r, g, b, a = rgba[off:off + 4]
            background = 216 if ((x // cell) + (y // cell)) % 2 == 0 else 168
            inv = 255 - a
            out[off] = (r * a + background * inv + 127) // 255
            out[off + 1] = (g * a + background * inv + 127) // 255
            out[off + 2] = (b * a + background * inv + 127) // 255
            out[off + 3] = 255
    return bytes(out)


class HP2TextureEditorFrame(ttk.Frame):
    """Safe same-size editor for HP2 PS2 TexturePack containers."""

    def __init__(
        self,
        master,
        log: Callable[[str], None],
        on_saved: Optional[Callable[[Path], None]] = None,
        get_active_extracted_root: Optional[Callable[[], Optional[Path]]] = None,
    ):
        super().__init__(master)
        self.log = log
        self.on_saved = on_saved
        self.get_active_extracted_root = get_active_extracted_root

        self.file_path: Optional[Path] = None
        self.document: Optional[TextureSourceDocument] = None
        self.saved_document: Optional[TextureSourceDocument] = None
        self.restore_document: Optional[TextureSourceDocument] = None
        self.pack: Optional[HP2TexturePack] = None
        self.saved_pack: Optional[HP2TexturePack] = None
        self.restore_pack: Optional[HP2TexturePack] = None
        self.current_index: Optional[int] = None
        self.dirty_indices: set[int] = set()
        self._photo: Optional[tk.PhotoImage] = None
        self._preview_after: Optional[str] = None
        self._sashes_initialized = False
        self._usage_cache: dict[tuple[str, int, int], object] = {}

        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.populate_tree())
        self.palette_mode_var = tk.StringVar(value="new")
        self.state_var = tk.StringVar(value="Open a game texture source to begin.")
        self.count_var = tk.StringVar(value="0 textures")
        self.meta_var = tk.StringVar(value="Select a texture.")
        self.fast_test_var = tk.StringVar(value="Create ISO status: not checked")

        self._build_ui()

    # -------------------- UI --------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", padx=6, pady=(5, 2))
        header.columnconfigure(1, weight=1)

        ttk.Button(header, text="Open texture source", command=self.open_dialog).grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.path_label = ttk.Label(header, text="No texture source loaded", anchor="w")
        self.path_label.grid(row=0, column=1, sticky="ew")

        actions = ttk.Frame(header)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        ttk.Button(actions, text="Export selected PNG", command=self.export_selected_png).pack(side="left", padx=(0, 4))
        ttk.Button(actions, text="Import PNG (auto skin pair)", command=self.import_png_smart).pack(side="left", padx=4)
        ttk.Button(actions, text="Restore original", command=self.restore_selected).pack(side="left", padx=4)
        ttk.Separator(actions, orient="vertical").pack(side="left", fill="y", padx=7)
        ttk.Button(actions, text="Save / Replace Source", command=self.save_replace_source).pack(side="left", padx=4)
        ttk.Button(actions, text="Verify saved", command=self.verify_saved_changes).pack(side="left", padx=4)
        ttk.Label(header, textvariable=self.state_var, anchor="w").grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )
        fast_row = ttk.Frame(header)
        fast_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        fast_row.columnconfigure(0, weight=1)
        ttk.Label(fast_row, textvariable=self.fast_test_var, anchor="w").grid(row=0, column=0, sticky="ew")
        ttk.Button(fast_row, text="Check Create ISO readiness", command=lambda: self.refresh_fast_test_status(show_dialog=True)).grid(row=0, column=1, padx=(8, 0))

        self.panes = ttk.PanedWindow(self, orient="horizontal")
        self.panes.grid(row=1, column=0, sticky="nsew", padx=6, pady=(2, 6))

        left = ttk.LabelFrame(self.panes, text="Texture records", padding=5)
        center = ttk.LabelFrame(self.panes, text="Texture preview", padding=5)
        right = ttk.LabelFrame(self.panes, text="Import and format details", padding=5)
        self.panes.add(left, weight=4)
        self.panes.add(center, weight=5)
        self.panes.add(right, weight=3)
        self.after_idle(self._set_default_sashes)
        self.bind("<Map>", lambda _e: self.after_idle(self._set_default_sashes), add="+")

        # Record browser
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        filter_row = ttk.Frame(left)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="Filter").grid(row=0, column=0, sticky="w", padx=(0, 4))
        ttk.Entry(filter_row, textvariable=self.filter_var).grid(row=0, column=1, sticky="ew")
        ttk.Label(left, textvariable=self.count_var).grid(row=1, column=0, sticky="w", pady=(0, 3))

        tree_frame = ttk.Frame(left)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            tree_frame,
            columns=("idx", "name", "size", "format", "state"),
            show="headings",
            selectmode="browse",
        )
        headings = {
            "idx": "#",
            "name": "Texture name",
            "size": "Size",
            "format": "Format",
            "state": "Edit",
        }
        for key, text in headings.items():
            self.tree.heading(key, text=text)
        self.tree.column("idx", width=34, minwidth=30, stretch=False, anchor="e")
        self.tree.column("name", width=126, minwidth=96, stretch=True)
        self.tree.column("size", width=68, minwidth=62, stretch=False, anchor="center")
        self.tree.column("format", width=62, minwidth=56, stretch=False, anchor="center")
        self.tree.column("state", width=48, minwidth=44, stretch=False, anchor="center")
        self.tree.grid(row=0, column=0, sticky="nsew")
        sy = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        sx = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        # Preview area
        center.columnconfigure(0, weight=1)
        center.rowconfigure(1, weight=1)
        self.preview_title_var = tk.StringVar(value="No texture selected")
        ttk.Label(center, textvariable=self.preview_title_var, anchor="center").grid(
            row=0, column=0, sticky="ew", pady=(0, 4)
        )
        self.preview_canvas = tk.Canvas(
            center,
            background="#20242a",
            highlightthickness=1,
            highlightbackground="#777777",
        )
        self.preview_canvas.grid(row=1, column=0, sticky="nsew")
        self.preview_canvas.bind("<Configure>", self._queue_preview)
        self.preview_note_var = tk.StringVar(value="Supported textures are shown at nearest-neighbor scale.")
        ttk.Label(center, textvariable=self.preview_note_var, anchor="center", wraplength=350).grid(
            row=2, column=0, sticky="ew", pady=(5, 0)
        )

        # Details/import panel
        right.columnconfigure(0, weight=1)
        right.rowconfigure(4, weight=1)
        ttk.Label(right, text="PNG import palette (indexed textures)").grid(row=0, column=0, sticky="w")
        modes = ttk.Frame(right)
        modes.grid(row=1, column=0, sticky="ew", pady=(2, 7))
        ttk.Radiobutton(
            modes,
            text="Create a new palette",
            variable=self.palette_mode_var,
            value="new",
        ).pack(anchor="w")
        ttk.Radiobutton(
            modes,
            text="Preserve the current palette",
            variable=self.palette_mode_var,
            value="existing",
        ).pack(anchor="w")

        import_help = (
            "New palette usually gives the best result for custom graphics. Preserve current palette is useful for "
            "small recolors. Linear and verified PS2-swizzled 4-bit/8-bit records plus linear 32-bit records are "
            "supported; PNG width and height must match exactly."
        )
        ttk.Label(right, text=import_help, wraplength=255, justify="left").grid(
            row=2, column=0, sticky="ew", pady=(0, 8)
        )
        ttk.Separator(right, orient="horizontal").grid(row=3, column=0, sticky="ew", pady=(0, 6))

        meta_frame = ttk.Frame(right)
        meta_frame.grid(row=4, column=0, sticky="nsew")
        meta_frame.rowconfigure(0, weight=1)
        meta_frame.columnconfigure(0, weight=1)
        self.meta_text = tk.Text(meta_frame, wrap="word", height=16, font=("Consolas", 9))
        self.meta_text.grid(row=0, column=0, sticky="nsew")
        meta_scroll = ttk.Scrollbar(meta_frame, orient="vertical", command=self.meta_text.yview)
        meta_scroll.grid(row=0, column=1, sticky="ns")
        self.meta_text.configure(yscrollcommand=meta_scroll.set, state="disabled")

        limitation = (
            "Verified PS2 PSMT4 and PSMT8 textures are previewable/editable, including their GS palette ordering. "
            "Linear 4-bit, 8-bit, and 32-bit records remain supported. File and record-slot sizes never change."
        )
        ttk.Label(right, text=limitation, wraplength=255, justify="left").grid(
            row=5, column=0, sticky="ew", pady=(7, 0)
        )

    def _set_default_sashes(self) -> None:
        if self._sashes_initialized:
            return
        try:
            width = self.panes.winfo_width()
            if width < 700:
                # Hidden notebook tabs report a width of 1 during startup. Try
                # again after the Car textures tab is mapped instead of
                # locking in unusable pane widths.
                self.after(100, self._set_default_sashes)
                return
            self.panes.sashpos(0, int(width * 0.34))
            self.panes.sashpos(1, int(width * 0.72))
            self._sashes_initialized = True
        except Exception:
            pass

    # -------------------- source/load --------------------

    def _active_root(self) -> Optional[Path]:
        if not self.get_active_extracted_root:
            return None
        root = self.get_active_extracted_root()
        return Path(root) if root else None

    def _source_status(self, path: Path) -> str:
        root = self._active_root()
        if root is None:
            return "No active extracted workspace selected"
        if _path_is_within(path, root):
            return "ACTIVE WORKSPACE FILE - eligible for 4. Create ISO"
        return "EXTERNAL FILE - not included in the active workspace build"

    def refresh_fast_test_status(self, show_dialog: bool = False) -> None:
        if not self.file_path or not self.document:
            self.fast_test_var.set("Create ISO status: no texture source loaded")
            return
        if self.dirty_indices:
            self.fast_test_var.set("Create ISO status: save the in-memory texture changes first")
            if show_dialog:
                messagebox.showinfo(
                    "Create ISO texture status",
                    "The editor has unsaved texture changes. Save / Replace Source first, then use 4. Create ISO.",
                )
            return

        # Preserve the detailed archive-slot diagnostics for the shared car
        # TEXTURES.BIN. Other supported sources are still picked up by the
        # unified ISO builder through their clean .bak baseline.
        if self.file_path.name.upper() == "TEXTURES.BIN" and self.document.pack_offset == 0:
            root = self._active_root()
            if root is None:
                self.fast_test_var.set("Create ISO status: no active extracted workspace")
                return
            status = inspect_fast_test_texture_status(self.file_path, root)
            self.fast_test_var.set("Create ISO status: " + status.summary)
            if show_dialog:
                lines = [
                    status.summary,
                    "",
                    f"Workspace file: {self.file_path}",
                    f"Current SHA-256: {status.current_sha256 or 'unavailable'}",
                    f"Manifest SHA-256: {status.manifest_sha256 or 'not recorded'}",
                    f"ISO: {status.output_iso or 'not resolved'}",
                ]
                if status.details:
                    lines.extend(["", *status.details])
                messagebox.showinfo("Create ISO texture status", "\n".join(lines))
            return

        root = self._active_root()
        in_workspace = bool(root and _path_is_within(self.file_path, root))
        if not in_workspace:
            summary = "external file - save works, but it is not part of the active ISO workspace"
        else:
            changed = False
            paths = []
            if self.document.is_bundle_pair:
                paths = [self.document.bun_path, self.document.lzc_path]
            else:
                paths = [self.document.standalone_path or self.file_path]
            for path in paths:
                if path is None:
                    continue
                backup = path.with_suffix(path.suffix + ".bak")
                if backup.is_file() and backup.read_bytes() != path.read_bytes():
                    changed = True
            summary = (
                "saved texture modification detected - ready for 4. Create ISO"
                if changed
                else "source matches its original baseline - no texture change to build"
            )
        self.fast_test_var.set("Create ISO status: " + summary)
        if show_dialog:
            messagebox.showinfo(
                "Create ISO texture status",
                f"{summary}\n\nSource: {self.file_path}\nLayout: {self.document.source_description}",
            )

    def _usage_lines(self, entry: HP2TextureEntry) -> list[str]:
        if not self.pack or not self.document:
            return []
        if self.document.pack_name.upper() != "CARTEXTURES" and self.file_path and self.file_path.name.upper() != "TEXTURES.BIN":
            return [
                "",
                "Texture library:",
                f"  {self.document.source_description}",
                "  Use the name/filter to locate splash screens, logos, HUD art, menus, and other records.",
            ]
        root = self._active_root()
        key = (str(root.resolve()) if root else "", entry.index, entry.name_hash)
        usage = self._usage_cache.get(key)
        if usage is None:
            usage = analyze_texture_usage(self.pack, entry, root)
            self._usage_cache[key] = usage
        lines = ["", "Game/geometry usage research:"]
        lines.append(f"  Geometry: {usage.geometry_path or 'not found in active workspace'}")
        lines.append(f"  Exact texture hash refs: {usage.direct_reference_count}")
        if usage.direct_models:
            lines.append("  Exact hash models: " + ", ".join(usage.direct_models))
        if usage.base_texture_name and usage.base_texture_name.upper() != entry.name.upper():
            lines.append(f"  Base material texture: {usage.base_texture_name}")
            lines.append(f"  Base hash refs: {usage.base_reference_count}")
            if usage.base_models:
                lines.append("  Base hash models: " + ", ".join(usage.base_models))
        if usage.companion_name:
            lines.append(f"  Skin companion: {usage.companion_name}")
        for note in usage.interpretation:
            lines.append("  NOTE: " + note)
        for error in usage.errors:
            lines.append("  ERROR: " + error)
        return lines

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Open NFS HP2 PS2 texture source",
            filetypes=[
                ("HP2 texture and bundle files", "*.BIN *.BUN *.LZC"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        document = open_texture_source(path)
        pack_raw = document.pack_bytes()
        pack = HP2TexturePack.from_bytes(pack_raw, path=path)
        saved = HP2TexturePack.from_bytes(pack_raw, path=path)
        original_document = open_original_texture_source(document)
        restore = HP2TexturePack.from_bytes(original_document.pack_bytes(), path=path)

        self.file_path = path
        self.document = document
        self.saved_document = document
        self.restore_document = original_document
        self.pack = pack
        self.saved_pack = saved
        self.restore_pack = restore
        self.current_index = None
        self.dirty_indices.clear()
        self._usage_cache.clear()
        self.path_label.config(
            text=(
                f"{path} | {document.source_description} | {len(pack.entries)} textures | "
                f"{self._source_status(path)}"
            )
        )
        self.log(
            f"Loaded HP2 texture source {path.name}: {len(document.decoded_bytes):,} container bytes; "
            f"pack={pack.info_name}; pack_offset=0x{document.pack_offset:X}; "
            f"pack_size={document.pack_size:,}; records={len(pack.entries)}."
        )
        editable_4 = sum(1 for e in pack.entries if e.editable and e.compression_type == 4)
        editable_8 = sum(1 for e in pack.entries if e.editable and e.compression_type == 8)
        editable_32 = sum(1 for e in pack.entries if e.editable and e.compression_type == 32)
        swizzled = sum(1 for e in pack.entries if e.swizzled)
        swizzled_editable = sum(1 for e in pack.entries if e.swizzled and e.editable)
        self.log(
            f"Texture support summary: {editable_4} 4-bit, {editable_8} 8-bit, and {editable_32} linear 32-bit "
            f"records editable; {swizzled_editable}/{swizzled} PS2-swizzled records verified."
        )
        self.populate_tree()
        if pack.entries:
            self.select_index(0)
        self._update_state()
        self.refresh_fast_test_status()
        self.after_idle(self._set_default_sashes)

    def _format_short(self, entry: HP2TextureEntry) -> str:
        if entry.compression_type == 4:
            base = "4-bit"
        elif entry.compression_type == 8:
            base = "8-bit"
        elif entry.compression_type == 32:
            base = "RGBA"
        else:
            base = f"T{entry.compression_type}"
        return base + (" SWZ" if entry.swizzled else "")

    def populate_tree(self) -> None:
        selected = str(self.current_index) if self.current_index is not None else None
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        if not self.pack:
            self.count_var.set("0 textures")
            return
        q = self.filter_var.get().strip().upper()
        visible = 0
        for entry in self.pack.entries:
            state = "Mod" if entry.index in self.dirty_indices else ("Yes" if entry.editable else "RO")
            searchable = f"{entry.index} {entry.name} {entry.width} {entry.height} {entry.format_label} {state}".upper()
            if q and q not in searchable:
                continue
            self.tree.insert(
                "",
                "end",
                iid=str(entry.index),
                values=(
                    entry.index,
                    entry.name,
                    f"{entry.width}x{entry.height}",
                    self._format_short(entry),
                    state,
                ),
            )
            visible += 1
        self.count_var.set(f"{visible} of {len(self.pack.entries)} textures")
        if selected is not None and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.see(selected)

    def on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        try:
            self.load_entry(int(selection[0]))
        except (ValueError, IndexError):
            return

    def select_index(self, index: int) -> None:
        iid = str(index)
        if not self.tree.exists(iid):
            self.filter_var.set("")
        if self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        self.load_entry(index)

    def selected_entry(self) -> HP2TextureEntry:
        if not self.pack or self.current_index is None:
            raise RuntimeError("Select a texture first.")
        return self.pack.entry_by_index(self.current_index)

    def load_entry(self, index: int) -> None:
        if not self.pack or index < 0 or index >= len(self.pack.entries):
            return
        self.current_index = index
        entry = self.pack.entry_by_index(index)
        self.preview_title_var.set(f"#{entry.index}  {entry.name}  ({entry.width}x{entry.height})")
        linked = [e for e in self.pack.linked_entries(entry) if e.index != entry.index]
        lines = [
            f"Name: {entry.name}",
            f"Index: {entry.index}",
            f"Name hash: 0x{entry.name_hash:08X}",
            f"Dimensions: {entry.width} x {entry.height}",
            f"Format: {entry.format_label}",
            f"Pixel storage: {'PS2 GS swizzled' if entry.swizzled else 'linear'}",
            f"Editable now: {'yes' if entry.editable else 'no'}",
            "",
            f"Image offset: 0x{entry.image_offset:X}",
            f"Image bytes: {entry.image_size:,}",
            f"Base-level bytes: {entry.base_image_size:,}",
            f"Additional mip/tail bytes: {entry.mip_tail_size:,}",
            f"Palette offset: {'none' if entry.palette_offset < 0 else f'0x{entry.palette_offset:X}'}",
            f"Palette bytes: {entry.palette_size:,}",
            f"Shift width/height: {entry.shift_width} / {entry.shift_height}",
            f"Rendering order: {entry.rendering_order}",
            f"Alpha usage: {entry.alpha_usage_type}",
            f"Swizzle layout verified: {'yes' if entry.swizzle_supported else 'no'}",
        ]
        if entry.swizzled and entry.compression_type == 4:
            lines += ["", "Storage: PS2 GS PSMT4 page/block/column order"]
        elif entry.swizzled and entry.compression_type == 8:
            lines += ["", "Storage: PS2 GS PSMT8 pixel order + GS CSM1 256-color CLUT order"]
        elif entry.compression_type == 8:
            lines += ["", "Storage: linear pixel indices + GS CSM1 256-color CLUT order"]
        if entry.mip_tail_size:
            lines.append("Mip handling: detected levels are regenerated; unknown trailing bytes are preserved")
        if linked:
            lines += ["", "Shared image/palette storage:"]
            lines.extend(f"  #{other.index} {other.name}" for other in linked[:24])
            if len(linked) > 24:
                lines.append(f"  ...and {len(linked) - 24} more")
        else:
            lines += ["", "Shared image/palette storage: none detected"]
        if not entry.editable:
            if entry.swizzled and not entry.swizzle_supported:
                reason = "Read-only because this PS2 swizzle format or dimension is not yet verified."
            else:
                reason = f"Read-only because {entry.format_label} is not one of the verified formats."
            lines += ["", reason]
        lines.extend(self._usage_lines(entry))

        self.meta_text.configure(state="normal")
        self.meta_text.delete("1.0", "end")
        self.meta_text.insert("1.0", "\n".join(lines))
        self.meta_text.configure(state="disabled")
        self._render_preview()

    def _queue_preview(self, _event=None) -> None:
        if self._preview_after:
            try:
                self.after_cancel(self._preview_after)
            except Exception:
                pass
        self._preview_after = self.after(80, self._render_preview)

    def _draw_preview_message(self, message: str) -> None:
        self.preview_canvas.delete("all")
        width = max(200, self.preview_canvas.winfo_width())
        height = max(150, self.preview_canvas.winfo_height())
        self.preview_canvas.create_text(
            width // 2,
            height // 2,
            text=message,
            fill="white",
            width=max(180, width - 40),
            justify="center",
            font=("Arial", 10),
        )
        self._photo = None

    def _render_preview(self) -> None:
        self._preview_after = None
        if not self.pack or self.current_index is None:
            self._draw_preview_message("Open a game texture source and select a texture.")
            return
        entry = self.pack.entry_by_index(self.current_index)
        try:
            rgba = self.pack.decode_rgba(entry)
        except Exception as exc:
            self._draw_preview_message(str(exc))
            self.preview_note_var.set("This record is listed for research but is not previewable/editable yet.")
            return

        canvas_w = max(160, self.preview_canvas.winfo_width() - 18)
        canvas_h = max(120, self.preview_canvas.winfo_height() - 18)
        scale = min(canvas_w / entry.width, canvas_h / entry.height)
        # Do not enlarge tiny textures to absurd sizes; cap at 8x.
        scale = max(0.05, min(8.0, scale))
        target_w = max(1, int(entry.width * scale))
        target_h = max(1, int(entry.height * scale))
        shown = resize_nearest_rgba(rgba, entry.width, entry.height, target_w, target_h)
        shown = _checkerboard_preview(shown, target_w, target_h, cell=max(4, min(12, target_w // 16 or 4)))
        png = encode_png_rgba(target_w, target_h, shown)
        self._photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))
        self.preview_canvas.delete("all")
        width = self.preview_canvas.winfo_width()
        height = self.preview_canvas.winfo_height()
        self.preview_canvas.create_image(width // 2, height // 2, image=self._photo, anchor="center")
        status = "modified in memory" if entry.index in self.dirty_indices else "current source data"
        layout = "PS2-swizzled pixels" if entry.swizzled else "linear pixels"
        self.preview_note_var.set(
            f"Nearest-neighbor {layout} preview at {target_w}x{target_h}; checkerboard shows alpha; {status}."
        )

    # -------------------- export/import/edit --------------------

    def export_selected_png(self) -> None:
        if not self.pack:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        entry = self.selected_entry()
        try:
            rgba = self.pack.decode_rgba(entry)
        except Exception as exc:
            messagebox.showerror("Texture cannot be exported yet", str(exc))
            return
        out = filedialog.asksaveasfilename(
            title="Export HP2 texture as PNG",
            defaultextension=".png",
            initialfile=f"{entry.name}.png",
            filetypes=[("PNG image", "*.png"), ("All files", "*.*")],
        )
        if not out:
            return
        write_png_rgba(Path(out), entry.width, entry.height, rgba)
        self.log(f"Exported texture #{entry.index} {entry.name} to {out}")

    def import_png_smart(self) -> None:
        """Use the safe skin-pair workflow automatically for numbered wraps.

        The older UI exposed separate single-record and skin-pair buttons, which
        made it easy to update only SKIN2 and forget SKIN2B. Numbered car skins
        now always update their companion. Non-skin textures still use the
        existing single-record importer so wheels, badges, shadows, and other
        editable records remain supported.
        """
        if not self.pack:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        entry = self.selected_entry()
        if re.match(r"^[A-Z0-9_]+_SKIN[0-9]+B?$", entry.name, re.I):
            self.import_skin_pair_png()
        else:
            self.import_selected_png()

    def import_selected_png(self) -> None:
        if not self.pack:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        entry = self.selected_entry()
        if not entry.editable:
            reason = (
                "an unsupported PS2 swizzle layout"
                if entry.swizzled and not entry.swizzle_supported
                else entry.format_label
            )
            messagebox.showwarning(
                "Read-only texture",
                f"{entry.name} uses {reason} and is read-only in this release.\n\n"
                "Verified PSMT4/PSMT8 swizzled textures and supported linear records can be imported.",
            )
            return
        path = filedialog.askopenfilename(
            title=f"Import PNG into {entry.name} ({entry.width}x{entry.height})",
            filetypes=[("PNG image", "*.png"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            width, height, rgba = read_png_rgba(Path(path))
            linked = [e for e in self.pack.linked_entries(entry) if e.index != entry.index]
            if linked:
                names = "\n".join(f"  #{e.index} {e.name}" for e in linked[:12])
                if len(linked) > 12:
                    names += f"\n  ...and {len(linked) - 12} more"
                if not messagebox.askyesno(
                    "Shared texture storage",
                    f"{entry.name} shares its image or palette storage with other records:\n\n{names}\n\n"
                    "Importing will also affect those linked records. Continue?",
                ):
                    return
            before = self.pack.to_bytes()
            palette = self.pack.replace_from_rgba(
                entry,
                rgba,
                width,
                height,
                palette_mode=self.palette_mode_var.get(),
            )
            after = self.pack.to_bytes()
            changed_bytes = _byte_difference_count(before, after)
            self._recompute_dirty()
            self.populate_tree()
            self.select_index(entry.index)
            self.log(
                f"Imported PNG into texture #{entry.index} {entry.name}: {path}; "
                f"palette mode={self.palette_mode_var.get()}, colors={len(palette)}, "
                f"container bytes changed={changed_bytes:,}."
            )
            if changed_bytes == 0:
                messagebox.showwarning(
                    "Import produced no binary change",
                    "The PNG preview was processed, but it quantized to the exact bytes already stored in TEXTURES.BIN.\n\n"
                    "There is nothing new to save through 4. Create ISO. Try a more visibly different image or "
                    "switch the palette mode.",
                )
        except Exception as exc:
            messagebox.showerror("Import PNG failed", str(exc))

    def import_skin_pair_png(self) -> None:
        """Import one wrap PNG into a full-size skin and its *B companion.

        HP2 car skins normally appear as a 512x320 record plus a 128x80 B
        companion.  The companion is generated automatically with nearest-
        neighbour scaling so the two runtime levels cannot silently diverge.
        """
        if not self.pack:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        selected = self.selected_entry()
        match = re.match(r"^(?P<base>[A-Z0-9_]+_SKIN[0-9]+)(?P<small>B?)$", selected.name, re.I)
        if not match:
            messagebox.showwarning(
                "Not a car skin pair",
                "Select a numbered car skin such as VAUXHALL_SKIN2 or VAUXHALL_SKIN2B.",
            )
            return
        by_name = {entry.name.upper(): entry for entry in self.pack.entries}
        main_name = match.group("base").upper()
        main = by_name.get(main_name)
        companion = by_name.get(main_name + "B")
        if main is None or not main.editable:
            messagebox.showerror("Skin is not editable", f"{main_name} is missing or is not an editable linear 4-bit texture.")
            return
        if companion is not None and not companion.editable:
            messagebox.showerror("Companion is not editable", f"{companion.name} exists but is not editable in this build.")
            return

        path = filedialog.askopenfilename(
            title=f"Import wrap into {main.name}" + (f" + {companion.name}" if companion else ""),
            filetypes=[("PNG image", "*.png"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            width, height, rgba = read_png_rgba(Path(path))
            if (width, height) != (main.width, main.height):
                raise ValueError(
                    f"Wrap PNG must match the full-size skin exactly: {main.width}x{main.height}. "
                    f"Selected PNG is {width}x{height}."
                )
            before = self.pack.to_bytes()
            self.pack.replace_from_rgba(
                main, rgba, width, height, palette_mode=self.palette_mode_var.get()
            )
            changed_names = [main.name]
            if companion is not None:
                small_rgba = resize_nearest_rgba(rgba, width, height, companion.width, companion.height)
                self.pack.replace_from_rgba(
                    companion, small_rgba, companion.width, companion.height,
                    palette_mode=self.palette_mode_var.get(),
                )
                changed_names.append(companion.name)
            after = self.pack.to_bytes()
            changed_bytes = _byte_difference_count(before, after)
            self._recompute_dirty()
            self.populate_tree()
            self.select_index(main.index)
            self.fast_test_var.set("Create ISO status: OUT OF DATE - save and rebuild after this import")
            self.log(
                f"Imported wrap PNG into {' + '.join(changed_names)}: {path}; "
                f"container bytes changed={changed_bytes:,}."
            )
            if companion is None:
                messagebox.showwarning(
                    "No companion record found",
                    f"Updated {main.name}, but no {main.name}B record exists in this pack.",
                )
        except Exception as exc:
            messagebox.showerror("Import skin pair failed", str(exc))

    def restore_selected(self) -> None:
        if not self.pack or not self.restore_pack:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        entry = self.selected_entry()
        linked = [e for e in self.pack.linked_entries(entry) if e.index != entry.index]
        if linked:
            names = ", ".join(e.name for e in linked[:5])
            suffix = "..." if len(linked) > 5 else ""
            if not messagebox.askyesno(
                "Restore shared storage",
                f"Restoring {entry.name} also restores linked image/palette bytes used by: {names}{suffix}\n\nContinue?",
            ):
                return
        self.pack.restore_entry_bytes(entry, self.restore_pack)
        self._recompute_dirty()
        self.populate_tree()
        self.select_index(entry.index)
        self.log(f"Restored texture #{entry.index} {entry.name} from the original backup/opened source bytes.")

    def _recompute_dirty(self) -> None:
        self.dirty_indices.clear()
        if not self.pack or not self.saved_pack:
            self._update_state()
            return
        for entry in self.pack.entries:
            original = self.saved_pack.entry_by_index(entry.index)
            image_now = self.pack.data[self.pack.image_slice(entry)]
            image_old = self.saved_pack.data[self.saved_pack.image_slice(original)]
            palette_now = self.pack.data[self.pack.palette_slice(entry)]
            palette_old = self.saved_pack.data[self.saved_pack.palette_slice(original)]
            if image_now != image_old or palette_now != palette_old:
                self.dirty_indices.add(entry.index)
        self._update_state()

    def _update_state(self) -> None:
        if not self.pack:
            self.state_var.set("No texture pack loaded")
        elif self.dirty_indices:
            self.state_var.set(f"{len(self.dirty_indices)} modified texture record(s) - NOT SAVED")
            self.fast_test_var.set("Create ISO status: save the in-memory texture changes first")
        elif self.restore_pack:
            changed = _byte_difference_count(self.pack.to_bytes(), self.restore_pack.to_bytes())
            if changed:
                self.state_var.set(f"Saved modification - DIFFERENT FROM ORIGINAL by {changed:,} byte(s)")
            else:
                self.state_var.set("Stock/reverted - IDENTICAL TO ORIGINAL; no ISO update needed")
        else:
            self.state_var.set("No unsaved texture changes")

    # -------------------- save/verify --------------------

    def _confirm_external_save(self) -> bool:
        if not self.file_path:
            return False
        root = self._active_root()
        if root is None or _path_is_within(self.file_path, root):
            return True
        return messagebox.askyesno(
            "External texture source",
            "This texture source is outside the active ISO workspace. Saving it will not make Create ISO include it.\n\n"
            f"File:\n{self.file_path}\n\nActive extracted tree:\n{root}\n\nSave this external copy anyway?",
        )

    def save_replace_source(self) -> None:
        if not self.file_path or not self.pack or not self.document:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        if not self._confirm_external_save():
            return
        pack_raw = self.pack.to_bytes()
        if len(pack_raw) != self.document.pack_size:
            messagebox.showerror("Save refused", "TexturePack size changed; embedded record replacement must remain fixed-size.")
            return

        before_document = open_texture_source(self.file_path)
        before_pack = before_document.pack_bytes()
        try:
            saved_document = save_texture_source(self.document, pack_raw)
        except Exception as exc:
            messagebox.showerror("Texture save failed", str(exc))
            return

        saved_pack_raw = saved_document.pack_bytes()
        if saved_pack_raw != pack_raw:
            messagebox.showerror("Texture save failed", "Post-save TexturePack bytes do not match editor memory.")
            return

        original_document = open_original_texture_source(saved_document)
        changed_vs_original = _byte_difference_count(original_document.pack_bytes(), saved_pack_raw)
        changed_this_save = _byte_difference_count(before_pack, saved_pack_raw)
        current_hash = _sha256_bytes(saved_pack_raw)
        original_hash = _sha256_bytes(original_document.pack_bytes())

        self.document = saved_document
        self.saved_document = saved_document
        self.restore_document = original_document
        self.pack = HP2TexturePack.from_bytes(saved_pack_raw, path=self.file_path)
        self.saved_pack = HP2TexturePack.from_bytes(saved_pack_raw, path=self.file_path)
        self.restore_pack = HP2TexturePack.from_bytes(original_document.pack_bytes(), path=self.file_path)
        self.dirty_indices.clear()
        self.populate_tree()
        if self.current_index is not None:
            self.select_index(self.current_index)
        self._update_state()

        pair_note = ""
        if saved_document.is_bundle_pair:
            assert saved_document.bun_path and saved_document.lzc_path
            pair_note = (
                f"\nSynchronized pair: {saved_document.bun_path.name} ({saved_document.bun_path.stat().st_size:,} bytes) + "
                f"{saved_document.lzc_path.name} ({saved_document.lzc_path.stat().st_size:,} bytes)"
            )
            if self.on_saved:
                self.on_saved(saved_document.bun_path)
                self.on_saved(saved_document.lzc_path)
        else:
            if self.on_saved:
                self.on_saved(saved_document.standalone_path or self.file_path)
        self.refresh_fast_test_status()
        self.log(
            f"Texture save verification: source={saved_document.source_description}; "
            f"changed_this_save={changed_this_save:,}; changed_vs_original={changed_vs_original:,}; "
            f"pack_sha256={current_hash}; original_pack_sha256={original_hash}."
        )

        if changed_vs_original:
            messagebox.showinfo(
                "Texture modification saved",
                f"Texture source was written and verified.\n\n"
                f"Library: {saved_document.pack_name}\n"
                f"Different TexturePack bytes vs original: {changed_vs_original:,}\n"
                f"Bytes changed this save: {changed_this_save:,}\n"
                f"TexturePack size preserved: {len(saved_pack_raw):,} bytes{pair_note}\n\n"
                "The workspace is ready for 4. Create ISO.",
            )
        else:
            messagebox.showinfo(
                "No texture modification to build",
                "The saved texture library is byte-for-byte identical to its original baseline.\n\n"
                "This is normal after Restore original or when an imported PNG encodes to the same bytes.",
            )

    def verify_saved_changes(self) -> None:
        if not self.file_path or not self.pack or not self.document:
            messagebox.showwarning("No texture pack", "Open a game texture source first.")
            return
        try:
            disk_document = open_texture_source(self.file_path)
            disk_pack = disk_document.pack_bytes()
            expected = self.pack.to_bytes()
            matches_memory = disk_pack == expected
            original_document = open_original_texture_source(disk_document)
            original_pack = original_document.pack_bytes()
            changed_bytes = _byte_difference_count(original_pack, disk_pack)
            modified = changed_bytes > 0

            pair_status = "not a compressed bundle pair"
            if disk_document.is_bundle_pair:
                assert disk_document.bun_path and disk_document.lzc_path
                pair_status = (
                    "PASS - BUN is byte-identical to decompressed LZC"
                    if disk_document.bun_path.read_bytes() == disk_document.decoded_bytes
                    else "FAIL"
                )

            readiness = (
                "READY - saved modification will be detected by 4. Create ISO"
                if modified and matches_memory
                else "NO TEXTURE CHANGE TO BUILD"
                if not modified and matches_memory
                else "NOT READY - saved source does not match editor memory"
            )
            messagebox.showinfo(
                "Game texture verification",
                f"Source: {self.file_path}\n"
                f"Layout: {disk_document.source_description}\n\n"
                f"Matches editor memory: {'PASS' if matches_memory else 'FAIL'}\n"
                f"Different from original: {'YES' if modified else 'NO'}\n"
                f"TexturePack byte differences: {changed_bytes:,}\n"
                f"Bundle synchronization: {pair_status}\n"
                f"Build status: {readiness}\n\n"
                f"Current TexturePack SHA-256: {_sha256_bytes(disk_pack)}\n"
                f"Original TexturePack SHA-256: {_sha256_bytes(original_pack)}\n"
                f"Editor TexturePack SHA-256: {_sha256_bytes(expected)}",
            )
            self.log(
                f"Game texture verify: memory_match={'PASS' if matches_memory else 'FAIL'}; "
                f"modified={'YES' if modified else 'NO'}; changed_bytes={changed_bytes:,}; "
                f"source={self.file_path}."
            )
            self.document = disk_document
            self.saved_document = disk_document
            self._update_state()
            self.refresh_fast_test_status()
        except Exception as exc:
            messagebox.showerror("Texture verification failed", str(exc))

