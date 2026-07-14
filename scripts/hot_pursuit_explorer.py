#!/usr/bin/env python3
"""Championship-parity Hot Pursuit event explorer, editor, and randomizer UI."""
from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

from championship_explorer import (
    CampaignCandidate,
    CampaignEventSlot,
    ChampionshipEventExplorerFrame,
    ChampionshipScanResult,
    SpeechEventDictionary,
    analyze_candidate,
    discover_likely_sources,
    load_candidate_data,
)
from championship_race_editor import (
    ChampionshipData,
    FrontbPair,
    _pair_decoded_bytes,
    discover_frontb_pair,
    discover_globalb,
    parse_globalb_car_catalog,
    parse_globalb_track_catalog,
    parse_hot_pursuit_bytes,
    resolve_frontb_pair,
)
from frontend_language import (
    FrontendLanguageData,
    discover_frontend_language,
    parse_frontend_language_file,
)
from hot_pursuit_batch_editor_ui import HotPursuitBatchEditorFrame
from hot_pursuit_campaign import completion_rules_for_event
from hot_pursuit_explorer_phase1 import HotPursuitEventEditorDialog
from hot_pursuit_randomizer_ui import HotPursuitRandomizerDialog


def _parse_hot_pursuit_file(path: Path, *, globalb_path: Optional[Path] = None) -> ChampionshipData:
    decoded, compressed = load_candidate_data(Path(path))
    tracks = parse_globalb_track_catalog(globalb_path) if globalb_path else None
    cars = parse_globalb_car_catalog(globalb_path)
    return parse_hot_pursuit_bytes(
        decoded,
        source_path=str(path),
        compressed=compressed,
        tracks=tracks,
        cars=cars,
    )


def analyze_hot_pursuit_candidate(
    path: Path,
    root: Path,
) -> Tuple[CampaignCandidate, Optional[SpeechEventDictionary]]:
    """Reuse the mature candidate scanner, but score the Hot Pursuit sibling."""
    candidate, dictionary = analyze_candidate(path, root)
    try:
        decoded, compressed = load_candidate_data(path)
        data = parse_hot_pursuit_bytes(decoded, source_path=str(path), compressed=compressed)
    except Exception:
        data = None
    if data is not None:
        candidate.score += 650
        candidate.reasons.append(
            f"decoded Hot Pursuit container with {len(data.events)} event records and "
            f"{len(data.race_configurations)} race configurations (+650)"
        )
        # Reuse the legacy field names so the shared candidate UI can remain a
        # literal clone of Championship without duplicating its data classes.
        candidate.championship_detected = True
        candidate.championship_container_offset = data.container_offset
        candidate.championship_event_count = len(data.events)
        candidate.championship_race_config_count = len(data.race_configurations)
    else:
        candidate.championship_detected = False
        candidate.championship_container_offset = -1
        candidate.championship_event_count = 0
        candidate.championship_race_config_count = 0
    return candidate, dictionary


def build_hot_pursuit_event_slots(
    dictionary: Optional[SpeechEventDictionary],
    data: Optional[ChampionshipData],
) -> List[CampaignEventSlot]:
    values: List[str] = []
    if dictionary:
        group = next((item for item in dictionary.groups if item.name == "eventType"), None)
        if group:
            values = group.values
    events = {event.number: event for event in data.events} if data else {}
    slots: List[CampaignEventSlot] = []
    for number in range(1, 33):
        slot = CampaignEventSlot(
            number=number,
            enum_value=values[number - 1] if number - 1 < len(values) else f"Hot Pursuit Event {number:02d}",
        )
        event = events.get(number)
        if event and data:
            races = [data.race_configuration(index) for index in event.race_config_indices]
            rules = completion_rules_for_event(data, event.number)
            slot.title_reference = f"Localization ID {event.title_string_id}"
            slot.internal_name = event.internal_name
            slot.event_type = event.event_type_name
            slot.class_tier = str(event.class_tier)
            slot.race_configurations = " | ".join(
                f"slot {pos}: cfg {event.race_config_indices[pos - 1]} @0x{race.decoded_offset:08X} [{race.raw_hex}]"
                for pos, race in enumerate(races, 1)
            ) or "No race configurations"
            slot.completion_rule = " | ".join(rule.description for rule in rules) or "No completion rows"
            slot.track_reference = " | ".join(
                f"slot {pos}: 0x{race.track_code:02X} {data.track_name(race.track_code)}"
                for pos, race in enumerate(races, 1)
            ) or "No mapped track"
            slot.reward_reference = " | ".join(
                data.reward_description(data.reward_rules[index]) for index in event.reward_indices
            ) or "No reward slot"
            slot.unlock_links = (
                f"{len(rules)} completion/progression row(s) decoded; downstream event-link semantics remain under research"
            )
            slot.eligibility = ", ".join(
                data.car_name(data.eligibility_entries[index].car_index) for index in event.eligibility_indices
            ) or "No explicit eligible-car entries"
            slot.retail_record_offset = f"FRONTB decoded @0x{event.record_offset:08X}"
            slot.confidence = (
                "Hot Pursuit event, race, completion, eligibility, reward, and opponent records decoded"
            )
        slots.append(slot)
    return slots


def _hot_pursuit_findings(
    dictionary: Optional[SpeechEventDictionary],
    dictionary_source: str,
    data: Optional[ChampionshipData],
    source: str,
) -> Tuple[List[str], List[str]]:
    confirmed: List[str] = []
    unresolved: List[str] = []
    if dictionary:
        confirmed.append(f"Schema/event dictionary detected in {dictionary_source}.")
    if data:
        confirmed.extend((
            f"{source} contains the Hot Pursuit sibling container at decoded 0x{data.container_offset:08X}.",
            f"Decoded {len(data.events)} event records, {len(data.race_configurations)} race configurations, "
            f"{len(data.completion_rules)} completion/progression rows, {len(data.reward_rules)} rewards, "
            f"{len(data.eligibility_entries)} eligibility rows, and {len(data.opponents)} opponent presets.",
            "Event types 5 and 6 are confirmed as Delivery/Point-to-Point and Pursuit Challenge roles.",
            "Type-6 player police-car selection is controlled by event eligibility; racer targets use opponent presets.",
        ))
    else:
        unresolved.append("A validated Hot Pursuit campaign container was not found in the selected candidate.")
    unresolved.extend((
        "Ambient police unit selection and police reinforcement composition during non-type-6 events",
        "Exact unlock-link semantics for every additional completion/progression row",
        "Whether police spawn tables live in FRONTB, GLOBALB, track data, or executable logic",
    ))
    return confirmed, unresolved


def scan_hot_pursuit_sources(
    root: Path,
    *,
    extra_paths: Sequence[Path] = (),
    log: Optional[Callable[[str], None]] = None,
) -> ChampionshipScanResult:
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(root)
    emit = log or (lambda _message: None)
    candidates: List[CampaignCandidate] = []
    dictionary = None
    dictionary_source = ""
    paths = discover_likely_sources(root, extra_paths)
    emit(f"Hot Pursuit scan: inspecting {len(paths)} likely source files")
    for index, path in enumerate(paths, 1):
        try:
            candidate, found_dictionary = analyze_hot_pursuit_candidate(path, root)
        except Exception as exc:
            emit(f"Hot Pursuit scan skipped {path}: {exc}")
            continue
        if candidate.score > 0:
            candidates.append(candidate)
        if found_dictionary and dictionary is None:
            dictionary = found_dictionary
            dictionary_source = candidate.relative_path
        if index % 25 == 0:
            emit(f"Hot Pursuit scan progress: {index}/{len(paths)} files")
    candidates.sort(key=lambda item: (-item.score, item.relative_path.upper()))
    data = None
    source = ""
    decoded_candidate = next((item for item in candidates if item.championship_detected), None)
    if decoded_candidate:
        try:
            data = _parse_hot_pursuit_file(
                Path(decoded_candidate.path),
                globalb_path=discover_globalb(root),
            )
            source = decoded_candidate.relative_path
        except Exception as exc:
            emit(f"Hot Pursuit summary decode failed: {exc}")
    confirmed, unresolved = _hot_pursuit_findings(dictionary, dictionary_source, data, source)
    return ChampionshipScanResult(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        extracted_root=str(root.resolve()),
        candidates=candidates,
        dictionary_source=dictionary_source,
        dictionary=dictionary,
        championship_source=source,
        championship=data,
        event_slots=build_hot_pursuit_event_slots(dictionary, data),
        confirmed_findings=confirmed,
        unresolved_fields=unresolved,
        inspected_file_count=len(paths),
    )


class HotPursuitEventExplorerFrame(ChampionshipEventExplorerFrame):
    """Literal Championship-tab clone backed by the Hot Pursuit container."""

    def __init__(
        self,
        master,
        *,
        log: Callable[[str], None],
        get_active_extracted_root: Callable[[], Optional[Path]],
        get_extra_paths: Callable[[], Sequence[Path]] = lambda: (),
        run_background: Optional[Callable[[str, Callable[[], None]], None]] = None,
    ):
        super().__init__(
            master,
            log=log,
            get_active_extracted_root=get_active_extracted_root,
            get_extra_paths=get_extra_paths,
            run_background=run_background,
        )

    def _build_ui(self) -> None:
        super()._build_ui()
        self._replace_visible_campaign_labels()
        for child in self.batch_editor_tab.winfo_children():
            child.destroy()
        self.batch_editor = HotPursuitBatchEditorFrame(
            self.batch_editor_tab,
            run_background=self.run_background,
            log=self.log,
            on_saved=self._batch_edit_saved,
        )
        self.batch_editor.grid(row=0, column=0, sticky="nsew")
        self.randomizer_button.configure(text="Hot Pursuit Randomizer Creator")

    def _replace_visible_campaign_labels(self) -> None:
        def walk(widget):
            for child in widget.winfo_children():
                try:
                    text = child.cget("text")
                    if isinstance(text, str) and "Championship" in text:
                        child.configure(text=text.replace("Championship", "Hot Pursuit"))
                    elif isinstance(text, str) and "Champ Randomizer" in text:
                        child.configure(text=text.replace("Champ Randomizer", "Hot Pursuit Randomizer"))
                except Exception:
                    pass
                walk(child)
        walk(self)
        self.status_var.set("Open/unpack a clean ISO, then scan or auto-load the Hot Pursuit campaign.")

    def _load_decoded_editor(self, background: bool = False) -> None:
        try:
            source_text = self.editor_frontb_var.get().strip()
            if not source_text:
                raise ValueError("Select FRONTB.LZC first.")
            pair = resolve_frontb_pair(Path(source_text))
            if not pair.lzc_path:
                raise ValueError("Hot Pursuit editing requires FRONTB.LZC and its sibling FRONTB.BUN.")
            globalb_text = self.editor_globalb_var.get().strip()
            globalb = Path(globalb_text) if globalb_text else None
            language_text = self.editor_language_var.get().strip()
            language = Path(language_text) if language_text else None

            def decode(source: Path):
                return _parse_hot_pursuit_file(source, globalb_path=globalb)

            def task() -> None:
                data = decode(pair.lzc_path)
                language_data = parse_frontend_language_file(language) if language and language.is_file() else None
                baseline_data = None
                baseline_path = pair.lzc_path.with_suffix(pair.lzc_path.suffix + ".bak")
                if baseline_path.is_file():
                    try:
                        baseline_data = decode(baseline_path)
                    except Exception as exc:
                        self.log(f"Hot Pursuit clean baseline could not be decoded: {exc}")
                self._post_ui(lambda: self._finish_loaded_decoded_editor(
                    pair, globalb, language, language_data, data, baseline_data
                ))

            self.status_var.set("Loading and decoding FRONTB Hot Pursuit data...")
            if background and self.run_background:
                self.run_background("Load Hot Pursuit FRONTB", task)
            else:
                task()
        except Exception as exc:
            self.decoded_editor_pair = None
            self.decoded_editor_data = None
            self.randomizer_button.configure(state="disabled")
            messagebox.showerror("Load Hot Pursuit failed", str(exc))

    def _finish_loaded_decoded_editor(
        self,
        pair: FrontbPair,
        globalb: Optional[Path],
        language: Optional[Path],
        language_data: Optional[FrontendLanguageData],
        data: ChampionshipData,
        baseline_data: Optional[ChampionshipData] = None,
    ) -> None:
        super()._finish_loaded_decoded_editor(
            pair, globalb, language, language_data, data, baseline_data
        )
        self.status_var.set(
            f"Decoded {len(data.events)} Hot Pursuit records"
            + (f" with {language_data.count} English strings" if language_data else " (FE_ENGLISH not loaded)")
            + "; double-click an event to edit."
        )

    def _populate_decoded_editor(self, data: ChampionshipData) -> None:
        self.decoded_event_tree.delete(*self.decoded_event_tree.get_children())
        for event in data.events:
            track_text = " | ".join(
                f"0x{data.race_configuration(index).track_code:02X} {data.track_name(data.race_configuration(index).track_code)}"
                for index in event.race_config_indices
            )
            lap_text = " | ".join(str(data.race_configuration(index).lap_count) for index in event.race_config_indices)
            rules = completion_rules_for_event(data, event.number)
            rule_text = " | ".join(rule.description for rule in rules) or "Unmapped"
            title = (
                self.decoded_editor_language_data.text(event.title_string_id, "")
                if self.decoded_editor_language_data else ""
            ) or event.internal_name
            self.decoded_event_tree.insert(
                "", "end", iid=f"decoded_event_{event.number}", values=(
                    event.number, title, event.internal_name, event.event_type_name,
                    event.class_tier, track_text, lap_text, rule_text,
                    f"0x{event.record_offset:08X}",
                )
            )
        complete_pair = bool(
            self.decoded_editor_pair and self.decoded_editor_pair.lzc_path and self.decoded_editor_pair.bun_path
        )
        self.editor_open_button.config(state="normal" if complete_pair else "disabled")
        if data.events:
            iid = f"decoded_event_{data.events[0].number}"
            self.decoded_event_tree.selection_set(iid)
            self.decoded_event_tree.focus(iid)
            self._show_decoded_event_details()

    def _show_decoded_event_details(self, _event=None) -> None:
        number = self._selected_decoded_event_number()
        if number is None or not self.decoded_editor_data:
            return
        data = self.decoded_editor_data
        event = data.event(number)
        lines = [
            f"Hot Pursuit Event {event.number}",
            f"Internal label: {event.internal_name}",
            f"Type: {event.event_type_code} — {event.event_type_name}",
            f"Class tier: {event.class_tier}",
            f"Record offset: 0x{event.record_offset:08X}",
            "",
            "Race configurations:",
        ]
        for slot, index in enumerate(event.race_config_indices, 1):
            race = data.race_configuration(index)
            lines.append(
                f"  {slot}: cfg {index} @0x{race.decoded_offset:08X} [{race.raw_hex}] -> "
                f"{data.track_name(race.track_code)}; laps/attempts={race.lap_count}; "
                f"civilian traffic={race.traffic_density_percent}%"
            )
        lines.append("")
        lines.append("Completion / progression rows:")
        for rule in completion_rules_for_event(data, event.number):
            lines.append(f"  #{rule.index} @0x{rule.decoded_offset:08X}: {rule.description}")
        lines.extend((
            "",
            f"Eligibility rows: {list(event.eligibility_indices)}",
            f"Opponent preset rows: {list(event.opponent_indices)}",
            f"Reward rows: {list(event.reward_indices)}",
            "",
            "Police research note:",
            "  Type-6 Pursuit Challenge player cop selection is the eligibility table.",
            "  The opponent table contains the racers being chased.",
            "  Ambient police spawn composition in normal races is not yet mapped and is tracked separately.",
        ))
        self.decoded_editor_text.delete("1.0", "end")
        self.decoded_editor_text.insert("1.0", "\n".join(lines))

    def _open_event_editor(self, number: int) -> None:
        if not self.decoded_editor_data or not self.decoded_editor_pair:
            messagebox.showinfo("Hot Pursuit data is still loading", "Wait for FRONTB to finish decoding.")
            return
        HotPursuitEventEditorDialog(
            self,
            data=self.decoded_editor_data,
            event_number=number,
            pair=self.decoded_editor_pair,
            globalb_path=self.decoded_editor_globalb,
            on_saved=self._structured_edit_saved,
        )

    def _open_randomizer_creator(self) -> None:
        if not self.decoded_editor_data or not self.decoded_editor_pair:
            messagebox.showinfo("Hot Pursuit data is still loading", "Wait for FRONTB to finish decoding.")
            return
        if not self.decoded_editor_language_path or not self.decoded_editor_language_data:
            messagebox.showwarning(
                "FE_ENGLISH.BIN required",
                "The parity Hot Pursuit Randomizer needs FE_ENGLISH.BIN for titles and descriptions.",
            )
            return
        active_root = self.get_active_extracted_root()
        workspace_path = active_root.parent if active_root and active_root.name.lower() == "zzdata_extracted" else None
        HotPursuitRandomizerDialog(
            self,
            data=self.decoded_editor_data,
            pair=self.decoded_editor_pair,
            globalb_path=self.decoded_editor_globalb,
            language_path=self.decoded_editor_language_path,
            language_data=self.decoded_editor_language_data,
            run_background=self.run_background,
            log=self.log,
            on_saved=self._randomizer_saved,
            workspace_path=workspace_path,
        )

    def _randomizer_saved(self, result) -> None:
        self.log(
            f"Hot Pursuit Randomizer seed {result.seed} saved; {result.event_count} events; "
            f"{result.frontb_change_count} FRONTB write(s); {result.language_change_count} language string(s)"
        )
        self.status_var.set(
            f"Hot Pursuit seed {result.seed} saved for {result.event_count} events; use Create ISO."
        )
        self.refresh_fast_test_status()
        self._load_decoded_editor(background=True)

    def _structured_edit_saved(self, result) -> None:
        self.log(
            f"Hot Pursuit Event {result.event_number} saved with {len(result.changes)} verified change(s)."
        )
        self._load_decoded_editor(background=True)

    def _batch_edit_saved(self, result) -> None:
        self.log(
            f"Hot Pursuit batch saved; {len(result.event_numbers)} event(s), "
            f"{len(result.changes)} verified field change(s)."
        )
        self._load_decoded_editor(background=True)

    def _build_quick_workspace_result(self, root: Path, pair: FrontbPair) -> ChampionshipScanResult:
        candidates: List[CampaignCandidate] = []
        dictionary = None
        dictionary_source = ""
        source_paths: List[Path] = [path for path in (pair.lzc_path, pair.bun_path) if path]
        cea = next((path for path in root.rglob("*") if path.is_file() and path.name.upper() == "CEA9F930"), None)
        if cea:
            source_paths.append(cea)
        for path in source_paths:
            candidate, found_dictionary = analyze_hot_pursuit_candidate(path, root)
            candidates.append(candidate)
            if found_dictionary and dictionary is None:
                dictionary = found_dictionary
                dictionary_source = candidate.relative_path
        data = _parse_hot_pursuit_file(pair.lzc_path, globalb_path=discover_globalb(root)) if pair.lzc_path else None
        source = str(pair.lzc_path.relative_to(root)) if pair.lzc_path else ""
        confirmed, unresolved = _hot_pursuit_findings(dictionary, dictionary_source, data, source)
        return ChampionshipScanResult(
            generated_at=datetime.now().isoformat(timespec="seconds"),
            extracted_root=str(root.resolve()),
            candidates=sorted(candidates, key=lambda item: item.score, reverse=True),
            dictionary_source=dictionary_source,
            dictionary=dictionary,
            championship_source=source,
            championship=data,
            event_slots=build_hot_pursuit_event_slots(dictionary, data),
            confirmed_findings=confirmed,
            unresolved_fields=unresolved,
            inspected_file_count=len(source_paths),
        )

    def _finish_auto_load(self, result: ChampionshipScanResult, key: Tuple[str, int, int]) -> None:
        super()._finish_auto_load(result, key)
        self.status_var.set(
            f"Auto-loaded {len(result.championship.events) if result.championship else 0} Hot Pursuit records; "
            "double-click an event to edit confirmed fields."
        )

    def scan_workspace(self) -> None:
        root = self.get_active_extracted_root()
        if not root or not Path(root).exists():
            messagebox.showwarning("No extracted workspace", "Open an ISO, extract it, and unpack ZZDATA first.")
            return
        if self._load_in_progress:
            return
        self._load_in_progress = True
        self.status_var.set("Scanning likely Hot Pursuit/event-tree sources in the background...")

        def task() -> None:
            try:
                result = scan_hot_pursuit_sources(
                    Path(root), extra_paths=self.get_extra_paths(), log=self.log
                )
            except Exception:
                self._post_ui(lambda: setattr(self, "_load_in_progress", False))
                raise
            self._post_ui(lambda: self._finish_full_scan(result))

        if self.run_background:
            self.run_background("Hot Pursuit Event Explorer scan", task)
        else:
            task()

    def open_candidate(self, path: Path) -> None:
        path = Path(path)
        if path.name.upper().startswith("FE_") and path.suffix.upper() == ".BIN":
            self.editor_language_var.set(str(path))
            root = self.get_active_extracted_root()
            if root:
                pair = discover_frontb_pair(Path(root))
                if pair.lzc_path:
                    self.editor_frontb_var.set(str(pair.lzc_path))
                globalb = discover_globalb(Path(root))
                if globalb:
                    self.editor_globalb_var.set(str(globalb))
            self._load_decoded_editor(background=True)
            return
        root = self.get_active_extracted_root()
        if not root or self._load_in_progress:
            return
        self._load_in_progress = True

        def task() -> None:
            try:
                candidate, dictionary = analyze_hot_pursuit_candidate(path, Path(root))
                data = None
                source = ""
                if path.name.upper() in {"FRONTB.BUN", "FRONTB.LZC"}:
                    pair = resolve_frontb_pair(path)
                    if pair.lzc_path:
                        data = _parse_hot_pursuit_file(pair.lzc_path, globalb_path=discover_globalb(Path(root)))
                        source = candidate.relative_path
                confirmed, unresolved = _hot_pursuit_findings(dictionary, str(path), data, source)
                result = ChampionshipScanResult(
                    generated_at=datetime.now().isoformat(timespec="seconds"),
                    extracted_root=str(Path(root).resolve()),
                    candidates=[candidate],
                    dictionary_source=str(path) if dictionary else "",
                    dictionary=dictionary,
                    championship_source=source,
                    championship=data,
                    event_slots=build_hot_pursuit_event_slots(dictionary, data),
                    confirmed_findings=confirmed,
                    unresolved_fields=unresolved,
                    inspected_file_count=1,
                )
            except Exception:
                self._post_ui(lambda: setattr(self, "_load_in_progress", False))
                raise
            self._post_ui(lambda: self._finish_candidate_load(result))

        if self.run_background:
            self.run_background(f"Load Hot Pursuit source: {path.name}", task)
        else:
            task()

    def _display_scan(self, result: ChampionshipScanResult) -> None:
        super()._display_scan(result)
        text = self.status_var.get().replace("Championship", "Hot Pursuit")
        self.status_var.set(text)
        self._replace_visible_campaign_labels()

    def _show_selected_candidate(self) -> None:
        super()._show_selected_candidate()
        try:
            text = self.evidence_text.get("1.0", "end-1c")
            text = text.replace("Championship", "Hot Pursuit")
            text = text.replace("Exact Hot Pursuit event-title matches", "Reference title matches (Championship catalog; context only)")
            self.evidence_text.delete("1.0", "end")
            self.evidence_text.insert("1.0", text)
        except Exception:
            pass

    def _populate_notes(self, result: Optional[ChampionshipScanResult]) -> None:
        self.notes_text.delete("1.0", "end")
        if not result:
            self.notes_text.insert(
                "1.0",
                "Scan or auto-load the active workspace to decode the Hot Pursuit sibling container.\n\n"
                "This tab intentionally mirrors the Championship explorer and randomizer controls.",
            )
            return
        lines = ["CONFIRMED", "========="]
        lines.extend(f"- {item}" for item in result.confirmed_findings)
        lines.extend(["", "UNRESOLVED / NEXT RESEARCH", "=========================="])
        lines.extend(f"- {item}" for item in result.unresolved_fields)
        self.notes_text.insert("1.0", "\n".join(lines))

    def export_report(self) -> None:
        if not self.scan_result:
            messagebox.showinfo("No scan result", "Scan or auto-load Hot Pursuit first.")
            return
        folder = filedialog.askdirectory(title="Export Hot Pursuit Event Explorer reports")
        if not folder:
            return
        output = Path(folder)
        output.mkdir(parents=True, exist_ok=True)
        result = self.scan_result
        json_path = output / "Hot_Pursuit_Event_Explorer_Report.json"
        json_path.write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")
        candidate_path = output / "Hot_Pursuit_Source_Candidates.csv"
        with candidate_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(("file", "score", "compressed", "decoded_size", "hot_pursuit_detected", "events", "race_configs"))
            for item in result.candidates:
                writer.writerow((
                    item.relative_path, item.score, item.compressed, item.decoded_size,
                    item.championship_detected, item.championship_event_count,
                    item.championship_race_config_count,
                ))
        event_path = output / "Hot_Pursuit_Decoded_Events.csv"
        with event_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(("event", "internal", "type", "class", "race_count", "completion_rows", "reward_rows", "offset"))
            if result.championship:
                for event in result.championship.events:
                    writer.writerow((
                        event.number, event.internal_name, event.event_type_name, event.class_tier,
                        event.race_count, len(completion_rules_for_event(result.championship, event.number)),
                        len(event.reward_indices), f"0x{event.record_offset:08X}",
                    ))
        self.status_var.set(f"Exported Hot Pursuit reports to {output}")
