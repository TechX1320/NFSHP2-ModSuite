# Game Textures

The **Game textures** tab previews, exports, replaces, restores, saves, and verifies supported PS2 TexturePack records. It supports standalone texture libraries and TexturePacks embedded inside synchronized game bundles.

## Supported source types

Common sources include:

- `TEXTURES.BIN` — vehicle and other standalone texture libraries
- `DRIVTEX.BIN`
- `DYNTEX.BIN`
- `HUDTEX.BIN`
- `TSELECT.BIN`
- TexturePacks embedded in `FRONTB.BUN/LZC`
- TexturePacks embedded in `GLOBALB.BUN/LZC`
- TexturePacks embedded in `INGAMEB.BUN/LZC`

The record list displays the texture name, dimensions, format, and edit status. Selecting a record shows a nearest-neighbor preview and format metadata.

![Texture source ready for verification](../screenshots/V0.12.13_Texture_Verification_Ready.png)

## Replacing a texture

### 1. Open the workspace source

Open the desired texture source from the left Supported files browser or click **Open texture source**. Saving a file outside the active workspace will not automatically include it in **Create ISO**, and the editor warns before writing an external copy.

### 2. Find the texture record

Use the **Filter** box to narrow the list by texture name. Select the record and review:

- Width and height
- Indexed or 32-bit format
- Linear or verified PS2-swizzled layout
- Palette information
- Shared image or palette storage
- Current editability status

### 3. Export the original PNG

Click **Export selected PNG**. Keep this export as a visual and dimensional reference even when you already have replacement artwork.

### 4. Edit without resizing

The imported PNG must have exactly the same width and height as the selected record. Avoid resampling the image unless intentional; nearest-neighbor scaling is normally preferable for pixel-oriented UI art.

For indexed textures, choose the palette strategy before import:

- **Create a new palette** — normally best for a substantially new graphic or full car wrap.
- **Preserve the current palette** — useful for controlled recolors that must remain inside the original colors.

### 5. Import the PNG

Click **Import PNG (auto skin pair)**. For recognized vehicle skins, the editor can coordinate the main skin and supported companion record. Read any warning about shared storage before confirming: another named texture may point to the same underlying image or palette bytes.

### 6. Inspect the in-memory result

The state line reports modified records that are **not yet saved**. Review the preview, alpha checkerboard, palette result, and metadata before writing.

![PSMT4 decoded vehicle skin example](../screenshots/V0.12.43_PSMT4_Car_Skin_Decode.png)

### 7. Save and synchronize

Click **Save / Replace Source**. The editor refuses a write if the TexturePack size changed. For embedded bundle sources, it writes and validates the synchronized BUN/LZC pair.

A successful dialog reports:

- Bytes changed during the save
- Bytes changed versus the original baseline
- Preserved TexturePack size
- Synchronized companion files when applicable
- Current and original hashes in the log

### 8. Verify the saved source

Click **Verify saved**. A ready result should report that the saved source matches editor memory and differs from the original baseline. For a bundle pair, synchronization should pass.

![Runtime texture diagnostics](../screenshots/V0.12.15_Texture_Runtime_Diagnostics.png)

### 9. Check ISO readiness and build

Use **Check Create ISO readiness**, then click the application's main **Create ISO** action. Choose a separate output filename. Reset PCSX2 and boot the exact output path shown in the log.

## Restoring a texture

Select the record and click **Restore original**. If storage is shared, restoring one record may also restore bytes referenced by linked records; the editor lists those names before confirmation. Save again and verify that the source is identical to the original when a full revert is intended.

## Format notes

The current beta supports:

- Verified PS2-swizzled PSMT4 textures
- Verified PS2-swizzled PSMT8 textures
- Linear 4-bit indexed textures
- Linear 8-bit indexed textures
- Linear 32-bit textures

Support is still record-dependent. The editor preserves record-slot and containing-file sizes; it is not a general TexturePack expander.

![PSMT8 HUD decode example](../screenshots/V0.12.43_PSMT8_HUD_Decode.png)

![PSMT8 track-selection decode example](../screenshots/V0.12.43_PSMT8_Track_Select_Decode.png)

## Common causes of a poor result

- The PNG was resized or filtered before import.
- A new graphic was forced into the old limited palette.
- Alpha was interpreted differently than expected.
- The selected record shares image or palette storage.
- A mipmap or companion record was not updated as expected.
- The file was edited outside the active workspace.
- The generated ISO was not the one booted in PCSX2.

A correct desktop preview confirms decoding and encoding, not final in-game appearance. Always test the changed screen, car, or HUD element in PCSX2.
