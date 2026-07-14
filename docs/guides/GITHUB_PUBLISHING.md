# Publishing the Repository to GitHub

This guide assumes the repository ZIP has been extracted and that the outer folder is named `NFSHP2-Mod-Suite`.

## Recommended method: GitHub Desktop

1. Install GitHub Desktop and sign in to the `TechX1320` account.
2. Extract the GitHub-ready ZIP to a permanent development folder, not Downloads or a temporary folder.
3. In GitHub Desktop, choose **File → Add local repository** and select the extracted `NFSHP2-Mod-Suite` folder.
4. If GitHub Desktop reports that the folder is not yet a Git repository, choose the option to create/initialize a repository there.
5. Review the changed-files list. Confirm no ISO, workspace, log, cache, executable build output, or private file is present.
6. Create the initial commit with a message such as `Initial public beta repository`.
7. Click **Publish repository**.
8. Use:
   - Name: `NFSHP2-Mod-Suite`
   - Description: `Windows modding and research suite for Need for Speed: Hot Pursuit 2 on PlayStation 2 (NTSC-U).`
   - Owner: `TechX1320`
   - Visibility: Public
9. Clear **Keep this code private** before publishing.
10. After publishing, open the repository on GitHub and verify the README, license, documentation links, issue templates, and Actions tab.

## Alternative method: create the remote first

When creating a blank repository on GitHub for an existing local project, do not pre-populate it with another README, `.gitignore`, or license. Those files already exist in this repository and duplicate initialization can create an unnecessary first-push conflict.

## Repository settings worth enabling

- Issues
- Discussions, if you want a place for modding research and general questions
- Preserve the `main` branch as the default
- Automatically delete head branches after pull requests, once outside contributions begin
- Dependabot/security alerts when available

Do not enable Git LFS unless a real need appears. The repository should not contain game files or generated release executables on the main branch; compiled portable ZIPs belong on the Releases page.
