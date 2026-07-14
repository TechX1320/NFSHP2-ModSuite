#!/usr/bin/env python3
"""Tk event-tree explorer/editor for the retail Hot Pursuit campaign."""
from __future__ import annotations

import json
import random
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence, Tuple

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

from championship_race_editor import (
    EVENT_TYPE_NAMES,
    ChampionshipData,
    ChampionshipEventEditRequest,
    FrontbPair,
    decoded_sha256_for_pair,
    discover_frontb_pair,
    discover_globalb,
    parse_globalb_car_catalog,
    parse_globalb_track_catalog,
    parse_hot_pursuit_bytes,
    resolve_frontb_pair,
    _pair_decoded_bytes,
)
from frontend_language import (
    FrontendLanguageData,
    discover_frontend_language,
    parse_frontend_language_file,
)
from hot_pursuit_campaign import (
    HotPursuitRandomizerOptions,
    apply_hot_pursuit_event_edit,
    apply_hot_pursuit_randomizer,
    completion_rules_for_event,
    eligibility_entry_consumers,
    opponent_entry_consumers,
    race_configuration_consumers,
)


class HotPursuitEventEditorDialog(tk.Toplevel if tk else object):
    """Guarded fixed-size editor for one Hot Pursuit event."""

    def __init__(
        self,
        master,
        *,
        data: ChampionshipData,
        event_number: int,
        pair: FrontbPair,
        globalb_path: Optional[Path],
        on_saved: Callable[[object], None],
    ):
        if tk is None:  # pragma: no cover
            raise RuntimeError("Tkinter is unavailable")
        super().__init__(master)
        self.data = data
        self.event = data.event(event_number)
        self.pair = pair
        self.globalb_path = globalb_path
        self.on_saved = on_saved
        self.title(f"Hot Pursuit Event {event_number:02d} — Structured Editor")
        self.geometry("1040x780")
        self.minsize(860, 620)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        self.internal_name_var = tk.StringVar(value=self.event.internal_name)
        self.event_type_var = tk.StringVar()
        self.class_var = tk.StringVar(value=str(self.event.class_tier))
        self.allow_shared_race_var = tk.BooleanVar(value=False)
        self.allow_shared_eligibility_var = tk.BooleanVar(value=False)
        self.allow_shared_opponent_var = tk.BooleanVar(value=False)
        self.track_vars = []
        self.lap_vars = []
        self.traffic_vars = []
        self.eligibility_vars = []
        self.opponent_car_vars = []
        self.opponent_skin_vars = []
        self.opponent_ai_vars = []
        self._build_ui()

    @staticmethod
    def _type_display(code: int) -> str:
        return f"{code} — {EVENT_TYPE_NAMES.get(code, 'Unknown')}"

    def _car_display(self, index: int) -> str:
        return f"{index} — {self.data.car_name(index)}"

    @staticmethod
    def _parse_prefixed_int(value: str) -> int:
        text = str(value).strip().split("—", 1)[0].strip()
        return int(text, 0)

    def _build_ui(self) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        summary = ttk.LabelFrame(self, text="Event identity")
        summary.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        summary.columnconfigure(1, weight=1)
        ttk.Label(summary, text="Internal label").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(summary, textvariable=self.internal_name_var).grid(row=0, column=1, sticky="ew", padx=6, pady=4)
        ttk.Label(summary, text="Event type").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        type_values = [self._type_display(code) for code in sorted(EVENT_TYPE_NAMES)]
        self.event_type_var.set(self._type_display(self.event.event_type_code))
        ttk.Combobox(summary, textvariable=self.event_type_var, values=type_values, state="readonly").grid(
            row=1, column=1, sticky="ew", padx=6, pady=4
        )
        ttk.Label(summary, text="Class tier").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(summary, textvariable=self.class_var, values=("1", "2", "3", "4", "5"), state="readonly").grid(
            row=2, column=1, sticky="w", padx=6, pady=4
        )

        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        race_tab = ttk.Frame(notebook)
        eligibility_tab = ttk.Frame(notebook)
        opponent_tab = ttk.Frame(notebook)
        read_only_tab = ttk.Frame(notebook)
        notebook.add(race_tab, text="Race slots")
        notebook.add(eligibility_tab, text="Eligibility")
        notebook.add(opponent_tab, text="Opponents")
        notebook.add(read_only_tab, text="Completion / rewards (read-only)")

        race_tab.columnconfigure(1, weight=1)
        headers = ("Slot", "Track", "Laps / attempts", "Traffic %", "Config")
        for column, label in enumerate(headers):
            ttk.Label(race_tab, text=label).grid(row=0, column=column, sticky="w", padx=5, pady=5)
        track_values = [f"0x{code:02X} — {definition.name}" for code, definition in sorted(self.data.tracks.items())]
        for row, config_index in enumerate(self.event.race_config_indices, 1):
            config = self.data.race_configuration(config_index)
            ttk.Label(race_tab, text=str(row)).grid(row=row, column=0, sticky="w", padx=5, pady=3)
            track_var = tk.StringVar(value=f"0x{config.track_code:02X} — {self.data.track_name(config.track_code)}")
            self.track_vars.append(track_var)
            ttk.Combobox(race_tab, textvariable=track_var, values=track_values, state="readonly").grid(
                row=row, column=1, sticky="ew", padx=5, pady=3
            )
            lap_var = tk.StringVar(value=str(config.lap_count))
            self.lap_vars.append(lap_var)
            ttk.Spinbox(race_tab, textvariable=lap_var, from_=1, to=15, width=8).grid(
                row=row, column=2, sticky="w", padx=5, pady=3
            )
            traffic_var = tk.StringVar(value=str(config.traffic_density_percent))
            self.traffic_vars.append(traffic_var)
            ttk.Spinbox(race_tab, textvariable=traffic_var, from_=0, to=100, width=8).grid(
                row=row, column=3, sticky="w", padx=5, pady=3
            )
            ttk.Label(race_tab, text=f"#{config_index} [{config.raw_hex}]").grid(
                row=row, column=4, sticky="w", padx=5, pady=3
            )
        race_consumers = race_configuration_consumers(self.data)
        shared_races = sorted({
            other
            for index in self.event.race_config_indices
            for other, _slot in race_consumers[index]
            if other != self.event.number
        })
        ttk.Checkbutton(
            race_tab,
            text=(
                "Allow edits to race configs shared with event(s) " + ", ".join(map(str, shared_races))
                if shared_races else "No race configs are shared with another event"
            ),
            variable=self.allow_shared_race_var,
            state="normal" if shared_races else "disabled",
        ).grid(row=max(1, len(self.event.race_config_indices) + 1), column=0, columnspan=5, sticky="w", padx=5, pady=8)

        eligibility_tab.columnconfigure(1, weight=1)
        elig_consumers = eligibility_entry_consumers(self.data)
        known_car_indices = sorted(set(self.data.cars) | {entry.car_index for entry in self.data.eligibility_entries})
        car_values = [self._car_display(index) for index in known_car_indices]
        ttk.Label(eligibility_tab, text="Slot").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        ttk.Label(eligibility_tab, text="Eligible car").grid(row=0, column=1, sticky="w", padx=5, pady=5)
        ttk.Label(eligibility_tab, text="Table sharing").grid(row=0, column=2, sticky="w", padx=5, pady=5)
        for row, index in enumerate(self.event.eligibility_indices, 1):
            entry = self.data.eligibility_entries[index]
            var = tk.StringVar(value=self._car_display(entry.car_index))
            self.eligibility_vars.append(var)
            ttk.Label(eligibility_tab, text=str(row)).grid(row=row, column=0, sticky="w", padx=5, pady=3)
            ttk.Combobox(eligibility_tab, textvariable=var, values=car_values).grid(
                row=row, column=1, sticky="ew", padx=5, pady=3
            )
            ttk.Label(eligibility_tab, text=f"entry {index}; events {list(elig_consumers[index])}").grid(
                row=row, column=2, sticky="w", padx=5, pady=3
            )
        ttk.Checkbutton(
            eligibility_tab,
            text="Allow edits to entries shared with other Hot Pursuit events",
            variable=self.allow_shared_eligibility_var,
        ).grid(row=max(1, len(self.event.eligibility_indices) + 1), column=0, columnspan=3, sticky="w", padx=5, pady=8)

        opponent_tab.columnconfigure(1, weight=1)
        opp_consumers = opponent_entry_consumers(self.data)
        opponent_indices = sorted(set(self.data.cars) | {entry.car_id for entry in self.data.opponents})
        opponent_car_values = [self._car_display(index) for index in opponent_indices]
        for column, label in enumerate(("Slot", "Car", "Skin", "AI 0-9", "Table sharing")):
            ttk.Label(opponent_tab, text=label).grid(row=0, column=column, sticky="w", padx=5, pady=5)
        for row, index in enumerate(self.event.opponent_indices, 1):
            entry = self.data.opponents[index]
            car_var = tk.StringVar(value=self._car_display(entry.car_id))
            skin_var = tk.StringVar(value=str(entry.skin_id))
            ai_var = tk.StringVar(value=str(entry.difficulty))
            self.opponent_car_vars.append(car_var)
            self.opponent_skin_vars.append(skin_var)
            self.opponent_ai_vars.append(ai_var)
            ttk.Label(opponent_tab, text=str(row)).grid(row=row, column=0, sticky="w", padx=5, pady=3)
            ttk.Combobox(opponent_tab, textvariable=car_var, values=opponent_car_values).grid(
                row=row, column=1, sticky="ew", padx=5, pady=3
            )
            ttk.Spinbox(opponent_tab, textvariable=skin_var, from_=0, to=255, width=8).grid(
                row=row, column=2, sticky="w", padx=5, pady=3
            )
            ttk.Spinbox(opponent_tab, textvariable=ai_var, from_=0, to=9, width=8).grid(
                row=row, column=3, sticky="w", padx=5, pady=3
            )
            ttk.Label(opponent_tab, text=f"entry {index}; refs {list(opp_consumers[index])}").grid(
                row=row, column=4, sticky="w", padx=5, pady=3
            )
        ttk.Checkbutton(
            opponent_tab,
            text="Allow edits to entries shared with other Hot Pursuit events",
            variable=self.allow_shared_opponent_var,
        ).grid(row=max(1, len(self.event.opponent_indices) + 1), column=0, columnspan=5, sticky="w", padx=5, pady=8)

        read_only_tab.rowconfigure(0, weight=1)
        read_only_tab.columnconfigure(0, weight=1)
        text = tk.Text(read_only_tab, wrap="word", font=("Consolas", 9))
        text.grid(row=0, column=0, sticky="nsew")
        rules = completion_rules_for_event(self.data, self.event.number)
        lines = [
            "Completion/progression rows are read-only in this first Hot Pursuit pass.",
            "Some events have multiple rows, so reusing Championship's single-rule editor would be unsafe.",
            "",
            "Completion rows:",
        ]
        lines.extend(
            f"  #{rule.index} @0x{rule.decoded_offset:08X}: {rule.description}"
            for rule in rules
        )
        lines.extend(["", "Reward rows:"])
        for index in self.event.reward_indices:
            reward = self.data.reward_rules[index]
            lines.append(f"  #{index} @0x{reward.decoded_offset:08X}: {self.data.reward_description(reward)}")
        if not self.event.reward_indices:
            lines.append("  None")
        text.insert("1.0", "\n".join(lines))
        text.configure(state="disabled")

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 8))
        buttons.columnconfigure(0, weight=1)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=1, padx=5)
        ttk.Button(buttons, text="Save verified event edit", command=self._save).grid(row=0, column=2, padx=5)

    def _save(self) -> None:
        try:
            track_codes = tuple(int(var.get().split("—", 1)[0].strip(), 16) for var in self.track_vars)
            lap_counts = tuple(int(var.get()) for var in self.lap_vars)
            traffic = tuple(int(var.get()) for var in self.traffic_vars)
            eligibility = tuple(self._parse_prefixed_int(var.get()) for var in self.eligibility_vars)
            opponent_cars = tuple(self._parse_prefixed_int(var.get()) for var in self.opponent_car_vars)
            opponent_skins = tuple(int(var.get()) for var in self.opponent_skin_vars)
            opponent_ai = tuple(int(var.get()) for var in self.opponent_ai_vars)
            request = ChampionshipEventEditRequest(
                event_number=self.event.number,
                expected_decoded_sha256=decoded_sha256_for_pair(self.pair),
                internal_name=self.internal_name_var.get(),
                event_type_code=self._parse_prefixed_int(self.event_type_var.get()),
                class_tier=int(self.class_var.get()),
                track_codes=track_codes,
                lap_counts=lap_counts,
                traffic_density_percents=traffic,
                eligibility_car_indices=eligibility,
                allow_shared_eligibility_write=self.allow_shared_eligibility_var.get(),
                opponent_car_indices=opponent_cars if self.event.opponent_count else None,
                opponent_skin_ids=opponent_skins if self.event.opponent_count else None,
                opponent_difficulties=opponent_ai if self.event.opponent_count else None,
                allow_shared_opponent_write=self.allow_shared_opponent_var.get(),
                note="Structured Hot Pursuit event-tree edit",
            )
            result = apply_hot_pursuit_event_edit(
                self.pair,
                request,
                globalb_path=self.globalb_path,
                allow_shared_race_config_write=self.allow_shared_race_var.get(),
            )
        except Exception as exc:
            messagebox.showerror("Hot Pursuit event save failed", str(exc), parent=self)
            return
        messagebox.showinfo(
            "Hot Pursuit event saved",
            f"Saved {len(result.changes)} verified field change(s).\n\n"
            f"FRONTB.BUN and FRONTB.LZC remain synchronized.",
            parent=self,
        )
        self.on_saved(result)
        self.destroy()


class HotPursuitRandomizerDialog(tk.Toplevel if tk else object):
    def __init__(self, master, *, pair: FrontbPair, globalb_path: Optional[Path], on_saved: Callable[[object], None]):
        super().__init__(master)
        self.pair = pair
        self.globalb_path = globalb_path
        self.on_saved = on_saved
        self.title("Hot Pursuit Randomizer Creator — Phase 1")
        self.geometry("700x520")
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.seed_var = tk.StringVar(value=f"HP-{random.randint(100000, 999999)}")
        self.track_var = tk.BooleanVar(value=True)
        self.lap_var = tk.BooleanVar(value=False)
        self.traffic_var = tk.BooleanVar(value=True)
        self.eligibility_var = tk.BooleanVar(value=True)
        self.opponents_var = tk.BooleanVar(value=True)
        self.ai_var = tk.BooleanVar(value=True)
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        intro = ttk.LabelFrame(self, text="Safe first-pass randomizer")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        ttk.Label(
            intro,
            text=(
                "Randomizes existing Hot Pursuit records without changing the 32-event tree, event types, race counts, "
                "completion/progression rules, rewards, or table sizes. Shared race configs and table entries are written once."
            ),
            wraplength=650,
            justify="left",
        ).pack(fill="x", padx=8, pady=8)
        form = ttk.Frame(self)
        form.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Seed").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        ttk.Entry(form, textvariable=self.seed_var).grid(row=0, column=1, sticky="ew", padx=5, pady=5)
        checks = (
            ("Shuffle tracks within proven event-type/shared-config groups", self.track_var),
            ("Shuffle laps / attempts within matching groups (experimental)", self.lap_var),
            ("Shuffle existing traffic-density values", self.traffic_var),
            ("Shuffle existing eligibility car IDs within consumer-class groups", self.eligibility_var),
            ("Shuffle existing opponent car/skin tuples within consumer-class groups", self.opponents_var),
            ("Randomize opponent AI difficulty to 5–9", self.ai_var),
        )
        for row, (label, variable) in enumerate(checks, 1):
            ttk.Checkbutton(form, text=label, variable=variable).grid(
                row=row, column=0, columnspan=2, sticky="w", padx=5, pady=5
            )
        warning = ttk.LabelFrame(self, text="Intentionally preserved")
        warning.grid(row=2, column=0, sticky="ew", padx=8, pady=8)
        ttk.Label(
            warning,
            text=(
                "Event types 0–6, class tiers, completion/progression rows, rewards, localization IDs, event/race counts, "
                "and every table range remain unchanged. Event-type shuffling and reward/progression randomization need their own in-game research."
            ),
            wraplength=650,
            justify="left",
        ).pack(fill="x", padx=8, pady=8)
        buttons = ttk.Frame(self)
        buttons.grid(row=3, column=0, sticky="ew", padx=8, pady=8)
        buttons.columnconfigure(0, weight=1)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=1, padx=5)
        ttk.Button(buttons, text="Create randomized Hot Pursuit tree", command=self._apply).grid(row=0, column=2, padx=5)

    def _apply(self) -> None:
        try:
            options = HotPursuitRandomizerOptions(
                seed=self.seed_var.get().strip(),
                randomize_tracks=self.track_var.get(),
                randomize_laps_or_attempts=self.lap_var.get(),
                randomize_traffic_density=self.traffic_var.get(),
                randomize_eligibility=self.eligibility_var.get(),
                randomize_opponents=self.opponents_var.get(),
                randomize_ai_difficulty=self.ai_var.get(),
            )
            result = apply_hot_pursuit_randomizer(self.pair, options, globalb_path=self.globalb_path)
        except Exception as exc:
            messagebox.showerror("Hot Pursuit randomizer failed", str(exc), parent=self)
            return
        messagebox.showinfo(
            "Hot Pursuit randomizer saved",
            f"Seed: {result.seed}\n"
            f"Race configs changed: {result.race_config_change_count}\n"
            f"Eligibility entries changed: {result.eligibility_change_count}\n"
            f"Opponent entries changed: {result.opponent_change_count}\n"
            f"Changed bytes: {result.total_byte_change_count}\n\n"
            "Use the existing Fast Test ISO update workflow to test it.",
            parent=self,
        )
        self.on_saved(result)
        self.destroy()


class HotPursuitEventExplorerFrame(ttk.Frame if ttk else object):
    """Main Hot Pursuit event-tree tab."""

    def __init__(
        self,
        master,
        *,
        log: Callable[[str], None],
        get_active_extracted_root: Callable[[], Optional[Path]],
        run_background: Optional[Callable[[str, Callable[[], None]], None]] = None,
    ):
        if ttk is None:  # pragma: no cover
            raise RuntimeError("Tkinter is unavailable")
        super().__init__(master)
        self.log = log
        self.get_active_extracted_root = get_active_extracted_root
        self.run_background = run_background
        root = self.winfo_toplevel()
        self._ui_dispatch = getattr(root, "post_ui", None)
        self.pair: Optional[FrontbPair] = None
        self.data: Optional[ChampionshipData] = None
        self.globalb_path: Optional[Path] = None
        self.language_path: Optional[Path] = None
        self.language_data: Optional[FrontendLanguageData] = None
        self._load_in_progress = False
        self._loaded_key = None
        self._build_ui()

    def _post_ui(self, callback: Callable[[], None]) -> None:
        if self._ui_dispatch is not None:
            self._ui_dispatch(callback)
        else:
            self.after(0, callback)

    def _build_ui(self) -> None:
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)
        intro = ttk.LabelFrame(self, text="Hot Pursuit Event Tree — 32-event campaign editor and randomizer")
        intro.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        ttk.Label(
            intro,
            text=(
                "Loads the sibling Hot Pursuit container from FRONTB, separate from Championship. The first pass exposes "
                "confirmed event/race fields, same-size eligibility and opponent editing, and a seeded structure-preserving randomizer."
            ),
            wraplength=1180,
            justify="left",
        ).pack(fill="x", padx=8, pady=6)

        toolbar = ttk.Frame(self)
        toolbar.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))
        toolbar.columnconfigure(5, weight=1)
        ttk.Button(toolbar, text="Refresh Hot Pursuit tree", command=self.load_active_workspace).grid(row=0, column=0, padx=4)
        self.edit_button = ttk.Button(toolbar, text="Edit selected event", command=self._edit_selected, state="disabled")
        self.edit_button.grid(row=0, column=1, padx=4)
        self.randomizer_button = ttk.Button(
            toolbar, text="Hot Pursuit Randomizer", command=self._open_randomizer, state="disabled"
        )
        self.randomizer_button.grid(row=0, column=2, padx=4)
        self.export_button = ttk.Button(toolbar, text="Export event report...", command=self._export, state="disabled")
        self.export_button.grid(row=0, column=3, padx=4)
        self.status_var = tk.StringVar(value="Open/unpack an HP2 workspace, then select this tab.")
        ttk.Label(toolbar, textvariable=self.status_var, anchor="w").grid(row=0, column=5, sticky="ew", padx=(12, 0))

        pane = ttk.PanedWindow(self, orient="vertical")
        pane.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))
        table_frame = ttk.Frame(pane)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = (
            "number", "title", "internal", "type", "class", "tracks", "laps", "traffic",
            "completion", "eligibility", "opponents", "rewards", "offset",
        )
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        widths = {
            "number": 45, "title": 190, "internal": 240, "type": 180, "class": 55,
            "tracks": 280, "laps": 90, "traffic": 110, "completion": 260,
            "eligibility": 260, "opponents": 300, "rewards": 260, "offset": 120,
        }
        labels = {
            "number": "#", "title": "Visible title", "internal": "Internal label", "type": "Event type",
            "class": "Class", "tracks": "Track(s)", "laps": "Laps / attempts", "traffic": "Traffic %",
            "completion": "Completion / progression rows", "eligibility": "Eligible cars",
            "opponents": "Opponents", "rewards": "Rewards", "offset": "Record offset",
        }
        for key in columns:
            self.tree.heading(key, text=labels[key])
            self.tree.column(key, width=widths[key], stretch=key not in {"number", "class", "offset"})
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._show_details)
        self.tree.bind("<Double-1>", lambda _event: self._edit_selected())
        pane.add(table_frame, weight=5)

        detail_frame = ttk.LabelFrame(pane, text="Selected event evidence")
        detail_frame.rowconfigure(0, weight=1)
        detail_frame.columnconfigure(0, weight=1)
        self.details = tk.Text(detail_frame, wrap="word", height=10, font=("Consolas", 9))
        self.details.grid(row=0, column=0, sticky="nsew")
        pane.add(detail_frame, weight=2)

    def on_tab_activated(self) -> None:
        self.load_active_workspace()

    def open_candidate(self, path: Path) -> None:
        path = Path(path)
        upper = path.name.upper()
        if upper in {"FRONTB.BUN", "FRONTB.LZC"}:
            self.pair = resolve_frontb_pair(path)
            self._load_from_current_sources()
        elif upper.startswith("FE_") and upper.endswith(".BIN"):
            self.language_path = path
            self.language_data = parse_frontend_language_file(path)
            if self.data:
                self._populate()

    def load_active_workspace(self) -> None:
        root = self.get_active_extracted_root()
        if not root:
            self.status_var.set("No active extracted workspace.")
            return
        root = Path(root)
        pair = discover_frontb_pair(root)
        if not pair.source_path:
            self.status_var.set("FRONTB.BUN/LZC was not found in the workspace.")
            return
        globalb = discover_globalb(root)
        language = discover_frontend_language(root)
        key = (
            str(pair.source_path),
            pair.source_path.stat().st_mtime_ns if pair.source_path.exists() else 0,
            str(globalb or ""),
            str(language or ""),
        )
        if key == self._loaded_key and self.data:
            return
        self.pair = pair
        self.globalb_path = globalb
        self.language_path = language
        self._load_from_current_sources(key=key)

    def _load_from_current_sources(self, key=None) -> None:
        if self._load_in_progress or not self.pair:
            return
        self._load_in_progress = True
        self.status_var.set("Decoding Hot Pursuit FRONTB container...")

        def task():
            try:
                decoded, _bun, _lzc = _pair_decoded_bytes(self.pair)
                tracks = parse_globalb_track_catalog(self.globalb_path) if self.globalb_path else None
                cars = parse_globalb_car_catalog(self.globalb_path)
                data = parse_hot_pursuit_bytes(
                    decoded,
                    source_path=str(self.pair.source_path),
                    compressed=bool(self.pair.lzc_path),
                    tracks=tracks,
                    cars=cars,
                )
                language_data = parse_frontend_language_file(self.language_path) if self.language_path and self.language_path.is_file() else None
                error = None
            except Exception as exc:
                data = None
                language_data = None
                error = exc

            def finish():
                self._load_in_progress = False
                if error is not None:
                    self.status_var.set(f"Hot Pursuit decode failed: {error}")
                    self.log(f"Hot Pursuit decode failed: {error}")
                    return
                self.data = data
                self.language_data = language_data
                self._loaded_key = key
                self._populate()
                self.status_var.set(
                    f"Loaded {len(data.events)} Hot Pursuit events, {len(data.race_configurations)} race configs, "
                    f"{len(data.completion_rules)} completion rows, {len(data.reward_rules)} rewards."
                )
                self.log(self.status_var.get())
                self.edit_button.configure(state="normal")
                self.randomizer_button.configure(state="normal")
                self.export_button.configure(state="normal")

            self._post_ui(finish)

        if self.run_background:
            self.run_background("Decode Hot Pursuit event tree", task)
        else:
            task()

    def _title(self, event) -> str:
        if self.language_data:
            return self.language_data.text(event.title_string_id, "")
        return ""

    def _populate(self) -> None:
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        if not self.data:
            return
        for event in self.data.events:
            races = [self.data.race_configuration(index) for index in event.race_config_indices]
            tracks = " | ".join(
                f"0x{race.track_code:02X} {self.data.track_name(race.track_code)}" for race in races
            )
            laps = "/".join(str(race.lap_count) for race in races)
            traffic = "/".join(str(race.traffic_density_percent) for race in races)
            rules = completion_rules_for_event(self.data, event.number)
            completion = " | ".join(rule.description for rule in rules)
            eligibility = ", ".join(
                self.data.car_name(self.data.eligibility_entries[index].car_index)
                for index in event.eligibility_indices
            ) or "None"
            opponents = ", ".join(
                f"{self.data.car_name(self.data.opponents[index].car_id)} "
                f"(skin {self.data.opponents[index].skin_id}, AI {self.data.opponents[index].difficulty})"
                for index in event.opponent_indices
            ) or "None"
            rewards = " | ".join(
                self.data.reward_description(self.data.reward_rules[index])
                for index in event.reward_indices
            ) or "None"
            self.tree.insert(
                "",
                "end",
                iid=f"hp_event_{event.number}",
                values=(
                    event.number,
                    self._title(event),
                    event.internal_name,
                    event.event_type_name,
                    event.class_tier,
                    tracks,
                    laps,
                    traffic,
                    completion,
                    eligibility,
                    opponents,
                    rewards,
                    f"0x{event.record_offset:08X}",
                ),
            )
        if self.data.events:
            first = f"hp_event_{self.data.events[0].number}"
            self.tree.selection_set(first)
            self.tree.focus(first)
            self._show_details()

    def _selected_number(self) -> Optional[int]:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0].rsplit("_", 1)[1])
        except Exception:
            return None

    def _show_details(self, _event=None) -> None:
        number = self._selected_number()
        if not number or not self.data:
            return
        event = self.data.event(number)
        lines = [
            f"Hot Pursuit Event {event.number}",
            f"Visible title: {self._title(event) or '(FE_ENGLISH not loaded)'}",
            f"Internal label: {event.internal_name}",
            f"Type: {event.event_type_code} — {event.event_type_name}",
            f"Class tier: {event.class_tier}",
            f"Record offset: 0x{event.record_offset:08X}",
            f"Title ID: 0x{event.title_string_id:08X}",
            f"Description ID: 0x{event.description_string_id:08X}",
            "",
            "Race configurations:",
        ]
        race_consumers = race_configuration_consumers(self.data)
        for slot, index in enumerate(event.race_config_indices, 1):
            race = self.data.race_configuration(index)
            lines.append(
                f"  Slot {slot}: cfg {index} @0x{race.decoded_offset:08X} [{race.raw_hex}] — "
                f"{self.data.track_name(race.track_code)}, laps/attempts {race.lap_count}, "
                f"traffic {race.traffic_density_percent}%; consumers {list(race_consumers[index])}"
            )
        lines.extend(["", "Completion / progression rows:"])
        for rule in completion_rules_for_event(self.data, event.number):
            lines.append(f"  #{rule.index} @0x{rule.decoded_offset:08X}: {rule.description}")
        lines.extend(["", f"Eligibility indices: {list(event.eligibility_indices)}", f"Opponent indices: {list(event.opponent_indices)}", f"Reward indices: {list(event.reward_indices)}"])
        self.details.delete("1.0", "end")
        self.details.insert("1.0", "\n".join(lines))

    def _edit_selected(self) -> None:
        number = self._selected_number()
        if not number or not self.data or not self.pair:
            messagebox.showinfo("Hot Pursuit event", "Select a decoded event first.")
            return
        HotPursuitEventEditorDialog(
            self,
            data=self.data,
            event_number=number,
            pair=self.pair,
            globalb_path=self.globalb_path,
            on_saved=self._saved,
        )

    def _open_randomizer(self) -> None:
        if not self.data or not self.pair:
            messagebox.showinfo("Hot Pursuit randomizer", "Wait for the event tree to finish loading.")
            return
        HotPursuitRandomizerDialog(
            self,
            pair=self.pair,
            globalb_path=self.globalb_path,
            on_saved=self._randomized,
        )

    def _saved(self, result) -> None:
        self.log(f"Hot Pursuit Event {result.event_number} saved with {len(result.changes)} verified change(s).")
        self._loaded_key = None
        self.load_active_workspace()

    def _randomized(self, result) -> None:
        self.log(
            f"Hot Pursuit Randomizer seed {result.seed}: {result.race_config_change_count} race configs, "
            f"{result.eligibility_change_count} eligibility entries, {result.opponent_change_count} opponent entries."
        )
        self._loaded_key = None
        self.load_active_workspace()

    def _export(self) -> None:
        if not self.data:
            return
        path = filedialog.asksaveasfilename(
            title="Export Hot Pursuit event report",
            defaultextension=".json",
            filetypes=(("JSON", "*.json"), ("All files", "*.*")),
            initialfile="Hot_Pursuit_Event_Tree.json",
        )
        if not path:
            return
        payload = {
            "campaign": "Hot Pursuit",
            "source": self.data.source_path,
            "container_offset": self.data.container_offset,
            "container_size": self.data.container_size,
            "counts": {
                "events": len(self.data.events),
                "race_configurations": len(self.data.race_configurations),
                "completion_rules": len(self.data.completion_rules),
                "eligibility_entries": len(self.data.eligibility_entries),
                "reward_rules": len(self.data.reward_rules),
                "opponents": len(self.data.opponents),
            },
            "events": [],
        }
        for event in self.data.events:
            item = asdict(event)
            item["visible_title"] = self._title(event)
            item["event_type_name"] = event.event_type_name
            item["completion_rules"] = [asdict(rule) for rule in completion_rules_for_event(self.data, event.number)]
            item["tracks"] = [
                {
                    **asdict(self.data.race_configuration(index)),
                    "track_name": self.data.track_name(self.data.race_configuration(index).track_code),
                }
                for index in event.race_config_indices
            ]
            payload["events"].append(item)
        Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.status_var.set(f"Exported Hot Pursuit report: {path}")
