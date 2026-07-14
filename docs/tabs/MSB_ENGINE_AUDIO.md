# MSB Engine Audio

The **MSB engine audio** tab is an experimental editor for mapped engine-audio bank content.

## Recommended workflow

1. Work in a disposable copy of a prepared workspace.
2. Open a supported `.MSB` file from the left browser.
3. Inspect the mapped bank/sample information.
4. Export or preserve the original audio data before replacement.
5. Keep replacement format, capacity, and bank structure compatible with the source.
6. Save one controlled change.
7. Build a separate ISO and test idle, acceleration, shifting, loops, pitch transitions, and nearby vehicles.

## Current risk

Audio tooling is less mature than the core archive, texture, and structured-event workflows. A file can remain structurally valid while producing silence, broken loops, incorrect pitch, or runtime instability. Avoid combining an untested audio edit with unrelated large changes.
