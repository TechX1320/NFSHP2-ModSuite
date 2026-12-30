"""NTSC-U memory card isolation, read-only diagnostics and verified copies.

settings.db is the 0x114e0-byte player state. The retail routines at
0x245738 and 0x245780 prepare and validate that buffer. 0x1878b0 adds the
first 0x4537 little-endian words. Never rewrite the player's file.
"""
import base64
from hashlib import sha256, file_digest
from pathlib import Path
import re
import struct
import shutil
from zipfile import ZipFile

SIZE = 0x114e0
PLAYER = 0x10738
STRIDE = 0x6d0
MENU_END = 0x600
CODE_AT = 0x1ae6d8
STOCK = "SLUS-20362"
CODE = re.compile(r"H2M[A-Z2-7]{7}")


def folder(code):
    return "BA" + (code or STOCK) + "HP2"


def roster_code(rows, bases):
    """Save identities follow slot order and paint choice, independent of tuning."""
    if not bases:
        return ""
    if len(rows) != 64 + len(bases):
        raise ValueError("Cannot identify the expanded save layout.")
    fingerprint = sha256(b"HP2-US/20-byte-selector/v1" + bytes(bases))
    for row in rows[64:]:
        fingerprint.update(row[:64])
        fingerprint.update(bytes((row[0xe4], row[0x544])))
    return "H2M" + base64.b32encode(fingerprint.digest()).decode("ascii")[:7]


def read_code(exe):
    code = exe[CODE_AT:CODE_AT+10].decode("ascii", "replace")
    if code == STOCK:
        return ""
    if not CODE.fullmatch(code):
        raise ValueError("Unknown memory card folder in this executable.")
    return code


def change_code(data, code):
    if not CODE.fullmatch(code) or read_code(data) or data[CODE_AT+10] != 0:
        raise ValueError("Unsupported memory card identifier.")
    # 0x12e020–0x12e060 formats BA + this literal + HP2. Leave SYSTEM.CNF,
    # boot path, the card payload and the game's own validation code intact.
    data[CODE_AT:CODE_AT+10] = code.encode("ascii")


def verify_settings(data):
    if len(data) != SIZE:
        raise ValueError(f"Expected {SIZE:,} bytes in settings.db. Found {len(data):,}.")
    words = struct.unpack("<%dI" % (SIZE//4), data)
    if words[0] != SIZE:
        raise ValueError("Unexpected size field. This may be another version or an incomplete save.")
    if sum(words[:-1]) & 0xffffffff != words[-1]:
        raise ValueError("The stored sum differs from the game’s check. Keep your original backup.")
    return sha256(data).hexdigest()


def read_settings(path):
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            hits = [(Path(z.filename.replace(chr(92), "/")), z) for z in archive.infolist()
                    if z.filename.replace(chr(92), "/").split("/")[-1].lower() == "settings.db"]
            if len(hits) != 1 or hits[0][1].file_size != SIZE:
                raise ValueError("Choose a ZIP with one NTSC-U HP2 settings.db.")
            return hits[0][0].parent.name, archive.read(hits[0][1])
    if path.suffix.lower() == ".psu":
        # Standard PSU has three leading 512-byte directory entries. Each
        # subsequent file has a 512-byte header and 1024-byte data alignment.
        with path.open("rb") as stream:
            def entry():
                header = stream.read(512)
                if len(header) != 512:
                    raise ValueError("Truncated PSU entry.")
                return header[64:96].split(b"\0")[0].decode("ascii", "replace"), struct.unpack_from("<I", header, 4)[0]
            name, count = entry()
            if not 3 <= count <= 1024:
                raise ValueError("Unexpected PSU directory.")
            stream.seek(1536)
            for _ in range(count-2):
                filename, size = entry()
                if filename.lower() == "settings.db" and size == SIZE:
                    return name, stream.read(size)
                stream.seek((size+1023)//1024*1024, 1)
            raise ValueError("No HP2 settings.db found inside the PSU.")
    if path.name.lower() != "settings.db" or path.stat().st_size != SIZE:
        raise ValueError("Select HP2 settings.db, a single-save ZIP or a PSU export.")
    return path.parent.name, path.read_bytes()


def verified_copy(source, target):
    """No overwrite. Compare the finished copy with a second read of the source."""
    source, target = Path(source), Path(target)
    if not source.is_file() or source.is_symlink() or not source.stat().st_size:
        raise ValueError("Choose an existing non-empty card image or save.")
    stamp = source.stat()
    def digest(path):
        with path.open("rb") as f:
            return file_digest(f, "sha256").digest()
    before = digest(source)
    created = False
    try:
        with source.open("rb") as f, target.open("xb") as g:
            created = True
            shutil.copyfileobj(f, g, 1024*1024)
        if (digest(target) != before or digest(source) != before or
                source.stat().st_mtime_ns != stamp.st_mtime_ns):
            raise RuntimeError("The card changed during backup. Close PCSX2 before trying again.")
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise
    return before.hex()


def profile_dialog(app):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from direct_iso import SLUS
    from edition_slus import unstage_executable
    win = tk.Toplevel(app)
    win.title("HP2 save check and backup")
    win.transient(app)
    panel = ttk.Frame(win, padding=18)
    panel.pack(fill="both", expand=True)
    expected = None
    try:
        disc = app.direct
        if disc and disc.slus:
            exe = disc.path(SLUS)
            _, plan = unstage_executable(exe.read_bytes() if exe.is_file() else disc.original(SLUS))
            expected = folder(plan.save_code)
            if plan.bases and not plan.save_code:
                expected = None
    except (ValueError, OSError):
        pass
    ttk.Label(panel, text="Memory card safety", font=("Segoe UI", 14, "bold")).pack(anchor="w")
    ttk.Label(panel, text=f"Workspace save folder  •  {expected or 'Unknown'}").pack(anchor="w", pady=6)
    ttk.Label(panel, wraplength=472, text="Close PCSX2 first. Make a duplicate card and mount only the duplicate "
              "for testing. A copy of settings.db alone does not include the card folder or icons.").pack(anchor="w")
    result = tk.StringVar(win, "Check the file before and after a cold boot. A valid file check cannot confirm "
                               "that the game restores progress or selected cars.")
    def backup():
        source = filedialog.askopenfilename(parent=win, title="Original card image or exported save",
                                             filetypes=[("Card or save", "*.ps2 *.psu *.zip settings.db")])
        if not source:
            return
        p = Path(source)
        target = filedialog.asksaveasfilename(parent=win, title="New test copy • choose an unused filename",
                                               initialfile=p.stem+"-HP2-test"+p.suffix, defaultextension=p.suffix)
        if target:
            try:
                digest = verified_copy(source, target)
                result.set(f"Verified identical copy at {target}\nSHA-256  {digest}")
            except Exception as exc:
                messagebox.showerror("Could not copy save", str(exc), parent=win)
    def check():
        source = filedialog.askopenfilename(parent=win, title="Check one exported HP2 profile",
                                            filetypes=[("HP2 save", "settings.db *.psu *.zip")])
        if not source:
            return
        try:
            name, data = read_settings(source)
            digest = verify_settings(data)
            known = re.fullmatch(r"BA(?:SLUS-20362|H2M[A-Z2-7]{7})HP2", name.upper())
            note = ("Folder unknown. Layout compatibility unconfirmed." if not expected or not known else
                    "Folder matches this workspace." if name.upper() == expected else
                    f"Different folder ({name}). Keep it separate. Do not rename it.")
            result.set(f"Size and game checksum pass. {note}\nSHA-256  {digest}\n"
                       "Check progress and selected cars after a cold boot.")
        except Exception as exc:
            result.set(f"Check failed. {exc}")
    row = ttk.Frame(panel)
    row.pack(fill="x", pady=14)
    ttk.Button(row, text="Make verified copy…", command=backup).pack(side="left")
    ttk.Button(row, text="Check exported save…", command=check).pack(side="left", padx=8)
    ttk.Button(row, text="Close", command=win.destroy).pack(side="right")
    ttk.Label(panel, textvariable=result, wraplength=472, justify="left").pack(anchor="w")
    win.grab_set()
