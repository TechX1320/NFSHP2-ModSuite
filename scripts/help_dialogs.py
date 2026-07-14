"""In-application help, credits, and project information dialogs.

The content in this module is intentionally data-driven so it can be reused by
Tk dialogs and checked by lightweight tests without launching the full suite.
"""

from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText


CREATOR_URL = "https://techx1320.carrd.co/"
SUPPORT_URL = "https://paypal.me/TechX1991"


@dataclass(frozen=True)
class CreditEntry:
    name: str
    contribution: str
    url: Optional[str] = None
    relationship: str = "Acknowledgement"


@dataclass(frozen=True)
class GuideSection:
    key: str
    title: str
    summary: str
    body: str


CREDIT_ENTRIES: tuple[CreditEntry, ...] = (
    CreditEntry(
        name="TechX1320 (Dave M.)",
        relationship="Project creator and lead researcher",
        contribution=(
            "Original project direction, extensive hands-on PS2 testing, reverse-engineering experiments, "
            "gameplay validation, feature design, QA feedback, and community coordination."
        ),
        url=CREATOR_URL,
    ),
    CreditEntry(
        name="OpenAI GPT-5.6 Thinking",
        relationship="Reverse-engineering and tooling assistance",
        contribution=(
            "Assistance with binary-analysis hypotheses, controlled patch design, Python tooling implementation, "
            "UI development, documentation, test planning, and iterative debugging."
        ),
    ),
    CreditEntry(
        name="Ekey (Christian Black) — NFS.BIN.Tool / NFS.Unpacker",
        relationship="External tool and archive-format reference",
        contribution=(
            "ZZDATA/ZDIR extraction workflow, filename-hash research, and the NFS.Unpacker utility currently used "
            "by the suite for the initial archive extraction step. NFS.Unpacker remains Ekey's work."
        ),
        url="https://github.com/Ekey/NFS.BIN.Tool",
    ),
    CreditEntry(
        name="Lovro Pleše (xan1242) — XNFSTPKTool",
        relationship="Open-source research reference (MIT)",
        contribution=(
            "General Need for Speed TexturePack research and format context used while investigating HP2 texture "
            "libraries. The Mod Suite uses its own HP2-specific Python implementation."
        ),
        url="https://github.com/xan1242/xnfstpktool",
    ),
    CreditEntry(
        name="Luigi Auriemma — QuickBMS",
        relationship="Compression and archive research reference",
        contribution=(
            "QuickBMS and its ea_comp support helped identify the compression family used by HP2 PS2 LZC files. "
            "The recommended Mod Suite workflow now uses a native Python codec and does not require QuickBMS."
        ),
        url="https://aluigi.altervista.org/quickbms.htm",
    ),
    CreditEntry(
        name="master801 — iml2iso",
        relationship="Legacy ISO-workflow code reference",
        contribution=(
            "Original Python IML-to-ISO workflow that informed the repository's legacy streaming replacement helper. "
            "The current recommended ISO builder does not depend on iml2iso."
        ),
        url="https://github.com/master801/iml2iso",
    ),
    CreditEntry(
        name="mrmaller1905 and the ResHax reverse-engineering community",
        relationship="Community research discussion",
        contribution=(
            "Public HP2 PS2 GEOMETRY.BIN/LZC/BUN and VIF-format discussion that provided useful context and a place "
            "for sharing early format questions and findings."
        ),
        url="https://reshax.com/topic/1184-need-for-speed-hot-pursuit-2-ps2-geometrybin-lzc-bun/",
    ),
    CreditEntry(
        name="PCSX2 Team and contributors",
        relationship="Runtime validation environment",
        contribution=(
            "The emulator used for rapid, repeatable gameplay testing of rebuilt ISOs, data edits, and reversible "
            "SLUS patches."
        ),
        url="https://pcsx2.net/",
    ),
    CreditEntry(
        name="MaxHwoy — Binary",
        relationship="Evaluated research tool",
        contribution=(
            "Binary was evaluated during early GLOBALB/LZC research. Its supported-game focus helped clarify that "
            "HP2 PS2 required a dedicated implementation. Binary is not bundled with the Mod Suite."
        ),
        url="https://nfsmods.xyz/mod/1638",
    ),
    CreditEntry(
        name="py7zr contributors",
        relationship="Optional Python dependency",
        contribution=(
            "Provides optional inspection support for community .7z car packages used by the Underground-to-HP2 "
            "conversion research workflow."
        ),
        url="https://github.com/miurahr/py7zr",
    ),
)


GUIDE_SECTIONS: tuple[GuideSection, ...] = (
    GuideSection(
        key="start",
        title="Start Here",
        summary="The safe, normal workflow from a clean ISO to a testable modded ISO.",
        body=(
            "1. Open an untouched NTSC-U Need for Speed: Hot Pursuit 2 PS2 ISO.\n"
            "2. Extract ISO archives. This creates the reusable workspace and copies SLUS_203.62, ZDIR.BIN, and ZZDATA.BIN.\n"
            "3. Unpack ZZDATA once. Existing valid extraction trees are detected and can be reused.\n"
            "4. Open supported files from the left browser or use the Mods menu.\n"
            "5. Save or apply changes into the workspace. Keep the original ISO untouched.\n"
            "6. Click Create ISO. The suite chooses the fast same-size writer or the growable archive builder automatically.\n"
            "7. Stop or reset PCSX2 before rebuilding an ISO that is currently mounted, then boot the exact output path shown in the log.\n\n"
            "The suite is an experimental workbench, not a one-click content generator. Make one controlled change at a time, read the log, "
            "and keep clean backups of important workspaces."
        ),
    ),
    GuideSection(
        key="workspace",
        title="Workspace, Backups, and Safety",
        summary="How the suite keeps source media separate from editable files.",
        body=(
            "Each source ISO receives its own workspace. The important areas are:\n\n"
            "• iso_archives — extracted disc-level files, including SLUS_203.62.\n"
            "• zzdata_extracted — editable files unpacked from ZZDATA.\n"
            "• build — patch reports, verification reports, cached offsets, and ISO-build output.\n"
            "• logs — timestamped session logs.\n\n"
            "Editors normally create .bak or feature-specific backup files before writing. Do not delete backups until the resulting ISO has "
            "been tested. The original ISO is never meant to be edited in place.\n\n"
            "Opening the workspace root, zzdata_extracted, or the inner ZZDATA folder is supported. Use Refresh when another program changes "
            "workspace files. Do not run Unpack ZZDATA again merely to refresh the file list."
        ),
    ),
    GuideSection(
        key="supported_files",
        title="Supported Files Browser",
        summary="The left panel routes known files to the editor that understands them.",
        body=(
            "The left browser is not a generic file manager. It indexes file types the suite can identify and routes a selected file to the "
            "appropriate tab. Double-click a file or use Open selected editor.\n\n"
            "The source label shows whether a file came from the extracted ZZDATA tree or the disc-level archive folder. Filters narrow the "
            "list without changing the workspace. A file appearing in the browser means the suite recognizes its role; it does not guarantee "
            "that every internal record is editable. Individual editors display their own confidence and safety restrictions."
        ),
    ),
    GuideSection(
        key="globalb",
        title="GLOBALB Car Editor",
        summary="Vehicle records, gearing, curves, references, and synchronized GLOBALB saves.",
        body=(
            "Use this tab for mapped vehicle-data records in GLOBALB.BUN/LZC. Confirmed or useful fields include individual forward ratios, "
            "non-zero sixth-gear behavior, the twelve-value power curve, top-speed bonus target, and geometry references.\n\n"
            "Some labels remain experimental because HP2 may derive behavior from several fields or runtime systems. Fields previously shown "
            "as final drive, idle/redline/limiter values were removed from the normal editor after QA failed to validate their old labels.\n\n"
            "Saving preserves the fixed-size structure, rebuilds the compressed companion, decompresses it again, and checks that the BUN/LZC "
            "pair is synchronized before accepting the write."
        ),
    ),
    GuideSection(
        key="bundle_strings",
        title="FRONTB / INGAMEB Strings",
        summary="Low-level fixed-slot string editing in frontend and in-race bundles.",
        body=(
            "This editor exposes mapped strings inside FRONTB and INGAMEB bundles. It is useful for labels, menu text, debug text, and controlled "
            "research where the replacement fits the existing byte capacity.\n\n"
            "Changing a visible label does not automatically restore the code behind a removed feature. UI objects, event handlers, and SLUS "
            "logic may be separate. Keep replacements within the displayed slot limit and verify the rebuilt synchronized pair."
        ),
    ),
    GuideSection(
        key="textures",
        title="Game Textures",
        summary="Preview, export, replace, and verify supported PS2 TexturePack records.",
        body=(
            "The Game textures tab can open standalone TEXTURES.BIN, DRIVTEX.BIN, DYNTEX.BIN, HUDTEX.BIN, and TSELECT.BIN libraries, plus "
            "TexturePacks embedded in FRONTB, GLOBALB, and INGAMEB bundles.\n\n"
            "Supported linear and mapped PS2-swizzled 4-bit/8-bit records can be previewed, exported to PNG, and replaced when the dimensions and "
            "storage layout are compatible. Imports preserve the original image slot, palette slot, TexturePack size, and containing file size.\n\n"
            "Respect the editor's warnings about shared image or palette storage, mipmaps, alpha, and read-only formats. A correct preview is not "
            "a substitute for testing the changed asset in PCSX2."
        ),
    ),
    GuideSection(
        key="language",
        title="Language Strings",
        summary="Edit fixed-capacity localized text records without moving IDs or offsets.",
        body=(
            "Use this tab for LANGUAGES/FE_*.BIN files. Filter by text or ID, stage several changes, and save them together. The editor validates "
            "CP1252 encoding and the existing byte capacity of every record.\n\n"
            "The tool does not expand the language table or relocate strings. Longer replacement text must fit the original slot. Export CSV "
            "before large localization passes and keep the clean backup available."
        ),
    ),
    GuideSection(
        key="cars3d",
        title="3D Cars",
        summary="Inspect car geometry, preview assemblies, replace controlled components, and edit wheel fitment.",
        body=(
            "The 3D Cars tab combines GEOMETRY.BIN/LZC inspection with GLOBALB wheel-placement data. It can export components, generate OBJ "
            "previews, and perform controlled imports that preserve the original topology and binary container layout.\n\n"
            "The safe OBJ replacement path requires the same vertex count, vertex order, triangle connectivity, and UV layout. It rewrites known "
            "position/UV streams rather than converting arbitrary modern models into HP2 format.\n\n"
            "The wheel-fitment editor changes mapped XYZ placement, radius, and width values. Always verify the geometry round trip and the "
            "synchronized GLOBALB pair before creating an ISO."
        ),
    ),
    GuideSection(
        key="tracks",
        title="Track Extractor",
        summary="Read-only extraction of track geometry, sections, splines, materials, and textures.",
        body=(
            "Open a TRACKB##.LZC/BUN and export an organized track package. The normal handoff includes named models, streaming sections, a "
            "complete flattened OBJ, decoded textures, manifests, and road/spline guides.\n\n"
            "Track export is currently read-only. The generated route and corridor files are research/reference assets, not an in-game route "
            "writer. For slower systems, import individual OBJ sections rather than the complete flattened scene. Recalculate normals in the "
            "destination 3D application when necessary."
        ),
    ),
    GuideSection(
        key="championship",
        title="Championship Events",
        summary="Structured campaign-event editing with validation and controlled randomization.",
        body=(
            "This tab maps Championship event records, completion requirements, rewards, eligibility, opponent rosters, lap counts, and related "
            "language strings. The structured editor is safer than raw offsets because it validates known record relationships.\n\n"
            "Batch and randomizer tools can change many events at once. Export an audit first, use a reproducible seed, and review compatibility "
            "requirements before applying. Variable rosters and unusual selectors carry more risk than simple redirects to existing retail data."
        ),
    ),
    GuideSection(
        key="hot_pursuit",
        title="Hot Pursuit Events",
        summary="Edit the Hot Pursuit event tree while preserving eligibility and compatibility rules.",
        body=(
            "The Hot Pursuit tab provides race-slot, eligibility, opponent, and randomizer tooling for the pursuit campaign. It shares concepts "
            "with the Championship editor but has additional police/pursuit constraints and opaque retail selectors.\n\n"
            "Use the compatibility bundle when recommended. Fair Chaos and similar presets include special handling for selectors that are not "
            "ordinary car IDs. Review the generated report rather than assuming every randomized event is equally safe."
        ),
    ),
    GuideSection(
        key="audio",
        title="MSB Engine Audio",
        summary="Experimental inspection and replacement of mapped engine-audio content.",
        body=(
            "The MSB tab is for mapped engine-audio banks and remains more experimental than the core archive and data editors. Preserve sample "
            "format, capacity, and bank structure. Test replacements in a disposable workspace and listen for missing loops, incorrect pitch, "
            "or crashes before combining audio changes with a larger mod."
        ),
    ),
    GuideSection(
        key="mods",
        title="Game Patches, Traffic Cars, Unlocks, and Cheats",
        summary="Reversible data and executable patches with status labels and original-byte checks.",
        body=(
            "The Mods dialog contains several distinct categories:\n\n"
            "• Traffic / Vehicle Unlocks — coordinated GLOBALB and compatibility changes for otherwise inaccessible vehicles.\n"
            "• Console SLUS Patches — same-size executable edits with original-byte validation and reversible variants.\n"
            "• Developer Tools — recovered or investigated retail development features.\n"
            "• Track / Replay Lab — research catalog for compiled authoring and replay systems.\n"
            "• Cheat Code Reference — retail controller codes; informational only.\n\n"
            "Status matters: PCSX2 Confirmed means the exact behavior was observed in the emulator. Experimental means a mapped patch exists but "
            "runtime behavior is incomplete or uncertain. Research means evidence exists without a safe activation patch.\n\n"
            "Confirmed examples include the restored Developer Debug Menu, Reset Car moved from Select to L3, and helicopter barrels redirected "
            "to DroppedSpikes. The attempted developer-camera triggers produced no observable camera change and should not be treated as working "
            "Free Cam features."
        ),
    ),
    GuideSection(
        key="patch_sharing",
        title="Create and Import Community Patches",
        summary="Package known workspace changes without distributing copyrighted base files.",
        body=(
            "Create a Patch records changed files and metadata relative to clean backups. Import a Patch validates the package and stages its "
            "contents into a compatible workspace.\n\n"
            "A shared patch should contain only the differences and project metadata needed to reproduce the modification. Do not distribute "
            "retail ISOs, complete SLUS executables, BIOS files, or unmodified game archives. Include the expected game region/version and clear "
            "test notes."
        ),
    ),
    GuideSection(
        key="build",
        title="Create ISO and Build Modes",
        summary="How the unified builder chooses the fastest safe output path.",
        body=(
            "Create ISO always asks for an output filename and never intentionally overwrites the source ISO.\n\n"
            "If every changed archive entry kept its original byte size, the suite uses the quick same-size updater and caches verified ZZDATA "
            "offsets for later builds. If an entry grew or shrank, it rebuilds ZDIR/ZZDATA and resizes the ISO tail automatically. SLUS edits "
            "must remain the original executable size.\n\n"
            "Read the final PASS lines and output SHA-256 information in the log/report. Stop PCSX2 before updating an ISO it has open."
        ),
    ),
    GuideSection(
        key="troubleshooting",
        title="Troubleshooting and Useful Reports",
        summary="What to collect when a build, editor, or runtime test fails.",
        body=(
            "Start with the Log tab and the timestamped session log under %LOCALAPPDATA%\\NFSHP2-Mod-Suite\\logs. Build-specific reports remain under the active workspace\\build folder. When "
            "reporting a problem, include the suite version, exact workflow, selected options, relevant report, and whether the failure occurred "
            "during editing, ISO creation, boot, or gameplay.\n\n"
            "Common checks:\n"
            "• Confirm NFS.Unpacker has its Projects/FileNames.list folder.\n"
            "• Confirm the workspace belongs to the ISO currently open.\n"
            "• Use Refresh after external file changes.\n"
            "• Stop PCSX2 before overwriting an existing test ISO.\n"
            "• Verify that BUN/LZC pairs are synchronized.\n"
            "• Test one patch or content edit at a time before combining changes."
        ),
    ),
)


def build_markdown_guide(app_name: str) -> str:
    lines = [f"# {app_name} — User Guide", "", "This guide is also available inside the application from **Help → Mod Suite Guide**.", ""]
    for section in GUIDE_SECTIONS:
        lines.extend((f"## {section.title}", "", section.summary, "", section.body, ""))
    return "\n".join(lines).rstrip() + "\n"


def build_markdown_credits(app_name: str) -> str:
    lines = [f"# {app_name} — Credits and Acknowledgements", ""]
    for entry in CREDIT_ENTRIES:
        lines.append(f"## {entry.name}")
        lines.append("")
        lines.append(f"**{entry.relationship}.** {entry.contribution}")
        if entry.url:
            lines.extend(("", entry.url))
        lines.append("")
    lines.extend(
        (
            "## Support development",
            "",
            "Optional donations are a thank-you for the time spent researching, testing, documenting, and maintaining the project.",
            "",
            SUPPORT_URL,
            "",
            "## Project and legal note",
            "",
            "Need for Speed, Hot Pursuit 2, Electronic Arts, Black Box, PlayStation, and related names are the property of their respective owners. "
            "This fan-made project is not affiliated with or endorsed by Electronic Arts, Black Box, Sony, or the PCSX2 project. No game ISO, BIOS, or retail game data should be distributed with the Mod Suite.",
            "",
            "Acknowledgement does not imply endorsement. Third-party licenses and redistribution permissions must still be reviewed before a public binary release.",
            "",
        )
    )
    return "\n".join(lines)


def _center_window(window: tk.Toplevel, parent: tk.Misc, width: int, height: int) -> None:
    parent.update_idletasks()
    x = max(0, parent.winfo_rootx() + (parent.winfo_width() - width) // 2)
    y = max(0, parent.winfo_rooty() + (parent.winfo_height() - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")


def _open_url(parent: tk.Misc, url: str) -> None:
    try:
        if not webbrowser.open_new_tab(url):
            raise RuntimeError("No web browser accepted the link.")
    except Exception as exc:
        try:
            parent.clipboard_clear()
            parent.clipboard_append(url)
        except Exception:
            pass
        messagebox.showinfo("Open link", f"The link could not be opened automatically.\n\n{url}\n\nIt has been copied to the clipboard when possible.\n\n{exc}", parent=parent)


def _open_local_file(parent: tk.Misc, path: Path) -> None:
    try:
        if not path.exists():
            raise FileNotFoundError(path)
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:
        messagebox.showerror("Open guide file", f"Could not open:\n{path}\n\n{exc}", parent=parent)


def _make_readonly_text(parent: tk.Misc, *, font: tuple[str, int] = ("Segoe UI", 10)) -> ScrolledText:
    text = ScrolledText(parent, wrap="word", font=font, padx=12, pady=10, borderwidth=1, relief="solid")
    text.configure(state="disabled")
    return text


def _replace_readonly_text(widget: tk.Text, content: str) -> None:
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", content)
    widget.configure(state="disabled")
    widget.yview_moveto(0.0)


def show_about_dialog(parent: tk.Misc, *, app_name: str, version: str) -> tk.Toplevel:
    dialog = tk.Toplevel(parent)
    dialog.title(f"About {app_name}")
    dialog.transient(parent)
    dialog.minsize(720, 560)
    _center_window(dialog, parent, 820, 650)

    header = ttk.Frame(dialog, padding=(18, 16, 18, 10))
    header.pack(fill="x")
    ttk.Label(header, text="NFS Hot Pursuit 2 PS2 Mod Suite", font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(header, text=f"Version {version}  •  Experimental community modding workbench", font=("Segoe UI", 10)).pack(anchor="w", pady=(3, 0))

    notebook = ttk.Notebook(dialog)
    notebook.pack(fill="both", expand=True, padx=16, pady=(0, 10))

    about_tab = ttk.Frame(notebook, padding=12)
    credits_tab = ttk.Frame(notebook, padding=12)
    links_tab = ttk.Frame(notebook, padding=12)
    notebook.add(about_tab, text="About")
    notebook.add(credits_tab, text="Credits")
    notebook.add(links_tab, text="Links & Support")

    about_text = _make_readonly_text(about_tab)
    about_text.pack(fill="both", expand=True)
    _replace_readonly_text(
        about_text,
        (
            "A Windows-focused research and modding workbench for the NTSC-U PlayStation 2 release of Need for Speed: Hot Pursuit 2.\n\n"
            "The suite combines archive extraction, synchronized BUN/LZC editing, vehicle data tools, texture and language editors, controlled "
            "3D geometry workflows, track export, campaign editors, reversible SLUS gameplay patches, patch sharing, and unified ISO creation.\n\n"
            "Development philosophy\n"
            "• Preserve the original ISO and create explicit workspace backups.\n"
            "• Prefer mapped, validated, reversible edits over blind binary changes.\n"
            "• Clearly label runtime confidence as PCSX2 Confirmed, Experimental, or Research.\n"
            "• Keep unsupported or unverified records read-only.\n"
            "• Document failed experiments so later research does not repeat the same assumptions.\n\n"
            "Compatibility\n"
            "Primary target: Need for Speed: Hot Pursuit 2, PS2 NTSC-U, SLUS_203.62. Other regions or revisions must not be assumed compatible.\n\n"
            "Important\n"
            "This is experimental software. Keep an untouched legal copy of the game, back up valuable workspaces, and test changes in PCSX2 "
            "before using them elsewhere. The Mod Suite does not include a game ISO or PlayStation 2 BIOS."
        ),
    )

    credits_tab.rowconfigure(0, weight=1)
    credits_tab.columnconfigure(0, weight=1)
    credits_text = _make_readonly_text(credits_tab, font=("Segoe UI", 9))
    credits_text.grid(row=0, column=0, sticky="nsew")
    credit_lines: list[str] = []
    for entry in CREDIT_ENTRIES:
        credit_lines.extend((entry.name, entry.relationship, entry.contribution, entry.url or "", ""))
    credit_lines.extend(
        (
            "Additional thanks",
            "The broader Need for Speed modding, PS2 reverse-engineering, Python, and preservation communities whose public tools, experiments, "
            "documentation, and forum discussions made this work possible.",
            "",
            "Acknowledgement does not imply endorsement. Third-party licenses and redistribution permissions must be reviewed before public packaging.",
        )
    )
    _replace_readonly_text(credits_text, "\n".join(credit_lines))

    link_buttons = ttk.Frame(credits_tab)
    link_buttons.grid(row=1, column=0, sticky="ew", pady=(10, 0))
    for index, entry in enumerate(entry for entry in CREDIT_ENTRIES if entry.url):
        button_label = entry.name.split(" — ")[0]
        if len(button_label) > 32:
            button_label = button_label[:31] + "…"
        ttk.Button(link_buttons, text=button_label, command=lambda url=entry.url: _open_url(dialog, url or "")).grid(
            row=index // 3, column=index % 3, sticky="ew", padx=3, pady=3
        )
        link_buttons.columnconfigure(index % 3, weight=1)

    ttk.Label(
        links_tab,
        text="Project links",
        font=("Segoe UI", 12, "bold"),
    ).pack(anchor="w")
    ttk.Label(
        links_tab,
        text=(
            "Dave's Carrd page is the stable project/contact link. It can point to the GitHub repository later without requiring a new Mod Suite build."
        ),
        wraplength=720,
        justify="left",
    ).pack(anchor="w", pady=(6, 12))
    ttk.Button(links_tab, text="Open TechX1320 project page", command=lambda: _open_url(dialog, CREATOR_URL)).pack(fill="x", pady=4)

    ttk.Separator(links_tab).pack(fill="x", pady=18)
    ttk.Label(links_tab, text="Support development", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(
        links_tab,
        text=(
            "The Mod Suite is free community software. Optional donations are a thank-you for the time spent researching, testing, documenting, "
            "and maintaining the project; they do not purchase game files, support guarantees, or exclusive features."
        ),
        wraplength=720,
        justify="left",
    ).pack(anchor="w", pady=(6, 12))
    ttk.Button(links_tab, text="Donate through PayPal.Me", command=lambda: _open_url(dialog, SUPPORT_URL)).pack(fill="x", pady=4)
    ttk.Label(links_tab, text=SUPPORT_URL, font=("Consolas", 9)).pack(anchor="center", pady=(5, 0))

    ttk.Separator(links_tab).pack(fill="x", pady=18)
    ttk.Label(
        links_tab,
        text=(
            "Need for Speed, Hot Pursuit 2, Electronic Arts, Black Box, PlayStation, and related names are property of their respective owners. "
            "This fan-made project is not affiliated with or endorsed by Electronic Arts, Black Box, Sony, or PCSX2."
        ),
        wraplength=720,
        justify="left",
    ).pack(anchor="w")

    footer = ttk.Frame(dialog, padding=(16, 0, 16, 14))
    footer.pack(fill="x")
    ttk.Button(footer, text="Close", command=dialog.destroy).pack(side="right")
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    return dialog


def show_user_guide_dialog(
    parent: tk.Misc,
    *,
    app_name: str,
    guide_path: Optional[Path] = None,
    initial_section: str = "start",
) -> tk.Toplevel:
    dialog = tk.Toplevel(parent)
    dialog.title(f"{app_name} — Mod Suite Guide")
    dialog.transient(parent)
    dialog.minsize(860, 600)
    _center_window(dialog, parent, 1100, 760)

    header = ttk.Frame(dialog, padding=(16, 14, 16, 8))
    header.pack(fill="x")
    ttk.Label(header, text="Mod Suite Guide", font=("Segoe UI", 17, "bold")).pack(side="left")
    ttk.Label(header, text="What each area changes, what it does not change, and how to work safely.").pack(side="left", padx=(14, 0), pady=(6, 0))

    search_frame = ttk.Frame(dialog, padding=(16, 0, 16, 8))
    search_frame.pack(fill="x")
    ttk.Label(search_frame, text="Find:").pack(side="left")
    search_var = tk.StringVar()
    search_entry = ttk.Entry(search_frame, textvariable=search_var)
    search_entry.pack(side="left", fill="x", expand=True, padx=(6, 0))

    paned = ttk.PanedWindow(dialog, orient="horizontal")
    paned.pack(fill="both", expand=True, padx=16, pady=(0, 10))

    left = ttk.Frame(paned, padding=4)
    right = ttk.Frame(paned, padding=4)
    paned.add(left, weight=1)
    paned.add(right, weight=4)

    left.rowconfigure(0, weight=1)
    left.columnconfigure(0, weight=1)
    section_list = tk.Listbox(left, exportselection=False, activestyle="none", font=("Segoe UI", 10))
    section_scroll = ttk.Scrollbar(left, orient="vertical", command=section_list.yview)
    section_list.configure(yscrollcommand=section_scroll.set)
    section_list.grid(row=0, column=0, sticky="nsew")
    section_scroll.grid(row=0, column=1, sticky="ns")

    right.rowconfigure(2, weight=1)
    right.columnconfigure(0, weight=1)
    title_var = tk.StringVar()
    summary_var = tk.StringVar()
    ttk.Label(right, textvariable=title_var, font=("Segoe UI", 16, "bold")).grid(row=0, column=0, sticky="w", padx=8, pady=(4, 0))
    ttk.Label(right, textvariable=summary_var, wraplength=760, justify="left").grid(row=1, column=0, sticky="ew", padx=8, pady=(4, 8))
    body_text = _make_readonly_text(right)
    body_text.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 4))

    visible_sections: list[GuideSection] = []

    def show_section(section: GuideSection) -> None:
        title_var.set(section.title)
        summary_var.set(section.summary)
        _replace_readonly_text(body_text, section.body)

    def rebuild_list(*_args: object) -> None:
        query = search_var.get().strip().casefold()
        selected_key = None
        selection = section_list.curselection()
        if selection and selection[0] < len(visible_sections):
            selected_key = visible_sections[selection[0]].key
        visible_sections.clear()
        section_list.delete(0, "end")
        for section in GUIDE_SECTIONS:
            haystack = f"{section.title}\n{section.summary}\n{section.body}".casefold()
            if query and query not in haystack:
                continue
            visible_sections.append(section)
            section_list.insert("end", section.title)
        if not visible_sections:
            title_var.set("No matching guide section")
            summary_var.set("Try a broader search term.")
            _replace_readonly_text(body_text, "")
            return
        target_index = 0
        if selected_key:
            for index, section in enumerate(visible_sections):
                if section.key == selected_key:
                    target_index = index
                    break
        section_list.selection_set(target_index)
        section_list.activate(target_index)
        section_list.see(target_index)
        show_section(visible_sections[target_index])

    def on_select(_event: object = None) -> None:
        selection = section_list.curselection()
        if selection and selection[0] < len(visible_sections):
            show_section(visible_sections[selection[0]])

    search_var.trace_add("write", rebuild_list)
    section_list.bind("<<ListboxSelect>>", on_select)
    rebuild_list()
    for index, section in enumerate(visible_sections):
        if section.key == initial_section:
            section_list.selection_clear(0, "end")
            section_list.selection_set(index)
            section_list.activate(index)
            section_list.see(index)
            show_section(section)
            break

    footer = ttk.Frame(dialog, padding=(16, 0, 16, 14))
    footer.pack(fill="x")
    if guide_path is not None:
        ttk.Button(footer, text="Open Markdown guide", command=lambda: _open_local_file(dialog, guide_path)).pack(side="left")
    ttk.Button(footer, text="Close", command=dialog.destroy).pack(side="right")
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    search_entry.focus_set()
    return dialog
