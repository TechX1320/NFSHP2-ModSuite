"""Resource and writable-path helpers for source and packaged execution."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from app_metadata import PACKAGE_BASENAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Return the read-only application resource root.

    PyInstaller exposes bundled data through ``sys._MEIPASS``. Source runs use
    the project directory containing ``main.py``.
    """

    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle).resolve()
    return Path(__file__).resolve().parent.parent


def user_data_root() -> Path:
    """Return a writable per-user application directory."""

    override = os.environ.get("NFSHP2_MOD_SUITE_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve(strict=False)

    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / PACKAGE_BASENAME


RESOURCE_ROOT = resource_root()
USER_DATA_ROOT = user_data_root()
SETTINGS_FILE = USER_DATA_ROOT / "settings.json"
WORKSPACE_DIR = USER_DATA_ROOT / "workspaces"
LOG_DIR = USER_DATA_ROOT / "logs"
USER_TOOLS_DIR = USER_DATA_ROOT / "tools"
BUNDLED_TOOLS_DIR = RESOURCE_ROOT / "tools"
LEGACY_SETTINGS_FILE = RESOURCE_ROOT / "settings.json"
LEGACY_WORKSPACE_DIR = RESOURCE_ROOT / "workspace"


def ensure_user_directories() -> None:
    for path in (USER_DATA_ROOT, WORKSPACE_DIR, LOG_DIR, USER_TOOLS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def load_settings() -> tuple[dict[str, Any], bool]:
    """Load settings and migrate an old source-tree settings file once.

    Returns ``(settings, migrated)``. A malformed file is ignored safely; the
    caller can report that condition in its normal session log.
    """

    ensure_user_directories()
    for candidate, migrated in ((SETTINGS_FILE, False), (LEGACY_SETTINGS_FILE, True)):
        if not candidate.is_file():
            continue
        try:
            value = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            if migrated:
                value.setdefault("migrated_from_legacy_settings", str(candidate))
            return value, migrated
    return {}, False


def save_settings(settings: dict[str, Any]) -> None:
    """Atomically save settings in the writable user-data directory."""

    ensure_user_directories()
    fd, temp_name = tempfile.mkstemp(prefix="settings_", suffix=".json.tmp", dir=SETTINGS_FILE.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(settings, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, SETTINGS_FILE)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def tool_search_roots() -> tuple[Path, ...]:
    """Search user-installed tools first, then optional bundled resources."""

    return USER_TOOLS_DIR, BUNDLED_TOOLS_DIR, RESOURCE_ROOT
