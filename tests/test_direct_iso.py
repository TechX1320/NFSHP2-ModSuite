import os
import struct

import pytest

from direct_iso import DirectISO, SLUS
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from globalb_pair import save_synchronized_globalb_pair
from iso9660_tail_growth import PrimaryIso9660, align_up
from tests.test_growing_zzdata import _make_hp2_like_tail_iso
from zzdata_index import nfs_filename_hash, normalize_archive_path

RAW = "GLOBAL/GLOBALB.BUN"
COMP = "GLOBAL/GLOBALB.LZC"
TEX = "CARS/OPEL/TEXTURES.BIN"
HIDDEN = "TEST/NOTNAMED.BIN"
DATA = b"CARS\\OPEL\\GEOMETRY.BIN\x00" + b"abc" * 150


def image(path, rows):
    index = bytearray()
    archive = bytearray(2048)
    for name, payload in rows:
        index.extend(struct.pack("<IIi", nfs_filename_hash(normalize_archive_path(name)),
                                 len(archive) // 2048, len(payload)))
        archive.extend(payload.ljust(align_up(len(payload)), b"\x00"))
    _make_hp2_like_tail_iso(path, index, archive, slus=b"S"*3000, system_cnf=b"BOOT")
    return path


@pytest.fixture
def project(tmp_path):
    source = image(tmp_path / "stock.iso", [(RAW, DATA), (COMP, build_lzc_bytes(DATA)),
                                           (TEX, b"one"), (HIDDEN, b"hidden"), (TEX, b"one")])
    return DirectISO(source, tmp_path / "cache")


def test_direct_open_pair_and_resume(project, tmp_path):
    assert not list(project.root.rglob("*"))
    assert HIDDEN not in project.files
    raw = project.stage(RAW)
    assert raw.read_bytes() == DATA
    assert not project.path(TEX).exists()
    assert not list(tmp_path.rglob("ZZDATA.BIN"))
    update = DATA[:-2] + b"xx"
    save_synchronized_globalb_pair(update, raw)
    reopened = DirectISO(project.source, tmp_path / "cache")
    assert reopened.stage(RAW).read_bytes() == update
    output = tmp_path / "working.iso"
    result = reopened.build(output)
    assert set(result.files) == {RAW, COMP}
    check = DirectISO(output, tmp_path / "verify")
    assert check.original(RAW) == decompress_lzc_bytes(check.original(COMP)) == update


def test_mirrors_reuse_undo_and_slus(project, tmp_path, monkeypatch):
    original = project.source.read_bytes()
    path = project.stage(TEX)
    path.write_bytes(b"two")
    out = tmp_path / "mine.iso"
    assert project.build(out).mode == "Fresh copy"
    assert DirectISO(out, tmp_path / "read").original(TEX) == b"two"
    monkeypatch.setattr("direct_iso.shutil.copyfile", lambda *a: pytest.fail("unexpected full copy"))
    assert project.build(out).written == 0
    path.write_bytes(b"567")
    assert project.build(out).written == 6
    path.write_bytes(b"longer in same sector")
    exe = project.stage(SLUS)
    exe.write_bytes(b"T"*3000)
    assert project.build(out).mode == "Incremental"
    check = DirectISO(out, tmp_path / "read")
    assert check.original(TEX) == path.read_bytes()
    assert check.original(SLUS) == b"T"*3000
    path.write_bytes(b"x")
    project.build(out)
    assert DirectISO(out, tmp_path / "read").original(TEX) == b"x"
    path.write_bytes(b"one")
    exe.write_bytes(b"S"*3000)
    project.build(out)
    assert out.read_bytes() == project.source.read_bytes() == original


def test_stream_growth_preserves_unknown_and_tail(project, tmp_path):
    original = project.source.read_bytes()
    out = tmp_path / "working.iso"
    project.stage(TEX).write_bytes(b"x"*5001)
    project.stage(SLUS).write_bytes(b"Y"*3000)
    assert project.build(out).mode == "Resized"
    check = DirectISO(out, tmp_path / "read", [HIDDEN])
    assert check.original(TEX) == b"x"*5001
    assert check.original(HIDDEN) == b"hidden"
    assert check.original(SLUS) == b"Y"*3000
    assert check.original(RAW) == DATA
    with PrimaryIso9660(out) as iso:
        config = iso.find("SYSTEM.CNF")
        assert out.read_bytes()[config.offset:config.offset+4] == b"BOOT"
    assert project.source.read_bytes() == original
    assert not list(tmp_path.rglob("ZZDATA.BIN"))
    project.path(TEX).write_bytes(b"one")
    project.path(SLUS).write_bytes(b"S"*3000)
    project.build(out)
    assert out.read_bytes() == original


def test_refuses_bad_pair_source_alias_and_stale_outputs(project, tmp_path):
    out = tmp_path / "working.iso"
    with pytest.raises(ValueError, match="No saved edits"):
        project.build(out)
    project.stage(RAW).write_bytes(b"broken")
    with pytest.raises(ValueError, match="disagree"):
        project.build(out)
    assert not out.exists()
    project.path(RAW).write_bytes(DATA)
    project.stage(TEX).write_bytes(b"new")
    with pytest.raises(ValueError, match="separate"):
        project.build(project.source, overwrite=True)
    os.link(project.source, out)
    with pytest.raises(ValueError, match="separate"):
        project.build(out, overwrite=True)
    out.unlink()
    project = DirectISO(project.source, tmp_path / "cache")  # hard-link creation changes inode ctime
    project.stage(TEX).write_bytes(b"new")
    project.build(out)
    out.write_bytes(b"external")
    with pytest.raises(ValueError, match="externally"):
        project.build(out)
    assert out.read_bytes() == b"external"
    project.source.write_bytes(b"replaced")
    with pytest.raises(RuntimeError, match="Source ISO changed"):
        project.stage(TEX)


def test_rollback_on_failed_incremental_flush(project, tmp_path, monkeypatch):
    out = tmp_path / "working.iso"
    path = project.stage(TEX)
    path.write_bytes(b"two")
    project.build(out)
    previous = out.read_bytes()
    path.write_bytes(b"new")
    real = os.fsync
    def fail_once(fd):
        monkeypatch.setattr(os, "fsync", real)
        raise OSError("injected failure")
    monkeypatch.setattr(os, "fsync", fail_once)
    with pytest.raises(OSError, match="injected"):
        project.build(out)
    assert out.read_bytes() == previous


def test_nonidentical_mirrors_rejected(tmp_path):
    source = image(tmp_path / "source.iso", [(TEX, b"x"), (TEX, b"y")])
    with pytest.raises(ValueError, match="mirrors"):
        DirectISO(source, tmp_path / "cache").stage(TEX)


def test_optional_names_restricted_to_relative_archive_paths(tmp_path):
    source = image(tmp_path / "source.iso", [(HIDDEN, b"x"), ("BAD/CON.BIN", b"y")])
    direct = DirectISO(source, tmp_path / "cache", ["../BAD.TXT", "/abc.bin", "BAD/CON.BIN",
                                                   "zzdata\\test\\notnamed.bin", "C:\\outside.bin"])
    assert set(direct.files) == {HIDDEN}


def test_sparse_report_and_optional_paths_survive_restart(project, tmp_path):
    import json
    disc = DirectISO(project.source, tmp_path / "cache", [HIDDEN])
    disc.stage(HIDDEN).write_bytes(b"edited")
    reopened = DirectISO(project.source, tmp_path / "cache")
    assert reopened.changes()[HIDDEN] == b"edited"
    report = reopened.report()
    assert len(report["records"]) == 5
    assert report["resolved_paths"] == 4
    assert str(tmp_path) not in json.dumps(report)
    assert "edited" not in json.dumps(report)


def test_changed_sector_only_and_no_full_archive(project, tmp_path):
    path = project.stage(TEX)
    second = tmp_path / "cartest.iso"
    image(second, [(TEX, b"a" * 32768)])
    disc = DirectISO(second, tmp_path / "cache")
    staged = disc.stage(TEX)
    staged.write_bytes(b"Z" + b"a" * 32767)
    output = tmp_path / "built.iso"
    disc.build(output)
    staged.write_bytes(b"Y" + b"a" * 32767)
    assert disc.build(output).written == 2048
    assert path.read_bytes() == b"one"


def test_workbench_browser_opens_pair_on_demand(project, tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    import main
    import direct_workbench
    monkeypatch.setattr(direct_workbench, "WORKSPACE_DIR", tmp_path / "gui")
    ui = MagicMock()
    ui.settings = {}
    ui.saving_iso = False
    ui._filename_list.return_value = ()
    ui.refresh_supported_files.side_effect = lambda: main.WorkbenchApp.refresh_supported_files(ui)
    ui.find_extracted_root.return_value = None
    main.WorkbenchApp.open_iso(ui, project.source)
    assert ui.settings["direct_mode"] and not ui.direct.path(COMP).exists()
    entries = {path.name: (tag, path, rel) for tag, path, rel in ui.supported_files_cache}
    ui.supported_tree.selection.return_value = ("item",)
    ui.supported_tree_paths = {"item": entries["GLOBALB.LZC"]}
    ui.main_notebook.select.return_value = str(ui.globalb_tab)
    main.WorkbenchApp.open_selected_supported_file(ui)
    ui.globalb_editor.open_path.assert_called_once_with(ui.direct.path(COMP))
    assert ui.direct.path(RAW).read_bytes() == DATA
    assert not ui.direct.path(TEX).exists()


def test_bundle_editor_saves_both_companions(tmp_path):
    from types import SimpleNamespace
    from main import GenericBundleEditorFrame
    raw = tmp_path / "FRONTB.BUN"
    lzc = raw.with_suffix(".LZC")
    raw.write_bytes(DATA)
    lzc.write_bytes(build_lzc_bytes(DATA))
    edited = DATA[:-3] + b"xyz"
    editor = SimpleNamespace(file_path=lzc, data=edited, log=print, on_saved=None)
    GenericBundleEditorFrame.save_replace_source(editor)
    assert raw.read_bytes() == decompress_lzc_bytes(lzc.read_bytes()) == edited


def _synthetic_car():
    import main
    car = bytearray(main.RECORD_SIZE)
    for offset, value in [(0, "OPEL"), (32, "OPEL"), (64, "CARS\\OPEL\\GEOMETRY.BIN"),
                          (96, "CARS\\OPEL\\GEOMETRY.LZC"), (192, "Opel")]:
        main.write_c_string(car, offset, 32, value)
    car[19] = 77
    main.write_f32(car, 0x298, 3.4)
    main.write_f32(car, 0x29C, 2.12345678)
    return car


def test_one_ratio_edit_preserves_other_float_precision_and_string_padding():
    from unittest.mock import MagicMock
    import main
    editor = MagicMock()
    original = _synthetic_car()
    editor.data = bytearray(original)
    editor.records = main.detect_car_records(original)
    editor.current_index = 0
    editor.vars = {}
    for spec in main.FIELD_SPECS:
        var = editor.vars[spec.key] = MagicMock()
        if spec.kind == "str":
            var.get.return_value = main.read_c_string(original, spec.rel_offset, spec.max_len)
        elif spec.kind == "f32":
            var.get.return_value = f"{main.read_f32(original, spec.rel_offset):.6g}"
        else:
            var.get.return_value = "0"
    editor.vars["gear_1"].get.return_value = "3.8"
    assert main.GlobalBEditorFrame.apply_current_edits(editor)
    main.write_f32(original, 0x298, 3.8)
    assert editor.data == original


@pytest.mark.skipif(not (os.getenv("RUN_TK_UI_TESTS") == "1" or
                         (os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true")),
                    reason="needs Tk display or hosted Windows runner")
def test_windows_direct_editor_to_iso(tmp_path):
    from tests.tk_smoke import run_scenario
    run_scenario(_exercise_editor, tmp_path)


def _exercise_editor(tmp_path, monkeypatch):
    """Run real Tk widgets, the editor worker and both build modes in isolated settings."""
    import main
    import direct_workbench
    import time
    errors = []
    for method in ("showerror", "showwarning"):
        monkeypatch.setattr(main.messagebox, method, lambda *args, **kwargs: errors.append(args))
    monkeypatch.setattr(main.messagebox, "showinfo", lambda *args, **kwargs: None)
    monkeypatch.setattr(main.WorkbenchApp, "load_settings", lambda self: {})
    monkeypatch.setattr(main.WorkbenchApp, "save_settings", lambda self: None)
    monkeypatch.setattr(direct_workbench, "WORKSPACE_DIR", tmp_path / "gui")
    raw = bytes(_synthetic_car())
    source = image(tmp_path / "clean.iso", [(RAW, raw), (COMP, build_lzc_bytes(raw))])
    stock = source.read_bytes()
    out = tmp_path / "working.iso"
    monkeypatch.setattr(main.filedialog, "asksaveasfilename", lambda **kwargs: str(out))
    app = main.WorkbenchApp()

    def pump_until(condition):
        deadline = time.monotonic() + 20
        def poll():
            if errors or condition() or time.monotonic() > deadline:
                app.quit()
            else:
                app.after(25, poll)
        app.after(25, poll)
        app.mainloop()
        assert not errors
        assert condition(), app.log_lines[-5:]

    try:
        app.geometry("1366x768")
        app.update()
        app.open_iso(source)
        app.update()
        assert not errors
        item = next(k for k, v in app.supported_tree_paths.items() if v[2].name == "GLOBALB.LZC")
        app.supported_tree.selection_set(item)
        app.open_selected_supported_file()
        app.update()
        assert not errors
        editor = app.globalb_editor
        assert editor.records[0].car_id == "OPEL"
        for ratio in (3.8, 3.9):
            editor.vars["gear_1"].set(str(ratio))
            editor.save_replace_source()
            pump_until(lambda: not editor.pair_saving and not editor.dirty)
            app.iso_save.invoke()
            pump_until(lambda: not app.saving_iso)
            check = DirectISO(out, tmp_path / "check")
            assert main.read_f32(check.original(RAW), 0x298) == pytest.approx(ratio)
            assert check.original(RAW) == decompress_lzc_bytes(check.original(COMP))
        assert "Incremental" in app.hint.get()
        assert source.read_bytes() == stock
    finally:
        app.destroy()
