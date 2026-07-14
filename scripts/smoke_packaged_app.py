#!/usr/bin/env python3
"""Smoke-test a PyInstaller one-folder build from an unrelated directory."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app_metadata import APP_VERSION, PACKAGE_BASENAME


def _run(command: list[str], *, env: dict[str, str], cwd: Path, timeout: int = 45) -> None:
    result = subprocess.run(command, cwd=cwd, env=env, timeout=timeout, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"Command failed with exit code {result.returncode}: {command}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True, help="PyInstaller one-folder output")
    parser.add_argument("--xvfb", action="store_true", help="Prefix GUI launch with xvfb-run -a")
    args = parser.parse_args()

    dist = args.dist.resolve()
    executable = dist / (f"{PACKAGE_BASENAME}.exe" if os.name == "nt" else PACKAGE_BASENAME)
    if not executable.is_file():
        raise FileNotFoundError(f"Packaged executable not found: {executable}")
    if args.xvfb and shutil.which("xvfb-run") is None:
        raise RuntimeError("--xvfb was requested, but xvfb-run is unavailable")

    with tempfile.TemporaryDirectory(prefix="nfshp2_packaged_smoke_") as temp_name:
        temp = Path(temp_name)
        appdata = temp / "appdata"
        launch_dir = temp / "unrelated-launch-directory"
        launch_dir.mkdir(parents=True)

        env = dict(os.environ)
        env["NFSHP2_MOD_SUITE_HOME"] = str(appdata)

        _run([str(executable), "--release-self-check"], env=env, cwd=launch_dir)

        gui_env = dict(env)
        gui_env.update(
            {
                "NFSHP2_SMOKE_TEST_SAVE_SETTINGS": "1",
                "NFSHP2_SMOKE_TEST_OPEN_PATCHES": "1",
                "NFSHP2_SMOKE_TEST_EXIT_MS": "1800",
            }
        )
        command = [str(executable)]
        if args.xvfb:
            command = ["xvfb-run", "-a", *command]
        _run(command, env=gui_env, cwd=launch_dir)

        settings_path = appdata / "settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if settings.get("release_smoke_test_version") != APP_VERSION:
            raise RuntimeError("Packaged settings persistence check failed")
        logs = sorted((appdata / "logs").glob("session_*.log"))
        if not logs:
            raise RuntimeError("Packaged application did not create a session log")

    print("PACKAGED_SMOKE_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
