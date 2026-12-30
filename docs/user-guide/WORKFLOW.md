For v0.14.0 testing, [open the ISO directly](DIRECT_ISO.md). Extraction steps below apply to **legacy mode**.

## Traffic cars / unlock patcher

1. Open the original NTSC-U ISO.
2. Extract ISO archives and unpack ZZDATA.
3. Open **Mods -> Game Patches / Traffic Unlocks...**.
4. Analyze the active workspace, select the desired options, and apply them.
5. Use **Create ISO**, choose the output filename, and let the suite select the build mode automatically.
6. Reset PCSX2 and boot the ISO path you selected.

The patcher writes `GLOBALB.BUN` for mapped roster/camera/skin/opponent data and optionally writes `SLUS_203.62` for the executable compatibility patch. The patcher also synchronizes the compressed companion. Dedicated `.traffic_patch.bak` files can restore the pre-patch workspace.

The **Cheat Code Reference** tab is informational: retail PS2 button combinations are entered at the main menu and do not require file modification.

# NFS HP2 PS2 Mod Suite Workflow

## Car texture replacement

The current texture workflow supports verified PS2-swizzled PSMT4/PSMT8 records as well as supported linear 4-bit, 8-bit, and 32-bit records. Record and containing-file sizes remain fixed.

1. Open the original ISO, extract archives, and unpack ZZDATA.
2. Open the desired texture source from the tab-aware Supported files browser.
3. Select and export the original record to PNG.
4. Edit the PNG without changing its dimensions.
5. Choose whether to create a new indexed palette or preserve the existing palette.
6. Import the PNG and review shared-storage, alpha, format, and companion warnings.
7. Click **Save / Replace Source**.
8. Click **Verify saved** and **Check Create ISO readiness**.
9. Create a separate ISO, reset PCSX2, and boot the exact generated path.

See the illustrated [Game Textures reference](../tabs/GAME_TEXTURES.md) for full instructions, supported formats, restoration, verification, and troubleshooting.

## Rapid PCSX2 iteration

1. Open the original ISO.
2. Extract ISO archives.
3. Unpack ZZDATA.
4. Open `[ZZDATA] .../GLOBALB.LZC`.
5. Apply edits and use **Save / Replace Source**.
6. Use **Create ISO**, choose the output filename, and let the suite select the build mode automatically.
7. Boot the ISO path selected in the Save dialog in PCSX2.

### First same-size ISO build

The suite must:

- Copy the source ISO once.
- Search the original `ZZDATA.BIN` for each `.bak` file.
- Cache the exact ZZDATA offsets.
- Patch and verify the replacement bytes.

This first run is expected to be slower.

### Later same-size ISO builds

The suite reuses the same ISO and cached offsets. It only writes the changed regions and verifies them in place. It does not:

- Copy the whole ISO again
- Repack ZZDATA
- Create a second 3 GB ZZDATA copy
- Extract ZZDATA back from the ISO
- Hash the full archive

Stop or reset PCSX2 before running the update so it reloads changed disc data.

## Reports

`build/FAST_TEST/FAST_TEST_REPORT.txt` should contain a `PASS PATCHED` or `PASS UNCHANGED` line for each modified workspace file.

The selected output path and filename are remembered per source ISO in `settings.json`.

## Automatic ISO mode selection

**Create ISO** is the only normal build command. It opens a Save dialog before any large copy begins.

- If every changed ZZDATA entry retains its original byte size, the suite uses the quick reusable in-place writer.
- If any changed ZZDATA entry is larger or smaller than its clean `.bak`, the suite rebuilds ZDIR/ZZDATA, recalculates archive sectors, and resizes the ISO.
- `SLUS_203.62` edits must still remain the original byte size.
- The source ISO is never overwritten.

## Current GLOBALB field status

### Confirmed or useful

- Individual forward ratios
- Non-zero sixth ratio creates a sixth gear
- Twelve power-curve values affect output
- Top Speed Bonus target controls the bonus trigger speed
- Geometry references affect model loading

### Experimental

- Forward gear count: may work, but the game may infer count from non-zero ratio slots
- Geometry swaps: base geometry ID and paths must be coordinated
- Engine sound/name

### Removed from normal editor

- Final Drive A/B
- Idle/low RPM
- Redline/shift RPM
- Limiter/max RPM

Those offsets remain available through raw binary research, but current QA did not validate their previous labels or expected behavior.

## Track OBJ export

The Track exporter is read-only and creates real OBJ/MTL files from `TRACKB##.LZC/BUN`.

1. Open and unpack the ISO, or open a standalone track bundle.
2. Select the track in the tab-aware file browser or use **Open TRACKB LZC / BUN**.
3. Confirm the embedded track name and companion texture packs.
4. Choose an output parent folder.
5. Keep **Individual named models**, **Streaming sections**, **Complete flattened track**, and **Decoded textures** enabled for the normal handoff package.
6. Leave raw developer options disabled unless someone specifically needs binary chunks for reverse engineering.
7. Click **Export Usable Track Assets**.

The most immediately useful file is:

```text
03_Track_Scene/Track##_Friendly_Name_COMPLETE.obj
```

For slower computers, import one file from `03_Track_Scene/OBJ_Sections` instead. All OBJ files reference the shared material library in `02_Models/OBJ_Decoded`, which in turn links to decoded PNGs in `04_Textures`.

HP2 track coordinates are already Z-up. Recalculate normals in the destination 3D package because a verified normal stream is not yet exported. Missing materials usually indicate a PS2-swizzled texture that has not been decoded to PNG yet; the texture hash and name remain available in the manifests.

## Car Geometry Explorer (v0.11.1 Phase 1)

1. Open and unpack the ISO.
2. Select **3D Cars**.
3. Choose an existing car, or open a standalone `GEOMETRY.LZC/BIN`.
4. Select a named component to inspect its decoded mesh metadata.
5. Use **Export OBJ**, **Export raw**, or **Export all**.
6. Keep the generated manifests beside the OBJ/raw files when sharing the extraction.

This phase is read-only. Do not expect OBJ import, wheel movement, or geometry rebuilding yet.

## Car geometry round-trip workflow (v0.11.1)

Open the **3D Cars** tab, select a car, and export a raw component before attempting any binary experiment. **Replace raw...** only accepts an exact-size container with the same model name and hash. Verify the GEOMETRY round trip, then use **Save / Replace Source**. The tool creates `.bak` files and writes only after the complete BIN and LZC validate. Finish with **Create ISO**.

## Controlled OBJ component replacement (v0.11.2)

1. Open the **3D Cars** tab and select the target car and component.
2. Click **Export editable OBJ**.
3. Edit the OBJ while preserving its vertex count, vertex order, triangle connectivity, and one-UV-per-vertex layout.
4. Re-select the same component and click **Import edited OBJ...**.
5. The suite rejects topology changes before touching the working geometry.
6. Click **Verify GEOMETRY round trip**.
7. Click **Save / Replace Source** to create backups and write verified `GEOMETRY.BIN/LZC` files.
8. Click **Create ISO** and test in PCSX2.

The importer rewrites existing float32 position and UV streams only. It preserves the original PS2 draw packets, triangle strips, material slots, vertex colours, component identity, and container byte size. Arbitrary unrelated OBJ topology is not supported yet.

## Car Assembly Preview performance (v0.12.1)

The preview uses **Fast wireframe while moving** by default. Orbit, pan, and zoom render the complete medium-quality triangle set as wireframe, then restore the filled view shortly after input stops. The status bar displays measured frame time and approximate FPS. Disable the option only when diagnosing rendering differences.

All implementation Python modules are under `scripts/`; only `main.py` remains in the suite root.

## Wheel fitment editor (v0.12.0)

1. Open and unpack the ISO.
2. Select **3D Cars** and choose the car folder.
3. Open the **GLOBALB wheel fitment** sub-tab.
4. Select the base or HP/NFS-edition GLOBALB record when both use the same geometry folder.
5. Click **Open assembled 3D preview**.
6. Edit front/rear axle X center, Z height, track width, radius, and full wheel width.
7. Click **Apply axle values** to stage the edits and refresh open previews.
8. For a specific wheel, use **Selected wheel fine adjustment**. Enable **Mirror matching wheel** to keep the opposite side symmetrical.
9. Use **Reset this record** or **Reset all wheel edits** when needed.
10. Click **Save GLOBALB / Replace Source**. The suite creates a `.bak`, rebuilds fixed-size LZC data, decompresses it again, and verifies the saved file.
11. Click **Create ISO** and test in PCSX2.

Only XYZ, radius, and half-width are written. Wheel index and the final two unknown floats remain preserved. The editor validates safe ranges and refuses to save invalid or non-finite values.


## Permanent console game patches

Open **Mods -> Permanent Console SLUS Patches...**, select the executable features, and click **Apply checked / remove unchecked**. Then use **Create ISO** and verify that `SLUS_203.62` is listed as PASS.
## Known hash-named file recovery

After **Unpack ZZDATA**, v0.12.7 automatically recovers the verified Diablo `GEOMETRY.BIN/LZC` pair from `__Unknown` into `CARS/DIABLO`. Check `KNOWN_FILE_RECOVERY_REPORT.json` in the extracted root. The action can be rerun from **Tools -> Recover known hash-named files**.

## Championship Event Explorer

Open the **Championship events** tab after a clean extraction and click **Scan active workspace**. The first phase is read-only: it identifies source candidates and parses the event/type dictionary. Export the JSON/CSV research report before and after controlled experiments. Do not treat the 30 dictionary enum values as editable retail records yet.
