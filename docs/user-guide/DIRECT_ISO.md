# Direct ISO testing • v0.14.0-beta.3

Use an untouched NTSC-U HP2 PS2 image (SLUS-20362). Test on a separate working copy. Keep a backup. This branch has been exercised with synthetic disc layouts and real asset pairs, and still needs retail-disc testing.

## First boot

1. Download the feature branch ZIP, extract the tool and run **TEST_DIRECT_ISO.bat**. Use 64-bit Python 3.11+ with Tcl/Tk. The editor needs no external unpacker. The optional py7zr package is only needed for 7z import.
2. Click **Open ISO** or drop the original image on the launcher. Check for the green **DIRECT ISO** badge. Ctrl+F focuses the file filter.
3. Under **Car data**, double-click **GLOBALB.LZC**. Pick the standard BMW M5, record its original first gear ratio and increase it by about 5%. Use **Apply edits** then **Save / Sync BUN + LZC**. Wait for confirmation.
4. Click **Review edits**. Expect GLOBALB.BUN and GLOBALB.LZC. This compares saved files against the source, including edits from prior sessions. It does not include unapplied values or external files.
5. Shut down emulation in PCSX2. Press **Ctrl+S**. Choose a new name such as HP2-test.iso and allow space for a full image. Verify the output path in **Log**. Boot that exact file in PCSX2 from a cold start, avoiding save states. Check the car selector, start a race and compare first gear.
6. Stop emulation, change the ratio again, sync the pair and press **Ctrl+S**. Look for **Incremental** and a byte count. If files need more sectors, **Resized** builds a fresh image instead. **Ctrl+Shift+S** chooses another output.
7. Exit the tool, relaunch and reopen the **original**. Confirm the edited value persisted. Restore the original ratio, sync and save. Recompression can change compressed bytes even when the decoded data is stock.

## Export a file without unpacking the whole disc

1. Choose **Tools → Export files from ISO…**. Check the path at the top. **Choose another ISO…** inspects another image without changing your editing project or Ctrl+S target.
2. Search for `SLUS_203.62`, a folder, an archive filename or a hash. Double-click a file or select **Save file…**. Use a new name. The exporter protects existing files. For several files, Ctrl-click or Shift-click the rows and use **Export to folder…** or **Export ZIP…**. Changing the search clears the selection.
3. **ISO** contains the regular disc files. **ZZDATA** lists archive entries. **Unresolved** lists unknown names by hash and sector. Exporting the ISO entry `NFSHP2/ZZDATA.BIN` copies the entire archive. Select individual entries under ZZDATA to avoid this.
4. Exports read the selected ISO directly. To include your edits, save the ISO first and select that output. Keep game files private. No files are uploaded.

**Select roster files** selects the available SLUS and FRONTB files, checks the executable, and compares both GLOBALB copies in the image. It reports eligibility values from the database. An existing profile can have earned additional unlocks. To check a clean source, look for **SLUS matches clean NTSC-U**. The six smaller checks identify known 64-car code paths, independently of the whole-file hash. An unknown code path leaves capacity unconfirmed.

## Why Save ISO asks for a destination

The open ISO is always read-only. Reopen the same original image and use Ctrl+S to keep updating its working copy. Opening the working copy as a new source creates a separate project. If you edit that new project, save it under another name to retain those edits.

Ctrl+S explains when it cannot verify a working copy. Examples include the first save, a missing output, an older workspace, a missing or damaged verification record, or an output changed outside this project. The message appears before the file picker and goes into the log. Save As lets you pick a new target explicitly.

Even with a verified output, an edit that outgrows its allocated sectors can require a full rebuild. The prompt identifies a growing file and the extra space needed. A previous resized image also needs a full copy to restore the original layout. You can cancel before writing. A new M5 experiment always uses its own separate image.

## Traffic unlock and quick save

1. Close the old tool and start this version with the same test launcher. Reopen the original source ISO you used for editing. This resumes the same cache. Verify your tuning in Car data.
2. To inspect an existing output, use **Mods → Game Patches / Traffic Unlocks → Check saved ISO…** and pick that image. This reads the image directly. An older build could leave the executable patched while a later Car data sync restored stock traffic records.
3. Finish pending car edits with **Save / Sync BUN + LZC**. Wait for the save to complete. In Game Patches, enable the 15 traffic vehicles and the required executable patch. The latter disables visible car deformation. Click **Apply selected options**. The checkboxes choose operations. The table shows the workspace state.
4. Close the dialog, stop PCSX2 and use **Ctrl+S**. No additional car sync is required. A later sync should also preserve the patch. Expect **Traffic 60/60** and **SLUS 8/8**. The check reads both GLOBALB copies and the executable from the output. A new output or resized archive may require a full copy.
5. Use **Check saved ISO…** again to confirm the exact file. Cold boot it and check for traffic vehicles in the car selector. If traffic is missing, record the two counts, the game mode and whether the BMW tune persisted. Avoid restoring pre-patch backups when diagnosing this problem. Those snapshots may predate later tuning.

## BMW M5 NFS Edition experiment

1. Save your normal edits first. Choose **Mods → Build BMW M5 NFS Edition test ISO…** and give it a new name. The test includes the saved workspace changes. It keeps the normal cache, existing output and Ctrl+S target intact. Allow space for another ISO.
2. This adds **BMWM5HP** as record 65 and one Imola Red paint entry. It shares the M5 model and uses 110% of your saved M5 power curve. A uniform +20% tune therefore yields +32% compared to stock. The export preserves all 64 existing records and their paints. It refuses unsupported layouts and repeat additions.
3. The tested NTSC-U build loaded the game with 65 rows on disc and still showed 22/64 with traffic enabled. The new car has the HP marker and eligibility 0. The first 64 rows include 22 such entries, the whole table includes 23. This experiment does not expand the runtime selector.
4. Use **Tools → Export files from ISO… → Choose another ISO…** to inspect the test output. Click **Select roster files** and read the counts without rebuilding. Keep experimental profiles on a separate memory card.

### Roster research

The following observations apply to the inspected NTSC-U executable with traffic patches. These are PS2 virtual addresses for reference.

| Routine | Observed behavior |
|---|---|
| `0x187F98` | Registers the GLOBALB vehicle table and initializes 64 records with a 0x560 stride. |
| `0x183C70` | Checks eligibility for 64 records during regular vehicle selection. |
| `0x1944E8` | Walks 64 menu entries with a 0x18 stride when constructing the selection list. |
| `0x24B2A0` and `0x24B348` | Count unlocked and total vehicles by group. Both traverse 64 rows. |
| `0x187928` and `0x187D10` | The 64 entries occupy 0x600 bytes. Another field starts at that same offset. |

The image check compares fingerprints of these ranges. Changing the displayed total alone would leave the selection list unchanged. Extending the list in place risks overwriting the next field. A playable addition needs separate storage and testing of menu, race and profile behavior.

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
