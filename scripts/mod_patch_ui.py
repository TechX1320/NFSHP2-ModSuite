"""Tk dialogs for creating and importing portable .hp2patch packages."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from mod_patch import (
        PATCH_EXTENSION,
        ImportComponent,
        PatchInspection,
        WorkspaceModification,
        apply_patch_archive,
        create_patch_archive,
        discover_workspace_modifications,
        inspect_patch_archive,
    )
except ImportError:  # package-style import for tests/tools
    from .mod_patch import (
        PATCH_EXTENSION,
        ImportComponent,
        PatchInspection,
        WorkspaceModification,
        apply_patch_archive,
        create_patch_archive,
        discover_workspace_modifications,
        inspect_patch_archive,
    )


def _format_size(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024.0 or unit == "GB":
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{value} B"


class _SelectableTreeDialog(tk.Toplevel):
    def __init__(self, master, title: str):
        super().__init__(master)
        self.title(title)
        self.geometry("1180x760")
        self.minsize(960, 620)
        self.transient(master)
        self.selected_ids: Set[str] = set()
        self.group_members: Dict[str, Set[str]] = {}
        self.row_ids: Dict[str, str] = {}
        self.item_by_row: Dict[str, object] = {}

    def _register_group(self, component_id: str, group_id: Optional[str]) -> None:
        if group_id:
            self.group_members.setdefault(group_id, set()).add(component_id)

    def _toggle_component(self, component_id: str, enabled: Optional[bool] = None) -> None:
        current = component_id in self.selected_ids
        target = not current if enabled is None else bool(enabled)
        group_id = None
        item = self.item_by_row.get(component_id)
        if item is not None:
            group_id = getattr(item, "group_id", None)
        affected = self.group_members.get(group_id, {component_id}) if group_id else {component_id}
        for member_id in affected:
            member = self.item_by_row.get(member_id)
            if target and member is not None and not getattr(member, "applicable", True):
                continue
            if target:
                self.selected_ids.add(member_id)
            else:
                self.selected_ids.discard(member_id)
            self._refresh_checkbox(member_id)
        self._selection_changed()

    def _refresh_checkbox(self, component_id: str) -> None:
        row = self.row_ids.get(component_id)
        if not row:
            return
        item = self.item_by_row.get(component_id)
        prefix = "[x]" if component_id in self.selected_ids else "[ ]"
        path = getattr(item, "display_path", component_id)
        self.tree.item(row, text=f"{prefix} {path}")

    def _on_tree_click(self, event) -> None:
        row = self.tree.identify_row(event.y) if hasattr(event, "y") else ""
        if not row:
            selection = self.tree.selection()
            row = selection[0] if selection else ""
        if not row:
            return
        component_id = self.tree.set(row, "component_id")
        if not component_id:
            return
        self._toggle_component(component_id)

    def _on_checkbox_click(self, event) -> None:
        # Treeview has no native checkbox column. Treat the leading [x]/[ ]
        # marker as the checkbox while leaving normal row clicks available for
        # selection and details.
        if self.tree.identify_region(event.x, event.y) != "tree":
            return
        if event.x <= 34:
            self._on_tree_click(event)
            return "break"

    def _check_all(self) -> None:
        for component_id, item in self.item_by_row.items():
            if getattr(item, "applicable", True):
                self.selected_ids.add(component_id)
                self._refresh_checkbox(component_id)
        self._selection_changed()

    def _check_none(self) -> None:
        self.selected_ids.clear()
        for component_id in self.item_by_row:
            self._refresh_checkbox(component_id)
        self._selection_changed()

    def _selection_changed(self) -> None:
        pass


class CreatePatchDialog(_SelectableTreeDialog):
    def __init__(
        self,
        master,
        *,
        extracted_root: Path,
        workspace: Path,
        suite_version: str,
        log: Callable[[str], None],
        run_background: Callable[[str, Callable[[], None]], None],
        post_ui: Callable[[Callable[[], None]], None],
        default_author: str = "",
    ):
        super().__init__(master, "Create an NFS HP2 Patch")
        self.extracted_root = extracted_root
        self.workspace = workspace
        self.suite_version = suite_version
        self.log = log
        self.run_background = run_background
        self.post_ui = post_ui
        self.modifications: List[WorkspaceModification] = []

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        intro = ttk.LabelFrame(self, text="Patch details")
        intro.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
        intro.columnconfigure(1, weight=1)
        intro.columnconfigure(3, weight=1)
        self.title_var = tk.StringVar(value="My NFS HP2 Mod")
        self.version_var = tk.StringVar(value="1.0")
        self.author_var = tk.StringVar(value=default_author)
        ttk.Label(intro, text="Patch name:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(intro, textvariable=self.title_var).grid(row=0, column=1, sticky="ew", padx=6, pady=4)
        ttk.Label(intro, text="Version:").grid(row=0, column=2, sticky="w", padx=6, pady=4)
        ttk.Entry(intro, textvariable=self.version_var, width=14).grid(row=0, column=3, sticky="w", padx=6, pady=4)
        ttk.Label(intro, text="Author:").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(intro, textvariable=self.author_var).grid(row=1, column=1, sticky="ew", padx=6, pady=4)
        ttk.Label(intro, text="Description:").grid(row=2, column=0, sticky="nw", padx=6, pady=4)
        self.description = tk.Text(intro, height=4, wrap="word")
        self.description.grid(row=2, column=1, columnspan=3, sticky="ew", padx=6, pady=4)

        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        ttk.Button(controls, text="Check all", command=self._check_all).pack(side="left")
        ttk.Button(controls, text="Check none", command=self._check_none).pack(side="left", padx=(6, 0))
        ttk.Label(
            controls,
            text="Linked BUN/LZC files are selected together. Physical textures and geometry are stored as raw files.",
        ).pack(side="left", padx=14)
        self.count_var = tk.StringVar(value="Scanning workspace modifications...")
        ttk.Label(controls, textvariable=self.count_var).pack(side="right")

        frame = ttk.Frame(self)
        frame.grid(row=2, column=0, sticky="nsew", padx=10, pady=4)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        columns = ("component_id", "category", "changed", "payload", "size")
        self.tree = ttk.Treeview(frame, columns=columns, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Include / workspace file")
        self.tree.heading("category", text="Category")
        self.tree.heading("changed", text="Changed bytes")
        self.tree.heading("payload", text="Patch payload")
        self.tree.heading("size", text="Modified size")
        self.tree.column("#0", width=480, stretch=True)
        self.tree.column("component_id", width=0, stretch=False)
        self.tree.column("category", width=190)
        self.tree.column("changed", width=110, anchor="e")
        self.tree.column("payload", width=95, anchor="center")
        self.tree.column("size", width=110, anchor="e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        xbar.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.tree.bind("<Button-1>", self._on_checkbox_click, add="+")
        self.tree.bind("<Double-Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_click)

        footer = ttk.Frame(self)
        footer.grid(row=3, column=0, sticky="ew", padx=10, pady=(6, 10))
        self.create_button = ttk.Button(footer, text="Create selected patch...", command=self._create, state="disabled")
        self.create_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(0, 8))
        ttk.Label(
            footer,
            text="The patch contains modified workspace files only—never the ISO.",
        ).pack(side="left")

        self.run_background("Scan workspace for patch components", self._scan_task)

    def _scan_task(self) -> None:
        modifications = discover_workspace_modifications(self.extracted_root, self.workspace, self.log)
        self.post_ui(lambda modifications=modifications: self._populate(modifications))

    def _populate(self, modifications: List[WorkspaceModification]) -> None:
        if not self.winfo_exists():
            return
        self.modifications = modifications
        for row in self.tree.get_children(""):
            self.tree.delete(row)
        self.row_ids.clear()
        self.item_by_row.clear()
        self.group_members.clear()
        self.selected_ids.clear()
        for index, item in enumerate(modifications):
            row = f"component_{index}"
            self.row_ids[item.component_id] = row
            self.item_by_row[item.component_id] = item
            self._register_group(item.component_id, item.group_id)
            self.selected_ids.add(item.component_id)
            self.tree.insert(
                "",
                "end",
                iid=row,
                text=f"[x] {item.display_path}",
                values=(
                    item.component_id,
                    item.category,
                    f"{item.changed_bytes:,}",
                    "raw file" if item.suggested_payload == "raw" else "byte delta",
                    _format_size(item.modified_size),
                ),
            )
        if not modifications:
            self.tree.insert("", "end", text="No modified files with clean .bak baselines were found.")
        self._selection_changed()

    def _selection_changed(self) -> None:
        count = len(self.selected_ids)
        total = len(self.modifications)
        self.count_var.set(f"{count} selected / {total} discovered")
        self.create_button.configure(state="normal" if count else "disabled")

    def _create(self) -> None:
        title = self.title_var.get().strip()
        if not title:
            messagebox.showwarning("Patch name required", "Enter a name for the patch.", parent=self)
            return
        default_name = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in title).strip() or "NFSHP2_Mod"
        output = filedialog.asksaveasfilename(
            parent=self,
            title="Save NFS HP2 patch",
            initialdir=str(self.workspace / "patches"),
            initialfile=default_name + PATCH_EXTENSION,
            defaultextension=PATCH_EXTENSION,
            filetypes=[("NFS HP2 Mod Suite patch", "*.hp2patch"), ("All files", "*.*")],
        )
        if not output:
            return
        metadata = {
            "title": title,
            "patch_version": self.version_var.get().strip() or "1.0",
            "author": self.author_var.get().strip() or "Unknown",
            "description": self.description.get("1.0", "end").strip(),
        }
        selected = sorted(self.selected_ids)
        output_path = Path(output)

        def task() -> None:
            manifest = create_patch_archive(
                self.modifications,
                selected,
                output_path,
                metadata,
                self.suite_version,
                self.log,
            )
            self.post_ui(lambda manifest=manifest: self._created(manifest))

        self.run_background("Create NFS HP2 patch", task)

    def _created(self, manifest: dict) -> None:
        if not self.winfo_exists():
            return
        messagebox.showinfo(
            "Patch created",
            f"Created:\n{manifest['output_path']}\n\n"
            f"Components: {len(manifest['components'])}\n"
            f"Package size: {_format_size(int(manifest['archive_size']))}\n\n"
            "Share the .hp2patch file—not an ISO.",
            parent=self,
        )
        self.destroy()


class ImportPatchDialog(_SelectableTreeDialog):
    def __init__(
        self,
        master,
        *,
        patch_path: Path,
        extracted_root: Path,
        workspace: Path,
        log: Callable[[str], None],
        run_background: Callable[[str, Callable[[], None]], None],
        post_ui: Callable[[Callable[[], None]], None],
        refresh_workspace: Callable[[], None],
        create_fast_iso: Callable[[], None],
    ):
        super().__init__(master, "Import an NFS HP2 Patch")
        self.patch_path = patch_path
        self.extracted_root = extracted_root
        self.workspace = workspace
        self.log = log
        self.run_background = run_background
        self.post_ui = post_ui
        self.refresh_workspace = refresh_workspace
        self.create_fast_iso = create_fast_iso
        self.inspection: Optional[PatchInspection] = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        self.metadata_var = tk.StringVar(value=f"Loading {patch_path.name}...")
        metadata = ttk.LabelFrame(self, text="Patch information")
        metadata.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
        metadata.columnconfigure(0, weight=1)
        ttk.Label(metadata, textvariable=self.metadata_var, justify="left", wraplength=1120).grid(
            row=0, column=0, sticky="ew", padx=8, pady=6
        )

        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        ttk.Button(controls, text="Check all compatible", command=self._check_all).pack(side="left")
        ttk.Button(controls, text="Check none", command=self._check_none).pack(side="left", padx=(6, 0))
        self.count_var = tk.StringVar(value="Checking selected workspace...")
        ttk.Label(controls, textvariable=self.count_var).pack(side="right")

        pane = ttk.PanedWindow(self, orient="vertical")
        pane.grid(row=2, column=0, sticky="nsew", padx=10, pady=4)
        list_frame = ttk.Frame(pane)
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        columns = ("component_id", "status", "category", "payload", "changed")
        self.tree = ttk.Treeview(list_frame, columns=columns, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Import / target file")
        self.tree.heading("status", text="Workspace check")
        self.tree.heading("category", text="Category")
        self.tree.heading("payload", text="Payload")
        self.tree.heading("changed", text="Changed bytes")
        self.tree.column("#0", width=450, stretch=True)
        self.tree.column("component_id", width=0, stretch=False)
        self.tree.column("status", width=180)
        self.tree.column("category", width=180)
        self.tree.column("payload", width=90, anchor="center")
        self.tree.column("changed", width=110, anchor="e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=ybar.set)
        self.tree.bind("<Button-1>", self._on_checkbox_click, add="+")
        self.tree.bind("<Double-Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_click)
        self.tree.bind("<<TreeviewSelect>>", self._show_selected_detail)
        pane.add(list_frame, weight=4)

        detail_frame = ttk.LabelFrame(pane, text="Selected component details")
        detail_frame.rowconfigure(0, weight=1)
        detail_frame.columnconfigure(0, weight=1)
        self.detail = tk.Text(detail_frame, height=8, wrap="word", state="disabled")
        self.detail.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
        pane.add(detail_frame, weight=1)

        footer = ttk.Frame(self)
        footer.grid(row=3, column=0, sticky="ew", padx=10, pady=(6, 10))
        self.apply_button = ttk.Button(footer, text="Import selected components", command=self._apply, state="disabled")
        self.apply_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(0, 8))
        ttk.Label(
            footer,
            text="Import updates the extracted workspace. ISO creation remains a separate confirmed step.",
        ).pack(side="left")

        self.run_background("Inspect NFS HP2 patch", self._inspect_task)

    def _inspect_task(self) -> None:
        inspection = inspect_patch_archive(
            self.patch_path,
            self.extracted_root,
            self.workspace,
            self.log,
        )
        self.post_ui(lambda inspection=inspection: self._populate(inspection))

    def _populate(self, inspection: PatchInspection) -> None:
        if not self.winfo_exists():
            return
        self.inspection = inspection
        manifest = inspection.manifest
        description = str(manifest.get("description") or "").strip()
        warning_text = "\nWarnings: " + " | ".join(inspection.warnings) if inspection.warnings else ""
        self.metadata_var.set(
            f"{manifest.get('title')}  v{manifest.get('patch_version')}\n"
            f"Author: {manifest.get('author')}   |   Created with: {manifest.get('created_with')}\n"
            f"Patch ID: {manifest.get('patch_id')}\n"
            f"Target workspace: {self.workspace}\n"
            f"{description}{warning_text}"
        )
        for row in self.tree.get_children(""):
            self.tree.delete(row)
        self.row_ids.clear()
        self.item_by_row.clear()
        self.group_members.clear()
        self.selected_ids.clear()
        for index, item in enumerate(inspection.components):
            row = f"component_{index}"
            self.row_ids[item.component_id] = row
            self.item_by_row[item.component_id] = item
            self._register_group(item.component_id, item.group_id)
            if item.applicable and item.status not in {"already-applied", "already-applied-ranges"}:
                self.selected_ids.add(item.component_id)
            marker = "[x]" if item.component_id in self.selected_ids else "[ ]"
            status_label = item.status.replace("-", " ").title()
            self.tree.insert(
                "",
                "end",
                iid=row,
                text=f"{marker} {item.display_path}",
                values=(
                    item.component_id,
                    status_label,
                    item.category,
                    "raw file" if item.payload_type == "raw" else "byte delta",
                    f"{item.changed_bytes:,}",
                ),
            )
        self._selection_changed()
        if inspection.components:
            first = self.row_ids[inspection.components[0].component_id]
            self.tree.selection_set(first)
            self._show_selected_detail()

    def _selection_changed(self) -> None:
        total = len(self.inspection.components) if self.inspection else 0
        self.count_var.set(f"{len(self.selected_ids)} selected / {total} components")
        self.apply_button.configure(state="normal" if self.selected_ids else "disabled")

    def _show_selected_detail(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        component_id = self.tree.set(selection[0], "component_id")
        item = self.item_by_row.get(component_id)
        if item is None:
            return
        lines = [
            f"Target: {item.target_path}",
            f"Status: {item.status}",
            f"Reason: {item.status_detail}",
            f"Payload: {item.payload_type}",
            f"Clean baseline: {item.baseline_sha256}",
            f"Patched file:   {item.modified_sha256}",
            f"Size: {item.baseline_size:,} -> {item.modified_size:,} bytes",
            f"Changed bytes: {item.changed_bytes:,}",
        ]
        if item.requires_full_rebuild:
            lines.append("WARNING: This component changes size and requires a full ZZDATA rebuild.")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", "\n".join(lines))
        self.detail.configure(state="disabled")

    def _apply(self) -> None:
        if not self.inspection:
            return
        selected = sorted(self.selected_ids)
        if not messagebox.askyesno(
            "Import selected patch components?",
            f"Import {len(selected)} selected component(s) into:\n{self.workspace}\n\n"
            "The tool will create clean .bak baselines when needed and separate pre-import backups.",
            parent=self,
        ):
            return

        def task() -> None:
            result = apply_patch_archive(self.inspection, selected, self.workspace, self.log)
            self.post_ui(lambda result=result: self._applied(result))

        self.run_background("Import NFS HP2 patch", task)

    def _applied(self, result) -> None:
        if not self.winfo_exists():
            return
        self.refresh_workspace()
        if result.requires_full_rebuild:
            messagebox.showinfo(
                "Patch imported",
                f"Patch components were imported into the extracted workspace.\n\n"
                f"Applied: {len(result.applied)}\nMerged: {len(result.merged)}\n"
                f"Already present: {len(result.already_applied)}\n\n"
                "At least one file changed size, so use the full Pack ZZDATA / Create patched ISO workflow.\n\n"
                f"Stored patch copy:\n{result.stored_patch}\n\n"
                f"Import report:\n{result.report_text}",
                parent=self,
            )
            self.destroy()
            return

        build_now = messagebox.askyesno(
            "Patch imported",
            f"Patch components were imported into the extracted workspace.\n\n"
            f"Applied: {len(result.applied)}\nMerged: {len(result.merged)}\n"
            f"Already present: {len(result.already_applied)}\n\n"
            f"Pre-import backups:\n{result.backup_root}\n\n"
            f"Stored patch copy:\n{result.stored_patch}\n\n"
            "Create the ISO now?",
            parent=self,
        )
        self.destroy()
        if build_now:
            self.post_ui(self.create_fast_iso)
