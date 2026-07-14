# FRONTB / INGAMEB Strings

The **FRONTB / INGAMEB strings** tab provides low-level editing of mapped fixed-capacity text slots in frontend and in-race bundles.

## Appropriate uses

- Menu and interface labels
- Debug labels already present in a bundle
- Controlled text replacements for research
- Comparing strings between `FRONTB` and `INGAMEB`

## Workflow

1. Open the active workspace's `FRONTB.LZC`, `FRONTB.BUN`, `INGAMEB.LZC`, or `INGAMEB.BUN` through the Supported files browser.
2. Locate the desired mapped string.
3. Keep the replacement within the displayed byte capacity.
4. Save through the editor so the companion bundle remains synchronized.
5. Review the Log tab and create a separate test ISO.

## What this editor does not do

Changing a label does not restore the code behind a removed feature. A menu row, input handler, SLUS branch, event table, and visible text can all be separate systems. Treat strings as presentation/data evidence rather than proof that an associated feature is functional.

## Safety notes

- Do not exceed the existing fixed slot.
- Preserve encoding restrictions shown by the editor.
- Keep a clean backup before broad terminology changes.
- Test menu and in-race text separately because FRONTB and INGAMEB serve different contexts.
