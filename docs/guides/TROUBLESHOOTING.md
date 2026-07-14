# Troubleshooting

## Start with these checks

1. Confirm the suite version in **Help → About**.
2. Open the Log tab and find the first warning or error, not only the final failure.
3. Confirm the active workspace belongs to the ISO currently open.
4. Click **Refresh** after any external file change.
5. Confirm NFS.Unpacker has its required project data.
6. Confirm BUN/LZC pairs are synchronized after saving.
7. Stop or reset PCSX2 before replacing a mounted test ISO.
8. Confirm PCSX2 is booting the exact output path shown in the log.

## Texture replacement did not appear

- Verify the edited file was inside the active workspace.
- Click **Verify saved** in the texture editor.
- Check **Create ISO readiness**.
- Confirm the generated ISO contains a PASS result for the changed source.
- Confirm the correct car variant, menu screen, or texture record is being viewed.

## Generated ISO boots but behavior is unchanged

- Confirm the changed file was detected during Create ISO.
- Check whether the feature uses a different BUN/LZC/language/SLUS source.
- Test a single change rather than a combined mod.
- For SLUS patches, verify the supported `SLUS-20362` executable and original-byte status.

## What to attach to an issue

- Suite version
- Windows version
- Game serial/region
- Reproduction steps
- Relevant session log
- Generated build or patch report
- Screenshots with private paths redacted when needed

Never attach copyrighted game binaries or assets.
