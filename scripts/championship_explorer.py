#!/usr/bin/env python3
"""Championship/Event Tree research and guarded field-probe tools.

This module separates three evidence levels:

* confirmed schema/type information parsed from ``CEA9F930``;
* literal and structural clues found in likely campaign source files;
* reference-only event facts, clearly labelled until the corresponding retail
  binary records and fields are located.

The clean FRONTB Championship container is decoded far enough to expose 32 fixed
event records, 68 race configurations, completion rules, raw reward/progression
chunks, and opponent rosters.  Confirmed fields can be edited through a guarded
structured dialog.  FRONTB.LZC is authoritative and FRONTB.BUN is regenerated
from the verified decompressed data after every save. Localization and existing rewards are decoded. Eligibility Phase 1 supports safe existing-range redirects and guarded same-count car replacement. Opponents Phase 2 supports fixed-count preset redirects and guarded car/skin/AI replacement; table growth and campaign progression remain unresolved.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ea_comp_lzc import decompress_lzc_bytes
from championship_event_probe import (
    CHAMPIONSHIP_REFERENCE_EVENTS,
    ReferenceStringMatch,
    apply_event_probe_patch,
    find_reference_title_matches,
    read_decoded_value,
    restore_event_probe_backup,
)
from championship_race_editor import (
    ChampionshipData,
    FrontbPair,
    TrackDefinition,
    apply_event1_track_patch,
    championship_to_jsonable,
    discover_frontb_pair,
    discover_globalb,
    find_championship_container,
    parse_championship_bytes,
    parse_championship_file,
    parse_globalb_track_catalog,
    resolve_frontb_pair,
    restore_event1_track_patch,
    restore_championship_event_editor_backups,
)
from championship_event_editor_ui import ChampionshipEventEditorDialog
from championship_batch_editor_ui import ChampionshipBatchEditorFrame
from championship_randomizer_ui import ChampionshipRandomizerDialog
from championship_diagnostics import inspect_championship_fast_test_status, inspect_language_fast_test_status
from frontend_language import (
    FrontendLanguageData, discover_frontend_language, parse_frontend_language_file, restore_frontend_language_backup
)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    filedialog = None
    messagebox = None
    ttk = None


ASCII_RE = re.compile(rb"[\x20-\x7E]{4,}")
CAMPAIGN_KEYWORDS: Tuple[Tuple[str, int], ...] = (
    ("eventtreech", 120),
    ("eventtreehp", 70),
    ("national forest challenge", 140),
    ("your first step towards becoming", 140),
    ("unlock events 2 and 3", 140),
    ("championship", 25),
    ("world champion", 25),
    ("trackdescriptiontype", 35),
    ("chevtreetype", 45),
    ("eventtype", 30),
    ("unlockcartype", 25),
    ("unlocktracktype", 30),
    ("reward", 12),
    ("unlocked", 8),
    ("single race", 8),
    ("tournament", 8),
    ("knockout", 8),
    ("event 1", 5),
    ("national forest", 15),
)

PATH_HINTS: Tuple[Tuple[str, int], ...] = (
    ("FRONTB", 45),
    ("ENGLISH_FRONTEND", 45),
    ("LABELS_FRONTEND", 24),
    ("FRONTENDMEMORYFILE", 30),
    ("CEA9F930", 60),
    ("SLUS_203.62", 35),
    ("FRONTEND", 12),
    ("LANGUAGES", 10),
    ("INGAMEB", 8),
    ("GLOBALB", 6),
)

CAMPAIGN_GROUPS = {
    "unlockCarType",
    "unlockHPCarType",
    "unlockCopCarType",
    "unlockTrackType",
    "easterEggType",
    "trackDescriptionType",
    "hpEvTreeTypeA",
    "hpEvTreeTypeB",
    "chEvTreeTypeA",
    "chEvTreeTypeB",
    "chEvTreeTypeC",
    "eventType",
    "event1to20",
    "event21toFinal",
    "raceType",
    "carType",
}

KNOWN_CORE_NAMES = {
    "FRONTB.LZC",
    "FRONTB.BUN",
    "INGAMEB.LZC",
    "INGAMEB.BUN",
    "GLOBALB.LZC",
    "GLOBALB.BUN",
    "ENGLISH_FRONTEND.BIN",
    "LABELS_FRONTEND.BIN",
    "FRONTENDMEMORYFILE.BIN",
    "CEA9F930",
    "SLUS_203.62",
    "TSELECT.BIN",
    "DYNTEX.BIN",
    "FE_ENGLISH.BIN",
}

SKIP_EXTENSIONS = {".BAK", ".PNG", ".JPG", ".JPEG", ".OBJ", ".WAV", ".AVI", ".MSB", ".PSS"}
MAX_UNKNOWN_SCAN_SIZE = 128 * 1024 * 1024

# Exact retail event titles are reference/search aids, not decoded record fields.
CAMPAIGN_KEYWORDS = CAMPAIGN_KEYWORDS + tuple((event.title.lower(), 85) for event in CHAMPIONSHIP_REFERENCE_EVENTS)


@dataclass(frozen=True)
class ExtractedString:
    offset: int
    text: str
    encoding: str = "ascii"


@dataclass(frozen=True)
class StructuralClue:
    offset: int
    description: str
    confidence: str = "experimental"


@dataclass
class EventDictionaryEntry:
    index: int
    offset: int
    name: str
    fields: List[int]
    event_id: int = 0
    argument_count: int = 0
    argument_type_refs: List[int] = field(default_factory=list)
    argument_type_names: List[str] = field(default_factory=list)


@dataclass
class TypeDictionaryGroup:
    index: int
    name: str
    values: List[str]


@dataclass
class SpeechEventDictionary:
    version: int
    declared_event_count: int
    declared_type_count: int
    declared_final_count: int
    events: List[EventDictionaryEntry] = field(default_factory=list)
    groups: List[TypeDictionaryGroup] = field(default_factory=list)


@dataclass
class CampaignEventSlot:
    number: int
    enum_value: str
    title_reference: str = "Unknown"
    internal_name: str = "Unknown"
    event_type: str = "Unknown"
    class_tier: str = "Unknown"
    race_configurations: str = "Unknown"
    completion_rule: str = "Unknown"
    track_reference: str = "Unknown"
    reward_reference: str = "Unknown"
    unlock_links: str = "Unknown"
    eligibility: str = "Unknown"
    retail_record_offset: str = "Not located"
    confidence: str = "Dictionary slot confirmed; retail record unresolved"


@dataclass
class CampaignCandidate:
    path: str
    relative_path: str
    file_size: int
    decoded_size: int
    compressed: bool
    sha256: str
    score: int
    reasons: List[str]
    campaign_strings: List[ExtractedString]
    root_chunk_ids: List[str]
    structural_clues: List[StructuralClue] = field(default_factory=list)
    reference_matches: List[ReferenceStringMatch] = field(default_factory=list)
    dictionary_detected: bool = False
    championship_detected: bool = False
    championship_container_offset: int = -1
    championship_event_count: int = 0
    championship_race_config_count: int = 0


@dataclass
class ChampionshipScanResult:
    generated_at: str
    extracted_root: str
    candidates: List[CampaignCandidate]
    dictionary_source: str = ""
    dictionary: Optional[SpeechEventDictionary] = None
    championship_source: str = ""
    championship: Optional[ChampionshipData] = None
    event_slots: List[CampaignEventSlot] = field(default_factory=list)
    confirmed_findings: List[str] = field(default_factory=list)
    unresolved_fields: List[str] = field(default_factory=list)
    inspected_file_count: int = 0


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_ascii_strings(data: bytes, minimum: int = 4) -> List[ExtractedString]:
    results: List[ExtractedString] = []
    pattern = ASCII_RE if minimum == 4 else re.compile(rb"[\x20-\x7E]{" + str(max(1, minimum)).encode("ascii") + rb",}")
    for match in pattern.finditer(data):
        text = match.group(0).decode("ascii", "replace").strip()
        if text:
            results.append(ExtractedString(match.start(), text, "ascii"))
    return results


def extract_utf16le_strings(data: bytes, minimum_chars: int = 4) -> List[ExtractedString]:
    results: List[ExtractedString] = []
    start: Optional[int] = None
    chars: List[str] = []
    for pos in range(0, len(data) - 1, 2):
        code = data[pos] | (data[pos + 1] << 8)
        printable = 0x20 <= code <= 0x7E
        if printable:
            if start is None:
                start = pos
            chars.append(chr(code))
        else:
            if start is not None and len(chars) >= minimum_chars:
                results.append(ExtractedString(start, "".join(chars), "utf-16le"))
            start = None
            chars = []
    if start is not None and len(chars) >= minimum_chars:
        results.append(ExtractedString(start, "".join(chars), "utf-16le"))
    return results


def load_candidate_data(path: Path) -> Tuple[bytes, bool]:
    raw = path.read_bytes()
    if raw[:4] == b"COMP" or path.suffix.upper() == ".LZC":
        try:
            return decompress_lzc_bytes(raw), True
        except Exception:
            return raw, False
    return raw, False


def root_chunk_ids(data: bytes, limit: int = 64) -> List[str]:
    ids: List[str] = []
    pos = 0
    try:
        while pos + 8 <= len(data) and len(ids) < limit:
            chunk_id, size = struct.unpack_from("<II", data, pos)
            end = pos + 8 + size
            if end > len(data):
                return []
            ids.append(f"0x{chunk_id:08X}")
            pos = end
        if pos != len(data):
            return []
        return ids
    except struct.error:
        return []


def detect_structural_clues(data: bytes, max_hits: int = 12) -> List[StructuralClue]:
    """Find conservative 30-slot sequence clues without claiming a record format."""
    patterns = (
        (bytes(range(30)), "contiguous byte sequence 0..29 (possible 30-slot index table)"),
        (bytes(range(1, 31)), "contiguous byte sequence 1..30 (possible 30-slot index table)"),
        (b"".join(struct.pack("<H", value) for value in range(30)), "contiguous little-endian u16 sequence 0..29"),
        (b"".join(struct.pack("<H", value) for value in range(1, 31)), "contiguous little-endian u16 sequence 1..30"),
        (b"".join(struct.pack("<I", value) for value in range(30)), "contiguous little-endian u32 sequence 0..29"),
        (b"".join(struct.pack("<I", value) for value in range(1, 31)), "contiguous little-endian u32 sequence 1..30"),
    )
    clues: List[StructuralClue] = []
    for pattern, description in patterns:
        start = 0
        while len(clues) < max_hits:
            offset = data.find(pattern, start)
            if offset < 0:
                break
            clues.append(StructuralClue(offset, description))
            start = offset + 1
    clues.sort(key=lambda item: item.offset)
    return clues[:max_hits]


def format_hex_preview(data: bytes, offsets: Sequence[int] = (), *, radius: int = 64, max_windows: int = 6) -> str:
    """Return a bounded hex/ASCII preview around evidence offsets."""
    centers: List[int] = []
    for offset in offsets:
        if 0 <= offset < len(data) and offset not in centers:
            centers.append(offset)
        if len(centers) >= max_windows:
            break
    if not centers:
        centers = [0]
    windows: List[Tuple[int, int]] = []
    for center in centers:
        start = max(0, center - radius)
        start -= start % 16
        end = min(len(data), center + radius)
        end = min(len(data), ((end + 15) // 16) * 16)
        if windows and start <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], end))
        else:
            windows.append((start, end))
    lines: List[str] = []
    for window_index, (start, end) in enumerate(windows):
        if window_index:
            lines.append("")
        lines.append(f"--- decoded bytes 0x{start:08X}-0x{max(start, end - 1):08X} ---")
        for pos in range(start, end, 16):
            chunk = data[pos:pos + 16]
            hex_part = " ".join(f"{byte:02X}" for byte in chunk).ljust(47)
            ascii_part = "".join(chr(byte) if 0x20 <= byte <= 0x7E else "." for byte in chunk)
            lines.append(f"{pos:08X}  {hex_part}  |{ascii_part}|")
    return "\n".join(lines)


def parse_speech_event_dictionary(data: bytes) -> SpeechEventDictionary:
    if len(data) < 0x1C:
        raise ValueError("File is too small for the speech/event dictionary header.")
    version, event_count, type_count, final_count, event_stride, type_offset, final_offset = struct.unpack_from("<7I", data, 0)
    if version != 1000 or event_stride != 0x1C:
        raise ValueError("Header does not match the known HP2 CEA9F930 dictionary.")
    event_record_size = 0x78
    event_table_end = 0x1C + event_count * event_record_size
    if event_table_end != type_offset or type_offset > len(data) or final_offset > len(data):
        raise ValueError("Dictionary table offsets are inconsistent.")

    events: List[EventDictionaryEntry] = []
    for index in range(event_count):
        offset = 0x1C + index * event_record_size
        name_raw = data[offset: offset + 0x40].split(b"\0", 1)[0]
        name = name_raw.decode("ascii", "replace")
        fields = list(struct.unpack_from("<14I", data, offset + 0x40))
        argument_count = min(fields[1], 12)
        events.append(EventDictionaryEntry(
            index=index,
            offset=offset,
            name=name,
            fields=fields,
            event_id=fields[0],
            argument_count=argument_count,
            argument_type_refs=fields[2:2 + argument_count],
        ))

    section_strings = extract_ascii_strings(data[type_offset:final_offset], minimum=2)
    normalized = [ExtractedString(item.offset + type_offset, item.text, item.encoding) for item in section_strings]
    groups: List[TypeDictionaryGroup] = []
    current_name: Optional[str] = None
    current_values: List[str] = []
    for item in normalized:
        text = item.text
        if text.startswith("SPCH1Type_"):
            if current_name and text.startswith(f"SPCH1Type_{current_name}_"):
                current_values.append(text)
            continue
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,63}", text):
            continue
        if current_name is not None:
            groups.append(TypeDictionaryGroup(len(groups), current_name, current_values))
        current_name = text
        current_values = []
        if len(groups) >= type_count:
            break
    if current_name is not None and len(groups) < type_count:
        groups.append(TypeDictionaryGroup(len(groups), current_name, current_values))
    groups = groups[:type_count]

    # Event argument type references are 1-based. This is strongly supported by
    # EventTreeHP -> hpEvTreeTypeA/B and EventTreeCH -> chEvTreeTypeA/B/C.
    for event in events:
        event.argument_type_names = [
            groups[reference - 1].name if 1 <= reference <= len(groups) else f"unknown_type_ref_{reference}"
            for reference in event.argument_type_refs
        ]

    return SpeechEventDictionary(version, event_count, type_count, final_count, events, groups)


def _is_media_file(path: Path) -> bool:
    if path.suffix.upper() in SKIP_EXTENSIONS:
        return True
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return False
    if header[:4] == b"RIFF" and header[8:12] in {b"AVI ", b"WAVE"}:
        return True
    if header[:4] in {b"OggS", b"BIKf", b"BIKb"}:
        return True
    return False


def _is_likely_source(path: Path, root: Path) -> bool:
    name = path.name.upper()
    rel = str(path.relative_to(root)).replace("/", "\\").upper()
    if _is_media_file(path):
        return False
    if name in KNOWN_CORE_NAMES:
        return True
    size = path.stat().st_size
    if "__UNKNOWN" in rel:
        return size <= MAX_UNKNOWN_SCAN_SIZE
    if any(part in rel for part in ("FRONTEND", "LANGUAGES", "GLOBAL", "INGAME")) and size <= MAX_UNKNOWN_SCAN_SIZE:
        return path.suffix.upper() in {".BIN", ".BUN", ".LZC", ".DAT", ""}
    return False


def discover_likely_sources(root: Path, extra_paths: Sequence[Path] = ()) -> List[Path]:
    paths: List[Path] = []
    if root.exists():
        for path in root.rglob("*"):
            if path.is_file() and _is_likely_source(path, root):
                paths.append(path)
    for path in extra_paths:
        path = Path(path)
        if path and path.exists() and path.is_file() and not _is_media_file(path) and path not in paths:
            paths.append(path)
    paths.sort(key=lambda item: str(item).upper())
    return paths


def analyze_candidate(path: Path, root: Path) -> Tuple[CampaignCandidate, Optional[SpeechEventDictionary]]:
    raw = path.read_bytes()
    decoded, compressed = load_candidate_data(path)
    strings = extract_ascii_strings(decoded) + extract_utf16le_strings(decoded)
    strings.sort(key=lambda item: (item.offset, item.encoding))
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    rel_upper = rel.upper()
    reasons: List[str] = []
    score = 0
    for hint, weight in PATH_HINTS:
        if hint in rel_upper:
            score += weight
            reasons.append(f"path contains {hint} (+{weight})")

    campaign_hits: List[ExtractedString] = []
    seen_hits: set[Tuple[int, str]] = set()
    lowered = [(item, item.text.lower()) for item in strings]
    for keyword, weight in CAMPAIGN_KEYWORDS:
        matches = [item for item, text in lowered if keyword in text]
        if matches:
            applied = weight + min(20, (len(matches) - 1) * 2)
            score += applied
            reasons.append(f"{len(matches)} string hit(s) for '{keyword}' (+{applied})")
            for item in matches:
                key = (item.offset, item.text)
                if key not in seen_hits:
                    seen_hits.add(key)
                    campaign_hits.append(item)

    dictionary: Optional[SpeechEventDictionary] = None
    try:
        dictionary = parse_speech_event_dictionary(decoded)
        score += 200
        reasons.append("recognized CEA9F930 speech/event dictionary (+200)")
    except Exception:
        pass

    reference_matches = find_reference_title_matches(decoded)
    if reference_matches:
        unique_events = sorted({item.event_number for item in reference_matches})
        applied = min(240, 90 + (len(unique_events) - 1) * 12)
        score += applied
        reasons.append(
            f"exact title matches for {len(unique_events)} Championship event(s) (+{applied})"
        )

    championship: Optional[ChampionshipData] = None
    try:
        championship = parse_championship_bytes(
            decoded, source_path=str(path), compressed=compressed
        )
        score += 600
        reasons.append(
            f"decoded Championship container with {len(championship.events)} event records and "
            f"{len(championship.race_configurations)} race configurations (+600)"
        )
    except Exception:
        pass

    clues = detect_structural_clues(decoded)
    if clues:
        applied = min(40, 12 + (len(clues) - 1) * 4)
        score += applied
        reasons.append(f"{len(clues)} experimental 30-slot structural clue(s) (+{applied})")

    if score >= 20 and len(campaign_hits) < 160:
        for item in strings:
            text = item.text.lower()
            if any(term in text for term in ("event", "track", "unlock", "champ", "race", "reward", "forest")):
                key = (item.offset, item.text)
                if key not in seen_hits:
                    seen_hits.add(key)
                    campaign_hits.append(item)
                if len(campaign_hits) >= 160:
                    break

    candidate = CampaignCandidate(
        path=str(path),
        relative_path=rel,
        file_size=len(raw),
        decoded_size=len(decoded),
        compressed=compressed,
        sha256=sha256_bytes(raw),
        score=score,
        reasons=reasons,
        campaign_strings=campaign_hits[:240],
        root_chunk_ids=root_chunk_ids(decoded),
        structural_clues=clues,
        reference_matches=reference_matches,
        dictionary_detected=dictionary is not None,
        championship_detected=championship is not None,
        championship_container_offset=championship.container_offset if championship else -1,
        championship_event_count=len(championship.events) if championship else 0,
        championship_race_config_count=len(championship.race_configurations) if championship else 0,
    )
    return candidate, dictionary


def build_event_slots(
    dictionary: Optional[SpeechEventDictionary],
    championship: Optional[ChampionshipData] = None,
) -> List[CampaignEventSlot]:
    values: List[str] = []
    if dictionary:
        group = next((item for item in dictionary.groups if item.name == "eventType"), None)
        if group:
            values = group.values
    slots: List[CampaignEventSlot] = []
    references = {event.number: event for event in CHAMPIONSHIP_REFERENCE_EVENTS}
    decoded_events = {event.number: event for event in championship.events} if championship else {}
    for number in range(1, 31):
        enum_value = values[number - 1] if number - 1 < len(values) else f"Event {number:02d}"
        slot = CampaignEventSlot(number=number, enum_value=enum_value)
        reference = references.get(number)
        if reference:
            slot.title_reference = reference.title
            slot.reward_reference = reference.reward + " (reference catalog)"
        decoded = decoded_events.get(number)
        if decoded and championship:
            races = []
            tracks = []
            for race_slot, config_index in enumerate(decoded.race_config_indices, 1):
                config = championship.race_configuration(config_index)
                name = championship.track_name(config.track_code)
                races.append(
                    f"slot {race_slot}: cfg {config_index} @0x{config.decoded_offset:08X} [{config.raw_hex}]"
                )
                tracks.append(f"slot {race_slot}: 0x{config.track_code:02X} {name}")
            slot.internal_name = decoded.internal_name
            slot.event_type = decoded.event_type_name
            slot.class_tier = str(decoded.class_tier)
            slot.race_configurations = " | ".join(races) if races else "No race configurations"
            slot.completion_rule = (
                decoded.completion_rule.description if decoded.completion_rule else "No mapped completion rule"
            )
            slot.track_reference = " | ".join(tracks) if tracks else "No mapped track"
            slot.unlock_links = (
                f"Completion rule decoded: {slot.completion_rule}; child event unlock links unresolved"
            )
            eligible_names = [
                championship.car_name(championship.eligibility_entries[index].car_index)
                for index in decoded.eligibility_indices
            ]
            slot.eligibility = (
                ", ".join(eligible_names) if eligible_names else "No explicit eligible-car entries"
            )
            if decoded.reward_indices:
                slot.reward_reference = " | ".join(
                    championship.reward_description(championship.reward_rules[index])
                    for index in decoded.reward_indices
                )
            else:
                slot.reward_reference = "No reward slot"
            slot.retail_record_offset = f"FRONTB decoded @0x{decoded.record_offset:08X}"
            slot.confidence = (
                "FRONTB event, race, completion, eligibility, and existing reward mapping decoded"
            )
        elif reference:
            slot.track_reference = "Unknown until retail record is mapped"
            slot.eligibility = reference.event_type + "; car filters unresolved"
            slot.confidence = "Reference catalog + dictionary slot; retail binary record unresolved"
        if number == 1 and not decoded:
            slot.track_reference = "National Forest (known Event 1 reference)"
            slot.reward_reference = "National Forest (win unlock; known Event 1 reference)"
            slot.unlock_links = "Events 2 and 3 after 2nd or better (known Event 1 reference)"
            slot.eligibility = "Single Race; 5 eligible starter cars known; binary fields unresolved"
            slot.confidence = "Known Event 1 behavior; not binary-mapped and no retail field offset is claimed"
        slots.append(slot)
    return slots

def apply_reference_matches_to_slots(
    slots: Sequence[CampaignEventSlot],
    candidates: Sequence[CampaignCandidate],
) -> None:
    """Annotate event rows with exact title-string hits without calling them records."""
    by_event: Dict[int, List[Tuple[str, ReferenceStringMatch]]] = {}
    for candidate in candidates:
        for match in candidate.reference_matches:
            by_event.setdefault(match.event_number, []).append((candidate.relative_path, match))
    for slot in slots:
        hits = by_event.get(slot.number, [])
        if not hits:
            continue
        path, first = hits[0]
        suffix = f" (+{len(hits) - 1} more)" if len(hits) > 1 else ""
        slot.retail_record_offset = f"Title string: {path}@0x{first.offset:08X}{suffix}"
        slot.confidence = (
            "Exact event-title localization match found; not binary-mapped to the retail race record or a decoded field offset"
        )


def _build_findings(
    dictionary: Optional[SpeechEventDictionary],
    dictionary_source: str,
    championship: Optional[ChampionshipData] = None,
    championship_source: str = "",
) -> Tuple[List[str], List[str]]:
    confirmed: List[str] = []
    unresolved = [
        "Meaning of the three preserved bytes after each race-config track code",
        "Campaign child-event unlock/progression link storage",
        "Adding or removing reward slots without rebuilding the reward table",
        "Growing or relocating the shared eligibility table for arbitrary isolated car lists",
        "Adding/removing opponent slots or growing the opponent table",
        "Final in-game validation of opponent skin/color and AI difficulty semantics",
        "Meaning of the fourth opponent-record byte (clean Championship uses zero)",
        "Purpose of the two extra FRONTB event records beyond the 30-event UI tree",
        "In-game behavior when Hot Pursuit-only event types 5 or 6 are assigned to a Championship record",
    ]
    if dictionary:
        confirmed.append(
            f"{dictionary_source} is a version {dictionary.version} schema/type dictionary with "
            f"{dictionary.declared_event_count} event definitions and {dictionary.declared_type_count} type groups."
        )
        event_group = next((group for group in dictionary.groups if group.name == "eventType"), None)
        if event_group:
            confirmed.append(f"The eventType group contains {len(event_group.values)} Championship event enum slots.")
        event_tree = next((event for event in dictionary.events if event.name == "EventTreeCH"), None)
        if event_tree:
            confirmed.append(
                f"EventTreeCH schema record is at 0x{event_tree.offset:08X}, event ID {event_tree.event_id}, "
                f"with argument types: {', '.join(event_tree.argument_type_names)}."
            )
        unlock_track = next((event for event in dictionary.events if event.name == "unlockTrack"), None)
        if unlock_track:
            confirmed.append(
                f"unlockTrack schema record is at 0x{unlock_track.offset:08X} and references: "
                f"{', '.join(unlock_track.argument_type_names)}."
            )
    if championship:
        confirmed.append(
            f"{championship_source} contains a validated Championship container at decoded "
            f"0x{championship.container_offset:08X} with {len(championship.events)} event records, "
            f"{len(championship.race_configurations)} race configurations, "
            f"{len(championship.completion_rules)} completion rules, {len(championship.reward_rules)} reward records, "
            f"{len(championship.eligibility_entries)} eligible-car entries, and {len(championship.opponents)} opponent entries."
        )
        confirmed.append(
            "Fixed record storage is mapped for the internal label, event type, class tier, race configuration indices, "
            "eligible-car table ranges, reward slots, opponent indices, title/description IDs, track byte(s), and completion rule."
        )
        confirmed.append(
            "Clean Championship records use event types 0-4. The sibling Hot Pursuit container also uses codes 5 and 6; "
            "those are exposed only as explicit Championship experiments, not as unused game types."
        )
        event1 = championship.event(1)
        config_index = event1.race_config_indices[0]
        race = championship.race_configuration(config_index)
        confirmed.append(
            f"Event 1 retail record is at decoded 0x{event1.record_offset:08X}; it references race config "
            f"{config_index} at 0x{race.decoded_offset:08X}. Its first byte is track code "
            f"0x{race.track_code:02X} ({championship.track_name(race.track_code)})."
        )
        if event1.completion_rule:
            confirmed.append(f"Event 1 completion rule is decoded as: {event1.completion_rule.description}.")
    else:
        unresolved[:0] = [
            "Retail Championship event-record source and record stride",
            "Event 1 retail record offset and track reference field",
            "Placement/win-condition fields",
        ]
    return confirmed, unresolved

def scan_championship_sources(
    extracted_root: Path,
    *,
    extra_paths: Sequence[Path] = (),
    log: Optional[Callable[[str], None]] = None,
) -> ChampionshipScanResult:
    root = Path(extracted_root)
    if not root.exists():
        raise FileNotFoundError(f"Extracted ZZDATA root does not exist: {root}")
    emit = log or (lambda _message: None)
    candidates: List[CampaignCandidate] = []
    dictionary: Optional[SpeechEventDictionary] = None
    dictionary_source = ""
    paths = discover_likely_sources(root, extra_paths)
    emit(f"Championship scan: inspecting {len(paths)} likely source files")
    for index, path in enumerate(paths, 1):
        try:
            candidate, parsed_dictionary = analyze_candidate(path, root)
        except Exception as exc:
            emit(f"Championship scan skipped {path}: {exc}")
            continue
        if candidate.score > 0:
            candidates.append(candidate)
        if parsed_dictionary and dictionary is None:
            dictionary = parsed_dictionary
            dictionary_source = candidate.relative_path
        if index % 25 == 0:
            emit(f"Championship scan progress: {index}/{len(paths)} files")
    candidates.sort(key=lambda item: (-item.score, item.relative_path.upper()))
    championship: Optional[ChampionshipData] = None
    championship_source = ""
    decoded_candidate = next((item for item in candidates if item.championship_detected), None)
    if decoded_candidate:
        try:
            globalb_path = discover_globalb(root)
            championship = parse_championship_file(
                Path(decoded_candidate.path), globalb_path=globalb_path
            )
            championship_source = decoded_candidate.relative_path
            emit(
                f"Championship container decoded from {championship_source}: "
                f"{len(championship.events)} event records, {len(championship.race_configurations)} race configs"
            )
        except Exception as exc:
            emit(f"Championship container summary failed for {decoded_candidate.path}: {exc}")
    confirmed, unresolved = _build_findings(
        dictionary, dictionary_source, championship, championship_source
    )
    event_slots = build_event_slots(dictionary, championship)
    apply_reference_matches_to_slots(event_slots, candidates)
    emit(f"Championship scan complete: {len(candidates)} evidence candidates")
    return ChampionshipScanResult(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        extracted_root=str(root.resolve()),
        candidates=candidates,
        dictionary_source=dictionary_source,
        dictionary=dictionary,
        championship_source=championship_source,
        championship=championship,
        event_slots=event_slots,
        confirmed_findings=confirmed,
        unresolved_fields=unresolved,
        inspected_file_count=len(paths),
    )


def scan_to_jsonable(result: ChampionshipScanResult) -> dict:
    return asdict(result)


def write_scan_report(result: ChampionshipScanResult, output_dir: Path) -> Tuple[Path, ...]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "Championship_Event_Explorer_Report.json"
    candidates_csv = output_dir / "Championship_Source_Candidates.csv"
    slots_csv = output_dir / "Championship_Event_Slots.csv"
    dictionary_csv = output_dir / "Championship_Dictionary_Events.csv"
    matches_csv = output_dir / "Championship_Reference_Title_Matches.csv"
    decoded_events_csv = output_dir / "Championship_Decoded_Events.csv"
    race_configs_csv = output_dir / "Championship_Race_Configurations.csv"
    json_path.write_text(json.dumps(scan_to_jsonable(result), indent=2), encoding="utf-8")

    with candidates_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "score", "relative_path", "file_size", "decoded_size", "compressed", "dictionary",
            "string_hits", "reference_title_matches", "structural_clues", "reasons",
        ])
        for candidate in result.candidates:
            writer.writerow([
                candidate.score,
                candidate.relative_path,
                candidate.file_size,
                candidate.decoded_size,
                candidate.compressed,
                candidate.dictionary_detected,
                len(candidate.campaign_strings),
                len(candidate.reference_matches),
                " | ".join(f"0x{clue.offset:08X}: {clue.description}" for clue in candidate.structural_clues),
                " | ".join(candidate.reasons),
            ])

    with slots_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(CampaignEventSlot(1, "")).keys()))
        writer.writeheader()
        for slot in result.event_slots:
            writer.writerow(asdict(slot))

    with dictionary_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "index", "record_offset", "name", "event_id", "argument_count", "argument_type_refs", "argument_type_names", "raw_fields",
        ])
        if result.dictionary:
            for event in result.dictionary.events:
                writer.writerow([
                    event.index,
                    f"0x{event.offset:08X}",
                    event.name,
                    event.event_id,
                    event.argument_count,
                    " | ".join(str(value) for value in event.argument_type_refs),
                    " | ".join(event.argument_type_names),
                    " | ".join(str(value) for value in event.fields),
                ])

    with matches_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["event_number", "title", "source", "decoded_offset", "encoding"])
        for candidate in result.candidates:
            for match in candidate.reference_matches:
                writer.writerow([
                    match.event_number,
                    match.title,
                    candidate.relative_path,
                    f"0x{match.offset:08X}",
                    match.encoding,
                ])

    with decoded_events_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "event_number", "record_offset", "internal_name", "event_type_code", "event_type",
            "class_tier", "race_count", "race_config_indices", "opponent_count", "opponent_indices",
            "title_string_id", "description_string_id", "completion_rule",
        ])
        if result.championship:
            for event in result.championship.events:
                writer.writerow([
                    event.number, f"0x{event.record_offset:08X}", event.internal_name, event.event_type_code,
                    event.event_type_name, event.class_tier, event.race_count,
                    " | ".join(str(value) for value in event.race_config_indices), event.opponent_count,
                    " | ".join(str(value) for value in event.opponent_indices),
                    f"0x{event.title_string_id:08X}", f"0x{event.description_string_id:08X}",
                    event.completion_rule.description if event.completion_rule else "",
                ])

    with race_configs_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "index", "decoded_offset", "track_code", "track_name", "setup_flags",
            "parameter", "target_value", "raw_hex",
        ])
        if result.championship:
            for race in result.championship.race_configurations:
                writer.writerow([
                    race.index, f"0x{race.decoded_offset:08X}", f"0x{race.track_code:02X}",
                    result.championship.track_name(race.track_code), f"0x{race.setup_flags:02X}",
                    f"0x{race.parameter:02X}", f"0x{race.target_value:02X}", race.raw_hex,
                ])
    return (
        json_path, candidates_csv, slots_csv, dictionary_csv, matches_csv,
        decoded_events_csv, race_configs_csv,
    )


class ChampionshipEventExplorerFrame(ttk.Frame if ttk else object):
    """Tk research UI for locating the actual retail Championship event data."""

    def __init__(
        self,
        master,
        *,
        log: Callable[[str], None],
        get_active_extracted_root: Callable[[], Optional[Path]],
        get_extra_paths: Callable[[], Sequence[Path]],
        run_background: Optional[Callable[[str, Callable[[], None]], None]] = None,
    ):
        if ttk is None:  # pragma: no cover
            raise RuntimeError("Tkinter is unavailable")
        super().__init__(master)
        self.log = log
        self.get_active_extracted_root = get_active_extracted_root
        self.get_extra_paths = get_extra_paths
        self.run_background = run_background
        root = self.winfo_toplevel()
        self._ui_dispatch = getattr(root, "post_ui", None)
        self.scan_result: Optional[ChampionshipScanResult] = None
        self.candidate_by_iid: Dict[str, CampaignCandidate] = {}
        self.group_by_iid: Dict[str, TypeDictionaryGroup] = {}
        self.event_definition_by_iid: Dict[str, EventDictionaryEntry] = {}
        self.decoded_editor_pair: Optional[FrontbPair] = None
        self.decoded_editor_data: Optional[ChampionshipData] = None
        self.decoded_editor_globalb: Optional[Path] = None
        self.decoded_editor_language_path: Optional[Path] = None
        self.decoded_editor_language_data: Optional[FrontendLanguageData] = None
        self._load_in_progress = False
        self._loaded_workspace_key: Optional[Tuple[str, int, int]] = None
        self.main_pane = None
        self._campaign_sash_after_id = None
        self._build_ui()

    def _post_ui(self, callback: Callable[[], None]) -> None:
        """Post worker results through the owning Workbench UI queue."""
        if self._ui_dispatch is not None:
            self._ui_dispatch(callback)
        else:
            self.after(0, callback)

    def _build_ui(self) -> None:
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)

        intro = ttk.LabelFrame(self, text="Championship Event Explorer — structured event editor + research tools")
        intro.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        intro.columnconfigure(0, weight=1)
        ttk.Label(
            intro,
            text=(
                "Automatically loads clean FRONTB Championship records from the active workspace in the background. "
                "Double-click an event row to edit confirmed fields through guarded drop-downs. FRONTB.LZC is the "
                "authoritative source and FRONTB.BUN is regenerated automatically after a verified save. FE_ENGLISH.BIN "
                "provides editable visible titles/descriptions; rewards and eligibility are decoded with guarded scope."
            ),
            wraplength=1180,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        toolbar = ttk.Frame(self)
        toolbar.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))
        toolbar.columnconfigure(4, weight=1)
        self.scan_button = ttk.Button(toolbar, text="Scan active workspace", command=self.scan_workspace)
        self.scan_button.grid(row=0, column=0, padx=(0, 5))
        self.export_button = ttk.Button(toolbar, text="Export JSON/CSV reports...", command=self.export_report, state="disabled")
        self.export_button.grid(row=0, column=1, padx=5)
        ttk.Button(toolbar, text="Refresh selected evidence", command=self._show_selected_candidate).grid(row=0, column=2, padx=5)
        self.status_var = tk.StringVar(value="Open/unpack a clean ISO, then scan the workspace.")
        ttk.Label(toolbar, textvariable=self.status_var, anchor="w").grid(row=0, column=4, sticky="ew", padx=(12, 0))
        self.frontb_fast_test_var = tk.StringVar(value="FRONTB build status: not checked")
        ttk.Label(toolbar, textvariable=self.frontb_fast_test_var, anchor="w").grid(
            row=1, column=0, columnspan=4, sticky="ew", pady=(5, 0)
        )
        ttk.Button(
            toolbar,
            text="Verify FRONTB in Fast Test ISO",
            command=lambda: self.refresh_fast_test_status(show_dialog=True),
        ).grid(row=1, column=4, sticky="e", padx=(12, 0), pady=(5, 0))
        self.randomizer_button = ttk.Button(
            toolbar,
            text="Champ Randomizer Creator",
            command=self._open_randomizer_creator,
            state="disabled",
        )
        self.randomizer_button.grid(row=1, column=5, sticky="e", padx=(8, 0), pady=(5, 0))
        self.language_fast_test_var = tk.StringVar(value="FE_ENGLISH build status: not checked")
        ttk.Label(toolbar, textvariable=self.language_fast_test_var, anchor="w").grid(
            row=2, column=0, columnspan=5, sticky="ew", pady=(3, 0)
        )

        pane = ttk.PanedWindow(self, orient="horizontal")
        self.main_pane = pane
        pane.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))

        left = ttk.LabelFrame(pane, text="Candidate campaign sources")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        # Keep this pane as a straightforward file picker, matching the main
        # supported-files browser. Scores, string hits, and structural evidence
        # appear in the selected-source details instead of forcing a very wide
        # mini-spreadsheet beside the main event grid.
        self.candidate_tree = ttk.Treeview(left, columns=(), show="tree headings", selectmode="browse")
        self.candidate_tree.heading("#0", text="File")
        self.candidate_tree.column("#0", width=320, stretch=True)
        self.candidate_tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(left, orient="vertical", command=self.candidate_tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(left, orient="horizontal", command=self.candidate_tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.candidate_tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.candidate_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_selected_candidate())

        right = ttk.Notebook(pane)
        self.event_tab = ttk.Frame(right)
        self.dictionary_tab = ttk.Frame(right)
        self.evidence_tab = ttk.Frame(right)
        self.notes_tab = ttk.Frame(right)
        self.decoded_editor_tab = ttk.Frame(right)
        self.batch_editor_tab = ttk.Frame(right)
        self.probe_tab = ttk.Frame(right)
        right.add(self.event_tab, text="Decoded event records")
        right.add(self.decoded_editor_tab, text="Structured event editor")
        right.add(self.batch_editor_tab, text="Campaign batch editor")
        right.add(self.dictionary_tab, text="Schema dictionary")
        right.add(self.evidence_tab, text="Evidence + raw hex")
        right.add(self.notes_tab, text="Confirmed / unresolved")
        right.add(self.probe_tab, text="Raw field probe")
        pane.add(left, weight=2)
        pane.add(right, weight=7)
        pane.bind("<Configure>", self._on_campaign_pane_configure, add="+")
        self.after_idle(lambda: self._set_default_campaign_pane_width(force=True))
        self.after(120, lambda: self._set_default_campaign_pane_width(force=False))
        self.after(500, lambda: self._set_default_campaign_pane_width(force=False))

        self.event_tab.rowconfigure(0, weight=1)
        self.event_tab.columnconfigure(0, weight=1)
        self.event_tree = ttk.Treeview(
            self.event_tab,
            columns=(
                "number", "enum", "title", "internal", "type", "class", "track", "completion",
                "reward", "links", "eligibility", "confidence", "races", "offset",
            ),
            show="headings",
            selectmode="browse",
        )
        columns = (
            ("number", "#", 40),
            ("enum", "Dictionary enum", 115),
            ("title", "Title reference", 205),
            ("internal", "FRONTB internal label", 220),
            ("type", "Event type", 155),
            ("class", "Class", 55),
            ("track", "Decoded track", 220),
            ("completion", "Competition rule", 180),
            ("reward", "Reward reference", 210),
            ("links", "Progression links", 250),
            ("eligibility", "Eligibility / opponents", 290),
            ("confidence", "Confidence / status", 330),
            ("races", "Raw race configs", 330),
            ("offset", "Raw record offset", 150),
        )
        for key, label, width in columns:
            self.event_tree.heading(key, text=label)
            self.event_tree.column(key, width=width, stretch=key not in {"number", "offset"})
        self.event_tree.grid(row=0, column=0, sticky="nsew")
        event_y = ttk.Scrollbar(self.event_tab, orient="vertical", command=self.event_tree.yview)
        event_y.grid(row=0, column=1, sticky="ns")
        event_x = ttk.Scrollbar(self.event_tab, orient="horizontal", command=self.event_tree.xview)
        event_x.grid(row=1, column=0, sticky="ew")
        self.event_tree.configure(yscrollcommand=event_y.set, xscrollcommand=event_x.set)
        self.event_tree.bind("<Double-1>", self._open_selected_summary_event_editor)
        self._populate_event_slots(build_event_slots(None))

        self.batch_editor_tab.rowconfigure(0, weight=1)
        self.batch_editor_tab.columnconfigure(0, weight=1)
        self.batch_editor = ChampionshipBatchEditorFrame(
            self.batch_editor_tab,
            run_background=self.run_background,
            log=self.log,
            on_saved=self._batch_edit_saved,
        )
        self.batch_editor.grid(row=0, column=0, sticky="nsew")

        self.dictionary_tab.rowconfigure(0, weight=1)
        self.dictionary_tab.columnconfigure(0, weight=2)
        self.dictionary_tab.columnconfigure(1, weight=3)
        self.dictionary_tree = ttk.Treeview(self.dictionary_tab, columns=("count", "offset"), show="tree headings")
        self.dictionary_tree.heading("#0", text="Definition / type value")
        self.dictionary_tree.heading("count", text="Args/Count")
        self.dictionary_tree.heading("offset", text="Offset")
        self.dictionary_tree.column("#0", width=430, stretch=True)
        self.dictionary_tree.column("count", width=80, anchor="e", stretch=False)
        self.dictionary_tree.column("offset", width=105, anchor="e", stretch=False)
        self.dictionary_tree.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.dictionary_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_selected_dictionary_item())
        self.dictionary_details = tk.Text(self.dictionary_tab, wrap="word", font=("Consolas", 9))
        self.dictionary_details.grid(row=0, column=1, sticky="nsew")

        self.evidence_tab.rowconfigure(0, weight=1)
        self.evidence_tab.columnconfigure(0, weight=1)
        self.evidence_text = tk.Text(self.evidence_tab, wrap="none", font=("Consolas", 9))
        self.evidence_text.grid(row=0, column=0, sticky="nsew")
        ev_y = ttk.Scrollbar(self.evidence_tab, orient="vertical", command=self.evidence_text.yview)
        ev_y.grid(row=0, column=1, sticky="ns")
        ev_x = ttk.Scrollbar(self.evidence_tab, orient="horizontal", command=self.evidence_text.xview)
        ev_x.grid(row=1, column=0, sticky="ew")
        self.evidence_text.configure(yscrollcommand=ev_y.set, xscrollcommand=ev_x.set)

        self.notes_tab.rowconfigure(0, weight=1)
        self.notes_tab.columnconfigure(0, weight=1)
        self.notes_text = tk.Text(self.notes_tab, wrap="word")
        self.notes_text.grid(row=0, column=0, sticky="nsew")
        self._populate_notes(None)
        self._build_decoded_event_editor_tab()
        self._build_probe_tab()

    def _on_campaign_pane_configure(self, _event=None) -> None:
        """Repair a collapsed candidate pane without overriding a user's manual sash."""
        if self._campaign_sash_after_id is not None:
            try:
                self.after_cancel(self._campaign_sash_after_id)
            except Exception:
                pass
        self._campaign_sash_after_id = self.after(60, lambda: self._set_default_campaign_pane_width(force=False))

    def _set_default_campaign_pane_width(self, force: bool = False) -> None:
        """Give campaign sources a useful width and prevent zero-width startup layouts."""
        self._campaign_sash_after_id = None
        if not self.main_pane:
            return
        try:
            self.update_idletasks()
            total = max(1, self.main_pane.winfo_width())
            current = int(self.main_pane.sashpos(0))
            # At windowed/half-screen sizes a 300-360 px source pane keeps the
            # file name and research counters usable while preserving the event grid.
            target = min(360, max(300, int(total * 0.22)))
            if force or current < 230:
                self.main_pane.sashpos(0, target)
        except Exception:
            pass

    def _build_decoded_event_editor_tab(self) -> None:
        tab = self.decoded_editor_tab
        tab.rowconfigure(2, weight=1)
        tab.columnconfigure(0, weight=1)

        ttk.Label(
            tab,
            text=(
                "Double-click any decoded event or select it and choose Edit selected event. Confirmed fields use guarded "
                "drop-downs: event type, class, track(s), and competition rule. FRONTB.LZC is authoritative; saving "
                "recompresses/verifies it and regenerates FRONTB.BUN automatically. Unresolved fields remain read-only."
            ),
            wraplength=1120,
            justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)

        sources = ttk.LabelFrame(tab, text="Synchronized Championship source pair")
        sources.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        sources.columnconfigure(1, weight=1)
        self.editor_frontb_var = tk.StringVar()
        self.editor_globalb_var = tk.StringVar()
        self.editor_language_var = tk.StringVar()
        ttk.Label(sources, text="Authoritative FRONTB.LZC").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(sources, textvariable=self.editor_frontb_var).grid(row=0, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(sources, text="Browse...", command=self._browse_editor_frontb).grid(row=0, column=2, padx=4, pady=4)
        ttk.Label(sources, text="GLOBALB.BUN/LZC (track catalog)").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(sources, textvariable=self.editor_globalb_var).grid(row=1, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(sources, text="Browse...", command=self._browse_editor_globalb).grid(row=1, column=2, padx=4, pady=4)
        ttk.Label(sources, text="FE_ENGLISH.BIN (visible text)").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(sources, textvariable=self.editor_language_var).grid(row=2, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(sources, text="Browse...", command=self._browse_editor_language).grid(row=2, column=2, padx=4, pady=4)
        button_row = ttk.Frame(sources)
        button_row.grid(row=3, column=0, columnspan=3, sticky="w", padx=6, pady=(3, 7))
        ttk.Button(button_row, text="Auto-detect active workspace", command=self._auto_detect_decoded_editor).pack(side="left", padx=(0, 6))
        ttk.Button(button_row, text="Load / refresh decoded Championship", command=lambda: self._load_decoded_editor(background=True)).pack(side="left", padx=(0, 6))
        self.editor_restore_button = ttk.Button(button_row, text="Restore structured-editor backups", command=self._restore_structured_editor_backups, state="disabled")
        self.editor_restore_button.pack(side="left")

        pane = ttk.PanedWindow(tab, orient="horizontal")
        pane.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))

        events_box = ttk.LabelFrame(pane, text="Decoded FRONTB event records")
        events_box.rowconfigure(0, weight=1)
        events_box.columnconfigure(0, weight=1)
        self.decoded_event_tree = ttk.Treeview(
            events_box,
            columns=("number", "title", "internal", "type", "class", "track", "laps", "rule", "offset"),
            show="headings",
            selectmode="browse",
        )
        decoded_columns = (
            ("number", "#", 36),
            ("title", "Title reference", 205),
            ("internal", "Internal label", 220),
            ("type", "Event type", 155),
            ("class", "Class", 50),
            ("track", "Track(s)", 200),
            ("laps", "Lap(s)", 78),
            ("rule", "Competition rule", 170),
            ("offset", "Raw offset", 105),
        )
        for key, label, width in decoded_columns:
            self.decoded_event_tree.heading(key, text=label)
            self.decoded_event_tree.column(key, width=width, stretch=key not in {"number", "class", "offset"})
        self.decoded_event_tree.grid(row=0, column=0, sticky="nsew")
        decoded_y = ttk.Scrollbar(events_box, orient="vertical", command=self.decoded_event_tree.yview)
        decoded_y.grid(row=0, column=1, sticky="ns")
        decoded_x = ttk.Scrollbar(events_box, orient="horizontal", command=self.decoded_event_tree.xview)
        decoded_x.grid(row=1, column=0, sticky="ew")
        self.decoded_event_tree.configure(yscrollcommand=decoded_y.set, xscrollcommand=decoded_x.set)
        self.decoded_event_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_decoded_event_details())
        self.decoded_event_tree.bind("<Double-1>", self._open_selected_decoded_event_editor)
        pane.add(events_box, weight=5)

        details = ttk.LabelFrame(pane, text="Selected event / field confidence")
        details.rowconfigure(2, weight=1)
        details.columnconfigure(0, weight=1)
        self.editor_open_button = ttk.Button(details, text="Edit selected event...", command=self._open_selected_decoded_event_editor, state="disabled")
        self.editor_open_button.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        ttk.Label(
            details,
            text=(
                "Visible titles and descriptions come from FE_ENGLISH.BIN and are editable in-place when they fit their "
                "existing slots. Laps, rewards, eligibility, and opponents are decoded; event-unlock progression links remain unresolved."
            ),
            wraplength=430,
            justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))
        self.decoded_editor_text = tk.Text(details, height=18, wrap="word", font=("Consolas", 9))
        self.decoded_editor_text.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.decoded_editor_text.insert("1.0", "Championship data will auto-load when this tab is opened.")
        pane.add(details, weight=3)
        self.after_idle(lambda: self._set_editor_pane_width(pane))

    def _set_editor_pane_width(self, pane) -> None:
        try:
            pane.update_idletasks()
            pane.sashpos(0, max(560, int(pane.winfo_width() * 0.64)))
        except Exception:
            pass

    def _browse_editor_frontb(self) -> None:
        path = filedialog.askopenfilename(
            title="Select FRONTB.BUN or FRONTB.LZC",
            filetypes=[("FRONTB files", "FRONTB.*"), ("All files", "*.*")],
        )
        if path:
            self.editor_frontb_var.set(path)

    def _browse_editor_globalb(self) -> None:
        path = filedialog.askopenfilename(
            title="Select GLOBALB.BUN or GLOBALB.LZC",
            filetypes=[("GLOBALB files", "GLOBALB.*"), ("All files", "*.*")],
        )
        if path:
            self.editor_globalb_var.set(path)

    def _browse_editor_language(self) -> None:
        path = filedialog.askopenfilename(
            title="Select FE_ENGLISH.BIN",
            filetypes=[("Frontend language", "FE_*.BIN"), ("BIN files", "*.BIN"), ("All files", "*.*")],
        )
        if path:
            self.editor_language_var.set(path)

    def _auto_detect_decoded_editor(self) -> None:
        root = self.get_active_extracted_root()
        if not root or not Path(root).exists():
            messagebox.showwarning("No extracted workspace", "Open/extract an ISO and unpack ZZDATA first.")
            return
        pair = discover_frontb_pair(Path(root))
        if not pair.lzc_path:
            messagebox.showwarning("FRONTB.LZC not found", "No authoritative FRONTB.LZC was found beneath the active workspace.")
            return
        self.editor_frontb_var.set(str(pair.lzc_path))
        globalb = discover_globalb(Path(root))
        if globalb:
            self.editor_globalb_var.set(str(globalb))
        language = discover_frontend_language(Path(root))
        if language:
            self.editor_language_var.set(str(language))
        self._load_decoded_editor(background=True)

    def _load_decoded_editor(self, background: bool = False) -> None:
        try:
            source_text = self.editor_frontb_var.get().strip()
            if not source_text:
                raise ValueError("Select FRONTB.LZC first.")
            pair = resolve_frontb_pair(Path(source_text))
            if not pair.lzc_path:
                raise ValueError("Structured event editing requires FRONTB.LZC. Select the LZC or its sibling BUN pair.")
            globalb_text = self.editor_globalb_var.get().strip()
            globalb = Path(globalb_text) if globalb_text else None
            if globalb and not globalb.is_file():
                raise FileNotFoundError(globalb)
            language_text = self.editor_language_var.get().strip()
            language = Path(language_text) if language_text else None
            if language and not language.is_file():
                raise FileNotFoundError(language)

            def task() -> None:
                data = parse_championship_file(pair.lzc_path, globalb_path=globalb)
                language_data = parse_frontend_language_file(language) if language else None
                baseline_data = None
                baseline_path = pair.lzc_path.with_suffix(pair.lzc_path.suffix + ".bak")
                if baseline_path.is_file():
                    try:
                        baseline_data = parse_championship_file(baseline_path, globalb_path=globalb)
                    except Exception as exc:
                        self.log(f"Championship clean baseline could not be decoded: {exc}")
                self._post_ui(
                    lambda: self._finish_loaded_decoded_editor(
                        pair, globalb, language, language_data, data, baseline_data
                    )
                )

            self.status_var.set("Loading and decoding FRONTB Championship data...")
            if background and self.run_background:
                self.run_background("Load Championship FRONTB", task)
            else:
                data = parse_championship_file(pair.lzc_path, globalb_path=globalb)
                language_data = parse_frontend_language_file(language) if language else None
                baseline_data = None
                baseline_path = pair.lzc_path.with_suffix(pair.lzc_path.suffix + ".bak")
                if baseline_path.is_file():
                    try:
                        baseline_data = parse_championship_file(baseline_path, globalb_path=globalb)
                    except Exception as exc:
                        self.log(f"Championship clean baseline could not be decoded: {exc}")
                self._finish_loaded_decoded_editor(
                    pair, globalb, language, language_data, data, baseline_data
                )
        except Exception as exc:
            self.decoded_editor_pair = None
            self.decoded_editor_data = None
            self.randomizer_button.configure(state="disabled")
            if hasattr(self, "editor_open_button"):
                self.editor_open_button.config(state="disabled")
            messagebox.showerror("Load Championship failed", str(exc))

    def _finish_loaded_decoded_editor(
        self, pair: FrontbPair, globalb: Optional[Path], language: Optional[Path],
        language_data: Optional[FrontendLanguageData], data: ChampionshipData,
        baseline_data: Optional[ChampionshipData] = None,
    ) -> None:
        self.decoded_editor_pair = pair
        self.decoded_editor_data = data
        self.decoded_editor_globalb = globalb
        self.decoded_editor_language_path = language
        self.decoded_editor_language_data = language_data
        self.editor_frontb_var.set(str(pair.lzc_path or pair.source_path))
        if globalb:
            self.editor_globalb_var.set(str(globalb))
        if language:
            self.editor_language_var.set(str(language))
        self._populate_decoded_editor(data)
        self.batch_editor.load(data, pair, globalb, language_data, baseline_data)
        self.randomizer_button.configure(
            state="normal" if pair.lzc_path and pair.bun_path and language_data and language else "disabled"
        )
        self.status_var.set(
            f"Decoded {len(data.events)} Championship records"
            + (f" with {language_data.count} English strings" if language_data else " (FE_ENGLISH not loaded)")
            + "; double-click an event to edit."
        )
        self.refresh_fast_test_status()

    def _populate_decoded_editor(self, data: ChampionshipData) -> None:
        self.decoded_event_tree.delete(*self.decoded_event_tree.get_children())
        for event in data.events:
            reference = next((item for item in CHAMPIONSHIP_REFERENCE_EVENTS if item.number == event.number), None)
            track_text = " | ".join(
                f"0x{data.race_configuration(index).track_code:02X} {data.track_name(data.race_configuration(index).track_code)}"
                for index in event.race_config_indices
            )
            lap_text = " | ".join(str(data.race_configuration(index).lap_count) for index in event.race_config_indices)
            self.decoded_event_tree.insert(
                "", "end", iid=f"decoded_event_{event.number}", values=(
                    event.number,
                    (self.decoded_editor_language_data.text(event.title_string_id, "") if self.decoded_editor_language_data else "")
                    or (reference.title if reference else "Unknown / extra record"),
                    event.internal_name,
                    event.event_type_name,
                    event.class_tier,
                    track_text,
                    lap_text,
                    event.completion_rule.description if event.completion_rule else "Unmapped",
                    f"0x{event.record_offset:08X}",
                ),
            )
        complete_pair = bool(
            self.decoded_editor_pair
            and self.decoded_editor_pair.lzc_path
            and self.decoded_editor_pair.bun_path
            and self.decoded_editor_pair.lzc_path.is_file()
            and self.decoded_editor_pair.bun_path.is_file()
        )
        self.editor_open_button.config(state="normal" if complete_pair else "disabled")
        backups_exist = False
        if self.decoded_editor_pair and self.decoded_editor_pair.lzc_path and self.decoded_editor_pair.bun_path:
            def has_baseline(path: Path) -> bool:
                return (
                    path.with_suffix(path.suffix + ".bak").is_file()
                    or Path(str(path) + ".championship_editor.bak").is_file()
                    or Path(str(path) + ".championship_event.bak").is_file()
                )
            backups_exist = has_baseline(self.decoded_editor_pair.lzc_path) and has_baseline(self.decoded_editor_pair.bun_path)
        self.editor_restore_button.config(state="normal" if backups_exist else "disabled")
        if data.events:
            iid = f"decoded_event_{data.events[0].number}"
            self.decoded_event_tree.selection_set(iid)
            self.decoded_event_tree.focus(iid)
            self.decoded_event_tree.see(iid)
            self._show_decoded_event_details()

    def _selected_decoded_event_number(self) -> Optional[int]:
        selection = self.decoded_event_tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0].rsplit("_", 1)[1])
        except Exception:
            return None

    def _show_decoded_event_details(self) -> None:
        if not self.decoded_editor_data:
            return
        number = self._selected_decoded_event_number()
        if number is None:
            return
        try:
            event = self.decoded_editor_data.event(number)
        except Exception:
            return
        reference = next((item for item in CHAMPIONSHIP_REFERENCE_EVENTS if item.number == number), None)
        lines = [
            f"Event {event.number:02d}",
            f"Visible title: {(self.decoded_editor_language_data.text(event.title_string_id, '') if self.decoded_editor_language_data else '') or (reference.title if reference else 'Unknown / extra record')}",
            f"Visible title reference: 0x{event.title_string_id:08X}",
            ("  Status: confirmed FE_ENGLISH fixed-slot localization field." if self.decoded_editor_language_data else "  Status: FE_ENGLISH not loaded."),
            f"Visible description: {(self.decoded_editor_language_data.text(event.description_string_id, '') if self.decoded_editor_language_data else 'Not loaded').replace('@', ' / ')}",
            f"Internal developer label: {event.internal_name}",
            "  Status: confirmed fixed storage; not confirmed as the player-visible title.",
            f"Event type: {event.event_type_name} ({event.event_type_code})",
            "  Status: confirmed writable byte. Types 5/6 are experimental Hot Pursuit-only values.",
            f"Class tier: {event.class_tier}",
            "  Status: confirmed writable byte.",
            f"Competition: {event.completion_rule.description if event.completion_rule else 'not mapped'}",
            "  Status: confirmed writable type/value when mapped.",
            f"Title localization ID: 0x{event.title_string_id:08X}",
            f"Description localization ID: 0x{event.description_string_id:08X}",
            f"Raw event record offset: 0x{event.record_offset:08X}",
            "",
            "Race slots:",
        ]
        for slot, index in enumerate(event.race_config_indices, 1):
            race = self.decoded_editor_data.race_configuration(index)
            lines.append(
                f"  {slot}: cfg {index} @0x{race.decoded_offset:08X} [{race.raw_hex}] -> "
                f"0x{race.track_code:02X} {self.decoded_editor_data.track_name(race.track_code)}; "
                f"laps/attempts={race.lap_count}"
            )
        lines.extend([
            "",
            f"Opponent roster indices: {list(event.opponent_indices)}",
            "  Status: indices and car IDs confirmed; skin/color and difficulty 0–9 are editable with guarded controls.",
            f"Eligibility indices: {list(event.eligibility_indices)}",
            f"Reward indices: {list(event.reward_indices)}",
            "Reward and eligibility mappings are decoded. Event unlock/progression links remain unresolved.",
        ])
        self.decoded_editor_text.delete("1.0", "end")
        self.decoded_editor_text.insert("1.0", "\n".join(lines))

    def _open_selected_decoded_event_editor(self, _event=None) -> None:
        number = self._selected_decoded_event_number()
        if number is not None:
            self._open_event_editor(number)

    def _open_selected_summary_event_editor(self, _event=None) -> None:
        selection = self.event_tree.selection()
        if not selection:
            return
        iid = selection[0]
        try:
            if iid.startswith("event_slot_"):
                number = int(iid.rsplit("_", 1)[1])
            else:
                values = self.event_tree.item(iid, "values")
                number = int(values[0])
        except Exception:
            return
        self._open_event_editor(number)

    def _open_event_editor(self, number: int) -> None:
        if not self.decoded_editor_data or not self.decoded_editor_pair:
            messagebox.showinfo("Championship data is still loading", "Wait for FRONTB to finish decoding, then try again.")
            return
        if not self.decoded_editor_pair.lzc_path or not self.decoded_editor_pair.bun_path:
            messagebox.showwarning(
                "Synchronized pair required",
                "Structured editing requires sibling FRONTB.LZC and FRONTB.BUN. The LZC is edited and BUN is regenerated automatically.",
            )
            return
        reference = next((item for item in CHAMPIONSHIP_REFERENCE_EVENTS if item.number == number), None)
        ChampionshipEventEditorDialog(
            self,
            data=self.decoded_editor_data,
            event_number=number,
            pair=self.decoded_editor_pair,
            globalb_path=self.decoded_editor_globalb,
            reference_title=(self.decoded_editor_language_data.text(self.decoded_editor_data.event(number).title_string_id, "") if self.decoded_editor_language_data else "")
                or (reference.title if reference else "Unknown / extra record"),
            language_path=self.decoded_editor_language_path,
            language_data=self.decoded_editor_language_data,
            run_background=self.run_background,
            log=self.log,
            on_saved=self._structured_edit_saved,
        )

    def _open_randomizer_creator(self) -> None:
        if not self.decoded_editor_data or not self.decoded_editor_pair:
            messagebox.showinfo("Championship data is still loading", "Wait for FRONTB to finish decoding, then try again.")
            return
        if not self.decoded_editor_pair.lzc_path or not self.decoded_editor_pair.bun_path:
            messagebox.showwarning(
                "Synchronized FRONTB pair required",
                "Champ Randomizer requires sibling FRONTB.LZC and FRONTB.BUN files.",
            )
            return
        if not self.decoded_editor_language_path or not self.decoded_editor_language_data:
            messagebox.showwarning(
                "FE_ENGLISH.BIN required",
                "Champ Randomizer needs ZZDATA\\LANGUAGES\\FE_ENGLISH.BIN to generate visible titles and descriptions.",
            )
            return
        active_root = self.get_active_extracted_root()
        workspace_path = (active_root.parent if active_root and active_root.name.lower() == "zzdata_extracted" else None)
        ChampionshipRandomizerDialog(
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
            f"Champ Randomizer seed {result.seed} saved; {result.event_count} events; "
            f"{result.frontb_change_count} FRONTB write(s); {result.language_change_count} language string(s)"
        )
        self.status_var.set(
            f"Randomizer seed {result.seed} saved for {result.event_count} events; use Create ISO."
        )
        self.refresh_fast_test_status()
        self._load_decoded_editor(background=True)

    def _structured_edit_saved(self, result) -> None:
        self.log(
            f"Championship Event {result.event_number} structured edit saved; "
            f"{len(result.changes)} field change(s); LZC/BUN verified synchronized"
        )
        self.status_var.set(
            f"Event {result.event_number} saved with {len(result.changes)} verified change(s); FRONTB.LZC/BUN synchronized."
        )
        self.refresh_fast_test_status()
        self._load_decoded_editor(background=True)

    def _batch_edit_saved(self, result) -> None:
        self.log(
            f"Championship campaign batch saved; {len(result.event_numbers)} event(s), "
            f"{len(result.changes)} verified field change(s); LZC/BUN synchronized"
        )
        self.status_var.set(
            f"Campaign batch saved for {len(result.event_numbers)} event(s); FRONTB.LZC/BUN synchronized."
        )
        self.refresh_fast_test_status()
        self._load_decoded_editor(background=True)

    def _restore_structured_editor_backups(self) -> None:
        try:
            if not self.decoded_editor_pair:
                source = self.editor_frontb_var.get().strip()
                if not source:
                    raise ValueError("Select FRONTB.LZC first.")
                self.decoded_editor_pair = resolve_frontb_pair(Path(source))
            if not messagebox.askyesno(
                "Restore Championship editor backups?",
                "Restore both FRONTB.LZC and FRONTB.BUN from the original structured-editor backups?",
            ):
                return
            restored = list(restore_championship_event_editor_backups(self.decoded_editor_pair))
            if self.decoded_editor_language_path and self.decoded_editor_language_path.with_suffix(
                self.decoded_editor_language_path.suffix + ".bak"
            ).is_file():
                restore_frontend_language_backup(self.decoded_editor_language_path)
                restored.append(self.decoded_editor_language_path)
            self.log("Restored structured Championship backups: " + ", ".join(str(path) for path in restored))
            self.status_var.set("Championship FRONTB/language backups restored and synchronization verified.")
            self._load_decoded_editor(background=True)
        except Exception as exc:
            messagebox.showerror("Restore Championship backups failed", str(exc))

    def refresh_fast_test_status(self, show_dialog: bool = False) -> None:
        if not hasattr(self, "frontb_fast_test_var"):
            return
        if not self.decoded_editor_pair:
            self.frontb_fast_test_var.set("FRONTB build status: no decoded FRONTB pair loaded")
            return
        root = self.get_active_extracted_root()
        if not root:
            self.frontb_fast_test_var.set("FRONTB build status: no active extracted workspace")
            return
        try:
            status = inspect_championship_fast_test_status(self.decoded_editor_pair, Path(root))
            language_status = inspect_language_fast_test_status(self.decoded_editor_language_path, Path(root))
            self.frontb_fast_test_var.set("FRONTB build status: " + status.summary)
            self.language_fast_test_var.set("FE_ENGLISH build status: " + language_status.summary)
            self.log(
                "Championship Fast Test status: "
                f"frontb={status.state}; frontb_slots={status.verified_slots}; "
                f"language={language_status.state}; language_slots={language_status.verified_slots}"
            )
            if show_dialog:
                lines = ["FRONTB", status.summary]
                lines.extend(status.details)
                lines.extend(["", "FE_ENGLISH", language_status.summary])
                lines.extend(language_status.details)
                output_iso = status.output_iso or language_status.output_iso
                manifest_path = status.manifest_path or language_status.manifest_path
                if output_iso:
                    lines.extend(["", f"Fast Test ISO: {output_iso}"])
                if manifest_path:
                    lines.append(f"Manifest: {manifest_path}")
                messagebox.showinfo("Championship build status", "\n".join(lines))
        except Exception as exc:
            self.frontb_fast_test_var.set(f"FRONTB build status: verification failed - {exc}")
            if hasattr(self, "language_fast_test_var"):
                self.language_fast_test_var.set(f"FE_ENGLISH build status: verification failed - {exc}")
            if show_dialog:
                messagebox.showerror("Championship FRONTB verification failed", str(exc))

    def _build_probe_tab(self) -> None:
        self.probe_tab.rowconfigure(1, weight=1)
        self.probe_tab.columnconfigure(0, weight=1)
        ttk.Label(
            self.probe_tab,
            text=(
                "Advanced research tool for fields beyond the decoded Event 1 track byte. Every write checks the expected current "
                "value, preserves a .championship.bak, and records a JSON manifest. Use the Structured event editor for all "
                "confirmed FRONTB fields. Use the structured editor for localization and existing rewards; progression remains unresolved."
            ),
            wraplength=1000, justify="left",
        ).grid(row=0, column=0, sticky="ew", padx=8, pady=8)

        pane = ttk.PanedWindow(self.probe_tab, orient="horizontal")
        pane.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))

        catalog = ttk.LabelFrame(pane, text="30-event reference catalog")
        catalog.rowconfigure(0, weight=1)
        catalog.columnconfigure(0, weight=1)
        self.probe_catalog_tree = ttk.Treeview(
            catalog, columns=("number", "title", "type", "reward"), show="headings", selectmode="browse"
        )
        for key, label, width in (("number", "#", 38), ("title", "Event title", 260), ("type", "Type", 120), ("reward", "Known reward", 180)):
            self.probe_catalog_tree.heading(key, text=label)
            self.probe_catalog_tree.column(key, width=width, stretch=key != "number")
        for event in CHAMPIONSHIP_REFERENCE_EVENTS:
            self.probe_catalog_tree.insert("", "end", iid=f"probe_event_{event.number}", values=(event.number, event.title, event.event_type, event.reward))
        self.probe_catalog_tree.grid(row=0, column=0, sticky="nsew")
        catalog_scroll = ttk.Scrollbar(catalog, orient="vertical", command=self.probe_catalog_tree.yview)
        catalog_scroll.grid(row=0, column=1, sticky="ns")
        self.probe_catalog_tree.configure(yscrollcommand=catalog_scroll.set)
        pane.add(catalog, weight=3)

        controls = ttk.LabelFrame(pane, text="Reversible decoded-offset patch")
        controls.columnconfigure(1, weight=1)
        self.probe_source_var = tk.StringVar()
        self.probe_offset_var = tk.StringVar(value="0x0")
        self.probe_type_var = tk.StringVar(value="u32")
        self.probe_expected_var = tk.StringVar()
        self.probe_replacement_var = tk.StringVar()
        self.probe_note_var = tk.StringVar(value="Event 1 controlled field experiment")

        ttk.Label(controls, text="Source file").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(controls, textvariable=self.probe_source_var).grid(row=0, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(controls, text="Browse...", command=self._browse_probe_source).grid(row=0, column=2, padx=4, pady=4)
        ttk.Button(controls, text="Use selected candidate", command=self._use_selected_candidate_for_probe).grid(row=1, column=1, sticky="w", padx=6, pady=(0, 6))

        ttk.Label(controls, text="Decoded offset").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(controls, textvariable=self.probe_offset_var, width=18).grid(row=2, column=1, sticky="w", padx=6, pady=4)
        ttk.Label(controls, text="Value type").grid(row=3, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(controls, textvariable=self.probe_type_var, values=("u8", "u16", "u32", "s32", "float32"), state="readonly", width=12).grid(row=3, column=1, sticky="w", padx=6, pady=4)
        ttk.Button(controls, text="Inspect current value", command=self._inspect_probe_value).grid(row=3, column=2, padx=4, pady=4)

        ttk.Label(controls, text="Expected current").grid(row=4, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(controls, textvariable=self.probe_expected_var).grid(row=4, column=1, sticky="ew", padx=6, pady=4)
        ttk.Label(controls, text="Replacement").grid(row=5, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(controls, textvariable=self.probe_replacement_var).grid(row=5, column=1, sticky="ew", padx=6, pady=4)
        ttk.Label(controls, text="Experiment note").grid(row=6, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(controls, textvariable=self.probe_note_var).grid(row=6, column=1, columnspan=2, sticky="ew", padx=6, pady=4)

        buttons = ttk.Frame(controls)
        buttons.grid(row=7, column=0, columnspan=3, sticky="w", padx=6, pady=8)
        ttk.Button(buttons, text="Apply controlled patch", command=self._apply_probe_patch).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Restore original backup", command=self._restore_probe_patch).pack(side="left")

        self.probe_result_text = tk.Text(controls, height=12, wrap="word", font=("Consolas", 9))
        self.probe_result_text.grid(row=8, column=0, columnspan=3, sticky="nsew", padx=6, pady=(0, 6))
        controls.rowconfigure(8, weight=1)
        pane.add(controls, weight=4)

    @staticmethod
    def _parse_probe_offset(text: str) -> int:
        return int(text.strip(), 0)

    def _browse_probe_source(self) -> None:
        path = filedialog.askopenfilename(title="Select Championship candidate source")
        if path:
            self.probe_source_var.set(path)

    def _use_selected_candidate_for_probe(self) -> None:
        selection = self.candidate_tree.selection()
        candidate = self.candidate_by_iid.get(selection[0]) if selection else None
        if not candidate:
            messagebox.showinfo("No candidate selected", "Select a candidate campaign source in the left pane first.")
            return
        self.probe_source_var.set(candidate.path)
        self.probe_result_text.delete("1.0", "end")
        self.probe_result_text.insert("1.0", f"Selected source: {candidate.path}\nDecoded size: {candidate.decoded_size:,}\nReference title matches: {len(candidate.reference_matches)}")

    def _inspect_probe_value(self) -> None:
        try:
            source = Path(self.probe_source_var.get().strip())
            offset = self._parse_probe_offset(self.probe_offset_var.get())
            value = read_decoded_value(source, offset, self.probe_type_var.get())
            self.probe_expected_var.set(value.split(" ", 1)[0])
            self.probe_result_text.delete("1.0", "end")
            self.probe_result_text.insert("1.0", f"{source}\nDecoded offset: 0x{offset:08X}\nCurrent {self.probe_type_var.get()}: {value}")
        except Exception as exc:
            messagebox.showerror("Inspect failed", str(exc))

    def _apply_probe_patch(self) -> None:
        try:
            source = Path(self.probe_source_var.get().strip())
            offset = self._parse_probe_offset(self.probe_offset_var.get())
            if not self.probe_expected_var.get().strip() or not self.probe_replacement_var.get().strip():
                raise ValueError("Enter both the expected current value and replacement value.")
            if not messagebox.askyesno(
                "Apply experimental Championship patch?",
                "This writes one numeric value at a decoded file offset. The field meaning is not confirmed until tested in game.\n\nA backup and JSON manifest will be created. Continue?",
            ):
                return
            result = apply_event_probe_patch(
                source,
                decoded_offset=offset,
                value_type=self.probe_type_var.get(),
                expected_value=self.probe_expected_var.get(),
                replacement_value=self.probe_replacement_var.get(),
                note=self.probe_note_var.get(),
            )
            lines = [
                "PATCH APPLIED",
                f"Source: {result.source_path}",
                f"Decoded offset: 0x{result.decoded_offset:08X}",
                f"Type: {result.value_type}",
                f"Old: {result.old_value}",
                f"New: {result.new_value}",
                f"Compressed source: {result.compressed}",
                f"Backup: {result.backup_path}",
                f"Manifest: {result.manifest_path}",
                "",
                "Next: use Create ISO, boot from a clean PCSX2 launch, and record exactly what changed or whether the game failed.",
            ]
            self.probe_result_text.delete("1.0", "end")
            self.probe_result_text.insert("1.0", "\n".join(lines))
            self.log(f"Championship probe patch: {source} decoded 0x{offset:X} {result.old_value} -> {result.new_value}")
            self.status_var.set("Controlled Championship probe patch applied; use Create ISO for in-game QA.")
        except Exception as exc:
            messagebox.showerror("Championship patch failed", str(exc))

    def _restore_probe_patch(self) -> None:
        try:
            source = Path(self.probe_source_var.get().strip())
            backup = restore_event_probe_backup(source)
            self.probe_result_text.delete("1.0", "end")
            self.probe_result_text.insert("1.0", f"Restored original bytes from:\n{backup}\n\nRebuild/update the Fast Test ISO before retesting.")
            self.log(f"Restored Championship probe backup for {source}")
            self.status_var.set("Championship probe source restored from backup.")
        except Exception as exc:
            messagebox.showerror("Restore failed", str(exc))

    def _populate_event_slots(self, slots: Sequence[CampaignEventSlot]) -> None:
        self.event_tree.delete(*self.event_tree.get_children())
        for slot in slots:
            self.event_tree.insert("", "end", iid=f"event_slot_{slot.number}", values=(
                slot.number,
                slot.enum_value,
                slot.title_reference,
                slot.internal_name,
                slot.event_type,
                slot.class_tier,
                slot.track_reference,
                slot.completion_rule,
                slot.reward_reference,
                slot.unlock_links,
                slot.eligibility,
                slot.confidence,
                slot.race_configurations,
                slot.retail_record_offset,
            ))

    def _populate_notes(self, result: Optional[ChampionshipScanResult]) -> None:
        self.notes_text.config(state="normal")
        self.notes_text.delete("1.0", "end")
        if not result:
            self.notes_text.insert(
                "1.0",
                "Scan a clean extracted workspace to decode FRONTB Championship records and combine them with the CEA9F930 schema.\n\n"
                "Confirmed editors now cover tracks, completion rules, existing rewards, fixed-size localized text, and Eligibility Phase 1. Arbitrary eligibility-table growth, opponents, and progression links remain research targets."
            )
        else:
            lines = ["CONFIRMED\n"]
            lines.extend(f"• {item}" for item in result.confirmed_findings)
            lines.append("\nUNRESOLVED\n")
            lines.extend(f"• {item}" for item in result.unresolved_fields)
            lines.append(
                "\nRecommended next test\n"
                "Double-click an event row and change one confirmed field at a time in the Structured event editor. "
                "For the first in-game test, change Event 1 from National Forest (0x0C) to Island Outskirts (0x3D), "
                "build/update the Fast Test ISO, and record preview, race load, finish, reward, and Events 2/3 unlock behavior."
            )
            self.notes_text.insert("1.0", "\n".join(lines))
        self.notes_text.config(state="disabled")

    def on_tab_activated(self) -> None:
        """Auto-load the active workspace once without blocking Tk's UI thread."""
        root = self.get_active_extracted_root()
        if not root or not Path(root).exists() or self._load_in_progress:
            return
        pair = discover_frontb_pair(Path(root))
        if not pair.lzc_path or not pair.lzc_path.is_file():
            if not self.scan_result:
                self.status_var.set("No FRONTB.LZC found in the active workspace.")
            return
        stat = pair.lzc_path.stat()
        try:
            with pair.lzc_path.open("rb") as handle:
                signature = handle.read(4)
            if stat.st_size < 16 or signature != b"COMP":
                self.status_var.set("FRONTB.LZC is present but does not look like an EA COMP bundle; auto-load skipped.")
                return
        except OSError:
            return
        key = (str(pair.lzc_path.resolve()), stat.st_mtime_ns, stat.st_size)
        if self._loaded_workspace_key == key and self.decoded_editor_data:
            return
        self._load_in_progress = True
        self.status_var.set("Auto-loading Championship data from FRONTB.LZC...")

        def task() -> None:
            try:
                result = self._build_quick_workspace_result(Path(root), pair)
            except Exception:
                self._post_ui(lambda: setattr(self, "_load_in_progress", False))
                raise
            self._post_ui(lambda: self._finish_auto_load(result, key))

        if self.run_background:
            self.run_background("Auto-load Championship FRONTB", task)
        else:
            task()

    def _build_quick_workspace_result(self, root: Path, pair: FrontbPair) -> ChampionshipScanResult:
        candidates: List[CampaignCandidate] = []
        dictionary: Optional[SpeechEventDictionary] = None
        dictionary_source = ""
        source_paths: List[Path] = []
        if pair.lzc_path:
            source_paths.append(pair.lzc_path)
        if pair.bun_path:
            source_paths.append(pair.bun_path)
        cea = next((path for path in root.rglob("*") if path.is_file() and path.name.upper() == "CEA9F930"), None)
        if cea:
            source_paths.append(cea)
        for path in source_paths:
            candidate, found_dictionary = analyze_candidate(path, root)
            candidates.append(candidate)
            if found_dictionary and dictionary is None:
                dictionary = found_dictionary
                dictionary_source = candidate.relative_path
        globalb = discover_globalb(root)
        championship = parse_championship_file(pair.lzc_path, globalb_path=globalb) if pair.lzc_path else None
        championship_source = str(pair.lzc_path.relative_to(root)) if pair.lzc_path else ""
        confirmed, unresolved = _build_findings(dictionary, dictionary_source, championship, championship_source)
        slots = build_event_slots(dictionary, championship)
        apply_reference_matches_to_slots(slots, candidates)
        return ChampionshipScanResult(
            generated_at=datetime.now().isoformat(timespec="seconds"),
            extracted_root=str(root.resolve()),
            candidates=sorted(candidates, key=lambda item: item.score, reverse=True),
            dictionary_source=dictionary_source,
            dictionary=dictionary,
            championship_source=championship_source,
            championship=championship,
            event_slots=slots,
            confirmed_findings=confirmed,
            unresolved_fields=unresolved,
            inspected_file_count=len(source_paths),
        )

    def _finish_auto_load(self, result: ChampionshipScanResult, key: Tuple[str, int, int]) -> None:
        self._load_in_progress = False
        self._loaded_workspace_key = key
        self.scan_result = result
        self._display_scan(result)
        self.status_var.set(
            f"Auto-loaded {len(result.championship.events) if result.championship else 0} Championship records; "
            "double-click an event to edit confirmed fields."
        )

    def scan_workspace(self) -> None:
        root = self.get_active_extracted_root()
        if not root or not root.exists():
            messagebox.showwarning("No extracted workspace", "Open an ISO, extract it, and run Unpack ZZDATA first.")
            return
        if self._load_in_progress:
            return
        self._load_in_progress = True

        def task() -> None:
            try:
                result = scan_championship_sources(root, extra_paths=self.get_extra_paths(), log=self.log)
            except Exception:
                self._post_ui(lambda: setattr(self, "_load_in_progress", False))
                raise
            self._post_ui(lambda: self._finish_full_scan(result))

        self.status_var.set("Scanning likely Championship/event-tree sources in the background...")
        if self.run_background:
            self.run_background("Championship Event Explorer scan", task)
        else:
            task()

    def _finish_full_scan(self, result: ChampionshipScanResult) -> None:
        self._load_in_progress = False
        self.scan_result = result
        self._display_scan(result)

    def open_candidate(self, path: Path) -> None:
        """Load a supported file asynchronously so double-click cannot freeze Tk."""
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
        self.status_var.set(f"Loading {path.name} and decoding campaign data in the background...")

        def task() -> None:
            try:
                candidate, dictionary = analyze_candidate(path, Path(root))
                championship: Optional[ChampionshipData] = None
                championship_source = ""
                pair = resolve_frontb_pair(path) if path.name.upper() in {"FRONTB.BUN", "FRONTB.LZC"} else None
                if pair and pair.lzc_path:
                    championship = parse_championship_file(pair.lzc_path, globalb_path=discover_globalb(Path(root)))
                    championship_source = candidate.relative_path
                confirmed, unresolved = _build_findings(dictionary, str(path), championship, championship_source)
                slots = build_event_slots(dictionary, championship)
                apply_reference_matches_to_slots(slots, [candidate])
                result = ChampionshipScanResult(
                    generated_at=datetime.now().isoformat(timespec="seconds"),
                    extracted_root=str(Path(root).resolve()),
                    candidates=[candidate],
                    dictionary_source=str(path) if dictionary else "",
                    dictionary=dictionary,
                    championship_source=championship_source,
                    championship=championship,
                    event_slots=slots,
                    confirmed_findings=confirmed,
                    unresolved_fields=unresolved,
                    inspected_file_count=1,
                )
            except Exception:
                self._post_ui(lambda: setattr(self, "_load_in_progress", False))
                raise
            self._post_ui(lambda: self._finish_candidate_load(result))

        if self.run_background:
            self.run_background(f"Load Championship source: {path.name}", task)
        else:
            task()

    def _finish_candidate_load(self, result: ChampionshipScanResult) -> None:
        self._load_in_progress = False
        self.scan_result = result
        self._display_scan(result)

    def _display_scan(self, result: ChampionshipScanResult) -> None:
        self.candidate_tree.delete(*self.candidate_tree.get_children())
        self.candidate_by_iid.clear()
        for index, candidate in enumerate(result.candidates):
            iid = f"candidate_{index}"
            self.candidate_tree.insert("", "end", iid=iid, text=candidate.relative_path)
            self.candidate_by_iid[iid] = candidate
        self._populate_dictionary(result.dictionary)
        self._populate_event_slots(result.event_slots)
        self._populate_notes(result)
        self.export_button.config(state="normal")
        dictionary_text = f"; dictionary: {result.dictionary_source}" if result.dictionary else "; event dictionary not found"
        championship_text = (
            f"; decoded Championship: {result.championship_source} ({len(result.championship.events)} records)"
            if result.championship else "; Championship container not decoded"
        )
        self.status_var.set(
            f"Inspected {result.inspected_file_count} files; {len(result.candidates)} evidence candidates"
            f"{dictionary_text}{championship_text}"
        )
        if result.championship and result.championship_source:
            source_path = Path(result.championship.source_path)
            try:
                self.decoded_editor_pair = resolve_frontb_pair(source_path)
            except Exception:
                self.decoded_editor_pair = FrontbPair(source_path if source_path.suffix.upper() == ".BUN" else None, source_path if source_path.suffix.upper() == ".LZC" else None)
            self.decoded_editor_data = result.championship
            root_path = Path(result.extracted_root)
            self.decoded_editor_globalb = discover_globalb(root_path)
            self.editor_frontb_var.set(str(source_path))
            if self.decoded_editor_globalb:
                self.editor_globalb_var.set(str(self.decoded_editor_globalb))
            self._populate_decoded_editor(result.championship)
        self.after_idle(lambda: self._set_default_campaign_pane_width(force=False))
        if result.candidates:
            first = self.candidate_tree.get_children()[0]
            self.candidate_tree.selection_set(first)
            self.candidate_tree.focus(first)
            self._show_selected_candidate()

    def _populate_dictionary(self, dictionary: Optional[SpeechEventDictionary]) -> None:
        self.dictionary_tree.delete(*self.dictionary_tree.get_children())
        self.group_by_iid.clear()
        self.event_definition_by_iid.clear()
        if not dictionary:
            self.dictionary_tree.insert("", "end", text="CEA9F930 dictionary not found", values=(0, ""))
            return
        parent_all = self.dictionary_tree.insert(
            "", "end", text=f"Event definitions ({len(dictionary.events)})", values=(len(dictionary.events), ""), open=False
        )
        for event in dictionary.events:
            iid = f"event_definition_{event.index}"
            self.dictionary_tree.insert(
                parent_all, "end", iid=iid,
                text=f"{event.index:03d}: {event.name}",
                values=(event.argument_count, f"0x{event.offset:08X}"),
            )
            self.event_definition_by_iid[iid] = event
        parent_campaign = self.dictionary_tree.insert("", "end", text="Campaign-related type groups", values=("", ""), open=True)
        parent_other = self.dictionary_tree.insert("", "end", text="Other type groups", values=("", ""), open=False)
        for group in dictionary.groups:
            parent = parent_campaign if group.name in CAMPAIGN_GROUPS else parent_other
            iid = f"group_{group.index}"
            self.dictionary_tree.insert(parent, "end", iid=iid, text=f"{group.index + 1:02d}: {group.name}", values=(len(group.values), ""), open=False)
            self.group_by_iid[iid] = group
            for value in group.values:
                self.dictionary_tree.insert(iid, "end", text=value, values=("", ""))

    def _show_selected_dictionary_item(self) -> None:
        selection = self.dictionary_tree.selection()
        if not selection:
            return
        iid = selection[0]
        self.dictionary_details.delete("1.0", "end")
        event = self.event_definition_by_iid.get(iid)
        if event:
            lines = [
                f"Schema event: {event.name}",
                f"Record index: {event.index}",
                f"Record offset: 0x{event.offset:08X}",
                f"Event ID: {event.event_id}",
                f"Argument count: {event.argument_count}",
                f"Argument type refs (1-based): {event.argument_type_refs}",
                f"Argument type names: {event.argument_type_names}",
                "",
                f"Raw 14 u32 fields: {event.fields}",
                "",
                "This is a schema definition, not a retail Championship event instance.",
            ]
            self.dictionary_details.insert("1.0", "\n".join(lines))
            return
        group = self.group_by_iid.get(iid)
        if group:
            self.dictionary_details.insert("end", f"Type group: {group.name}\n")
            self.dictionary_details.insert("end", f"Zero-based index: {group.index}\n")
            self.dictionary_details.insert("end", f"One-based schema reference: {group.index + 1}\n")
            self.dictionary_details.insert("end", f"Detected enum values: {len(group.values)}\n\n")
            for index, value in enumerate(group.values):
                self.dictionary_details.insert("end", f"{index:02d}: {value}\n")

    def _show_selected_candidate(self) -> None:
        selection = self.candidate_tree.selection()
        if not selection:
            return
        candidate = self.candidate_by_iid.get(selection[0])
        if not candidate:
            return
        lines = [
            f"Path: {candidate.path}",
            f"Relative path: {candidate.relative_path}",
            f"File size: {candidate.file_size:,}",
            f"Decoded size: {candidate.decoded_size:,}",
            f"EA-COMP decoded: {candidate.compressed}",
            f"SHA-256: {candidate.sha256}",
            f"Evidence score: {candidate.score}",
            f"CEA9F930 dictionary: {candidate.dictionary_detected}",
            f"Decoded Championship container: {candidate.championship_detected}",
            f"Championship container offset: {f'0x{candidate.championship_container_offset:08X}' if candidate.championship_detected else '(not found)'}",
            f"Decoded Championship events/race configs: {candidate.championship_event_count}/{candidate.championship_race_config_count}",
            f"Exact Championship title matches: {len(candidate.reference_matches)}",
            f"Root chunks: {', '.join(candidate.root_chunk_ids) if candidate.root_chunk_ids else '(not a simple root chunk stream)'}",
            "",
            "Reasons:",
        ]
        lines.extend(f"  - {reason}" for reason in candidate.reasons)
        lines.extend(["", "Structural clues (experimental):"])
        if candidate.structural_clues:
            lines.extend(f"  0x{item.offset:08X}: {item.description}" for item in candidate.structural_clues)
        else:
            lines.append("  (No conservative 30-slot numeric sequence found.)")
        lines.extend(["", "Exact Championship event-title matches:"])
        if candidate.reference_matches:
            for item in candidate.reference_matches:
                lines.append(f"  Event {item.event_number:02d} at 0x{item.offset:08X} [{item.encoding}]: {item.title}")
        else:
            lines.append("  (No exact reference event title found.)")

        lines.extend(["", "Campaign-related strings:"])
        if candidate.campaign_strings:
            for item in candidate.campaign_strings:
                lines.append(f"  0x{item.offset:08X} [{item.encoding}] {item.text}")
        else:
            lines.append("  (No literal campaign strings found. The file may use hashes/IDs.)")

        try:
            decoded, _ = load_candidate_data(Path(candidate.path))
            offsets = [item.offset for item in candidate.reference_matches[:6]] + [item.offset for item in candidate.campaign_strings[:6]] + [item.offset for item in candidate.structural_clues[:3]]
            lines.extend(["", "Raw decoded hex preview:", format_hex_preview(decoded, offsets)])
        except Exception as exc:
            lines.extend(["", f"Raw decoded hex preview unavailable: {exc}"])

        self.evidence_text.delete("1.0", "end")
        self.evidence_text.insert("1.0", "\n".join(lines))

    def export_report(self) -> None:
        if not self.scan_result:
            return
        folder = filedialog.askdirectory(title="Export Championship Event Explorer reports")
        if not folder:
            return
        paths = write_scan_report(self.scan_result, Path(folder))
        self.status_var.set(f"Exported {len(paths)} Championship research reports")
        messagebox.showinfo("Reports exported", "Created:\n" + "\n".join(str(path) for path in paths))
