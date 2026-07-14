# Language Strings

The **Language strings** tab edits fixed-capacity localized records in `LANGUAGES/FE_*.BIN` files without moving IDs or offsets.

## Common uses

- Correcting or replacing frontend text
- Editing Championship and Hot Pursuit titles/descriptions
- Comparing IDs across language files
- Exporting a CSV before a larger localization pass

## Workflow

1. Open a supported `FE_*.BIN` file from the active workspace.
2. Filter by visible text or identifier.
3. Stage one or more edits.
4. Confirm each replacement fits the original encoded byte capacity.
5. Save the batch through the editor.
6. Create a separate ISO and verify the exact menu/event text in PCSX2.

## Encoding and size rules

- The editor validates CP1252-compatible encoding.
- Existing string IDs and offsets remain fixed.
- The table is not expanded and longer strings are not relocated.
- A visually shorter string can still exceed capacity if its encoded form uses more bytes.

Export a CSV and keep a clean backup before changing many records. Event text may also be referenced by campaign tables, so verify both the string itself and the event that displays it.
