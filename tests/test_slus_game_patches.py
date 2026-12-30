from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("slus_game_patches", exc_type=ModuleNotFoundError)
from slus_game_patches import (
    LEGACY_CLEANUP_OPERATIONS,
    PATCH_GROUPS,
    PATCH_ORDER,
    analyze_all_groups,
    resolve_dependencies,
    sync_slus_patches,
)


def _synthetic_clean_slus() -> bytes:
    max_end = max(
        op.file_offset + op.size
        for group in PATCH_GROUPS.values()
        for op in group.operations
    )
    data = bytearray(max_end + 0x100)
    for group in PATCH_GROUPS.values():
        for op in group.operations:
            data[op.file_offset:op.file_offset + op.size] = op.original
    for op in LEGACY_CLEANUP_OPERATIONS:
        data[op.file_offset:op.file_offset + op.size] = op.original
    return bytes(data)


def test_manifest_has_expected_console_patch_groups() -> None:
    assert PATCH_ORDER == (
        "widescreen",
        "widescreen_hud",
        "fps_60",
        "nitrous_all",
        "disable_catchup",
        "trigger_controls",
        "bypass_save_prompt",
        "developer_debug_menu",
        "developer_camera_cycle",
        "debug_menu_camera_cycle",
        "reset_car_to_l3",
        "helicopter_no_bomb_drops",
        "helicopter_bombs_to_spikes",
        "helicopter_unarmed",
        "helicopter_all_spikes",
        "bethecop_timer_30",
        "bethecop_timer_60",
        "bethecop_timer_90",
    )
    assert len(PATCH_GROUPS["trigger_controls"].operations) > 250
    assert len(PATCH_GROUPS["nitrous_all"].operations) == 3
    assert len(PATCH_GROUPS["disable_catchup"].operations) == 4
    assert PATCH_GROUPS["developer_debug_menu"].verification_status == "PCSX2 Confirmed"
    assert PATCH_GROUPS["developer_camera_cycle"].verification_status == "Experimental"
    assert PATCH_GROUPS["debug_menu_camera_cycle"].verification_status == "Experimental"
    assert PATCH_GROUPS["reset_car_to_l3"].verification_status == "PCSX2 Confirmed"
    assert PATCH_GROUPS["helicopter_bombs_to_spikes"].verification_status == "PCSX2 Confirmed"
    assert PATCH_GROUPS["helicopter_no_bomb_drops"].verification_status == "Experimental"
    assert PATCH_GROUPS["helicopter_unarmed"].verification_status == "Research"
    assert PATCH_GROUPS["helicopter_all_spikes"].verification_status == "Research"
    assert all(
        PATCH_GROUPS[key].variant_family == "helicopter_payload"
        for key in (
            "helicopter_no_bomb_drops",
            "helicopter_bombs_to_spikes",
            "helicopter_unarmed",
            "helicopter_all_spikes",
        )
    )



def test_developer_debug_menu_patch_is_single_parent_pause_gate_bypass(tmp_path: Path) -> None:
    group = PATCH_GROUPS["developer_debug_menu"]
    assert group.verification_status == "PCSX2 Confirmed"
    assert len(group.operations) == 1
    op = group.operations[0]
    assert op.memory_address == 0x00170848
    assert op.file_offset == 0x00071848
    assert op.original == bytes.fromhex("09004010")
    assert op.patched == bytes.fromhex("02000010")

    path = tmp_path / "SLUS_203.62"
    clean = _synthetic_clean_slus()
    path.write_bytes(clean)
    sync_slus_patches(path, ["developer_debug_menu"], report_dir=tmp_path / "apply", log=lambda _m: None)
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched
    assert analyze_all_groups(path)["developer_debug_menu"]["status"] == "Applied"

    sync_slus_patches(path, [], report_dir=tmp_path / "restore", log=lambda _m: None)
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.original
    assert analyze_all_groups(path)["developer_debug_menu"]["status"] == "Not applied"



def test_developer_camera_cycle_patch_forces_original_listener_block(tmp_path: Path) -> None:
    group = PATCH_GROUPS["developer_camera_cycle"]
    assert group.verification_status == "Experimental"
    assert group.dependencies == ("developer_debug_menu",)
    assert len(group.operations) == 1
    op = group.operations[0]
    assert op.memory_address == 0x00177B20
    assert op.file_offset == 0x00078B20
    assert op.original == bytes.fromhex("03006210")
    assert op.patched == bytes.fromhex("0a000010")

    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    result = sync_slus_patches(
        path, ["developer_camera_cycle"], report_dir=tmp_path / "apply_camera", log=lambda _m: None
    )
    assert result.selected_groups == ["developer_debug_menu", "developer_camera_cycle"]
    states = analyze_all_groups(path)
    assert states["developer_debug_menu"]["status"] == "Applied"
    assert states["developer_camera_cycle"]["status"] == "Applied"
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched

    sync_slus_patches(path, [], report_dir=tmp_path / "restore_camera", log=lambda _m: None)
    states = analyze_all_groups(path)
    assert states["developer_camera_cycle"]["status"] == "Not applied"
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.original




def test_debug_menu_removed_row_calls_existing_camera_cycle(tmp_path: Path) -> None:
    group = PATCH_GROUPS["debug_menu_camera_cycle"]
    assert group.verification_status == "Experimental"
    assert group.dependencies == ("developer_debug_menu",)
    assert group.conflicts == ("developer_camera_cycle",)
    assert len(group.operations) == 1
    op = group.operations[0]
    assert op.memory_address == 0x00173508
    assert op.file_offset == 0x00074508
    assert op.size == 96
    assert op.original == bytes.fromhex(
        "c0ffbd272000b2ff0000b0ff2d9080003000bfff1000b1ff6800448e200084241000918c8cb8070c"
        "000131326800428e2d2040023000508c36cd050c00011032268830023000bfdf2b1011002000b2df1"
        "000b1df0000b0df0800e0034000bd27"
    )
    assert op.patched == bytes.fromhex(
        "e0ffbd271000bfff48ae888f0a0000110000000040ae89270000248d060080100000000050e1050c"
        "000000000100022402000010000000002d1000001000bfdf0800e0032000bd270000000000000000"
        "00000000000000000000000000000000"
    )

    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    result = sync_slus_patches(
        path, ["debug_menu_camera_cycle"], report_dir=tmp_path / "apply_menu_camera", log=lambda _m: None
    )
    assert result.selected_groups == ["developer_debug_menu", "debug_menu_camera_cycle"]
    states = analyze_all_groups(path)
    assert states["developer_debug_menu"]["status"] == "Applied"
    assert states["debug_menu_camera_cycle"]["status"] == "Applied"
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched

    sync_slus_patches(path, [], report_dir=tmp_path / "restore_menu_camera", log=lambda _m: None)
    states = analyze_all_groups(path)
    assert states["debug_menu_camera_cycle"]["status"] == "Not applied"
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.original


def test_old_listener_and_debug_menu_camera_trigger_are_mutually_exclusive(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    with pytest.raises(ValueError, match="Mutually exclusive"):
        sync_slus_patches(
            path,
            ["developer_camera_cycle", "debug_menu_camera_cycle"],
            report_dir=tmp_path,
            log=lambda _m: None,
        )

def test_reset_car_input_remap_moves_select_to_l3(tmp_path: Path) -> None:
    group = PATCH_GROUPS["reset_car_to_l3"]
    assert group.verification_status == "PCSX2 Confirmed"
    assert len(group.operations) == 1
    op = group.operations[0]
    assert op.memory_address == 0x002DE2E0
    assert op.file_offset == 0x001DF2E0
    assert op.original == bytes.fromhex("01001000")
    assert op.patched == bytes.fromhex("01001100")

    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    sync_slus_patches(path, ["reset_car_to_l3"], report_dir=tmp_path / "apply_reset_l3", log=lambda _m: None)
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched
    assert analyze_all_groups(path)["reset_car_to_l3"]["status"] == "Applied"

    sync_slus_patches(path, [], report_dir=tmp_path / "restore_reset_l3", log=lambda _m: None)
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.original
    assert analyze_all_groups(path)["reset_car_to_l3"]["status"] == "Not applied"


def test_camera_listener_and_reset_remap_are_independently_reversible(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    result = sync_slus_patches(
        path,
        ["developer_camera_cycle", "reset_car_to_l3"],
        report_dir=tmp_path / "apply_camera_isolated",
        log=lambda _m: None,
    )
    assert result.selected_groups == ["developer_debug_menu", "developer_camera_cycle", "reset_car_to_l3"]
    states = analyze_all_groups(path)
    assert states["developer_camera_cycle"]["status"] == "Applied"
    assert states["reset_car_to_l3"]["status"] == "Applied"

    sync_slus_patches(
        path,
        ["developer_camera_cycle"],
        report_dir=tmp_path / "remove_only_remap",
        log=lambda _m: None,
    )
    states = analyze_all_groups(path)
    assert states["developer_camera_cycle"]["status"] == "Applied"
    assert states["reset_car_to_l3"]["status"] == "Not applied"

def test_debug_menu_camera_trigger_and_l3_reset_are_independently_reversible(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    result = sync_slus_patches(
        path,
        ["debug_menu_camera_cycle", "reset_car_to_l3"],
        report_dir=tmp_path / "apply_menu_camera_and_l3",
        log=lambda _m: None,
    )
    assert result.selected_groups == ["developer_debug_menu", "debug_menu_camera_cycle", "reset_car_to_l3"]
    states = analyze_all_groups(path)
    assert states["debug_menu_camera_cycle"]["status"] == "Applied"
    assert states["reset_car_to_l3"]["status"] == "Applied"

    sync_slus_patches(
        path,
        ["debug_menu_camera_cycle"],
        report_dir=tmp_path / "remove_only_l3",
        log=lambda _m: None,
    )
    states = analyze_all_groups(path)
    assert states["debug_menu_camera_cycle"]["status"] == "Applied"
    assert states["reset_car_to_l3"]["status"] == "Not applied"


def test_v01249_camera_state_migrates_to_forced_listener_and_current_state_is_reusable(tmp_path: Path) -> None:
    group = PATCH_GROUPS["developer_camera_cycle"]
    op = group.operations[0]
    path = tmp_path / "SLUS_203.62"
    data = bytearray(_synthetic_clean_slus())
    data[op.file_offset:op.file_offset + op.size] = bytes.fromhex("03000010")
    path.write_bytes(data)

    first = sync_slus_patches(
        path, ["developer_camera_cycle"], report_dir=tmp_path / "migrate", log=lambda _m: None
    )
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched
    assert "Retired patch states cleaned: 1" in first.report_path.read_text(encoding="utf-8")

    second = sync_slus_patches(
        path, ["developer_camera_cycle"], report_dir=tmp_path / "reuse", log=lambda _m: None
    )
    assert second.changed_bytes == 0
    assert path.read_bytes()[op.file_offset:op.file_offset + op.size] == op.patched

def test_retired_debug_and_camera_writes_are_cleaned_transactionally(tmp_path: Path) -> None:
    assert len(LEGACY_CLEANUP_OPERATIONS) == 3
    expected = {
        0x00073E7C: (0x00172E7C, bytes.fromhex("c6cb050c"), bytes.fromhex("01000224")),
        0x00073E1C: (0x00172E1C, bytes.fromhex("50cc050c"), bytes.fromhex("01000224")),
        0x00078B20: (0x00177B20, bytes.fromhex("03006210"), bytes.fromhex("03000010")),
    }
    for cleanup in LEGACY_CLEANUP_OPERATIONS:
        memory_address, original, legacy = expected[cleanup.file_offset]
        assert cleanup.memory_address == memory_address
        assert cleanup.original == original
        assert cleanup.legacy == (legacy,)

    path = tmp_path / "SLUS_203.62"
    data = bytearray(_synthetic_clean_slus())
    for cleanup in LEGACY_CLEANUP_OPERATIONS:
        data[cleanup.file_offset:cleanup.file_offset + cleanup.size] = cleanup.legacy[0]
    path.write_bytes(data)

    result = sync_slus_patches(
        path, ["developer_debug_menu"], report_dir=tmp_path / "repair", log=lambda _m: None
    )
    repaired = path.read_bytes()
    for cleanup in LEGACY_CLEANUP_OPERATIONS:
        assert repaired[cleanup.file_offset:cleanup.file_offset + cleanup.size] == cleanup.original
    debug_op = PATCH_GROUPS["developer_debug_menu"].operations[0]
    assert repaired[debug_op.file_offset:debug_op.file_offset + debug_op.size] == debug_op.patched
    assert result.changed_bytes >= 3
    assert "Retired patch states cleaned: 3" in result.report_path.read_text(encoding="utf-8")


def test_hud_dependency_auto_enables_widescreen() -> None:
    assert resolve_dependencies(["widescreen_hud"]) == ["widescreen", "widescreen_hud"]


def test_apply_and_remove_permanent_slus_groups(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())

    selected = ["widescreen_hud", "nitrous_all", "disable_catchup", "bypass_save_prompt"]
    first = sync_slus_patches(path, selected, report_dir=tmp_path / "report", log=lambda _m: None)
    assert first.changed_bytes > 0
    assert first.report_path.exists()

    states = analyze_all_groups(path)
    assert states["widescreen"]["status"] == "Applied"
    assert states["widescreen_hud"]["status"] == "Applied"
    assert states["nitrous_all"]["status"] == "Applied"
    assert states["disable_catchup"]["status"] == "Applied"
    assert states["bypass_save_prompt"]["status"] == "Applied"
    assert states["fps_60"]["status"] == "Not applied"
    assert states["trigger_controls"]["status"] == "Not applied"

    second = sync_slus_patches(path, ["nitrous_all"], report_dir=tmp_path / "report2", log=lambda _m: None)
    assert second.changed_bytes > 0
    states = analyze_all_groups(path)
    assert states["nitrous_all"]["status"] == "Applied"
    for key in set(PATCH_ORDER) - {"nitrous_all"}:
        assert states[key]["status"] == "Not applied"

    third = sync_slus_patches(path, [], report_dir=tmp_path / "report3", log=lambda _m: None)
    assert third.changed_bytes > 0
    assert all(result["status"] == "Not applied" for result in analyze_all_groups(path).values())


def test_sync_preserves_unmanaged_traffic_patch_bytes(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    data = bytearray(_synthetic_clean_slus())
    traffic_offset = 0x83CC0
    data[traffic_offset:traffic_offset + 4] = b"TRFC"
    path.write_bytes(data)
    sync_slus_patches(path, ["nitrous_all", "widescreen"], report_dir=tmp_path, log=lambda _m: None)
    assert path.read_bytes()[traffic_offset:traffic_offset + 4] == b"TRFC"


def test_conflict_aborts_without_writing(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    data = bytearray(_synthetic_clean_slus())
    op = PATCH_GROUPS["nitrous_all"].operations[0]
    data[op.file_offset:op.file_offset + op.size] = b"\xAA" * op.size
    path.write_bytes(data)
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="validation failed"):
        sync_slus_patches(path, ["nitrous_all"], report_dir=tmp_path, log=lambda _m: None)
    assert path.read_bytes() == before


def test_helicopter_payload_variants_are_mutually_exclusive(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    with pytest.raises(ValueError, match="Mutually exclusive"):
        sync_slus_patches(
            path,
            ["helicopter_no_bomb_drops", "helicopter_bombs_to_spikes"],
            report_dir=tmp_path,
            log=lambda _m: None,
        )


def test_helicopter_payload_patch_switches_cleanly(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())

    sync_slus_patches(
        path,
        ["helicopter_no_bomb_drops"],
        report_dir=tmp_path / "no_bombs",
        log=lambda _m: None,
    )
    data = path.read_bytes()
    assert data[0x21B7F8:0x21B7FC] == b"\x00\x00\x00\x00"
    assert data[0x21B818:0x21B81C] == b"\x00\x00\x00\x00"
    assert data[0x21B7E8:0x21B7EC] == b"\x01\x00\x00\x00"
    assert data[0x21B808:0x21B80C] == b"\x01\x00\x00\x00"

    sync_slus_patches(
        path,
        ["helicopter_bombs_to_spikes"],
        report_dir=tmp_path / "spikes",
        log=lambda _m: None,
    )
    data = path.read_bytes()
    assert data[0x21B7F8:0x21B7FC] == b"\x01\x00\x00\x00"
    assert data[0x21B818:0x21B81C] == b"\x02\x00\x00\x00"
    assert data[0x21B7E8:0x21B7EC] == b"\x02\x00\x00\x00"
    assert data[0x21B808:0x21B80C] == b"\x02\x00\x00\x00"

    states = analyze_all_groups(path)
    assert states["helicopter_bombs_to_spikes"]["status"] == "Applied"
    assert states["helicopter_no_bomb_drops"]["status"] == "Not applied"



def test_all_helicopter_payload_variants_switch_and_restore_cleanly(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    clean = _synthetic_clean_slus()
    path.write_bytes(clean)

    expected_words = {
        "helicopter_no_bomb_drops": {
            0x21B7F8: 0,
            0x21B818: 0,
        },
        "helicopter_bombs_to_spikes": {
            0x21B7E8: 2,
            0x21B808: 2,
        },
        "helicopter_unarmed": {
            0x21B7D8: 0,
            0x21B7F8: 0,
            0x21B818: 0,
            0x21B838: 0,
            0x21B858: 0,
        },
        "helicopter_all_spikes": {
            0x21B7C8: 2,
            0x21B7E8: 2,
            0x21B808: 2,
        },
    }
    family = tuple(expected_words)

    for key, words in expected_words.items():
        result = sync_slus_patches(
            path,
            [key],
            report_dir=tmp_path / key,
            log=lambda _m: None,
        )
        assert result.changed_bytes > 0
        data = path.read_bytes()
        for offset, value in words.items():
            assert int.from_bytes(data[offset:offset + 4], "little") == value
        states = analyze_all_groups(path)
        assert states[key]["status"] == "Applied"
        for other in set(family) - {key}:
            assert states[other]["status"] == "Not applied"

    sync_slus_patches(path, [], report_dir=tmp_path / "retail_helicopter", log=lambda _m: None)
    assert path.read_bytes()[0x21B7C0:0x21B860] == clean[0x21B7C0:0x21B860]
    states = analyze_all_groups(path)
    assert all(states[key]["status"] == "Not applied" for key in family)

def test_bethecop_timer_variants_are_mutually_exclusive(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    path.write_bytes(_synthetic_clean_slus())
    with pytest.raises(ValueError, match="Mutually exclusive"):
        sync_slus_patches(
            path,
            ["bethecop_timer_30", "bethecop_timer_90"],
            report_dir=tmp_path,
            log=lambda _m: None,
        )


def test_bethecop_timer_presets_switch_and_restore_cleanly(tmp_path: Path) -> None:
    path = tmp_path / "SLUS_203.62"
    clean = _synthetic_clean_slus()
    path.write_bytes(clean)
    offset = 0x129008
    size = 56

    expected_first_words = {
        "bethecop_timer_30": bytes.fromhex("e144013c000021340000814400000000f02860e6"),
        "bethecop_timer_60": bytes.fromhex("6145013c000021340000814400000000f02860e6"),
        "bethecop_timer_90": bytes.fromhex("a845013c00c021340000814400000000f02860e6"),
    }

    for key in ("bethecop_timer_30", "bethecop_timer_60", "bethecop_timer_90"):
        result = sync_slus_patches(
            path,
            [key],
            report_dir=tmp_path / key,
            log=lambda _m: None,
        )
        assert result.changed_bytes > 0
        data = path.read_bytes()
        assert data[offset:offset + len(expected_first_words[key])] == expected_first_words[key]
        assert data[offset + len(expected_first_words[key]):offset + size] == b"\x00" * (size - len(expected_first_words[key]))
        states = analyze_all_groups(path)
        assert states[key]["status"] == "Applied"
        for other in {"bethecop_timer_30", "bethecop_timer_60", "bethecop_timer_90"} - {key}:
            assert states[other]["status"] == "Not applied"

    sync_slus_patches(path, [], report_dir=tmp_path / "retail", log=lambda _m: None)
    assert path.read_bytes()[offset:offset + size] == clean[offset:offset + size]
    states = analyze_all_groups(path)
    assert all(states[key]["status"] == "Not applied" for key in (
        "bethecop_timer_30",
        "bethecop_timer_60",
        "bethecop_timer_90",
    ))
