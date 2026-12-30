# NFS HP2 PS2 Mod Suite

> **Beta software. Keep an untouched game ISO and test generated images separately.**

NFS HP2 PS2 Mod Suite is a Windows desktop application for researching and modifying the NTSC-U PlayStation 2 release of **Need for Speed: Hot Pursuit 2** (`SLUS-20362`). It opens the original image read-only, caches files on demand, and builds a separate modified ISO.

**Test branch · v0.14.0-beta.9**  |  [Direct ISO test checklist](docs/user-guide/DIRECT_ISO.md)

## What it includes

- Direct ISO browsing, selective edit cache and incremental saves with full-copy explanations
- **Tools → Export files from ISO…** for individual files, folders, ZIPs and a read-only roster check
- Optional legacy extraction and workspace reuse
- Built-in HP2 EA COMP/LZC decoding and encoding
- GLOBALB car-data editing and traffic patch checks against the saved ISO
- **Mods → NFS Edition wizard…** stages up to ten additional slots from the original 64 vehicles, including a preset for both missing BMW editions. Select paint and power per car.
- **Mods → Add Underground 1 car…** imports a PC car archive or GEOMETRY.BIN into a new slot. Read matching .u1car wheel positions and optionally import gearing and engine data. Preview the compiled model, queue it and optionally add an HP twin. The template car stays intact.
- **Mods → Add HP2 PC car or paint…** builds a new PS2 car from a compatible HP2 PC archive. Tested inputs include the Corvette Z06, Chiron, 918 Spyder and Oxia. Paint packs can also add M5 and Jaguar XKR variants using the PS2 body.
- **Tools → Check / back up game save…** makes verified test copies or checks the structure and sum of an exported settings.db.
- Optional race tests for the debug HUD and Super easy AI. Both default to off.
- Championship and Hot Pursuit event tools
- Texture viewing/replacement and PS2 swizzle support
- Car geometry and track research/export tools
- Traffic-car compatibility and reversible SLUS patch management
- Original-byte validation, backups, transactional writes, and patch reports

**Source checkout limitation.** The two console patch modules and JSON registry are absent from this public source snapshot. Their tabs are disabled here. Traffic tools remain separate. The Developer Debug Menu, L3 Reset Car remap, and helicopter barrel-to-spike payload patch have been confirmed in PCSX2. Failed developer-camera activation experiments are archived and are not offered as release options.

## Supported game

- Platform: PlayStation 2
- Region: NTSC-U
- Serial: `SLUS-20362`
- Clean executable SHA-256 expected by the patch registry: `7335b8ed479481082c648958f4b5be4da65b74d042d0ab2f5237df801eafacc2`

Other regional or revised executables are not supported by the current SLUS patch registry.

## Legal and safety notice

This project is an unaffiliated fan-made modding utility. It is not endorsed by Electronic Arts, Black Box, Sony, or PCSX2. **No game ISO, executable, BIOS, extracted game asset, or proprietary SDK material is included.** Users must supply their own legally obtained copy of the game.

The suite creates a separate output ISO and does not intentionally overwrite the selected source ISO. Even so, keep an independent clean backup and review every output path before writing.

## Quick start

1. Download the branch ZIP and extract the **tool**. Run **TEST_DIRECT_ISO.bat** with Python 3.11+ and Tk installed. You can also drop a clean ISO onto the launcher.
2. Click **Open ISO**. Under **Car data**, double-click **GLOBALB.LZC** on the left.
3. Make one small change, click **Save / Sync BUN + LZC** and wait for confirmation. Click **Review edits**.
4. Shut down the game in PCSX2. Press **Ctrl+S** and choose a separate working ISO. Boot that copy.
5. For subsequent edits, repeat the editor save and Ctrl+S. Use **Ctrl+Shift+S** to choose another output.

The test launcher keeps settings, logs and file caches in `%LOCALAPPDATA%\NFSHP2-Mod-Suite-Direct-Test`. Reopen the original ISO to resume the same edits. The first output needs space for one ISO copy. See the [test checklist](docs/user-guide/DIRECT_ISO.md) for limitations.

## Add cars to the test branch

Use the original NTSC-U ISO as your project. **Apply to workspace** saves the staged roster like Game Patches. Continue tuning in Car data and use **Save ISO** when ready. The first model import grows the archive. Subsequent tuning can quick-save if the same files still fit their sectors.

Both importers accept **ZIP, RAR and 7z**. Run **INSTALL_MODEL_TOOLS.bat** once for NumPy and Pillow. On Windows, install 7-Zip for RAR and 7z if needed. The setup script offers that option. ZIP works independently. Underground 1 imports use the stock assembly and source wheels when present, reduce the mesh to fit the target and map a 16-color PS2 skin onto it. New models receive private texture names, template shadows where available and generated menu labels. The PS2 template supplies collision, handling, sound and damage behavior. Auto uses the wheel centers and tire sizes in a matching CFG1 v19 file and keeps the HP2 tune. The software preview cannot validate PS2 lighting, menu lookups or memory limits.

**Rainbow colors after multiple imports in beta 6?** Open the same original image with TEST_DIRECT_ISO.bat. Choose **Mods → NFS Edition wizard → Apply to workspace**, then **Save ISO**. Leave the list unchanged for the first test. The wizard detects the oversized car texture index, raises the NTSC-U loader read limit only when needed and restores the original limit when the index fits again. [Check the saved image and test in PCSX2](docs/user-guide/DIRECT_ISO.md#repair-rainbow-cars-after-multiple-imports).

**BMW or Jaguar patrol cars with neon wheels or lights?** Reopen your original project and choose **Mods → NFS Edition wizard → Apply to workspace → Save ISO**. Look for **Wheels + lights** next to older paint imports. This rebinds the wheel meshes and adds private lamp textures. You can keep the current slot and wrap.

**Import a PC model** — Use **Mods → Add HP2 PC car or paint…**. Pick an archive with car.viv and skin.viv in the same folder and select a **3D** entry. The importer can read the ordered part list in supported car.o files when geomdata.ini is missing or stale. Choose **Build preview → Queue new car → Apply to workspace**. Save the ISO when ready. The [C7 test instructions](docs/user-guide/DIRECT_ISO.md#add-a-pc-hot-pursuit-2-model) list the supported PC layout and what to verify in PCSX2.

**Updating a Skyline or PC model from an older beta** — Open the same original ISO in the same test workspace and rebuild the preview using its existing ID and template. The HP2 PC tab suggests a new ID by default, so type the old one to refresh. Choose **Queue visual update → Apply to workspace**, then **Save ISO As** for the first comparison. The slot and its tune stay intact. Saving the old import by itself will keep the old visuals.

**Use a spare memory card.** Expanded rosters request their own save folder. A different slot list can start a separate profile. The two BMWs were tested in game on beta 4. New model loading, other roster combinations and save persistence need PCSX2 testing. Follow the [car and save checklist](docs/user-guide/DIRECT_ISO.md#nfs-edition-wizard).

Thanks to **ZloiKILLER** for the [Python 0.16 model tools](https://github.com/ZloiKILLER/nfshp2-moddingtool/tree/38f1674d8121812901ddfb447d515fc1b2bd54f6). The Underground parser, U1 car field mapping, PS2 geometry and triangle-strip code in [scripts/u1bridge](scripts/u1bridge) adapt that work under its [MIT license](scripts/u1bridge/LICENSE). Thanks also to ZloiKILLER for pointing to texture limits and to **nfsu360** for NFS-CfgEd, the source of the supported .u1car format. The user-supplied Corvette Z06 PC ZIP, the Skyline test package by **Kol9n** and [Extra Cops and Colors](https://nfsmods.xyz/mod/4370) by **maty** are user-supplied test inputs. No mods or game assets are bundled.

## External tools

Direct ISO mode needs no external unpacker. Use **Tools → Load filename list** to resolve additional paths. For an older project, choose **Tools → Open ISO in legacy mode**. Only full ZZDATA extraction requires Ekey's NFS.Unpacker and its Projects folder.

See [tools/README.md](tools/README.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Documentation

- [User Documentation Home](docs/user-guide/README.md)
- [Installation and First Launch](docs/user-guide/INSTALLATION.md)
- [Safe ISO Workflow](docs/user-guide/WORKFLOW.md)
- [Game Texture Replacement](docs/tabs/GAME_TEXTURES.md)
- [Main Tab Reference](docs/README.md#main-tab-reference)
- [Game Patches](docs/guides/GAME_PATCHES.md)
- [Troubleshooting](docs/guides/TROUBLESHOOTING.md)
- [Known Issues](KNOWN_ISSUES.md)
- [Release Notes](docs/release-notes/v0.13.0-beta.1.md)
- [Credits](docs/developer/CREDITS.md)

## Building from source

Recommended: 64-bit Python 3.11 or 3.12 on Windows.

```bat
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
build_windows.bat
```

PyInstaller is not a cross-compiler. Build the Windows executable on Windows.

## Reporting bugs

Use the GitHub bug-report template. Include:

- Mod Suite version
- Windows version
- Game serial/region
- The relevant session log from `%LOCALAPPDATA%\NFSHP2-Mod-Suite\logs`
- The generated build or patch report
- Exact reproduction steps

Do not upload ISOs, SLUS executables, BIOS files, or extracted copyrighted assets.

## Project status

This is a public beta intended for technically comfortable modders and testers. Several research-oriented editors remain incomplete or require independent gameplay validation. See `KNOWN_ISSUES.md` before distributing a generated mod.
