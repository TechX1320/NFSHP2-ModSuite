from pathlib import Path

from main import find_workspace_extracted_root, normalize_workspace_selection


def test_workspace_selection_accepts_root_extracted_and_inner_zzdata(tmp_path: Path):
    workspace = tmp_path / "MyISO_work"
    extracted = workspace / "zzdata_extracted"
    zzdata = extracted / "ZZDATA"
    car_dir = zzdata / "CARS" / "DIABLO"
    car_dir.mkdir(parents=True)

    assert normalize_workspace_selection(workspace) == workspace.resolve()
    assert normalize_workspace_selection(extracted) == workspace.resolve()
    assert normalize_workspace_selection(zzdata) == workspace.resolve()
    assert normalize_workspace_selection(car_dir) == workspace.resolve()


def test_find_workspace_extracted_root_reuses_existing_tree(tmp_path: Path):
    workspace = tmp_path / "Existing_work"
    extracted = workspace / "zzdata_extracted"
    (extracted / "ZZDATA" / "FRONTEND").mkdir(parents=True)

    assert find_workspace_extracted_root(workspace) == extracted.resolve()
    assert find_workspace_extracted_root(extracted) == extracted.resolve()


def test_find_workspace_extracted_root_supports_legacy_flat_tree(tmp_path: Path):
    flat = tmp_path / "legacy_extract"
    (flat / "GLOBAL").mkdir(parents=True)
    (flat / "CARS").mkdir()

    assert find_workspace_extracted_root(flat) == flat.resolve()
