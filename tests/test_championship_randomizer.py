from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from championship_race_editor import FrontbPair, parse_championship_file
from championship_randomizer import (
    AI_MODE_MAXIMUM,
    COMPLETION_MODE_HARDCORE,
    ChampionshipRandomizerOptions,
    apply_championship_randomizer_plan,
    generate_championship_randomizer_plan,
)
from ea_comp_lzc import decompress_lzc_bytes
from frontend_language import parse_frontend_language_file


def _fixture(name: str) -> Path:
    value = os.environ.get(name, "")
    return Path(value) if value else Path("/__missing_nfs_fixture__")


def _real_inputs():
    lzc = _fixture("NFSHP2_FRONTB_LZC_FIXTURE")
    bun = _fixture("NFSHP2_FRONTB_BUN_FIXTURE")
    globalb = _fixture("NFSHP2_GLOBALB_BUN_FIXTURE")
    language = _fixture("NFSHP2_FE_ENGLISH_FIXTURE")
    if not all(path.is_file() for path in (lzc, bun, globalb, language)):
        pytest.skip("Set FRONTB/GLOBALB/FE_ENGLISH fixture environment variables")
    return lzc, bun, globalb, language


def test_real_randomizer_plan_is_deterministic_and_progression_safe() -> None:
    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    options = ChampionshipRandomizerOptions(
        seed="DETERMINISTIC-TEST",
        completion_mode=COMPLETION_MODE_HARDCORE,
        ai_mode=AI_MODE_MAXIMUM,
    )
    first = generate_championship_randomizer_plan(data, lang, options)
    second = generate_championship_randomizer_plan(data, lang, options)
    assert first == second
    assert len(first.events) == 30
    assert all(item.class_tier == data.event(item.event_number).class_tier for item in first.events)
    assert all(1 <= lap <= 15 for item in first.events for lap in item.new_laps)
    assert all(item.new_completion_value == 1 for item in first.events if item.new_completion_type == 1)
    assert all(value == 9 for _index, value in first.opponent_difficulty_overrides)
    assert all("Event" in item.description or "progression" in item.description or "World Champion" in item.description for item in first.events)


def test_real_randomizer_apply_keeps_frontb_synchronized_and_fixed_size(tmp_path: Path) -> None:
    lzc_source, bun_source, globalb, language_source = _real_inputs()
    lzc = tmp_path / "FRONTB.LZC"
    bun = tmp_path / "FRONTB.BUN"
    language = tmp_path / "FE_ENGLISH.BIN"
    shutil.copy2(lzc_source, lzc)
    shutil.copy2(bun_source, bun)
    shutil.copy2(language_source, language)
    pair = FrontbPair(bun, lzc)
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        data,
        lang,
        ChampionshipRandomizerOptions(seed="APPLY-TEST", ai_mode=AI_MODE_MAXIMUM),
    )
    old_lzc_size = lzc.stat().st_size
    old_bun_size = bun.stat().st_size
    old_language_size = language.stat().st_size
    result = apply_championship_randomizer_plan(
        pair,
        language,
        plan,
        expected_frontb_sha256=data and __import__("hashlib").sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=lang.sha256,
        globalb_path=globalb,
    )
    assert result.event_count == 30
    assert lzc.stat().st_size == old_lzc_size
    assert bun.stat().st_size == old_bun_size
    assert language.stat().st_size == old_language_size
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    reparsed = parse_championship_file(lzc, globalb_path=globalb)
    assert len([event for event in reparsed.events if 1 <= event.number <= 30]) == 30
    assert Path(result.manifest_path).is_file()
    import json
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["required_compatibility_patches"]["policy"] == "not-required"


def test_real_reward_audit_and_shuffle_modes_are_validated() -> None:
    from collections import Counter
    from championship_reward_validation import (
        REWARD_SHUFFLE_BALANCED,
        REWARD_SHUFFLE_FULL,
        audit_championship_rewards,
    )

    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    audit = audit_championship_rewards(data)
    assert audit.valid
    assert (audit.reward_record_count, audit.car_reward_count, audit.track_reward_count) == (20, 7, 13)
    assert (audit.win_requirement_count, audit.timed_requirement_count) == (16, 4)
    assert audit.unique_payload_count == 20

    original = {}
    for event in data.events:
        if 1 <= event.number <= 30 and len(event.reward_indices) == 1:
            reward = data.reward_rules[event.reward_indices[0]]
            original[event.number] = (reward.reward_type, reward.object_id, reward.variant)

    balanced = generate_championship_randomizer_plan(
        data, lang, ChampionshipRandomizerOptions(seed="REWARD-BALANCED", reward_shuffle_mode=REWARD_SHUFFLE_BALANCED)
    )
    full = generate_championship_randomizer_plan(
        data, lang, ChampionshipRandomizerOptions(seed="REWARD-FULL", reward_shuffle_mode=REWARD_SHUFFLE_FULL)
    )
    for plan in (balanced, full):
        generated = {
            item.event_number: (item.reward_type, item.reward_object_id, item.reward_variant)
            for item in plan.events if item.reward_index is not None
        }
        assert Counter(generated.values()) == Counter(original.values())
        assert plan.reward_audit.valid
        assert any(item.reward_source_event != item.event_number for item in plan.events if item.reward_index is not None)
        assert all(item.reward_display in item.description for item in plan.events if item.reward_index is not None)

    # Balanced mode preserves the destination reward category; full mode may mix it.
    balanced_by_event = {item.event_number: item for item in balanced.events if item.reward_index is not None}
    assert all(balanced_by_event[number].reward_type == payload[0] for number, payload in original.items())
    full_by_event = {item.event_number: item for item in full.events if item.reward_index is not None}
    assert any(full_by_event[number].reward_type != payload[0] for number, payload in original.items())

    off = generate_championship_randomizer_plan(
        data, lang, ChampionshipRandomizerOptions(seed="REWARD-FULL")
    )
    # Reward mode has its own RNG stream: all non-reward generated fields stay identical.
    for off_item, full_item in zip(off.events, full.events):
        assert (
            off_item.new_type, off_item.new_tracks, off_item.new_laps, off_item.new_completion_type,
            off_item.new_completion_value, off_item.eligibility_start, off_item.eligibility_count,
            off_item.opponent_indices, off_item.title, off_item.internal_name
        ) == (
            full_item.new_type, full_item.new_tracks, full_item.new_laps, full_item.new_completion_type,
            full_item.new_completion_value, full_item.eligibility_start, full_item.eligibility_count,
            full_item.opponent_indices, full_item.title, full_item.internal_name
        )


def test_real_full_reward_shuffle_apply_preserves_payload_multiset(tmp_path: Path) -> None:
    from collections import Counter
    import hashlib
    from championship_reward_validation import REWARD_SHUFFLE_FULL, audit_championship_rewards

    lzc_source, bun_source, globalb, language_source = _real_inputs()
    lzc = tmp_path / "FRONTB.LZC"
    bun = tmp_path / "FRONTB.BUN"
    language = tmp_path / "FE_ENGLISH.BIN"
    shutil.copy2(lzc_source, lzc)
    shutil.copy2(bun_source, bun)
    shutil.copy2(language_source, language)
    pair = FrontbPair(bun, lzc)
    before = parse_championship_file(lzc, globalb_path=globalb)
    before_payloads = Counter(
        (before.reward_rules[event.reward_indices[0]].reward_type,
         before.reward_rules[event.reward_indices[0]].object_id,
         before.reward_rules[event.reward_indices[0]].variant)
        for event in before.events if 1 <= event.number <= 30 and len(event.reward_indices) == 1
    )
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        before, lang, ChampionshipRandomizerOptions(
            seed="REWARD-APPLY",
            randomize_event_types=False,
            randomize_tracks=False,
            randomize_laps=False,
            randomize_eligibility=False,
            randomize_opponents=False,
            update_internal_labels=False,
            reward_shuffle_mode=REWARD_SHUFFLE_FULL,
        )
    )
    result = apply_championship_randomizer_plan(
        pair,
        language,
        plan,
        expected_frontb_sha256=hashlib.sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=lang.sha256,
        globalb_path=globalb,
    )
    after = parse_championship_file(lzc, globalb_path=globalb)
    after_payloads = Counter(
        (after.reward_rules[event.reward_indices[0]].reward_type,
         after.reward_rules[event.reward_indices[0]].object_id,
         after.reward_rules[event.reward_indices[0]].variant)
        for event in after.events if 1 <= event.number <= 30 and len(event.reward_indices) == 1
    )
    assert after_payloads == before_payloads
    assert audit_championship_rewards(after).valid
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    import json
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["reward_shuffle_mode"] == REWARD_SHUFFLE_FULL
    assert manifest["reward_audit"]["valid"] is True


def test_real_dont_hold_back_uses_unrestricted_nfs_and_traffic_pools() -> None:
    from championship_randomizer import (
        RANDOMIZER_MODE_DONT_HOLD_BACK,
        TRAFFIC_CAR_NAMES,
    )

    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    options = ChampionshipRandomizerOptions(
        seed="DONT-HOLD-BACK-CARS",
        randomizer_mode=RANDOMIZER_MODE_DONT_HOLD_BACK,
        include_nfs_editions=True,
        include_traffic_cars=True,
        ai_mode=AI_MODE_MAXIMUM,
    )
    plan = generate_championship_randomizer_plan(data, lang, options)
    assert len(plan.eligibility_entry_overrides) == len(data.eligibility_entries)
    assert len(plan.opponent_preset_overrides) == len(data.opponents)

    eligibility_ids = {car_id for _index, _variant, car_id in plan.eligibility_entry_overrides}
    opponent_ids = {car_id for _index, car_id, _skin, _difficulty in plan.opponent_preset_overrides}
    assert any(data.car_name(car_id).endswith("HP") for car_id in eligibility_ids)
    assert any(data.car_name(car_id) in TRAFFIC_CAR_NAMES for car_id in eligibility_ids)
    assert any(data.car_name(car_id).endswith("HP") for car_id in opponent_ids)
    assert any(data.car_name(car_id) in TRAFFIC_CAR_NAMES for car_id in opponent_ids)

    clean_class_5 = {
        data.eligibility_entries[index].car_index
        for event in data.events if event.class_tier == 5 and 1 <= event.number <= 30
        for index in event.eligibility_indices
    }
    assert any(
        item.class_tier == 5 and any(car_id not in clean_class_5 for car_id in item.eligible_car_indices)
        for item in plan.events
    )
    assert all(value == 9 for _index, value in plan.opponent_difficulty_overrides)


def test_real_curated_special_cars_keep_traffic_in_corvette_tier() -> None:
    from championship_randomizer import TRAFFIC_CAR_NAMES

    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        data,
        lang,
        ChampionshipRandomizerOptions(
            seed="CURATED-SPECIAL-CARS",
            include_nfs_editions=True,
            include_traffic_cars=True,
        ),
    )
    for item in plan.events:
        traffic = [
            car_id for car_id in (*item.eligible_car_indices, *item.opponent_car_indices)
            if data.car_name(car_id) in TRAFFIC_CAR_NAMES
        ]
        if traffic:
            assert item.class_tier == 2


def test_real_dont_hold_back_apply_rewrites_fixed_tables_and_stays_synchronized(tmp_path: Path) -> None:
    import hashlib
    from championship_randomizer import RANDOMIZER_MODE_DONT_HOLD_BACK, TRAFFIC_CAR_NAMES

    lzc_source, bun_source, globalb, language_source = _real_inputs()
    lzc = tmp_path / "FRONTB.LZC"
    bun = tmp_path / "FRONTB.BUN"
    language = tmp_path / "FE_ENGLISH.BIN"
    shutil.copy2(lzc_source, lzc)
    shutil.copy2(bun_source, bun)
    shutil.copy2(language_source, language)
    pair = FrontbPair(bun, lzc)
    before = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        before,
        lang,
        ChampionshipRandomizerOptions(
            seed="DONT-HOLD-BACK-APPLY",
            randomizer_mode=RANDOMIZER_MODE_DONT_HOLD_BACK,
            include_nfs_editions=True,
            include_traffic_cars=True,
            ai_mode=AI_MODE_MAXIMUM,
        ),
    )
    result = apply_championship_randomizer_plan(
        pair,
        language,
        plan,
        expected_frontb_sha256=hashlib.sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=lang.sha256,
        globalb_path=globalb,
    )
    assert result.event_count == 30
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    after = parse_championship_file(lzc, globalb_path=globalb)
    used_eligible = {
        after.eligibility_entries[index].car_index
        for event in after.events if 1 <= event.number <= 30
        for index in event.eligibility_indices
    }
    used_opponents = {
        after.opponents[index].car_id
        for event in after.events if 1 <= event.number <= 30
        for index in event.opponent_indices
    }
    assert any(after.car_name(car_id).endswith("HP") for car_id in used_eligible | used_opponents)
    assert any(after.car_name(car_id) in TRAFFIC_CAR_NAMES for car_id in used_eligible | used_opponents)
    assert all(
        after.opponents[index].difficulty == 9
        for event in after.events if 1 <= event.number <= 30
        for index in event.opponent_indices
    )


def test_real_curated_mode_rewrites_car_tables_instead_of_only_references() -> None:
    """Regression for v0.12.24: checked car options must write car IDs."""
    from championship_randomizer import RANDOMIZER_MODE_CURATED

    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        data,
        lang,
        ChampionshipRandomizerOptions(
            seed="CURATED-DIRECT-CAR-TABLES",
            randomizer_mode=RANDOMIZER_MODE_CURATED,
            randomize_eligibility=True,
            randomize_opponents=True,
            include_nfs_editions=False,
            include_traffic_cars=False,
            update_internal_labels=False,
        ),
    )
    assert len(plan.eligibility_entry_overrides) == len(data.eligibility_entries) == 25
    assert len(plan.opponent_preset_overrides) == len(data.opponents) == 132
    assert any(
        data.eligibility_entries[index].car_index != car_id
        for index, _variant, car_id in plan.eligibility_entry_overrides
    )
    assert any(
        data.opponents[index].car_id != car_id or data.opponents[index].skin_id != skin_id
        for index, car_id, skin_id, _difficulty in plan.opponent_preset_overrides
    )


def test_internal_label_option_does_not_change_randomized_car_plan() -> None:
    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    common = dict(
        seed="INTERNAL-LABELS-ARE-COSMETIC",
        randomize_eligibility=True,
        randomize_opponents=True,
    )
    labels_on = generate_championship_randomizer_plan(
        data, lang, ChampionshipRandomizerOptions(**common, update_internal_labels=True)
    )
    labels_off = generate_championship_randomizer_plan(
        data, lang, ChampionshipRandomizerOptions(**common, update_internal_labels=False)
    )
    assert labels_on.eligibility_entry_overrides == labels_off.eligibility_entry_overrides
    assert labels_on.opponent_preset_overrides == labels_off.opponent_preset_overrides
    assert [item.eligible_car_indices for item in labels_on.events] == [
        item.eligible_car_indices for item in labels_off.events
    ]
    assert [item.opponent_car_indices for item in labels_on.events] == [
        item.opponent_car_indices for item in labels_off.events
    ]


def test_real_curated_apply_persists_direct_eligibility_and_opponent_ids(tmp_path: Path) -> None:
    import hashlib
    import json
    from championship_randomizer import RANDOMIZER_MODE_CURATED

    lzc_source, bun_source, globalb, language_source = _real_inputs()
    lzc = tmp_path / "FRONTB.LZC"
    bun = tmp_path / "FRONTB.BUN"
    language = tmp_path / "FE_ENGLISH.BIN"
    shutil.copy2(lzc_source, lzc)
    shutil.copy2(bun_source, bun)
    shutil.copy2(language_source, language)
    pair = FrontbPair(bun, lzc)
    before = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        before,
        lang,
        ChampionshipRandomizerOptions(
            seed="CURATED-CAR-APPLY-REGRESSION",
            randomizer_mode=RANDOMIZER_MODE_CURATED,
            randomize_event_types=False,
            randomize_tracks=False,
            randomize_laps=False,
            randomize_eligibility=True,
            randomize_opponents=True,
            update_visible_text=False,
            update_internal_labels=False,
        ),
    )
    result = apply_championship_randomizer_plan(
        pair,
        language,
        plan,
        expected_frontb_sha256=hashlib.sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=lang.sha256,
        globalb_path=globalb,
    )
    after = parse_championship_file(lzc, globalb_path=globalb)
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
    assert any(
        before.eligibility_entries[index].car_index != after.eligibility_entries[index].car_index
        for index in range(len(before.eligibility_entries))
    )
    assert any(
        before.opponents[index].car_id != after.opponents[index].car_id
        for index in range(len(before.opponents))
    )
    for item in plan.events:
        event = after.event(item.event_number)
        assert tuple(after.eligibility_entries[index].car_index for index in event.eligibility_indices) == item.eligible_car_indices
        assert tuple(after.opponents[index].car_id for index in event.opponent_indices) == item.opponent_car_indices
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["eligibility_table_override_count"] == 25
    assert manifest["opponent_preset_override_count"] == 132
    assert manifest["eligibility_table_changed_entry_count"] > 0
    assert manifest["opponent_preset_changed_entry_count"] > 0


def test_real_special_car_randomizer_records_forced_compatibility_bundle(tmp_path: Path) -> None:
    """Traffic/NFS opponent campaigns must carry their runtime dependencies."""
    import hashlib
    import json
    from championship_randomizer import RANDOMIZER_MODE_DONT_HOLD_BACK
    from randomizer_compatibility import (
        begin_required_patch_transaction,
        required_patch_groups_for_options,
    )

    lzc_source, bun_source, globalb_bun_source, language_source = _real_inputs()
    globalb_lzc_source = _fixture("NFSHP2_GLOBALB_LZC_FIXTURE")
    slus_source = _fixture("NFSHP2_SLUS_FIXTURE")
    if not globalb_lzc_source.is_file() or not slus_source.is_file():
        pytest.skip("Set NFSHP2_GLOBALB_LZC_FIXTURE and NFSHP2_SLUS_FIXTURE")

    workspace = tmp_path / "special_car_workspace"
    frontend = workspace / "zzdata_extracted" / "ZZDATA" / "FRONTEND"
    global_dir = workspace / "zzdata_extracted" / "ZZDATA" / "GLOBAL"
    languages = workspace / "zzdata_extracted" / "ZZDATA" / "LANGUAGES"
    archives = workspace / "iso_archives"
    for folder in (frontend, global_dir, languages, archives):
        folder.mkdir(parents=True, exist_ok=True)

    lzc = frontend / "FRONTB.LZC"
    bun = frontend / "FRONTB.BUN"
    globalb_bun = global_dir / "GLOBALB.BUN"
    globalb_lzc = global_dir / "GLOBALB.LZC"
    language = languages / "FE_ENGLISH.BIN"
    slus = archives / "SLUS_203.62"
    for source, target in (
        (lzc_source, lzc),
        (bun_source, bun),
        (globalb_bun_source, globalb_bun),
        (globalb_lzc_source, globalb_lzc),
        (language_source, language),
        (slus_source, slus),
    ):
        shutil.copy2(source, target)

    data = parse_championship_file(lzc, globalb_path=globalb_bun)
    language_data = parse_frontend_language_file(language)
    options = ChampionshipRandomizerOptions(
        seed="FORCED-COMPATIBILITY-PATCHES",
        randomizer_mode=RANDOMIZER_MODE_DONT_HOLD_BACK,
        include_nfs_editions=True,
        include_traffic_cars=True,
    )
    plan = generate_championship_randomizer_plan(data, language_data, options)
    required = required_patch_groups_for_options(options)
    transaction = begin_required_patch_transaction(workspace, required, log=lambda _message: None)
    assert transaction is not None and transaction.state.ready

    result = apply_championship_randomizer_plan(
        FrontbPair(bun, lzc),
        language,
        plan,
        expected_frontb_sha256=hashlib.sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=language_data.sha256,
        globalb_path=globalb_bun,
        compatibility_patch_info=transaction.manifest_info(),
    )
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    compatibility = manifest["required_compatibility_patches"]
    assert compatibility["policy"] == "required-auto-apply"
    assert compatibility["ready_after"] is True
    assert tuple(compatibility["groups"]) == required
    assert tuple(result.compatibility_patch_groups) == required
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()


def test_real_fair_chaos_opponents_are_always_player_selectable() -> None:
    from championship_randomizer import (
        RANDOMIZER_MODE_FAIR_CHAOS,
        TRAFFIC_DENSITY_PRESETS,
    )

    lzc, _bun, globalb, language = _real_inputs()
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        data,
        lang,
        ChampionshipRandomizerOptions(
            seed="FAIR-CHAOS-TEST",
            randomizer_mode=RANDOMIZER_MODE_FAIR_CHAOS,
            randomize_eligibility=True,
            randomize_opponents=True,
            include_nfs_editions=True,
            include_traffic_cars=True,
            traffic_density_mode=TRAFFIC_DENSITY_PRESETS,
        ),
    )
    assert all(
        set(item.opponent_car_indices).issubset(set(item.eligible_car_indices))
        for item in plan.events
    )
    assert {value for item in plan.events for value in item.new_traffic_density_percents} <= {0, 33, 67, 100}
    assert any(
        len(set(item.opponent_car_indices)) > 0 and len(set(item.eligible_car_indices)) > 0
        for item in plan.events
    )


def test_real_fair_chaos_and_traffic_survive_apply(tmp_path: Path) -> None:
    import hashlib
    from championship_randomizer import RANDOMIZER_MODE_FAIR_CHAOS, TRAFFIC_DENSITY_FULL

    lzc_source, bun_source, globalb, language_source = _real_inputs()
    lzc = tmp_path / "FRONTB.LZC"
    bun = tmp_path / "FRONTB.BUN"
    language = tmp_path / "FE_ENGLISH.BIN"
    shutil.copy2(lzc_source, lzc)
    shutil.copy2(bun_source, bun)
    shutil.copy2(language_source, language)
    data = parse_championship_file(lzc, globalb_path=globalb)
    lang = parse_frontend_language_file(language)
    plan = generate_championship_randomizer_plan(
        data,
        lang,
        ChampionshipRandomizerOptions(
            seed="FAIR-CHAOS-APPLY",
            randomizer_mode=RANDOMIZER_MODE_FAIR_CHAOS,
            traffic_density_mode=TRAFFIC_DENSITY_FULL,
            update_visible_text=False,
            update_internal_labels=False,
        ),
    )
    apply_championship_randomizer_plan(
        FrontbPair(bun, lzc),
        language,
        plan,
        expected_frontb_sha256=hashlib.sha256(bun.read_bytes()).hexdigest(),
        expected_language_sha256=lang.sha256,
        globalb_path=globalb,
    )
    after = parse_championship_file(lzc, globalb_path=globalb)
    for item in plan.events:
        event = after.event(item.event_number)
        eligible = tuple(after.eligibility_entries[i].car_index for i in event.eligibility_indices)
        opponents = tuple(after.opponents[i].car_id for i in event.opponent_indices)
        traffic = tuple(after.race_configuration(i).traffic_density_percent for i in event.race_config_indices)
        assert set(opponents).issubset(set(eligible))
        assert traffic == item.new_traffic_density_percents
        assert all(0 <= value <= 100 for value in traffic)
    assert decompress_lzc_bytes(lzc.read_bytes()) == bun.read_bytes()
