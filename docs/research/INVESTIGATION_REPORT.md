# NFS Hot Pursuit 2 PS2 GLOBALB.LZC Investigation

## Result

A native encoder/decoder has been implemented for the actual compression stream in the supplied PS2 `GLOBALB.LZC`.

The prior suite failed because it treated the payload as RefPack/QFS. It is instead the algorithm exposed by QuickBMS as `ea_comp`: a 16-token flag-group LZSS stream with 12-bit distances and 3-18-byte matches.

## Supplied sample analysis

### Original compressed file

- File: `GLOBALB(3).LZC`
- Magic: `COMP`
- Flags: `0x00001001`
- Declared unpacked size: `773,932` bytes
- Declared packed/file size: `311,494` bytes
- SHA-256: `ddc88c99d78e5dabc62ac5d227b5ec9d48be699e4ef17b29e2b2919a84d7db09`

### Native decode of original

- Output size: `773,932` bytes
- SHA-256: `6fad4bcf13ad8936b240596c5a7d782ccbc255f5d9fb202df785f2b6b76a2153`
- Detected car records: `64`

### Supplied edited BUN

- File: `GLOBALB(2).BUN`
- Size: `773,932` bytes
- SHA-256: `38ea2b155270ecfd3293615523d09fa68a75196223ce48920b0a1b6b726a9a8a`
- Difference from original native decode: `126` bytes in `29` contiguous ranges
- All differences map into the detected `VAUXHALL` and `OPEL` car records.

### Generated native replacement

- Output: `GLOBALB.modified.native.LZC`
- Real COMP packed size: `266,686` bytes
- Outer file size after template padding: `311,494` bytes
- Trailing padding: `44,808` zero bytes
- SHA-256: `6f7c14f42ded4a84dc069fc736d2377a2393d2e0dbdc83549799093c879a1dfa`
- Verification: decompresses to the supplied edited BUN byte-for-byte.

## Actual stream format

The outer file is:

```text
0x00  char[4]  "COMP"
0x04  uint32   flags, little-endian
0x08  uint32   unpacked size, little-endian
0x0C  uint32   packed size including this 16-byte header
0x10  byte[]   EA COMP payload
```

The payload is decoded in groups of up to 16 tokens:

1. Read a 16-bit little-endian flag word.
2. Consume flags from least-significant bit to most-significant bit.
3. Flag `0`: copy one literal input byte.
4. Flag `1`: read two bytes and decode a back-reference:
   - distance = second byte OR the high nibble of the first byte shifted into bits 8-11
   - length = low nibble of the first byte + 3
5. Copy from the already-decoded output, including overlapping matches.

Limits:

- Maximum distance: `4095`
- Minimum match: `3`
- Maximum match: `18`

## Why each attempted path failed

### pyBIG

`pyBIG.refpack.compress()` emits RefPack data. RefPack and this `ea_comp` LZSS stream are different algorithms. Removing possible headers cannot convert one into the other.

### QuickBMS reimport

QuickBMS can decode `ea_comp`, which is why extraction worked. Its generic reimport workflow does not provide a matching usable recompressor for this format in this case. It may error or leave the file unchanged.

### Binary / GlobalLib-style tools

Public Binary/GlobalLib tooling primarily targets later Black Box NFS games such as Underground, Underground 2, Most Wanted, Carbon, ProStreet, and Undercover. Their `GlobalB.lzc` support should not be assumed to cover the PS2 HP2 archive or compression format.

### Ekey NFS.BIN.Tool

This is useful for HP2 PS2 `ZZDATA.BIN`/`ZDIR.BIN` extraction and rebuilding, but it does not solve the inner `GLOBALB.LZC` compression problem. Its public notes also caution that packed output was not broadly tested in games.

## Code changes in v0.7.0

- Added `ea_comp_lzc.py` with native extraction, packing, verification, and CLI commands.
- Replaced LZC opening in the integrated GLOBALB editor with native decoding.
- Replaced LZC saving with native encoding.
- Added byte-for-byte post-save verification.
- Preserved original COMP flags and file size when using a template.
- Migrated old `auto`/`pybig` settings to `native`.
- Removed the pyBIG dependency.
- Updated the generic bundle editor and standalone editor/helper to use the same codec.
- Added deterministic unit tests for literals, repeated/overlapping matches, random buffers, and template padding.

## What remains unproven

The generated file is proven correct against the implemented format and round-trip tests. It has not been executed inside PCSX2 or original hardware in this environment.

A failed game test after this point would need to be isolated among:

1. Whether the edited GLOBALB fields are valid/active.
2. Whether the game accepts a valid but differently compressed stream.
3. Whether ZZDATA/ZDIR rebuilding preserves the PS2 archive layout.
4. Whether the ISO replacement/rebuild preserves the expected LBAs and filesystem layout.

## Recommended first runtime test

1. Back up the original ISO and extracted files.
2. Replace only `GLOBALB.LZC` with the supplied native replacement.
3. Prefer the suite's same-size direct archive/ISO replacement route first.
4. Boot the game from a clean launch in PCSX2.
5. Test the specifically edited OPEL/VAUXHALL car data.
6. If it fails to boot, test the newly generated LZC independently with the CLI verifier again, then focus on ZZDATA/ZDIR/ISO insertion rather than changing the compression algorithm.

## v0.12.14 global texture ZDIR mirrors

The clean global car texture pack resolves to `CARS\TEXTURES.BIN` (hash `0x0287BF4F`) and is present at two verified physical archive slots: ZDIR index 12 / offset `0x00528800` and ZDIR index 62 / offset `0x0444B000`. Both slots contain the exact 15,761,976-byte clean payload. The filename dictionary has no second known path for that hash, so these are handled as mirrored duplicate records. The patcher now writes and restores both verified slots rather than guessing one.

## v0.12.17 confirmed Championship findings

- `FE_ENGLISH.BIN` is the player-visible Championship localization source.
- FRONTB title/description IDs map directly to fixed CP1252 string slots.
- Chunk `0x00034A01` is the eligible-car table, not progression links.
- Chunk `0x00034A04` contains 21 fixed reward records mapped by per-event reward counts.
- Existing reward records decode as car/track, object ID, variant, and finish/time requirement.
- Event unlock/progression links remain unresolved and are not exposed for editing.

## v0.12.18 staged Hardcore Mode findings

The 30 retail Championship records contain 26 position-based completion rules and four timed completion rules. Eighteen position-based events already require first place. A campaign-wide Hardcore preset therefore needs only 12 actual record changes: eight position values and four time values.

The new batch writer applies all changes to one decoded FRONTB buffer and performs one EA-COMP recompression. On the supplied clean files, the preset changed 16 decoded bytes across 12 rule records while preserving both file sizes and exact BUN/LZC synchronization.

Timed preset values are calculated from the clean standard `.bak` baseline when available. This prevents repeated use from reducing a time target by another 10 seconds on every application.


## v0.12.19 eligibility-table findings

- Championship chunk `0x00034A01` contains 25 four-byte entries: `u16 variant_or_wildcard`, `u16 GLOBALB car index`.
- Every clean entry is referenced by at least one event; there is no unused fixed-size copy-on-write area.
- Event records store an eligibility start index at `+0x44` and count at `+0x3B`.
- Event 1 uses entries 0–4, which overlap Events 2, 3, 4, 5, and 8.
- Safe Phase-1 isolation is possible by redirecting one event to an existing range. Event 1 -> Event 30's range changes only two decoded bytes and produces a one-car McLaren F1 LM list.
- Same-count replacement is safe when the range is exclusive; Event 6's one Jaguar entry is exclusive in the clean campaign.
- Arbitrary copy-on-write requires growing/relocating the table or rebuilding FRONTB/ZZDATA with changed sizes and remains a later phase.

## v0.12.20 opponent-table findings

- Championship chunk `0x00034A06` contains 132 four-byte opponent presets.
- Every clean preset is referenced; there is no unused table entry.
- The record layout is `u8 GLOBALB car index`, `u8 skin/color selector`, `u8 AI difficulty`, `u8 reserved`.
- Car-index mapping is confirmed across the campaign. Clean skin values are 1–8 or 255, clean AI values are 0–9, and every reserved byte is zero.
- Event records store opponent count at `+0x3F` and 16-bit preset indices from `+0x9C`.
- Event 1's entries 0–3 are exclusive. A safe redirect to entries 118–121 changes only four event-record indices and should produce four McLaren F1 LM opponents.
- Shared table writes are now blocked unless the user explicitly acknowledges every affected event.

## v0.12.20 fixed-size eligibility expansion prototype

The clean 25-entry count comes from eligibility chunk size `0x64`, not a confirmed hard game limit. The preceding 64-byte Championship name chunk contains substantial zero padding.

A prototype moved the eligibility header four bytes earlier, reduced the name payload from `0x40` to `0x3C`, increased eligibility payload from `0x64` to `0x68`, added one entry, and redirected Event 1 to it. Total FRONTB size, Championship root size, and all later child offsets remained unchanged. Exact-size EA-COMP recompression and round-trip verification passed.

Up to 12 extra entries may be possible by reallocating 48 aligned padding bytes, but the PS2 game must validate the variable-sized name chunk before this is exposed as an editor feature.

## v0.12.21 Phase 3 roster allocation findings

- The 25-entry eligibility table is a clean-file chunk length, not a known engine cap.
- The fixed Event record has ten 16-bit opponent-index slots between offsets `+0x9C` and `+0xB0`.
- The Championship name payload has 48 removable aligned zero bytes while retaining a conservative 0x10-byte payload.
- Eligibility and opponent table growth can share those 12 four-byte records without changing the Championship root size, decoded FRONTB size, or compressed archive slot size.
- Eligibility-only growth leaves later child offsets unchanged.
- Opponent growth shifts intervening Championship children earlier, then extends the final opponent chunk to preserve the original root end. A complete post-reflow parse validates all event ranges and indices.
- The supplied clean FRONTB was successfully rebuilt at the maximum shared budget: eligibility 25→31, opponents 132→138, name chunk 0x40→0x10, Event 1 with six eligible cars and ten opponents, exact-size LZC round trip, and synchronized BUN.
- PS2 runtime acceptance of the smaller name chunk remains unconfirmed and is explicitly labeled experimental.

## v0.12.22 Championship lap and randomizer findings

- The race-configuration lap value is split across setup-flag bits 6–7 and parameter bits 0–1: `((flags >> 6) & 3) | ((parameter & 3) << 2)`.
- The clean Championship uses lap/attempt values 1–10. Event 30 is the clean maximum at 10 laps.
- The confirmed four-bit field safely represents 1–15 while preserving every unrelated flag bit.
- `CEA9F930` contains speech/schema categories for 15- and 20-lap races and lap announcements through 20, but no evidence that the fixed Championship field directly stores 20 or 30. Values above 15 remain blocked.
- Clean opponent AI values span 0–9. Value 9 is the highest retail value and is the randomizer's maximum-confirmed setting; values 10+ remain experimental and are not generated.
- A seeded campaign can safely preserve event numbers, class tiers, localization IDs, time-trial targets, reward-slot counts, and the original unlock graph while randomizing compatible event types, tracks, laps, existing class-compatible eligibility ranges, opponent presets, visible text, internal labels, completion rules, and optional reward objects.
- Shared race configurations are assigned once per seed to prevent conflicting writes when multiple events reference the same configuration.
- A real 30-event fixture pass changed FRONTB and all 60 visible title/description strings while preserving fixed file sizes and exact `FRONTB.BUN == decompress(FRONTB.LZC)` synchronization.
