#!/usr/bin/env python3
"""Staged multi-event Championship completion-rule editor."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Dict, Optional

import tkinter as tk
from tkinter import messagebox, ttk

from frontend_language import FrontendLanguageData

from championship_race_editor import (
    ChampionshipBatchEditResult,
    ChampionshipCompletionBatchEdit,
    ChampionshipData,
    FrontbPair,
    apply_championship_completion_batch,
    build_hardcore_completion_edits,
    decoded_sha256_for_pair,
)

_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2})(?:\.(\d{1,3}))?\s*$")


def format_milliseconds(value: int) -> str:
    minutes, remainder = divmod(int(value), 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{minutes}:{seconds:02d}.{millis:03d}"


def parse_milliseconds(text: str) -> int:
    match = _TIME_RE.match(text or "")
    if not match:
        raise ValueError("Enter time as minute:second.millisecond, for example 12:10.000.")
    minutes = int(match.group(1) or 0)
    seconds = int(match.group(2))
    millis = int((match.group(3) or "0").ljust(3, "0"))
    if seconds >= 60:
        raise ValueError("Seconds must be between 00 and 59.")
    value = minutes * 60_000 + seconds * 1000 + millis
    if value < 1000:
        raise ValueError("Time must be at least 0:01.000.")
    return value


def ordinal_suffix(value: int) -> str:
    if 10 <= value % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")


def completion_display(condition_type: int, value: int) -> str:
    if condition_type == 1:
        return f"Finish {value}{ordinal_suffix(value)} or better"
    if condition_type == 2:
        return f"Beat {format_milliseconds(value)}"
    return f"Unknown type {condition_type}: {value}"


class ChampionshipBatchEditorFrame(ttk.Frame):
    """Stage many completion changes and write FRONTB once."""

    def __init__(
        self,
        master,
        *,
        run_background: Optional[Callable[[str, Callable[[], None]], None]],
        log: Callable[[str], None],
        on_saved: Callable[[ChampionshipBatchEditResult], None],
    ) -> None:
        super().__init__(master)
        self.run_background = run_background
        self.log = log
        self.on_saved = on_saved
        self._ui_dispatch = getattr(master.winfo_toplevel(), "post_ui", None)
        self.data: Optional[ChampionshipData] = None
        self.baseline_data: Optional[ChampionshipData] = None
        self.pair: Optional[FrontbPair] = None
        self.globalb_path: Optional[Path] = None
        self.language_data: Optional[FrontendLanguageData] = None
        self.expected_sha256 = ""
        self.staged: Dict[int, ChampionshipCompletionBatchEdit] = {}
        self._build_ui()

    def _post_ui(self, callback: Callable[[], None]) -> None:
        if self._ui_dispatch is not None:
            self._ui_dispatch(callback)
        else:
            self.after(0, callback)

    def _build_ui(self) -> None:
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)

        intro = ttk.LabelFrame(self, text="Staged campaign completion editor")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        intro.columnconfigure(0, weight=1)
        ttk.Label(
            intro,
            text=(
                "Stage changes across the 30 retail Championship events, review them in the table, then save once. "
                "The apply step decompresses FRONTB.LZC once, patches every staged rule, recompresses once, regenerates "
                "FRONTB.BUN, and verifies the synchronized pair. Nothing is written while changes are only staged."
            ),
            wraplength=1120,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=7, pady=6)

        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        controls.columnconfigure(5, weight=1)

        ttk.Label(controls, text="Hardcore timed-event reduction").grid(row=0, column=0, sticky="w")
        self.reduction_seconds_var = tk.StringVar(value="10")
        ttk.Spinbox(
            controls,
            from_=0,
            to=600,
            increment=1,
            textvariable=self.reduction_seconds_var,
            width=7,
        ).grid(row=0, column=1, padx=(5, 2))
        ttk.Label(controls, text="seconds").grid(row=0, column=2, sticky="w", padx=(0, 8))
        self.hardcore_button = ttk.Button(
            controls,
            text="Stage Hardcore Mode preset",
            command=self._stage_hardcore,
            state="disabled",
        )
        self.hardcore_button.grid(row=0, column=3, padx=4)
        self.clear_button = ttk.Button(controls, text="Clear staged changes", command=self.clear_staged, state="disabled")
        self.clear_button.grid(row=0, column=4, padx=4)
        self.pending_var = tk.StringVar(value="Load FRONTB to begin.")
        ttk.Label(controls, textvariable=self.pending_var, anchor="e").grid(row=0, column=5, sticky="ew", padx=(10, 0))

        pane = ttk.PanedWindow(self, orient="horizontal")
        pane.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))

        table_box = ttk.LabelFrame(pane, text="Retail Championship events — current vs staged")
        table_box.rowconfigure(0, weight=1)
        table_box.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table_box,
            columns=("number", "title", "type", "current", "staged", "status"),
            show="headings",
            selectmode="browse",
        )
        columns = (
            ("number", "#", 42),
            ("title", "Event", 240),
            ("type", "Event type", 160),
            ("current", "Current completion", 190),
            ("staged", "Staged completion", 190),
            ("status", "Status", 90),
        )
        for key, label, width in columns:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, stretch=key not in {"number", "status"})
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(table_box, orient="vertical", command=self.tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(table_box, orient="horizontal", command=self.tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selected_changed())
        self.tree.bind("<Double-1>", lambda _event: self._focus_selected_rule())
        pane.add(table_box, weight=5)

        editor = ttk.LabelFrame(pane, text="Stage selected event")
        editor.columnconfigure(1, weight=1)
        ttk.Label(editor, text="Event").grid(row=0, column=0, sticky="w", padx=7, pady=(10, 5))
        self.selected_event_var = tk.StringVar(value="No event selected")
        ttk.Label(editor, textvariable=self.selected_event_var, wraplength=360, justify="left").grid(
            row=0, column=1, sticky="ew", padx=7, pady=(10, 5)
        )
        ttk.Label(editor, text="Completion rule").grid(row=1, column=0, sticky="w", padx=7, pady=5)
        self.rule_var = tk.StringVar()
        rule_values = [f"Finish {place}{ordinal_suffix(place)} or better" for place in range(1, 9)] + ["Beat time"]
        self.rule_combo = ttk.Combobox(editor, textvariable=self.rule_var, values=rule_values, state="disabled")
        self.rule_combo.grid(row=1, column=1, sticky="ew", padx=7, pady=5)
        self.rule_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_time_state())

        ttk.Label(editor, text="Time target").grid(row=2, column=0, sticky="w", padx=7, pady=5)
        self.time_var = tk.StringVar(value="12:00.000")
        self.time_entry = ttk.Entry(editor, textvariable=self.time_var, state="disabled")
        self.time_entry.grid(row=2, column=1, sticky="ew", padx=7, pady=5)

        self.stage_selected_button = ttk.Button(
            editor, text="Stage selected event", command=self._stage_selected, state="disabled"
        )
        self.stage_selected_button.grid(row=3, column=0, columnspan=2, sticky="ew", padx=7, pady=(10, 4))
        self.unstage_selected_button = ttk.Button(
            editor, text="Remove selected staged change", command=self._unstage_selected, state="disabled"
        )
        self.unstage_selected_button.grid(row=4, column=0, columnspan=2, sticky="ew", padx=7, pady=4)

        ttk.Separator(editor, orient="horizontal").grid(row=5, column=0, columnspan=2, sticky="ew", padx=7, pady=10)
        self.apply_button = ttk.Button(
            editor,
            text="Apply / save all staged campaign changes",
            command=self._apply_staged,
            state="disabled",
        )
        self.apply_button.grid(row=6, column=0, columnspan=2, sticky="ew", padx=7, pady=4)
        ttk.Label(
            editor,
            text=(
                "Hardcore preset scope: Events 1–30 only. Position rules become Finish 1st. Time targets are reduced by "
                "the selected number of seconds from the clean .bak baseline when available, so reapplying is idempotent. "
                "Rewards and reward requirements are not changed."
            ),
            wraplength=380,
            justify="left",
        ).grid(row=7, column=0, columnspan=2, sticky="ew", padx=7, pady=(8, 10))
        pane.add(editor, weight=2)

    def load(
        self,
        data: ChampionshipData,
        pair: FrontbPair,
        globalb_path: Optional[Path],
        language_data: Optional[FrontendLanguageData] = None,
        baseline_data: Optional[ChampionshipData] = None,
    ) -> None:
        self.data = data
        self.baseline_data = baseline_data
        self.pair = pair
        self.globalb_path = globalb_path
        self.language_data = language_data
        self.expected_sha256 = decoded_sha256_for_pair(pair)
        self.staged.clear()
        self._populate()
        self.hardcore_button.configure(state="normal")
        self._update_pending_state()

    def unload(self) -> None:
        self.data = None
        self.baseline_data = None
        self.pair = None
        self.globalb_path = None
        self.language_data = None
        self.expected_sha256 = ""
        self.staged.clear()
        self.tree.delete(*self.tree.get_children())
        self.hardcore_button.configure(state="disabled")
        self._update_pending_state()

    def _event_title(self, event_number: int) -> str:
        if not self.data:
            return f"Event {event_number:02d}"
        event = self.data.event(event_number)
        if self.language_data:
            visible = self.language_data.text(event.title_string_id, "")
            if visible:
                return visible
        return event.internal_name or f"Event {event_number:02d}"

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if not self.data:
            return
        for event in sorted(self.data.events, key=lambda item: item.number):
            if not 1 <= event.number <= 30:
                continue
            rule = event.completion_rule
            current = rule.description if rule else "Unmapped"
            staged = self.staged.get(event.number)
            staged_text = completion_display(staged.condition_type, staged.value) if staged else "—"
            self.tree.insert(
                "",
                "end",
                iid=f"batch_event_{event.number}",
                values=(
                    event.number,
                    self._event_title(event.number),
                    event.event_type_name,
                    current,
                    staged_text,
                    "Pending" if staged else "Current",
                ),
                tags=("pending",) if staged else (),
            )
        self.tree.tag_configure("pending", font=("TkDefaultFont", 9, "bold"))
        if self.tree.get_children():
            iid = self.tree.get_children()[0]
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self._selected_changed()

    def _selected_event_number(self) -> Optional[int]:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0].rsplit("_", 1)[1])
        except Exception:
            return None

    def _selected_changed(self) -> None:
        if not self.data:
            return
        number = self._selected_event_number()
        if number is None:
            return
        event = self.data.event(number)
        rule = event.completion_rule
        edit = self.staged.get(number)
        condition_type = edit.condition_type if edit else (rule.condition_type if rule else 1)
        value = edit.value if edit else (rule.value if rule else 1)
        self.selected_event_var.set(f"Event {number:02d} — {self._event_title(number)}\n{event.event_type_name}")
        if condition_type == 2:
            self.rule_var.set("Beat time")
            self.time_var.set(format_milliseconds(value))
        else:
            self.rule_var.set(f"Finish {value}{ordinal_suffix(value)} or better")
        state = "readonly" if rule else "disabled"
        self.rule_combo.configure(state=state)
        self.stage_selected_button.configure(state="normal" if rule else "disabled")
        self.unstage_selected_button.configure(state="normal" if edit else "disabled")
        self._update_time_state()

    def _focus_selected_rule(self) -> None:
        try:
            self.rule_combo.focus_set()
        except Exception:
            pass

    def _update_time_state(self) -> None:
        if self.rule_var.get() == "Beat time" and str(self.rule_combo.cget("state")) != "disabled":
            self.time_entry.configure(state="normal")
        else:
            self.time_entry.configure(state="disabled")

    def _stage_selected(self) -> None:
        if not self.data:
            return
        try:
            number = self._selected_event_number()
            if number is None:
                raise ValueError("Select an event first.")
            event = self.data.event(number)
            if not event.completion_rule:
                raise ValueError(f"Event {number} has no mapped completion rule.")
            if self.rule_var.get() == "Beat time":
                condition_type = 2
                value = parse_milliseconds(self.time_var.get())
            else:
                match = re.match(r"Finish\s+(\d+)", self.rule_var.get())
                if not match:
                    raise ValueError("Select a supported completion rule.")
                condition_type = 1
                value = int(match.group(1))
            current = event.completion_rule
            if condition_type == current.condition_type and value == current.value:
                self.staged.pop(number, None)
            else:
                self.staged[number] = ChampionshipCompletionBatchEdit(number, condition_type, value)
            self._populate_preserving(number)
        except Exception as exc:
            messagebox.showerror("Stage event failed", str(exc), parent=self)

    def _unstage_selected(self) -> None:
        number = self._selected_event_number()
        if number is None:
            return
        self.staged.pop(number, None)
        self._populate_preserving(number)

    def _populate_preserving(self, event_number: Optional[int] = None) -> None:
        self._populate()
        if event_number is not None:
            iid = f"batch_event_{event_number}"
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                self._selected_changed()
        self._update_pending_state()

    def _stage_hardcore(self) -> None:
        if not self.data:
            return
        try:
            seconds = float(self.reduction_seconds_var.get().strip())
            if seconds < 0 or seconds > 600:
                raise ValueError("Timed-event reduction must be between 0 and 600 seconds.")
            reduction_ms = int(round(seconds * 1000))
            edits = build_hardcore_completion_edits(
                self.data,
                time_reduction_ms=reduction_ms,
                max_event_number=30,
                baseline_data=self.baseline_data,
            )
            self.staged = {item.event_number: item for item in edits}
            position_count = sum(1 for item in edits if item.condition_type == 1)
            timed_count = sum(1 for item in edits if item.condition_type == 2)
            self._populate_preserving(1)
            self.pending_var.set(
                f"Hardcore staged: {len(edits)} changed event(s) — {position_count} position, {timed_count} timed."
            )
        except Exception as exc:
            messagebox.showerror("Hardcore preset failed", str(exc), parent=self)

    def clear_staged(self) -> None:
        self.staged.clear()
        self._populate_preserving(self._selected_event_number())

    def _update_pending_state(self) -> None:
        count = len(self.staged)
        if not self.data:
            text = "Load FRONTB to begin."
        elif count:
            text = f"{count} event(s) staged; FRONTB has not been written yet."
        else:
            text = "No pending campaign changes."
        self.pending_var.set(text)
        state = "normal" if count else "disabled"
        self.clear_button.configure(state=state)
        self.apply_button.configure(state=state)

    def _apply_staged(self) -> None:
        if not self.data or not self.pair:
            messagebox.showwarning("Championship not loaded", "Load the synchronized FRONTB pair first.", parent=self)
            return
        edits = tuple(self.staged[number] for number in sorted(self.staged))
        if not edits:
            messagebox.showinfo("No pending changes", "Stage one or more events before applying.", parent=self)
            return
        position_count = sum(1 for item in edits if item.condition_type == 1)
        timed_count = sum(1 for item in edits if item.condition_type == 2)
        if not messagebox.askyesno(
            "Apply staged Championship changes?",
            (
                f"Apply {len(edits)} staged event change(s) in one FRONTB save?\n\n"
                f"Position rules: {position_count}\nTimed rules: {timed_count}\n\n"
                "FRONTB.LZC will be recompressed once and FRONTB.BUN will be regenerated automatically. "
                "Original backups are retained."
            ),
            parent=self,
        ):
            return
        self.apply_button.configure(state="disabled")
        self.hardcore_button.configure(state="disabled")
        self.clear_button.configure(state="disabled")

        def task() -> None:
            try:
                result = apply_championship_completion_batch(
                    self.pair,
                    edits,
                    expected_decoded_sha256=self.expected_sha256,
                    globalb_path=self.globalb_path,
                    note="v0.12.22 staged Championship campaign completion edit",
                )
            except Exception:
                self._post_ui(self._enable_after_failure)
                raise
            self._post_ui(lambda: self._finish_apply(result))

        if self.run_background:
            self.run_background("Apply staged Championship campaign changes", task)
        else:
            task()

    def _enable_after_failure(self) -> None:
        self.hardcore_button.configure(state="normal" if self.data else "disabled")
        self._update_pending_state()

    def _finish_apply(self, result: ChampionshipBatchEditResult) -> None:
        self.log(
            f"Saved staged Championship campaign batch: {len(result.event_numbers)} event(s), "
            f"{len(result.changes)} verified field change(s); FRONTB.LZC/BUN synchronized"
        )
        self.staged.clear()
        self.on_saved(result)
        messagebox.showinfo(
            "Campaign changes saved",
            (
                f"Saved {len(result.event_numbers)} event(s) in one verified FRONTB operation.\n\n"
                f"Binary field changes: {len(result.changes)}\n"
                "FRONTB.LZC and FRONTB.BUN are synchronized. Use Create ISO before testing."
            ),
            parent=self,
        )
