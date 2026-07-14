# GLOBALB Car Editor

The **GLOBALB car editor** exposes mapped vehicle records from `GLOBALB.BUN` and `GLOBALB.LZC`. It is intended for controlled edits to known fixed-size records while keeping the BUN/LZC pair synchronized.

## Typical uses

- Adjust individual forward gear ratios.
- Enable a sixth gear by giving the sixth ratio a non-zero value.
- Edit the mapped twelve-value power curve.
- Change the mapped top-speed bonus target.
- Inspect or coordinate geometry references.
- Open related traffic-car compatibility tools.

## Opening a source

After extracting and unpacking the ISO, use the left **Supported files** browser to open `GLOBALB.LZC` or `GLOBALB.BUN`. The editor resolves the companion file when the synchronized pair is available.

![Supported files browser beside an editor](../screenshots/V0.12.11_Supported_Files_Restored.png)

*The screenshot was captured during development; small labels may differ from the current beta, but the supported-file browser workflow is the same.*

## Safe workflow

1. Open the active workspace's GLOBALB pair.
2. Select a vehicle record.
3. Record the original values before editing.
4. Change one related group at a time.
5. Use the editor's save/replace action.
6. Confirm the rebuilt compressed companion decompresses to the expected BUN bytes.
7. Review the Log tab for synchronization and validation results.
8. Create a separate ISO and test the exact changed behavior in PCSX2.

## Field confidence

### Confirmed or useful

- Individual forward gear ratios
- A non-zero sixth ratio producing a sixth gear
- The twelve mapped power-curve values affecting output
- Top-speed bonus target behavior
- Geometry references affecting model loading

### Experimental or contextual

Some values may be interpreted together with other records or game logic. Do not assume every mapped number is an independent real-world vehicle parameter.

### Removed from the normal editor

Earlier labels for final drive, idle/low RPM, redline/shift RPM, and limiter/max RPM were removed from the normal workflow after runtime QA did not validate the old interpretation reliably.

## Important limitations

- GLOBALB remains a fixed-layout binary database.
- A valid save does not prove the vehicle will be balanced or stable in gameplay.
- Geometry path changes must match actual files in the archive.
- Keep base and HP/NFS-edition records straight when they reference shared data.
- Do not combine many untested changes before the first gameplay check.
