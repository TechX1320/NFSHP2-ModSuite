"""Small synthetic discs exercise the export, roster report and Save As explanations."""
import os
import time
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest

from direct_iso import DirectISO, ISOIndex, SLUS
from direct_workbench import DirectWorkbench
from iso_export import catalog, export_files, roster_selection, roster_summary, check_limits
from tests.test_direct_iso import TEX, HIDDEN, image
from tests.test_traffic_edition import _source

FRONT = "FRONTEND/FRONTB.BUN"
FRONT_LZC = "FRONTEND/FRONTB.LZC"


def _disc(tmp_path):
    source = image(tmp_path / "stock.iso", [(FRONT, b"original"), (FRONT_LZC, b"compressed"),
                   (HIDDEN, b"unknown"), (TEX, b"texture"), (TEX, b"texture")])
    return DirectISO(source, tmp_path / "cache")


def test_exports_selected_from_image_only(tmp_path, monkeypatch):
    import iso_export
    monkeypatch.setattr(iso_export, "BLOCK", 128)
    disc = _disc(tmp_path)
    disc.stage(SLUS).write_bytes(b"x"*3000)
    disc.stage(FRONT).write_bytes(b"edited")
    previous = disc.changes()
    entries = catalog(disc)
    selection = roster_selection(entries)
    assert selection == ["ISO/" + SLUS, "ZZDATA/" + FRONT, "ZZDATA/" + FRONT_LZC]
    assert entries["ISO/SYSTEM.CNF"].size == 4
    unknown = next(k for k in entries if k.startswith("Unresolved/"))
    name = tmp_path / "roster.zip"
    export_files(disc, selection, name, "zip")
    with ZipFile(name) as z:
        assert z.namelist() == selection
        assert z.read(selection[0]) == b"S"*3000
        assert z.read(selection[1]) == b"original"
        assert z.read(selection[2]) == b"compressed"
    dest = tmp_path / "selected"
    export_files(disc, [unknown, "ZZDATA/" + TEX], dest, "folder")
    assert (dest / unknown).read_bytes() == b"unknown"
    assert (dest / "ZZDATA" / TEX).read_bytes() == b"texture"
    assert not (dest / "ISO").exists()
    export_files(disc, selection[:1], tmp_path / SLUS, "file")
    assert (tmp_path / SLUS).read_bytes() == b"S"*3000
    assert disc.changes() == previous
    assert not disc.path(TEX).exists()


def test_export_rejects_existing_files_bad_paths_changed_iso_and_mirrors(tmp_path):
    disc = _disc(tmp_path)
    before = disc.source.read_bytes()
    sel = ["ISO/" + SLUS]
    for path in (disc.source, tmp_path / "unused.iso"):
        with pytest.raises(ValueError):
            export_files(disc, sel, path, "file")
    assert disc.source.read_bytes() == before
    with pytest.raises(KeyError):
        export_files(disc, ["../escape"], tmp_path / "folder", "folder")
    assert not (tmp_path / "folder").exists()
    output = tmp_path / "bad.zip"
    mirrors = ISOIndex(image(tmp_path / "two.iso", [(TEX, b"first"), (TEX, b"other")]))
    mirrors.resolve_car_paths()
    with pytest.raises(ValueError, match="mirror"):
        export_files(mirrors, ["ZZDATA/" + TEX], output, "zip")
    assert not output.exists()
    disc.source.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="changed"):
        export_files(disc, sel, output, "zip")
    assert not output.exists()


def test_unknown_executable_cannot_confirm_limit(tmp_path):
    assert "Capacity unconfirmed" in check_limits(bytes(2_500_000))
    disc = ISOIndex(_source(tmp_path))
    summary = roster_summary(disc)
    assert "64 GLOBALB cars" in summary and "unconfirmed" in summary
    assert "BMWM5HP" not in summary


def test_save_explanations_and_growth_guard(tmp_path):
    disc = _disc(tmp_path)
    assert "read-only" in disc.output_status(None)[1]
    out = tmp_path / "working.iso"
    assert "moved or deleted" in disc.output_status(out)[1]
    path = disc.stage(TEX)
    path.write_bytes(b"edited")
    disc.build(out)
    previous = out.read_bytes()
    record, reason = disc.output_status(out)
    assert record and not reason and not disc.layout_reason(record)
    path.write_bytes(b"Z"*6000)
    assert TEX in disc.layout_reason(record)
    with pytest.raises(ValueError, match="layout changed"):
        disc.build(out, quick_only=True)
    assert previous == out.read_bytes()
    disc.build(out)
    path.write_bytes(b"edited")
    assert "restore" in disc.layout_reason(disc.output_status(out)[0])
    out.write_bytes(b"externally edited")
    assert "size" in disc.output_status(out)[1]
    disc._receipt(out).write_bytes(b"{")
    assert "unreadable" in disc.output_status(out)[1]
    disc._receipt(out).unlink()
    assert "verification record" in disc.output_status(out)[1]


def test_output_opened_as_source_explained_and_old_receipt_recovered(tmp_path):
    ui = MagicMock()
    disc = _disc(tmp_path)
    out = tmp_path / "working.iso"
    disc.stage(TEX).write_bytes(b"modified")
    disc.build(out)
    ui.settings = {"iso_output_by_source": {str(disc.source): str(out)}}
    assert DirectWorkbench._save_target(ui, disc) == (out, "")
    target, context = DirectWorkbench._save_target(ui, DirectISO(out, tmp_path / "cache"))
    assert target is None and str(disc.source) in context and "read-only" in context
    ui.settings["iso_output_by_source"][str(disc.source)] = str(tmp_path / "missing.iso")
    assert DirectWorkbench._save_target(ui, disc)[0] is None


@pytest.mark.skipif(not (os.getenv("RUN_TK_UI_TESTS") == "1" or
                         (os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true")),
                    reason="needs Tk display or hosted Windows runner")
def test_windows_export_and_save_prompt(tmp_path):
    from tests.tk_smoke import run_scenario
    run_scenario(_exercise_export, tmp_path)


def _exercise_export(tmp_path, monkeypatch):
    import main
    import direct_workbench
    from iso_export_ui import ExportDialog

    errors, messages = [], []
    for method in ("showerror", "showwarning"):
        monkeypatch.setattr(main.messagebox, method, lambda *args, **kwargs: errors.append(args))
    monkeypatch.setattr(main.messagebox, "showinfo", lambda *args, **kwargs: messages.append(args))
    monkeypatch.setattr(main.WorkbenchApp, "load_settings", lambda self: {})
    monkeypatch.setattr(main.WorkbenchApp, "save_settings", lambda self: None)
    monkeypatch.setattr(direct_workbench, "WORKSPACE_DIR", tmp_path / "gui")
    disc = _disc(tmp_path)
    app = main.WorkbenchApp()
    try:
        app.update()
        app.open_iso(disc.source)
        app.update()
        app.export_iso_files()
        app.update()
        assert not errors
        dlg = next(x for x in app.winfo_children() if isinstance(x, ExportDialog))
        dlg.query.set("SLUS")
        assert list(dlg.tree.get_children()) == ["ISO/" + SLUS]
        dlg.select_roster()
        app.update()
        assert len(dlg.tree.selection()) == 3
        saved = tmp_path / "roster.zip"
        monkeypatch.setattr(main.filedialog, "asksaveasfilename", lambda **kwargs: str(saved))
        dlg.buttons["zip"].invoke()
        deadline = time.monotonic() + 15
        while dlg.busy and time.monotonic() < deadline:
            app.update()
            time.sleep(.015)
        assert not errors and not dlg.busy
        with ZipFile(saved) as z:
            assert z.read("ISO/" + SLUS) == b"S"*3000
        dlg.close()
        monkeypatch.setattr(main.filedialog, "asksaveasfilename", lambda **kwargs: "")
        app.iso_save.invoke()
        assert any("read-only" in args[1] for args in messages)
        assert not app.saving_iso and not list(app.direct.root.rglob("*"))
    finally:
        app.destroy()
