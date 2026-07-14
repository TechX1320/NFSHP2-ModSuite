# Changelog

All notable public-release changes are documented here. Historical development notes are preserved under `docs/history/releases/`.

## 0.13.0-beta.1 — 2026-07-13

### Release engineering

- Added a single authoritative version module used by the UI and packaging.
- Moved settings, logs, optional tools, and new workspaces to a writable per-user data directory.
- Added atomic settings writes and one-time migration from legacy source-tree settings.
- Added PyInstaller spec, Windows build script, generated Windows version metadata, and GitHub Actions workflows.
- Added release, development, security, contribution, legal, and issue-template documentation.
- Reorganized historical QA/research material under `docs/` without deleting the research record.

### Safety and clarity

- Removed the bundled `NFS.Unpacker.exe` and filename project database because redistribution permission was not established.
- Removed the unused legacy `iml2iso` streaming replacement module from public source packaging.
- Removed failed developer-camera experiments from all normal user-facing patch controls.
- Kept their low-level definitions only for detection, migration, and exact retail restoration of older workspaces.
- Preserved the PCSX2-confirmed Developer Debug Menu, L3 Reset Car, and helicopter spike payload patches.

### Behavior intentionally unchanged

- No gameplay patch offsets or confirmed patch bytes were changed.
- No editor, randomizer, geometry converter, texture decoder, or ISO writer gained new modding behavior.
- Existing workspace paths stored in settings remain usable.
