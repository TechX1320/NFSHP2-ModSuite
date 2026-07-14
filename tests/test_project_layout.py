from pathlib import Path


def test_only_main_python_file_is_in_suite_root() -> None:
    root = Path(__file__).resolve().parents[1]
    root_python_files = sorted(path.name for path in root.glob("*.py"))
    assert root_python_files == ["main.py"]


def test_application_modules_live_in_scripts_folder() -> None:
    root = Path(__file__).resolve().parents[1]
    scripts = root / "scripts"
    expected = {
        "car_assembly.py",
        "car_geometry.py",
        "ea_comp_lzc.py",
        "hp2_mesh.py",
        "hp2_obj_import.py",
        "hp2_tpk.py",
        "texture_editor.py",
        "track_extractor.py",
        "track_splines.py",
        "traffic_unlocker.py",
        "unknown_recovery.py",
        "championship_explorer.py",
        "championship_event_probe.py",
        "championship_race_editor.py",
    }
    assert expected.issubset({path.name for path in scripts.glob("*.py")})
