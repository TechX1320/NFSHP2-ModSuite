from __future__ import annotations

import pytest

pytest.importorskip("slus_game_patches", exc_type=ModuleNotFoundError)
pytest.importorskip("slus_research_catalog", exc_type=ModuleNotFoundError)
from slus_game_patches import PATCH_GROUPS
from slus_research_catalog import (
    ALL_RESEARCH_FEATURES,
    DEVELOPER_TOOLS,
    HIDDEN_EASTER_EGGS,
    TRACK_REPLAY_TOOLS,
    feature_by_key,
)


def test_hidden_easter_egg_enum_is_complete_and_preserves_original_typo() -> None:
    assert len(HIDDEN_EASTER_EGGS) == 18
    assert [item.enum_index for item in HIDDEN_EASTER_EGGS] == list(range(18))
    mystery = feature_by_key("balck_box_special")
    assert mystery.label == "balck_box_special"
    assert mystery.enum_index == 7
    assert "completely unknown" in mystery.notes


def test_only_supported_research_features_claim_a_public_patch_key() -> None:
    mapped = [item for item in ALL_RESEARCH_FEATURES if item.patch_key]
    assert [item.key for item in mapped] == ["developer_debug_menu", "reset_car_to_l3"]
    for item in mapped:
        assert item.patch_key in PATCH_GROUPS
        assert item.status == "Patch available"
    assert feature_by_key("developer_debug_menu").verification == "PCSX2 Confirmed"
    assert feature_by_key("free_camera").verification == "Failed experiment"
    assert feature_by_key("free_camera").patch_key is None
    assert feature_by_key("reset_car_to_l3").verification == "PCSX2 Confirmed"
    assert feature_by_key("reset_car_to_l3").patch_key == "reset_car_to_l3"


def test_catalog_contains_requested_developer_and_creator_systems() -> None:
    keys = {item.key for item in DEVELOPER_TOOLS + TRACK_REPLAY_TOOLS}
    assert {
        "developer_debug_menu",
        "free_camera",
        "photo_mode",
        "car_drop_sandbox",
        "route_viewer",
        "route_editor",
        "zone_camera",
        "replay_director",
        "ghost_car",
    } <= keys


def test_research_feature_keys_are_unique() -> None:
    keys = [item.key for item in ALL_RESEARCH_FEATURES]
    assert len(keys) == len(set(keys))
