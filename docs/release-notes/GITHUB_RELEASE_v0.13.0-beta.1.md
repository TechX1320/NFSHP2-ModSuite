# Proposed GitHub Release

## Title

NFS HP2 PS2 Mod Suite v0.13.0-beta.1 — Public Beta Packaging Pass

## Body

This is the first repository-cleanup and public-packaging beta for the NFS HP2 PS2 Mod Suite. It is based on the v0.12.53 development build and intentionally adds no new gameplay patches or editor features.

### Highlights

- GitHub-ready source and documentation layout
- Per-user writable settings, logs, tools, and workspaces
- One authoritative version source
- Reproducible native Windows PyInstaller build
- Failed developer-camera experiments removed from public patch selection
- Confirmed Developer Debug Menu, L3 Reset Car, and helicopter DroppedSpikes work preserved
- Historical QA and reverse-engineering notes retained under `docs/`
- External `NFS.Unpacker` no longer bundled because redistribution permission is not explicit

### Important beta notes

- Supports the NTSC-U PS2 executable `SLUS-20362` for registered SLUS patches.
- No game files, ISO, BIOS, executable, or extracted assets are included.
- Supply your own legally obtained game copy and keep an untouched backup.
- Download `NFS.Unpacker` separately and keep it beside its complete `Projects` folder.
- Review `KNOWN_ISSUES.md` before creating or distributing mods.
- Failed developer-camera activation experiments are archived research, not supported features.

### Validation

The Python regression suite, headless GUI smoke tests, source/frozen resource tests, settings persistence tests, and a Linux PyInstaller packaging smoke build passed. No new PCSX2 gameplay validation was performed during this cleanup. A native Windows build and representative clean-ISO/PCSX2 pass are required before publishing the portable Windows ZIP broadly.

### Downloads

- Source ZIP
- GitHub-ready repository ZIP
- Windows portable ZIP after native Windows CI/build validation
- `SHA256SUMS.txt`
