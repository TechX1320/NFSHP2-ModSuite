# Architecture and Release Audit — v0.13.0-beta.1

Audit date: 2026-07-13  
Authoritative input: v0.12.53 project ZIP

## Executive summary

The project is a functioning, test-backed Tkinter desktop application with a large but coherent feature set. The release baseline passed 157 tests before modification. The main release risks were repository hygiene, writable paths inside the application directory, duplicated version identity, unlicensed third-party binary redistribution, failed camera experiments exposed as selectable patches, and the absence of a reproducible Windows package definition.

The cleanup remained conservative. Patch bytes, editor behavior, archive codecs, ISO writers, and confirmed modding workflows were not redesigned.

## Repository structure after cleanup

```text
main.py                         application entry point
a scripts/                     all implementation modules and release helpers
scripts/data/                  SLUS patch registry data
tests/                         unit, fixture, and UI-layout tests
docs/user-guide/               current public guides
docs/developer/                architecture, credits, and release process
docs/research/                 reverse-engineering notes and artifacts
docs/release-notes/            current public release notes
docs/history/                  archived version-specific QA/history
docs/screenshots/              project-owned screenshots
packaging/                     PyInstaller spec
.github/                       CI, issue, and pull-request templates
tools/                         external-tool setup instructions only
```

`main.py` remains the only root-level Python file.

## Entry points

- `main.py` — primary Tkinter workbench and `--iso` command-line option
- `START_MOD_SUITE.bat` — source-tree convenience launcher
- `build_windows.bat` — test, metadata generation, PyInstaller build, and ZIP packaging
- `scripts/package_release.py` — deterministic source/repository/release ZIP generation
- Several modules under `scripts/` retain deliberate CLI diagnostic modes.

## UI framework

The application uses Python's standard-library `tkinter`/`ttk`. Long operations are dispatched to daemon worker threads, and UI updates are marshaled through a main-thread queue. The release pass added explicit shutdown handling for the repeating UI pump.

## Major modules

- `main.py` — ISO workflow, top-level workbench, GLOBALB/SLUS/MSB editors, direct ISO writer, settings/log integration
- `traffic_unlocker.py` / `slus_game_patches.py` — reversible traffic and executable patch management
- `championship_*` and `hot_pursuit_*` — campaign exploration, editing, validation, and randomization
- `texture_editor.py`, `hp2_tpk.py`, `game_texture_source.py` — texture decoding and replacement
- `car_geometry.py`, `car_assembly.py`, `hp2_mesh.py`, `hp2_obj_import.py` — geometry inspection/replacement
- `track_extractor.py`, `track_splines.py` — track export and research
- `hp2_growing_archive.py`, `iso9660_tail_growth.py`, `zzdata_index.py` — rebuilt/growing archive and ISO support
- `mod_patch.py` / `mod_patch_ui.py` — community patch packaging and transactional import
- `app_metadata.py` / `app_paths.py` — authoritative version identity and source/packaged path handling

## Dependencies

Runtime:

- Python standard library, including Tk/Tcl
- `py7zr` only for optional `.7z` community car-package inspection

Build/development:

- `pytest`
- `PyInstaller`

External executable:

- Ekey `NFS.Unpacker.exe` with adjacent `Projects/FileNames.list` — required for initial ZZDATA extraction only

The built-in EA COMP/LZC codec and automatic ISO builder do not require QuickBMS, pyBIG, NFS.Packer, CD/DVDGen, or iml2iso.

## Existing tests

Baseline before cleanup: **157 passed, 93 skipped**. Skips are primarily for unavailable proprietary fixtures, large game data, and GUI/environment-dependent cases. The release pass added tests for version identity, resource paths, writable settings, missing-tool handling, public patch exposure, packaging files, and external-binary exclusion.

## Versioning

Before cleanup, `APP_VERSION` was embedded directly in `main.py`, while documentation repeated version strings. `scripts/app_metadata.py` is now the authoritative programmatic source used by the UI, generated Windows metadata, build names, and release scripts.

The release is named **0.13.0-beta.1** rather than 1.0 because this is the first public packaging pass, some fixture/UI tests remain skipped, several advanced workflows are still research-oriented, and no new PCSX2 gameplay validation was performed during cleanup.

## Configuration and workspace behavior

Before cleanup:

- `settings.json`, logs, tools, and new workspaces lived under the source/application directory.
- This could fail in a read-only install or PyInstaller location.

After cleanup:

- Writable data defaults to `%LOCALAPPDATA%\NFSHP2-Mod-Suite` on Windows.
- `NFSHP2_MOD_SUITE_HOME` provides an explicit override.
- Settings writes are atomic.
- A legacy source-tree `settings.json` is imported once when no new settings file exists.
- Existing absolute workspace mappings remain usable; large workspaces are not moved automatically.

## Hardcoded paths

No developer-machine absolute paths were found in active behavior. Example `C:\Tools\...` text remains only in CLI documentation. Game-specific internal paths and the NTSC-U serial are intentionally hardcoded because the current patch registry is version-specific.

## Duplicate and dead code

- The root README contained accumulated release notes and was replaced by a current public README; historical notes were moved rather than deleted.
- The unused `scripts/dvd_streaming_replacement.py` was removed. It was a legacy drop-in derivative of another project, imported an unavailable `iml` package, and was not referenced by the current workflow.
- Compatibility/diagnostic utilities that are not part of the primary UI were retained when removal could erase useful research behavior.

## Circular imports

One import cycle remains:

```text
hp2_mesh -> track_extractor -> hp2_mesh
```

The return import in `track_extractor` is function-local, so current imports and tests succeed. Refactoring shared chunk helpers into a neutral module is recommended later, but doing so during release cleanup would create unnecessary geometry/track regression risk.

## Exception handling and silent failures

Static inspection found 92 broad `except Exception` handlers, concentrated in `main.py` and campaign/UI modules. Many intentionally protect optional GUI cleanup, best-effort parsing, rollback, or compatibility paths. Some still suppress detail or return a generic message.

Material release changes:

- Settings save failures now raise an actionable path-specific error.
- Session logs use a writable location.
- Worker exceptions continue to write details to the session log and show a concise dialog.

Remaining recommendation: gradually replace broad handlers in binary-writing and rollback paths with targeted exceptions while preserving transaction safety.

## Threading and UI-thread risks

The main workbench uses three background-thread creation sites. The central `post_ui` queue keeps Tk mutations on the owning thread. The release pass added a shutdown flag and cancels the repeating UI pump on close. Individual child widgets still schedule several `after_idle` layout callbacks; they passed the headless launch/dialog/close smoke test.

## File handles and temporary files

Most active binary operations use context managers. Preview audio writes to a named temp directory and can remain until operating-system cleanup. Settings use atomic temp-file replacement and remove failed temporary files. Large ISO operations already use explicit rollback/report behavior; no change was made to their patch semantics.

## User-data and backup risks

High-impact writes are guarded by original-byte checks, same-size validation where required, dedicated `.bak` files, transactional pair writes, or rollback snapshots. The suite creates a separate output ISO through a Save dialog. The remaining user risk is selecting an existing output path or manually modifying workspace backups; documentation now emphasizes keeping an independent clean source copy.

## Packaging blockers found

- No PyInstaller spec or repeatable Windows build script
- Resource paths assumed source-tree locations
- Writable files targeted the install directory
- Third-party unpacker binary and filename database were bundled without an explicit redistribution license
- No authoritative version metadata
- No current public README/legal/security/contribution files
- Historical documentation overwhelmed the root

These blockers were addressed except for producing a Windows executable in the Linux audit environment. The repository includes a Windows-only build and CI workflow because PyInstaller is not a cross-compiler.

## Licensing and redistribution

- Project source: MIT License, copyright Dave Myers / TechX1320
- `py7zr`: LGPL-2.1-or-later runtime dependency, installed rather than vendored
- `NFS.BIN.Tool`: external download only; binary and `Projects` database removed because explicit redistribution permission was not established
- Legacy iml2iso-derived helper: removed from public source
- No game ISO, SLUS, BIOS, extracted asset, SDK, personal log, or workspace is included

## Release recommendation

Publish as **v0.13.0-beta.1** to a limited technical-testing audience. Build the Windows artifact on a clean Windows host, perform the packaged smoke test described in `RELEASE_CHECKLIST.md`, and repeat a representative clean-ISO/PCSX2 workflow before a wider announcement.
