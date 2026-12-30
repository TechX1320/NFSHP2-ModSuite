"""Read-only ISO browser. Selecting a different image never switches the user's project."""
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from app_paths import WORKSPACE_DIR
from direct_iso import ISOIndex
from iso_export import catalog, export_files, roster_selection, roster_summary


class ExportDialog(tk.Toplevel):
    def __init__(self, owner, path, names=()):
        image = ISOIndex(path, names)
        image.resolve_car_paths()
        items = catalog(image)
        super().__init__(owner)
        self.names = names
        self.busy = False
        self.title("Export files from ISO")
        self.transient(owner)
        self.geometry("920x620")
        self.minsize(740, 510)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        header = ttk.Frame(self, padding=(14, 12, 14, 4))
        header.grid(row=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        self.source = ttk.Label(header, width=55, wraplength=670)
        self.source.grid(row=0, column=0, sticky="w")
        self.browse = ttk.Button(header, text="Choose another ISO…", command=self.choose)
        self.browse.grid(row=0, column=1)
        ttk.Label(self, text="Reads the selected image directly. Workspace edits appear only after Save ISO. "
                  "Choosing another ISO here keeps your current project open.").grid(
                      row=1, sticky="w", padx=14, pady=4)
        controls = ttk.Frame(self, padding=(14, 6))
        controls.grid(row=2, sticky="ew")
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text="Search").grid(row=0, column=0)
        self.query = tk.StringVar(self)
        self.search = ttk.Entry(controls, textvariable=self.query)
        self.search.grid(row=0, column=1, sticky="ew", padx=8)
        self.roster = ttk.Button(controls, text="Select roster files", command=self.select_roster)
        self.roster.grid(row=0, column=2)
        rows = ttk.Frame(self, padding=(14, 0))
        rows.grid(row=3, sticky="nsew")
        rows.rowconfigure(0, weight=1)
        rows.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(rows, columns=("path", "size"), show="headings", selectmode="extended")
        self.tree.heading("path", text="Path inside image")
        self.tree.heading("size", text="Size in bytes")
        self.tree.column("path", width=510)
        self.tree.column("size", width=130, stretch=False, anchor="e")
        scroll = ttk.Scrollbar(rows, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.notes = tk.StringVar(self)
        self.status = tk.StringVar(self)
        ttk.Label(self, textvariable=self.notes, wraplength=690, justify="left").grid(
            row=4, sticky="w", padx=14, pady=(8, 0))
        ttk.Label(self, textvariable=self.status).grid(row=5, sticky="w", padx=14, pady=6)
        actions = ttk.Frame(self, padding=(14, 0, 14, 12))
        actions.grid(row=6, sticky="ew")
        self.buttons = {}
        for mode, label in (("file", "Save file…"), ("folder", "Export to folder…"), ("zip", "Export ZIP…")):
            button = ttk.Button(actions, text=label, command=lambda kind=mode: self.save(kind))
            button.pack(side="left", padx=(0, 8))
            self.buttons[mode] = button
        ttk.Button(actions, text="Close", command=self.close).pack(side="right")
        self.tree.bind("<<TreeviewSelect>>", self.update_status)
        self.tree.bind("<Double-1>", lambda event: self.save("file"))
        self.query.trace_add("write", lambda *_: self.refresh())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.load(image, items)
        self.grab_set()
        self.search.focus_set()

    def close(self):
        if not self.busy:
            self.destroy()

    def choose(self):
        name = filedialog.askopenfilename(parent=self, title="Choose ISO for export only",
                                          filetypes=[("ISO", "*.iso")])
        if not name:
            return
        try:
            image = ISOIndex(Path(name), self.names)
            image.resolve_car_paths()
            self.load(image, catalog(image))
        except Exception as exc:
            messagebox.showerror("Could not open ISO", str(exc), parent=self)

    def load(self, image, entries):
        self.image, self.entries = image, entries
        self.source.configure(text=str(image.source))
        self.query.set("")

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        term = self.query.get().strip().upper().replace("\\", "/")
        for path, entry in self.entries.items():
            if term in path.upper():
                self.tree.insert("", "end", iid=path, values=(path, f"{entry.size:,}"))
        self.notes.set("Use Ctrl or Shift to select multiple files. Only selected files are exported. "
                       "Unresolved names are shown by hash and sector.")
        self.update_status()

    def update_status(self, event=None):
        if self.busy:
            return
        keys = self.tree.selection()
        size = sum(self.entries[key].size for key in keys)
        self.status.set(f"{len(keys)} selected   •   {size:,} bytes")
        for mode, button in self.buttons.items():
            button.configure(state="normal" if keys and (mode != "file" or len(keys) == 1) else "disabled")

    def select_roster(self):
        self.query.set("")
        keys = roster_selection(self.entries)
        if keys:
            self.tree.selection_set(keys)
            self.tree.see(keys[0])
        self.update_status()
        try:
            summary = roster_summary(self.image)
        except Exception as exc:
            summary = f"Roster check unavailable. {exc}"
        files = ", ".join(self.entries[key].filename for key in keys) or "No roster files found"
        self.notes.set(f"{files}\n{summary}")
        self.master.log(f"Roster check • {self.image.source.name} • {summary}")

    def save(self, mode):
        keys = self.tree.selection()
        if self.busy or not keys or (mode == "file" and len(keys) != 1):
            return
        if mode == "folder":
            parent = filedialog.askdirectory(parent=self, title="Parent folder for a new HP2 export")
            if not parent:
                return
            dest = Path(parent) / "HP2-export"
            n = 1
            while dest.exists() or dest.is_symlink():
                n += 1
                dest = Path(parent) / f"HP2-export-{n}"
        else:
            if mode == "file":
                initial = self.entries[keys[0]].filename
            else:
                initial = "HP2-roster-files.zip" if list(keys) == roster_selection(self.entries) else "HP2-files.zip"
            name = filedialog.asksaveasfilename(parent=self, title="Export to a new filename",
                       initialfile=initial, defaultextension=".zip" if mode == "zip" else "",
                       filetypes=[("ZIP", "*.zip")] if mode == "zip" else [("All files", "*.*")],
                       confirmoverwrite=False)
            if not name:
                return
            dest = Path(name)
        if WORKSPACE_DIR.resolve() in dest.resolve().parents:
            messagebox.showerror("Choose a different folder", "Export outside the edit cache.", parent=self)
            return
        self.busy = True
        self.status.set(f"Exporting {len(keys)} selected file(s)…")
        widgets = [self.search, self.browse, self.roster, *self.buttons.values()]
        for widget in widgets:
            widget.configure(state="disabled")
        image = self.image

        def done(error=None):
            self.busy = False
            for widget in widgets:
                widget.configure(state="normal")
            self.update_status()
            if error:
                messagebox.showerror("Export failed", error, parent=self)
                return
            self.master.log(f"Exported {len(keys)} file(s) from {image.source.name} to {dest}")
            messagebox.showinfo("Export complete", f"{len(keys)} file(s) saved to\n{dest}\n\n"
                                "Keep extracted game files private.", parent=self)

        def work():
            try:
                export_files(image, keys, dest, mode)
            except Exception as exc:
                self.master.post_ui(lambda msg=str(exc): done(msg))
            else:
                self.master.post_ui(done)

        threading.Thread(target=work, daemon=False).start()
