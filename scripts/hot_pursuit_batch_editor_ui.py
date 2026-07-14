#!/usr/bin/env python3
"""Staged Hot Pursuit primary-completion batch editor."""
from __future__ import annotations

from typing import Optional

from championship_batch_editor_ui import ChampionshipBatchEditorFrame, completion_display
from hot_pursuit_campaign import (
    apply_hot_pursuit_completion_batch,
    build_hot_pursuit_hardcore_edits,
)

try:
    from tkinter import messagebox
except Exception:  # pragma: no cover
    messagebox = None


class HotPursuitBatchEditorFrame(ChampionshipBatchEditorFrame):
    """Championship-style batch UI for the primary Hot Pursuit completion row.

    Hot Pursuit events may have additional progression rows. The manual batch
    editor intentionally edits only the primary row while preserving every
    additional row. The seeded randomizer handles all rows explicitly.
    """

    def _build_ui(self) -> None:
        super()._build_ui()
        try:
            intro = self.grid_slaves(row=0, column=0)[0]
            intro.configure(text="Staged Hot Pursuit completion editor")
            labels = intro.winfo_children()
            if labels:
                labels[0].configure(
                    text=(
                        "Stage primary completion-rule changes across all 32 Hot Pursuit events, review them, then save once. "
                        "Events with multiple completion/progression rows keep their additional rows unchanged. FRONTB.LZC is "
                        "recompressed once and FRONTB.BUN is regenerated and verified automatically."
                    )
                )
        except Exception:
            pass

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if not self.data:
            return
        for event in sorted(self.data.events, key=lambda item: item.number):
            rule = event.completion_rule
            current = rule.description if rule else "Unmapped"
            extra_count = sum(1 for item in self.data.completion_rules if item.event_number == event.number) - (1 if rule else 0)
            if extra_count > 0:
                current += f" (+{extra_count} additional row{'s' if extra_count != 1 else ''} preserved)"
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

    def _stage_hardcore(self) -> None:
        if not self.data:
            return
        try:
            seconds = float(self.reduction_seconds_var.get().strip())
            if seconds < 0 or seconds > 600:
                raise ValueError("Timed-event reduction must be between 0 and 600 seconds.")
            edits = build_hot_pursuit_hardcore_edits(
                self.data,
                time_reduction_ms=int(round(seconds * 1000)),
                baseline_data=self.baseline_data,
            )
            self.staged = {item.event_number: item for item in edits}
            position_count = sum(1 for item in edits if item.condition_type == 1)
            timed_count = sum(1 for item in edits if item.condition_type == 2)
            self._populate_preserving(1)
            self.pending_var.set(
                f"Hot Pursuit Hardcore staged: {len(edits)} changed event(s) — "
                f"{position_count} position, {timed_count} timed primary rows."
            )
        except Exception as exc:
            messagebox.showerror("Hot Pursuit Hardcore preset failed", str(exc), parent=self)

    def _apply_staged(self) -> None:
        if not self.data or not self.pair:
            messagebox.showwarning("Hot Pursuit not loaded", "Load the synchronized FRONTB pair first.", parent=self)
            return
        edits = tuple(self.staged[number] for number in sorted(self.staged))
        if not edits:
            messagebox.showinfo("No pending changes", "Stage one or more events before applying.", parent=self)
            return
        if not messagebox.askyesno(
            "Apply staged Hot Pursuit changes?",
            (
                f"Apply {len(edits)} staged primary-rule change(s) in one FRONTB save?\n\n"
                "Additional Hot Pursuit completion/progression rows remain untouched. "
                "FRONTB.LZC will be recompressed once and FRONTB.BUN regenerated automatically."
            ),
            parent=self,
        ):
            return
        self.apply_button.configure(state="disabled")
        self.hardcore_button.configure(state="disabled")
        self.clear_button.configure(state="disabled")

        def task() -> None:
            try:
                result = apply_hot_pursuit_completion_batch(
                    self.pair,
                    edits,
                    expected_decoded_sha256=self.expected_sha256,
                    globalb_path=self.globalb_path,
                    note="v0.12.37 staged Hot Pursuit primary completion batch edit",
                )
            except Exception:
                self._post_ui(self._enable_after_failure)
                raise
            self._post_ui(lambda: self._finish_apply(result))

        if self.run_background:
            self.run_background("Apply staged Hot Pursuit campaign changes", task)
        else:
            task()
