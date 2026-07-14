#!/usr/bin/env python3
"""Required runtime compatibility patches for Championship randomizer cars.

The Championship randomizer can write traffic-car and NFS Edition car IDs into
FRONTB.  Those IDs are not fully usable in every runtime role on a clean game:
traffic cars need the reconstructed playable-traffic GLOBALB/SLUS changes, and
NFS Edition AI opponents need the mapped opponent-eligibility changes.

This module turns those dependencies into a transactional requirement.  It is
kept separate from the Tk dialog so backend tests and future command-line tools
can use exactly the same policy.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from ea_comp_lzc import decompress_lzc_bytes
from traffic_unlocker import (
    PatchResult,
    analyze_globalb_group,
    analyze_slus,
    apply_selected_options,
    find_workspace_files,
)

# Traffic cars can include the BUS and the other large service vehicles.  The
# camera and BUS handling fixes are therefore part of the required randomizer
# bundle instead of optional recommendations.  Unused traffic spawns and unused
# skins are unrelated to selecting these cars in Championship and are not
# forced.
TRAFFIC_RANDOMIZER_PATCH_GROUPS: Tuple[str, ...] = (
    "traffic_core",
    "large_vehicle_cameras",
    "bus_handling",
    "slus_runtime",
)
NFS_OPPONENT_PATCH_GROUPS: Tuple[str, ...] = ("nfs_edition_opponents",)

PATCH_LABELS: Mapping[str, str] = {
    "traffic_core": "Playable traffic-car records",
    "large_vehicle_cameras": "Large-vehicle camera fixes",
    "bus_handling": "BUS handling fix",
    "slus_runtime": "Required traffic executable patch",
    "nfs_edition_opponents": "NFS Edition opponent compatibility",
}


@dataclass(frozen=True)
class CompatibilityPatchState:
    workspace: str
    required_groups: Tuple[str, ...]
    group_states: Mapping[str, str]
    ready: bool
    can_apply: bool
    summary: str


@dataclass
class CompatibilityPatchTransaction:
    workspace: Path
    required_groups: Tuple[str, ...]
    snapshots: Dict[Path, bytes]
    result: PatchResult
    state: CompatibilityPatchState
    _rolled_back: bool = False

    def rollback(self, log: Callable[[str], None] = print) -> None:
        """Restore the exact pre-transaction files.

        This is intentionally not the regular traffic-patch restore command:
        the workspace may already have some required patches installed or may
        contain unrelated GLOBALB/SLUS edits.  Exact snapshots preserve that
        pre-existing state if the subsequent FRONTB randomizer save fails.
        """
        if self._rolled_back:
            return
        for path, data in self.snapshots.items():
            path.write_bytes(data)
            if path.read_bytes() != data:
                raise RuntimeError(f"Failed to restore compatibility-patch transaction file: {path}")
            log(f"Rolled back required randomizer compatibility file: {path}")
        self._rolled_back = True

    def manifest_info(self) -> dict:
        return {
            "policy": "required-auto-apply",
            "groups": list(self.required_groups),
            "labels": [PATCH_LABELS.get(group, group) for group in self.required_groups],
            "state_after": dict(self.state.group_states),
            "ready_after": self.state.ready,
            "globalb_bun_changed_bytes": self.result.globalb_changed_bytes,
            "globalb_lzc_changed_unpacked_bytes": self.result.globalb_lzc_changed_bytes,
            "slus_changed_bytes": self.result.slus_changed_bytes,
            "report_path": str(self.result.report_path),
            "files": {
                "GLOBALB.BUN": str(self.result.globalb_path),
                "GLOBALB.LZC": str(self.result.globalb_lzc_path),
                "SLUS_203.62": str(self.result.slus_path) if self.result.slus_path else "",
            },
        }


def required_patch_groups_for_options(options) -> Tuple[str, ...]:
    """Return forced patch groups for a randomizer option object.

    The function intentionally uses attribute access rather than importing the
    randomizer dataclass, avoiding a circular dependency and allowing tests or
    future callers to provide any compatible options object.
    """
    groups = []
    roster_changes = bool(
        getattr(options, "randomize_eligibility", False)
        or getattr(options, "randomize_opponents", False)
    )
    if roster_changes and bool(getattr(options, "include_traffic_cars", False)):
        groups.extend(TRAFFIC_RANDOMIZER_PATCH_GROUPS)
    if (
        bool(getattr(options, "randomize_opponents", False))
        and bool(getattr(options, "include_nfs_editions", False))
    ):
        groups.extend(NFS_OPPONENT_PATCH_GROUPS)
    # Stable order and no duplicates.
    return tuple(dict.fromkeys(groups))


def derive_workspace_from_frontb(path: Optional[Path]) -> Optional[Path]:
    if not path:
        return None
    resolved = Path(path).expanduser().resolve(strict=False)
    for candidate in (resolved.parent, *resolved.parents):
        if candidate.name.lower() == "zzdata_extracted":
            return candidate.parent
    # Accept an explicitly supplied workspace path as a convenience.
    for candidate in (resolved, resolved.parent):
        if (candidate / "zzdata_extracted").is_dir():
            return candidate
    return None


def _group_state(bun_data: bytes, lzc_data: bytes, group: str) -> str:
    bun = str(analyze_globalb_group(bun_data, group)["status"])
    lzc = str(analyze_globalb_group(lzc_data, group)["status"])
    if bun == "Applied" and lzc == "Applied":
        return "Applied"
    if bun == "Not applied" and lzc == "Not applied":
        return "Not applied"
    if "Conflict" in {bun, lzc}:
        return f"Conflict (BUN={bun}, LZC={lzc})"
    return f"Partial (BUN={bun}, LZC={lzc})"


def inspect_required_patch_state(
    workspace: Path,
    required_groups: Sequence[str],
) -> CompatibilityPatchState:
    groups = tuple(dict.fromkeys(required_groups))
    if not groups:
        return CompatibilityPatchState(
            workspace=str(Path(workspace)),
            required_groups=(),
            group_states={},
            ready=True,
            can_apply=True,
            summary="No special-car compatibility patches are required for these options.",
        )
    try:
        bun_path, lzc_path, slus_path = find_workspace_files(Path(workspace))
        bun_data = bun_path.read_bytes()
        lzc_data = decompress_lzc_bytes(lzc_path.read_bytes())
        states: Dict[str, str] = {}
        for group in groups:
            if group == "slus_runtime":
                if slus_path is None or not slus_path.is_file():
                    states[group] = "Missing SLUS_203.62"
                else:
                    states[group] = str(analyze_slus(slus_path.read_bytes())["status"])
            else:
                states[group] = _group_state(bun_data, lzc_data, group)
    except Exception as exc:
        return CompatibilityPatchState(
            workspace=str(Path(workspace)),
            required_groups=groups,
            group_states={},
            ready=False,
            can_apply=False,
            summary=f"Required compatibility files are unavailable: {exc}",
        )

    ready = all(state == "Applied" for state in states.values())
    blocked = any("Conflict" in state or "Missing" in state for state in states.values())
    labels = ", ".join(PATCH_LABELS.get(group, group) for group in groups)
    if ready:
        summary = f"Required compatibility bundle is already installed: {labels}."
    elif blocked:
        detail = "; ".join(f"{PATCH_LABELS.get(group, group)}={state}" for group, state in states.items())
        summary = f"Required compatibility bundle cannot be applied until conflicts are fixed: {detail}."
    else:
        summary = f"Required compatibility bundle will be installed automatically when the campaign is applied: {labels}."
    return CompatibilityPatchState(
        workspace=str(Path(workspace)),
        required_groups=groups,
        group_states=states,
        ready=ready,
        can_apply=not blocked,
        summary=summary,
    )


def _snapshot_required_files(workspace: Path, groups: Sequence[str]) -> Dict[Path, bytes]:
    bun_path, lzc_path, slus_path = find_workspace_files(workspace)
    snapshots = {bun_path: bun_path.read_bytes(), lzc_path: lzc_path.read_bytes()}
    if "slus_runtime" in groups:
        if slus_path is None or not slus_path.is_file():
            raise RuntimeError("SLUS_203.62 is required. Run Extract ISO archives before applying this randomizer.")
        snapshots[slus_path] = slus_path.read_bytes()
    return snapshots


def begin_required_patch_transaction(
    workspace: Path,
    required_groups: Sequence[str],
    log: Callable[[str], None] = print,
) -> Optional[CompatibilityPatchTransaction]:
    groups = tuple(dict.fromkeys(required_groups))
    if not groups:
        return None
    workspace = Path(workspace)
    before = inspect_required_patch_state(workspace, groups)
    if not before.can_apply:
        raise RuntimeError(before.summary)
    snapshots = _snapshot_required_files(workspace, groups)
    try:
        result = apply_selected_options(workspace, groups, log=log)
        after = inspect_required_patch_state(workspace, groups)
        if not after.ready:
            raise RuntimeError("Required randomizer compatibility patch verification failed: " + after.summary)
    except Exception:
        for path, data in snapshots.items():
            path.write_bytes(data)
        raise
    return CompatibilityPatchTransaction(
        workspace=workspace,
        required_groups=groups,
        snapshots=snapshots,
        result=result,
        state=after,
    )


__all__ = [
    "CompatibilityPatchState",
    "CompatibilityPatchTransaction",
    "NFS_OPPONENT_PATCH_GROUPS",
    "PATCH_LABELS",
    "TRAFFIC_RANDOMIZER_PATCH_GROUPS",
    "begin_required_patch_transaction",
    "derive_workspace_from_frontb",
    "inspect_required_patch_state",
    "required_patch_groups_for_options",
]
