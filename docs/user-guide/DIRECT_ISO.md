# Direct ISO testing • v0.14.0-beta.2

Use an untouched NTSC-U HP2 PS2 image (SLUS-20362). Test on a separate working copy. Keep a backup. This branch has been exercised with synthetic disc layouts and real asset pairs, and still needs retail-disc testing.

## First boot

1. Download the feature branch ZIP, extract the tool and run **TEST_DIRECT_ISO.bat**. Use 64-bit Python 3.11+ with Tcl/Tk. The editor needs no external unpacker. The optional py7zr package is only needed for 7z import.
2. Click **Open ISO** or drop the original image on the launcher. Check for the green **DIRECT ISO** badge. Ctrl+F focuses the file filter.
3. Under **Car data**, double-click **GLOBALB.LZC**. Pick the standard BMW M5, record its original first gear ratio and increase it by about 5%. Use **Apply edits** then **Save / Sync BUN + LZC**. Wait for confirmation.
4. Click **Review edits**. Expect GLOBALB.BUN and GLOBALB.LZC. This compares saved files against the source, including edits from prior sessions. It does not include unapplied values or external files.
5. Shut down emulation in PCSX2. Press **Ctrl+S**. Choose a new name such as HP2-test.iso and allow space for a full image. Verify the output path in **Log**. Boot that exact file in PCSX2 from a cold start, avoiding save states. Check the car selector, start a race and compare first gear.
6. Stop emulation, change the ratio again, sync the pair and press **Ctrl+S**. Look for **Incremental** and a byte count. If files need more sectors, **Resized** builds a fresh image instead. **Ctrl+Shift+S** chooses another output.
7. Exit the tool, relaunch and reopen the **original**. Confirm the edited value persisted. Restore the original ratio, sync and save. Recompression can change compressed bytes even when the decoded data is stock.

## Traffic unlock and quick save

1. Close the old tool and start this version with the same test launcher. Reopen the original source ISO you used for editing. This resumes the same cache. Verify your tuning in Car data.
2. To inspect an existing output, use **Mods → Game Patches / Traffic Unlocks → Check saved ISO…** and pick that image. This reads the image directly. An older build could leave the executable patched while a later Car data sync restored stock traffic records.
3. Finish pending car edits with **Save / Sync BUN + LZC**. Wait for the save to complete. In Game Patches, enable the 15 traffic vehicles and the required executable patch. The latter disables visible car deformation. Click **Apply selected options**. The checkboxes choose operations. The table shows the workspace state.
4. Close the dialog, stop PCSX2 and use **Ctrl+S**. No additional car sync is required. A later sync should also preserve the patch. Expect **Traffic 60/60** and **SLUS 8/8**. The check reads both GLOBALB copies and the executable from the output. A new output or resized archive may require a full copy.
5. Use **Check saved ISO…** again to confirm the exact file. Cold boot it and check for traffic vehicles in the car selector. If traffic is missing, record the two counts, the game mode and whether the BMW tune persisted. Avoid restoring pre-patch backups when diagnosing this problem. Those snapshots may predate later tuning.

## BMW M5 NFS Edition experiment

1. Save your normal edits first. Choose **Mods → Build BMW M5 NFS Edition test ISO…** and give it a new name. The test includes the saved workspace changes. It keeps the normal cache, existing output and Ctrl+S target intact. Allow space for another ISO.
2. This adds **BMWM5HP** as record 65 and one Imola Red paint entry. It shares the M5 model and uses 110% of your saved M5 power curve. A uniform +20% tune therefore yields +32% compared to stock. The export preserves all 64 existing records and their paints. It refuses unsupported layouts and repeat additions.
3. The new car uses the HP marker and starter eligibility 0. The exporter verifies both settings inside the ISO. Menu support, new-profile availability and save compatibility remain experimental. The game could ignore the new ID or crash. Use a separate memory card and a fresh profile. Do not use your regular save.
4. Cold boot the test ISO. Before completing any events, check the car selector for both the standard M5 and a second red M5. Check whether the second one is selectable, loads a race and returns to the menu. If missing, locked, mislabeled or unstable, record the exact screen and export the ISO index report. Revert by booting the regular ISO with its original memory card.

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
