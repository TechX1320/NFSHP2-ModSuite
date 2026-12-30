"""Direct ISO controls for the Tk workbench. Keep disc I/O out of Tk callbacks on save."""
import json
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from app_paths import WORKSPACE_DIR
from direct_iso import DirectISO, SLUS


class DirectWorkbench:
    direct = None
    saving_iso = False

    def build_iso_bar(self):
        header = ttk.Frame(self, padding=(10, 8, 10, 0))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(2, weight=1)
        self.mode_badge = tk.Label(header, text="NO DISC", background="#334155",
                                   foreground="white", padx=10, pady=5, font=("Segoe UI", 9, "bold"))
        self.mode_badge.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(header, text="Open ISO…", command=self.open_iso_dialog).grid(row=0, column=1)
        self.iso_label = ttk.Label(header, text="Open a clean HP2 PS2 image to browse its files.", width=35)
        self.iso_label.grid(row=0, column=2, sticky="ew", padx=10)
        self.review_button = ttk.Button(header, text="Review edits", command=self.review_edits, state="disabled")
        self.review_button.grid(row=0, column=3, padx=4)
        self.iso_save = tk.Button(header, text="Save ISO   Ctrl+S", command=self.create_iso,
                                  background="#00685f", activebackground="#005149",
                                  foreground="white", activeforeground="white", relief="flat",
                                  font=("Segoe UI", 9, "bold"), padx=14, pady=5, state="disabled")
        self.iso_save.grid(row=0, column=4, padx=4)
        ttk.Button(header, text="Save ISO As…", command=lambda: self.create_iso(save_as=True)).grid(
            row=0, column=5)
        self.hint = tk.StringVar(value="Open ISO reads the index directly. Full extraction is optional under Tools.")
        ttk.Label(header, textvariable=self.hint, width=60).grid(
            row=1, column=0, columnspan=6, sticky="ew", pady=(4, 0))
        row = ttk.Frame(header)
        row.grid(row=2, column=0, columnspan=6, sticky="ew")
        row.columnconfigure(1, weight=1)
        self.progress_label = ttk.Label(row, text="Ready")
        self.progress_label.grid(row=0, column=0, padx=(0, 8))
        self.progress = ttk.Progressbar(row, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=1, sticky="ew")
        self.tools_text = tk.StringVar()
        self.bind("<Control-o>", lambda _: self.open_iso_dialog())
        self.bind("<Control-s>", lambda _: self.create_iso())
        self.bind("<Control-Shift-S>", lambda _: self.create_iso(save_as=True))
        self.bind("<Control-f>", lambda _: self.file_filter.focus_set())

    def _filename_list(self):
        selected = self.settings.get("direct_list")
        if selected:
            path = Path(selected)
        else:
            unpacker = self.settings.get("nfs_unpacker")
            if not unpacker:
                return ()
            path = Path(unpacker).parent / "Projects" / "FileNames.list"
        if not path.is_file():
            return ()
        return path.read_text("utf-8-sig", errors="replace").splitlines()

    def export_iso_report(self):
        if not self.direct:
            messagebox.showinfo("Direct ISO", "Open the source ISO first.")
            return
        filename = filedialog.asksaveasfilename(initialfile="HP2-index.json", defaultextension=".json",
                                                 filetypes=[("JSON", "*.json")])
        if filename:
            try:
                report = Path(filename)
                if report.suffix.lower() != ".json" or report.is_symlink() or (
                        report.exists() and report.stat().st_nlink > 1):
                    raise ValueError("Choose a standalone .json file.")
                report.write_text(json.dumps(self.direct.report(), indent=2), encoding="utf-8")
                self.log(f"Exported archive metadata: {report}")
            except Exception as exc:
                messagebox.showerror("Report failed", str(exc))

    def select_names(self):
        name = filedialog.askopenfilename(title="Additional archive paths, one per line",
                                          filetypes=[("Filename lists", "*.list *.txt"), ("All files", "*.*")])
        if name:
            self.settings["direct_list"] = name
            self.save_settings()
            if self.direct:
                self.open_iso(self.direct.source)

    def open_iso(self, iso_path, *, workspace_override=None, quiet=False, legacy=False):
        if self.saving_iso:
            return
        if legacy:
            self._open_legacy_iso(iso_path, workspace_override=workspace_override, quiet=quiet)
            return
        try:
            disc = DirectISO(iso_path, WORKSPACE_DIR, self._filename_list())
            if not disc.files:
                self.log("No matching paths. Use Tools → Export ISO index report or load a filename list.")
            self.direct = disc
            self.iso_path = disc.source
            self.iso_zdir_entry, self.iso_zzdata_entry = disc.zdir, disc.data
            self.workspace = disc.workspace
            self.settings.update(last_iso=str(disc.source), last_workspace=str(disc.workspace), direct_mode=True)
            self.save_settings()
            self.iso_label.configure(text=f"{disc.source.name}   •   Read-only source")
            self.mode_badge.configure(text="DIRECT ISO", background="#00685f")
            self.iso_save.configure(state="normal")
            self.review_button.configure(state="normal")
            self.hint.set("Open a file on the left  →  Save in the editor  →  Stop PCSX2 and Save ISO.  "
                          "Only saved files from this cache are included.")
            self.supported_filter_var.set("")
            self.refresh_supported_files()
            self.log(f"Direct ISO: {disc.source} | {len(disc.files)} known paths from {len(disc.rows)} records")
            self.log(f"Edit cache: {disc.workspace}")
            if not any(Path(n).name == "GLOBALB.LZC" for n in disc.files):
                self.hint.set("GLOBALB.LZC unresolved. Load an optional FileNames.list from Tools to resolve more paths.")
            self._prepare_event_files()
        except Exception as exc:
            self.log(f"Direct open failed: {exc}")
            if not quiet:
                messagebox.showerror("Cannot open direct ISO", str(exc))

    def _legacy_mode(self):
        self.direct = None
        self.settings["direct_mode"] = False
        self.mode_badge.configure(text="WORKSPACE", background="#475569")
        self.review_button.configure(state="disabled")
        self.iso_save.configure(state="normal" if self.iso_path else "disabled")
        self.hint.set("Legacy mode   •   Reuse an unpacked workspace or use Tools → Extract archives, then Unpack ZZDATA.")

    def _prepare_event_files(self):
        if self.direct and self.main_notebook.select() in (str(self.championship_tab), str(self.hot_pursuit_tab)):
            try:
                self.direct.stage_named("FRONTB.LZC", "FRONTB.BUN", "GLOBALB.BUN", "FE_ENGLISH.BIN",
                                        "ENGLISH_FRONTEND.BIN", "LABELS_FRONTEND.BIN", "FRONTENDMEMORYFILE.BIN")
            except Exception as exc:
                self.log(f"Event dependencies: {exc}")

    def review_edits(self):
        if not self.direct or self.saving_iso:
            return
        try:
            changes = self.direct.changes()
            lines = []
            for name, data in sorted(changes.items()):
                old = self.direct.slus.size if name == SLUS else self.direct.files[name][0].size
                lines.append(f"{name}    {old:,} → {len(data):,} bytes")
            messagebox.showinfo("Saved differences from original",
                                "\n".join(lines) or "No saved changes in this cache. Save edits in the editor first.")
        except Exception as exc:
            messagebox.showerror("Could not compare files", str(exc))

    def _save_direct(self, save_as):
        if self.saving_iso:
            return
        disc = self.direct
        editor = self.globalb_editor
        if getattr(editor, "pair_saving", False) or getattr(editor, "dirty", False) or getattr(editor, "fields_dirty", False):
            messagebox.showwarning("Unsaved car edits", "Use Save / Sync BUN + LZC and wait for confirmation first.")
            return
        outputs = self.settings.setdefault("direct_outputs", {})
        saved = outputs.get(disc.key)
        try:
            reuse = bool(not save_as and saved and disc.can_update(Path(saved)))
            output = Path(saved) if reuse else self._select_iso_output_path()
            if not output:
                return
        except Exception as exc:
            messagebox.showerror("Select output ISO", str(exc))
            return
        self.saving_iso = True
        self.iso_save.configure(state="disabled")
        self.start_busy("Saving ISO")
        self.hint.set(f"Verifying saved files and writing {output.name}…")
        # Modal grab keeps editor and workspace actions out of the build snapshot.
        wait = tk.Toplevel(self)
        wait.title("Saving ISO")
        wait.transient(self)
        wait.protocol("WM_DELETE_WINDOW", lambda: None)
        ttk.Label(wait, text=f"Saving and verifying {output.name}", padding=18).pack()
        bar = ttk.Progressbar(wait, mode="indeterminate", length=340)
        bar.pack(padx=18, pady=(0, 18))
        bar.start()
        wait.update_idletasks()
        wait.grab_set()

        def finish(result=None, error=None):
            self.saving_iso = False
            wait.destroy()
            self.iso_save.configure(state="normal")
            if error:
                self.stop_busy("Save failed")
                self.hint.set("Save failed. Check the log before retrying.")
                messagebox.showerror("Could not save ISO", error)
                return
            outputs[disc.key] = str(output)
            self.save_settings()
            self.stop_busy("Verified")
            self.hint.set(f"{result.mode}   •   {result.written:,} bytes written   •   {output}")
            if not reuse:
                messagebox.showinfo("ISO verified", f"{result.mode}\n{output}\n\n"
                                    "Boot this copy in PCSX2. Ctrl+S will reuse it while it remains unchanged.")

        def work():
            try:
                result = disc.build(output, log=self.log, overwrite=not reuse)
            except Exception as exc:
                self.log(f"ISO save failed: {exc}")
                self.post_ui(lambda error=str(exc): finish(error=error))
            else:
                self.post_ui(lambda: finish(result=result))

        threading.Thread(target=work, daemon=False).start()
