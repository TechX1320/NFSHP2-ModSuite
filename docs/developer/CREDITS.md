# NFS HP2 PS2 Mod Suite v0.13.0-beta.1 — Credits and Acknowledgements

## TechX1320 (Dave M.)

**Project creator and lead researcher.** Original project direction, extensive hands-on PS2 testing, reverse-engineering experiments, gameplay validation, feature design, QA feedback, and community coordination.

https://techx1320.carrd.co/

## OpenAI GPT-5.6 Thinking

**Reverse-engineering and tooling assistance.** Assistance with binary-analysis hypotheses, controlled patch design, Python tooling implementation, UI development, documentation, test planning, and iterative debugging.

## Ekey (Christian Black) — NFS.BIN.Tool / NFS.Unpacker

**External tool and archive-format reference.** ZZDATA/ZDIR extraction workflow, filename-hash research, and the NFS.Unpacker utility currently used by the suite for the initial archive extraction step. NFS.Unpacker remains Ekey's work.

https://github.com/Ekey/NFS.BIN.Tool

## Lovro Pleše (xan1242) — XNFSTPKTool

**Open-source research reference (MIT).** General Need for Speed TexturePack research and format context used while investigating HP2 texture libraries. The Mod Suite uses its own HP2-specific Python implementation.

https://github.com/xan1242/xnfstpktool

## Luigi Auriemma — QuickBMS

**Compression and archive research reference.** QuickBMS and its ea_comp support helped identify the compression family used by HP2 PS2 LZC files. The recommended Mod Suite workflow now uses a native Python codec and does not require QuickBMS.

https://aluigi.altervista.org/quickbms.htm

## master801 — iml2iso

**Legacy ISO-workflow code reference.** Original Python IML-to-ISO workflow that informed the repository's legacy streaming replacement helper. The current recommended ISO builder does not depend on iml2iso.

https://github.com/master801/iml2iso

## mrmaller1905 and the ResHax reverse-engineering community

**Community research discussion.** Public HP2 PS2 GEOMETRY.BIN/LZC/BUN and VIF-format discussion that provided useful context and a place for sharing early format questions and findings.

https://reshax.com/topic/1184-need-for-speed-hot-pursuit-2-ps2-geometrybin-lzc-bun/

## PCSX2 Team and contributors

**Runtime validation environment.** The emulator used for rapid, repeatable gameplay testing of rebuilt ISOs, data edits, and reversible SLUS patches.

https://pcsx2.net/

## MaxHwoy — Binary

**Evaluated research tool.** Binary was evaluated during early GLOBALB/LZC research. Its supported-game focus helped clarify that HP2 PS2 required a dedicated implementation. Binary is not bundled with the Mod Suite.

https://nfsmods.xyz/mod/1638

## py7zr contributors

**Optional Python dependency.** Provides optional inspection support for community .7z car packages used by the Underground-to-HP2 conversion research workflow.

https://github.com/miurahr/py7zr

## Support development

Optional donations are a thank-you for the time spent researching, testing, documenting, and maintaining the project.

https://paypal.me/TechX1991

## Project and legal note

Need for Speed, Hot Pursuit 2, Electronic Arts, Black Box, PlayStation, and related names are the property of their respective owners. This fan-made project is not affiliated with or endorsed by Electronic Arts, Black Box, Sony, or the PCSX2 project. No game ISO, BIOS, or retail game data should be distributed with the Mod Suite.

Acknowledgement does not imply endorsement. Third-party licenses and redistribution permissions must still be reviewed before a public binary release.
