# NFS HP2 PS2 Mod Suite v0.13.0-beta.1 — User Guide

This guide is also available inside the application from **Help → Mod Suite Guide**.

## Start Here

The safe, normal workflow from a clean ISO to a testable modded ISO.

1. Open an untouched NTSC-U Need for Speed: Hot Pursuit 2 PS2 ISO.
2. Extract ISO archives. This creates the reusable workspace and copies SLUS_203.62, ZDIR.BIN, and ZZDATA.BIN.
3. Unpack ZZDATA once. Existing valid extraction trees are detected and can be reused.
4. Open supported files from the left browser or use the Mods menu.
5. Save or apply changes into the workspace. Keep the original ISO untouched.
6. Click Create ISO. The suite chooses the fast same-size writer or the growable archive builder automatically.
7. Stop or reset PCSX2 before rebuilding an ISO that is currently mounted, then boot the exact output path shown in the log.

The suite is an experimental workbench, not a one-click content generator. Make one controlled change at a time, read the log, and keep clean backups of important workspaces.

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

The left browser is not a generic file manager. It indexes file types the suite can identify and routes a selected file to the appropriate tab. Double-click a file or use Open selected editor.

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

Create ISO always asks for an output filename and never intentionally overwrites the source ISO.

If every changed archive entry kept its original byte size, the suite uses the quick same-size updater and caches verified ZZDATA offsets for later builds. If an entry grew or shrank, it rebuilds ZDIR/ZZDATA and resizes the ISO tail automatically. SLUS edits must remain the original executable size.

Read the final PASS lines and output SHA-256 information in the log/report. Stop PCSX2 before updating an ISO it has open.

## Troubleshooting and Useful Reports

What to collect when a build, editor, or runtime test fails.

Start with the Log tab and the timestamped session log under %LOCALAPPDATA%\\NFSHP2-Mod-Suite\\logs. Build-specific reports remain under the active workspace\\build folder. When reporting a problem, include the suite version, exact workflow, selected options, relevant report, and whether the failure occurred during editing, ISO creation, boot, or gameplay.

Common checks:
• Confirm NFS.Unpacker has its Projects/FileNames.list folder.
• Confirm the workspace belongs to the ISO currently open.
• Use Refresh after external file changes.
• Stop PCSX2 before overwriting an existing test ISO.
• Verify that BUN/LZC pairs are synchronized.
• Test one patch or content edit at a time before combining changes.
