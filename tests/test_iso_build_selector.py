from pathlib import Path

import pytest

from main import choose_iso_build_plan


def _write_changed_pair(root: Path, name: str, old: bytes, new: bytes) -> None:
    current = root / name
    current.parent.mkdir(parents=True, exist_ok=True)
    current.write_bytes(new)
    Path(str(current) + ".bak").write_bytes(old)


def test_auto_iso_plan_uses_quick_mode_for_same_size_changes(tmp_path: Path) -> None:
    extracted = tmp_path / "zzdata_extracted"
    archives = tmp_path / "iso_archives"
    archives.mkdir()
    _write_changed_pair(extracted, "GLOBAL/GLOBALB.BUN", b"A" * 32, b"B" * 32)

    plan = choose_iso_build_plan(extracted, archives)

    assert plan.mode == "same_size"
    assert plan.requires_archive_rebuild is False
    assert len(plan.changed_files) == 1
    assert plan.size_changes == ()


@pytest.mark.parametrize("new_size", [12, 80])
def test_auto_iso_plan_rebuilds_for_smaller_or_larger_archive_entries(
    tmp_path: Path,
    new_size: int,
) -> None:
    extracted = tmp_path / "zzdata_extracted"
    archives = tmp_path / "iso_archives"
    archives.mkdir()
    _write_changed_pair(
        extracted,
        "CARS/OPEL/GEOMETRY.BIN",
        b"A" * 40,
        b"B" * new_size,
    )

    plan = choose_iso_build_plan(extracted, archives)

    assert plan.mode == "rebuild"
    assert plan.requires_archive_rebuild is True
    assert len(plan.size_changes) == 1
    assert "GEOMETRY.BIN" in plan.size_changes[0]


def test_auto_iso_plan_accepts_same_size_slus_edit(tmp_path: Path) -> None:
    extracted = tmp_path / "zzdata_extracted"
    extracted.mkdir()
    archives = tmp_path / "iso_archives"
    archives.mkdir()
    slus = archives / "SLUS_203.62"
    slus.write_bytes(b"PATCHED!")
    Path(str(slus) + ".bak").write_bytes(b"ORIGINAL")

    plan = choose_iso_build_plan(extracted, archives)

    assert plan.mode == "same_size"
    assert plan.slus_changed is True


def test_auto_iso_plan_rejects_resized_slus(tmp_path: Path) -> None:
    extracted = tmp_path / "zzdata_extracted"
    extracted.mkdir()
    archives = tmp_path / "iso_archives"
    archives.mkdir()
    slus = archives / "SLUS_203.62"
    slus.write_bytes(b"LONGER-PATCH")
    Path(str(slus) + ".bak").write_bytes(b"STOCK")

    with pytest.raises(RuntimeError, match="SLUS_203.62 changed size"):
        choose_iso_build_plan(extracted, archives)


def test_primary_ui_exposes_one_iso_build_action() -> None:
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    bar = (Path(__file__).resolve().parents[1] / "scripts" / "direct_workbench.py").read_text(encoding="utf-8")
    assert 'self.build_iso_bar()' in source
    assert 'text="Save ISO   Ctrl+S", command=self.create_iso' in bar
    assert 'text="Save ISO As…", command=lambda: self.create_iso(save_as=True)' in bar
    assert 'command=self.unpack_zzdata' not in bar
    assert 'text="4. Create / Update FAST TEST ISO"' not in source
    assert 'text="5. Full Verified ISO' not in source
    assert 'text="6. Experimental Growing ZZDATA ISO"' not in source
