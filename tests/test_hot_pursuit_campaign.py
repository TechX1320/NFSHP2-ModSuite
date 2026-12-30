from __future__ import annotations

import struct
from pathlib import Path

from championship_race_editor import (
    CHAMPIONSHIP_CONTAINER_ID,
    COMPLETION_RULE_CHUNK_ID,
    CONTAINER_NAME_CHUNK_ID,
    ELIGIBILITY_CHUNK_ID,
    EVENT_CLASS_OFFSET,
    EVENT_DESCRIPTION_ID_OFFSET,
    EVENT_ELIGIBILITY_COUNT_OFFSET,
    EVENT_ELIGIBILITY_INDEX_OFFSET,
    EVENT_INTERNAL_NAME_OFFSET,
    EVENT_NUMBER_OFFSET,
    EVENT_OPPONENT_COUNT_OFFSET,
    EVENT_OPPONENT_INDEX_OFFSET,
    EVENT_RACE_COUNT_OFFSET,
    EVENT_RACE_INDEX_OFFSET,
    EVENT_RECORD_CHUNK_ID,
    EVENT_RECORD_SIZE,
    EVENT_TITLE_ID_OFFSET,
    EVENT_TYPE_OFFSET,
    OPPONENT_CHUNK_ID,
    RACE_CONFIG_CHUNK_ID,
    REWARD_RULE_CHUNK_ID,
    ChampionshipEventEditRequest,
    FrontbPair,
    parse_championship_bytes,
    parse_hot_pursuit_bytes,
)
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from hot_pursuit_campaign import (
    HotPursuitRandomizerOptions,
    apply_hot_pursuit_event_edit,
    apply_hot_pursuit_randomizer,
    completion_rules_for_event,
)


def _chunk(chunk_id: int, payload: bytes) -> bytes:
    return struct.pack("<II", chunk_id, len(payload)) + payload


def _container(name: str, event_specs: list[tuple[int, int, int]]) -> bytes:
    events = []
    races = bytearray()
    completions = bytearray()
    eligibility = bytearray()
    opponents = bytearray()
    for index, (number, event_type, class_tier) in enumerate(event_specs):
        event = bytearray(EVENT_RECORD_SIZE)
        label = f"{name} Event {number}".encode("ascii")
        event[EVENT_INTERNAL_NAME_OFFSET:EVENT_INTERNAL_NAME_OFFSET + len(label) + 1] = label + b"\0"
        event[EVENT_NUMBER_OFFSET] = number
        event[EVENT_TYPE_OFFSET] = event_type
        event[EVENT_CLASS_OFFSET] = class_tier
        event[EVENT_ELIGIBILITY_COUNT_OFFSET] = 1
        event[EVENT_RACE_COUNT_OFFSET] = 1
        event[EVENT_OPPONENT_COUNT_OFFSET] = 1
        struct.pack_into("<H", event, EVENT_ELIGIBILITY_INDEX_OFFSET, index)
        struct.pack_into("<H", event, EVENT_RACE_INDEX_OFFSET, index)
        struct.pack_into("<H", event, EVENT_OPPONENT_INDEX_OFFSET, index)
        struct.pack_into("<I", event, EVENT_TITLE_ID_OFFSET, 0x1000 + number)
        struct.pack_into("<I", event, EVENT_DESCRIPTION_ID_OFFSET, 0x2000 + number)
        events.append(bytes(event))
        races += bytes([0x0B + index, 0x40, 0x00, 0x00])
        completions += struct.pack("<HHI", 2 if event_type in {5, 6} else 1, number, 100_000 + number)
        eligibility += struct.pack("<HH", 0xFFFF, 10 + index)
        opponents += bytes([20 + index, index, 1, 0])
    payload = b"".join(
        (
            _chunk(CONTAINER_NAME_CHUNK_ID, name.encode("ascii") + b"\0"),
            _chunk(ELIGIBILITY_CHUNK_ID, bytes(eligibility)),
            _chunk(RACE_CONFIG_CHUNK_ID, bytes(races)),
            _chunk(COMPLETION_RULE_CHUNK_ID, bytes(completions)),
            _chunk(REWARD_RULE_CHUNK_ID, b""),
            _chunk(EVENT_RECORD_CHUNK_ID, b"".join(events)),
            _chunk(OPPONENT_CHUNK_ID, bytes(opponents)),
        )
    )
    return struct.pack("<II", CHAMPIONSHIP_CONTAINER_ID, len(payload)) + payload


def _synthetic_frontb() -> bytes:
    championship = _container("Championship", [(1, 0, 5)])
    hot_pursuit = _container(
        "Hot Pursuit",
        [(1, 5, 5), (2, 5, 5), (3, 6, 4), (4, 6, 4)],
    )
    return b"prefix" + championship + hot_pursuit + b"suffix"


def _pair(tmp_path: Path) -> FrontbPair:
    tmp_path.mkdir(parents=True, exist_ok=True)
    raw = _synthetic_frontb()
    bun = tmp_path / "FRONTB.BUN"
    lzc = tmp_path / "FRONTB.LZC"
    bun.write_bytes(raw)
    lzc.write_bytes(build_lzc_bytes(raw) + b"\0" * 2048)
    return FrontbPair(bun, lzc)


def test_parses_sibling_hot_pursuit_container_without_changing_championship() -> None:
    raw = _synthetic_frontb()
    championship = parse_championship_bytes(raw)
    pursuit = parse_hot_pursuit_bytes(raw)
    assert championship.campaign_name == "Championship"
    assert len(championship.events) == 1
    assert pursuit.campaign_name == "Hot Pursuit"
    assert len(pursuit.events) == 4
    assert pursuit.event(1).event_type_code == 5
    assert pursuit.event(4).event_type_code == 6
    assert len(completion_rules_for_event(pursuit, 1)) == 1


def test_hot_pursuit_event_edit_writes_only_requested_sibling(tmp_path: Path) -> None:
    pair = _pair(tmp_path)
    original = pair.bun_path.read_bytes()
    original_championship = parse_championship_bytes(original)
    request = ChampionshipEventEditRequest(
        event_number=1,
        internal_name="Edited Delivery",
        event_type_code=6,
        class_tier=4,
        track_codes=(0x3D,),
        lap_counts=(3,),
        traffic_density_percents=(67,),
        eligibility_car_indices=(99,),
        opponent_car_indices=(88,),
        opponent_skin_ids=(7,),
        opponent_difficulties=(9,),
        allow_shared_eligibility_write=True,
        allow_shared_opponent_write=True,
    )
    result = apply_hot_pursuit_event_edit(pair, request)
    assert result.event_number == 1
    assert decompress_lzc_bytes(pair.lzc_path.read_bytes()) == pair.bun_path.read_bytes()
    edited = parse_hot_pursuit_bytes(pair.bun_path.read_bytes())
    event = edited.event(1)
    race = edited.race_configuration(event.race_config_indices[0])
    assert event.internal_name == "Edited Delivery"
    assert event.event_type_code == 6
    assert event.class_tier == 4
    assert race.track_code == 0x3D
    assert race.lap_count == 3
    assert race.traffic_density_percent == 67
    assert edited.eligibility_entries[event.eligibility_indices[0]].car_index == 99
    opponent = edited.opponents[event.opponent_indices[0]]
    assert (opponent.car_id, opponent.skin_id, opponent.difficulty) == (88, 7, 9)
    # The adjacent Championship sibling remains byte-for-byte semantically unchanged.
    after_championship = parse_championship_bytes(pair.bun_path.read_bytes())
    assert after_championship.events == original_championship.events


def test_hot_pursuit_randomizer_is_deterministic_and_preserves_tree_shape(tmp_path: Path) -> None:
    pair_a = _pair(tmp_path / "a")
    pair_b = _pair(tmp_path / "b")
    options = HotPursuitRandomizerOptions(
        seed="TEST-SEED",
        randomize_tracks=True,
        randomize_laps_or_attempts=True,
        randomize_traffic_density=True,
        randomize_eligibility=True,
        randomize_opponents=True,
        randomize_ai_difficulty=True,
    )
    result_a = apply_hot_pursuit_randomizer(pair_a, options)
    result_b = apply_hot_pursuit_randomizer(pair_b, options)
    assert pair_a.bun_path.read_bytes() == pair_b.bun_path.read_bytes()
    assert result_a.new_decoded_sha256 == result_b.new_decoded_sha256
    assert result_a.total_byte_change_count > 0
    parsed = parse_hot_pursuit_bytes(pair_a.bun_path.read_bytes())
    assert len(parsed.events) == 4
    assert [event.number for event in parsed.events] == [1, 2, 3, 4]
    assert [event.event_type_code for event in parsed.events] == [5, 5, 6, 6]
    assert len(parsed.race_configurations) == 4
    assert len(parsed.eligibility_entries) == 4
    assert len(parsed.opponents) == 4
    assert all(entry.difficulty >= 5 for entry in parsed.opponents)


def test_workbench_registers_hot_pursuit_tab_and_routes_ug1_to_additions() -> None:
    root = Path(__file__).resolve().parents[1]
    main_source = (root / "main.py").read_text(encoding="utf-8")
    car_source = (root / "scripts" / "car_geometry.py").read_text(encoding="utf-8")
    assert 'main.add(self.hot_pursuit_tab, text="Hot Pursuit events")' in main_source
    assert "HotPursuitEventExplorerFrame" in main_source
    assert 'text="Add Underground 1 car…"' in car_source
    assert "open_edition_wizard(import_model=True)" in car_source
    assert "UG1ConversionWizard(" not in car_source


def test_hot_pursuit_randomizer_has_championship_option_parity() -> None:
    from dataclasses import fields
    from championship_randomizer import ChampionshipRandomizerOptions
    from hot_pursuit_randomizer import HotPursuitRandomizerOptions as FullHotPursuitOptions

    assert [item.name for item in fields(FullHotPursuitOptions)] == [
        item.name for item in fields(ChampionshipRandomizerOptions)
    ]


def test_hot_pursuit_special_event_families_are_preserved() -> None:
    from types import SimpleNamespace
    from hot_pursuit_randomizer import _compatible_event_types

    pursuit = SimpleNamespace(event_type_code=6, race_count=1, opponent_count=3)
    delivery = SimpleNamespace(event_type_code=5, race_count=1, opponent_count=0)
    series = SimpleNamespace(event_type_code=4, race_count=3, opponent_count=3)
    assert _compatible_event_types(pursuit) == (6,)
    assert _compatible_event_types(delivery) == (1, 5)
    assert _compatible_event_types(series) == (3, 4)


def test_hot_pursuit_tab_clones_candidate_source_workflow() -> None:
    root = Path(__file__).resolve().parents[1]
    explorer_source = (root / "scripts" / "hot_pursuit_explorer.py").read_text(encoding="utf-8")
    main_source = (root / "main.py").read_text(encoding="utf-8")
    assert "class HotPursuitEventExplorerFrame(ChampionshipEventExplorerFrame)" in explorer_source
    assert "scan_hot_pursuit_sources" in explorer_source
    assert "analyze_hot_pursuit_candidate" in explorer_source
    assert "build_hot_pursuit_event_slots" in explorer_source
    assert "get_extra_paths=" in main_source


def test_hot_pursuit_patch_manifest_is_supported() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts" / "mod_patch.py").read_text(encoding="utf-8")
    assert "FRONTB_HOT_PURSUIT_RANDOMIZER.json" in source


def test_hot_pursuit_candidate_scanner_decodes_the_hot_pursuit_sibling(tmp_path: Path) -> None:
    from hot_pursuit_explorer import analyze_hot_pursuit_candidate

    frontend = tmp_path / "ZZDATA" / "FRONTEND"
    frontend.mkdir(parents=True)
    path = frontend / "FRONTB.BUN"
    path.write_bytes(_synthetic_frontb())
    candidate, _dictionary = analyze_hot_pursuit_candidate(path, tmp_path)
    assert candidate.championship_detected
    assert candidate.championship_event_count == 4
    assert candidate.championship_race_config_count == 4
    assert any("decoded Hot Pursuit container" in reason for reason in candidate.reasons)


def test_fair_chaos_materializes_special_hot_pursuit_eligibility_selectors() -> None:
    from types import SimpleNamespace
    from championship_race_editor import EligibilityEntry
    from hot_pursuit_randomizer import _event_has_special_eligibility, _valid_eligibility_ranges

    data = SimpleNamespace(
        eligibility_entries=[
            EligibilityEntry(0, 0, 0xFFFF, 7),
            EligibilityEntry(1, 4, 0xFFFF, 21),
            EligibilityEntry(2, 8, 0xFFFF, 0x4015),
        ]
    )
    event = SimpleNamespace(
        number=31,
        event_type_code=0,
        eligibility_indices=(2,),
        eligibility_count=1,
    )
    mapping = {0: 7, 1: 21, 2: 0x4015}

    assert _event_has_special_eligibility(data, event)
    assert _valid_eligibility_ranges(data, mapping, event, set()) == [(2, 1)]

    explicit = _valid_eligibility_ranges(
        data,
        mapping,
        event,
        set(),
        preserve_special_selector=False,
    )
    assert explicit
    assert (2, 1) not in explicit
    for start, count in explicit:
        assert all(mapping[index] <= 0xFF for index in range(start, start + count))


def test_fair_chaos_requires_both_car_table_options() -> None:
    from types import SimpleNamespace
    from frontend_language import FrontendLanguageData
    from hot_pursuit_randomizer import (
        HotPursuitRandomizerOptions,
        RANDOMIZER_MODE_FAIR_CHAOS,
        generate_hot_pursuit_randomizer_plan,
    )

    options = HotPursuitRandomizerOptions(
        seed="ANY-SEED",
        randomize_eligibility=False,
        randomize_opponents=True,
        randomizer_mode=RANDOMIZER_MODE_FAIR_CHAOS,
    )
    try:
        generate_hot_pursuit_randomizer_plan(
            SimpleNamespace(),
            FrontendLanguageData("", 0, 0, 0, 0, "", {}),
            options,
        )
    except ValueError as exc:
        assert "requires both Eligible cars and Opponents" in str(exc)
    else:
        raise AssertionError("Fair Chaos should reject an unverifiable car-table configuration")
