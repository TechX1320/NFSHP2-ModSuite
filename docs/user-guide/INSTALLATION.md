For the direct ISO test branch, follow the [test launcher instructions](DIRECT_ISO.md).

# Installation and First Launch

## Portable Windows release

The public release is intended to be distributed as a portable ZIP.

1. Download the Windows portable ZIP from the repository's **Releases** page.
2. Extract the complete ZIP to a normal writable folder. Do not run the executable from inside the ZIP viewer.
3. Launch `NFSHP2-Mod-Suite.exe`.
4. For legacy full extraction only, obtain Ekey's `NFS.BIN.Tool` separately from its upstream project.
5. For legacy extraction, choose **Tools → Set NFS.Unpacker** and select `NFS.Unpacker.exe` from a complete NFS.BIN.Tool folder containing its required `Projects` data.
6. Keep your legally obtained NTSC-U game ISO in a separate folder from the application.

The application stores settings, logs, user-managed tools, and new workspaces under:

```text
%LOCALAPPDATA%\NFSHP2-Mod-Suite
```

Set the `NFSHP2_MOD_SUITE_HOME` environment variable only when you intentionally want a different writable data location.

## Supported game executable

- Platform: PlayStation 2
- Region: NTSC-U
- Serial: `SLUS-20362`
- Patch-registry clean executable SHA-256: `7335b8ed479481082c648958f4b5be4da65b74d042d0ab2f5237df801eafacc2`

Other regional or revised executables are not supported by the current SLUS patch registry.

## First-launch checks

Before modifying anything:

- Confirm the suite version in **Help → About**.
- Confirm that the Log tab opens and writes a session log.
- Configure NFS.Unpacker before the first ZZDATA extraction.
- Keep an untouched source ISO and choose a different output filename for generated ISOs.
- Stop or reset PCSX2 before replacing an ISO that the emulator currently has open.
