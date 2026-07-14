# Release Cleanup Summary — v0.13.0-beta.1

## Material changes

- Added a single application/version source in `scripts/app_metadata.py`.
- Added source/frozen resource resolution and writable per-user directories in `scripts/app_paths.py`.
- Moved settings, logs, user-managed tools, and new workspaces to `%LOCALAPPDATA%\NFSHP2-Mod-Suite` on Windows.
- Added atomic settings writes and one-time legacy `settings.json` migration.
- Corrected frozen patch-registry and user-guide resource lookup.
- Added a repeatable PyInstaller spec, Windows build script, version-resource generator, release packager, and CI definitions.
- Added public repository documents, templates, dependency files, and legal notices.
- Added focused release-infrastructure regression tests.
- Removed failed developer-camera experiments from normal user-facing patch selection while retaining low-level manifests for detection/restoration and historical research.
- Preserved the confirmed L3 Reset Car patch as a public option.

## Files removed

- `tools/NFS.Unpacker.exe` and its adjacent `Projects` data: upstream redistribution permission was not explicit enough to justify bundling.
- `scripts/dvd_streaming_replacement.py`: unused legacy helper with an unavailable `iml` dependency and no active application import.
- Generated caches and local build outputs are excluded from release archives.

## Files moved

- Root version/QA reports (`V*.md`, `V*.csv`, `V*.json`, `V*.txt`) → `docs/history/releases/`
- Legacy `reports/` → `docs/history/reports/`
- Reverse-engineering reports and artifacts → `docs/research/`
- Project-owned screenshots → `docs/screenshots/`
- User workflow/guide documents → `docs/user-guide/`
- Credits → `docs/developer/`

No useful reverse-engineering history was intentionally deleted.

## Consolidated behavior

- UI title, About dialog, logs, packaging names, version metadata, and release documentation now consume one version constant.
- Resource lookup now follows one source/PyInstaller-safe path model.
- Settings load/save now follows one writable, atomic path model.

## Behavior intentionally unchanged

- Confirmed SLUS patch bytes, validation rules, dependency rules, conflicts, backup creation, transactional writes, and exact retail restoration.
- ISO safety model and separate-output workflow.
- Existing editor semantics and archive codecs.
- Existing workspace compatibility where practical.
- Research manifests needed to detect or restore old failed camera-test builds.
- Broad exception guards in high-risk legacy UI areas where rewriting them would create release regression risk.

## Remaining technical debt and blockers

- `main.py` remains a large Tkinter application and should be modularized incrementally after the public beta, not during this stabilization pass.
- A known import cycle remains between mesh/track research modules.
- Several broad exception handlers remain and should be narrowed as fixture coverage improves.
- Some long-running operations still depend on older callback patterns and need continued UI responsiveness testing with real workspaces.
- `NFS.Unpacker` must be downloaded separately and kept with its `Projects/FileNames.list` data.
- No project-owned application icon was present, so the build intentionally uses the platform/PyInstaller default rather than inventing or copying an asset.
- Native Windows packaging and packaged GUI smoke testing are still required.
- Representative clean-ISO creation and PCSX2 testing are still required before a wider release.
