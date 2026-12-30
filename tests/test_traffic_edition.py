"""Regression coverage for a patch applied while Car data is open."""
import os
import struct
import time

import pytest

from direct_iso import DirectISO, ISOIndex, SLUS
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from globalb_pair import pair_revision, save_synchronized_globalb_pair
from m5_edition import add_m5, build_m5_trial, STRIDE
from tests.test_direct_iso import RAW, COMP
from tests.test_growing_zzdata import _make_hp2_like_tail_iso
from tests.test_traffic_unlocker import _make_globalb, _make_slus
from traffic_unlocker import DEFAULT_SELECTED, analyze_globalb_group, apply_selected_options
from traffic_verify import verify_image, verify_saved_traffic
from zzdata_index import nfs_filename_hash, normalize_archive_path


def _chunk(tag, data):
    return struct.pack("<II", tag, len(data)) + data


def _bundle():
    # Keep all traffic target rows. Move one to the last filler slot.
    data = _make_globalb()[0x200:]
    rows = [bytearray(data[i:i+STRIDE]) for i in range(0, len(data), STRIDE)]
    rows[-1] = rows[19]
    car = rows[19] = bytearray(STRIDE)
    for n, row in enumerate(rows):
        struct.pack_into("<I", row, 0x534, n)
    for j, text in enumerate((b"BMWM5", b"BMWM5", b"CARS\\BMWM5\\GEOMETRY.BIN",
                              b"CARS\\BMWM5\\GEOMETRY.LZC")):
        car[j*32:j*32+32] = text.ljust(32, b"\0")
    car[0xe5], car[0x544] = 1, 6
    struct.pack_into("<12f", car, 0x2c0, *([100.] * 12))
    paint = struct.pack("<II56s", 19, 6, b"Imola Red")
    return (_chunk(0x34600, b"\x11"*8 + b"".join(rows)) + _chunk(0x34601, paint)
            + _chunk(0, bytes(32)) + _chunk(123, b"Unrelated") + _chunk(0, bytes(4096)))


def _source(tmp_path):
    raw = _bundle()
    packed = build_lzc_bytes(raw) + bytes(4096)
    archive = raw.ljust((len(raw)+2047)//2048 * 2048, b"\0")
    index = struct.pack("<IIiIIi", nfs_filename_hash(normalize_archive_path(RAW)), 0, len(raw),
                        nfs_filename_hash(normalize_archive_path(COMP)), len(archive)//2048, len(packed))
    source = tmp_path / "stock.iso"
    _make_hp2_like_tail_iso(source, index, archive+packed, slus=_make_slus(), system_cnf=b"BOOT")
    return source


def test_traffic_survives_sync_incremental_fresh_and_trial(tmp_path):
    source = _source(tmp_path)
    original = source.read_bytes()
    disc = DirectISO(source, tmp_path / "data")
    path = disc.stage(COMP)
    disc.stage(SLUS)
    tuned = bytearray(disc.original(RAW))
    m5 = 16 + 19*STRIDE
    struct.pack_into("<f", tuned, m5+0x2c0, 120.)
    save_synchronized_globalb_pair(bytes(tuned), path)
    before = pair_revision(path)
    out = tmp_path / "test.iso"
    disc.build(out)
    assert not verify_image(out).ready

    apply_selected_options(disc.workspace, list(DEFAULT_SELECTED))
    after = pair_revision(path)
    with pytest.raises(RuntimeError, match="Another tool changed"):
        save_synchronized_globalb_pair(bytes(tuned), path, expected_revision=before)
    assert pair_revision(path) == after
    patched = decompress_lzc_bytes(path.read_bytes())
    save_synchronized_globalb_pair(patched, path, expected_revision=after)
    assert disc.build(out).mode == "Incremental"
    report = verify_saved_traffic(disc, out)
    assert report.matches and report.ready
    assert all(group["status"] == "Applied" for group in report.counts.values())
    assert report.counts["traffic_core"]["patched"] == 60
    assert report.counts["slus_runtime"]["patched"] == 8
    assert struct.unpack_from("<f", ISOIndex(out).original(RAW), m5+0x2c0) == (120.,)
    saved = out.read_bytes()
    fresh = tmp_path / "fresh.iso"
    disc.build(fresh)
    assert fresh.read_bytes() == saved

    trial = tmp_path / "trial.iso"
    state = disc.changes()
    build_m5_trial(disc, trial)
    assert disc.can_update(out) and out.read_bytes() == saved
    assert source.read_bytes() == original and state == disc.changes()
    assert verify_image(trial).ready
    image = ISOIndex(trial)
    result = image.original(RAW)
    assert result == decompress_lzc_bytes(image.original(COMP))
    assert len(result) == len(patched)
    extra = 16 + 64*STRIDE
    assert result[8:extra] == patched[8:extra]
    car = result[extra:extra+STRIDE]
    assert car[:8] == b"BMWM5HP\0" and car[32:128] == tuned[m5+32:m5+128]
    assert car[0xe4:0xe6] == b"\1\1" and car[0x544] == 6
    assert struct.unpack_from("<I", car, 0x534) == (64,)
    assert struct.unpack_from("<I", car, 0x53c) == (0,)
    assert struct.unpack_from("<f", car, 0x2c0) == (132.,)
    paints = extra + STRIDE + 8
    assert result[paints:paints+64] == patched[extra+8:extra+72]
    assert struct.unpack_from("<II", result, paints+64) == (64, 6)
    with pytest.raises(ValueError, match="already exists"):
        add_m5(result)
    with pytest.raises(ValueError, match="new output"):
        build_m5_trial(disc, out)
    with pytest.raises(ValueError, match="padding"):
        add_m5(patched[:-1] + b"X")


def test_failed_traffic_write_rolls_back_both_data_and_executable(tmp_path, monkeypatch):
    import direct_iso
    disc = DirectISO(_source(tmp_path), tmp_path / "cache")
    path = disc.stage(COMP)
    disc.stage(SLUS)
    write = direct_iso._atomic

    def fail_last(target, data):
        if target == path:
            raise OSError("test disk full")
        write(target, data)

    monkeypatch.setattr(direct_iso, "_atomic", fail_last)
    with pytest.raises(OSError, match="test disk full"):
        apply_selected_options(disc.workspace, list(DEFAULT_SELECTED))
    assert not disc.changes()


@pytest.mark.skipif(not (os.getenv("RUN_TK_UI_TESTS") == "1" or
                         (os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true")),
                    reason="needs Tk display or hosted Windows runner")
def test_windows_apply_after_traffic_then_quick_save(tmp_path):
    from tests.tk_smoke import run_scenario
    run_scenario(_exercise_traffic, tmp_path)


def _exercise_traffic(tmp_path, monkeypatch):
    import main
    import direct_workbench
    errors = []
    for method in ("showerror", "showwarning"):
        monkeypatch.setattr(main.messagebox, method, lambda *args, **kwargs: errors.append(args))
    monkeypatch.setattr(main.messagebox, "showinfo", lambda *args, **kwargs: None)
    for method in ("askyesno", "askokcancel"):
        monkeypatch.setattr(main.messagebox, method, lambda *args, **kwargs: True)
    monkeypatch.setattr(main.WorkbenchApp, "load_settings", lambda self: {})
    monkeypatch.setattr(main.WorkbenchApp, "save_settings", lambda self: None)
    monkeypatch.setattr(direct_workbench, "WORKSPACE_DIR", tmp_path / "gui")
    out = tmp_path / "working.iso"
    monkeypatch.setattr(main.filedialog, "asksaveasfilename", lambda **kwargs: str(out))
    app = main.WorkbenchApp()

    def wait_for(condition):
        deadline = time.monotonic() + 30

        def poll():
            if errors or condition() or time.monotonic() > deadline:
                app.quit()
            else:
                app.after(25, poll)

        app.after(25, poll)
        app.mainloop()
        assert not errors
        assert condition(), app.log_lines[-6:]

    try:
        app.update()
        app.open_iso(_source(tmp_path))
        app.update()
        editor = app.globalb_editor
        editor.open_path(app.direct.stage(COMP))
        editor.select_index(19)
        editor.vars["gear_1"].set("3.8")
        editor.save_replace_source()
        wait_for(lambda: not editor.pair_saving and not editor.dirty)
        app.iso_save.invoke()
        wait_for(lambda: not app.saving_iso)
        app.open_traffic_unlocker()
        app.update()
        assert not errors
        dialog = next(child for child in app.winfo_children() if isinstance(child, main.TrafficUnlockerDialog))
        dialog.apply()
        app.update()
        assert not errors
        assert editor.records[editor.current_index].car_id == "BMWM5"
        assert analyze_globalb_group(editor.data, "traffic_core")["status"] == "Applied"
        dialog.destroy()
        assert editor.apply_current_edits()
        editor.save_replace_source()
        wait_for(lambda: not editor.pair_saving and not editor.dirty)
        app.iso_save.invoke()
        wait_for(lambda: not app.saving_iso)
        assert "Incremental" in app.hint.get()
        assert verify_image(out).ready
        assert main.read_f32(ISOIndex(out).original(RAW), 16+19*STRIDE+0x298) == pytest.approx(3.8)
        trial = tmp_path / "m5.iso"
        monkeypatch.setattr(main.filedialog, "asksaveasfilename", lambda **kwargs: str(trial))
        app.export_m5_trial()
        wait_for(lambda: not app.saving_iso)
        assert app.settings["direct_outputs"][app.direct.key] == str(out)
        assert len(main.detect_car_records(ISOIndex(trial).original(RAW))) == 65
    finally:
        app.destroy()
