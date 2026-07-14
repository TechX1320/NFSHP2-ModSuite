from __future__ import annotations

from types import SimpleNamespace

from texture_editor import HP2TextureEditorFrame


def _editor_for_name(name: str):
    editor = HP2TextureEditorFrame.__new__(HP2TextureEditorFrame)
    editor.pack = object()
    editor.selected_entry = lambda: SimpleNamespace(name=name)
    calls: list[str] = []
    editor.import_skin_pair_png = lambda: calls.append("pair")
    editor.import_selected_png = lambda: calls.append("single")
    return editor, calls


def test_smart_import_routes_numbered_skin_to_companion_pair() -> None:
    editor, calls = _editor_for_name("VAUXHALL_SKIN2B")
    editor.import_png_smart()
    assert calls == ["pair"]


def test_smart_import_keeps_non_skin_single_texture_support() -> None:
    editor, calls = _editor_for_name("VAUXHALL_SHADOWIG")
    editor.import_png_smart()
    assert calls == ["single"]
