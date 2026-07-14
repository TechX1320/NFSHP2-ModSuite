#!/usr/bin/env python3
"""Structured Championship event editor with localized text and reward decoding."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from championship_race_editor import (
    CHAMPIONSHIP_CONFIRMED_EVENT_TYPES,
    CONTAINER_NAME_CHUNK_ID,
    EVENT_ELIGIBILITY_MAX_SLOTS,
    EVENT_OPPONENT_MAX_SLOTS,
    EVENT_TYPE_NAMES,
    HOT_PURSUIT_ONLY_EVENT_TYPES,
    ChampionshipData,
    ChampionshipEventEditRequest,
    ChampionshipEventEditResult,
    FrontbPair,
    RewardRule,
    TrackDefinition,
    apply_championship_event_edit,
    championship_table_expansion_capacity,
    decoded_sha256_for_pair,
    eligibility_range_catalog,
    eligibility_shared_events,
    opponent_entry_consumers,
    opponent_shared_events,
)
from frontend_language import (
    FrontendLanguageData,
    FrontendLanguageEditResult,
    apply_frontend_language_edit,
    build_edited_language_bytes,
)

_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2})(?:\.(\d{1,3}))?\s*$")


def format_milliseconds(value: int) -> str:
    minutes, remainder = divmod(int(value), 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{minutes}:{seconds:02d}.{millis:03d}"


def parse_milliseconds(text: str) -> int:
    match = _TIME_RE.match(text or "")
    if not match:
        raise ValueError("Enter time as minute:second.millisecond, for example 12:20.000.")
    minutes = int(match.group(1) or 0)
    seconds = int(match.group(2))
    millis = int((match.group(3) or "0").ljust(3, "0"))
    if seconds >= 60:
        raise ValueError("Seconds must be between 00 and 59.")
    value = minutes * 60_000 + seconds * 1000 + millis
    if value < 1000:
        raise ValueError("Time must be at least 0:01.000.")
    return value


@dataclass(frozen=True)
class StructuredChampionshipSaveResult:
    event_number: int
    frontb_result: Optional[ChampionshipEventEditResult]
    language_result: Optional[FrontendLanguageEditResult]

    @property
    def changes(self):
        result = []
        if self.frontb_result:
            result.extend(self.frontb_result.changes)
        if self.language_result:
            result.extend(self.language_result.changes)
        return tuple(result)


@dataclass(frozen=True)
class EligibilityEditPlan:
    """A staged eligibility edit; no file is written until event save."""

    mode: str
    start_index: int
    count: int
    car_indices: Tuple[int, ...]
    allow_shared: bool = False
    allow_reflow: bool = False
    summary: str = "Current eligibility list"


class ChampionshipEligibilityEditorDialog(tk.Toplevel):
    """Stage redirects, fixed replacements, or Phase-3 variable lists."""

    def __init__(self, parent, *, data: ChampionshipData, event_number: int,
                 current_plan: EligibilityEditPlan, on_staged: Callable[[EligibilityEditPlan], None]) -> None:
        super().__init__(parent)
        self.data = data
        self.event = data.event(event_number)
        self.current_plan = current_plan
        self.on_staged = on_staged
        self.range_display_to_value: Dict[str, tuple[int, int]] = {}
        self.car_display_to_index: Dict[str, int] = {}
        self.replace_vars: list[tk.StringVar] = []
        self.custom_vars: list[tk.StringVar] = []
        self.custom_rows_holder = None
        self.shared_events = eligibility_shared_events(data, event_number)
        self.title(f"Event {event_number:02d} Eligibility Editor — Phase 3")
        self.geometry("980x760")
        self.minsize(860, 650)
        self.transient(parent.winfo_toplevel())
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_ui()
        self.after_idle(self._center)
        self.grab_set()

    def _center(self) -> None:
        try:
            self.update_idletasks()
            parent = self.master.winfo_toplevel()
            width = max(820, self.winfo_width(), self.winfo_reqwidth())
            height = max(600, self.winfo_height(), self.winfo_reqheight())
            x = max(0, parent.winfo_rootx() + (parent.winfo_width() - width) // 2)
            y = max(0, parent.winfo_rooty() + (parent.winfo_height() - height) // 2)
            self.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _build_ui(self) -> None:
        intro = ttk.LabelFrame(self, text=f"Event {self.event.number:02d} eligibility research status")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        intro.columnconfigure(0, weight=1)
        referenced = len({index for event in self.data.events for index in event.eligibility_indices})
        total = len(self.data.eligibility_entries)
        ttk.Label(
            intro,
            text=(
                f"This FRONTB currently contains {total} eligibility entries, with {referenced} referenced by events. "
                "Phase 3 can now build a variable-length custom list. It first reuses an identical or unreferenced range; only when needed, "
                "it borrows aligned zero padding from the Championship name chunk while preserving the total FRONTB size. "
                "The first expanded list remains an experimental in-game validation target."
            ),
            wraplength=880, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        redirect = ttk.Frame(notebook)
        replace = ttk.Frame(notebook)
        custom = ttk.Frame(notebook)
        notebook.add(redirect, text="Safe existing-list redirect")
        notebook.add(replace, text="Replace current table slots")
        notebook.add(custom, text="Custom variable list (Phase 3)")
        self._build_redirect_tab(redirect)
        self._build_replace_tab(replace)
        self._build_custom_tab(custom)
        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 8))
        buttons.columnconfigure(0, weight=1)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=1)

    def _build_redirect_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(3, weight=1)
        ttk.Label(
            tab,
            text=(
                "Recommended first test. This changes only this event's eligibility start/count fields and reuses an "
                "existing list. No shared table bytes are modified. Different list sizes are allowed to validate the count field."
            ),
            wraplength=850, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        self.range_var = tk.StringVar()
        values = []
        current_display = ""
        for start, count, events in eligibility_range_catalog(self.data):
            cars = [self.data.car_name(self.data.eligibility_entries[index].car_index) for index in range(start, start + count)]
            source = "/".join(f"{number:02d}" for number in events)
            compact = ", ".join(cars)
            if len(compact) > 90:
                compact = compact[:87] + "..."
            display = f"Table {start}-{start + count - 1} ({count} car{'s' if count != 1 else ''}) | Event(s) {source} | {compact}"
            self.range_display_to_value[display] = (start, count)
            values.append(display)
            if start == self.current_plan.start_index and count == self.current_plan.count:
                current_display = display
        self.range_combo = ttk.Combobox(tab, textvariable=self.range_var, values=values, state="readonly")
        self.range_combo.grid(row=1, column=0, sticky="ew", padx=8, pady=5)
        self.range_var.set(current_display or (values[0] if values else ""))
        self.range_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_redirect_preview())
        self.redirect_summary_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.redirect_summary_var, wraplength=850, justify="left").grid(
            row=2, column=0, sticky="ew", padx=8, pady=5
        )
        self.redirect_tree = ttk.Treeview(tab, columns=("slot", "table", "car", "name", "variant"), show="headings", height=10)
        for key, label, width in (("slot", "Slot", 55), ("table", "Table index", 90), ("car", "Car index", 80), ("name", "Car", 280), ("variant", "Variant/wildcard", 120)):
            self.redirect_tree.heading(key, text=label)
            self.redirect_tree.column(key, width=width, stretch=key == "name")
        self.redirect_tree.grid(row=3, column=0, sticky="nsew", padx=8, pady=5)
        ttk.Button(tab, text="Stage safe eligibility list", command=self._stage_redirect).grid(row=4, column=0, sticky="e", padx=8, pady=8)
        self._refresh_redirect_preview()

    def _refresh_redirect_preview(self) -> None:
        if not hasattr(self, "redirect_tree"):
            return
        self.redirect_tree.delete(*self.redirect_tree.get_children())
        value = self.range_display_to_value.get(self.range_var.get())
        if not value:
            self.redirect_summary_var.set("Select an existing eligibility list.")
            return
        start, count = value
        for slot, index in enumerate(range(start, start + count), 1):
            entry = self.data.eligibility_entries[index]
            self.redirect_tree.insert("", "end", values=(slot, index, entry.car_index, self.data.car_name(entry.car_index), f"0x{entry.variant_or_wildcard:04X}"))
        self.redirect_summary_var.set(
            f"Pending redirect: Event {self.event.number:02d} -> table start {start}, count {count}. Other events and table bytes remain unchanged."
        )

    def _build_replace_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        shared = ", ".join(f"{number:02d}" for number in self.shared_events) or "none"
        ttk.Label(
            tab,
            text=(
                f"Current range: {self.event.eligibility_indices}. Other events sharing one or more slots: {shared}. "
                "This mode preserves list size and variant values, replacing only each 16-bit GLOBALB car index."
            ), wraplength=850, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        holder = ttk.Frame(tab)
        holder.grid(row=1, column=0, sticky="nsew", padx=8, pady=5)
        holder.columnconfigure(1, weight=1)
        car_values = []
        for index, name in sorted(self.data.cars.items(), key=lambda item: (item[1].upper(), item[0])):
            display = f"{index:03d} — {name}"
            self.car_display_to_index[display] = index
            car_values.append(display)
        initial_cars = self.current_plan.car_indices if self.current_plan.mode == "replace" else tuple(
            self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices
        )
        for slot, (entry_index, car_index) in enumerate(zip(self.event.eligibility_indices, initial_cars), 1):
            entry = self.data.eligibility_entries[entry_index]
            ttk.Label(holder, text=f"Slot {slot} · table {entry_index} · variant 0x{entry.variant_or_wildcard:04X}").grid(row=slot - 1, column=0, sticky="w", padx=(0, 8), pady=4)
            var = tk.StringVar()
            current = next((display for display, value in self.car_display_to_index.items() if value == car_index), "")
            var.set(current or (car_values[0] if car_values else ""))
            ttk.Combobox(holder, textvariable=var, values=car_values, state="readonly").grid(row=slot - 1, column=1, sticky="ew", pady=4)
            self.replace_vars.append(var)
        self.allow_shared_var = tk.BooleanVar(value=self.current_plan.allow_shared)
        warning = ttk.Checkbutton(
            tab, variable=self.allow_shared_var,
            text=(
                "I understand this rewrites shared entries and also changes the events listed above."
                if self.shared_events else "Current range is exclusive; no other event uses these entries."
            ),
        )
        warning.grid(row=2, column=0, sticky="w", padx=8, pady=6)
        if not self.shared_events:
            warning.configure(state="disabled")
        ttk.Button(tab, text="Stage same-count replacements", command=self._stage_replacements).grid(row=3, column=0, sticky="e", padx=8, pady=8)

    def _build_custom_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)
        name_size = self.data.chunks.get(CONTAINER_NAME_CHUNK_ID).size if self.data.chunks.get(CONTAINER_NAME_CHUNK_ID) else 0
        padding_capacity = max(0, (name_size - 0x10) // 4)
        ttk.Label(
            tab,
            text=(
                f"Build an isolated list containing 1–{EVENT_ELIGIBILITY_MAX_SLOTS} cars. The allocator first reuses an identical "
                "existing range or an unreferenced contiguous range. If neither exists, it can append entries by consuming the "
                f"shared Championship padding budget (currently up to {padding_capacity} additional 4-byte record(s)). "
                "The total FRONTB size does not change, but the first table-expanded build must still be validated in PCSX2."
            ),
            wraplength=900,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)

        toolbar = ttk.Frame(tab)
        toolbar.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 5))
        ttk.Button(toolbar, text="Add car", command=self._add_custom_car).grid(row=0, column=0, padx=(0, 5))
        ttk.Button(toolbar, text="Remove last", command=self._remove_custom_car).grid(row=0, column=1, padx=(0, 8))
        self.custom_count_var = tk.StringVar()
        ttk.Label(toolbar, textvariable=self.custom_count_var).grid(row=0, column=2, sticky="w")

        canvas = tk.Canvas(tab, highlightthickness=0)
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        self.custom_rows_holder = ttk.Frame(canvas)
        self.custom_rows_holder.columnconfigure(1, weight=1)
        window_id = canvas.create_window((0, 0), window=self.custom_rows_holder, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=5)
        scrollbar.grid(row=2, column=1, sticky="ns", padx=(0, 8), pady=5)
        self.custom_rows_holder.bind(
            "<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window_id, width=event.width))

        initial = self.current_plan.car_indices if self.current_plan.mode == "custom" else tuple(
            self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices
        )
        for car_index in initial:
            self.custom_vars.append(tk.StringVar(value=self._car_display(car_index)))
        if not self.custom_vars:
            self.custom_vars.append(tk.StringVar(value=self._car_display(next(iter(self.data.cars), 0))))
        self._render_custom_car_rows()

        self.allow_reflow_var = tk.BooleanVar(value=self.current_plan.allow_reflow)
        ttk.Checkbutton(
            tab,
            variable=self.allow_reflow_var,
            text=(
                "Allow fixed-size Championship table reflow if no existing/free range fits. "
                "This consumes zero name padding and requires an in-game validation pass."
            ),
        ).grid(row=3, column=0, sticky="w", padx=8, pady=6)
        ttk.Button(tab, text="Stage custom eligibility list", command=self._stage_custom).grid(
            row=4, column=0, sticky="e", padx=8, pady=8
        )

    def _car_display(self, car_index: int) -> str:
        for display, value in self.car_display_to_index.items():
            if value == car_index:
                return display
        name = self.data.car_name(car_index)
        display = f"{car_index:03d} — {name}"
        self.car_display_to_index.setdefault(display, car_index)
        return display

    def _render_custom_car_rows(self) -> None:
        if self.custom_rows_holder is None:
            return
        for child in self.custom_rows_holder.winfo_children():
            child.destroy()
        values = list(self.car_display_to_index)
        for slot, var in enumerate(self.custom_vars, 1):
            ttk.Label(self.custom_rows_holder, text=f"Eligible slot {slot}").grid(
                row=slot - 1, column=0, sticky="w", padx=(0, 8), pady=4
            )
            ttk.Combobox(
                self.custom_rows_holder, textvariable=var, values=values, state="readonly"
            ).grid(row=slot - 1, column=1, sticky="ew", pady=4)
        self.custom_count_var.set(
            f"{len(self.custom_vars)} / {EVENT_ELIGIBILITY_MAX_SLOTS} eligible-car slots"
        )

    def _add_custom_car(self) -> None:
        if len(self.custom_vars) >= EVENT_ELIGIBILITY_MAX_SLOTS:
            messagebox.showinfo(
                "Eligibility limit",
                f"The event record supports at most {EVENT_ELIGIBILITY_MAX_SLOTS} eligible cars.",
                parent=self,
            )
            return
        default = self.custom_vars[-1].get() if self.custom_vars else next(iter(self.car_display_to_index), "")
        self.custom_vars.append(tk.StringVar(value=default))
        self._render_custom_car_rows()

    def _remove_custom_car(self) -> None:
        if len(self.custom_vars) <= 1:
            messagebox.showinfo("Eligibility limit", "A Championship event must keep at least one eligible car.", parent=self)
            return
        self.custom_vars.pop()
        self._render_custom_car_rows()

    def _stage_custom(self) -> None:
        try:
            cars = tuple(self.car_display_to_index[var.get()] for var in self.custom_vars)
        except KeyError:
            messagebox.showerror("Eligibility edit", "Select a valid car for every custom slot.", parent=self)
            return
        if not cars:
            messagebox.showerror("Eligibility edit", "Add at least one eligible car.", parent=self)
            return
        self.on_staged(EligibilityEditPlan(
            mode="custom",
            start_index=-1,
            count=len(cars),
            car_indices=cars,
            allow_reflow=bool(self.allow_reflow_var.get()),
            summary=f"Custom variable list with {len(cars)} car(s); allocator decides table range on save",
        ))
        self.destroy()

    def _stage_redirect(self) -> None:
        value = self.range_display_to_value.get(self.range_var.get())
        if not value:
            messagebox.showerror("Eligibility edit", "Select an existing eligibility list.", parent=self)
            return
        start, count = value
        cars = tuple(self.data.eligibility_entries[index].car_index for index in range(start, start + count))
        self.on_staged(EligibilityEditPlan(
            mode="redirect", start_index=start, count=count, car_indices=cars,
            summary=f"Safe redirect: table {start}-{start + count - 1} ({count} car(s))",
        ))
        self.destroy()

    def _stage_replacements(self) -> None:
        if self.shared_events and not self.allow_shared_var.get():
            messagebox.showerror(
                "Shared eligibility range",
                "This range is shared. Use the safe redirect tab or explicitly acknowledge the affected events.", parent=self,
            )
            return
        try:
            cars = tuple(self.car_display_to_index[var.get()] for var in self.replace_vars)
        except KeyError:
            messagebox.showerror("Eligibility edit", "Select a valid car for every slot.", parent=self)
            return
        start = self.event.eligibility_indices[0] if self.event.eligibility_indices else 0
        impact = f"; also affects Events {', '.join(f'{n:02d}' for n in self.shared_events)}" if self.shared_events else "; exclusive range"
        self.on_staged(EligibilityEditPlan(
            mode="replace", start_index=start, count=self.event.eligibility_count, car_indices=cars,
            allow_shared=bool(self.allow_shared_var.get()),
            summary=f"Same-count replacement of {len(cars)} table slot(s){impact}",
        ))
        self.destroy()


@dataclass(frozen=True)
class OpponentEditPlan:
    """A staged opponent edit; no file is written until event save."""

    mode: str
    entry_indices: Tuple[int, ...]
    car_indices: Tuple[int, ...]
    skin_ids: Tuple[int, ...]
    difficulties: Tuple[int, ...]
    allow_shared: bool = False
    allow_reflow: bool = False
    summary: str = "Current opponent roster"


class ChampionshipOpponentEditorDialog(tk.Toplevel):
    """Stage fixed or variable opponent rosters with allocation guards."""

    def __init__(self, parent, *, data: ChampionshipData, event_number: int,
                 current_plan: OpponentEditPlan, on_staged: Callable[[OpponentEditPlan], None]) -> None:
        super().__init__(parent)
        self.data = data
        self.event = data.event(event_number)
        self.current_plan = current_plan
        self.on_staged = on_staged
        self.shared_events = opponent_shared_events(data, event_number)
        self.consumers = opponent_entry_consumers(data)
        self.entry_display_to_index: Dict[str, int] = {}
        self.car_display_to_index: Dict[str, int] = {}
        self.redirect_vars: list[tk.StringVar] = []
        self.replace_car_vars: list[tk.StringVar] = []
        self.replace_skin_vars: list[tk.StringVar] = []
        self.replace_difficulty_vars: list[tk.StringVar] = []
        self.custom_car_vars: list[tk.StringVar] = []
        self.custom_skin_vars: list[tk.StringVar] = []
        self.custom_difficulty_vars: list[tk.StringVar] = []
        self.custom_rows_holder = None
        self.title(f"Event {event_number:02d} Opponent Editor — Phase 3")
        self.geometry("1100x780")
        self.minsize(940, 660)
        self.transient(parent.winfo_toplevel())
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_ui()
        self.after_idle(self._center)
        self.grab_set()

    def _center(self) -> None:
        try:
            self.update_idletasks()
            parent = self.master.winfo_toplevel()
            width = max(900, self.winfo_width(), self.winfo_reqwidth())
            height = max(620, self.winfo_height(), self.winfo_reqheight())
            x = max(0, parent.winfo_rootx() + (parent.winfo_width() - width) // 2)
            y = max(0, parent.winfo_rooty() + (parent.winfo_height() - height) // 2)
            self.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    @staticmethod
    def _skin_label(value: int) -> str:
        return "255 — automatic/default" if value == 0xFF else f"{value} — skin/color {value}"

    def _entry_display(self, index: int) -> str:
        item = self.data.opponents[index]
        refs = self.consumers.get(index, ())
        usage = ", ".join(f"E{event:02d}/S{slot}" for event, slot in refs)
        return (
            f"#{index:03d} | {self.data.car_name(item.car_id)} [{item.car_id}] | "
            f"skin {item.skin_id if item.skin_id != 0xFF else 'auto'} | AI {item.difficulty} | {usage}"
        )

    def _build_ui(self) -> None:
        intro = ttk.LabelFrame(self, text=f"Event {self.event.number:02d} opponent roster research status")
        intro.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        intro.columnconfigure(0, weight=1)
        referenced = len({index for event in self.data.events for index in event.opponent_indices})
        total = len(self.data.opponents)
        ttk.Label(
            intro,
            text=(
                f"This FRONTB currently has {total} 4-byte opponent presets, with {referenced} referenced by events. "
                "Phase 3 can now add or remove opponent slots up to the ten-index capacity of the fixed event record. "
                "The allocator reuses matching presets and event-exclusive entries first; only missing presets require the "
                "experimental fixed-size table reflow."
            ),
            wraplength=1000, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        redirect = ttk.Frame(notebook)
        replace = ttk.Frame(notebook)
        custom = ttk.Frame(notebook)
        notebook.add(redirect, text="Safe existing-preset redirects")
        notebook.add(replace, text="Replace current table entries")
        notebook.add(custom, text="Custom variable roster (Phase 3)")
        self._build_redirect_tab(redirect)
        self._build_replace_tab(replace)
        self._build_custom_tab(custom)
        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 8))
        buttons.columnconfigure(0, weight=1)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=1)

    def _build_redirect_tab(self, tab) -> None:
        tab.columnconfigure(1, weight=1)
        ttk.Label(
            tab,
            text=(
                "Safest first test. Each slot is redirected to one of the 132 existing opponent presets. "
                "The shared opponent table is not modified, and the roster size stays unchanged."
            ),
            wraplength=970, justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        values = []
        for item in self.data.opponents:
            display = self._entry_display(item.index)
            self.entry_display_to_index[display] = item.index
            values.append(display)
        initial_indices = self.current_plan.entry_indices if self.current_plan.mode == "redirect" else self.event.opponent_indices
        for slot, index in enumerate(initial_indices, 1):
            ttk.Label(tab, text=f"Opponent slot {slot}").grid(row=slot, column=0, sticky="w", padx=8, pady=5)
            var = tk.StringVar(value=self._entry_display(index))
            ttk.Combobox(tab, textvariable=var, values=values, state="readonly").grid(
                row=slot, column=1, sticky="ew", padx=8, pady=5
            )
            self.redirect_vars.append(var)
        ttk.Button(tab, text="Stage safe opponent presets", command=self._stage_redirect).grid(
            row=len(initial_indices) + 1, column=1, sticky="e", padx=8, pady=10
        )

    def _build_replace_tab(self, tab) -> None:
        tab.columnconfigure(1, weight=1)
        shared = ", ".join(f"{number:02d}" for number in self.shared_events) or "none"
        ttk.Label(
            tab,
            text=(
                f"Current table indices: {self.event.opponent_indices}. Other events sharing at least one entry: {shared}. "
                "Car index mapping is confirmed. Skin/color and AI difficulty meanings are strongly inferred from clean data "
                "and need an in-game validation pass. The fourth byte is preserved."
            ),
            wraplength=970, justify="left",
        ).grid(row=0, column=0, columnspan=5, sticky="ew", padx=8, pady=8)
        headers = ("Slot / table usage", "Car", "Skin/color", "AI difficulty", "Raw")
        for col, text in enumerate(headers):
            ttk.Label(tab, text=text).grid(row=1, column=col, sticky="w", padx=6, pady=(4, 2))
        car_values = []
        for index, name in sorted(self.data.cars.items(), key=lambda item: (item[1].upper(), item[0])):
            display = f"{index:03d} — {name}"
            self.car_display_to_index[display] = index
            car_values.append(display)
        skin_values = [self._skin_label(value) for value in range(1, 9)] + [self._skin_label(0xFF)]
        difficulty_values = [str(value) for value in range(10)]
        if self.current_plan.mode == "replace":
            initial_cars = self.current_plan.car_indices
            initial_skins = self.current_plan.skin_ids
            initial_difficulties = self.current_plan.difficulties
        else:
            entries = [self.data.opponents[index] for index in self.event.opponent_indices]
            initial_cars = tuple(item.car_id for item in entries)
            initial_skins = tuple(item.skin_id for item in entries)
            initial_difficulties = tuple(item.difficulty for item in entries)
        for slot, (entry_index, car_index, skin_id, difficulty) in enumerate(
            zip(self.event.opponent_indices, initial_cars, initial_skins, initial_difficulties), 1
        ):
            refs = self.consumers.get(entry_index, ())
            usage = ", ".join(f"E{event:02d}/S{slot_num}" for event, slot_num in refs)
            ttk.Label(tab, text=f"{slot} · #{entry_index} · {usage}").grid(row=slot + 1, column=0, sticky="w", padx=6, pady=4)
            car_var = tk.StringVar(value=next(
                (display for display, value in self.car_display_to_index.items() if value == car_index),
                car_values[0] if car_values else "",
            ))
            skin_var = tk.StringVar(value=self._skin_label(skin_id))
            difficulty_var = tk.StringVar(value=str(difficulty))
            ttk.Combobox(tab, textvariable=car_var, values=car_values, state="readonly").grid(
                row=slot + 1, column=1, sticky="ew", padx=6, pady=4
            )
            ttk.Combobox(tab, textvariable=skin_var, values=skin_values, state="readonly", width=22).grid(
                row=slot + 1, column=2, sticky="ew", padx=6, pady=4
            )
            ttk.Combobox(tab, textvariable=difficulty_var, values=difficulty_values, state="readonly", width=10).grid(
                row=slot + 1, column=3, sticky="ew", padx=6, pady=4
            )
            item = self.data.opponents[entry_index]
            ttk.Label(tab, text=item.raw_hex).grid(row=slot + 1, column=4, sticky="w", padx=6, pady=4)
            self.replace_car_vars.append(car_var)
            self.replace_skin_vars.append(skin_var)
            self.replace_difficulty_vars.append(difficulty_var)
        self.allow_shared_var = tk.BooleanVar(value=self.current_plan.allow_shared)
        warning = ttk.Checkbutton(
            tab, variable=self.allow_shared_var,
            text=(
                "I understand this rewrites shared presets and also changes the events listed above."
                if self.shared_events else "Current entries are exclusive to this event; no other event will change."
            ),
        )
        warning.grid(row=len(self.event.opponent_indices) + 2, column=0, columnspan=4, sticky="w", padx=8, pady=8)
        if not self.shared_events:
            warning.configure(state="disabled")
        ttk.Button(tab, text="Stage same-count opponent replacements", command=self._stage_replacements).grid(
            row=len(self.event.opponent_indices) + 3, column=0, columnspan=5, sticky="e", padx=8, pady=8
        )

    def _build_custom_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)
        name_size = self.data.chunks.get(CONTAINER_NAME_CHUNK_ID).size if self.data.chunks.get(CONTAINER_NAME_CHUNK_ID) else 0
        padding_capacity = max(0, (name_size - 0x10) // 4)
        ttk.Label(
            tab,
            text=(
                f"Build a roster containing 0–{EVENT_OPPONENT_MAX_SLOTS} opponents. Existing matching presets are reused, "
                "and table entries used only by this event may be rewritten safely. If more unique presets are required, "
                f"the shared Championship padding budget currently has room for up to {padding_capacity} additional 4-byte record(s). "
                "A zero-opponent roster is supported for research, but may be invalid for race event types that expect traffic."
            ),
            wraplength=1020,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)

        toolbar = ttk.Frame(tab)
        toolbar.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 5))
        ttk.Button(toolbar, text="Add opponent", command=self._add_custom_opponent).grid(row=0, column=0, padx=(0, 5))
        ttk.Button(toolbar, text="Remove last", command=self._remove_custom_opponent).grid(row=0, column=1, padx=(0, 8))
        self.custom_count_var = tk.StringVar()
        ttk.Label(toolbar, textvariable=self.custom_count_var).grid(row=0, column=2, sticky="w")

        canvas = tk.Canvas(tab, highlightthickness=0)
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        self.custom_rows_holder = ttk.Frame(canvas)
        self.custom_rows_holder.columnconfigure(1, weight=1)
        window_id = canvas.create_window((0, 0), window=self.custom_rows_holder, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=5)
        scrollbar.grid(row=2, column=1, sticky="ns", padx=(0, 8), pady=5)
        self.custom_rows_holder.bind(
            "<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window_id, width=event.width))

        if self.current_plan.mode == "custom":
            initial = tuple(zip(
                self.current_plan.car_indices,
                self.current_plan.skin_ids,
                self.current_plan.difficulties,
            ))
        else:
            initial = tuple(
                (self.data.opponents[index].car_id, self.data.opponents[index].skin_id, self.data.opponents[index].difficulty)
                for index in self.event.opponent_indices
            )
        for car_id, skin_id, difficulty in initial:
            self.custom_car_vars.append(tk.StringVar(value=self._car_display(car_id)))
            self.custom_skin_vars.append(tk.StringVar(value=self._skin_label(skin_id)))
            self.custom_difficulty_vars.append(tk.StringVar(value=str(difficulty)))
        self._render_custom_opponent_rows()

        self.allow_reflow_var = tk.BooleanVar(value=self.current_plan.allow_reflow)
        ttk.Checkbutton(
            tab,
            variable=self.allow_reflow_var,
            text=(
                "Allow fixed-size Championship table reflow if unique presets cannot fit in reusable entries. "
                "This consumes zero name padding and requires an in-game validation pass."
            ),
        ).grid(row=3, column=0, sticky="w", padx=8, pady=6)
        ttk.Button(tab, text="Stage custom opponent roster", command=self._stage_custom).grid(
            row=4, column=0, sticky="e", padx=8, pady=8
        )

    def _car_display(self, car_index: int) -> str:
        for display, value in self.car_display_to_index.items():
            if value == car_index:
                return display
        display = f"{car_index:03d} — {self.data.car_name(car_index)}"
        self.car_display_to_index.setdefault(display, car_index)
        return display

    def _render_custom_opponent_rows(self) -> None:
        if self.custom_rows_holder is None:
            return
        for child in self.custom_rows_holder.winfo_children():
            child.destroy()
        car_values = list(self.car_display_to_index)
        skin_values = [self._skin_label(value) for value in range(1, 9)] + [self._skin_label(0xFF)]
        difficulty_values = [str(value) for value in range(10)]
        for slot, (car_var, skin_var, difficulty_var) in enumerate(zip(
            self.custom_car_vars, self.custom_skin_vars, self.custom_difficulty_vars
        ), 1):
            ttk.Label(self.custom_rows_holder, text=f"Opponent {slot}").grid(
                row=slot - 1, column=0, sticky="w", padx=(0, 8), pady=4
            )
            ttk.Combobox(
                self.custom_rows_holder, textvariable=car_var, values=car_values, state="readonly"
            ).grid(row=slot - 1, column=1, sticky="ew", padx=(0, 6), pady=4)
            ttk.Combobox(
                self.custom_rows_holder, textvariable=skin_var, values=skin_values, state="readonly", width=22
            ).grid(row=slot - 1, column=2, sticky="ew", padx=(0, 6), pady=4)
            ttk.Combobox(
                self.custom_rows_holder, textvariable=difficulty_var, values=difficulty_values, state="readonly", width=10
            ).grid(row=slot - 1, column=3, sticky="ew", pady=4)
        self.custom_count_var.set(f"{len(self.custom_car_vars)} / {EVENT_OPPONENT_MAX_SLOTS} opponent slots")

    def _add_custom_opponent(self) -> None:
        if len(self.custom_car_vars) >= EVENT_OPPONENT_MAX_SLOTS:
            messagebox.showinfo(
                "Opponent limit",
                f"The fixed event record supports at most {EVENT_OPPONENT_MAX_SLOTS} opponent slots.",
                parent=self,
            )
            return
        default_car = self.custom_car_vars[-1].get() if self.custom_car_vars else next(iter(self.car_display_to_index), "")
        self.custom_car_vars.append(tk.StringVar(value=default_car))
        self.custom_skin_vars.append(tk.StringVar(value=self._skin_label(0xFF)))
        self.custom_difficulty_vars.append(tk.StringVar(value="5"))
        self._render_custom_opponent_rows()

    def _remove_custom_opponent(self) -> None:
        if not self.custom_car_vars:
            return
        self.custom_car_vars.pop()
        self.custom_skin_vars.pop()
        self.custom_difficulty_vars.pop()
        self._render_custom_opponent_rows()

    def _stage_custom(self) -> None:
        try:
            cars = tuple(self.car_display_to_index[var.get()] for var in self.custom_car_vars)
            skins = tuple(
                0xFF if var.get().startswith("255") else int(var.get().split(" ", 1)[0])
                for var in self.custom_skin_vars
            )
            difficulties = tuple(int(var.get()) for var in self.custom_difficulty_vars)
        except (KeyError, ValueError):
            messagebox.showerror("Opponent edit", "Select a valid car, skin, and difficulty for every slot.", parent=self)
            return
        self.on_staged(OpponentEditPlan(
            mode="custom",
            entry_indices=(),
            car_indices=cars,
            skin_ids=skins,
            difficulties=difficulties,
            allow_reflow=bool(self.allow_reflow_var.get()),
            summary=f"Custom variable roster with {len(cars)} opponent(s); allocator decides presets on save",
        ))
        self.destroy()

    def _stage_redirect(self) -> None:
        try:
            indices = tuple(self.entry_display_to_index[var.get()] for var in self.redirect_vars)
        except KeyError:
            messagebox.showerror("Opponent edit", "Select a valid existing preset for every slot.", parent=self)
            return
        entries = tuple(self.data.opponents[index] for index in indices)
        self.on_staged(OpponentEditPlan(
            mode="redirect",
            entry_indices=indices,
            car_indices=tuple(item.car_id for item in entries),
            skin_ids=tuple(item.skin_id for item in entries),
            difficulties=tuple(item.difficulty for item in entries),
            summary=f"Safe redirect of {len(indices)} opponent slot(s) to existing table presets",
        ))
        self.destroy()

    def _stage_replacements(self) -> None:
        if self.shared_events and not self.allow_shared_var.get():
            messagebox.showerror(
                "Shared opponent entries",
                "One or more current opponent entries are shared. Use safe redirects or explicitly acknowledge the affected events.",
                parent=self,
            )
            return
        try:
            cars = tuple(self.car_display_to_index[var.get()] for var in self.replace_car_vars)
            skins = tuple(0xFF if var.get().startswith("255") else int(var.get().split(" ", 1)[0]) for var in self.replace_skin_vars)
            difficulties = tuple(int(var.get()) for var in self.replace_difficulty_vars)
        except (KeyError, ValueError):
            messagebox.showerror("Opponent edit", "Select a valid car, skin, and difficulty for every slot.", parent=self)
            return
        desired_by_entry = {}
        for entry_index, values in zip(self.event.opponent_indices, zip(cars, skins, difficulties)):
            if entry_index in desired_by_entry and desired_by_entry[entry_index] != values:
                messagebox.showerror(
                    "Repeated opponent preset",
                    f"Table entry #{entry_index} is used by multiple slots in this event. Give those slots identical values, "
                    "or use safe redirects to separate them first.", parent=self,
                )
                return
            desired_by_entry[entry_index] = values
        impact = f"; also affects Events {', '.join(f'{n:02d}' for n in self.shared_events)}" if self.shared_events else "; exclusive entries"
        self.on_staged(OpponentEditPlan(
            mode="replace",
            entry_indices=tuple(self.event.opponent_indices),
            car_indices=cars,
            skin_ids=skins,
            difficulties=difficulties,
            allow_shared=bool(self.allow_shared_var.get()),
            summary=f"Same-count replacement of {len(cars)} opponent slot(s){impact}",
        ))
        self.destroy()


class ChampionshipEventEditorDialog(tk.Toplevel):
    """Edit only fields whose storage and ownership have been validated."""

    def __init__(
        self,
        parent,
        *,
        data: ChampionshipData,
        event_number: int,
        pair: FrontbPair,
        globalb_path: Optional[Path],
        reference_title: str,
        run_background: Optional[Callable[[str, Callable[[], None]], None]],
        log: Callable[[str], None],
        on_saved: Callable[[StructuredChampionshipSaveResult], None],
        language_path: Optional[Path] = None,
        language_data: Optional[FrontendLanguageData] = None,
    ) -> None:
        super().__init__(parent)
        self.data = data
        self.event = data.event(event_number)
        self.pair = pair
        self.globalb_path = globalb_path
        self.reference_title = reference_title
        self.language_path = Path(language_path) if language_path else None
        self.language_data = language_data
        self.run_background = run_background
        self._ui_dispatch = getattr(parent.winfo_toplevel(), "post_ui", None)
        self.log = log
        self.on_saved = on_saved
        self.expected_sha256 = decoded_sha256_for_pair(pair)
        self.language_expected_sha256 = language_data.sha256 if language_data else ""
        self.track_vars: list[tk.StringVar] = []
        self.lap_vars: list[tk.StringVar] = []
        self.traffic_density_vars: list[tk.StringVar] = []
        self.track_display_to_code: Dict[str, int] = {}
        self.type_display_to_code: Dict[str, int] = {}
        self.reward_object_display_to_id: Dict[str, int] = {}
        eligibility_start = self.event.eligibility_indices[0] if self.event.eligibility_indices else 0
        eligibility_cars = tuple(self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices)
        self.eligibility_plan = EligibilityEditPlan(
            mode="current", start_index=eligibility_start, count=self.event.eligibility_count,
            car_indices=eligibility_cars, summary="Current eligibility list; no staged changes",
        )
        opponent_entries = tuple(self.data.opponents[index] for index in self.event.opponent_indices)
        self.opponent_plan = OpponentEditPlan(
            mode="current",
            entry_indices=tuple(self.event.opponent_indices),
            car_indices=tuple(item.car_id for item in opponent_entries),
            skin_ids=tuple(item.skin_id for item in opponent_entries),
            difficulties=tuple(item.difficulty for item in opponent_entries),
            summary="Current opponent roster; no staged changes",
        )

        self.title(f"Championship Event {self.event.number:02d} Editor")
        self.geometry("980x760")
        self.minsize(850, 650)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_ui()
        self.after_idle(self._center_on_parent)
        self.after(120, self._center_on_parent)
        self.grab_set()

    def _post_ui(self, callback: Callable[[], None]) -> None:
        if self._ui_dispatch is not None:
            self._ui_dispatch(callback)
        else:
            self.after(0, callback)

    def _center_on_parent(self) -> None:
        try:
            self.update_idletasks()
            parent = self.master.winfo_toplevel()
            width = max(850, self.winfo_width(), self.winfo_reqwidth())
            height = max(650, self.winfo_height(), self.winfo_reqheight())
            x = max(0, min(parent.winfo_rootx() + (parent.winfo_width() - width) // 2, self.winfo_screenwidth() - width))
            y = max(0, min(parent.winfo_rooty() + (parent.winfo_height() - height) // 2, self.winfo_screenheight() - height))
            self.geometry(f"{width}x{height}+{x}+{y}")
            self.lift()
        except Exception:
            pass

    @staticmethod
    def _ordinal_suffix(value: int) -> str:
        if 10 <= value % 100 <= 20:
            return "th"
        return {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")

    def _build_ui(self) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        title = self._localized_title() or self.reference_title or self.event.internal_name
        header = ttk.LabelFrame(self, text=f"Event {self.event.number:02d} — {title}")
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        header.columnconfigure(0, weight=1)
        ttk.Label(
            header,
            text=(
                "FRONTB.LZC is authoritative for race data and automatically regenerates FRONTB.BUN. "
                "FE_ENGLISH.BIN owns the visible title and description. Every save is fixed-size, backed up, and verified."
            ),
            wraplength=920,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=7, pady=6)

        notebook = ttk.Notebook(self)
        self.notebook = notebook
        notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.general_tab = ttk.Frame(notebook)
        self.race_tab = ttk.Frame(notebook)
        self.reward_tab = ttk.Frame(notebook)
        self.opponents_tab = ttk.Frame(notebook)
        self.raw_tab = ttk.Frame(notebook)
        notebook.add(self.general_tab, text="Title & general")
        notebook.add(self.race_tab, text="Race & completion")
        notebook.add(self.reward_tab, text="Reward")
        notebook.add(self.opponents_tab, text="Eligibility / opponents")
        notebook.add(self.raw_tab, text="Raw / confidence")
        self._build_general_tab()
        self._build_race_tab()
        self._build_reward_tab()
        self._build_opponents_tab()
        self._build_raw_tab()

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 8))
        buttons.columnconfigure(0, weight=1)
        self.save_button = ttk.Button(buttons, text="Save verified event changes", command=self._save)
        self.save_button.grid(row=0, column=1, padx=5)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=2, padx=(5, 0))

    def _localized_title(self) -> str:
        if self.language_data:
            return self.language_data.text(self.event.title_string_id, "")
        return ""

    def _localized_description(self) -> str:
        if self.language_data:
            return self.language_data.text(self.event.description_string_id, "")
        return ""

    @staticmethod
    def _display_text(text: str) -> str:
        return text.replace("@", "\n")

    @staticmethod
    def _storage_text(text: str) -> str:
        return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "@")

    def _build_general_tab(self) -> None:
        tab = self.general_tab
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(3, weight=1)

        ttk.Label(tab, text="Visible event title").grid(row=0, column=0, sticky="w", padx=8, pady=(10, 4))
        self.visible_title_var = tk.StringVar(value=self._localized_title() or self.reference_title or "Unknown")
        title_entry = ttk.Entry(tab, textvariable=self.visible_title_var)
        title_entry.grid(row=0, column=1, sticky="ew", padx=8, pady=(10, 4))
        self.title_limit_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.title_limit_var).grid(row=1, column=1, sticky="w", padx=8, pady=(0, 5))

        ttk.Label(tab, text="Visible event description").grid(row=2, column=0, sticky="nw", padx=8, pady=5)
        self.description_text = tk.Text(tab, height=9, wrap="word")
        self.description_text.grid(row=2, column=1, rowspan=2, sticky="nsew", padx=8, pady=5)
        self.description_text.insert("1.0", self._display_text(self._localized_description()))
        self.description_limit_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.description_limit_var, wraplength=720, justify="left").grid(
            row=4, column=1, sticky="w", padx=8, pady=(0, 8)
        )
        if self.language_data:
            title_slot = self.language_data.entry(self.event.title_string_id)
            desc_slot = self.language_data.entry(self.event.description_string_id)
            self.title_limit_var.set(
                f"FE_ENGLISH ID {self.event.title_string_id}; maximum {title_slot.max_encoded_bytes} CP1252 byte(s)."
            )
            self.description_limit_var.set(
                f"FE_ENGLISH ID {self.event.description_string_id}; maximum {desc_slot.max_encoded_bytes} CP1252 byte(s). "
                "Line breaks are stored as @. Longer relocation is intentionally blocked in this release."
            )
        else:
            title_entry.configure(state="readonly")
            self.description_text.configure(state="disabled")
            self.title_limit_var.set("FE_ENGLISH.BIN was not found; visible text is read-only.")
            self.description_limit_var.set("Place FE_ENGLISH.BIN under ZZDATA\\LANGUAGES and refresh the workspace.")

        ttk.Separator(tab, orient="horizontal").grid(row=5, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        ttk.Label(tab, text="Internal record label").grid(row=6, column=0, sticky="w", padx=8, pady=5)
        self.internal_name_var = tk.StringVar(value=self.event.internal_name)
        ttk.Entry(tab, textvariable=self.internal_name_var).grid(row=6, column=1, sticky="ew", padx=8, pady=5)

        ttk.Label(tab, text="Event type").grid(row=7, column=0, sticky="w", padx=8, pady=5)
        self.event_type_var = tk.StringVar()
        values = []
        for code, name in EVENT_TYPE_NAMES.items():
            confidence = "Confirmed" if code in CHAMPIONSHIP_CONFIRMED_EVENT_TYPES else "Experimental: Hot Pursuit only"
            display = f"{code} — {name} [{confidence}]"
            self.type_display_to_code[display] = code
            values.append(display)
        self.event_type_combo = ttk.Combobox(
            tab, textvariable=self.event_type_var, values=values, state="readonly"
        )
        self.event_type_combo.grid(row=7, column=1, sticky="ew", padx=8, pady=5)
        self.event_type_var.set(next(display for display, code in self.type_display_to_code.items() if code == self.event.event_type_code))

        ttk.Label(tab, text="Class tier").grid(row=8, column=0, sticky="w", padx=8, pady=5)
        self.class_var = tk.StringVar(value=str(self.event.class_tier))
        ttk.Combobox(tab, textvariable=self.class_var, values=("1", "2", "3", "4", "5"), state="readonly", width=12).grid(
            row=8, column=1, sticky="w", padx=8, pady=5
        )

    def _build_race_tab(self) -> None:
        tab = self.race_tab
        tab.columnconfigure(1, weight=1)
        row = 0
        for slot, index in enumerate(self.event.race_config_indices, 1):
            race = self.data.race_configuration(index)
            ttk.Label(tab, text=f"Race slot {slot} track").grid(row=row, column=0, sticky="w", padx=8, pady=5)
            var = tk.StringVar()
            displays = []
            for code, definition in sorted(self.data.tracks.items()):
                display = definition.display
                self.track_display_to_code[display] = code
                displays.append(display)
            ttk.Combobox(tab, textvariable=var, values=displays, state="readonly").grid(row=row, column=1, sticky="ew", padx=8, pady=5)
            current_def = self.data.tracks.get(race.track_code, TrackDefinition(race.track_code, self.data.track_name(race.track_code)))
            var.set(current_def.display)
            ttk.Label(
                tab,
                text=f"Confirmed byte @ 0x{race.decoded_offset:08X}; preserved tail bytes {race.setup_flags:02X} {race.parameter:02X} {race.target_value:02X}",
            ).grid(row=row + 1, column=1, sticky="w", padx=8, pady=(0, 6))
            self.track_vars.append(var)
            row += 2

            ttk.Label(tab, text=f"Race slot {slot} laps / attempts").grid(
                row=row, column=0, sticky="w", padx=8, pady=5
            )
            lap_var = tk.StringVar(value=str(race.lap_count))
            ttk.Spinbox(
                tab,
                from_=1,
                to=15,
                increment=1,
                textvariable=lap_var,
                width=8,
            ).grid(row=row, column=1, sticky="w", padx=8, pady=5)
            ttk.Label(
                tab,
                text=(
                    f"Confirmed split field: flags bits 6–7 + parameter bits 0–1. "
                    f"Clean value {race.lap_count}; clean Championship maximum is 10, field capacity is 15."
                ),
                wraplength=650,
                justify="left",
            ).grid(row=row + 1, column=1, columnspan=2, sticky="w", padx=8, pady=(0, 6))
            self.lap_vars.append(lap_var)
            row += 2

            ttk.Label(tab, text=f"Race slot {slot} civilian traffic (%)").grid(
                row=row, column=0, sticky="w", padx=8, pady=5
            )
            traffic_var = tk.StringVar(value=str(race.traffic_density_percent))
            ttk.Spinbox(
                tab,
                from_=0,
                to=100,
                increment=1,
                textvariable=traffic_var,
                width=8,
            ).grid(row=row, column=1, sticky="w", padx=8, pady=5)
            ttk.Label(
                tab,
                text=(
                    f"Confirmed packed field bits 18–24. Clean value {race.traffic_density_percent}%. "
                    "Custom Race presets: Off 0%, Minimum 33%, Moderate 67%, Maximum 100%."
                ),
                wraplength=650,
                justify="left",
            ).grid(row=row + 1, column=1, columnspan=2, sticky="w", padx=8, pady=(0, 6))
            self.traffic_density_vars.append(traffic_var)
            row += 2

        ttk.Separator(tab, orient="horizontal").grid(row=row, column=0, columnspan=3, sticky="ew", padx=8, pady=8)
        row += 1
        ttk.Label(tab, text="Completion rule").grid(row=row, column=0, sticky="w", padx=8, pady=5)
        self.completion_var = tk.StringVar()
        values = [f"Finish {place}{self._ordinal_suffix(place)} or better" for place in range(1, 9)] + ["Beat time"]
        combo = ttk.Combobox(tab, textvariable=self.completion_var, values=values, state="readonly")
        combo.grid(row=row, column=1, sticky="ew", padx=8, pady=5)
        combo.bind("<<ComboboxSelected>>", self._completion_selected)
        rule = self.event.completion_rule
        self.completion_var.set("Beat time" if rule and rule.condition_type == 2 else f"Finish {(rule.value if rule else 1)}{self._ordinal_suffix(rule.value if rule else 1)} or better")
        row += 1
        ttk.Label(tab, text="Time target").grid(row=row, column=0, sticky="w", padx=8, pady=5)
        self.time_var = tk.StringVar(value=format_milliseconds(rule.value) if rule and rule.condition_type == 2 else "12:20.000")
        self.time_entry = ttk.Entry(tab, textvariable=self.time_var)
        self.time_entry.grid(row=row, column=1, sticky="ew", padx=8, pady=5)
        self.time_button = ttk.Button(tab, text="Set time...", command=self._prompt_time)
        self.time_button.grid(row=row, column=2, padx=(0, 8), pady=5)
        self._update_time_controls()

    def _build_reward_tab(self) -> None:
        tab = self.reward_tab
        tab.columnconfigure(1, weight=1)
        self.reward = self.data.reward_rules[self.event.reward_indices[0]] if len(self.event.reward_indices) == 1 else None
        if not self.reward:
            ttk.Label(
                tab,
                text=(
                    f"Event {self.event.number} has {len(self.event.reward_indices)} existing reward slot(s). "
                    "This release edits one existing fixed-size slot only; adding or removing rewards remains blocked."
                ),
                wraplength=820,
                justify="left",
            ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=12)
            return

        ttk.Label(
            tab,
            text=(
                "The event-to-reward mapping and 8-byte record layout are confirmed. Car/track replacement is now guarded, "
                "and fixed-slot reward edits pass the same validation audit used by the randomizer. A runtime unlock check is still recommended after changing a payload."
            ),
            wraplength=820,
            justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        ttk.Label(tab, text="Reward type").grid(row=1, column=0, sticky="w", padx=8, pady=5)
        self.reward_type_var = tk.StringVar(value="Car" if self.reward.reward_type == 0 else "Track")
        reward_type_combo = ttk.Combobox(tab, textvariable=self.reward_type_var, values=("Car", "Track"), state="readonly")
        reward_type_combo.grid(row=1, column=1, sticky="ew", padx=8, pady=5)
        reward_type_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_reward_objects())

        ttk.Label(tab, text="Reward object").grid(row=2, column=0, sticky="w", padx=8, pady=5)
        self.reward_object_var = tk.StringVar()
        self.reward_object_combo = ttk.Combobox(tab, textvariable=self.reward_object_var, state="readonly")
        self.reward_object_combo.grid(row=2, column=1, sticky="ew", padx=8, pady=5)

        ttk.Label(tab, text="Track/car variant").grid(row=3, column=0, sticky="w", padx=8, pady=5)
        self.reward_variant_var = tk.StringVar(value=str(self.reward.variant))
        ttk.Combobox(tab, textvariable=self.reward_variant_var, values=("0", "1"), state="readonly", width=12).grid(
            row=3, column=1, sticky="w", padx=8, pady=5
        )
        ttk.Label(
            tab,
            text="Track: 0 = base course, 1 = II variant. Clean car rewards use variant 1.",
            wraplength=700,
            justify="left",
        ).grid(row=4, column=1, sticky="w", padx=8, pady=(0, 8))

        ttk.Label(tab, text="Reward requirement").grid(row=5, column=0, sticky="w", padx=8, pady=5)
        self.reward_condition_var = tk.StringVar()
        reward_values = [f"Finish {place}{self._ordinal_suffix(place)}" for place in range(1, 9)] + ["Beat time"]
        reward_combo = ttk.Combobox(tab, textvariable=self.reward_condition_var, values=reward_values, state="readonly")
        reward_combo.grid(row=5, column=1, sticky="ew", padx=8, pady=5)
        reward_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_reward_time_controls())
        if self.reward.condition_value <= 8:
            self.reward_condition_var.set(f"Finish {self.reward.condition_value}{self._ordinal_suffix(self.reward.condition_value)}")
        else:
            self.reward_condition_var.set("Beat time")

        ttk.Label(tab, text="Reward time").grid(row=6, column=0, sticky="w", padx=8, pady=5)
        self.reward_time_var = tk.StringVar(
            value=format_milliseconds(self.reward.condition_value) if self.reward.condition_value > 8 else "12:20.000"
        )
        self.reward_time_entry = ttk.Entry(tab, textvariable=self.reward_time_var)
        self.reward_time_entry.grid(row=6, column=1, sticky="ew", padx=8, pady=5)
        self._refresh_reward_objects()
        self._update_reward_time_controls()

    def _refresh_reward_objects(self) -> None:
        if not self.reward:
            return
        self.reward_object_display_to_id.clear()
        values = []
        if self.reward_type_var.get() == "Car":
            for index, name in sorted(self.data.cars.items()):
                display = f"{index:02d} — {name}"
                self.reward_object_display_to_id[display] = index
                values.append(display)
        else:
            # Reward records use the track family's base code. Keep one display per base ID.
            seen = set()
            for code, definition in sorted(self.data.tracks.items()):
                base = code
                if code in {0x0E, 0x0F, 0x10}: base = code - 3
                elif code in {0x18, 0x19, 0x1A}: base = code - 3
                elif code in {0x22, 0x23, 0x24}: base = code - 3
                elif code in {0x2C, 0x2D, 0x2E}: base = code - 3
                elif code in {0x40, 0x41, 0x42}: base = code - 3
                if base in seen:
                    continue
                seen.add(base)
                base_name = self.data.track_name(base)
                display = f"0x{base:02X} — {base_name}"
                self.reward_object_display_to_id[display] = base
                values.append(display)
        self.reward_object_combo.configure(values=values)
        current_id = self.reward.object_id
        current = next((display for display, value in self.reward_object_display_to_id.items() if value == current_id), "")
        if current:
            self.reward_object_var.set(current)
        elif values:
            self.reward_object_var.set(values[0])

    def _update_reward_time_controls(self) -> None:
        if not self.reward:
            return
        state = "normal" if self.reward_condition_var.get() == "Beat time" else "disabled"
        self.reward_time_entry.configure(state=state)

    def _build_opponents_tab(self) -> None:
        tab = self.opponents_tab
        tab.rowconfigure(1, weight=1)
        tab.columnconfigure(0, weight=1)
        ttk.Label(
            tab,
            text=(
                "Phase 3 adds variable-length eligibility and opponent lists. All roster edits remain staged until the main save. "
                "The allocator reuses existing/free table entries first; optional fixed-size table reflow consumes only verified "
                "Championship name padding and keeps FRONTB's total size unchanged."
            ), wraplength=860, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        pane = ttk.PanedWindow(tab, orient="vertical")
        pane.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        eligibility_box = ttk.LabelFrame(pane, text=f"Eligible cars ({len(self.event.eligibility_indices)})")
        eligibility_box.rowconfigure(1, weight=1)
        eligibility_box.columnconfigure(0, weight=1)
        toolbar = ttk.Frame(eligibility_box)
        toolbar.grid(row=0, column=0, sticky="ew", padx=5, pady=5)
        toolbar.columnconfigure(2, weight=1)
        self.eligibility_edit_button = ttk.Button(toolbar, text="Edit eligibility...", command=self._open_eligibility_editor)
        self.eligibility_edit_button.grid(row=0, column=0, padx=(0, 5))
        ttk.Button(toolbar, text="Reset staged eligibility", command=self._reset_eligibility_plan).grid(row=0, column=1, padx=(0, 8))
        self.eligibility_status_var = tk.StringVar(value=self.eligibility_plan.summary)
        ttk.Label(toolbar, textvariable=self.eligibility_status_var, wraplength=550, justify="left").grid(row=0, column=2, sticky="w")
        self.eligibility_tree = ttk.Treeview(
            eligibility_box, columns=("slot", "index", "car", "name", "variant", "usage", "offset"), show="headings"
        )
        for key, label, width in (("slot", "Slot", 50), ("index", "Table", 60), ("car", "Car index", 75), ("name", "Car", 180), ("variant", "Variant/wildcard", 110), ("usage", "Shared by events", 145), ("offset", "Offset", 110)):
            self.eligibility_tree.heading(key, text=label)
            self.eligibility_tree.column(key, width=width, stretch=key in {"name", "usage"})
        self.eligibility_tree.grid(row=1, column=0, sticky="nsew")
        self.eligibility_tree.bind("<Double-1>", lambda _event: self._open_eligibility_editor())
        self._refresh_eligibility_tree()
        pane.add(eligibility_box, weight=1)

        opponents_box = ttk.LabelFrame(pane, text=f"Opponents ({len(self.event.opponent_indices)}) — Phase 3")
        opponents_box.rowconfigure(1, weight=1)
        opponents_box.columnconfigure(0, weight=1)
        opponent_toolbar = ttk.Frame(opponents_box)
        opponent_toolbar.grid(row=0, column=0, sticky="ew", padx=5, pady=5)
        opponent_toolbar.columnconfigure(2, weight=1)
        self.opponent_edit_button = ttk.Button(opponent_toolbar, text="Edit opponents...", command=self._open_opponent_editor)
        self.opponent_edit_button.grid(row=0, column=0, padx=(0, 5))
        ttk.Button(opponent_toolbar, text="Reset staged opponents", command=self._reset_opponent_plan).grid(row=0, column=1, padx=(0, 8))
        self.opponent_status_var = tk.StringVar(value=self.opponent_plan.summary)
        ttk.Label(opponent_toolbar, textvariable=self.opponent_status_var, wraplength=550, justify="left").grid(row=0, column=2, sticky="w")
        self.opponents_tree = ttk.Treeview(
            opponents_box, columns=("slot", "index", "car", "name", "skin", "difficulty", "usage", "offset"), show="headings"
        )
        for key, label, width in (("slot", "Slot", 50), ("index", "Roster", 65), ("car", "Car index", 75), ("name", "Car", 180), ("skin", "Skin", 60), ("difficulty", "AI", 55), ("usage", "Used by", 130), ("offset", "Offset", 110)):
            self.opponents_tree.heading(key, text=label)
            self.opponents_tree.column(key, width=width, stretch=key in {"name", "usage"})
        self.opponents_tree.grid(row=1, column=0, sticky="nsew")
        self.opponents_tree.bind("<Double-1>", lambda _event: self._open_opponent_editor())
        self._refresh_opponents_tree()
        pane.add(opponents_box, weight=1)

    def _open_eligibility_editor(self) -> None:
        if not self.event.eligibility_indices:
            messagebox.showerror("Eligibility editor", "This event has no decoded eligibility entries.", parent=self)
            return
        ChampionshipEligibilityEditorDialog(
            self, data=self.data, event_number=self.event.number,
            current_plan=self.eligibility_plan, on_staged=self._stage_eligibility_plan,
        )

    def _stage_eligibility_plan(self, plan: EligibilityEditPlan) -> None:
        self.eligibility_plan = plan
        self.eligibility_status_var.set("STAGED — " + plan.summary)
        self._refresh_eligibility_tree()

    def _reset_eligibility_plan(self) -> None:
        start = self.event.eligibility_indices[0] if self.event.eligibility_indices else 0
        cars = tuple(self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices)
        self.eligibility_plan = EligibilityEditPlan(
            mode="current", start_index=start, count=self.event.eligibility_count, car_indices=cars,
            summary="Current eligibility list; no staged changes",
        )
        self.eligibility_status_var.set(self.eligibility_plan.summary)
        self._refresh_eligibility_tree()

    def _refresh_eligibility_tree(self) -> None:
        if not hasattr(self, "eligibility_tree"):
            return
        self.eligibility_tree.delete(*self.eligibility_tree.get_children())
        consumers = {}
        for event in self.data.events:
            for index in event.eligibility_indices:
                consumers.setdefault(index, []).append(event.number)
        if self.eligibility_plan.mode == "redirect":
            indices = tuple(range(self.eligibility_plan.start_index, self.eligibility_plan.start_index + self.eligibility_plan.count))
            cars = tuple(self.data.eligibility_entries[index].car_index for index in indices)
        elif self.eligibility_plan.mode == "custom":
            indices = tuple(-1 for _ in self.eligibility_plan.car_indices)
            cars = self.eligibility_plan.car_indices
        else:
            indices = self.event.eligibility_indices
            cars = self.eligibility_plan.car_indices
        for slot, (index, car_index) in enumerate(zip(indices, cars), 1):
            if index >= 0:
                item = self.data.eligibility_entries[index]
                shared = ", ".join(f"{number:02d}" for number in consumers.get(index, []))
                table_text = index
                variant_text = f"0x{item.variant_or_wildcard:04X}"
                offset_text = f"0x{item.decoded_offset:08X}"
            else:
                shared = "allocator on save"
                table_text = "new/reuse"
                variant_text = "0xFFFF"
                offset_text = "pending"
            self.eligibility_tree.insert(
                "", "end",
                values=(slot, table_text, car_index, self.data.car_name(car_index), variant_text, shared, offset_text),
            )

    def _open_opponent_editor(self) -> None:
        ChampionshipOpponentEditorDialog(
            self, data=self.data, event_number=self.event.number,
            current_plan=self.opponent_plan, on_staged=self._stage_opponent_plan,
        )

    def _stage_opponent_plan(self, plan: OpponentEditPlan) -> None:
        self.opponent_plan = plan
        self.opponent_status_var.set("STAGED — " + plan.summary)
        self._refresh_opponents_tree()

    def _reset_opponent_plan(self) -> None:
        entries = tuple(self.data.opponents[index] for index in self.event.opponent_indices)
        self.opponent_plan = OpponentEditPlan(
            mode="current",
            entry_indices=tuple(self.event.opponent_indices),
            car_indices=tuple(item.car_id for item in entries),
            skin_ids=tuple(item.skin_id for item in entries),
            difficulties=tuple(item.difficulty for item in entries),
            summary="Current opponent roster; no staged changes",
        )
        self.opponent_status_var.set(self.opponent_plan.summary)
        self._refresh_opponents_tree()

    def _refresh_opponents_tree(self) -> None:
        if not hasattr(self, "opponents_tree"):
            return
        self.opponents_tree.delete(*self.opponents_tree.get_children())
        consumers = opponent_entry_consumers(self.data)
        if self.opponent_plan.mode == "custom":
            indices = tuple(-1 for _ in self.opponent_plan.car_indices)
        else:
            indices = self.opponent_plan.entry_indices
        for slot, (index, car_index, skin_id, difficulty) in enumerate(
            zip(indices, self.opponent_plan.car_indices, self.opponent_plan.skin_ids, self.opponent_plan.difficulties), 1
        ):
            if index >= 0:
                item = self.data.opponents[index]
                usage = ", ".join(f"E{event:02d}/S{slot_num}" for event, slot_num in consumers.get(index, ()))
                roster_text = index
                offset_text = f"0x{item.decoded_offset:08X}"
            else:
                usage = "allocator on save"
                roster_text = "new/reuse"
                offset_text = "pending"
            self.opponents_tree.insert(
                "", "end",
                values=(
                    slot, roster_text, car_index, self.data.car_name(car_index),
                    "auto" if skin_id == 0xFF else skin_id, difficulty, usage, offset_text,
                ),
            )

    def _build_raw_tab(self) -> None:
        tab = self.raw_tab
        tab.rowconfigure(0, weight=1); tab.columnconfigure(0, weight=1)
        text = tk.Text(tab, wrap="word", font=("Consolas", 9))
        text.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        lines = [
            "CONFIRMED",
            "  FRONTB event type, class, race track, completion type/value.",
            "  FE_ENGLISH title and description IDs/slots; fixed-size CP1252 editing.",
            "  Eligibility entries are 0xFFFF wildcard + GLOBALB car index; events reference contiguous ranges.",
            "  Phase 3 can add/remove eligible cars by allocating a variable contiguous list.",
            f"  Phase 3 can add/remove opponents up to {EVENT_OPPONENT_MAX_SLOTS} fixed event-record index slots.",
            "  Table allocation reuses identical/free records first and can consume aligned zero name padding without growing FRONTB.",
            "  Existing reward: type (car/track), object ID, variant, requirement.",
            "",
            "STILL UNRESOLVED / BLOCKED",
            "  Campaign event unlock/progression links.",
            "  Adding/removing reward records.",
            "  Repacking longer localized strings or changing table offsets.",
            "  Eligibility variant/wildcard meanings beyond clean 0xFFFF.",
            "  Growing either table beyond the remaining shared name-padding budget.",
            "  Opponent reserved-byte semantics; skin/color and AI difficulty still require in-game validation.",
            "",
            f"Event record: 0x{self.event.record_offset:08X}",
            f"Title ID: {self.event.title_string_id} (0x{self.event.title_string_id:08X})",
            f"Description ID: {self.event.description_string_id} (0x{self.event.description_string_id:08X})",
            f"Eligibility indices: {list(self.event.eligibility_indices)}",
            f"Race configuration indices: {list(self.event.race_config_indices)}",
            f"Reward indices: {list(self.event.reward_indices)}",
            f"Opponent indices: {list(self.event.opponent_indices)}",
        ]
        for slot, index in enumerate(self.event.race_config_indices, 1):
            race = self.data.race_configuration(index)
            lines.append(f"Race {slot}: cfg {index} @0x{race.decoded_offset:08X} [{race.raw_hex}]")
        if self.event.completion_rule:
            rule = self.event.completion_rule
            lines.append(f"Completion @0x{rule.decoded_offset:08X}: type={rule.condition_type}, event={rule.event_number}, value={rule.value}")
        for index in self.event.reward_indices:
            reward = self.data.reward_rules[index]
            lines.append(f"Reward {index} @0x{reward.decoded_offset:08X}: {reward.raw_hex}")
        text.insert("1.0", "\n".join(lines)); text.configure(state="disabled")

    def _completion_selected(self, _event=None) -> None:
        self._update_time_controls()
        if self.completion_var.get() == "Beat time":
            self._prompt_time()

    def _update_time_controls(self) -> None:
        state = "normal" if self.completion_var.get() == "Beat time" else "disabled"
        self.time_entry.configure(state=state); self.time_button.configure(state=state)

    def _prompt_time(self) -> None:
        value = simpledialog.askstring("Time-trial completion target", "Enter minute:second.millisecond", initialvalue=self.time_var.get(), parent=self)
        if value is None:
            return
        try:
            self.time_var.set(format_milliseconds(parse_milliseconds(value)))
        except ValueError as exc:
            messagebox.showerror("Invalid time", str(exc), parent=self)

    def _completion_values(self) -> tuple[int, int]:
        if self.completion_var.get() == "Beat time":
            return 2, parse_milliseconds(self.time_var.get())
        match = re.match(r"Finish\s+(\d+)", self.completion_var.get())
        if not match:
            raise ValueError("Select a supported completion rule.")
        return 1, int(match.group(1))

    def _reward_values(self) -> tuple[int, int, int, int]:
        if not self.reward:
            raise ValueError("This event has no editable reward slot.")
        reward_type = 0 if self.reward_type_var.get() == "Car" else 1
        display = self.reward_object_var.get()
        if display not in self.reward_object_display_to_id:
            raise ValueError("Select a reward object.")
        object_id = self.reward_object_display_to_id[display]
        variant = int(self.reward_variant_var.get())
        if self.reward_condition_var.get() == "Beat time":
            condition = parse_milliseconds(self.reward_time_var.get())
        else:
            match = re.match(r"Finish\s+(\d+)", self.reward_condition_var.get())
            if not match:
                raise ValueError("Select a reward requirement.")
            condition = int(match.group(1))
        return reward_type, object_id, variant, condition

    def _save(self) -> None:
        try:
            type_display = self.event_type_var.get()
            if type_display not in self.type_display_to_code:
                raise ValueError("Select a supported event type.")
            event_type = self.type_display_to_code[type_display]
            if event_type in HOT_PURSUIT_ONLY_EVENT_TYPES and not messagebox.askyesno(
                "Experimental Championship event type",
                "This type is used by Hot Pursuit but not by clean Championship events and may require additional fields. Continue?",
                parent=self,
            ):
                return
            track_codes = tuple(self.track_display_to_code[var.get()] for var in self.track_vars)
            lap_counts = tuple(int(var.get()) for var in self.lap_vars)
            traffic_density_percents = tuple(int(var.get()) for var in self.traffic_density_vars)
            condition_type, condition_value = self._completion_values()

            request_kwargs = dict(
                event_number=self.event.number,
                expected_decoded_sha256=self.expected_sha256,
                internal_name=self.internal_name_var.get(),
                event_type_code=event_type,
                class_tier=int(self.class_var.get()),
                track_codes=track_codes,
                lap_counts=lap_counts,
                traffic_density_percents=traffic_density_percents,
                completion_condition_type=condition_type,
                completion_value=condition_value,
                note=f"v0.12.28 structured edit for Championship Event {self.event.number}",
            )
            if self.eligibility_plan.mode == "redirect":
                request_kwargs.update(eligibility_start_index=self.eligibility_plan.start_index, eligibility_count=self.eligibility_plan.count)
            elif self.eligibility_plan.mode == "replace":
                request_kwargs.update(
                    eligibility_car_indices=self.eligibility_plan.car_indices,
                    allow_shared_eligibility_write=self.eligibility_plan.allow_shared,
                )
            elif self.eligibility_plan.mode == "custom":
                request_kwargs.update(
                    eligibility_custom_car_indices=self.eligibility_plan.car_indices,
                    allow_experimental_table_reflow=self.eligibility_plan.allow_reflow,
                )
            if self.opponent_plan.mode == "redirect":
                request_kwargs.update(opponent_entry_indices=self.opponent_plan.entry_indices)
            elif self.opponent_plan.mode == "replace":
                request_kwargs.update(
                    opponent_car_indices=self.opponent_plan.car_indices,
                    opponent_skin_ids=self.opponent_plan.skin_ids,
                    opponent_difficulties=self.opponent_plan.difficulties,
                    allow_shared_opponent_write=self.opponent_plan.allow_shared,
                )
            elif self.opponent_plan.mode == "custom":
                request_kwargs.update(
                    opponent_custom_car_indices=self.opponent_plan.car_indices,
                    opponent_custom_skin_ids=self.opponent_plan.skin_ids,
                    opponent_custom_difficulties=self.opponent_plan.difficulties,
                    allow_experimental_table_reflow=(
                        bool(request_kwargs.get("allow_experimental_table_reflow"))
                        or self.opponent_plan.allow_reflow
                    ),
                )
            if self.reward:
                reward_type, object_id, variant, reward_condition = self._reward_values()
                request_kwargs.update(
                    reward_type=reward_type,
                    reward_object_id=object_id,
                    reward_variant=variant,
                    reward_condition_value=reward_condition,
                )
            request = ChampionshipEventEditRequest(**request_kwargs)

            language_replacements = {}
            if self.language_data and self.language_path:
                language_replacements = {
                    self.event.title_string_id: self.visible_title_var.get(),
                    self.event.description_string_id: self._storage_text(self.description_text.get("1.0", "end-1c")),
                }
                # Prevalidate before any file is written.
                build_edited_language_bytes(self.language_path.read_bytes(), language_replacements)

            frontb_changed = self._frontb_values_changed(request)
            language_changed = bool(
                self.language_data
                and any(self.language_data.text(string_id) != text for string_id, text in language_replacements.items())
            )
            if not frontb_changed and not language_changed:
                raise ValueError("No event values changed.")
            if request.allow_experimental_table_reflow and (
                request.eligibility_custom_car_indices is not None
                or request.opponent_custom_car_indices is not None
            ):
                if not messagebox.askyesno(
                    "Experimental Championship table reflow",
                    "The allocator may need to consume zero padding from the Championship name chunk to append new "
                    "eligibility/opponent table records. FRONTB remains the same total size and is fully reparsed and "
                    "synchronized, but the expanded table layout still needs its first in-game validation. Continue?",
                    parent=self,
                ):
                    return
            if not messagebox.askyesno(
                "Save Championship event changes?",
                "Save the verified FRONTB and/or FE_ENGLISH fields? Backups will be retained and all written files will be re-read for verification.",
                parent=self,
            ):
                return
            self.save_button.configure(state="disabled")

            def task() -> None:
                old_lzc = self.pair.lzc_path.read_bytes() if self.pair.lzc_path else b""
                old_bun = self.pair.bun_path.read_bytes() if self.pair.bun_path else b""
                frontb_result = None
                language_result = None
                try:
                    if frontb_changed:
                        frontb_result = apply_championship_event_edit(self.pair, request, globalb_path=self.globalb_path)
                    if language_changed and self.language_path:
                        language_result = apply_frontend_language_edit(
                            self.language_path,
                            language_replacements,
                            expected_sha256=self.language_expected_sha256,
                            note=f"v0.12.22 visible text edit for Championship Event {self.event.number}",
                        )
                except Exception:
                    if frontb_result and self.pair.lzc_path and self.pair.bun_path:
                        self.pair.lzc_path.write_bytes(old_lzc)
                        self.pair.bun_path.write_bytes(old_bun)
                    self._post_ui(lambda: self.save_button.configure(state="normal"))
                    raise
                result = StructuredChampionshipSaveResult(self.event.number, frontb_result, language_result)
                self._post_ui(lambda: self._finish_save(result))

            if self.run_background:
                self.run_background(f"Save Championship Event {self.event.number}", task)
            else:
                task()
        except Exception as exc:
            messagebox.showerror("Championship event edit failed", str(exc), parent=self)

    def _frontb_values_changed(self, request: ChampionshipEventEditRequest) -> bool:
        if request.internal_name != self.event.internal_name:
            return True
        if request.event_type_code != self.event.event_type_code or request.class_tier != self.event.class_tier:
            return True
        current_tracks = tuple(self.data.race_configuration(index).track_code for index in self.event.race_config_indices)
        if request.track_codes != current_tracks:
            return True
        current_laps = tuple(self.data.race_configuration(index).lap_count for index in self.event.race_config_indices)
        if request.lap_counts != current_laps:
            return True
        current_traffic = tuple(
            self.data.race_configuration(index).traffic_density_percent for index in self.event.race_config_indices
        )
        if request.traffic_density_percents != current_traffic:
            return True
        rule = self.event.completion_rule
        if rule and (request.completion_condition_type != rule.condition_type or request.completion_value != rule.value):
            return True
        if request.eligibility_start_index is not None or request.eligibility_count is not None:
            current_start = self.event.eligibility_indices[0] if self.event.eligibility_indices else 0
            if request.eligibility_start_index != current_start or request.eligibility_count != self.event.eligibility_count:
                return True
        if request.eligibility_car_indices is not None:
            current_cars = tuple(self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices)
            if tuple(request.eligibility_car_indices) != current_cars:
                return True
        if request.eligibility_custom_car_indices is not None:
            current_cars = tuple(self.data.eligibility_entries[index].car_index for index in self.event.eligibility_indices)
            if tuple(request.eligibility_custom_car_indices) != current_cars:
                return True
        if request.opponent_entry_indices is not None:
            if tuple(request.opponent_entry_indices) != tuple(self.event.opponent_indices):
                return True
        if request.opponent_car_indices is not None:
            current_entries = tuple(self.data.opponents[index] for index in self.event.opponent_indices)
            if tuple(request.opponent_car_indices) != tuple(item.car_id for item in current_entries):
                return True
            if tuple(request.opponent_skin_ids or ()) != tuple(item.skin_id for item in current_entries):
                return True
            if tuple(request.opponent_difficulties or ()) != tuple(item.difficulty for item in current_entries):
                return True
        if request.opponent_custom_car_indices is not None:
            current_entries = tuple(self.data.opponents[index] for index in self.event.opponent_indices)
            if tuple(request.opponent_custom_car_indices) != tuple(item.car_id for item in current_entries):
                return True
            if tuple(request.opponent_custom_skin_ids or ()) != tuple(item.skin_id for item in current_entries):
                return True
            if tuple(request.opponent_custom_difficulties or ()) != tuple(item.difficulty for item in current_entries):
                return True
        if self.reward and self.event.reward_indices:
            reward = self.reward
            if (
                request.reward_type != reward.reward_type
                or request.reward_object_id != reward.object_id
                or request.reward_variant != reward.variant
                or request.reward_condition_value != reward.condition_value
            ):
                return True
        return False

    def _finish_save(self, result: StructuredChampionshipSaveResult) -> None:
        frontb_count = len(result.frontb_result.changes) if result.frontb_result else 0
        language_count = len(result.language_result.changes) if result.language_result else 0
        self.log(
            f"Saved Championship Event {result.event_number}: {frontb_count} FRONTB change(s), "
            f"{language_count} language change(s)"
        )
        self.on_saved(result)
        messagebox.showinfo(
            "Championship event saved",
            f"Saved and verified {frontb_count} FRONTB field change(s) and {language_count} language string change(s).\n\n"
            "FRONTB.LZC/BUN remain synchronized. Use Create ISO before testing.",
            parent=self,
        )
        self.destroy()
