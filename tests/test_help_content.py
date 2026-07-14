from __future__ import annotations

from help_dialogs import (
    CREDIT_ENTRIES,
    CREATOR_URL,
    GUIDE_SECTIONS,
    SUPPORT_URL,
    build_markdown_credits,
    build_markdown_guide,
)


def test_required_primary_credits_and_links_are_present() -> None:
    names = {entry.name for entry in CREDIT_ENTRIES}
    assert "TechX1320 (Dave M.)" in names
    assert "OpenAI GPT-5.6 Thinking" in names
    assert any("NFS.BIN.Tool" in name for name in names)
    assert any("XNFSTPKTool" in name for name in names)
    assert any("QuickBMS" in name for name in names)
    assert CREATOR_URL.startswith("https://")
    assert SUPPORT_URL == "https://paypal.me/TechX1991"


def test_guide_covers_primary_editor_and_safety_areas() -> None:
    keys = {section.key for section in GUIDE_SECTIONS}
    assert {
        "start",
        "workspace",
        "globalb",
        "textures",
        "language",
        "cars3d",
        "tracks",
        "championship",
        "hot_pursuit",
        "audio",
        "mods",
        "build",
        "troubleshooting",
    }.issubset(keys)


def test_guide_is_honest_about_camera_research() -> None:
    mods = next(section for section in GUIDE_SECTIONS if section.key == "mods")
    assert "no observable camera change" in mods.body
    assert "not be treated as working Free Cam" in mods.body


def test_markdown_generators_include_current_content() -> None:
    guide = build_markdown_guide("Test Suite")
    credits = build_markdown_credits("Test Suite")
    assert guide.startswith("# Test Suite — User Guide")
    assert "## Game Textures" in guide
    assert "## Create ISO and Build Modes" in guide
    assert credits.startswith("# Test Suite — Credits and Acknowledgements")
    assert CREATOR_URL in credits
    assert SUPPORT_URL in credits
