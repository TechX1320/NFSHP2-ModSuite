from __future__ import annotations

from pathlib import Path

import pytest

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from traffic_unlocker import (
    PATCH_GROUP_DATA,
    SLUS_PATCH_DATA,
    analyze_globalb_group,
    analyze_slus,
    apply_selected_options,
    restore_traffic_backups,
)

RECORD_SIZE = 0x560


def _all_car_ids() -> list[str]:
    required = {car for ops in PATCH_GROUP_DATA.values() for car, *_ in ops}
    filler = [f"FILLER_{i:02d}" for i in range(64)]
    ids = sorted(required)
    for name in filler:
        if len(ids) >= 64:
            break
        if name not in required:
            ids.append(name)
    return ids[:64]


def _make_globalb() -> bytes:
    ids = _all_car_ids()
    prefix = 0x200
    data = bytearray(prefix + len(ids) * RECORD_SIZE)
    offsets = {}
    for index, car_id in enumerate(ids):
        off = prefix + index * RECORD_SIZE
        offsets[car_id] = off
        data[off:off + len(car_id)] = car_id.encode("ascii")
        data[off + 0x20:off + 0x20 + len(car_id)] = car_id.encode("ascii")
        path = f"CARS\\{car_id}\\GEOMETRY.BIN".encode("ascii")
        data[off + 0x40:off + 0x40 + len(path)] = path
    for ops in PATCH_GROUP_DATA.values():
        for car, rel, original_hex, _patched_hex in ops:
            original = bytes.fromhex(original_hex)
            off = offsets[car] + int(rel)
            data[off:off + len(original)] = original
    return bytes(data)


def _make_slus() -> bytes:
    size = max(offset + len(bytes.fromhex(original)) for offset, original, _patched in SLUS_PATCH_DATA) + 0x100
    data = bytearray(size)
    for offset, original_hex, _patched_hex in SLUS_PATCH_DATA:
        original = bytes.fromhex(original_hex)
        data[offset:offset + len(original)] = original
    return bytes(data)


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "work"
    global_dir = ws / "zzdata_extracted" / "GLOBAL"
    global_dir.mkdir(parents=True)
    archives = ws / "iso_archives"
    archives.mkdir(parents=True)
    globalb = _make_globalb()
    (global_dir / "GLOBALB.BUN").write_bytes(globalb)
    lzc = build_lzc_bytes(globalb)
    # Real HP2 LZC slots contain substantial trailing padding. Preserve a fixed
    # slot with enough headroom for the patched synthetic stream too.
    lzc = lzc + (b"\0" * 4096)
    (global_dir / "GLOBALB.LZC").write_bytes(lzc)
    (archives / "SLUS_203.62").write_bytes(_make_slus())
    return ws


def test_apply_all_mapped_options_and_restore(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    selected = list(PATCH_GROUP_DATA) + ["slus_runtime"]
    result = apply_selected_options(ws, selected, log=lambda _msg: None)
    assert result.globalb_changed_bytes > 0
    assert result.globalb_lzc_changed_bytes > 0
    assert result.slus_changed_bytes > 0
    assert result.report_path.exists()

    globalb = result.globalb_path.read_bytes()
    globalb_lzc = decompress_lzc_bytes(result.globalb_lzc_path.read_bytes())
    for group in PATCH_GROUP_DATA:
        assert analyze_globalb_group(globalb, group)["status"] == "Applied"
        assert analyze_globalb_group(globalb_lzc, group)["status"] == "Applied"
    assert result.slus_path is not None
    assert analyze_slus(result.slus_path.read_bytes())["status"] == "Applied"

    restored = restore_traffic_backups(ws, log=lambda _msg: None)
    assert len(restored) == 3
    globalb = result.globalb_path.read_bytes()
    globalb_lzc = decompress_lzc_bytes(result.globalb_lzc_path.read_bytes())
    for group in PATCH_GROUP_DATA:
        assert analyze_globalb_group(globalb, group)["status"] == "Not applied"
        assert analyze_globalb_group(globalb_lzc, group)["status"] == "Not applied"
    assert analyze_slus(result.slus_path.read_bytes())["status"] == "Not applied"


def test_apply_is_idempotent(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    selected = ["traffic_core", "large_vehicle_cameras", "slus_runtime"]
    first = apply_selected_options(ws, selected, log=lambda _msg: None)
    second = apply_selected_options(ws, selected, log=lambda _msg: None)
    assert first.globalb_changed_bytes > 0
    assert first.globalb_lzc_changed_bytes > 0
    assert first.slus_changed_bytes > 0
    assert second.globalb_changed_bytes == 0
    assert second.globalb_lzc_changed_bytes == 0
    assert second.slus_changed_bytes == 0


def test_conflicting_bytes_abort_without_write(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    path = ws / "zzdata_extracted" / "GLOBAL" / "GLOBALB.BUN"
    before = bytearray(path.read_bytes())
    # First traffic record starts at 0x200 in this synthetic file; corrupt the
    # controller field so it matches neither stock nor the mapped patch.
    before[0x200 + 0x330:0x200 + 0x337] = b"BROKEN!"
    path.write_bytes(before)
    original = path.read_bytes()
    with pytest.raises(RuntimeError):
        apply_selected_options(ws, ["traffic_core", "slus_runtime"], log=lambda _msg: None)
    assert path.read_bytes() == original


def test_traffic_core_requires_executable_patch(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    with pytest.raises(RuntimeError, match="requires the mapped SLUS"):
        apply_selected_options(ws, ["traffic_core"], log=lambda _msg: None)



def test_traffic_restore_preserves_independent_game_patches(tmp_path: Path) -> None:
    pytest.importorskip("slus_game_patches", exc_type=ModuleNotFoundError)
    from slus_game_patches import analyze_all_groups, sync_slus_patches

    ws = _workspace(tmp_path)
    slus = ws / "iso_archives" / "SLUS_203.62"

    # Expand the synthetic executable so the permanent game-patch offsets exist
    # and seed those offsets with their expected stock bytes.
    from slus_game_patches import LEGACY_CLEANUP_OPERATIONS, PATCH_GROUPS
    data = bytearray(slus.read_bytes())
    max_end = max(op.file_offset + op.size for group in PATCH_GROUPS.values() for op in group.operations)
    if len(data) < max_end + 0x100:
        data.extend(b"\0" * (max_end + 0x100 - len(data)))
    for group in PATCH_GROUPS.values():
        for op in group.operations:
            data[op.file_offset:op.file_offset + op.size] = op.original
    for op in LEGACY_CLEANUP_OPERATIONS:
        data[op.file_offset:op.file_offset + op.size] = op.original
    slus.write_bytes(data)

    apply_selected_options(ws, ["traffic_core", "slus_runtime"], log=lambda _msg: None)
    sync_slus_patches(slus, ["nitrous_all", "widescreen"], report_dir=tmp_path, log=lambda _msg: None)
    assert analyze_all_groups(slus)["nitrous_all"]["status"] == "Applied"

    restore_traffic_backups(ws, log=lambda _msg: None)
    states = analyze_all_groups(slus)
    assert states["nitrous_all"]["status"] == "Applied"
    assert states["widescreen"]["status"] == "Applied"
    assert analyze_slus(slus.read_bytes())["status"] == "Not applied"


def test_randomizer_required_patch_policy() -> None:
    from types import SimpleNamespace
    from randomizer_compatibility import (
        NFS_OPPONENT_PATCH_GROUPS,
        TRAFFIC_RANDOMIZER_PATCH_GROUPS,
        required_patch_groups_for_options,
    )

    normal = SimpleNamespace(
        randomize_eligibility=True,
        randomize_opponents=True,
        include_traffic_cars=False,
        include_nfs_editions=False,
    )
    assert required_patch_groups_for_options(normal) == ()

    traffic = SimpleNamespace(
        randomize_eligibility=True,
        randomize_opponents=False,
        include_traffic_cars=True,
        include_nfs_editions=False,
    )
    assert required_patch_groups_for_options(traffic) == TRAFFIC_RANDOMIZER_PATCH_GROUPS

    nfs_opponents = SimpleNamespace(
        randomize_eligibility=False,
        randomize_opponents=True,
        include_traffic_cars=False,
        include_nfs_editions=True,
    )
    assert required_patch_groups_for_options(nfs_opponents) == NFS_OPPONENT_PATCH_GROUPS

    nfs_player_only = SimpleNamespace(
        randomize_eligibility=True,
        randomize_opponents=False,
        include_traffic_cars=False,
        include_nfs_editions=True,
    )
    assert required_patch_groups_for_options(nfs_player_only) == ()


def test_randomizer_required_patch_transaction_applies_and_exactly_rolls_back(tmp_path: Path) -> None:
    from randomizer_compatibility import (
        TRAFFIC_RANDOMIZER_PATCH_GROUPS,
        begin_required_patch_transaction,
        inspect_required_patch_state,
    )

    ws = _workspace(tmp_path)
    before_state = inspect_required_patch_state(ws, TRAFFIC_RANDOMIZER_PATCH_GROUPS)
    assert before_state.ready is False
    assert before_state.can_apply is True

    transaction = begin_required_patch_transaction(
        ws, TRAFFIC_RANDOMIZER_PATCH_GROUPS, log=lambda _message: None
    )
    assert transaction is not None
    assert transaction.state.ready is True
    manifest = transaction.manifest_info()
    assert manifest["policy"] == "required-auto-apply"
    assert manifest["ready_after"] is True
    assert manifest["groups"] == list(TRAFFIC_RANDOMIZER_PATCH_GROUPS)

    transaction.rollback(log=lambda _message: None)
    for path, original in transaction.snapshots.items():
        assert path.read_bytes() == original
    restored = inspect_required_patch_state(ws, TRAFFIC_RANDOMIZER_PATCH_GROUPS)
    assert restored.ready is False
    assert restored.can_apply is True
