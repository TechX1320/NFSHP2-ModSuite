#!/usr/bin/env python3
"""General browser/editor for HP2 PS2 FE_*.BIN localization files."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable, Dict, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from frontend_language import (
    FrontendLanguageData,
    apply_frontend_language_edit,
    parse_frontend_language_file,
    restore_frontend_language_backup,
    validate_replacements,
)


class FrontendLanguageEditorFrame(ttk.Frame):
    """Browse every localization ID and stage verified fixed-slot edits."""

    def __init__(
        self,
        master,
        log: Callable[[str], None],
        on_saved: Optional[Callable[[Path], None]] = None,
        get_active_extracted_root: Optional[Callable[[], Optional[Path]]] = None,
    ) -> None:
        super().__init__(master)
        self.log = log
        self.on_saved = on_saved
        self.get_active_extracted_root = get_active_extracted_root
        self.path: Optional[Path] = None
        self.data: Optional[FrontendLanguageData] = None
        self.staged: Dict[int, str] = {}
        self.current_id: Optional[int] = None

        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.populate_tree())
        self.status_var = tk.StringVar(value="Open FE_ENGLISH.BIN or another FE_*.BIN language file.")
        self.count_var = tk.StringVar(value="0 strings")
        self.selected_var = tk.StringVar(value="No string selected")
        self.byte_var = tk.StringVar(value="")
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", padx=7, pady=(6, 3))
        header.columnconfigure(1, weight=1)
        ttk.Button(header, text="Open language BIN", command=self.open_dialog).grid(row=0, column=0, padx=(0, 6))
        self.path_label = ttk.Label(header, text="No language file loaded", anchor="w")
        self.path_label.grid(row=0, column=1, sticky="ew")
        actions = ttk.Frame(header)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        ttk.Button(actions, text="Save staged changes", command=self.save_staged).pack(side="left", padx=(0, 4))
        ttk.Button(actions, text="Restore original backup", command=self.restore_backup).pack(side="left", padx=4)
        ttk.Button(actions, text="Export strings CSV", command=self.export_csv).pack(side="left", padx=4)
        ttk.Label(header, textvariable=self.status_var, anchor="w").grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.grid(row=1, column=0, sticky="nsew", padx=7, pady=(2, 7))
        left = ttk.LabelFrame(panes, text="Localization strings", padding=6)
        right = ttk.LabelFrame(panes, text="Selected string", padding=8)
        panes.add(left, weight=3)
        panes.add(right, weight=2)

        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        filter_row = ttk.Frame(left)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="Filter").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(filter_row, textvariable=self.filter_var).grid(row=0, column=1, sticky="ew")
        ttk.Label(left, textvariable=self.count_var).grid(row=1, column=0, sticky="w", pady=(0, 3))

        tree_frame = ttk.Frame(left)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            tree_frame,
            columns=("id", "text", "bytes", "state"),
            show="headings",
            selectmode="browse",
        )
        for key, title, width, stretch in (
            ("id", "String ID", 92, False),
            ("text", "Text", 440, True),
            ("bytes", "Bytes", 82, False),
            ("state", "State", 72, False),
        ):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=stretch, anchor="w" if key == "text" else "center")
        self.tree.grid(row=0, column=0, sticky="nsew")
        sy = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        sx = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        ttk.Label(right, textvariable=self.selected_var, font=("Arial", 10, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(right, textvariable=self.byte_var, foreground="#555", wraplength=430, justify="left").grid(
            row=1, column=0, sticky="ew", pady=(3, 8)
        )
        ttk.Label(
            right,
            text=(
                "This first general editor uses the proven fixed-slot method: replacement text must fit the existing "
                "CP1252 byte slot. IDs, offsets, and the file size remain unchanged."
            ),
            foreground="#555",
            wraplength=430,
            justify="left",
        ).grid(row=2, column=0, sticky="ew", pady=(0, 6))
        edit_frame = ttk.Frame(right)
        edit_frame.grid(row=3, column=0, sticky="nsew")
        edit_frame.columnconfigure(0, weight=1)
        edit_frame.rowconfigure(0, weight=1)
        self.edit_text = tk.Text(edit_frame, wrap="word", height=10)
        self.edit_text.grid(row=0, column=0, sticky="nsew")
        edit_scroll = ttk.Scrollbar(edit_frame, orient="vertical", command=self.edit_text.yview)
        edit_scroll.grid(row=0, column=1, sticky="ns")
        self.edit_text.configure(yscrollcommand=edit_scroll.set)
        button_row = ttk.Frame(right)
        button_row.grid(row=4, column=0, sticky="ew", pady=(7, 0))
        ttk.Button(button_row, text="Stage selected text", command=self.stage_selected).pack(side="left")
        ttk.Button(button_row, text="Undo staged text", command=self.unstage_selected).pack(side="left", padx=5)
        ttk.Button(button_row, text="Copy string ID", command=self.copy_id).pack(side="right")

    def open_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Open HP2 frontend language file",
            filetypes=[("Frontend language BIN", "FE_*.BIN *.BIN"), ("All files", "*.*")],
        )
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        data = parse_frontend_language_file(path)
        self.path = Path(path)
        self.data = data
        self.staged.clear()
        self.current_id = None
        self.path_label.configure(text=f"{path} | {data.count:,} strings | CP1252 fixed-slot editor")
        self.status_var.set("Language file parsed successfully. Select any row to inspect or edit it.")
        self.log(
            f"Loaded frontend language file {path}: entries={data.count:,}; size={data.raw_size:,}; "
            f"pool_offset=0x{data.string_pool_offset:X}; sha256={data.sha256}."
        )
        self.populate_tree()
        children = self.tree.get_children("")
        if children:
            self.tree.selection_set(children[0])
            self.tree.focus(children[0])
            self.tree.see(children[0])
            self.on_select()

    def populate_tree(self) -> None:
        selected = str(self.current_id) if self.current_id is not None else ""
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        if not self.data:
            self.count_var.set("0 strings")
            return
        query = self.filter_var.get().strip().lower()
        visible = 0
        for entry in sorted(self.data.entries.values(), key=lambda item: item.index):
            shown_text = self.staged.get(entry.string_id, entry.text)
            state = "Staged" if entry.string_id in self.staged else "Saved"
            searchable = f"{entry.string_id} {shown_text} {entry.text} {state}".lower()
            if query and query not in searchable:
                continue
            encoded_len = len(shown_text.encode("cp1252", "replace"))
            self.tree.insert(
                "",
                "end",
                iid=str(entry.string_id),
                values=(entry.string_id, shown_text.replace("\n", " "), f"{encoded_len}/{entry.max_encoded_bytes}", state),
            )
            visible += 1
        self.count_var.set(f"{visible:,} of {self.data.count:,} strings; {len(self.staged)} staged")
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.see(selected)

    def on_select(self, _event=None) -> None:
        if not self.data:
            return
        selection = self.tree.selection()
        if not selection:
            return
        string_id = int(selection[0])
        entry = self.data.entry(string_id)
        self.current_id = string_id
        text = self.staged.get(string_id, entry.text)
        self.selected_var.set(f"Localization ID {string_id}")
        self.byte_var.set(
            f"Current encoded length: {len(text.encode('cp1252', 'replace'))} byte(s) | "
            f"Maximum: {entry.max_encoded_bytes} | Absolute offset: 0x{entry.absolute_offset:X} | "
            f"Slot size including NUL: {entry.slot_size}"
        )
        self.edit_text.delete("1.0", "end")
        self.edit_text.insert("1.0", text)

    def stage_selected(self) -> None:
        if not self.data or self.current_id is None:
            messagebox.showwarning("No string selected", "Select a localization string first.")
            return
        text = self.edit_text.get("1.0", "end-1c")
        entry = self.data.entry(self.current_id)
        try:
            validate_replacements(self.data, {self.current_id: text})
        except Exception as exc:
            messagebox.showerror("Text does not fit", str(exc))
            return
        if text == entry.text:
            self.staged.pop(self.current_id, None)
        else:
            self.staged[self.current_id] = text
        self.status_var.set(f"{len(self.staged)} string change(s) staged; nothing is written until Save staged changes.")
        self.populate_tree()
        if self.tree.exists(str(self.current_id)):
            self.tree.selection_set(str(self.current_id))
        self.on_select()

    def unstage_selected(self) -> None:
        if self.current_id is None:
            return
        self.staged.pop(self.current_id, None)
        self.populate_tree()
        if self.tree.exists(str(self.current_id)):
            self.tree.selection_set(str(self.current_id))
        self.on_select()
        self.status_var.set(f"{len(self.staged)} string change(s) staged.")

    def save_staged(self) -> None:
        if not self.path or not self.data:
            messagebox.showwarning("No language file", "Open a frontend language BIN first.")
            return
        if not self.staged:
            messagebox.showinfo("Nothing staged", "No localization text changes are staged.")
            return
        if not messagebox.askyesno(
            "Save language changes",
            f"Write {len(self.staged)} verified fixed-slot localization change(s)?\n\n"
            "A clean .bak file will be retained and the saved BIN will be reparsed for verification.",
        ):
            return
        try:
            result = apply_frontend_language_edit(
                self.path,
                self.staged,
                expected_sha256=self.data.sha256,
                note="General localization string editor",
            )
            self.log(
                f"Saved {len(result.changes)} localization string change(s): {self.path}; "
                f"old_sha256={result.old_sha256}; new_sha256={result.new_sha256}."
            )
            self.open_path(self.path)
            if self.on_saved:
                self.on_saved(self.path)
            messagebox.showinfo(
                "Language strings saved",
                f"Saved and verified {len(result.changes)} string change(s).\n\n"
                f"Backup: {result.backup_path}\nManifest: {result.manifest_path}\n\n"
                "Use 4. Create ISO to build the modified language file.",
            )
        except Exception as exc:
            messagebox.showerror("Language save failed", str(exc))

    def restore_backup(self) -> None:
        if not self.path:
            messagebox.showwarning("No language file", "Open a frontend language BIN first.")
            return
        if not messagebox.askyesno("Restore language backup", "Restore the original .bak language file?"):
            return
        try:
            backup = restore_frontend_language_backup(self.path)
            self.open_path(self.path)
            if self.on_saved:
                self.on_saved(self.path)
            self.log(f"Restored frontend language file from {backup}.")
        except Exception as exc:
            messagebox.showerror("Language restore failed", str(exc))

    def export_csv(self) -> None:
        if not self.data or not self.path:
            messagebox.showwarning("No language file", "Open a frontend language BIN first.")
            return
        out = filedialog.asksaveasfilename(
            title="Export localization strings CSV",
            defaultextension=".csv",
            initialfile=self.path.stem + "_strings.csv",
            filetypes=[("CSV file", "*.csv"), ("All files", "*.*")],
        )
        if not out:
            return
        with Path(out).open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["index", "string_id", "text", "encoded_bytes", "max_encoded_bytes", "absolute_offset"])
            for entry in sorted(self.data.entries.values(), key=lambda item: item.index):
                text = self.staged.get(entry.string_id, entry.text)
                writer.writerow([
                    entry.index,
                    entry.string_id,
                    text,
                    len(text.encode("cp1252", "replace")),
                    entry.max_encoded_bytes,
                    f"0x{entry.absolute_offset:X}",
                ])
        self.log(f"Exported {self.data.count:,} frontend language strings to {out}")

    def copy_id(self) -> None:
        if self.current_id is None:
            return
        self.clipboard_clear()
        self.clipboard_append(str(self.current_id))
