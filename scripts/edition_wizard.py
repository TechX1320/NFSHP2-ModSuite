"""Stage new cars in the same workspace as the traffic patcher."""
from dataclasses import replace
from pathlib import Path
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from car_addition import PAINTS, compile_import, read_package
from u1bridge import config
from edition_slus import MAX_ADDITIONS
from hp2_profiles import folder, read_code
from direct_iso import SLUS
from roster import Addition, Roster, names_for


class EditionWizard(tk.Toplevel):
    def __init__(self, owner, disc, import_model=False):
        disc.check_source()
        self.roster = r = Roster(disc)
        super().__init__(owner)
        self.owner, self.disc = owner, disc
        self.busy = False
        self.queue = r.current.copy()
        self.imports = {}
        self.bundle = None
        self.title("Add cars • NFS Edition wizard")
        self.transient(owner)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.hud = tk.BooleanVar(self, r.plan.debug_hud)
        self.easy = tk.BooleanVar(self, r.plan.easy_ai)
        self.summary = tk.StringVar(self)
        self.status = tk.StringVar(self, "New slots start unlocked. Use a separate memory card for testing.")
        self.repair_textures = getattr(r, 'repair_textures', False)
        self.paint_repairs = getattr(r, "paint_repairs", {})
        if self.paint_repairs:
            self.status.set("Apply to workspace to repair wheels and lights on "
                            + ", ".join(self.paint_repairs) + ". Your paint and tune will stay intact.")
        elif self.repair_textures:
            self.status.set(f"Car texture index {r.texture_bytes:,} bytes exceeds the read limit. "
                            "Click Apply to workspace, then Save ISO to repair the loader.")
        top = tk.Frame(self, bg="#103139", padx=18, pady=10)
        top.pack(fill="x")
        tk.Label(top, text="Add cars", bg="#103139", fg="white",
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Label(top, textvariable=self.summary, bg="#103139", fg="#a9efe1",
                 font=("Segoe UI", 10)).pack(side="right")
        foot = ttk.Frame(self, padding=(14, 10))
        foot.pack(side="bottom", fill="x")
        self.apply_button = ttk.Button(foot, text="Apply to workspace", command=self.submit)
        self.apply_button.pack(side="right")
        ttk.Button(foot, text="Cancel", command=self.close).pack(side="right", padx=8)
        ttk.Label(foot, textvariable=self.status, wraplength=470).pack(side="left")

        # Keep Apply reachable on smaller screens and with large Windows fonts.
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0, background=owner.cget("background"))
        bar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        bar.pack(side="right", fill="y")
        xbar = ttk.Scrollbar(body, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=bar.set, xscrollcommand=xbar.set)
        canvas.pack(fill="both", expand=True)
        panel = ttk.Frame(canvas, padding=(14, 12))
        panel.columnconfigure(1, weight=1)
        window = canvas.create_window(0, 0, anchor="nw", window=panel)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=max(e.width, panel.winfo_reqwidth())))
        panel.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"))
        self.tabs = ttk.Notebook(panel)
        self.tabs.grid(row=0, column=0, sticky="nw", padx=(0, 12))
        hp, pc = (ttk.Frame(self.tabs, padding=12) for _ in range(2))
        self.tabs.add(hp, text="  NFS Edition  ")
        self.tabs.add(pc, text="  Underground 1 PC  ")
        self.bases = [f"{i:02}   {name}" for i, name in enumerate(r.stock)]
        self.setup_edition(hp)
        self.setup_import(pc)
        paint = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(paint, text="  HP2 PC cars  ")
        self.setup_paint(paint)
        self.tabs.select(paint if import_model == "paint" else pc if import_model else hp)

        right = ttk.Frame(panel)
        right.grid(row=0, column=1, sticky="new")
        self.heading(right, "2    Review extra slots")
        self.table = ttk.Treeview(right, columns=("id", "key", "tune"), show="headings",
                                  height=10, selectmode="browse")
        for name, label, width in (("id", "#", 38), ("key", "Car ID", 116), ("tune", "Source / tune", 158)):
            self.table.heading(name, text=label)
            self.table.column(name, width=width, minwidth=32, stretch=name != "id")
        self.table.pack(fill="x")
        actions = ttk.Frame(right)
        actions.pack(fill="x", pady=6)
        ttk.Button(actions, text="Add HP twin", command=self.twin).pack(side="left")
        ttk.Button(actions, text="Remove", command=self.remove).pack(side="right")
        ttk.Button(actions, text="Clear", command=self.clear).pack(side="right", padx=4)
        self.note(right, "Select a new car to add an HP twin with the same model and 10% more power. "
                         "Removing a slot also removes its saved tune when you apply.", 315)
        ttk.Separator(right).pack(fill="x", pady=8)
        self.heading(right, "3    Apply, then Save ISO")
        self.note(right, "Apply updates the workspace only. Edit the new car in Car Data or press Ctrl+S "
                         "in the main window. Added models require an ISO rebuild.", 315)
        self.note(right, "Expanded rosters use separate save folders. Changing slots can start a fresh profile. "
                         "Back up your card under Tools before testing.", 315)
        self.heading(right, "Optional race settings")
        ttk.Checkbutton(right, text="Debug HUD", variable=self.hud, command=self.refresh).pack(anchor="w")
        ttk.Checkbutton(right, text="Super easy AI", variable=self.easy, command=self.refresh).pack(anchor="w")
        self.refresh()
        self.update_idletasks()
        width = max(panel.winfo_reqwidth()+26, foot.winfo_reqwidth(), top.winfo_reqwidth())
        if width > self.winfo_screenwidth()-46:
            xbar.pack(side="bottom", fill="x", before=canvas)
        self.geometry(f"{min(width,self.winfo_screenwidth()-46)}x"
                      f"{min(panel.winfo_reqheight()+top.winfo_reqheight()+foot.winfo_reqheight()+12,self.winfo_screenheight()-100)}")
        self.grab_set()
        self.focus_set()

    def heading(self, parent, text):
        ttk.Label(parent, text=text, font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(4, 6))

    def note(self, parent, text, width=397):
        ttk.Label(parent, text=text, wraplength=width, justify="left").pack(anchor="w", pady=4)

    def field(self, parent, title, var=None, choices=None):
        line = ttk.Frame(parent)
        line.pack(fill="x", pady=3)
        ttk.Label(line, text=title, width=17).pack(side="left")
        if choices is None:
            entry = ttk.Entry(line, textvariable=var, width=24)
        else:
            entry = ttk.Combobox(line, state="readonly", values=choices, width=23)
        entry.pack(side="right", expand=True, fill="x")
        return entry

    def setup_edition(self, hp):
        self.heading(hp, "1    Create an NFS Edition")
        self.base = self.field(hp, "Original car", choices=self.bases)
        self.base.current(19)
        self.base.bind("<<ComboboxSelected>>", self.base_changed)
        self.key = tk.StringVar(self)
        self.field(hp, "New car ID", self.key)
        self.paint = self.field(hp, "Paint", choices=[])
        self.boost = tk.StringVar(self, "10")
        self.field(hp, "Extra power %", self.boost)
        self.base_changed()
        self.note(hp, "Use a unique ID up to 12 characters. Add 0–100% to the template’s saved torque curve. "
                      "The original car keeps its paint and performance.")
        ttk.Button(hp, text="Queue NFS Edition  →", command=self.add_edition).pack(fill="x", pady=8)
        ttk.Separator(hp).pack(fill="x", pady=9)
        self.heading(hp, "BMW preset")
        self.note(hp, "Add the missing M5 HP in Imola Red and Z8 HP in Topaz Blue, each with 10% extra power.")
        ttk.Button(hp, text="Queue missing BMWs  →", command=self.bmws).pack(fill="x", pady=4)
        self.note(hp, "Up to ten extra slots. Custom combinations are experimental. Police and traffic vehicles "
                      "may lack menu art or have special behavior.")

    def setup_import(self, pc):
        self.heading(pc, "1    Import a car")
        self.source = tk.StringVar(self)
        self.model = tk.StringVar(self)
        self.make = tk.StringVar(self)
        line = ttk.Frame(pc)
        line.pack(fill="x", pady=3)
        ttk.Button(line, text="Choose car…", command=self.pick).pack(side="left")
        ttk.Button(line, text=".u1car info", command=self.show_cfg).pack(side="left", padx=3)
        ttk.Entry(line, textvariable=self.source, state="readonly", width=24).pack(side="right", fill="x", expand=True)
        self.field(pc, "New model ID", self.model)
        self.field(pc, "Make", self.make)
        self.template = self.field(pc, "HP2 template", choices=self.bases)
        self.template.current(19)
        self.color = self.field(pc, "Body color", choices=list(PAINTS))
        self.color.current(0)
        self.data_mode = self.field(pc, "Car data", choices=config.MODES)
        self.data_mode.current(0)
        self.data_mode.bind("<<ComboboxSelected>>", self.invalidate)
        self.make.trace_add("write", self.invalidate)
        self.model.trace_add("write", self.invalidate)
        self.template.bind("<<ComboboxSelected>>", self.invalidate)
        self.color.bind("<<ComboboxSelected>>", self.invalidate)
        self.blank = tk.PhotoImage(master=self, width=1, height=1)
        self.photo = tk.Label(pc, bg="#18272e", fg="#bce8df", text="Preview the converted PS2 mesh",
                              image=self.blank, compound="center",
                              width=400, height=181)
        self.photo.pack(fill="x", pady=5)
        line = ttk.Frame(pc)
        line.pack(fill="x")
        ttk.Button(line, text="Build preview", command=self.compile).pack(side="left")
        for name, angle in (("Front", 32), ("Side", 0), ("Rear", -34)):
            ttk.Button(line, text=name, width=6, command=lambda a=angle: self.rotate(a)).pack(side="right")
        self.note(pc, "Auto uses matching .u1car wheels and keeps HP2 tuning. Powertrain is for new cars. "
                      "Refresh with the same ID and template to keep your tune. Lighting is approximate.")
        self.add_button = ttk.Button(pc, text="Queue new car  →", state="disabled", command=self.add_import)
        self.add_button.pack(fill="x", pady=(4, 0))

    def setup_paint(self, tab):
        self.heading(tab, "1    Import an HP2 PC car or paint")
        self.designs = []
        self.paint_bundle = None
        self.paint_id = tk.StringVar(self)
        self.pc_make = tk.StringVar(self)
        self.addons = tk.BooleanVar(self, False)
        ttk.Button(tab, text="Choose HP2 PC mod archive…", command=self.pick_paint).pack(fill="x", pady=4)
        self.design = self.field(tab, "Model / paint", choices=[])
        self.design.bind("<<ComboboxSelected>>", self.paint_selected)
        self.field(tab, "New model ID", self.paint_id)
        self.pc_brand = self.field(tab, "Make", self.pc_make)
        self.pc_template = self.field(tab, "HP2 template", choices=self.bases)
        self.pc_template.current(19)
        self.pc_template.bind("<<ComboboxSelected>>", self.invalidate_paint)
        self.pc_extras = ttk.Checkbutton(tab, text="Include PC add-on parts (e.g. light bar)",
                                        variable=self.addons, command=self.invalidate_paint)
        self.pc_extras.pack(anchor="w", pady=3)
        self.paint_id.trace_add("write", self.invalidate_paint)
        self.pc_make.trace_add("write", self.invalidate_paint)
        self.paint_photo = tk.Label(tab, bg="#18272e", fg="#bce8df", image=self.blank, compound="center",
                                    text="Choose a ZIP, RAR or 7z", width=400, height=181)
        self.paint_photo.pack(fill="x", pady=5)
        line = ttk.Frame(tab)
        line.pack(fill="x")
        ttk.Button(line, text="Build preview", command=self.preview_paint).pack(side="left")
        for name, angle in (("Front", 32), ("Side", 0), ("Rear", -34)):
            ttk.Button(line, text=name, width=6, command=lambda a=angle: self.pc_rotate(a)).pack(side="right")
        self.note(tab, "3D imports use the PC mesh, wheels and selected skin. To refresh an import, enter its existing ID and template. "
                       "The HP2 template supplies handling and sound. Paint-only packs use the PS2 "
                       "M5 or XKR body. Patrol designs add a road car without police AI.")
        self.paint_button = ttk.Button(tab, text="Queue new car  →", state="disabled", command=self.queue_paint)
        self.paint_button.pack(fill="x")
        self.pc_controls(False)

    def pc_controls(self, enabled):
        self.pc_brand.configure(state="normal" if enabled else "disabled")
        self.pc_template.configure(state="readonly" if enabled else "disabled")
        self.pc_extras.configure(state="normal" if enabled else "disabled")

    def pick_paint(self):
        from hp2_pc_paint import catalog
        path = filedialog.askopenfilename(parent=self, title="HP2 PC car or paint pack",
                                          filetypes=[("PC mod archives", "*.zip *.rar *.7z")])
        if not path:
            return
        def done(designs):
            self.designs = designs
            self.design.configure(values=[d.label for d in designs])
            self.design.current(0)
            self.paint_selected()
        self.run("Reading PC cars", lambda log: catalog(path), done)

    def paint_selected(self, *_):
        from hp2_pc_paint import TARGETS
        d = self.designs[self.design.current()]
        self.pc_controls(bool(d.model))
        stem = d.model.key if d.model else (d.car+d.name.replace("skin", "PC")).upper()[:10]
        self.pc_make.set(d.model.make if d.model else "")
        self.addons.set(bool(d.model and d.name == "skincop"))
        self.pc_template.current(19 if d.model else TARGETS.get(d.car, (19,))[0])
        candidates = (stem[:12-len(s)]+s for s in [""]+list(map(str, range(2, 100))))
        self.paint_id.set(next(name for name in candidates if name not in self.ids()))
        self.status.set((d.model.title or "PC 3D model") if d.model else d.label)

    def invalidate_paint(self, *_):
        self.paint_bundle = None
        self.paint_button.configure(state="disabled")
        self.paint_photo.configure(image=self.blank, text="Preview the selected design")

    def pc_image(self, image):
        from PIL import ImageTk
        self.paint_image = ImageTk.PhotoImage(image, master=self)
        self.paint_photo.configure(image=self.paint_image, text="")

    def pc_rotate(self, angle):
        if self.paint_bundle and not self.busy:
            self.pc_image(self.render(self.paint_bundle, angle))

    def preview_paint(self):
        from hp2_pc_paint import TARGETS, compile_paint
        if self.busy or self.design.current() < 0:
            return
        key = self.paint_id.get().strip().upper()
        d = self.designs[self.design.current()]
        base, make, extras = self.pc_template.current(), self.pc_make.get(), self.addons.get()
        refresh = bool(d.model and self.can_refresh(key, base))
        if (d.model or d.car in TARGETS) and key in self.ids() and not refresh:
            self.warn("Choose a new ID to keep the existing car.")
            return
        self.invalidate_paint()
        def work(log):
            if d.model:
                from hp2_pc_model import compile_model
                bundle = compile_model(self.roster, d, key, log, base=base, make=make, addons=extras)
            elif d.car in TARGETS:
                bundle = compile_paint(self.roster, d, key, log)
            else:
                image = d.decode()
                image.thumbnail((181, 181))
                return None, image
            return bundle, self.render(bundle, 30)
        def done(result):
            self.paint_bundle, image = result
            self.pc_image(image)
            self.status.set(self.paint_bundle.summary if self.paint_bundle else "View only. No PS2 panel mapping yet.")
            self.paint_button.configure(state="normal" if self.paint_bundle else "disabled",
                                        text="Queue visual update  →" if refresh else "Queue new car  →")
        self.run("Building PC preview", work, done)

    def queue_paint(self):
        b = self.paint_bundle
        if b and not self.busy and self.can_refresh(b.key, b.base):
            self.imports[b.key] = b
            self.refresh()
            self.paint_button.configure(state="disabled")
            self.status.set(f"{b.key} queued for a visual update. Its slot and tune will stay intact.")
        elif b and self.append(Addition(b.base, b.key, b.skin, 0, False, b.key, make=b.make)):
            self.imports[b.key] = b
            self.paint_button.configure(state="disabled")
            self.status.set(f"{b.key} queued as a new road car.")

    def ids(self):
        return set(self.roster.stock) | {s.key for s in self.queue}

    def suggest(self, name):
        for suffix in ["HP"] + [f"HP{k}" for k in range(2, 100)]:
            key = name[:12-len(suffix)] + suffix
            if key not in self.ids():
                return key

    def base_changed(self, *_):
        base = self.base.current()
        self.key.set(self.suggest(self.roster.stock[base]))
        skins = self.roster.skins(base)
        self.paint.configure(values=[f"{n}   {name}" for n, name in skins.items()])
        self.paint.set("")
        if skins:
            favorite = {19: 6, 20: 4}.get(base)
            self.paint.current(list(skins).index(favorite) if favorite in skins else 0)

    def refresh(self):
        self.table.delete(*self.table.get_children())
        for k, s in enumerate(self.queue):
            detail = "Saved" if s.keep is not None else f"{self.roster.stock[s.base]} +{s.boost}%"
            if s.key in self.paint_repairs:
                detail = "Wheels + lights"
            if s.keep is not None and s.key in self.imports:
                detail = "New visuals"
            self.table.insert("", "end", iid=str(k), values=(64+k, s.key, detail))
        n = len(self.queue)
        self.summary.set(f"{n} / {MAX_ADDITIONS} extra   •   {64+n} records   •   "
                         f"Est. new profile {self.roster.starters+n}/{self.roster.visible+n}")
        changed = (bool(self.paint_repairs) or self.repair_textures or bool(self.imports) or self.queue != self.roster.current or self.hud.get() != self.roster.plan.debug_hud
                   or self.easy.get() != self.roster.plan.easy_ai)
        legacy = self.roster.plan.bases and not self.roster.plan.save_code
        self.apply_button.configure(state="normal" if changed or legacy else "disabled")

    def warn(self, text):
        messagebox.showwarning("Add cars", text, parent=self)

    def append(self, *items):
        if self.busy or not items:
            return False
        ids = self.ids()
        if len(self.queue)+len(items) > MAX_ADDITIONS:
            self.warn("The selector supports up to ten extra cars in this build.")
            return False
        for s in items:
            if not re.fullmatch("[A-Z][A-Z0-9_]{0,11}", s.key) or s.key in ids:
                self.warn("Choose a unique ID starting with a letter. Use up to 12 letters, digits or underscores.")
                return False
            ids.add(s.key)
        self.queue.extend(items)
        self.refresh()
        self.table.selection_set(str(len(self.queue)-1))
        self.status.set("Queued " + ", ".join(s.key for s in items) + ". Apply when the list is ready.")
        return True

    def add_edition(self):
        if self.paint.current() < 0 or not re.fullmatch(r"[0-9]{1,3}", self.boost.get()) or int(self.boost.get()) > 100:
            self.warn("Select a valid paint and enter a whole power increase of 0–100%.")
            return
        spec = Addition(self.base.current(), self.key.get().strip().upper(),
                        int(self.paint.get().split()[0]), int(self.boost.get()))
        if self.append(spec):
            self.key.set(self.suggest(self.roster.stock[spec.base]))

    def bmws(self):
        items = [s for s in (Addition(19, "BMWM5HP", 6), Addition(20, "BMWZ8HP", 4)) if s.key not in self.ids()]
        if not items:
            self.status.set("Both BMWs are already in the list.")
        self.append(*items)

    def selected(self):
        choice = self.table.selection()
        if choice:
            return int(choice[0])
        self.warn("Select one of the extra slots first.")

    def twin(self):
        if self.busy:
            return
        k = self.selected()
        if k is None:
            return
        s = self.queue[k]
        if s.hp:
            self.warn("Select a regular imported car to make an HP twin.")
            return
        self.append(replace(s, key=self.suggest(s.key), hp=True, boost=10, keep=None, clone_of=s.keep))

    def remove(self):
        if not self.busy:
            k = self.selected()
            if k is not None:
                removed = self.queue.pop(k)
                if not any(item.model == removed.key for item in self.queue):
                    self.imports.pop(removed.key, None)
                self.refresh()

    def clear(self):
        if not self.busy:
            self.queue.clear()
            self.imports.clear()
            self.refresh()

    def invalidate(self, *_):
        self.bundle = None
        self.photo.configure(image=self.blank, text="Preview the converted PS2 mesh")
        self.add_button.configure(state="disabled")

    def show_cfg(self):
        source = self.source.get() or filedialog.askopenfilename(
            parent=self, title="Inspect U1 car data", filetypes=[("Car config or archive", "*.u1car *.zip *.rar *.7z")])
        if not source:
            return
        try:
            cfg = config.load(source) if Path(source).suffix.lower()=='.u1car' else read_package(
                source, with_config=True)[2]
            messagebox.showinfo("Underground 1 car data", cfg.describe() if cfg else
                                "No .u1car found. Auto will use the HP2 template.", parent=self)
        except Exception as exc:
            self.warn(str(exc))

    def pick(self):
        name = filedialog.askopenfilename(parent=self, title="Underground 1 PC car",
                                           filetypes=[("Car archive, .u1car or GEOMETRY.BIN", "*.zip *.rar *.7z *.bin *.u1car")])
        if name:
            path = Path(name)
            key = path.parent.name if path.suffix.lower() == ".bin" else path.stem
            self.source.set(name)
            self.model.set(re.sub("[^A-Z0-9]", "", key.upper().split("_")[0])[:12])
            self.make.set("")

    def can_refresh(self, key, base):
        return (any(s.key == key and s.keep is not None and s.base == base for s in self.queue)
                and all(p in self.roster.assets for p in names_for(key)))

    def compile(self):
        if self.busy:
            return
        key = self.model.get().strip().upper()
        if not self.source.get() or (key in self.ids() and not self.can_refresh(key, self.template.current())):
            self.warn("Select an archive or GEOMETRY.BIN and a unique model ID.")
            return
        self.invalidate()
        args = self.roster, self.template.current(), key, self.source.get(), self.color.get()
        make, mode = self.make.get(), self.data_mode.current()
        def work(log):
            bundle = compile_import(*args, log=log, make=make, mode=mode)
            return bundle, self.render(bundle, 32)
        def done(result):
            bundle, image = result
            self.make.set(bundle.make)
            self.bundle = bundle
            self.show(image)
            self.status.set(self.bundle.summary)
            refresh = self.can_refresh(self.bundle.key, self.bundle.base)
            self.add_button.configure(state="normal", text="Queue visual update  →" if refresh else "Queue new car  →")
        self.run("Building preview", work, done)

    def render(self, bundle, angle):
        from u1bridge.preview import render
        return render(bundle.raw, bundle.preview_row(self.roster.rows[bundle.base]), angle, 400, 181, bundle.pictures)

    def show(self, image):
        from PIL import ImageTk
        self.preview_image = ImageTk.PhotoImage(image, master=self)
        self.photo.configure(image=self.preview_image, text="")

    def rotate(self, angle):
        if self.bundle and not self.busy:
            self.show(self.render(self.bundle, angle))

    def add_import(self):
        bundle = self.bundle
        if not bundle or self.busy:
            return
        if self.can_refresh(bundle.key, bundle.base):
            self.status.set(f"{bundle.key} and its twins will keep their current slots and tunes.")
        elif not self.append(Addition(bundle.base, bundle.key, bundle.skin, 0, False,
                                      bundle.key, make=bundle.make)):
            return
        self.imports[bundle.key] = bundle
        self.refresh()
        self.add_button.configure(state="disabled")

    def run(self, title, work, done):
        self.busy = True
        wait = tk.Toplevel(self)
        wait.title(title)
        wait.transient(self)
        wait.protocol("WM_DELETE_WINDOW", lambda: None)
        label = ttk.Label(wait, text=title, width=52, padding=14)
        label.pack()
        bar = ttk.Progressbar(wait, mode="indeterminate", length=310)
        bar.pack(padx=14, pady=(0, 14))
        bar.start()
        wait.update_idletasks()
        wait.grab_set()

        def finish(value=None, error=None):
            self.busy = False
            wait.destroy()
            self.grab_set()
            try:
                if error:
                    raise ValueError(error)
                done(value)
            except Exception as exc:
                messagebox.showerror(title, str(exc), parent=self)

        def worker():
            def log(text):
                self.owner.post_ui(lambda: label.configure(text=text))
            try:
                value = work(log)
            except Exception as exc:
                self.owner.post_ui(lambda msg=str(exc): finish(error=msg))
            else:
                self.owner.post_ui(lambda: finish(value))
        threading.Thread(target=worker, daemon=True).start()

    def submit(self):
        if self.busy:
            return
        try:
            if self.owner.direct is not self.disc:
                raise ValueError("Reopen the wizard for the current ISO.")
            self.owner._before_traffic_write(self.disc.workspace)
        except Exception as exc:
            self.warn(str(exc))
            return
        if any(s not in self.queue for s in self.roster.current) and not messagebox.askokcancel(
                "Remove saved additions?", "This will remove the selected workspace cars and their tunes. "
                "Original cars and the ISO stay unchanged until you save.", parent=self):
            return
        args = self.queue.copy(), self.hud.get(), self.easy.get(), self.imports.copy()
        def done(result):
            count, (unlocked, total) = result
            path = self.disc.path(SLUS)
            exe = path.read_bytes() if path.is_file() else self.disc.original(SLUS)
            save = folder(read_code(exe))
            textures = getattr(self.roster, "texture_status", "")
            if textures:
                textures += "\n"
            self.owner._after_traffic_write()
            self.destroy()
            messagebox.showinfo("Applied to workspace",
                                f"{count} records • estimated new profile {unlocked}/{total}.\n{textures}Card folder  {save}\n\n"
                                "Use Car Data to adjust the new tunes. Stop PCSX2, then press Save ISO "
                                "when ready. Cold boot the saved copy with a separate memory card.", parent=self.owner)
        def apply(log):
            if args[3]:
                log("Checking models and packing menu art. This can take a minute…")
            return self.roster.apply(*args)
        self.run("Applying roster", apply, done)

    def close(self):
        if not self.busy:
            self.destroy()
