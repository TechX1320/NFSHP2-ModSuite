# Known Issues — v0.13.0-beta.1

- A Windows executable must be built on Windows; PyInstaller cannot cross-compile it from Linux.
- `NFS.Unpacker` remains an external requirement for initial ZZDATA extraction and must include its adjacent `Projects/FileNames.list` data.
- The suite supports the NTSC-U `SLUS-20362` executable patch registry only.
- Some tests are skipped when proprietary game fixtures or a graphical desktop are unavailable.
- PCSX2 gameplay validation was not repeated during this release-cleanup pass.
- Forced Developer Camera Listener, Select camera cycle, and Debug-menu `removed` row camera trigger produced no observable effect and are not public options.
- The L3 Reset Car remap is PCSX2-confirmed in single-player; broader controller/split-screen coverage remains useful.
- Research-oriented geometry conversion, campaign randomization, and growing-archive workflows still require careful per-output validation.
- The application is a large Tkinter monolith with several broad exception handlers retained to avoid a risky pre-release rewrite.
