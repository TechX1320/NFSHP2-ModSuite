# Creating the First GitHub Release

Create the release only after the repository is published and the native Windows portable package has passed its smoke test.

## Files to prepare

Attach these release assets:

- `NFSHP2-Mod-Suite-v0.13.0-beta.1-windows-portable.zip`
- `SHA256SUMS.txt`

GitHub automatically provides source-code ZIP and TAR archives for the selected tag, so the GitHub-ready repository ZIP does not need to be attached as a public release download.

## Release form

1. Open the repository on GitHub.
2. Click **Releases**.
3. Click **Draft a new release**.
4. Choose **Create new tag** and enter:

```text
v0.13.0-beta.1
```

5. Target the `main` branch containing the tested release code.
6. Use the release title:

```text
NFS HP2 PS2 Mod Suite v0.13.0-beta.1
```

7. Paste the prepared release body from `docs/release-notes/GITHUB_RELEASE_v0.13.0-beta.1.md`.
8. Drag the Windows portable ZIP and `SHA256SUMS.txt` into the release assets area.
9. Mark **This is a pre-release**.
10. Save it as a draft first.
11. Download the attached ZIP from the draft/release page on a clean Windows location and perform the final launch smoke test.
12. Publish only after the asset name, checksum, documentation links, and launch test are correct.

## What belongs in the release body

- Beta warning
- Supported game region and serial
- Major features
- Confirmed versus experimental status
- Installation/Quick Start link
- Known limitations
- Legal disclaimer and statement that no game files are included
- Checksum information
- Bug-report instructions

## Future releases

For each later release:

1. Update the authoritative application version.
2. Update `CHANGELOG.md` and the release notes.
3. Commit and push the release code.
4. Create a matching version tag.
5. Build the portable ZIP from that exact commit.
6. Attach the ZIP and checksum file to the matching GitHub Release.

Do not silently replace an already published binary with a different build under the same filename. Publish a new version or clearly document a corrected re-upload.
