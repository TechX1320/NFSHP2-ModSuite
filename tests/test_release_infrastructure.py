from __future__ import annotations

import pytest

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import app_metadata
import app_paths
import main
from traffic_unlocker import ARCHIVED_CAMERA_PATCH_KEYS, PUBLIC_SLUS_GAME_PATCH_ORDER


def test_authoritative_version_is_beta_release() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+-beta\.\d+", app_metadata.APP_VERSION)
    assert app_metadata.APP_VERSION in app_metadata.APP_NAME
    assert main.APP_VERSION == app_metadata.APP_VERSION
    assert main.APP_NAME == app_metadata.APP_NAME




def test_cli_version_uses_authoritative_version() -> None:
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "main.py"), "--version"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    assert app_metadata.APP_VERSION in result.stdout




def test_release_self_check_runs_without_gui(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["NFSHP2_MOD_SUITE_HOME"] = str(tmp_path / "appdata")
    result = subprocess.run(
        [sys.executable, str(root / "main.py"), "--release-self-check"],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(result.stdout)
    assert payload["version"] == app_metadata.APP_VERSION
    assert payload["patch_registry"] is main.HAS_SLUS_CATALOG
    assert payload["user_guide"] is True
    assert payload["settings_parent_writable"] is True
    assert payload["py7zr"] is True


def test_resource_root_supports_pyinstaller_meipass(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert app_paths.resource_root() == tmp_path.resolve()


def test_settings_round_trip_uses_override_and_atomic_replace(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NFSHP2_MOD_SUITE_HOME", str(tmp_path / "appdata"))
    reloaded = importlib.reload(app_paths)
    try:
        reloaded.save_settings({"nfs_unpacker": "C:/Tools/NFS.Unpacker.exe", "value": 7})
        settings, migrated = reloaded.load_settings()
        assert settings["value"] == 7
        assert migrated is False
        assert reloaded.SETTINGS_FILE.parent == (tmp_path / "appdata")
        assert not list(reloaded.SETTINGS_FILE.parent.glob("*.tmp"))
    finally:
        monkeypatch.delenv("NFSHP2_MOD_SUITE_HOME", raising=False)
        importlib.reload(app_paths)


def test_missing_external_tool_returns_none_without_machine_paths(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(main, "tool_search_roots", lambda: (tmp_path,))
    monkeypatch.setattr(main.shutil, "which", lambda _name: None)
    assert main.find_tool_in_path(["NFS.Unpacker.exe"]) is None


def test_failed_camera_experiments_are_not_public_release_options() -> None:
    PATCH_GROUPS = pytest.importorskip("slus_game_patches", exc_type=ModuleNotFoundError).PATCH_GROUPS
    assert ARCHIVED_CAMERA_PATCH_KEYS == {"developer_camera_cycle", "debug_menu_camera_cycle"}
    assert ARCHIVED_CAMERA_PATCH_KEYS.isdisjoint(PUBLIC_SLUS_GAME_PATCH_ORDER)
    assert "developer_debug_menu" in PUBLIC_SLUS_GAME_PATCH_ORDER
    assert "reset_car_to_l3" in PUBLIC_SLUS_GAME_PATCH_ORDER
    assert PATCH_GROUPS["developer_debug_menu"].verification_status == "PCSX2 Confirmed"
    assert PATCH_GROUPS["reset_car_to_l3"].verification_status == "PCSX2 Confirmed"


def test_windows_build_files_reference_authoritative_version_source() -> None:
    root = Path(__file__).resolve().parents[1]
    spec = (root / "packaging" / "NFSHP2-Mod-Suite.spec").read_text(encoding="utf-8")
    build = (root / "build_windows.bat").read_text(encoding="utf-8")
    assert "app_metadata" in spec
    assert "NFSHP2-Mod-Suite.spec" in build
    assert "smoke_packaged_app.py" in build
    assert "main.py" in spec


def test_release_repo_does_not_bundle_external_executables() -> None:
    root = Path(__file__).resolve().parents[1]
    assert not list(root.rglob("*.exe"))
