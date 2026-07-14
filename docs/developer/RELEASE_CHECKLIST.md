# Release Checklist

1. Use a clean Windows 10/11 x64 machine with Python 3.11.
2. Confirm no game files, personal logs, settings, workspaces, or external executables are present.
3. Run `build_windows.bat`.
4. Launch `dist\NFSHP2-Mod-Suite\NFSHP2-Mod-Suite.exe` from a directory outside the repository.
5. Verify the title/About version, settings persistence, file dialogs, Game Patches dialog, session log location, and clean close.
6. Run the content scan and inspect `release\SHA256SUMS.txt`.
7. Test a user-supplied clean ISO workflow separately; do not place fixtures in the repository.
8. Record PCSX2 validation separately from unit-test results.
