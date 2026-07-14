# Creating and Importing Community Patches

Community patch packages describe known workspace changes without distributing copyrighted base files.

![Create Patch dialog](../screenshots/V0.12.23_Create_Patch.png)

## Creating a patch

1. Begin with a workspace that has clean backups/baselines.
2. Make and verify the intended modifications.
3. Open the patch-creation tool.
4. Enter clear metadata, supported game region/version, and test status.
5. Review the changed-file list.
6. Export the patch package.
7. Test the package by importing it into a separate compatible clean workspace.

## Importing a patch

![Import Patch dialog](../screenshots/V0.12.23_Import_Patch.png)

1. Open a compatible prepared workspace.
2. Open the patch-import tool.
3. Inspect package metadata and target requirements.
4. Review every file that will be staged.
5. Import, then review the Log tab and generated report.
6. Create a separate ISO and test the result.

## Distribution rules

Do not include retail ISOs, complete SLUS executables, BIOS files, or unmodified game archives. Document required suite version, expected game serial/region, compatibility dependencies, and actual gameplay testing performed.
