# QA Report — v0.13.0-beta.1

Date: 2026-07-13

## Scope

This report covers the release-engineering cleanup from the authoritative v0.12.53 source ZIP. It does not certify new modding behavior, new SLUS offsets, or gameplay changes.

## Automated regression results

- Baseline before cleanup: **157 passed, 93 skipped**
- Final source suite: **166 passed, 93 skipped**
- Python syntax/import checks: passed
- Authoritative version retrieval: passed
- Source and simulated PyInstaller resource-path resolution: passed
- Writable user-data creation and atomic settings persistence: passed
- Clean startup with no pre-existing settings/workspace: passed in a temporary user-data root
- Missing `NFS.Unpacker` handling: passed
- Patch registry loading and status labels: passed
- Original-byte validation and exact restoration tests: passed
- Confirmed Developer Debug Menu and L3 Reset patch detection: passed
- Failed camera experiments excluded from the public option order: passed
- Build-script/spec presence and release-content checks: passed

Skipped tests require proprietary game fixtures, specific extracted workspaces, or an interactive graphical environment. Skips were retained rather than replaced with fabricated fixtures that could overstate coverage.

## GUI smoke tests

Headless source-tree smoke test:

- Main window created
- Versioned title loaded
- Game Patches dialog opened and closed
- Settings persisted to an isolated user-data directory
- Session log created outside the source tree
- Application closed without an uncaught exception

PyInstaller smoke test on Linux:

- One-folder package built successfully from `packaging/NFSHP2-Mod-Suite.spec`
- Bundled data files resolved from the frozen resource root
- Package launched from a directory unrelated to the source tree
- Private smoke-test exit hook closed the packaged application cleanly
- `--version` returned the authoritative version without creating a GUI

The Linux package is validation evidence only and is not a public deliverable.

## Windows packaging status

A reproducible native Windows build is defined by `build_windows.bat`. The current execution environment is Linux, so a genuine Windows `.exe` and Windows portable ZIP were not produced here. PyInstaller output is platform-specific and must be built and smoke-tested on Windows before public upload.

Required Windows smoke checks are listed in `docs/developer/RELEASE_CHECKLIST.md`.

## Gameplay validation status

No PCSX2 or physical-console gameplay validation was performed during this cleanup. Existing confirmation labels were preserved from prior project QA. In particular:

- Developer Debug Menu restoration — preserved as PCSX2 Confirmed
- Reset Car moved from Select to L3 — preserved as PCSX2 Confirmed
- Helicopter barrel payload redirected to DroppedSpikes — preserved as PCSX2 Confirmed
- Failed camera-listener/cycle experiments — archived and removed from public selection

## Result

Source-level and packaging-infrastructure QA passed in the available environment. A native Windows build/smoke pass and a representative clean-ISO/PCSX2 pass remain release gates before a broad public announcement.
