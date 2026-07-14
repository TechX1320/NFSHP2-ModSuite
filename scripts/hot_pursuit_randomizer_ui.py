#!/usr/bin/env python3
"""Tk creator for staged seeded Hot Pursuit randomizer plans."""
from __future__ import annotations

import secrets
from pathlib import Path
from typing import Callable, Optional

import tkinter as tk
from tkinter import messagebox, ttk

from championship_race_editor import ChampionshipData, EVENT_TYPE_NAMES, FrontbPair, decoded_sha256_for_pair
from hot_pursuit_randomizer import (
    AI_MODE_HARD,
    AI_MODE_MAXIMUM,
    AI_MODE_RETAIL,
    COMPLETION_MODE_HARDCORE,
    COMPLETION_MODE_PROGRESSIVE,
    RANDOMIZER_MODE_CURATED,
    RANDOMIZER_MODE_FAIR_CHAOS,
    RANDOMIZER_MODE_DONT_HOLD_BACK,
    RANDOMIZER_MODES,
    TRAFFIC_DENSITY_FULL,
    TRAFFIC_DENSITY_MODES,
    TRAFFIC_DENSITY_PRESETS,
    TRAFFIC_DENSITY_RETAIL,
    HotPursuitRandomizerOptions,
    HotPursuitRandomizerPlan,
    apply_hot_pursuit_randomizer_plan,
    generate_hot_pursuit_randomizer_plan,
)
from frontend_language import FrontendLanguageData
from randomizer_compatibility import (
    PATCH_LABELS,
    begin_required_patch_transaction,
    derive_workspace_from_frontb,
    inspect_required_patch_state,
    required_patch_groups_for_options,
)
from championship_reward_validation import (
    REWARD_SHUFFLE_BALANCED,
    REWARD_SHUFFLE_FULL,
    REWARD_SHUFFLE_MODES,
    REWARD_SHUFFLE_OFF,
)


class HotPursuitRandomizerDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        *,
        data: ChampionshipData,
        pair: FrontbPair,
        globalb_path: Optional[Path],
        language_path: Path,
        language_data: FrontendLanguageData,
        run_background: Optional[Callable[[str, Callable[[], None]], None]],
        log: Callable[[str], None],
        on_saved: Callable[[object], None],
        workspace_path: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.data = data
        self.pair = pair
        self.globalb_path = globalb_path
        self.language_path = Path(language_path)
        self.language_data = language_data
        self.run_background = run_background
        self.log = log
        self.on_saved = on_saved
        self.workspace_path = Path(workspace_path) if workspace_path else derive_workspace_from_frontb(pair.lzc_path)
        self._ui_dispatch = getattr(parent.winfo_toplevel(), "post_ui", None)
        self.expected_frontb_sha = decoded_sha256_for_pair(pair)
        self.expected_language_sha = language_data.sha256
        self.plan: Optional[HotPursuitRandomizerPlan] = None

        self.title("Hot Pursuit Randomizer Creator")
        self.geometry("1500x850")
        self.minsize(1120, 700)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_ui()
        self.after_idle(self._center)
        self.grab_set()

    def _post_ui(self, callback: Callable[[], None]) -> None:
        if self._ui_dispatch:
            self._ui_dispatch(callback)
        else:
            self.after(0, callback)

    def _center(self) -> None:
        try:
            self.update_idletasks()
            parent = self.master.winfo_toplevel()
            width, height = self.winfo_width(), self.winfo_height()
            x = max(0, parent.winfo_rootx() + (parent.winfo_width() - width) // 2)
            y = max(0, parent.winfo_rooty() + (parent.winfo_height() - height) // 2)
            self.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)

        intro = ttk.LabelFrame(self, text="Seeded Hot Pursuit creator — staged preview")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        intro.columnconfigure(0, weight=1)
        ttk.Label(
            intro,
            text=(
                "Generate a reproducible 32-event campaign, inspect every planned change, then save FRONTB and FE_ENGLISH once. "
                "Class tiers, event order, the original unlock graph, localization IDs, reward-slot counts, and time-trial targets remain fixed. "
                "Fair Chaos keeps unrestricted car pools but draws every opponent from that event's player-selectable cars; "
                "Don't Hold Back removes that fairness guard while retaining structural event safety checks."
            ),
            wraplength=1200,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        options = ttk.LabelFrame(self, text="Randomizer options")
        options.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        for column in range(8):
            options.columnconfigure(column, weight=1 if column in {1, 3, 5} else 0)

        ttk.Label(options, text="Seed").grid(row=0, column=0, sticky="w", padx=6, pady=5)
        self.seed_var = tk.StringVar(value="NFSHP2-HOT-PURSUIT")
        ttk.Entry(options, textvariable=self.seed_var).grid(row=0, column=1, sticky="ew", padx=6, pady=5)
        ttk.Button(options, text="Random seed", command=self._random_seed).grid(row=0, column=2, padx=6, pady=5)

        ttk.Label(options, text="Completion").grid(row=0, column=3, sticky="e", padx=6, pady=5)
        self.completion_var = tk.StringVar(value=COMPLETION_MODE_PROGRESSIVE)
        ttk.Combobox(
            options,
            textvariable=self.completion_var,
            values=(COMPLETION_MODE_PROGRESSIVE, COMPLETION_MODE_HARDCORE),
            state="readonly",
            width=26,
        ).grid(row=0, column=4, sticky="ew", padx=6, pady=5)

        ttk.Label(options, text="Opponent AI").grid(row=0, column=5, sticky="e", padx=6, pady=5)
        self.ai_var = tk.StringVar(value=AI_MODE_HARD)
        ttk.Combobox(
            options,
            textvariable=self.ai_var,
            values=(AI_MODE_RETAIL, AI_MODE_HARD, AI_MODE_MAXIMUM),
            state="readonly",
            width=29,
        ).grid(row=0, column=6, sticky="ew", padx=6, pady=5)

        ttk.Label(options, text="Car logic").grid(row=1, column=0, sticky="w", padx=6, pady=5)
        self.randomizer_mode_var = tk.StringVar(value=RANDOMIZER_MODE_CURATED)
        self.randomizer_mode_combo = ttk.Combobox(
            options, textvariable=self.randomizer_mode_var, values=RANDOMIZER_MODES, state="readonly", width=40
        )
        self.randomizer_mode_combo.grid(row=1, column=1, columnspan=3, sticky="ew", padx=6, pady=5)
        self.nfs_editions_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options, text="Include NFS Edition cars", variable=self.nfs_editions_var, command=self._update_car_mode_note
        ).grid(row=1, column=4, columnspan=2, sticky="w", padx=6, pady=5)
        self.traffic_cars_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options, text="Include traffic cars", variable=self.traffic_cars_var, command=self._update_car_mode_note
        ).grid(row=1, column=6, columnspan=2, sticky="w", padx=6, pady=5)
        self.randomizer_mode_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_car_mode_note())

        self.types_var = tk.BooleanVar(value=True)
        self.tracks_var = tk.BooleanVar(value=True)
        self.laps_var = tk.BooleanVar(value=True)
        self.eligibility_var = tk.BooleanVar(value=True)
        self.opponents_var = tk.BooleanVar(value=True)
        self.text_var = tk.BooleanVar(value=True)
        self.internal_var = tk.BooleanVar(value=True)
        checks = (
            ("Event types", self.types_var),
            ("Tracks", self.tracks_var),
            ("Laps", self.laps_var),
            ("Eligible cars", self.eligibility_var),
            ("Opponents", self.opponents_var),
            ("Titles/descriptions", self.text_var),
            ("Internal labels", self.internal_var),
        )
        for index, (label, variable) in enumerate(checks):
            command = self._update_car_mode_note if variable in (self.eligibility_var, self.opponents_var) else None
            ttk.Checkbutton(options, text=label, variable=variable, command=command).grid(
                row=2 + index // 4, column=(index % 4) * 2, columnspan=2, sticky="w", padx=6, pady=3
            )

        self.car_mode_note_var = tk.StringVar()
        ttk.Label(options, textvariable=self.car_mode_note_var, wraplength=1180, justify="left").grid(
            row=4, column=0, columnspan=8, sticky="w", padx=6, pady=(4, 2)
        )
        self._update_car_mode_note()

        self.car_rewrite_var = tk.StringVar(
            value="Car-table verification: generate a preview to see the exact eligibility/opponent records that will change."
        )
        ttk.Label(options, textvariable=self.car_rewrite_var, wraplength=1180, justify="left").grid(
            row=5, column=0, columnspan=8, sticky="w", padx=6, pady=(2, 4)
        )

        self.compatibility_var = tk.StringVar(value="Compatibility patches: none required for the current options.")
        ttk.Label(options, textvariable=self.compatibility_var, wraplength=1180, justify="left").grid(
            row=6, column=0, columnspan=8, sticky="w", padx=6, pady=(2, 4)
        )

        ttk.Label(options, text="Civilian traffic").grid(row=7, column=0, sticky="w", padx=6, pady=(8, 4))
        self.traffic_density_mode_var = tk.StringVar(value=TRAFFIC_DENSITY_RETAIL)
        ttk.Combobox(
            options,
            textvariable=self.traffic_density_mode_var,
            values=TRAFFIC_DENSITY_MODES,
            state="readonly",
            width=44,
        ).grid(row=7, column=1, columnspan=3, sticky="ew", padx=6, pady=(8, 4))
        ttk.Label(
            options,
            text="On-track NPC traffic. Confirmed presets: Off 0%, Minimum 33%, Moderate 67%, Maximum 100%.",
            wraplength=560,
            justify="left",
        ).grid(row=7, column=4, columnspan=4, sticky="w", padx=8, pady=(8, 4))

        from hot_pursuit_randomizer import audit_hot_pursuit_rewards
        self.reward_audit = audit_hot_pursuit_rewards(self.data)
        ttk.Label(options, text="Rewards").grid(row=8, column=0, sticky="w", padx=6, pady=(8, 4))
        self.reward_mode_var = tk.StringVar(value=REWARD_SHUFFLE_OFF)
        self.reward_mode_combo = ttk.Combobox(
            options, textvariable=self.reward_mode_var, values=REWARD_SHUFFLE_MODES, state="readonly", width=42
        )
        self.reward_mode_combo.grid(row=8, column=1, columnspan=3, sticky="ew", padx=6, pady=(8, 4))
        self.reward_audit_var = tk.StringVar(value=self.reward_audit.summary)
        ttk.Label(options, textvariable=self.reward_audit_var, wraplength=560, justify="left").grid(
            row=8, column=4, columnspan=4, sticky="w", padx=8, pady=(8, 4)
        )
        if not self.reward_audit.valid:
            self.reward_mode_combo.configure(state="disabled")

        controls = ttk.Frame(options)
        controls.grid(row=9, column=0, columnspan=8, sticky="ew", padx=6, pady=(8, 6))
        controls.columnconfigure(2, weight=1)
        self.generate_button = ttk.Button(controls, text="Generate staged preview", command=self._generate)
        self.generate_button.grid(row=0, column=0, padx=(0, 6))
        self.apply_button = ttk.Button(controls, text="Apply / save generated campaign", command=self._apply, state="disabled")
        self.apply_button.grid(row=0, column=1, padx=6)
        self.status_var = tk.StringVar(value="No campaign generated yet.")
        ttk.Label(controls, textvariable=self.status_var, anchor="w").grid(row=0, column=2, sticky="ew", padx=(12, 0))

        table_frame = ttk.LabelFrame(self, text="Generated campaign preview")
        table_frame.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("number", "title", "type", "tracks", "laps", "traffic", "completion", "eligible", "opponents", "reward")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        specs = (
            ("number", "#", 42),
            ("title", "Generated title", 200),
            ("type", "Event type", 130),
            ("tracks", "Race-slot tracks", 260),
            ("laps", "Laps", 70),
            ("traffic", "Traffic", 105),
            ("completion", "Completion", 150),
            ("eligible", "Eligible cars", 240),
            ("opponents", "Opponent cars", 240),
            ("reward", "Reward", 190),
        )
        for key, label, width in specs:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, stretch=key in {"title", "tracks"})
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        footer = ttk.Label(
            self,
            text=(
                "Lap counter: confirmed split field, 1–15 supported; clean Hot Pursuit maximum is 10. "
                "AI 9 is the highest clean value. Fair Chaos uses unrestricted cars while keeping opponents inside each event's player-selectable pool. "
                "Don't Hold Back removes that fairness guard, not structural event safeguards. "
                "Traffic and NFS Edition runtime dependencies are required and installed automatically when a generated campaign is applied. "
                "Eligible-car and opponent options rewrite the underlying FRONTB car-ID tables in both Curated and Don't Hold Back modes. "
                "Civilian traffic density uses the confirmed packed 0–100% field. Internal labels are cosmetic and do not control rosters. "
                "Reward shuffle preserves the exact Hot Pursuit reward-payload multiset and destination requirements."
            ),
            wraplength=1200,
            justify="left",
        )
        footer.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))
        self._update_compatibility_status()

    def _random_seed(self) -> None:
        self.seed_var.set(secrets.token_hex(6).upper())

    def _update_car_mode_note(self) -> None:
        mode = getattr(self, "randomizer_mode_var", tk.StringVar(value=RANDOMIZER_MODE_CURATED)).get()
        notes = []
        if mode == RANDOMIZER_MODE_DONT_HOLD_BACK:
            notes.append("Don't Hold Back: player and opponent car pools ignore Hot Pursuit class tiers independently; extreme mismatches can occur.")
        elif mode == RANDOMIZER_MODE_FAIR_CHAOS:
            if hasattr(self, "eligibility_var"):
                self.eligibility_var.set(True)
            if hasattr(self, "opponents_var"):
                self.opponents_var.set(True)
            notes.append("Fair Chaos requires Eligible cars and Opponents and keeps both enabled. Player choices are unrestricted, but every AI opponent is selected from the same cars offered to the player. Retail Events 31/32 use special selectors, so Fair Chaos materializes explicit car lists for those events before verification.")
        else:
            notes.append("Curated progression: normal and NFS Edition cars inherit their retail base-car tiers; traffic cars are treated as Class 2 (Corvette tier).")
        if getattr(self, "nfs_editions_var", tk.BooleanVar(value=False)).get():
            notes.append("NFS Edition IDs are enabled. When opponents are randomized, the required NFS Edition opponent patch will be installed automatically.")
        if getattr(self, "traffic_cars_var", tk.BooleanVar(value=False)).get():
            notes.append("Traffic IDs are enabled. The playable-traffic GLOBALB/SLUS, large-vehicle camera, and BUS handling patches will be installed automatically.")
        notes.append(
            "When Eligible cars or Opponents is checked, the randomizer rewrites the underlying car-ID tables; it does not only shuffle references. Internal labels have no effect on car selection."
        )
        self.car_mode_note_var.set("  ".join(notes))
        self._update_compatibility_status()

    def _update_compatibility_status(self) -> None:
        if not hasattr(self, "compatibility_var"):
            return
        try:
            options = self._randomizer_options()
            groups = required_patch_groups_for_options(options)
            if not groups:
                self.compatibility_var.set("Compatibility patches: none required for the current options.")
                return
            labels = ", ".join(PATCH_LABELS.get(group, group) for group in groups)
            if not self.workspace_path:
                self.compatibility_var.set(
                    "Compatibility patches REQUIRED: " + labels + ". The active workspace could not be resolved; applying will be blocked."
                )
                return
            state = inspect_required_patch_state(self.workspace_path, groups)
            prefix = "Compatibility patches REQUIRED: "
            self.compatibility_var.set(prefix + state.summary)
        except Exception as exc:
            self.compatibility_var.set(f"Compatibility patch check failed: {exc}")

    def _car_list_text(self, indices) -> str:
        names = [self.data.car_name(index) for index in indices]
        return f"{len(names)}: " + ", ".join(names) if names else "0"

    def _randomizer_options(self) -> HotPursuitRandomizerOptions:
        return HotPursuitRandomizerOptions(
            seed=self.seed_var.get(),
            randomize_event_types=self.types_var.get(),
            randomize_tracks=self.tracks_var.get(),
            randomize_laps=self.laps_var.get(),
            randomize_eligibility=self.eligibility_var.get(),
            randomize_opponents=self.opponents_var.get(),
            update_visible_text=self.text_var.get(),
            update_internal_labels=self.internal_var.get(),
            reward_shuffle_mode=self.reward_mode_var.get(),
            completion_mode=self.completion_var.get(),
            ai_mode=self.ai_var.get(),
            randomizer_mode=self.randomizer_mode_var.get(),
            include_nfs_editions=self.nfs_editions_var.get(),
            include_traffic_cars=self.traffic_cars_var.get(),
            traffic_density_mode=self.traffic_density_mode_var.get(),
        )

    @staticmethod
    def _completion_text(item) -> str:
        if item.new_completion_type == 2:
            minutes, remainder = divmod(item.new_completion_value, 60_000)
            seconds = remainder / 1000.0
            return f"Beat {minutes}:{seconds:06.3f}"
        return f"Finish {item.new_completion_value} or better"

    def _generate(self) -> None:
        try:
            self.plan = generate_hot_pursuit_randomizer_plan(self.data, self.language_data, self._randomizer_options())
            self.tree.delete(*self.tree.get_children())
            for item in self.plan.events:
                tracks = " | ".join(self.data.track_name(code) for code in item.new_tracks)
                if item.reward_index is None:
                    reward = "None"
                elif item.reward_source_event == item.event_number:
                    reward = item.reward_display
                else:
                    reward = f"{item.reward_display} (from E{item.reward_source_event:02d})"
                self.tree.insert(
                    "",
                    "end",
                    values=(
                        item.event_number,
                        item.title,
                        EVENT_TYPE_NAMES.get(item.new_type, str(item.new_type)),
                        tracks,
                        ", ".join(str(value) for value in item.new_laps),
                        ", ".join(f"{value}%" for value in item.new_traffic_density_percents),
                        self._completion_text(item),
                        self._car_list_text(item.eligible_car_indices),
                        self._car_list_text(item.opponent_car_indices),
                        reward,
                    ),
                )
            eligible_changed = sum(
                1 for index, _variant, car_id in self.plan.eligibility_entry_overrides
                if self.data.eligibility_entries[index].car_index != car_id
            )
            opponents_changed = sum(
                1 for index, car_id, skin_id, _difficulty in self.plan.opponent_preset_overrides
                if self.data.opponents[index].car_id != car_id or self.data.opponents[index].skin_id != skin_id
            )
            eligibility_summary = (
                f"{eligible_changed}/{len(self.plan.eligibility_entry_overrides)} eligibility entries differ"
                if self.plan.options.randomize_eligibility else "eligibility unchanged"
            )
            opponent_summary = (
                f"{opponents_changed}/{len(self.plan.opponent_preset_overrides)} opponent presets differ"
                if self.plan.options.randomize_opponents else "opponents unchanged"
            )
            self.car_rewrite_var.set(
                f"Car-table verification: {eligibility_summary}; {opponent_summary}. "
                "These are direct car-ID table writes and are re-parsed after saving."
            )
            self.status_var.set(
                f"Seed {self.plan.seed}: 32 events staged; mode={self.plan.options.randomizer_mode}; "
                f"NFS Editions={'on' if self.plan.options.include_nfs_editions else 'off'}; "
                f"traffic cars={'on' if self.plan.options.include_traffic_cars else 'off'}; "
                f"civilian traffic={self.plan.options.traffic_density_mode}; "
                f"rewards={self.plan.options.reward_shuffle_mode}. Nothing has been written. Review, then apply once."
            )
            self._update_compatibility_status()
            self.apply_button.configure(state="normal")
        except Exception as exc:
            self.plan = None
            self.apply_button.configure(state="disabled")
            messagebox.showerror("Randomizer preview failed", str(exc), parent=self)

    def _apply(self) -> None:
        if not self.plan:
            return
        warning = (
            f"Apply seed '{self.plan.seed}' to all 32 Hot Pursuit events?\n\n"
            "This writes FRONTB.LZC, regenerates FRONTB.BUN, and updates FE_ENGLISH.BIN once. "
            "The original event-unlock graph and class tiers remain unchanged. Backups and a full manifest are retained."
        )
        eligible_changed = sum(
            1 for index, _variant, car_id in self.plan.eligibility_entry_overrides
            if self.data.eligibility_entries[index].car_index != car_id
        )
        opponents_changed = sum(
            1 for index, car_id, skin_id, _difficulty in self.plan.opponent_preset_overrides
            if self.data.opponents[index].car_id != car_id or self.data.opponents[index].skin_id != skin_id
        )
        if self.plan.options.randomize_eligibility or self.plan.options.randomize_opponents:
            warning += (
                f"\n\nDirect car-table writes: {eligible_changed} eligibility entries and "
                f"{opponents_changed} opponent presets differ from the loaded campaign. "
                "Internal-label selection does not affect these writes."
            )
        if self.plan.options.reward_shuffle_mode != REWARD_SHUFFLE_OFF:
            warning += (
                f"\n\nReward shuffle passed the fixed-table safety audit. It preserves all {self.reward_audit.reward_record_count} retail payloads, "
                "each event's requirement, reward-slot counts, and the Hot Pursuit unlock graph."
            )
        if self.plan.options.randomizer_mode == RANDOMIZER_MODE_FAIR_CHAOS:
            warning += (
                "\n\nFair Chaos is enabled: player car pools ignore class tiers, but every opponent car is verified to be one of that event's player-selectable cars. The retail special selectors in Events 31/32 are replaced with explicit generated car lists for this mode."
            )
        elif self.plan.options.randomizer_mode == RANDOMIZER_MODE_DONT_HOLD_BACK:
            warning += (
                "\n\nDon't Hold Back is enabled: eligibility and opponent cars ignore class tiers independently. "
                "Structural event and track compatibility safeguards remain active."
            )
        if self.plan.options.traffic_density_mode != TRAFFIC_DENSITY_RETAIL:
            warning += (
                f"\n\nCivilian on-track traffic will use: {self.plan.options.traffic_density_mode}. "
                "This edits the confirmed per-race traffic-density percentage field."
            )
        required_groups = required_patch_groups_for_options(self.plan.options)
        if required_groups:
            labels = "\n- ".join(PATCH_LABELS.get(group, group) for group in required_groups)
            warning += (
                "\n\nThe following REQUIRED compatibility patches will be installed automatically as part of this save:"
                f"\n- {labels}"
                "\n\nGLOBALB.BUN, GLOBALB.LZC, and SLUS are verified transactionally. If the campaign save fails, these files are restored to their exact pre-save state."
            )
            if not self.workspace_path:
                messagebox.showerror(
                    "Active workspace required",
                    "The required compatibility patches cannot be applied because the active workspace could not be resolved.",
                    parent=self,
                )
                return
            patch_state = inspect_required_patch_state(self.workspace_path, required_groups)
            if not patch_state.can_apply:
                messagebox.showerror("Compatibility patch blocked", patch_state.summary, parent=self)
                return
        if not messagebox.askyesno("Apply randomized Hot Pursuit?", warning, parent=self):
            return
        self.generate_button.configure(state="disabled")
        self.apply_button.configure(state="disabled")

        def task() -> None:
            transaction = None
            try:
                compatibility_info = None
                if required_groups:
                    transaction = begin_required_patch_transaction(
                        self.workspace_path, required_groups, log=self.log
                    )
                    compatibility_info = transaction.manifest_info() if transaction else None
                result = apply_hot_pursuit_randomizer_plan(
                    self.pair,
                    self.language_path,
                    self.plan,
                    expected_frontb_sha256=self.expected_frontb_sha,
                    expected_language_sha256=self.expected_language_sha,
                    globalb_path=self.globalb_path,
                    compatibility_patch_info=compatibility_info,
                )
            except Exception as exc:
                if transaction is not None:
                    try:
                        transaction.rollback(log=self.log)
                    except Exception as rollback_exc:
                        exc = RuntimeError(f"{exc}\n\nCompatibility rollback also failed: {rollback_exc}")
                self._post_ui(lambda exc=exc: self._apply_failed(exc))
                return
            self._post_ui(lambda: self._finish_apply(result))

        try:
            if self.run_background:
                self.run_background("Apply Hot Pursuit randomizer + required compatibility patches", task)
            else:
                task()
        except Exception as exc:
            self._apply_failed(exc)

    def _apply_failed(self, exc: Exception) -> None:
        self.generate_button.configure(state="normal")
        self.apply_button.configure(state="normal")
        self._update_compatibility_status()
        messagebox.showerror("Randomizer save failed", str(exc), parent=self)

    def _finish_apply(self, result) -> None:
        self.log(
            f"Hot Pursuit Randomizer seed {result.seed} saved: {result.frontb_change_count} FRONTB write(s), "
            f"{result.language_change_count} language string(s); LZC/BUN synchronized"
        )
        self.on_saved(result)
        patch_text = ""
        if result.compatibility_patch_groups:
            patch_text = (
                "\nRequired compatibility patches: installed and verified\n"
                + "\n".join(f"- {PATCH_LABELS.get(group, group)}" for group in result.compatibility_patch_groups)
                + "\n"
            )
        messagebox.showinfo(
            "Hot Pursuit randomized",
            f"Applied seed {result.seed} to {result.event_count} events.\n\n"
            f"FRONTB changes: {result.frontb_change_count}\n"
            f"Language strings: {result.language_change_count}\n"
            f"{patch_text}\n"
            "Use Create ISO before launching PCSX2.",
            parent=self,
        )
        self.destroy()
