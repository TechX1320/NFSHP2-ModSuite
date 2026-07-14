# External Tools

The public repository and release package do not bundle third-party executables.

## Required for initial ZZDATA extraction

Download Ekey's **NFS.BIN.Tool** from its official GitHub project. Keep the distribution intact:

```text
NFS.BIN.Tool/
  NFS.Unpacker.exe
  Projects/
    FileNames.list
```

In the Mod Suite, choose **Tools → Set NFS.Unpacker** and select that executable. The suite validates the adjacent `Projects/FileNames.list` before running it.

The built-in EA COMP codec and automatic ISO builder handle the recommended save/build workflow. QuickBMS, pyBIG, NFS.Packer, and CD/DVDGen are not required.
