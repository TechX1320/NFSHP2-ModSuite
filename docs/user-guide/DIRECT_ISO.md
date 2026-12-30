# Direct ISO testing • v0.14.0-beta.9

Use an untouched NTSC-U HP2 PS2 image (SLUS-20362). Test on a separate working copy. Keep a backup. This branch has been exercised with synthetic disc layouts and real asset pairs, and still needs retail-disc testing.

## First boot

1. Download the feature branch ZIP, extract the tool and run **TEST_DIRECT_ISO.bat**. Use 64-bit Python 3.11+ with Tcl/Tk. Editing ISOs and reading ZIP mods need no external unpacker. Use 7-Zip on Windows for RAR and 7z mods.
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

Even with a verified output, an edit that outgrows its allocated sectors can require a full rebuild. The prompt identifies a growing file and the extra space needed. A previous resized image also needs a full copy to restore the original layout. You can cancel before writing. The wizard stages files. Use Save ISO As if you want to keep a previous working copy unchanged.

## Traffic unlock and quick save

1. Close the old tool and start this version with the same test launcher. Reopen the original source ISO you used for editing. This resumes the same cache. Verify your tuning in Car data.
2. To inspect an existing output, use **Mods → Game Patches / Traffic Unlocks → Check saved ISO…** and pick that image. This reads the image directly. An older build could leave the executable patched while a later Car data sync restored stock traffic records.
3. Finish pending car edits with **Save / Sync BUN + LZC**. Wait for the save to complete. In Game Patches, enable the 15 traffic vehicles and the required executable patch. The latter disables visible car deformation. Click **Apply selected options**. The checkboxes choose operations. The table shows the workspace state.
4. Close the dialog, stop PCSX2 and use **Ctrl+S**. No additional car sync is required. A later sync should also preserve the patch. Expect **Traffic 60/60** and **SLUS 8/8**. The check reads both GLOBALB copies and the executable from the output. A new output or resized archive may require a full copy.
5. Use **Check saved ISO…** again to confirm the exact file. Cold boot it and check for traffic vehicles in the car selector. If traffic is missing, record the two counts, the game mode and whether the BMW tune persisted. Avoid restoring pre-patch backups when diagnosing this problem. Those snapshots may predate later tuning.

## NFS Edition wizard

1. Start **TEST_DIRECT_ISO.bat**, open your original NTSC-U ISO and finish pending **Save / Sync BUN + LZC** edits. If you used beta 4 to build a separate 66-car image, its extra slots were never staged in the original project. Use the BMW preset to recreate them. Apply traffic first if desired.
2. Open **Mods → NFS Edition wizard…**. Select one of the 64 original records, a unique ID, a paint and 0–100% extra power. Choose **Queue NFS Edition**. Alternatively **Queue missing BMWs** adds M5 HP in Imola Red and Z8 HP in Topaz Blue with 10% more power. Police, traffic and unusual templates are experimental.
3. Review up to ten extra slots. New entries use starter eligibility. Existing slots keep their tunes. **Remove** or **Clear** takes entries out of the list. Applying removals deletes the removed tunes from this workspace and can move subsequent IDs. Cancel discards the pending list.
4. Choose **Apply to workspace**. No ISO is built. The wizard updates both GLOBALB files and the matched executable together. Reopen to add more or tune the new cars in **Car data → GLOBALB.LZC**. Sync only if you edit the tune. The power increase scales the first nine curve samples of the saved template.
5. Stop PCSX2 and press **Ctrl+S**. This updates the normal verified working copy. Use **Ctrl+Shift+S** for a different destination. A new destination, shifted archive or changed model layout can require a full copy.
6. Under **Tools → Export files from ISO… → Choose another ISO…** select the saved output. **Select roster files** reports the slot count, IDs, eligibility and save folder. The source ISO remains unchanged.

## Repair rainbow cars after multiple imports

1. Close PCSX2. Launch **TEST_DIRECT_ISO.bat** and reopen the same original image used to make your beta 6 project. Check that **Mods → NFS Edition wizard** still lists your additions. An empty list usually means a different source path or workspace.
2. If the wizard reports that the texture index exceeds the read limit, leave the list as it is and click **Apply to workspace**. No model reimport or paint conversion is needed. **Save ISO** can update the previous verified working copy if its layout is unchanged. Save As creates a separate comparison copy.
3. Check the output under **Tools → Export files from ISO → Choose another ISO → Select roster files**. With 807 texture records expect **132,456 / 196,608 bytes (fits)**. A smaller index can still show the original 131,072-byte limit. No export is necessary.
4. Cold boot the saved copy on a spare PCSX2 card. Check a stock car first, then the original donors, patrol variants and Skyline. Start a race and return to the menu. Test wheel changes separately. The empty carousel tile in some imports is a separate menu issue.

In the supported US executable the loader at 0x1AC608 reads the start of the pack into a temporary buffer and skips registration if the index extends past the read. The end is 108 + 164 × record count. The stock pack has 783 records. Adding two sets of eight records needs 131,144 bytes, 72 beyond the 128 KiB read. The new plan changes the limit at 0x1AC630 to 192 KiB for oversized tables. That shared loader can use up to 64 KiB more temporary memory. The tool checks the actual table against the staged executable before saving. This does not increase individual texture dimensions or the roster ceiling.

## Open ZIP, RAR or 7z car mods

Both PC importers read the selected car files in memory. On Windows, ZIP works with Python alone. For RAR or 7z install [7-Zip](https://www.7-zip.org/) in its usual location or put 7z.exe or 7zz.exe on PATH. **INSTALL_MODEL_TOOLS.bat** checks for it and offers an optional install via winget. Restart the suite after setup. On Linux the reader can also use system libarchive. Use an unencrypted, single-volume archive. The suite ignores installers and does not unpack archive paths onto the disk.

## Add a PC Underground 1 model

1. Run **INSTALL_MODEL_TOOLS.bat** once before launching the suite. It installs NumPy and Pillow with the same Python launcher. No Underground installation is needed.
2. Open **Mods → Add Underground 1 car…**. Choose a single-car archive containing GEOMETRY.BIN and optionally a sibling TEXTURES.BIN, or select GEOMETRY.BIN directly. Include a single matching .u1car in the archive or next to the BIN. You can also open the .u1car if the geometry is beside it or in its model subdirectory. **.u1car info** shows the wheel positions, tire size, gear count, final drive and engine speeds. The tool never runs an installer.
3. For the test Skyline choose **SKYLINE**, **Nissan**, **BMWM5** (ID 19), **Bayside blue** and **Auto • U1 wheels**. Select **Build preview** and inspect front, side and rear. The preview decodes the converted PS2 triangles. In-game lighting and accessories may differ.
4. Click **Queue new car**. Optional **Add HP twin** creates another slot with the same geometry and a separate +10% curve. If you already tuned the regular version, reopen the wizard and select the saved car before creating its twin.
5. Apply and save as above. The first model build adds GEOMETRY.BIN and GEOMETRY.LZC under the new folder and extends ZDIR and ZZDATA. It streams from the source without unpacking the ISO. Later edits can quick-save when the file set and sector allocations stay the same. Check that the original M5 still works and the new model has its own geometry pair in the output.

### Car data

- **Auto • U1 wheels** reads four wheel centers, tire radii, widths and lateral offsets from an NFS-CfgEd CFG1 v19 file. It preserves the source body dimensions and shifts the body and wheels together to the template ground plane. The M2011 Skyline should show a 2.650 m wheelbase. Without a config it uses template wheels. Check the preview summary before queuing.
- **U1 wheels + powertrain** is experimental and available for new cars only. It maps the gearbox, final drives, torque split, RPM limits, engine inertia and nine torque samples with boost included. The PS2 engine and suspension can behave differently. Check performance in a race.
- **HP2 template only** fits the model to HP2 wheels. Use it with the archive or geometry if a config is unsupported or ambiguous. A visual update in this mode restores the template wheel fields.

**Updating an existing beta 5–8 import** — Use the same original ISO path and launcher. Make sure the saved SKYLINE row is present, then build the preview with the same ID and template. Click **Queue visual update → Apply to workspace**. This preserves the row, HP twins, power settings and save-folder identity. A changed make updates menu artwork. A plain Save ISO does not recompile old cars. If the wizard shows only a new-car button, check the selected source and cache before proceeding.

Beta 9 gives the M2011 Skyline a dedicated wheel texture, omits hidden cabin geometry behind opaque glass and wraps tread around the running surface. The importer preserves separate texture coordinates at seams during simplification, gives open panel edges more weight and removes the flat overlay hiding the M2011 headlamp details. Rebuild the preview to get these changes.

The converter uses stock BASE and KIT00 parts, UVs, source normals where available and a source wheel if present. Its skin atlas reduces six source maps at most to a shared 16-color palette. A second smaller skin serves distant views. Mirrors on the tested M2011 Skyline use the two source glass panes. The template supplies collision, damage, suspension, brakes, engine sound and localized name references. Adjust performance independently in Car Data. Custom body kits are outside this build.

The wizard appends records to CARS/TEXTURES.BIN and menu labels to FRONTEND/FRONTB.BUN and its compressed partner. Recompression can take time. These files and the model pair are staged together. Leave the workspace metadata in place so the wizard can remove its own artwork later. Choosing a different template or slot ID means creating a new entry.

**Cold boot a fresh output** on a spare PCSX2 card. Rotate the car, check both mirrors, all four wheels, the shadow, label and carousel, then start a race. Check the chase camera and distant opponent view. Confirm the donor still renders. The software preview reads PS2 packets and indexed paint, but cannot reproduce game lighting, texture streaming, menu lookup or memory limits. A successful ISO verification only confirms the saved bytes.

## Repair a patrol car with neon wheels or lamps

1. Close PCSX2, run **TEST_DIRECT_ISO.bat** and reopen the same original NTSC-U ISO and workspace. Finish pending BUN/LZC edits. In **Mods → NFS Edition wizard…** look for **Wheels + lights** on existing M5 or XKR paint imports.
2. Leave the list unchanged. Click **Apply to workspace**, then **Save ISO**. The wizard repairs the wheel material references in both geometry files and copies the donor lamp textures and palette links under the new name. It keeps the wrap, tune and slot. No ZIP is needed. Extra textures can require a full rebuild when the archive grows.
3. Cold boot the saved output on a spare card. Compare both original cars and the patrol versions. Check rims, wheel blur, headlights, brake lights and the wrap from both sides. Start a race and brake. If the whole garage is rainbow-colored, check the texture index using the earlier instructions.

## Add a PC Hot Pursuit 2 model

1. Choose **Mods → Add HP2 PC car or paint… → Choose HP2 PC mod archive…**. Keep **car.viv** and **skin.viv** together at the root or in the same subfolder. The importer reads the embedded car.o part order first. A matching geomdata.ini can help older models without that table. Include vehicle.ini for names and colors.
2. For the Corvette Z06 select **3D • C7Z06 / skin02 Red**, make **Chevrolet**, template **19 BMWM5** and leave **Include PC add-on parts** off. Give every imported car a unique ID. Each 3D entry builds one car in the chosen paint. The add-on switch includes optional PC meshes such as a light bar where present. It does not enable police gameplay.
3. Choose **Build preview**. Inspect the front, side and rear, especially the wheel arches. The C7 summary should show a **2.706 m** visual wheelbase based on all four wheel meshes. The preview decodes the compiled PS2 geometry and indexed textures.
4. Select **Queue new car → Apply to workspace**. Stop PCSX2 and choose **Save ISO**. Adding geometry files changes the archive layout and can require a rebuild. The BMW remains in the game. The C7 has its own geometry and a starter-eligible slot.
5. Cold boot on a spare card. Check the Corvette and original car in the menu. Check front wheel steering, wheel blur, the rear view, ground clearance and distant cars during a race. A lineup with hidden traffic, both BMW editions, Skyline, M5PCCOP and XKRPCCOP should go from **12/54** to **13/55** on a fresh profile. In that test, **Tools → Export files from ISO → Choose another ISO → Select roster files** should report 70 records and a car texture index of **136,064 / 196,608 bytes**.

### Other tested HP2 PC inputs

| Mod | New ID | Example skin | Measured visual wheelbase |
|---|---|---|---|
| Bugatti Chiron (ZIP or RAR) | PCCHIRON | skin02 | 2.706 m |
| Peugeot Oxia | OXIA | skin00 | 2.890 m |
| Porsche 918 Spyder | P918 | skin05 | 2.736 m |

Use the **19 BMWM5** template for the first comparison. The numbers come from the meshes. They may differ from the specifications of the real cars. The importer accepts long wheel names and WFL/WFR/WRL/WRR, normalizes scaled normals, and recognizes empty placeholder records. A malformed real triangle still stops conversion.

**Refresh an existing 3D import.** Reopen the original project. Select the archive and skin again. The importer suggests a new ID. Type the original ID and choose the original template, then **Build preview → Queue visual update → Apply to workspace → Save ISO**. Verify the slot count stays the same. This also updates any twin sharing the model. The existing tune stays in place. If you see **Queue new car**, check the project, ID and template before proceeding.

**Tires.** The converter maps generated tread around the circumference, keeps the source rim map where available and uses an alloy swatch on unmapped spokes. These share the existing 16-color wheel texture. Turn the front wheels in the showroom to check the tread. The small palette, reduced mesh and opaque glass can still lose fine details.

**Experimental format support.** This path reads the C7-style EAGL data layout with 40-byte vertices, triangle strips, four positioned wheels and DXT3 body and wheel maps. It reads data from car.o inside car.viv without loading code or installing the mod. Other layouts can fail validation. The converter reduces the body and wheels to fit the template, builds distance meshes and uses separate 16-color body and tire textures. The M5 template uses one wheel mesh for both axles. Body lamps on a converted model are painted details. The template supplies handling, collision, audio, shadow, damage and motion blur. Tune it separately in Car Data. Blank carousel icons are still possible.

## Add a PC paint variant

Choose **Mods → Add HP2 PC car or paint…** and select an archive containing Cars/&lt;car&gt;/skin.viv and vehicle.ini. The test pack is [Extra Cops and Colors](https://nfsmods.xyz/mod/4370) by maty. Select **M5 / skincop**, **XKR / skincop**, a numbered skin or an HP color. Choose a unique ID, preview, queue, apply and save. Other uncalibrated paint-only cars are viewable but cannot be queued.

Patrol variants transfer the door design and approximate the black and white paint on the PS2 road car. Opposite sides share a mirrored texture. Regular colors use the PC paint swatch or specular color and retain PS2 panel details. These variants keep the HP2 road car's tuning and menu paint metadata.

## Test counts and saves

| Estimated regular menu on a fresh profile | Stock slots only | Skyline only | Both BMWs | BMWs and Skyline | Plus Skyline HP |
|---|---:|---:|---:|---:|---:|
| Hidden traffic | 7/49 | 8/50 | 9/51 | 10/52 | 11/53 |
| With 15 traffic unlocks | 22/64 | 23/65 | 24/66 | 25/67 | 26/68 |

The numerator estimates starter eligibility. Hidden traffic, other game modes and existing rewards affect the on-screen counts. The 74-record ceiling is a test limit. Players have confirmed the BMW editions and the beta 5 Skyline slot in the menu. Beta 9 tire, model and glass changes, optional powertrain, races and save persistence still need emulator tests.

**Use a spare card with only test data.** Close PCSX2 and use **Tools → Check / back up game save… → Make verified copy…** to duplicate a file-based card to an unused filename. The tool compares the copy byte for byte by digest and never mounts it. For a folder card, duplicate the entire folder with the emulator closed. Keep the original disconnected during testing.

The retail US settings.db stores the two player selection tables within a 0x114E0-byte block. Expanding the selector changes their entry layout. The wizard changes the card folder identifier used at 0x12E038 so expanded builds request a different folder from BASLUS-20362HP2. A different order, ID, template or paint can select a new folder. Ordinary tuning retains the folder. Clearing every extra slot restores the retail identifier. Beta 4 expanded builds used the stock folder. Keep their cards separate. Do not rename or migrate profiles between layouts.

Cold boot the exact output without a save state. Create a player, race an added car, return to the menu, save and shut down. Cold boot again with the same test card and image. Check the name, points, event progress, cars, selected paint and an original car. If possible, verify the original profile on a separate copy with the original game. Stop if asked to format a card or overwrite an unexpected profile.

**Check exported save…** accepts an individual settings.db, a single-save ZIP, or an uncompressed PSU export. It checks the expected size and 32-bit word sum used at 0x1878B0 and reports a recognized folder mismatch. It never repairs a save. A passing check cannot establish that the game loads a profile correctly. Actual emulator save compatibility is unverified.

### Notes from the clean NTSC-U executable

The original SLUS matches the six code checks in the roster report. Addresses below are PS2 virtual addresses. The wizard authenticates the original executable, reconstructs its expected changes and checks the result.

| Area | Evidence and change under test |
|---|---|
| GLOBALB loading | `0x187F98` initializes 64 vehicle rows at 0x560 bytes each. The trial extends the loop and provides separate 148-byte performance curve records for the extra slots via `0x188DD8`. |
| Player storage | The old 64 × 24-byte entries end at the next field at +0x600. The test packs the boolean into byte 14 after ten skin slots. 74 × 20 bytes uses 1480 of the available 1536 bytes. Construction, access, clear and cleanup use this layout. |
| Selection | `0x183C70` checks eligibility and `0x1944E8` builds the selection list. The trial extends these loops and the thumbnail pass. `0x188D34` maps new localized name lookups to the chosen source IDs. |
| Counters | `0x194548` skips status 3 in normal selection. The carousel stores total and unlocked entries at +4 and +8, which `0x197C28` reads to display the fraction. Separate group counters at `0x24B2A0` and `0x24B348` also scan the new capacity. |

The extra lookups and curve records use checked space between the two load segments. File length and the end of writable memory stay unchanged. These checks cannot prove that all game modes, the PS2 loader or saved profiles support the new IDs.

### Optional race tests

For a separate comparison start with no extra slots and choose **one** race option. Use the original 64-car source each time. Leave the other settings, car, course and difficulty identical.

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

The public source lacks slus_game_patches.py, slus_research_catalog.py and the console patch JSON. Dependent tabs stay unavailable in this checkout. The original traffic tool remains accessible. The new model wizard is available in direct ISO mode.
