import os

import pytest

from tests.fixture_paths import fixture_path

pytestmark = pytest.mark.skipif(os.environ.get("RUN_TK_UI_TESTS") != "1", reason="set RUN_TK_UI_TESTS=1 under Xvfb to run Tk layout QA")

from main import FIELD_SPECS, WorkbenchApp


def _settle(app, cycles=5):
    for _ in range(cycles):
        app.update_idletasks()
        app.update()


def test_globalb_editor_layout_is_readable_at_1366x768():
    app = WorkbenchApp()
    try:
        app.geometry("1366x768+0+0")
        _settle(app)
        editor = app.globalb_editor

        assert app.winfo_width() >= 1200
        assert editor.winfo_width() > 900
        assert editor.record_tree.winfo_width() > 190
        assert editor.fields_canvas.winfo_width() > 330
        assert editor.graph.winfo_width() > 320
        assert editor.raw_text.winfo_width() > 300
        assert all(entry.winfo_width() >= 45 for entry in editor.field_entries.values())

        # Notes were previously passed positionally into max_len for numeric
        # fields, leaving the visible help area empty.
        by_key = {field.key: field for field in FIELD_SPECS}
        assert by_key["gear_count"].max_len == 0
        assert "non-zero ratio" in by_key["gear_count"].note
        assert "bonus threshold" in by_key["top_speed_mph"].note
    finally:
        app.destroy()


def test_texture_editor_layout_and_preview_at_1366x768():
    from pathlib import Path

    fixture = next((candidate for candidate in (fixture_path('TEXTURES.BIN.bak'), fixture_path('TEXTURES(2).BIN'), fixture_path('TEXTURES(1).BIN')) if candidate.exists()), None)
    if fixture is None:
        pytest.skip('uploaded TEXTURES.BIN fixture is unavailable')

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        editor = app.texture_editor
        app.main_notebook.select(app.texture_tab)
        editor.open_path(fixture)
        target = next(e for e in editor.pack.entries if e.name == 'VAUXHALL_SKIN1')
        editor.select_index(target.index)
        _settle(app, cycles=8)

        assert editor.winfo_width() > 900
        assert editor.tree.winfo_width() > 260
        assert editor.preview_canvas.winfo_width() > 260
        assert editor.meta_text.winfo_width() > 180
        assert editor._photo is not None
        assert target.editable is True
        assert '512x320' in editor.preview_title_var.get()
        assert editor.fast_test_var.get().startswith('Fast Test ISO:')
        assert 'Game/geometry usage research:' in editor.meta_text.get('1.0', 'end')
    finally:
        app.destroy()


def test_track_extractor_layout_and_name_detection_at_1200x720():
    from pathlib import Path

    fixture = fixture_path('TRACKB11.LZC')
    if not fixture.exists():
        pytest.skip('uploaded TRACKB11.LZC fixture is unavailable')

    app = WorkbenchApp()
    try:
        app.geometry('1200x720+0+0')
        _settle(app)
        app.main_notebook.select(app.track_tab)
        editor = app.track_extractor
        editor.open_path(fixture)
        _settle(app, cycles=8)

        assert editor.winfo_width() > 850
        assert editor.extract_button.winfo_width() > 300
        assert editor.zip_var.get() is True
        assert editor.splines_var.get() is True
        assert 'Coastal Parklands' in editor.identity_var.get()
        assert 'Track 11' in editor.identity_var.get()
        assert 'TEX11LOCATION.BIN' in editor.location_pack_var.get()
        assert 'TEX11TRACK.BIN' in editor.track_pack_var.get()
        assert '1,104' in editor.inventory_var.get()
        assert '83 route points' in editor.inventory_var.get()
        assert '551 usable road quads' in editor.inventory_var.get()
    finally:
        app.destroy()


def test_supported_files_follow_active_tab_and_expose_small_lists(tmp_path):
    root = tmp_path / "zzdata_extracted"
    fixtures = [
        root / "GLOBAL" / "GLOBALB.LZC",
        root / "FRONTEND" / "FRONTB.LZC",
        root / "INGAME" / "INGAMEB.LZC",
        root / "CARS" / "VAUXHALL" / "TEXTURES.BIN",
        root / "CARS" / "BMWM5" / "TEXTURES.BIN",
        root / "TRACKS" / "TRACKB11.LZC",
        root / "SOUND" / "VAUXHALL.MSB",
    ]
    for fixture in fixtures:
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_bytes(b"fixture")

    app = WorkbenchApp()
    try:
        app.workspace = tmp_path
        app.refresh_supported_files()
        _settle(app)

        # GLOBALB tab only shows GLOBALB, grouped beneath its source folder.
        # Small tool-specific lists open automatically so the file itself is
        # immediately clickable after a workspace refresh.
        app.main_notebook.select(app.globalb_tab)
        _settle(app)
        groups = app.supported_tree.get_children("")
        assert len(groups) == 1
        assert app.supported_tree.item(groups[0], "text") == "GLOBAL (1)"
        assert bool(app.supported_tree.item(groups[0], "open")) is True
        global_children = app.supported_tree.get_children(groups[0])
        assert [app.supported_tree.item(i, "text") for i in global_children] == ["GLOBALB.LZC"]
        assert app.supported_count_var.get() == "1 matching files / 7 supported"

        # Texture tab hides unrelated files. The two-item result also opens so
        # both matching TEXTURES.BIN files are visible without another click.
        app.main_notebook.select(app.texture_tab)
        _settle(app)
        groups = app.supported_tree.get_children("")
        group_labels = [app.supported_tree.item(i, "text") for i in groups]
        assert group_labels == ["CARS/BMWM5 (1)", "CARS/VAUXHALL (1)"]
        assert all(bool(app.supported_tree.item(i, "open")) is True for i in groups)
        visible_files = [
            app.supported_tree.item(child, "text")
            for group in groups
            for child in app.supported_tree.get_children(group)
        ]
        assert visible_files == ["TEXTURES.BIN", "TEXTURES.BIN"]

        # A filter opens matching groups so the result is visible immediately.
        app.supported_filter_var.set("VAUXHALL")
        _settle(app)
        groups = app.supported_tree.get_children("")
        assert len(groups) == 1
        assert app.supported_tree.item(groups[0], "text") == "CARS/VAUXHALL (1)"
        assert bool(app.supported_tree.item(groups[0], "open")) is True
    finally:
        app.destroy()


def test_supported_files_sidebar_repairs_zero_width_and_stays_visible_windowed(tmp_path):
    root = tmp_path / "zzdata_extracted"
    for name in ("GLOBALB.BUN", "GLOBALB.LZC"):
        path = root / "GLOBAL" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    app = WorkbenchApp()
    try:
        app.geometry("1432x952+0+0")
        app.workspace = tmp_path
        app.refresh_workspace_files()
        _settle(app, cycles=12)

        assert app.supported_files_frame.winfo_ismapped()
        assert app.supported_files_frame.winfo_width() >= 250
        assert app.main_notebook.winfo_width() >= 900
        assert app.supported_count_var.get() == "2 matching files / 2 supported"

        # Reproduce the Windows startup failure where the first PanedWindow
        # child mapped at zero width, then verify the layout guard repairs it.
        app.content_pane.sashpos(0, 0)
        _settle(app, cycles=4)
        assert app.supported_files_frame.winfo_width() >= 250

        # Normal/half-screen-style windowed use must retain a clickable file
        # list rather than only working after maximizing the app.
        app.geometry("1200x720+0+0")
        _settle(app, cycles=12)
        assert app.supported_files_frame.winfo_width() >= 220
        groups = app.supported_tree.get_children("")
        assert len(groups) == 1
        children = app.supported_tree.get_children(groups[0])
        assert [app.supported_tree.item(i, "text") for i in children] == ["GLOBALB.BUN", "GLOBALB.LZC"]
    finally:
        app.destroy()


def test_car_geometry_explorer_decodes_uploaded_vauxhall_at_1366x768():
    from pathlib import Path
    from car_geometry import CarAsset

    fixture = fixture_path('GEOMETRY(3).LZC')
    if not fixture.exists():
        pytest.skip('uploaded Vauxhall GEOMETRY.LZC fixture is unavailable')

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        app.main_notebook.select(app.cars_tab)
        asset = CarAsset('VAUXHALL', fixture.parent, fixture, None, None, [])
        app.car_geometry._set_asset(asset)
        _settle(app, cycles=8)

        editor = app.car_geometry
        assert editor.winfo_width() > 850
        assert len(editor.library.models) == 14
        assert any(model.name == 'VAUXHALL_A' for model in editor.library.models)
        assert any('TIRE_FRONT' in model.name for model in editor.library.models)
        assert len(editor.tree.get_children()) == 14
        first = editor.tree.get_children()[0]
        editor.tree.selection_set(first)
        editor.show_selected_model()
        assert 'Vertices:' in editor.details.get('1.0', 'end')
        assert 'Phase 1 is read-only' in editor.status_var.get() or 'Decoded 14 components' in editor.status_var.get()
    finally:
        app.destroy()


def test_car_assembly_viewer_and_globalb_wheel_panel():
    from pathlib import Path
    from car_geometry import CarAsset, parse_globalb_refs

    geometry = fixture_path('GEOMETRY(3).LZC')
    globalb = fixture_path('GLOBALB(3).LZC')
    if not (geometry.exists() and globalb.exists()):
        pytest.skip('uploaded Vauxhall geometry/GLOBALB fixtures are unavailable')

    app = WorkbenchApp()
    viewer = None
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        refs = [ref for ref in parse_globalb_refs(globalb) if ref.car_id in {'VAUXHALL', 'VAUXHALLHP'}]
        asset = CarAsset('VAUXHALL', geometry.parent, geometry, None, None, refs, globalb)
        app.main_notebook.select(app.cars_tab)
        app.car_geometry._set_asset(asset)
        _settle(app, cycles=8)

        assert len(app.car_geometry.wheels) == 4
        assert len(app.car_geometry.wheel_tree.get_children()) == 4
        assert 'wheelbase' in app.car_geometry.wheel_summary_var.get().lower()

        app.car_geometry.open_assembly_preview()
        _settle(app, cycles=10)
        viewer = app.car_geometry.viewer_windows[-1]
        assert viewer.winfo_width() >= 980
        assert len(viewer._triangles) > 1000
        assert 0 < len(viewer._fast_triangles) <= len(viewer._triangles)
        assert viewer.adaptive_var.get() is True
        assert len(viewer.wheels) == 4
        assert viewer.canvas.winfo_width() > 600
    finally:
        if viewer is not None and viewer.winfo_exists():
            viewer.destroy()
        app.destroy()


def test_wheel_fitment_editor_stages_and_saves_verified_globalb(tmp_path, monkeypatch):
    from pathlib import Path
    import car_geometry
    from car_geometry import CarAsset, parse_globalb_refs
    from car_assembly import load_globalb_wheels
    from ea_comp_lzc import decompress_lzc_bytes

    geometry = fixture_path('GEOMETRY(3).LZC')
    source_globalb = fixture_path('GLOBALB(3).LZC')
    if not (geometry.exists() and source_globalb.exists()):
        pytest.skip('uploaded Vauxhall geometry/GLOBALB fixtures are unavailable')

    globalb = tmp_path / 'GLOBALB.LZC'
    globalb.write_bytes(source_globalb.read_bytes())
    refs = [ref for ref in parse_globalb_refs(globalb) if ref.car_id in {'VAUXHALL', 'VAUXHALLHP'}]
    asset = CarAsset('VAUXHALL', geometry.parent, geometry, None, None, refs, globalb)
    monkeypatch.setattr(car_geometry.messagebox, 'showinfo', lambda *args, **kwargs: None)
    monkeypatch.setattr(car_geometry.messagebox, 'showerror', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError(args)))

    app = WorkbenchApp()
    viewer = None
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        app.main_notebook.select(app.cars_tab)
        app.car_geometry._set_asset(asset)
        _settle(app, cycles=8)
        editor = app.car_geometry
        editor.open_assembly_preview()
        _settle(app, cycles=6)
        viewer = editor.viewer_windows[-1]

        original = load_globalb_wheels(globalb, refs[0].record_offset)
        editor.axle_vars[('Front', 'z')].set(f'{original[0].z + 0.25:.5f}')
        editor.apply_axle_fitment()
        _settle(app, cycles=4)

        assert refs[0].record_offset in editor.modified_wheel_records
        assert editor.wheels[0].z == pytest.approx(original[0].z + 0.25, abs=1e-5)
        assert editor.wheels[1].z == pytest.approx(original[1].z + 0.25, abs=1e-5)
        assert viewer.wheels[0].z == pytest.approx(original[0].z + 0.25, abs=1e-5)
        assert 'staged' in editor.wheel_stage_var.get().lower()

        editor.save_globalb_wheel_edits()
        _settle(app, cycles=4)

        saved = load_globalb_wheels(globalb, refs[0].record_offset)
        assert saved[0].z == pytest.approx(original[0].z + 0.25, abs=1e-5)
        assert saved[1].z == pytest.approx(original[1].z + 0.25, abs=1e-5)
        assert globalb.with_suffix('.LZC.bak').exists()
        assert len(globalb.read_bytes()) == len(source_globalb.read_bytes())
        assert decompress_lzc_bytes(globalb.read_bytes()) == editor.globalb_data
        assert not editor.modified_wheel_records
    finally:
        if viewer is not None and viewer.winfo_exists():
            viewer.destroy()
        app.destroy()


def test_power_curve_has_per_point_plus_minus_controls():
    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        editor = app.globalb_editor
        editor.current_index = 0
        editor.curve_step_var.set('0.01')
        editor.vars['curve_03'].set('0.25')
        editor.vars['curve_04'].set('0.50')
        editor.adjust_curve_point('curve_03', 1)
        assert float(editor.vars['curve_03'].get()) == pytest.approx(0.26)
        assert float(editor.vars['curve_04'].get()) == pytest.approx(0.50)
        editor.adjust_curve_point('curve_03', -1)
        assert float(editor.vars['curve_03'].get()) == pytest.approx(0.25)
    finally:
        app.destroy()


def test_championship_event_explorer_layout_and_dictionary_scan(tmp_path):
    from pathlib import Path

    fixture_root = Path(os.environ.get('NFSHP2_UNKNOWN_FIXTURE_ROOT', '/__missing_nfs_fixture__'))
    fixture = fixture_root / 'CEA9F930'
    if not fixture.exists():
        pytest.skip('set NFSHP2_UNKNOWN_FIXTURE_ROOT for CEA9F930 UI QA')
    root = tmp_path / 'zzdata_extracted' / '__Unknown'
    root.mkdir(parents=True)
    (root / 'CEA9F930').write_bytes(fixture.read_bytes())

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        app.workspace = tmp_path
        app.main_notebook.select(app.championship_tab)
        result = app.championship_explorer.scan_result
        # Use the core scan synchronously so the layout test does not race a worker.
        from championship_explorer import scan_championship_sources
        result = scan_championship_sources(tmp_path / 'zzdata_extracted')
        app.championship_explorer.scan_result = result
        app.championship_explorer._display_scan(result)
        _settle(app, cycles=8)

        explorer = app.championship_explorer
        assert explorer.winfo_width() > 850
        assert len(explorer.candidate_tree.get_children()) >= 1
        assert len(explorer.event_tree.get_children()) == 30
        assert result.dictionary is not None
        assert len(result.dictionary.groups) == 69
        assert any(group.name == 'eventType' for group in result.dictionary.groups)
        assert 'dictionary' in explorer.status_var.get().lower()
        first_slot = explorer.event_tree.get_children()[0]
        assert explorer.event_tree.item(first_slot, 'values')[2] == 'National Forest Challenge'
        assert 'raw hex' in explorer.evidence_tab.master.tab(explorer.evidence_tab, 'text').lower()
        assert explorer.probe_tab.master.tab(explorer.probe_tab, 'text') == 'Raw field probe'
        assert len(explorer.probe_catalog_tree.get_children()) == 30
        explorer.probe_tab.master.select(explorer.probe_tab)
        _settle(app, cycles=3)
        assert explorer.probe_source_var.get() == ''
        assert explorer.probe_type_var.get() == 'u32'
    finally:
        app.destroy()


def test_championship_event1_editor_loads_clean_frontb_pair_at_1366x768(tmp_path):
    from pathlib import Path
    import shutil

    source_bun = Path(os.environ.get('NFSHP2_FRONTB_BUN_FIXTURE', ''))
    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_bun.is_file() and source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')

    frontb_bun = tmp_path / 'FRONTB.BUN'
    frontb_lzc = tmp_path / 'FRONTB.LZC'
    globalb_bun = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_bun, frontb_bun)
    shutil.copy2(source_lzc, frontb_lzc)
    shutil.copy2(source_globalb, globalb_bun)

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        app.main_notebook.select(app.championship_tab)
        editor = app.championship_explorer
        editor.editor_frontb_var.set(str(frontb_bun))
        editor.editor_globalb_var.set(str(globalb_bun))
        editor._load_decoded_editor()
        _settle(app, cycles=8)

        assert editor.winfo_width() > 900
        assert len(editor.decoded_event_tree.get_children()) == 32
        values = editor.decoded_event_tree.item('decoded_event_1', 'values')
        assert 'National Forest Challenge' in values
        assert any('National Forest' in str(value) for value in values)
        assert 'Finish 2nd or better' in values
        assert str(editor.editor_open_button['state']) == 'normal'
        assert 'FRONTB.LZC' in editor.editor_frontb_var.get()
        assert 'Visible title reference' in editor.decoded_editor_text.get('1.0', 'end')
    finally:
        app.destroy()


def test_existing_workspace_restores_and_manual_refresh_updates_left_file_list(tmp_path):
    workspace = tmp_path / "SavedISO_work"
    extracted = workspace / "zzdata_extracted" / "ZZDATA"
    frontb = extracted / "FRONTEND" / "FRONTB.LZC"
    frontb.parent.mkdir(parents=True)
    frontb.write_bytes(b"frontb")

    app = WorkbenchApp()
    try:
        app.settings["last_iso"] = ""
        app.settings["last_workspace"] = str(extracted)
        app.workspace = None
        app.restore_saved_session()
        app.main_notebook.select(app.championship_tab)
        _settle(app)

        assert app.workspace == workspace.resolve()
        assert app.find_extracted_root() == (workspace / "zzdata_extracted").resolve()
        assert "existing ZZDATA detected" in app.workspace_status_var.get()
        assert app.refresh_workspace_button.winfo_ismapped()
        assert app.open_workspace_folder_button.winfo_ismapped()
        assert any(path.name == "FRONTB.LZC" for _source, path, _rel in app.supported_files_cache)

        frontb_bun = frontb.with_suffix(".BUN")
        frontb_bun.write_bytes(b"frontb bun")
        app.refresh_workspace_files()
        _settle(app)
        assert any(path.name == "FRONTB.BUN" for _source, path, _rel in app.supported_files_cache)
    finally:
        app.destroy()


def test_open_workspace_folder_uses_current_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "FolderOpen_work"
    (workspace / "zzdata_extracted" / "ZZDATA").mkdir(parents=True)
    opened = []

    app = WorkbenchApp()
    try:
        app._set_workspace(workspace, persist=False)
        if os.sys.platform.startswith("win"):
            monkeypatch.setattr(os, "startfile", lambda path: opened.append(path), raising=False)
        else:
            import subprocess
            monkeypatch.setattr(subprocess, "Popen", lambda args: opened.append(args))
        app.open_workspace_folder()
        assert opened
        rendered = str(opened[0])
        assert str(workspace.resolve()) in rendered
    finally:
        app.destroy()


def test_unpack_existing_workspace_requires_explicit_confirmation(tmp_path, monkeypatch):
    workspace = tmp_path / "Protected_work"
    existing = workspace / "zzdata_extracted" / "ZZDATA" / "FRONTEND" / "FRONTB.BUN"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"modified progress")
    prompts = []
    started = []

    app = WorkbenchApp()
    try:
        app._set_workspace(workspace, persist=False)
        monkeypatch.setattr("main.messagebox.askyesno", lambda *args, **kwargs: prompts.append((args, kwargs)) or False)
        monkeypatch.setattr(app, "run_bg", lambda *args, **kwargs: started.append(args))
        app.unpack_zzdata()

        assert prompts
        assert not started
        assert existing.read_bytes() == b"modified progress"
    finally:
        app.destroy()


def test_championship_tab_auto_loads_existing_frontb_without_double_click(tmp_path):
    from pathlib import Path
    import shutil
    import time

    source_bun = Path(os.environ.get('NFSHP2_FRONTB_BUN_FIXTURE', ''))
    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_bun.is_file() and source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')

    frontend = tmp_path / 'zzdata_extracted' / 'ZZDATA' / 'FRONTEND'
    frontend.mkdir(parents=True)
    shutil.copy2(source_bun, frontend / 'FRONTB.BUN')
    shutil.copy2(source_lzc, frontend / 'FRONTB.LZC')
    shutil.copy2(source_globalb, tmp_path / 'zzdata_extracted' / 'ZZDATA' / 'GLOBALB.BUN')

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        app.workspace = tmp_path
        app.main_notebook.select(app.championship_tab)
        for _ in range(200):
            _settle(app, cycles=1)
            if app.championship_explorer.decoded_editor_data is not None:
                break
            time.sleep(0.01)
        explorer = app.championship_explorer
        assert explorer.decoded_editor_data is not None
        assert len(explorer.decoded_event_tree.get_children()) == 32
        assert 'auto-loaded' in explorer.status_var.get().lower()
        explorer._set_default_campaign_pane_width(force=False)
        assert int(explorer.main_pane.sashpos(0)) >= 230
    finally:
        app.destroy()


def test_structured_championship_event_dialog_uses_guarded_controls(tmp_path):
    from pathlib import Path
    import shutil

    from championship_event_editor_ui import ChampionshipEventEditorDialog
    from championship_race_editor import parse_championship_file, resolve_frontb_pair

    source_bun = Path(os.environ.get('NFSHP2_FRONTB_BUN_FIXTURE', ''))
    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_bun.is_file() and source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')

    bun = tmp_path / 'FRONTB.BUN'
    lzc = tmp_path / 'FRONTB.LZC'
    globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_bun, bun)
    shutil.copy2(source_lzc, lzc)
    shutil.copy2(source_globalb, globalb)
    pair = resolve_frontb_pair(lzc)
    data = parse_championship_file(lzc, globalb_path=globalb)

    app = WorkbenchApp()
    dialog = None
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        dialog = ChampionshipEventEditorDialog(
            app,
            data=data,
            event_number=1,
            pair=pair,
            globalb_path=globalb,
            reference_title='National Forest Challenge',
            run_background=None,
            log=lambda _message: None,
            on_saved=lambda _result: None,
        )
        _settle(app, cycles=5)
        assert dialog.visible_title_var.get() == 'National Forest Challenge'
        assert str(dialog.event_type_combo['state']) == 'readonly'
        assert any('Hot Pursuit only' in value for value in dialog.event_type_combo['values'])
        assert dialog.completion_var.get() == 'Finish 2nd or better'
        assert len(dialog.track_vars) == 1
        assert dialog.track_vars[0].get().startswith('0x0C')
        dialog.notebook.select(dialog.opponents_tab)
        _settle(app, cycles=3)
        assert dialog.eligibility_edit_button.winfo_ismapped()
        assert 'Current eligibility list' in dialog.eligibility_status_var.get()
        assert len(dialog.eligibility_tree.get_children()) == 5
        assert dialog.opponent_edit_button.winfo_ismapped()
        assert 'Current opponent roster' in dialog.opponent_status_var.get()
        assert len(dialog.opponents_tree.get_children()) == 4
        assert dialog.save_button.winfo_ismapped()
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.grab_release()
            dialog.destroy()
        app.destroy()


def test_championship_eligibility_phase1_stages_safe_redirect_without_writing(tmp_path):
    from pathlib import Path
    import shutil
    from championship_event_editor_ui import ChampionshipEligibilityEditorDialog, EligibilityEditPlan
    from championship_race_editor import parse_championship_file
    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')
    lzc = tmp_path / 'FRONTB.LZC'; globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_lzc, lzc); shutil.copy2(source_globalb, globalb)
    before = lzc.read_bytes(); data = parse_championship_file(lzc, globalb_path=globalb); event = data.event(1)
    current = EligibilityEditPlan(
        mode='current', start_index=event.eligibility_indices[0], count=event.eligibility_count,
        car_indices=tuple(data.eligibility_entries[i].car_index for i in event.eligibility_indices),
    )
    staged = []; app = WorkbenchApp(); dialog = None
    try:
        app.geometry('1366x768+0+0'); _settle(app)
        dialog = ChampionshipEligibilityEditorDialog(app, data=data, event_number=1, current_plan=current, on_staged=staged.append)
        _settle(app, cycles=5)
        assert dialog.shared_events
        target = next(value for value, pair in dialog.range_display_to_value.items() if pair == (22, 1))
        dialog.range_var.set(target); dialog._refresh_redirect_preview()
        assert len(dialog.redirect_tree.get_children()) == 1
        dialog._stage_redirect()
        assert staged and staged[0].mode == 'redirect'
        assert (staged[0].start_index, staged[0].count) == (22, 1)
        assert lzc.read_bytes() == before
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.grab_release(); dialog.destroy()
        app.destroy()


def test_championship_batch_editor_stages_hardcore_without_writing(tmp_path):
    from pathlib import Path
    import shutil

    source_bun = Path(os.environ.get('NFSHP2_FRONTB_BUN_FIXTURE', ''))
    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    source_language = Path(os.environ.get('NFSHP2_FE_ENGLISH_FIXTURE', ''))
    if not (source_bun.is_file() and source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')

    bun = tmp_path / 'FRONTB.BUN'
    lzc = tmp_path / 'FRONTB.LZC'
    globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_bun, bun)
    shutil.copy2(source_lzc, lzc)
    shutil.copy2(source_globalb, globalb)
    language = None
    if source_language.is_file():
        language = tmp_path / 'FE_ENGLISH.BIN'
        shutil.copy2(source_language, language)

    before_bun = bun.read_bytes()
    before_lzc = lzc.read_bytes()

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        explorer = app.championship_explorer
        explorer.editor_frontb_var.set(str(lzc))
        explorer.editor_globalb_var.set(str(globalb))
        if language:
            explorer.editor_language_var.set(str(language))
        explorer._load_decoded_editor()
        _settle(app, cycles=8)

        batch = explorer.batch_editor
        assert len(batch.tree.get_children()) == 30
        batch.reduction_seconds_var.set('10')
        batch._stage_hardcore()
        _settle(app, cycles=3)

        assert len(batch.staged) == 12
        assert batch.staged[1].value == 1
        assert batch.staged[2].value == 730_000
        assert '12 event(s) staged' in batch.pending_var.get() or 'Hardcore staged: 12' in batch.pending_var.get()
        assert str(batch.apply_button['state']) == 'normal'
        assert bun.read_bytes() == before_bun
        assert lzc.read_bytes() == before_lzc
    finally:
        app.destroy()


def test_championship_opponents_phase2_stages_safe_redirect_without_writing(tmp_path):
    from pathlib import Path
    import shutil
    from championship_event_editor_ui import ChampionshipOpponentEditorDialog, OpponentEditPlan
    from championship_race_editor import parse_championship_file

    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')
    lzc = tmp_path / 'FRONTB.LZC'; globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_lzc, lzc); shutil.copy2(source_globalb, globalb)
    before = lzc.read_bytes(); data = parse_championship_file(lzc, globalb_path=globalb); event = data.event(1)
    entries = tuple(data.opponents[i] for i in event.opponent_indices)
    current = OpponentEditPlan(
        mode='current', entry_indices=event.opponent_indices,
        car_indices=tuple(item.car_id for item in entries),
        skin_ids=tuple(item.skin_id for item in entries),
        difficulties=tuple(item.difficulty for item in entries),
    )
    staged = []; app = WorkbenchApp(); dialog = None
    try:
        app.geometry('1366x768+0+0'); _settle(app)
        dialog = ChampionshipOpponentEditorDialog(app, data=data, event_number=1, current_plan=current, on_staged=staged.append)
        _settle(app, cycles=5)
        assert len(dialog.redirect_vars) == 4
        target = dialog._entry_display(118)  # McLaren F1 LM preset from Event 30
        dialog.redirect_vars[0].set(target)
        dialog._stage_redirect()
        assert staged and staged[0].mode == 'redirect'
        assert staged[0].entry_indices[0] == 118
        assert lzc.read_bytes() == before
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.grab_release(); dialog.destroy()
        app.destroy()


def test_championship_eligibility_phase3_stages_variable_list_without_writing(tmp_path):
    from pathlib import Path
    import shutil
    from championship_event_editor_ui import ChampionshipEligibilityEditorDialog, EligibilityEditPlan
    from championship_race_editor import parse_championship_file

    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')
    lzc = tmp_path / 'FRONTB.LZC'; globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_lzc, lzc); shutil.copy2(source_globalb, globalb)
    before = lzc.read_bytes(); data = parse_championship_file(lzc, globalb_path=globalb); event = data.event(1)
    current = EligibilityEditPlan(
        mode='current', start_index=event.eligibility_indices[0], count=event.eligibility_count,
        car_indices=tuple(data.eligibility_entries[i].car_index for i in event.eligibility_indices),
    )
    staged = []; app = WorkbenchApp(); dialog = None
    try:
        app.geometry('1366x768+0+0'); _settle(app)
        dialog = ChampionshipEligibilityEditorDialog(app, data=data, event_number=1, current_plan=current, on_staged=staged.append)
        _settle(app, cycles=5)
        assert len(dialog.custom_vars) == 5
        dialog._add_custom_car()
        dialog.custom_vars[-1].set(dialog._car_display(9))
        dialog.allow_reflow_var.set(True)
        dialog._stage_custom()
        assert staged and staged[0].mode == 'custom'
        assert len(staged[0].car_indices) == 6
        assert staged[0].car_indices[-1] == 9
        assert staged[0].allow_reflow is True
        assert lzc.read_bytes() == before
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.grab_release(); dialog.destroy()
        app.destroy()


def test_championship_opponents_phase3_stages_variable_roster_without_writing(tmp_path):
    from pathlib import Path
    import shutil
    from championship_event_editor_ui import ChampionshipOpponentEditorDialog, OpponentEditPlan
    from championship_race_editor import parse_championship_file

    source_lzc = Path(os.environ.get('NFSHP2_FRONTB_LZC_FIXTURE', ''))
    source_globalb = Path(os.environ.get('NFSHP2_GLOBALB_BUN_FIXTURE', ''))
    if not (source_lzc.is_file() and source_globalb.is_file()):
        pytest.skip('clean FRONTB/GLOBALB fixture environment variables are unavailable')
    lzc = tmp_path / 'FRONTB.LZC'; globalb = tmp_path / 'GLOBALB.BUN'
    shutil.copy2(source_lzc, lzc); shutil.copy2(source_globalb, globalb)
    before = lzc.read_bytes(); data = parse_championship_file(lzc, globalb_path=globalb); event = data.event(1)
    entries = tuple(data.opponents[i] for i in event.opponent_indices)
    current = OpponentEditPlan(
        mode='current', entry_indices=event.opponent_indices,
        car_indices=tuple(item.car_id for item in entries),
        skin_ids=tuple(item.skin_id for item in entries),
        difficulties=tuple(item.difficulty for item in entries),
    )
    staged = []; app = WorkbenchApp(); dialog = None
    try:
        app.geometry('1366x768+0+0'); _settle(app)
        dialog = ChampionshipOpponentEditorDialog(app, data=data, event_number=1, current_plan=current, on_staged=staged.append)
        _settle(app, cycles=5)
        assert len(dialog.custom_car_vars) == 4
        dialog._add_custom_opponent()
        dialog.custom_car_vars[-1].set(dialog._car_display(9))
        dialog.custom_skin_vars[-1].set(dialog._skin_label(8))
        dialog.custom_difficulty_vars[-1].set('9')
        dialog.allow_reflow_var.set(True)
        dialog._stage_custom()
        assert staged and staged[0].mode == 'custom'
        assert len(staged[0].car_indices) == 5
        assert staged[0].car_indices[-1] == 9
        assert staged[0].skin_ids[-1] == 8
        assert staged[0].difficulties[-1] == 9
        assert staged[0].allow_reflow is True
        assert lzc.read_bytes() == before
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.grab_release(); dialog.destroy()
        app.destroy()


def test_championship_randomizer_and_lap_controls_render_with_real_frontb():
    from pathlib import Path
    from championship_race_editor import FrontbPair, parse_championship_file
    from championship_randomizer_ui import ChampionshipRandomizerDialog
    from championship_event_editor_ui import ChampionshipEventEditorDialog
    from frontend_language import parse_frontend_language_file

    lzc = Path(os.environ.get("NFSHP2_FRONTB_LZC_FIXTURE", ""))
    bun = Path(os.environ.get("NFSHP2_FRONTB_BUN_FIXTURE", ""))
    globalb = Path(os.environ.get("NFSHP2_GLOBALB_BUN_FIXTURE", ""))
    language = Path(os.environ.get("NFSHP2_FE_ENGLISH_FIXTURE", ""))
    if not all(path.is_file() for path in (lzc, bun, globalb, language)):
        pytest.skip("FRONTB/GLOBALB/FE_ENGLISH fixtures are unavailable")

    app = WorkbenchApp()
    randomizer = None
    event_editor = None
    try:
        app.geometry("1366x900+0+0")
        _settle(app)
        data = parse_championship_file(lzc, globalb_path=globalb)
        language_data = parse_frontend_language_file(language)
        pair = FrontbPair(bun, lzc)

        randomizer = ChampionshipRandomizerDialog(
            app,
            data=data,
            pair=pair,
            globalb_path=globalb,
            language_path=language,
            language_data=language_data,
            run_background=None,
            log=lambda _message: None,
            on_saved=lambda _result: None,
        )
        _settle(app, cycles=5)
        from championship_reward_validation import REWARD_SHUFFLE_FULL
        assert randomizer.reward_audit.valid
        assert "VALIDATED" in randomizer.reward_audit_var.get()
        from championship_randomizer import RANDOMIZER_MODE_FAIR_CHAOS, TRAFFIC_DENSITY_PRESETS
        randomizer.reward_mode_var.set(REWARD_SHUFFLE_FULL)
        randomizer.randomizer_mode_var.set(RANDOMIZER_MODE_FAIR_CHAOS)
        randomizer.traffic_density_mode_var.set(TRAFFIC_DENSITY_PRESETS)
        randomizer._generate()
        _settle(app, cycles=3)
        assert len(randomizer.tree.get_children()) == 30
        assert all(
            set(item.opponent_car_indices).issubset(set(item.eligible_car_indices))
            for item in randomizer.plan.events
        )
        first_values = randomizer.tree.item(randomizer.tree.get_children()[0], "values")
        assert any("%" in str(value) for value in first_values)
        assert str(randomizer.apply_button.cget("state")) == "normal"
        assert "eligibility entries differ" in randomizer.car_rewrite_var.get()
        assert "opponent presets differ" in randomizer.car_rewrite_var.get()
        reward_values = [randomizer.tree.item(item, "values")[-1] for item in randomizer.tree.get_children()]
        assert any("from E" in str(value) for value in reward_values)
        assert randomizer.winfo_width() >= 1040
        randomizer.destroy()
        randomizer = None

        event_editor = ChampionshipEventEditorDialog(
            app,
            data=data,
            event_number=30,
            pair=pair,
            globalb_path=globalb,
            reference_title="McLaren F1 LM Endurance Race",
            run_background=None,
            log=lambda _message: None,
            on_saved=lambda _result: None,
            language_path=language,
            language_data=language_data,
        )
        event_editor.notebook.select(event_editor.race_tab)
        _settle(app, cycles=5)
        assert [value.get() for value in event_editor.lap_vars] == ["10"]
        assert len(event_editor.traffic_density_vars) == 1
        assert 0 <= int(event_editor.traffic_density_vars[0].get()) <= 100
        assert event_editor.race_tab.winfo_width() > 700
    finally:
        if randomizer is not None and randomizer.winfo_exists():
            randomizer.destroy()
        if event_editor is not None and event_editor.winfo_exists():
            event_editor.destroy()
        app.destroy()


def test_car_geometry_pair_status_and_transactional_save(tmp_path, monkeypatch):
    from pathlib import Path
    import shutil
    import car_geometry
    from car_geometry import CarAsset
    from ea_comp_lzc import decompress_lzc_bytes

    source_lzc = fixture_path('GEOMETRY(5).LZC')
    source_bin = fixture_path('GEOMETRY(6).BIN')
    if not (source_lzc.exists() and source_bin.exists()):
        pytest.skip('uploaded Vauxhall geometry pair is unavailable')

    car_dir = tmp_path / 'ZZDATA' / 'CARS' / 'VAUXHALL'
    car_dir.mkdir(parents=True)
    lzc = car_dir / 'GEOMETRY.LZC'
    bin_path = car_dir / 'GEOMETRY.BIN'
    shutil.copyfile(source_lzc, lzc)
    shutil.copyfile(source_bin, bin_path)

    monkeypatch.setattr(car_geometry.messagebox, 'showinfo', lambda *args, **kwargs: None)
    monkeypatch.setattr(car_geometry.messagebox, 'showerror', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError(args)))

    app = WorkbenchApp()
    try:
        app.geometry('1366x768+0+0')
        _settle(app)
        app.main_notebook.select(app.cars_tab)
        app.car_geometry._set_asset(CarAsset('VAUXHALL', car_dir, lzc, bin_path, None, []))
        _settle(app, cycles=6)
        assert 'SYNCHRONIZED' in app.car_geometry.geometry_pair_var.get()
        app.car_geometry.save_replace_source()
        _settle(app, cycles=4)
        assert decompress_lzc_bytes(lzc.read_bytes()) == bin_path.read_bytes()
        assert lzc.with_suffix('.LZC.bak').exists()
        assert bin_path.with_suffix('.BIN.bak').exists()
        assert 'SYNCHRONIZED' in app.car_geometry.geometry_pair_var.get()
    finally:
        app.destroy()
