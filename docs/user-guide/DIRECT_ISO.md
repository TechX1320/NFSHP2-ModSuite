# Direct ISO testing • v0.14.0-beta.1

Use an untouched NTSC-U HP2 PS2 image (SLUS-20362). Test on a separate working copy. Keep a backup. This branch has been exercised with synthetic disc layouts and real asset pairs, and still needs retail-disc testing.

## First boot

1. Download the feature branch ZIP, extract the tool and run **TEST_DIRECT_ISO.bat**. Use 64-bit Python 3.11+ with Tcl/Tk. The editor needs no external unpacker. The optional py7zr package is only needed for 7z import.
2. Click **Open ISO** or drop the original image on the launcher. Check for the green **DIRECT ISO** badge. Ctrl+F focuses the file filter.
3. Under **Car data**, double-click **GLOBALB.LZC**. Pick the standard BMW M5, record its original first gear ratio and increase it by about 5%. Use **Apply edits** then **Save / Sync BUN + LZC**. Wait for confirmation.
4. Click **Review edits**. Expect GLOBALB.BUN and GLOBALB.LZC. This compares saved files against the source, including edits from prior sessions. It does not include unapplied values or external files.
5. Shut down emulation in PCSX2. Press **Ctrl+S**. Choose a new name such as HP2-test.iso and allow space for a full image. Verify the output path in **Log**. Boot that exact file in PCSX2 from a cold start, avoiding save states. Check the car selector, start a race and compare first gear.
6. Stop emulation, change the ratio again, sync the pair and press **Ctrl+S**. Look for **Incremental** and a byte count. If files need more sectors, **Resized** builds a fresh image instead. **Ctrl+Shift+S** chooses another output.
7. Exit the tool, relaunch and reopen the **original**. Confirm the edited value persisted. Restore the original ratio, sync and save. Recompression can change compressed bytes even when the decoded data is stock.

## What to check

- The clean image should be byte-identical. Compare PowerShell Get-FileHash results before and after.
- **Open folder** shows the per-source cache. Its zzdata_extracted folder only contains files loaded by editors and their dependencies. No standalone ZZDATA.BIN is required.
- Test launcher data lives under %LOCALAPPDATA%\NFSHP2-Mod-Suite-Direct-Test. Other launches use the regular suite settings. Moving or modifying the source may select a fresh cache. Keep the old one if it has work you need.
- A normal error during incremental writing triggers rollback. After a crash or power loss, discard the working ISO and use Save ISO As with a fresh name. Remove a stale .hp2-lock only after closing all builders.
- Save ISO As with an existing filename may replace it after confirmation. Never select another clean copy as output.

## Missing files or errors

The archive stores hashes. Only recognized paths appear, and each tab filters the list. If expected files are missing, clear the filter and try **Tools → Load filename list** with Projects/FileNames.list or a text list of archive paths. Unrecognized payloads remain in the ISO. Legacy full extraction is separate under **Tools → Open ISO in legacy mode**.

For diagnosis, share **Tools → Export ISO index report** and the relevant log lines. The JSON includes paths, sizes, offsets, hashes and disc metadata, with no asset payloads or local filenames. Review log lines for private paths. Do not post game assets to GitHub.

The public source lacks slus_game_patches.py, slus_research_catalog.py and the console patch JSON. Dependent tabs stay unavailable in this checkout. The original traffic tool remains accessible. The UG1 importer is still paused.
