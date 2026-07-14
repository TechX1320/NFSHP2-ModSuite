from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from championship_explorer import (
    analyze_candidate,
    detect_structural_clues,
    format_hex_preview,
    parse_speech_event_dictionary,
    scan_championship_sources,
    write_scan_report,
)


def _event_record(name: str, first_field: int, argument_refs: tuple[int, ...] = ()) -> bytes:
    raw_name = name.encode("ascii")[:0x3F] + b"\0"
    raw_name = raw_name.ljust(0x40, b"\0")
    fields = [first_field, len(argument_refs), *argument_refs]
    fields.extend([0] * (14 - len(fields)))
    return raw_name + struct.pack("<14I", *fields)


def _synthetic_dictionary() -> bytes:
    events = _event_record("EventTreeCH", 1, (1, 2)) + _event_record("unlockTrack", 2, (2,))
    type_section = (
        b"eventType\0"
        b"SPCH1Type_eventType_event1\0"
        b"SPCH1Type_eventType_event2\0"
        b"unlockTrackType\0"
        b"SPCH1Type_unlockTrackType_national_forest\0"
    )
    type_offset = 0x1C + len(events)
    final_offset = type_offset + len(type_section)
    header = struct.pack("<7I", 1000, 2, 2, 0, 0x1C, type_offset, final_offset)
    return header + events + type_section


def test_parse_speech_event_dictionary_and_schema_offsets():
    parsed = parse_speech_event_dictionary(_synthetic_dictionary())
    assert parsed.version == 1000
    assert [event.name for event in parsed.events] == ["EventTreeCH", "unlockTrack"]
    assert parsed.events[0].offset == 0x1C
    assert parsed.events[0].event_id == 1
    assert parsed.events[0].argument_count == 2
    assert parsed.events[0].argument_type_refs == [1, 2]
    assert parsed.events[0].argument_type_names == ["eventType", "unlockTrackType"]
    by_name = {group.name: group for group in parsed.groups}
    assert len(by_name["eventType"].values) == 2
    assert by_name["unlockTrackType"].values == ["SPCH1Type_unlockTrackType_national_forest"]


def test_scan_finds_dictionary_frontend_evidence_and_exports_all_reports(tmp_path):
    root = tmp_path / "zzdata_extracted"
    (root / "__Unknown").mkdir(parents=True)
    (root / "FRONTEND").mkdir(parents=True)
    (root / "__Unknown" / "CEA9F930").write_bytes(_synthetic_dictionary())
    (root / "FRONTEND" / "FRONTB.BUN").write_bytes(
        b"prefix\0Championship\0National Forest Challenge\0Reward\0Unlock Events 2 and 3\0"
    )

    result = scan_championship_sources(root)

    assert result.dictionary is not None
    assert result.dictionary_source.endswith("CEA9F930")
    assert result.candidates[0].score >= result.candidates[-1].score
    frontend = next(item for item in result.candidates if item.relative_path.endswith("FRONTB.BUN"))
    assert any("National Forest Challenge" in hit.text for hit in frontend.campaign_strings)
    assert len(result.event_slots) == 30
    assert result.event_slots[0].title_reference == "National Forest Challenge"
    assert "not binary-mapped" in result.event_slots[0].confidence

    output = tmp_path / "report"
    paths = write_scan_report(result, output)
    assert len(paths) == 7
    assert all(path.exists() for path in paths)
    assert (output / "Championship_Event_Slots.csv").read_text(encoding="utf-8").count("\n") >= 31
    assert (output / "Championship_Reference_Title_Matches.csv").exists()
    assert (output / "Championship_Decoded_Events.csv").exists()
    assert (output / "Championship_Race_Configurations.csv").exists()


def test_structural_clues_and_hex_preview():
    data = b"prefix" + b"".join(struct.pack("<I", value) for value in range(1, 31)) + b"suffix"
    clues = detect_structural_clues(data)
    assert any("u32 sequence 1..30" in clue.description for clue in clues)
    preview = format_hex_preview(data, [6])
    assert "00000000" in preview
    assert "prefix" in preview


def test_unknown_files_over_4mb_are_scanned_but_avi_is_skipped(tmp_path):
    root = tmp_path / "zzdata_extracted"
    unknown = root / "__Unknown"
    unknown.mkdir(parents=True)
    large_binary = unknown / "AABBCCDD"
    large_binary.write_bytes(b"Championship\0" + b"\0" * (5 * 1024 * 1024))
    avi = unknown / "11223344"
    avi.write_bytes(b"RIFF" + struct.pack("<I", 1024) + b"AVI " + b"\0" * 1024)

    result = scan_championship_sources(root)

    assert any(candidate.relative_path.endswith("AABBCCDD") for candidate in result.candidates)
    assert not any(candidate.relative_path.endswith("11223344") for candidate in result.candidates)


def _fixture_root() -> Path:
    value = os.environ.get("NFSHP2_UNKNOWN_FIXTURE_ROOT", "")
    return Path(value) if value else Path("/__missing_nfs_fixture__")


def test_real_cea_dictionary_has_event_slots_when_fixture_available():
    path = _fixture_root() / "CEA9F930"
    if not path.exists():
        pytest.skip("Set NFSHP2_UNKNOWN_FIXTURE_ROOT to the extracted uploaded __Unknown fixture")
    parsed = parse_speech_event_dictionary(path.read_bytes())
    assert parsed.declared_event_count == 201
    assert parsed.declared_type_count == 69
    assert len(parsed.groups) == 69
    event_tree = next(event for event in parsed.events if event.name == "EventTreeCH")
    assert event_tree.offset == 0x45F4
    assert event_tree.event_id == 158
    assert event_tree.argument_type_names == ["hpEvTreeTypeA", "chEvTreeTypeA", "chEvTreeTypeB", "chEvTreeTypeC"]
    event_type = next(group for group in parsed.groups if group.name == "eventType")
    assert len(event_type.values) == 30


def test_actual_uploaded_unknown_set_and_slus_scan_when_fixtures_available(tmp_path):
    fixture_root = _fixture_root()
    slus_value = os.environ.get("NFSHP2_SLUS_FIXTURE", "")
    slus = Path(slus_value) if slus_value else Path("/__missing_slus_fixture__")
    if not (fixture_root / "CEA9F930").exists() or not slus.exists():
        pytest.skip("Set NFSHP2_UNKNOWN_FIXTURE_ROOT and NFSHP2_SLUS_FIXTURE")

    scan_root = tmp_path / "zzdata_extracted"
    unknown = scan_root / "__Unknown"
    unknown.mkdir(parents=True)
    for source in fixture_root.iterdir():
        if source.is_file():
            (unknown / source.name).write_bytes(source.read_bytes())
    result = scan_championship_sources(scan_root, extra_paths=[slus])
    assert result.dictionary is not None
    assert result.inspected_file_count >= 80
    assert any(candidate.dictionary_detected for candidate in result.candidates)
    assert any("SLUS" in candidate.relative_path.upper() for candidate in result.candidates)
    assert not any("National Forest Challenge" in hit.text for candidate in result.candidates for hit in candidate.campaign_strings)
