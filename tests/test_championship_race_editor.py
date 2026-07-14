from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from championship_race_editor import (
    CHAMPIONSHIP_CONTAINER_ID,
    COMPLETION_RULE_CHUNK_ID,
    CONTAINER_NAME_CHUNK_ID,
    EVENT_DESCRIPTION_ID_OFFSET,
    EVENT_NUMBER_OFFSET,
    EVENT_OPPONENT_COUNT_OFFSET,
    EVENT_OPPONENT_INDEX_OFFSET,
    EVENT_RACE_COUNT_OFFSET,
    EVENT_RACE_INDEX_OFFSET,
    EVENT_RECORD_CHUNK_ID,
    EVENT_RECORD_SIZE,
    EVENT_TITLE_ID_OFFSET,
    EVENT_TYPE_OFFSET,
    EVENT_CLASS_OFFSET,
    EVENT_ELIGIBILITY_COUNT_OFFSET,
    EVENT_ELIGIBILITY_INDEX_OFFSET,
    ELIGIBILITY_CHUNK_ID,
    OPPONENT_CHUNK_ID,
    RACE_CONFIG_CHUNK_ID,
    REWARD_RULE_CHUNK_ID,
    FrontbPair,
    apply_event1_track_patch,
    parse_championship_bytes,
    parse_championship_file,
    parse_globalb_track_catalog,
    restore_event1_track_patch,
)
from ea_comp_lzc import decompress_lzc_bytes


def _chunk(chunk_id: int, payload: bytes) -> bytes:
    return struct.pack("<II", chunk_id, len(payload)) + payload


def _synthetic_championship() -> bytes:
    event = bytearray(EVENT_RECORD_SIZE)
    event[0x08:0x08 + len(b"Class 5 Parkland Race\0")] = b"Class 5 Parkland Race\0"
    event[EVENT_NUMBER_OFFSET] = 1
    event[EVENT_TYPE_OFFSET] = 0
    event[EVENT_CLASS_OFFSET] = 5
    event[EVENT_RACE_COUNT_OFFSET] = 1
    event[EVENT_OPPONENT_COUNT_OFFSET] = 4
    struct.pack_into("<H", event, EVENT_RACE_INDEX_OFFSET, 0)
    struct.pack_into("<4H", event, EVENT_OPPONENT_INDEX_OFFSET, 0, 1, 2, 3)
    struct.pack_into("<I", event, EVENT_TITLE_ID_OFFSET, 0x12345678)
    struct.pack_into("<I", event, EVENT_DESCRIPTION_ID_OFFSET, 0x87654321)

    payload = b"".join(
        (
            _chunk(CONTAINER_NAME_CHUNK_ID, b"Championship\0"),
            _chunk(RACE_CONFIG_CHUNK_ID, bytes.fromhex("0C F0 00 64")),
            _chunk(COMPLETION_RULE_CHUNK_ID, struct.pack("<HHI", 1, 1, 2)),
            _chunk(REWARD_RULE_CHUNK_ID, struct.pack("<II", 0, 0)),
            _chunk(EVENT_RECORD_CHUNK_ID, bytes(event)),
            _chunk(OPPONENT_CHUNK_ID, bytes.fromhex("01 00 02 00 02 00 02 00 03 00 02 00 04 00 02 00")),
        )
    )
    return b"prefix-data" + struct.pack("<II", CHAMPIONSHIP_CONTAINER_ID, len(payload)) + payload + b"suffix-data"


def _synthetic_championship_with_eligibility() -> bytes:
    events = []
    specs = (
        (1, b"Shared Eligibility Event", 3, 0),
        (2, b"Shared Child Event", 1, 1),
        (3, b"Exclusive Eligibility Event", 1, 3),
    )
    for number, name, count, start in specs:
        event = bytearray(EVENT_RECORD_SIZE)
        event[0x08:0x08 + len(name) + 1] = name + b"\0"
        event[EVENT_NUMBER_OFFSET] = number
        event[EVENT_TYPE_OFFSET] = 0
        event[EVENT_CLASS_OFFSET] = 5
        event[EVENT_ELIGIBILITY_COUNT_OFFSET] = count
        event[EVENT_RACE_COUNT_OFFSET] = 1
        struct.pack_into("<H", event, EVENT_ELIGIBILITY_INDEX_OFFSET, start)
        struct.pack_into("<H", event, EVENT_RACE_INDEX_OFFSET, number - 1)
        events.append(bytes(event))
    eligibility = b"".join(struct.pack("<HH", 0xFFFF, car) for car in (41, 37, 35, 43))
    completion = b"".join(struct.pack("<HHI", 1, number, 1) for number in (1, 2, 3))
    races = bytes.fromhex("0C F0 00 64 0D F0 00 64 0E F0 00 64")
    payload = b"".join((
        _chunk(CONTAINER_NAME_CHUNK_ID, b"Championship\0"),
        _chunk(ELIGIBILITY_CHUNK_ID, eligibility),
        _chunk(RACE_CONFIG_CHUNK_ID, races),
        _chunk(COMPLETION_RULE_CHUNK_ID, completion),
        _chunk(REWARD_RULE_CHUNK_ID, b""),
        _chunk(EVENT_RECORD_CHUNK_ID, b"".join(events)),
        _chunk(OPPONENT_CHUNK_ID, b""),
    ))
    return b"prefix" + struct.pack("<II", CHAMPIONSHIP_CONTAINER_ID, len(payload)) + payload + b"suffix"


def test_decodes_championship_event1_track_and_completion_rule() -> None:
    parsed = parse_championship_bytes(_synthetic_championship(), source_path="synthetic FRONTB.BUN")
    event = parsed.event(1)
    race = parsed.race_configuration(event.race_config_indices[0])

    assert event.internal_name == "Class 5 Parkland Race"
    assert event.event_type_name == "Single Race"
    assert event.class_tier == 5
    assert event.opponent_indices == (0, 1, 2, 3)
    assert event.completion_rule is not None
    assert event.completion_rule.description == "Finish 2nd or better"
    assert race.track_code == 0x0C
    assert parsed.track_name(race.track_code) == "National Forest"
    assert race.raw_hex == "0C F0 00 64"


def test_event1_track_patch_changes_one_byte_and_restores(tmp_path: Path) -> None:
    source = tmp_path / "FRONTB.BUN"
    original = _synthetic_championship()
    source.write_bytes(original)
    pair = FrontbPair(source, None)

    result = apply_event1_track_patch(pair, new_track_code=0x3D)
    patched = source.read_bytes()

    assert len(patched) == len(original)
    assert sum(a != b for a, b in zip(original, patched)) == 1
    assert patched[result.decoded_offset] == 0x3D
    assert Path(result.backup_paths[0]).read_bytes() == original
    assert Path(result.manifest_path).is_file()
    assert parse_championship_file(source).race_configuration(0).track_code == 0x3D

    restored = restore_event1_track_patch(pair)
    assert restored == (source,)
    assert source.read_bytes() == original


def _fixture(name: str) -> Path:
    value = os.environ.get(name, "")
    return Path(value) if value else Path("/__missing_nfs_fixture__")


def test_real_clean_frontb_structure_when_fixture_available() -> None:
    frontb = _fixture("NFSHP2_FRONTB_BUN_FIXTURE")
    globalb = _fixture("NFSHP2_GLOBALB_BUN_FIXTURE")
    if not frontb.is_file() or not globalb.is_file():
        pytest.skip("Set NFSHP2_FRONTB_BUN_FIXTURE and NFSHP2_GLOBALB_BUN_FIXTURE")

    parsed = parse_championship_file(frontb, globalb_path=globalb)
    event1 = parsed.event(1)
    race = parsed.race_configuration(event1.race_config_indices[0])

    assert parsed.container_offset == 0x00D97100
    assert len(parsed.events) == 32
    assert len(parsed.race_configurations) == 68
    assert len(parsed.completion_rules) == 33
    assert len(parsed.progression_links) == 25
    assert len(parsed.reward_rules) == 21
    assert len(parsed.opponents) == 132
    assert event1.record_offset == 0x00D9749C
    assert event1.internal_name == "Class 5 Parkland Race"
    assert event1.completion_rule and event1.completion_rule.description == "Finish 2nd or better"
    assert race.decoded_offset == 0x00D971C4
    assert race.track_code == 0x0C
    assert parsed.track_name(race.track_code) == "National Forest"


def test_real_frontb_lzc_matches_bun_when_fixtures_available() -> None:
    bun = _fixture("NFSHP2_FRONTB_BUN_FIXTURE")
    lzc = _fixture("NFSHP2_FRONTB_LZC_FIXTURE")
    if not bun.is_file() or not lzc.is_file():
        pytest.skip("Set NFSHP2_FRONTB_BUN_FIXTURE and NFSHP2_FRONTB_LZC_FIXTURE")
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()


def test_real_globalb_track_catalog_when_fixture_available() -> None:
    globalb = _fixture("NFSHP2_GLOBALB_BUN_FIXTURE")
    if not globalb.is_file():
        pytest.skip("Set NFSHP2_GLOBALB_BUN_FIXTURE")
    catalog = parse_globalb_track_catalog(globalb)
    assert catalog[0x0C].name == "National Forest"
    assert catalog[0x3D].name == "Island Outskirts"
    assert catalog[0x42].name == "Tropical Sunset"


def test_structured_event_edit_uses_lzc_as_authority_and_syncs_bun(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipEventEditRequest,
        apply_championship_event_edit,
        decoded_sha256_for_pair,
        restore_championship_event_editor_backups,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    request = ChampionshipEventEditRequest(
        event_number=1,
        expected_decoded_sha256=decoded_sha256_for_pair(pair),
        internal_name="Custom Forest Race",
        event_type_code=1,
        class_tier=4,
        track_codes=(0x3D,),
        completion_condition_type=2,
        completion_value=95_250,
    )
    result = apply_championship_event_edit(pair, request)

    assert len(result.changes) == 6
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    parsed = parse_championship_file(lzc)
    event = parsed.event(1)
    race = parsed.race_configuration(event.race_config_indices[0])
    assert event.internal_name == "Custom Forest Race"
    assert event.event_type_code == 1
    assert event.class_tier == 4
    assert race.track_code == 0x3D
    assert event.completion_rule and event.completion_rule.condition_type == 2
    assert event.completion_rule.value == 95_250
    assert Path(result.manifest_path).is_file()

    restored = restore_championship_event_editor_backups(pair)
    assert restored == (lzc, bun)
    assert bun.read_bytes() == original
    assert decompress_lzc_bytes(lzc.read_bytes()) == original


def test_structured_event_edit_rejects_stale_snapshot(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)
    request = ChampionshipEventEditRequest(
        event_number=1,
        expected_decoded_sha256="0" * 64,
        event_type_code=1,
    )
    with pytest.raises(ValueError, match="changed after this event was loaded"):
        apply_championship_event_edit(pair, request)


def test_internal_label_encoder_preserves_opaque_tail_bytes() -> None:
    from championship_race_editor import EVENT_INTERNAL_NAME_SIZE, _encode_internal_name

    original = bytearray(b"Class 5 Parkland Race\0")
    original.extend(bytes.fromhex("7C 00 78 01 7C 00 00 00 00 00"))
    original = bytes(original[:EVENT_INTERNAL_NAME_SIZE])
    assert len(original) == EVENT_INTERNAL_NAME_SIZE

    assert _encode_internal_name("Class 5 Parkland Race", original) == original
    changed = _encode_internal_name("Custom Race", original)
    assert changed.startswith(b"Custom Race\0")
    assert changed[len(b"Custom Race\0") :] == original[len(b"Custom Race\0") :]


def test_structured_event_edit_creates_standard_fast_iso_baselines(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipEventEditRequest,
        apply_championship_event_edit,
    )
    from ea_comp_lzc import build_lzc_bytes
    from main import find_direct_patch_candidates

    original = _synthetic_championship()
    root = tmp_path / "zzdata_extracted" / "ZZDATA" / "FRONTEND"
    root.mkdir(parents=True)
    bun = root / "FRONTB.BUN"
    lzc = root / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    apply_championship_event_edit(
        pair,
        ChampionshipEventEditRequest(event_number=1, track_codes=(0x0D,)),
    )

    assert bun.with_suffix(".BUN.bak").read_bytes() == original
    assert decompress_lzc_bytes(lzc.with_suffix(".LZC.bak").read_bytes()) == original
    candidates = find_direct_patch_candidates(tmp_path / "zzdata_extracted")
    assert {item.current_path.name for item in candidates} == {"FRONTB.BUN", "FRONTB.LZC"}


def test_legacy_championship_backups_remain_fast_iso_eligible(tmp_path: Path) -> None:
    from main import find_direct_patch_candidates

    root = tmp_path / "zzdata_extracted" / "ZZDATA" / "FRONTEND"
    root.mkdir(parents=True)
    current = root / "FRONTB.BUN"
    current.write_bytes(b"MODIFIED")
    Path(str(current) + ".championship_editor.bak").write_bytes(b"ORIGINAL")

    candidates = find_direct_patch_candidates(tmp_path / "zzdata_extracted")
    assert len(candidates) == 1
    assert candidates[0].current_path == current
    assert candidates[0].backup_path.name.endswith(".championship_editor.bak")


def test_real_championship_eligibility_and_rewards_when_available() -> None:
    import os
    frontb = os.environ.get("NFSHP2_FRONTB_LZC_FIXTURE")
    globalb = os.environ.get("NFSHP2_GLOBALB_BUN_FIXTURE")
    if not frontb or not globalb or not Path(frontb).is_file() or not Path(globalb).is_file():
        import pytest
        pytest.skip("Real FRONTB/GLOBALB fixtures not supplied")
    parsed = parse_championship_file(Path(frontb), globalb_path=Path(globalb))
    event1 = parsed.event(1)
    assert [parsed.eligibility_entries[i].car_index for i in event1.eligibility_indices] == [41, 37, 35, 43, 13]
    reward1 = parsed.reward_rules[event1.reward_indices[0]]
    assert (reward1.reward_type, reward1.object_id, reward1.variant, reward1.condition_value) == (1, 0x0C, 0, 1)
    event2 = parsed.event(2)
    reward2 = parsed.reward_rules[event2.reward_indices[0]]
    assert (reward2.reward_type, reward2.object_id, reward2.variant, reward2.condition_value) == (0, 43, 1, 740000)


def test_eligibility_safe_redirect_changes_only_event_reference(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit, decoded_sha256_for_pair
    from ea_comp_lzc import build_lzc_bytes
    original = _synthetic_championship_with_eligibility()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)
    result = apply_championship_event_edit(pair, ChampionshipEventEditRequest(
        event_number=1, expected_decoded_sha256=decoded_sha256_for_pair(pair),
        eligibility_start_index=3, eligibility_count=1,
    ))
    assert len(result.changes) == 2
    parsed = parse_championship_file(lzc)
    assert parsed.event(1).eligibility_indices == (3,)
    assert parsed.event(2).eligibility_indices == (1,)
    assert [entry.car_index for entry in parsed.eligibility_entries] == [41, 37, 35, 43]
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()


def test_eligibility_shared_replacement_is_blocked_without_acknowledgement(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes
    original = _synthetic_championship_with_eligibility()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    with pytest.raises(ValueError, match="shared with Championship Event"):
        apply_championship_event_edit(FrontbPair(bun, lzc), ChampionshipEventEditRequest(
            event_number=1, eligibility_car_indices=(43, 43, 43),
        ))


def test_eligibility_exclusive_same_count_replacement(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes
    original = _synthetic_championship_with_eligibility()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    result = apply_championship_event_edit(FrontbPair(bun, lzc), ChampionshipEventEditRequest(
        event_number=3, eligibility_car_indices=(41,),
    ))
    assert len(result.changes) == 1
    parsed = parse_championship_file(lzc)
    assert parsed.eligibility_entries[3].car_index == 41
    assert [parsed.eligibility_entries[i].car_index for i in parsed.event(1).eligibility_indices] == [41, 37, 35]


def test_eligibility_range_analysis_helpers() -> None:
    from championship_race_editor import eligibility_entry_consumers, eligibility_range_catalog, eligibility_shared_events
    parsed = parse_championship_bytes(_synthetic_championship_with_eligibility())
    assert eligibility_entry_consumers(parsed)[1] == (1, 2)
    assert eligibility_shared_events(parsed, 1) == (2,)
    assert eligibility_shared_events(parsed, 3) == ()
    assert (0, 3, (1,)) in eligibility_range_catalog(parsed)
    assert (1, 1, (2,)) in eligibility_range_catalog(parsed)


def test_hardcore_preset_stages_only_required_changes() -> None:
    from championship_race_editor import build_hardcore_completion_edits

    parsed = parse_championship_bytes(_synthetic_championship(), source_path="synthetic FRONTB.BUN")
    edits = build_hardcore_completion_edits(parsed, time_reduction_ms=10_000)

    assert len(edits) == 1
    assert edits[0].event_number == 1
    assert edits[0].condition_type == 1
    assert edits[0].value == 1


def test_completion_batch_saves_once_and_syncs_pair(tmp_path: Path, monkeypatch) -> None:
    import championship_race_editor as editor
    from championship_race_editor import (
        ChampionshipCompletionBatchEdit,
        apply_championship_completion_batch,
        decoded_sha256_for_pair,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    original_builder = editor.build_lzc_bytes
    calls = []

    def counted_builder(*args, **kwargs):
        calls.append(1)
        return original_builder(*args, **kwargs)

    monkeypatch.setattr(editor, "build_lzc_bytes", counted_builder)
    result = apply_championship_completion_batch(
        pair,
        (ChampionshipCompletionBatchEdit(1, 1, 1),),
        expected_decoded_sha256=decoded_sha256_for_pair(pair),
        note="test batch",
    )

    assert len(calls) == 1
    assert result.event_numbers == (1,)
    assert len(result.changes) == 1
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    parsed = parse_championship_file(lzc)
    assert parsed.event(1).completion_rule.value == 1
    assert Path(result.manifest_path).is_file()


def test_completion_batch_rejects_duplicate_event_requests(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipCompletionBatchEdit, apply_championship_completion_batch
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    with pytest.raises(ValueError, match="only once"):
        apply_championship_completion_batch(
            pair,
            (
                ChampionshipCompletionBatchEdit(1, 1, 1),
                ChampionshipCompletionBatchEdit(1, 1, 2),
            ),
        )


def test_real_hardcore_preset_when_fixture_available() -> None:
    from championship_race_editor import build_hardcore_completion_edits

    frontb = _fixture("NFSHP2_FRONTB_BUN_FIXTURE")
    globalb = _fixture("NFSHP2_GLOBALB_BUN_FIXTURE")
    if not frontb.is_file() or not globalb.is_file():
        pytest.skip("Set NFSHP2_FRONTB_BUN_FIXTURE and NFSHP2_GLOBALB_BUN_FIXTURE")

    parsed = parse_championship_file(frontb, globalb_path=globalb)
    edits = build_hardcore_completion_edits(parsed, time_reduction_ms=10_000, max_event_number=30)
    by_event = {item.event_number: item for item in edits}

    assert len(edits) == 12
    assert by_event[1].condition_type == 1 and by_event[1].value == 1
    assert by_event[2].condition_type == 2 and by_event[2].value == 730_000
    assert by_event[8].condition_type == 2 and by_event[8].value == 830_000
    assert by_event[11].condition_type == 2 and by_event[11].value == 750_000
    assert by_event[24].condition_type == 2 and by_event[24].value == 830_000
    assert 31 not in by_event and 32 not in by_event


def test_hardcore_preset_is_idempotent_against_clean_baseline(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipCompletionBatchEdit,
        apply_championship_completion_batch,
        build_hardcore_completion_edits,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    baseline = parse_championship_file(lzc)
    apply_championship_completion_batch(
        pair,
        (ChampionshipCompletionBatchEdit(1, 1, 1),),
    )
    current = parse_championship_file(lzc)

    assert build_hardcore_completion_edits(
        current,
        time_reduction_ms=10_000,
        baseline_data=baseline,
    ) == ()


def _synthetic_championship_with_shared_opponents() -> bytes:
    events = []
    specs = (
        (1, b"Exclusive Opponent Event", (0, 1)),
        (2, b"Shared Opponent Event", (1, 2)),
    )
    for number, name, opponent_indices in specs:
        event = bytearray(EVENT_RECORD_SIZE)
        event[0x08:0x08 + len(name) + 1] = name + b"\0"
        event[EVENT_NUMBER_OFFSET] = number
        event[EVENT_TYPE_OFFSET] = 0
        event[EVENT_CLASS_OFFSET] = 5
        event[EVENT_RACE_COUNT_OFFSET] = 1
        event[EVENT_OPPONENT_COUNT_OFFSET] = len(opponent_indices)
        struct.pack_into("<H", event, EVENT_RACE_INDEX_OFFSET, number - 1)
        struct.pack_into(f"<{len(opponent_indices)}H", event, EVENT_OPPONENT_INDEX_OFFSET, *opponent_indices)
        events.append(bytes(event))
    opponents = bytes.fromhex(
        "29 FF 00 00"  # ELISE, auto skin, difficulty 0
        "25 01 02 00"  # OPEL, skin 1, difficulty 2
        "23 02 03 00"  # VAUXHALL, skin 2, difficulty 3
        "2B 03 04 00"  # CL55AMG, skin 3, difficulty 4
    )
    payload = b"".join((
        _chunk(CONTAINER_NAME_CHUNK_ID, b"Championship\0"),
        _chunk(ELIGIBILITY_CHUNK_ID, b""),
        _chunk(RACE_CONFIG_CHUNK_ID, bytes.fromhex("0C F0 00 64 0D F0 00 64")),
        _chunk(COMPLETION_RULE_CHUNK_ID, struct.pack("<HHI", 1, 1, 1) + struct.pack("<HHI", 1, 2, 1)),
        _chunk(REWARD_RULE_CHUNK_ID, b""),
        _chunk(EVENT_RECORD_CHUNK_ID, b"".join(events)),
        _chunk(OPPONENT_CHUNK_ID, opponents),
    ))
    return b"prefix" + struct.pack("<II", CHAMPIONSHIP_CONTAINER_ID, len(payload)) + payload + b"suffix"


def test_opponent_safe_redirect_changes_only_event_indices(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_shared_opponents()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    result = apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(event_number=1, opponent_entry_indices=(2, 3)),
    )
    assert len(result.changes) == 2
    parsed = parse_championship_file(lzc)
    assert parsed.event(1).opponent_indices == (2, 3)
    assert parsed.event(2).opponent_indices == (1, 2)
    assert [(item.car_id, item.skin_id, item.difficulty) for item in parsed.opponents] == [
        (41, 255, 0), (37, 1, 2), (35, 2, 3), (43, 3, 4)
    ]
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()


def test_opponent_shared_replacement_is_blocked_without_acknowledgement(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_shared_opponents()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    with pytest.raises(ValueError, match="opponent table entries are shared"):
        apply_championship_event_edit(
            FrontbPair(bun, lzc),
            ChampionshipEventEditRequest(
                event_number=1,
                opponent_car_indices=(43, 43),
                opponent_skin_ids=(1, 2),
                opponent_difficulties=(4, 5),
            ),
        )


def test_opponent_exclusive_replacement_changes_fixed_record(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_shared_opponents()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    # Event 2 uses entries 1 and 2; entry 2 is shared with no other event after redirecting slot 1.
    apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(event_number=1, opponent_entry_indices=(0, 3)),
    )
    # Reloaded event 1 now uses exclusive entries 0 and 3.
    result = apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(
            event_number=1,
            opponent_car_indices=(43, 35),
            opponent_skin_ids=(8, 7),
            opponent_difficulties=(9, 8),
        ),
    )
    assert len(result.changes) == 2
    parsed = parse_championship_file(lzc)
    assert (parsed.opponents[0].car_id, parsed.opponents[0].skin_id, parsed.opponents[0].difficulty) == (43, 8, 9)
    assert (parsed.opponents[3].car_id, parsed.opponents[3].skin_id, parsed.opponents[3].difficulty) == (35, 7, 8)
    assert parsed.opponents[0].reserved == 0 and parsed.opponents[3].reserved == 0


def test_opponent_reference_analysis_helpers() -> None:
    from championship_race_editor import opponent_entry_consumers, opponent_shared_events
    parsed = parse_championship_bytes(_synthetic_championship_with_shared_opponents())
    assert opponent_entry_consumers(parsed)[1] == ((1, 2), (2, 1))
    assert opponent_shared_events(parsed, 1) == (2,)


def test_real_opponent_structure_when_fixture_available() -> None:
    frontb = _fixture("NFSHP2_FRONTB_LZC_FIXTURE")
    globalb = _fixture("NFSHP2_GLOBALB_BUN_FIXTURE")
    if not frontb.is_file() or not globalb.is_file():
        pytest.skip("Set NFSHP2_FRONTB_LZC_FIXTURE and NFSHP2_GLOBALB_BUN_FIXTURE")
    parsed = parse_championship_file(frontb, globalb_path=globalb)
    event1 = parsed.event(1)
    assert event1.opponent_indices == (0, 1, 2, 3)
    assert [(parsed.opponents[i].car_id, parsed.opponents[i].skin_id, parsed.opponents[i].difficulty) for i in event1.opponent_indices] == [
        (41, 255, 0), (37, 255, 1), (35, 255, 2), (43, 255, 3)
    ]
    assert all(parsed.opponents[i].reserved == 0 for i in event1.opponent_indices)


def _synthetic_championship_with_phase3_padding() -> bytes:
    events = []
    specs = (
        (1, b"Phase3 Event", 3, 0, (0, 1)),
        (2, b"Shared Event", 1, 1, (1, 2)),
        (3, b"Exclusive Event", 1, 3, (3,)),
    )
    for number, name, eligibility_count, eligibility_start, opponent_indices in specs:
        event = bytearray(EVENT_RECORD_SIZE)
        event[0x08:0x08 + len(name) + 1] = name + b"\0"
        event[EVENT_NUMBER_OFFSET] = number
        event[EVENT_TYPE_OFFSET] = 0
        event[EVENT_CLASS_OFFSET] = 5
        event[EVENT_ELIGIBILITY_COUNT_OFFSET] = eligibility_count
        event[EVENT_RACE_COUNT_OFFSET] = 1
        event[EVENT_OPPONENT_COUNT_OFFSET] = len(opponent_indices)
        struct.pack_into("<H", event, EVENT_ELIGIBILITY_INDEX_OFFSET, eligibility_start)
        struct.pack_into("<H", event, EVENT_RACE_INDEX_OFFSET, number - 1)
        if opponent_indices:
            struct.pack_into(f"<{len(opponent_indices)}H", event, EVENT_OPPONENT_INDEX_OFFSET, *opponent_indices)
        events.append(bytes(event))
    eligibility = b"".join(struct.pack("<HH", 0xFFFF, car) for car in (41, 37, 35, 43))
    opponents = bytes.fromhex(
        "29 FF 00 00"
        "25 01 02 00"
        "23 02 03 00"
        "2B 03 04 00"
    )
    payload = b"".join((
        _chunk(CONTAINER_NAME_CHUNK_ID, b"Championship\0".ljust(0x40, b"\0")),
        _chunk(ELIGIBILITY_CHUNK_ID, eligibility),
        _chunk(RACE_CONFIG_CHUNK_ID, bytes.fromhex("0C F0 00 64 0D F0 00 64 0E F0 00 64")),
        _chunk(COMPLETION_RULE_CHUNK_ID, b"".join(struct.pack("<HHI", 1, number, 1) for number in (1, 2, 3))),
        _chunk(REWARD_RULE_CHUNK_ID, b""),
        _chunk(EVENT_RECORD_CHUNK_ID, b"".join(events)),
        _chunk(OPPONENT_CHUNK_ID, opponents),
    ))
    return b"prefix" + struct.pack("<II", CHAMPIONSHIP_CONTAINER_ID, len(payload)) + payload + b"suffix"


def test_phase3_variable_eligibility_expands_inside_fixed_container(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipEventEditRequest,
        apply_championship_event_edit,
        championship_table_expansion_capacity,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_phase3_padding()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 512)
    result = apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(
            event_number=1,
            eligibility_custom_car_indices=(41, 37, 35, 43, 13),
            allow_experimental_table_reflow=True,
        ),
    )
    parsed = parse_championship_file(lzc)
    event = parsed.event(1)
    assert len(result.changes) == 1
    assert event.eligibility_indices == (4, 5, 6, 7, 8)
    assert [parsed.eligibility_entries[i].car_index for i in event.eligibility_indices] == [41, 37, 35, 43, 13]
    assert len(parsed.eligibility_entries) == 9
    assert parsed.chunks[CONTAINER_NAME_CHUNK_ID].size == 0x2C
    assert championship_table_expansion_capacity(decompress_lzc_bytes(lzc.read_bytes())) == 7
    assert len(bun.read_bytes()) == len(original)
    assert bun.read_bytes() == decompress_lzc_bytes(lzc.read_bytes())


def test_phase3_variable_eligibility_requires_reflow_acknowledgement(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_phase3_padding()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 512)
    with pytest.raises(ValueError, match="Enable the experimental fixed-size table reflow"):
        apply_championship_event_edit(
            FrontbPair(bun, lzc),
            ChampionshipEventEditRequest(
                event_number=1,
                eligibility_custom_car_indices=(41, 37, 35, 43, 13),
            ),
        )


def test_phase3_variable_opponents_add_and_remove_slots(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_phase3_padding()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 512)
    specs = ((41, 8, 9), (37, 7, 8), (35, 6, 7), (43, 5, 6))
    apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(
            event_number=1,
            opponent_custom_car_indices=tuple(item[0] for item in specs),
            opponent_custom_skin_ids=tuple(item[1] for item in specs),
            opponent_custom_difficulties=tuple(item[2] for item in specs),
            allow_experimental_table_reflow=True,
        ),
    )
    parsed = parse_championship_file(lzc)
    event = parsed.event(1)
    assert event.opponent_count == 4
    assert len(parsed.opponents) == 7  # one exclusive slot reused, three appended
    assert [
        (parsed.opponents[i].car_id, parsed.opponents[i].skin_id, parsed.opponents[i].difficulty)
        for i in event.opponent_indices
    ] == list(specs)
    assert parsed.chunks[CONTAINER_NAME_CHUNK_ID].size == 0x34

    apply_championship_event_edit(
        FrontbPair(bun, lzc),
        ChampionshipEventEditRequest(
            event_number=1,
            opponent_custom_car_indices=(),
            opponent_custom_skin_ids=(),
            opponent_custom_difficulties=(),
        ),
    )
    parsed = parse_championship_file(lzc)
    assert parsed.event(1).opponent_indices == ()
    assert parsed.event(1).opponent_count == 0
    assert bun.read_bytes() == decompress_lzc_bytes(lzc.read_bytes())


def test_phase3_opponent_record_capacity_is_ten(tmp_path: Path) -> None:
    from championship_race_editor import ChampionshipEventEditRequest, apply_championship_event_edit
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship_with_phase3_padding()
    bun = tmp_path / "FRONTB.BUN"; lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original); lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 512)
    with pytest.raises(ValueError, match="at most 10 opponent slots"):
        apply_championship_event_edit(
            FrontbPair(bun, lzc),
            ChampionshipEventEditRequest(
                event_number=1,
                opponent_custom_car_indices=(41,) * 11,
                opponent_custom_skin_ids=(1,) * 11,
                opponent_custom_difficulties=(5,) * 11,
                allow_experimental_table_reflow=True,
            ),
        )


def test_lap_counter_decodes_clean_known_examples_and_preserves_other_bits() -> None:
    from championship_race_editor import decode_race_lap_count, encode_race_lap_count

    assert decode_race_lap_count(0x70, 0x00) == 1
    assert decode_race_lap_count(0xB0, 0x00) == 2
    assert decode_race_lap_count(0xF2, 0x00) == 3
    assert decode_race_lap_count(0x30, 0x01) == 4
    assert decode_race_lap_count(0x70, 0x01) == 5
    assert decode_race_lap_count(0xB2, 0x01) == 6
    assert decode_race_lap_count(0xB0, 0x02) == 10

    flags, parameter = encode_race_lap_count(0xB2, 0xA0, 10)
    assert flags == 0xB2  # lower six setup bits preserved
    assert parameter == 0xA2  # upper six parameter bits preserved
    assert decode_race_lap_count(flags, parameter) == 10

    with pytest.raises(ValueError, match="between 1 and 15"):
        encode_race_lap_count(0xF0, 0, 30)


def test_structured_event_edit_changes_lap_counter_and_syncs_pair(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipEventEditRequest,
        apply_championship_event_edit,
        decoded_sha256_for_pair,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)

    result = apply_championship_event_edit(
        pair,
        ChampionshipEventEditRequest(
            event_number=1,
            expected_decoded_sha256=decoded_sha256_for_pair(pair),
            lap_counts=(10,),
        ),
    )
    assert result.changes
    parsed = parse_championship_file(lzc)
    race = parsed.race_configuration(parsed.event(1).race_config_indices[0])
    assert race.lap_count == 10
    assert race.track_code == 0x0C
    assert race.setup_flags & 0x3F == 0x30
    assert race.parameter & 0xFC == 0
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()


def test_traffic_density_field_decodes_clean_values_and_preserves_laps() -> None:
    from championship_race_editor import (
        decode_race_lap_count,
        decode_race_traffic_density,
        encode_race_traffic_density,
    )

    # Event 2 clean race config: 20 F0 C8 78 -> 50% traffic.
    assert decode_race_traffic_density(0xF0, 0xC8, 0x78) == 50
    # Event 11: 16 F0 90 65 -> 100% traffic.
    assert decode_race_traffic_density(0xF0, 0x90, 0x65) == 100
    old_laps = decode_race_lap_count(0xB2, 0xA1)
    flags, parameter, target = encode_race_traffic_density(0xB2, 0xA1, 0x64, 67)
    assert decode_race_traffic_density(flags, parameter, target) == 67
    assert decode_race_lap_count(flags, parameter) == old_laps
    assert flags == 0xB2
    assert target & 0xFE == 0x64
    with pytest.raises(ValueError, match="between 0 and 100"):
        encode_race_traffic_density(0, 0, 0, 101)


def test_structured_event_edit_changes_traffic_density_and_syncs_pair(tmp_path: Path) -> None:
    from championship_race_editor import (
        ChampionshipEventEditRequest,
        apply_championship_event_edit,
        decoded_sha256_for_pair,
    )
    from ea_comp_lzc import build_lzc_bytes

    original = _synthetic_championship()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(original)
    lzc.write_bytes(build_lzc_bytes(original) + b"\0" * 256)
    pair = FrontbPair(bun, lzc)
    before = parse_championship_file(lzc).race_configuration(0)

    result = apply_championship_event_edit(
        pair,
        ChampionshipEventEditRequest(
            event_number=1,
            expected_decoded_sha256=decoded_sha256_for_pair(pair),
            traffic_density_percents=(100,),
        ),
    )
    after = parse_championship_file(lzc).race_configuration(0)
    assert result.changes
    assert after.traffic_density_percent == 100
    assert after.lap_count == before.lap_count
    assert after.track_code == before.track_code
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
