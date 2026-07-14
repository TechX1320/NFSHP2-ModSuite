# Third-Party Notices

The Mod Suite source is licensed under the MIT License. The following projects are dependencies, external tools, or research references; acknowledgement does not imply endorsement.

## Runtime dependency

### py7zr

Optional support for inspecting `.7z` community car packages. Licensed under LGPL-2.1-or-later by its contributors. Installed from PyPI by the Windows build process; not vendored in this source repository.

## Build dependency

### PyInstaller

Used to create the Windows portable application. It is a build-time dependency and is not maintained by this project.

## External tool — not redistributed

### Ekey NFS.BIN.Tool / NFS.Unpacker

Used for initial ZZDATA extraction. The user must obtain it from the upstream project. Keep `NFS.Unpacker.exe` beside the complete `Projects` directory. The public upstream repository provides source and release assets but no explicit root license file was identified during this release audit, so its executable and project database are not redistributed here.

## Research references — not bundled

- XNFSTPKTool by Lovro Pleše (xan1242), MIT-licensed texture-format research reference.
- QuickBMS by Luigi Auriemma, compression/archive research reference.
- PCSX2, used as a runtime validation environment.
- ResHax community discussions, used for public reverse-engineering context.
- Binary by MaxHwoy, evaluated during early archive research.

Full acknowledgements and project links are in `docs/developer/CREDITS.md`.
