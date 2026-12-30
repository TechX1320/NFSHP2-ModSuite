"""Coverage for 64, 65 and 66 slots. No disc or PS2 software bundled."""
import os
import struct
from dataclasses import replace
from hashlib import sha256

import pytest

import edition_slus as ee
from direct_iso import SLUS, DirectISO
from tests.test_direct_iso import RAW
from m5_edition import STRIDE, menu_estimate, roster_preview, _chunks, _tables, _text, _word, add_editions
from tests.fixture_paths import fixture_path
from tests.test_traffic_edition import _bundle, _chunk, _source


def _cars():
    chunks = _chunks(_bundle())
    i, rows, paints = _tables(chunks)
    z8 = bytearray(STRIDE)
    for k, text in enumerate((b"BMWZ8", b"BMWZ8", b"CARS\\BMWZ8\\GEOMETRY.BIN",
                              b"CARS\\BMWZ8\\GEOMETRY.LZC")):
        z8[32*k:32*k+32] = text.ljust(32, b"\0")
    z8[0xe5], z8[0x544] = 1, 4
    struct.pack_into("<III", z8, 0x534, 20, 0, 1)  # stock Z8 stays locked
    struct.pack_into("<12f", z8, 0x2c0, *([120.] * 12))
    rows[20] = bytes(z8)
    paints.append(struct.pack("<II56s", 20, 4, b"Topaz Blue"))
    chunks[i] = chunks[i][0], b"\x11"*8 + b"".join(rows)
    chunks[i+1] = chunks[i+1][0], b"".join(paints)
    return b"".join(_chunk(*c) for c in chunks)


@pytest.mark.parametrize("bases", [(19,), (20,), (19, 20)])
@pytest.mark.parametrize("boost", [0, 10, 30])
def test_edition_data(bases, boost):
    opt = ee.TrialOptions(bases, boost)
    data = _cars()
    _, stock, paint = _tables(_chunks(data))
    result = add_editions(data, opt)
    assert len(result) == len(data)
    chunks = _chunks(result)
    assert (123, b"Unrelated") in chunks
    _, rows, colors = _tables(chunks)
    assert rows[:64] == stock and colors[:len(paint)] == paint
    assert len(rows) == opt.count and len(colors) == len(paint) + len(bases)
    for k, base in enumerate(bases):
        car = rows[64+k]
        assert _text(car, 0) == (b"BMWM5HP" if base == 19 else b"BMWZ8HP")
        assert car[32:128] == stock[base][32:128]
        assert car[0xe4:0xe6] == b"\1\1" and car[0x520:0x534] == bytes(20)
        assert _word(car, 0x534) == 64+k and _word(car, 0x53c) == 0
        assert car[0x544] == (6 if base == 19 else 4)
        assert colors[len(paint)+k] == struct.pack("<I", 64+k) + paint[base-19][4:]
        assert struct.unpack_from("<12f", car, 0x2c0) == pytest.approx(
            [(100 if base == 19 else 120) * (1 + boost/100)] * 12)
    with pytest.raises(ValueError, match="already exists"):
        add_editions(result, opt)


def test_invalid_options_and_nonstandard_images():
    for args in [((20, 19),), ((19, 19),), ((),), ((19,), 31), ((20,), -1), ((19,), 1.5)]:
        with pytest.raises(ValueError):
            ee.TrialOptions(*args)
    opt = ee.TrialOptions()
    with pytest.raises(ValueError, match="clean NTSC-U"):
        ee.patch_executable(bytes(2321608), opt)
    assert ee.trial_signature(bytes(2321608)) is None
    with pytest.raises(ValueError, match="paint"):
        add_editions(_cars().replace(b"Topaz Blue", b"Wrong blue"), opt)
    data = bytearray(_cars())
    data[16 + 0xe5] = 11
    with pytest.raises(ValueError, match="ten skins"):
        add_editions(bytes(data), opt)
    assert add_editions(b"unchanged", ee.TrialOptions((), 0, True)) == b"unchanged"


def test_hidden_traffic_changes_selector_count_without_changing_capacity():
    def row(status):
        car = bytearray(STRIDE)
        car[0x40] = 1
        struct.pack_into("<I", car, 0x53c, status)
        return bytes(car)

    visible = [row(0)]*7 + [row(1)]*24 + [row(4)]*18
    hidden = [row(3)]*15
    bmws = [row(0)]*2
    assert menu_estimate(visible + hidden) == (7, 49)
    assert menu_estimate(visible + hidden + bmws) == (9, 51)
    assert menu_estimate(visible + [row(0)]*15 + bmws) == (24, 66)


def test_preview_reads_staged_data_and_blocks_repeat_expansion(tmp_path):
    disc = DirectISO(_source(tmp_path), tmp_path / "cache")
    assert roster_preview(disc)[2] >= 0
    assert not disc.path(RAW).exists()
    data = _cars()
    staged = disc.stage(RAW)
    staged.write_bytes(data)
    starters = roster_preview(disc)[2]
    changed = bytearray(data)
    struct.pack_into("<I", changed, 16 + 20*STRIDE + 0x53c, 0)
    staged.write_bytes(changed)
    assert roster_preview(disc)[2] == starters+1
    staged.write_bytes(add_editions(data, ee.TrialOptions()))
    with pytest.raises(ValueError, match="66 cars"):
        roster_preview(disc)


def test_roster_storage_boundaries():
    for count in [65, 66]:
        plan = ee._menu_plan(count)
        assert plan[0x194610] == (64, count)
        stride = plan[0x194618][1]
        assert 4+10 <= ee.FLAG < 16 and stride >= 16+4
        assert plan[0x18792c][1] == count*stride <= 0x600
        assert plan[0x247f98][1] == 65536-stride
    with pytest.raises(ValueError):
        ee._menu_plan(67)
    rx, rw = ee.NEW_RX, ee.NEW_RW
    for segment in (rx, rw):
        assert segment[2] - segment[1] == ee.BIAS
        assert segment[1] % segment[7] == segment[2] % segment[7]
    assert ee.OLD_RX[2]+ee.OLD_RX[5] <= ee.LOOKUP
    assert ee.LOOKUP + 4*len(ee._curve_lookup()) <= ee.LANG
    assert ee.LANG + 4*len(ee._language_lookup((19,))) <= rx[2]+rx[5] <= rw[2]
    assert rw[2] <= ee.CURVE_BASE and ee.CURVE_BASE+2*ee.CURVE_SIZE <= ee.OLD_RW[2]
    assert rw[2]+rw[5] == ee.OLD_RW[2]+ee.OLD_RW[5]


def _walk(words, slot, names=()):
    """Check just the two short ModSuite lookups, including their delay slots."""
    r = {0: 0, 2: 0x310000, 4: slot, 31: -1}
    pc, branch = 0, None
    for _ in range(len(words)):
        w = words[pc]
        op, src, dst = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        imm = (w & 65535) - (65536 if w & 32768 else 0)
        target, branch = branch, None
        if w == 0:
            pass
        elif op == 11:
            r[dst] = int(r[src] < imm)
        elif op == 5:
            if r[src] != r[dst]:
                branch = pc + 1 + imm
        elif op == 15:
            r[dst] = imm << 16
        elif op == 36:
            r[dst] = names[r[src] + imm - ee.MAP]
        elif op == 9:
            r[dst] = r[src] + imm
        elif op == 2:
            branch = (w & 0x3ffffff) << 2
        elif w == 0x03e00008:
            branch = r[31]
        elif w == 0x00832018:
            r[4] *= r[3]
        elif w in (0x00821021, 0x00441021):
            r[2] = r[4] + r[2]
        else:
            raise AssertionError(hex(w))
        if target is not None and not 0 <= target < len(words):
            return target, r
        pc = target if target is not None else pc + 1
    raise AssertionError("missing return")


@pytest.mark.parametrize("bases", [(19,), (20,), (19, 20)])
def test_lookups_preserve_every_original_slot(bases):
    for slot in range(64 + len(bases)):
        dest, r = _walk(ee._language_lookup(bases), slot)
        assert dest == 0x187e80
        assert r[4] == (slot if slot < 64 else bases[slot-64])
        dest, r = _walk(ee._curve_lookup(), slot)
        if slot < 64:
            assert (dest, r[2], r[3], r[4]) == (0x188de0, 0x310000, 148, slot)
        else:
            assert dest == -1 and r[2] == ee.CURVE_BASE+128+148*(slot-64)


def test_all_known_plans_with_optional_private_fixture():
    from traffic_unlocker import SLUS_PATCH_DATA
    path = fixture_path(SLUS)
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != ee.CLEAN_SLUS_SHA256:
        pytest.skip("requires external clean US executable")
    clean = path.read_bytes()
    traffic = bytearray(clean)
    for off, old, new in SLUS_PATCH_DATA:
        assert traffic[off:off+len(old)//2] == bytes.fromhex(old)
        traffic[off:off+len(new)//2] = bytes.fromhex(new)
    assert len(ee.BUILDS) == 15
    for bases, hud, ai in ee.BUILDS:
        opt = ee.TrialOptions(bases, 0, hud, ai)
        for original in (clean, bytes(traffic)):
            changed = ee.patch_executable(original, opt)
            assert ee.trial_signature(changed) == opt
            assert len(changed) == len(original)
            assert ee.trial_signature(changed[:-1] + bytes([changed[-1] ^ 1])) is None
            with pytest.raises(ValueError):
                ee.patch_executable(changed, opt)
            if not bases:
                assert changed[:116] == original[:116]
            for k in range(len(bases)):
                row = ee.CURVE_BASE + k*148
                assert struct.unpack_from("<IIfff", changed, row+128-ee.BIAS) == (row, 32, 0, 1, 31)


@pytest.mark.skipif(not (os.getenv("RUN_TK_UI_TESTS") == "1" or
                         (os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true")),
                    reason="needs Tk display or hosted Windows runner")
def test_windows_wizard_defaults_and_submit(tmp_path):
    from tests.tk_smoke import run_scenario
    run_scenario(_exercise_wizard, tmp_path)


def _exercise_wizard(tmp_path, monkeypatch):
    import main
    import direct_workbench
    import edition_wizard
    errors, received = [], []
    monkeypatch.setattr(main.WorkbenchApp, "load_settings", lambda self: {})
    monkeypatch.setattr(main.WorkbenchApp, "save_settings", lambda self: None)
    monkeypatch.setattr(direct_workbench, "WORKSPACE_DIR", tmp_path / "gui")
    monkeypatch.setattr(main.messagebox, "showerror", lambda *args, **kwargs: errors.append(args))
    app = main.WorkbenchApp()
    try:
        app.open_iso(_source(tmp_path))
        app.update()
        import time
        class FakeRoster:
            stock = [f"CAR{i}" for i in range(64)]
            current = []
            visible, starters = 64, 22
            plan = ee.RosterPlan(())

            def __init__(self, disc):
                assert disc is app.direct

            def skins(self, base):
                return {6: "Red", 4: "Blue"}

            def apply(self, *args):
                received.append(args)
                return 67, (25, 67)
        monkeypatch.setattr(edition_wizard, "Roster", FakeRoster)
        monkeypatch.setattr(edition_wizard, "read_code", lambda exe: "H2MABCDEFG")
        monkeypatch.setattr(main.messagebox, "showinfo", lambda *a, **k: None)
        monkeypatch.setattr(main.messagebox, "showwarning", lambda *a, **k: errors.append(a))
        monkeypatch.setattr(app, "_save_direct", lambda *a, **k: errors.append("unexpected ISO save"))
        monkeypatch.setattr(app, "_after_traffic_write", lambda: received.append("refreshed"))
        app.open_edition_wizard()
        app.update()
        assert not errors
        dlg = next(w for w in app.winfo_children() if isinstance(w, edition_wizard.EditionWizard))
        assert dlg.apply_button.instate(["disabled"]) and "64 records" in dlg.summary.get()
        dlg.bmws()
        dlg.bmws()
        assert "24/66" in dlg.summary.get()
        dlg.base.current(33)
        dlg.base_changed()
        dlg.boost.set("25")
        dlg.add_edition()
        assert "25/67" in dlg.summary.get()
        dlg.apply_button.invoke()
        end = time.monotonic() + 5
        while dlg.winfo_exists() and time.monotonic() < end:
            app.update()
            time.sleep(.01)
        assert not errors and len(received) == 2 and received[-1] == "refreshed", (errors, received)
        assert [s.key for s in received[0][0]] == ["BMWM5HP", "BMWZ8HP", "CAR33HP"]
        assert received[0][0][-1].boost == 25
        app.open_edition_wizard(import_model=True)
        app.update()
        dlg = next(w for w in app.winfo_children() if isinstance(w, edition_wizard.EditionWizard))
        assert dlg.tabs.index("current") == 1
        assert dlg.data_mode.current() == 0
        dlg.close()
        FakeRoster.repair_textures = True
        FakeRoster.texture_bytes = 132456
        app.open_edition_wizard()
        app.update()
        dlg = next(w for w in app.winfo_children() if isinstance(w, edition_wizard.EditionWizard))
        assert dlg.apply_button.instate(["!disabled"]) and "132,456" in dlg.status.get()
        FakeRoster.repair_textures = False
        dlg.close()
        app.open_edition_wizard(import_model="paint")
        app.update()
        dlg = next(w for w in app.winfo_children() if isinstance(w, edition_wizard.EditionWizard))
        assert dlg.tabs.index("current") == 2 and dlg.paint_button.instate(["disabled"])
        from hp2_pc_paint import Design
        dlg.designs = [Design("xkr", "skincop", b"", None, "")]
        dlg.design.configure(values=[dlg.designs[0].label])
        dlg.design.current(0)
        dlg.paint_selected()
        assert dlg.paint_id.get() == "XKRPCCOP" and not errors
        assert dlg.pc_template.instate(["disabled"])
        from hp2_pc_model import Source
        model = Source(b"", b"", (), "Test car", "C7Z06", "Chevrolet")
        dlg.designs = [Design("test", "skin02", b"", None, "Red", model)]
        dlg.design.configure(values=[dlg.designs[0].label])
        dlg.design.current(0)
        dlg.paint_selected()
        assert dlg.paint_id.get() == "C7Z06" and dlg.pc_make.get() == "Chevrolet"
        assert dlg.pc_template.current() == 19 and dlg.pc_template.instate(["!disabled"])
        assert not dlg.addons.get() and dlg.paint_button.instate(["disabled"])
        dlg.close()
        assert len(received) == 2
    finally:
        app.destroy()


def test_custom_lookups_and_bounds():
    bases = (19, 20, 0, 63, 7, 18, 42, 23, 19, 19)
    assert ee.RosterPlan(bases).count == 74
    assert ee.EXTRA + len(bases)*ee.CURVE_SIZE <= ee.OLD_RW[2]
    assert ee.MAP + len(bases) <= ee.EXTRA
    for slot in range(74):
        dest, r = _walk(ee._mapped_names(), slot, bases)
        assert dest == 0x187e80 and r[4] == (slot if slot < 64 else bases[slot-64])
        dest, r = _walk(ee._curve_lookup(ee.EXTRA), slot)
        if slot < 64:
            assert (dest, r[2], r[3], r[4]) == (0x188de0, 0x310000, 148, slot)
        else:
            assert dest == -1 and r[2] == ee.EXTRA+128+148*(slot-64)
    for invalid in (bases+(1,), (-1,), (64,), (True,)):
        with pytest.raises(ValueError):
            ee.RosterPlan(invalid)


def test_custom_plans_with_private_fixture():
    path = fixture_path(SLUS)
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != ee.CLEAN_SLUS_SHA256:
        pytest.skip("requires external clean US executable")
    clean = path.read_bytes()
    for n in range(1, 11):
        plan = ee.RosterPlan(tuple(i*7 for i in range(n)), n % 2 == 0, n % 3 == 0)
        changed = ee.patch_executable(clean, plan)
        extended = replace(plan, large_textures=True)
        fixed = ee.patch_executable(clean, extended)
        at = ee.TEXTURE_READ - ee.BIAS
        assert changed[at] == 2 and fixed[at] == 3
        assert fixed == changed[:at] + bytes([3]) + changed[at+1:]
        assert ee.unstage_executable(fixed) == (clean, extended)
        assert ee.trial_signature(fixed[:at]+bytes([4])+fixed[at+1:]) is None
        assert ee.unstage_executable(changed) == (clean, plan)
        bad = bytearray(changed)
        bad[ee.LOOKUP-ee.BIAS] ^= 1
        assert ee.trial_signature(bytes(bad)) is None
