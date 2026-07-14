from __future__ import annotations

from pathlib import Path
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("RUN_TK_UI_TESTS") != "1", reason="set RUN_TK_UI_TESTS=1 under Xvfb to run Tk patch UI QA")

pytest.importorskip("tkinter")
import tkinter as tk

from mod_patch import create_patch_archive, discover_workspace_modifications
from mod_patch_ui import CreatePatchDialog, ImportPatchDialog


def _settle(root, cycles=4):
    for _ in range(cycles):
        root.update_idletasks()
        root.update()


def _workspace(tmp_path: Path, name: str):
    ws = tmp_path / name
    root = ws / "zzdata_extracted"
    target = root / "ZZDATA" / "LANGUAGES" / "FE_ENGLISH.BIN"
    target.parent.mkdir(parents=True)
    return ws, root, target


def test_create_patch_dialog_lists_modified_files(tmp_path):
    ws, extracted, target = _workspace(tmp_path, "source")
    target.write_bytes(b"B" * 128)
    target.with_suffix(".BIN.bak").write_bytes(b"A" * 128)
    root = tk.Tk()
    root.withdraw()
    dialog = None
    try:
        dialog = CreatePatchDialog(
            root,
            extracted_root=extracted,
            workspace=ws,
            suite_version="Suite Test",
            log=lambda _line: None,
            run_background=lambda _title, func: func(),
            post_ui=lambda func: func(),
        )
        _settle(root)
        rows = dialog.tree.get_children("")
        assert len(rows) == 1
        assert "FE_ENGLISH.BIN" in dialog.tree.item(rows[0], "text")
        assert len(dialog.selected_ids) == 1
        assert dialog.create_button.instate(["!disabled"])
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
        root.destroy()


def test_import_patch_dialog_selects_compatible_component(tmp_path):
    source_ws, source_root, source = _workspace(tmp_path, "source")
    source.write_bytes(b"B" * 128)
    source.with_suffix(".BIN.bak").write_bytes(b"A" * 128)
    mods = discover_workspace_modifications(source_root, source_ws)
    patch = tmp_path / "test.hp2patch"
    create_patch_archive(mods, [mods[0].component_id], patch, {"title": "Test Patch"}, "Suite Test")

    target_ws, target_root, target = _workspace(tmp_path, "target")
    target.write_bytes(b"A" * 128)
    root = tk.Tk()
    root.withdraw()
    dialog = None
    try:
        dialog = ImportPatchDialog(
            root,
            patch_path=patch,
            extracted_root=target_root,
            workspace=target_ws,
            log=lambda _line: None,
            run_background=lambda _title, func: func(),
            post_ui=lambda func: func(),
            refresh_workspace=lambda: None,
            create_fast_iso=lambda: None,
        )
        _settle(root)
        assert dialog.inspection is not None
        assert dialog.inspection.components[0].status == "clean"
        assert len(dialog.selected_ids) == 1
        rows = dialog.tree.get_children("")
        assert "Clean" in dialog.tree.set(rows[0], "status")
    finally:
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
        root.destroy()


def test_workbench_has_patches_menu_with_create_and_import_actions():
    from main import WorkbenchApp

    app = WorkbenchApp()
    try:
        _settle(app)
        menubar = app.nametowidget(app.cget("menu"))
        menu_indices = [index for index in range(menubar.index("end") + 1) if menubar.type(index) != "tearoff"]
        labels = [menubar.entrycget(index, "label") for index in menu_indices]
        assert "Patches" in labels
        patch_index = menu_indices[labels.index("Patches")]
        patch_menu_name = menubar.entrycget(patch_index, "menu")
        patch_menu = app.nametowidget(patch_menu_name)
        patch_indices = [index for index in range(patch_menu.index("end") + 1) if patch_menu.type(index) != "tearoff"]
        patch_labels = [patch_menu.entrycget(index, "label") for index in patch_indices]
        assert patch_labels == ["Create a Patch...", "Import a Patch..."]
    finally:
        app.destroy()
