# NFS HP2 PS2 Mod Suite v0.14.0-beta.9 — User Guide

This guide is also available inside the application from **Help → Mod Suite Guide**.

## Start Here

The safe, normal workflow from a clean ISO to a testable modded ISO.

1. Open an untouched NTSC-U Need for Speed: Hot Pursuit 2 PS2 ISO.
2. In Car data, double-click GLOBALB.LZC on the left. The cache loads its BUN companion automatically.
3. Edit one vehicle and use Save / Sync BUN + LZC. Wait for confirmation.
4. Review edits compares saved files with the source. Unsaved editor fields are excluded.
5. Stop PCSX2, press Ctrl+S, and choose a separate output ISO. Boot that exact path.
6. Reopen the clean source to resume. Use Ctrl+Shift+S for an independent output.

Full extraction is optional under Tools → Open ISO in legacy mode. The optional filename list can resolve additional paths. Export an ISO index report if expected files are missing.

## Add cars

Use **Mods → NFS Edition wizard…** to create a single-paint HP edition from any original car or choose **Queue missing BMWs**. For a PC Underground visual import, run **INSTALL_MODEL_TOOLS.bat** before launching the suite. In **Mods → Add Underground 1 car…**, choose the ZIP, build the preview and queue the new model.

Review the extra slots, then choose **Apply to workspace**. Click **Save ISO** when ready. If you tune a new slot in Car data, use **Save / Sync BUN + LZC** before saving the ISO. The suite never runs an installer from a mod package.

Use **Tools → Check / back up game save…** with PCSX2 closed. Keep a separate card for testing. Expanded rosters request a different profile folder from the original game. A new slot list may start a fresh profile. See the [test checklist](DIRECT_ISO.md) for counts, save checks and limitations.

## Workspace, Backups, and Safety

How the suite keeps source media separate from editable files.

Each source ISO receives its own workspace. The important areas are:

• iso_archives — extracted disc-level files, including SLUS_203.62.
• zzdata_extracted — editable files unpacked from ZZDATA.
• build — patch reports, verification reports, cached offsets, and ISO-build output.
• logs — timestamped session logs.

Editors normally create .bak or feature-specific backup files before writing. Do not delete backups until the resulting ISO has been tested. The original ISO is never meant to be edited in place.

Opening the workspace root, zzdata_extracted, or the inner ZZDATA folder is supported. Use Refresh when another program changes workspace files. Do not run Unpack ZZDATA again merely to refresh the file list.

## Supported Files Browser

The left panel routes known files to the editor that understands them.

The left browser is not a generic file manager. It indexes file types the suite can identify and routes a selected file to the appropriate tab. Double-click a file or use Open selected file.

The source label shows whether a file came from the extracted ZZDATA tree or the disc-level archive folder. Filters narrow the list without changing the workspace. A file appearing in the browser means the suite recognizes its role; it does not guarantee that every internal record is editable. Individual editors display their own confidence and safety restrictions.

## GLOBALB Car Editor

Vehicle records, gearing, curves, references, and synchronized GLOBALB saves.

Use this tab for mapped vehicle-data records in GLOBALB.BUN/LZC. Confirmed or useful fields include individual forward ratios, non-zero sixth-gear behavior, the twelve-value power curve, top-speed bonus target, and geometry references.

Some labels remain experimental because HP2 may derive behavior from several fields or runtime systems. Fields previously shown as final drive, idle/redline/limiter values were removed from the normal editor after QA failed to validate their old labels.

Saving preserves the fixed-size structure, rebuilds the compressed companion, decompresses it again, and checks that the BUN/LZC pair is synchronized before accepting the write.

## FRONTB / INGAMEB Strings

Low-level fixed-slot string editing in frontend and in-race bundles.

This editor exposes mapped strings inside FRONTB and INGAMEB bundles. It is useful for labels, menu text, debug text, and controlled research where the replacement fits the existing byte capacity.

Changing a visible label does not automatically restore the code behind a removed feature. UI objects, event handlers, and SLUS logic may be separate. Keep replacements within the displayed slot limit and verify the rebuilt synchronized pair.

## Game Textures

Preview, export, replace, and verify supported PS2 TexturePack records.

The Game textures tab can open standalone TEXTURES.BIN, DRIVTEX.BIN, DYNTEX.BIN, HUDTEX.BIN, and TSELECT.BIN libraries, plus TexturePacks embedded in FRONTB, GLOBALB, and INGAMEB bundles.

Supported linear and mapped PS2-swizzled 4-bit/8-bit records can be previewed, exported to PNG, and replaced when the dimensions and storage layout are compatible. Imports preserve the original image slot, palette slot, TexturePack size, and containing file size.

Respect the editor's warnings about shared image or palette storage, mipmaps, alpha, and read-only formats. A correct preview is not a substitute for testing the changed asset in PCSX2.

## Language Strings

Edit fixed-capacity localized text records without moving IDs or offsets.

Use this tab for LANGUAGES/FE_*.BIN files. Filter by text or ID, stage several changes, and save them together. The editor validates CP1252 encoding and the existing byte capacity of every record.

The tool does not expand the language table or relocate strings. Longer replacement text must fit the original slot. Export CSV before large localization passes and keep the clean backup available.

## 3D Cars

Inspect car geometry, preview assemblies, replace controlled components, and edit wheel fitment.

The 3D Cars tab combines GEOMETRY.BIN/LZC inspection with GLOBALB wheel-placement data. It can export components, generate OBJ previews, and perform controlled imports that preserve the original topology and binary container layout.

The safe OBJ replacement path requires the same vertex count, vertex order, triangle connectivity, and UV layout. It rewrites known position/UV streams rather than converting arbitrary modern models into HP2 format.

The wheel-fitment editor changes mapped XYZ placement, radius, and width values. Always verify the geometry round trip and the synchronized GLOBALB pair before creating an ISO.

## Track Extractor

Read-only extraction of track geometry, sections, splines, materials, and textures.

Open a TRACKB##.LZC/BUN and export an organized track package. The normal handoff includes named models, streaming sections, a complete flattened OBJ, decoded textures, manifests, and road/spline guides.

Track export is currently read-only. The generated route and corridor files are research/reference assets, not an in-game route writer. For slower systems, import individual OBJ sections rather than the complete flattened scene. Recalculate normals in the destination 3D application when necessary.

## Championship Events

Structured campaign-event editing with validation and controlled randomization.

This tab maps Championship event records, completion requirements, rewards, eligibility, opponent rosters, lap counts, and related language strings. The structured editor is safer than raw offsets because it validates known record relationships.

Batch and randomizer tools can change many events at once. Export an audit first, use a reproducible seed, and review compatibility requirements before applying. Variable rosters and unusual selectors carry more risk than simple redirects to existing retail data.

## Hot Pursuit Events

Edit the Hot Pursuit event tree while preserving eligibility and compatibility rules.

The Hot Pursuit tab provides race-slot, eligibility, opponent, and randomizer tooling for the pursuit campaign. It shares concepts with the Championship editor but has additional police/pursuit constraints and opaque retail selectors.

Use the compatibility bundle when recommended. Fair Chaos and similar presets include special handling for selectors that are not ordinary car IDs. Review the generated report rather than assuming every randomized event is equally safe.

## MSB Engine Audio

Experimental inspection and replacement of mapped engine-audio content.

The MSB tab is for mapped engine-audio banks and remains more experimental than the core archive and data editors. Preserve sample format, capacity, and bank structure. Test replacements in a disposable workspace and listen for missing loops, incorrect pitch, or crashes before combining audio changes with a larger mod.

## Game Patches, Traffic Cars, Unlocks, and Cheats

Reversible data and executable patches with status labels and original-byte checks.

The Mods dialog contains several distinct categories:

• Traffic / Vehicle Unlocks — coordinated GLOBALB and compatibility changes for otherwise inaccessible vehicles.
• Console SLUS Patches — same-size executable edits with original-byte validation and reversible variants.
• Developer Tools — recovered or investigated retail development features.
• Track / Replay Lab — research catalog for compiled authoring and replay systems.
• Cheat Code Reference — retail controller codes; informational only.

Status matters: PCSX2 Confirmed means the exact behavior was observed in the emulator. Experimental means a mapped patch exists but runtime behavior is incomplete or uncertain. Research means evidence exists without a safe activation patch.

Confirmed examples include the restored Developer Debug Menu, Reset Car moved from Select to L3, and helicopter barrels redirected to DroppedSpikes. The attempted developer-camera triggers produced no observable camera change and should not be treated as working Free Cam features.

## Create and Import Community Patches

Package known workspace changes without distributing copyrighted base files.

Create a Patch records changed files and metadata relative to clean backups. Import a Patch validates the package and stages its contents into a compatible workspace.

A shared patch should contain only the differences and project metadata needed to reproduce the modification. Do not distribute retail ISOs, complete SLUS executables, BIOS files, or unmodified game archives. Include the expected game region/version and clear test notes.

## Create ISO and Build Modes

How the unified builder chooses the fastest safe output path.

Save ISO creates a separate image the first time. Subsequent saves update changed sectors in a verified working copy. Save ISO As lets you choose another destination. A change that needs more sectors streams the new archive into a fresh image and may take longer. Leave space for a full copy.

Shut down the game before saving. A failed or interrupted in-place update should be discarded. Use Save ISO As with a fresh name to recover from the clean image and your cached edits.

In legacy mode, Save ISO uses the existing unpacked workspace and its automatic build selector.

## Troubleshooting and Useful Reports

What to collect when a build, editor, or runtime test fails.

Start with the Log tab and the timestamped session log under %LOCALAPPDATA%\NFSHP2-Mod-Suite\logs. Build-specific reports remain under the active workspace\build folder. When reporting a problem, include the suite version, exact workflow, selected options, relevant report, and whether the failure occurred during editing, ISO creation, boot, or gameplay.

Common checks:
• Confirm NFS.Unpacker has its Projects/FileNames.list folder.
• Confirm the workspace belongs to the ISO currently open.
• Use Refresh after external file changes.
• Stop PCSX2 before overwriting an existing test ISO.
• Verify that BUN/LZC pairs are synchronized.
• Test one patch or content edit at a time before combining changes.
