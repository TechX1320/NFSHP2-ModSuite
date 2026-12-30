"""Select a reproducible, isolated NTSC-U roster experiment."""
from hashlib import sha256
import tkinter as tk
from tkinter import messagebox, ttk

from direct_iso import SLUS
from m5_edition import roster_preview
from edition_slus import TrialOptions, SUPPORTED, CLEAN_SLUS_SHA256


class EditionWizard(tk.Toplevel):
    def __init__(self, owner, disc):
        if not disc.slus:
            raise ValueError("This test requires a US PS2 image with SLUS_203.62.")
        disc.check_source()
        staged = disc.path(SLUS)
        digest = sha256(staged.read_bytes() if staged.is_file() else disc.original(SLUS)).hexdigest()
        if digest not in SUPPORTED:
            raise ValueError("Open the original NTSC-U ISO. This workspace has a different executable. "
                             "The experiment supports a clean SLUS or only the suite's traffic patch. "
                             "Use Tools → Export files from ISO → Select roster files to inspect an image.")
        self.hp, self.road, self.starters, self.visible = roster_preview(disc)
        super().__init__(owner)
        self.disc = disc
        self.title("NFS Edition wizard • PS2 test")
        self.transient(owner)
        self.resizable(True, True)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.enabled = {19: tk.BooleanVar(self, True), 20: tk.BooleanVar(self, True)}
        self.boost = tk.StringVar(self, "10")
        self.hud = tk.BooleanVar(self)
        self.easy = tk.BooleanVar(self)
        self.summary = tk.StringVar(self)
        top = tk.Frame(self, bg="#103139", padx=20, pady=14)
        top.grid(row=0, column=0, sticky="ew")
        tk.Label(top, text="NFS Edition wizard", bg="#103139", fg="white",
                 font=("Segoe UI", 16, "bold")).pack(anchor="w")
        version = "Clean NTSC-U executable" if digest == CLEAN_SLUS_SHA256 else "Traffic patch verified"
        tk.Label(top, text=f"{version}    •    Separate test ISO", bg="#103139", fg="#9de2d2",
                 font=("Segoe UI", 10)).pack(anchor="w")
        # Allow scrolling at 125–200% scaling or on a laptop.
        body = ttk.Frame(self)
        body.grid(row=1, column=0, sticky="nsew")
        canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0, background=owner.cget("background"))
        bar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        panel = ttk.Frame(canvas, padding=(18, 8))
        window = canvas.create_window(0, 0, anchor="nw", window=panel)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        panel.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"))
        ttk.Label(panel, text="Road cars", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(panel, text=f"{self.hp} of {self.road} already have an HP edition. Keep every existing vehicle.").pack(anchor="w")
        for key, name in ((19, "BMW M5 HP    •    Imola Red"), (20, "BMW Z8 HP    •    Topaz Blue")):
            ttk.Checkbutton(panel, text=name, variable=self.enabled[key],
                            command=self.preview).pack(anchor="w", pady=(5, 0))
        power = ttk.Frame(panel)
        power.pack(fill="x", pady=8)
        ttk.Label(power, text="Extra power over each saved tune").pack(side="left")
        self.power = ttk.Spinbox(power, from_=0, to=30, increment=1, width=5, textvariable=self.boost)
        self.power.pack(side="left", padx=(10, 4))
        ttk.Label(power, text="%    (0–30)").pack(side="left")
        ttk.Label(panel, text="New entries share the original model and use starter eligibility. "
                  "Existing HP tunes and career rewards are unchanged.", wraplength=510).pack(anchor="w")
        ttk.Separator(panel).pack(fill="x", pady=10)
        ttk.Label(panel, text="Optional race experiments", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Checkbutton(panel, text="Show debug HUD   •   FPS and position readouts",
                        variable=self.hud, command=self.preview).pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(panel, text="Use the game's Super easy AI setting",
                        variable=self.easy, command=self.preview).pack(anchor="w", pady=(4, 0))
        ttk.Label(panel, text="Leave both off for the first test. To test a setting alone, uncheck both BMWs.",
                  wraplength=500).pack(anchor="w", pady=4)
        ttk.Separator(panel).pack(fill="x", pady=8)
        ttk.Label(panel, text="Experimental SLUS changes. The game may freeze or fail to save. "
                  "Use a separate memory card and cold boot in PCSX2. This creates a full ISO with your "
                  "saved edits. Your regular Ctrl+S target stays unchanged.",
                  foreground="#874700", wraplength=510).pack(anchor="w")
        footer = ttk.Frame(self, padding=(18, 10))
        footer.grid(row=2, column=0, sticky="ew")
        ttk.Label(footer, textvariable=self.summary, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        self.build = ttk.Button(footer, text="Build test ISO…", command=self.submit)
        self.build.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=10)
        self.boost.trace_add("write", self.preview)
        self.preview()
        self.update_idletasks()
        width = max(panel.winfo_reqwidth() + 30, footer.winfo_reqwidth(), 575)
        height = top.winfo_reqheight() + panel.winfo_reqheight() + footer.winfo_reqheight() + 5
        self.geometry(f"{width}x{min(height, self.winfo_screenheight()-112)}")
        self.minsize(width, 340)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.grab_set()

    def options(self):
        ids = tuple(i for i, var in self.enabled.items() if var.get())
        return TrialOptions(ids, int(self.boost.get()) if ids else 0, self.hud.get(), self.easy.get())

    def preview(self, *_):
        try:
            plan = self.options()
        except ValueError:
            self.summary.set("Select a test and use a whole percentage from 0 to 30.")
            self.build.configure(state="disabled")
            return
        self.power.configure(state="normal" if plan.bases else "disabled")
        self.build.configure(state="normal")
        added = len(plan.bases)
        self.summary.set(f"{plan.count} records   •   {self.hp+added}/{self.road} HP editions"
                         f"   •   Est. new player {self.starters+added}/{self.visible+added}")

    def submit(self):
        if self.master.direct is not self.disc:
            messagebox.showwarning("Project changed", "Reopen the wizard.", parent=self)
            return
        try:
            plan = self.options()
        except ValueError as exc:
            messagebox.showerror("Check options", str(exc), parent=self)
            return
        self.destroy()
        self.master._save_direct(True, experiment=plan)
