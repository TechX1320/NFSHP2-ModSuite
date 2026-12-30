"""Run desktop scenarios in independent interpreters, as the launcher does.

Creating several Tk roots in one Windows process can prevent a later Tcl
interpreter from reloading init.tcl. Each scenario gets its own root, temp
directory and monkeypatch lifetime. A failure or timeout fails the test.
"""
from importlib import import_module
from pathlib import Path
import subprocess
import sys


def run_scenario(scenario, tmp_path):
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-m", "tests.tk_smoke",
                    scenario.__module__, scenario.__name__, str(tmp_path)],
                   cwd=root, check=True, timeout=120)


if __name__ == "__main__":
    import pytest
    from tests.conftest import SCRIPTS_DIR

    assert str(SCRIPTS_DIR) in sys.path
    module, name, folder = sys.argv[1:]
    exercise = getattr(import_module(module), name)
    with pytest.MonkeyPatch.context() as patch:
        exercise(Path(folder), patch)
