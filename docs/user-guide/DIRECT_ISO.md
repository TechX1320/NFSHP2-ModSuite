# Direct ISO testing • v0.14.0-beta.4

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

Even with a verified output, an edit that outgrows its allocated sectors can require a full rebuild. The prompt identifies a growing file and the extra space needed. A previous resized image also needs a full copy to restore the original layout. You can cancel before writing. The NFS Edition wizard always creates a separate full image so an experimental executable cannot overwrite a working copy.

## Traffic unlock and quick save

1. Close the old tool and start this version with the same test launcher. Reopen the original source ISO you used for editing. This resumes the same cache. Verify your tuning in Car data.
2. To inspect an existing output, use **Mods → Game Patches / Traffic Unlocks → Check saved ISO…** and pick that image. This reads the image directly. An older build could leave the executable patched while a later Car data sync restored stock traffic records.
3. Finish pending car edits with **Save / Sync BUN + LZC**. Wait for the save to complete. In Game Patches, enable the 15 traffic vehicles and the required executable patch. The latter disables visible car deformation. Click **Apply selected options**. The checkboxes choose operations. The table shows the workspace state.
4. Close the dialog, stop PCSX2 and use **Ctrl+S**. No additional car sync is required. A later sync should also preserve the patch. Expect **Traffic 60/60** and **SLUS 8/8**. The check reads both GLOBALB copies and the executable from the output. A new output or resized archive may require a full copy.
5. Use **Check saved ISO…** again to confirm the exact file. Cold boot it and check for traffic vehicles in the car selector. If traffic is missing, record the two counts, the game mode and whether the BMW tune persisted. Avoid restoring pre-patch backups when diagnosing this problem. Those snapshots may predate later tuning.

## NFS Edition wizard

**Use a separate PCSX2 memory card.** These experimental changes touch the executable. Selection, race loading, returning to the menu and profile persistence still need in-game testing. Keep existing saves and the original ISO separate.

1. Open the original 64-car NTSC-U source with **Open ISO**. Finish **Save / Sync BUN + LZC** if you edited a car. The wizard accepts a clean US executable or that exact executable with only the suite's traffic patch. A previous test image, a different region or another executable mod requires starting again from the original.
2. Choose **Mods → NFS Edition wizard…**. Leave **BMW M5 HP** and **BMW Z8 HP** checked. Leave the two race experiments off. The preview reads the saved car table, including saved traffic changes.
3. Click **Build test ISO…**. Give it a new filename such as `HP2-Editions-66.iso`. Allow space for a complete copy. The builder uses a temporary workspace and verifies the SLUS and both GLOBALB copies on disk. Your normal working ISO, cache and Ctrl+S destination stay intact.
4. Under **Tools → Export files from ISO… → Choose another ISO…**, select that new image. Click **Select roster files**. Look for **66 selector slots**, **66 GLOBALB cars**, **BMWM5HP ID 64** and **BMWZ8HP ID 65**. Each BMW should report HP flag 1 and eligibility 0. No export is needed to read the report.
5. Fully stop emulation. Boot that exact file with a fresh player and no old save state. In the same regular car selection mode used for the 64-car test, record the unlocked count. Look through the full carousel, including entries with blank icons. Check that both normal BMWs remain and the two extra entries have one paint each.
6. Start a race with each new BMW, finish or quit, return to selection and switch to an original car. Save the test profile, restart and check selection again. If this fails, report the count, game mode, the first failing step, any PCSX2 error and whether traffic was enabled. Try a single edition at a time from the original source to isolate the failure.

| Estimated regular menu on a fresh profile | No new BMWs | One new BMW | Both new BMWs |
|---|---:|---:|---:|
| Hidden traffic (stock) | 7/49 | 8/50 | 9/51 |
| With all 15 traffic unlocks | 22/64 | 23/65 | 24/66 |

With both BMWs the file contains **66 records** either way. The normal car selector skips 15 hidden traffic entries on stock settings. The wizard estimates the visible count separately from capacity. Profile rewards, cheats, eligibility edits or another mode can change it. Compare against your own baseline in the same mode. Expect two additional entries when both BMWs are selected. If the count stays unchanged, capture both screens.

### What changes

The standard roster has 23 road models and 21 matching HP entries. FRONTB contains logo and thumbnail names for both missing BMWs. Their actual vehicle rows need to be added to GLOBALB. The wizard preserves all 64 existing rows and their paints, appends the selected entries and uses existing models and paints. M5 HP uses Imola Red and Z8 HP uses Topaz Blue. The original Z8 retains its own unlock rules. Display text reuses localized base names. The appearance of the HP artwork is unverified.

The power adjustment applies to each saved base curve, from 0 to 30% extra. A saved +20% M5 and the default +10% produce +32% compared with the original. Both additions have starter eligibility. Existing career rewards and the automatic AI opponent pool are outside this trial.

**Mods → M5 data-only baseline (64-car menu)…** keeps the earlier comparison available. That image held 65 records but displayed 22/64 with traffic in the previous test. Use the wizard for the expanded selector.

### Notes from the clean NTSC-U executable

The original SLUS matches the six code checks in the roster report. Addresses below are PS2 virtual addresses. The wizard verifies the entire input and output executable against known hashes.

| Area | Evidence and change under test |
|---|---|
| GLOBALB loading | `0x187F98` initializes 64 vehicle rows at 0x560 bytes each. The trial extends the loop and provides separate 148-byte performance curve records for the extra slots via `0x188DD8`. |
| Player storage | The old 64 × 24-byte entries end at the next field at +0x600. The test packs the boolean into byte 14 after ten skin slots. 66 × 20 bytes uses 1320 of the available 1536 bytes. Construction, access, clear and cleanup use this layout. |
| Selection | `0x183C70` checks eligibility and `0x1944E8` builds the selection list. The trial extends these loops and the thumbnail pass. `0x188D34` maps new localized name lookups to the base BMW IDs. |
| Counters | `0x194548` skips status 3 in normal selection. The carousel stores total and unlocked entries at +4 and +8, which `0x197C28` reads to display the fraction. Separate group counters at `0x24B2A0` and `0x24B348` also scan the new capacity. |

The extra lookups and curve records use checked space between the two load segments. File length and the end of writable memory stay unchanged. These checks cannot prove that all game modes, the PS2 loader or saved profiles support the new IDs.

### Optional race tests

For a separate comparison uncheck both BMWs and choose **one** race option. Use the original 64-car source each time. Leave the other settings, car, course and difficulty identical.

- **Debug HUD** tests the two checks at `0x1812C8` and `0x1812E4`. Look for CPU and graphics FPS and position readouts in a race.
- **Super easy AI** tests the flag read at `0x193350`. Compare the opponents' pace and gap over the same race. The effect may depend on the mode.

The executable also contains references to speed lines, car-to-car collisions and ghost data. These are leads for further investigation. A label alone does not confirm a working player option.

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
