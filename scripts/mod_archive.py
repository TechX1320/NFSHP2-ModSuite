"""Read selected mod files in memory. No archive paths are written to disk."""
from pathlib import Path, PurePosixPath
import os
import shutil
import subprocess
import threading
import zipfile

EXTENSIONS = ('.zip', '.rar', '.7z')
MiB = 1 << 20
MAX_MEMBERS = 4096


def _libarchive(path, kind, take):
    """Use the system libarchive reader, with no extraction or external filters."""
    import ctypes as c
    from ctypes.util import find_library
    library = find_library('archive')
    if not library:
        raise OSError('libarchive unavailable')
    lib = c.CDLL(library)
    ptr = c.c_void_p

    def api(name, result, *args):
        f = getattr(lib, 'archive_'+name)
        f.restype, f.argtypes = result, args
        return f

    create = api('read_new', ptr)
    free = api('read_free', c.c_int, ptr)
    supports = [api('read_support_format_'+f, c.c_int, ptr)
                for f in (['rar', 'rar5'] if kind == 'rar' else ['7zip'])]
    start = api('read_open_filename', c.c_int, ptr, c.c_char_p, c.c_size_t)
    next_entry = api('read_next_header', c.c_int, ptr, c.POINTER(ptr))
    read = api('read_data', c.c_ssize_t, ptr, ptr, c.c_size_t)
    name = api('entry_pathname_utf8', c.c_char_p, ptr)
    size = api('entry_size', c.c_int64, ptr)
    filetype = api('entry_filetype', c.c_uint, ptr)
    error = api('error_string', c.c_char_p, ptr)
    arc = create()
    if not arc:
        raise MemoryError('Cannot allocate archive reader.')

    def check(code):
        if code < 0:
            msg = (error(arc) or b'invalid archive').decode('utf8', 'replace')
            raise ValueError(f'Cannot read {kind} archive: {msg}')
        return code

    def load(n):
        buf = c.create_string_buffer(n+1)
        at = 0
        while at <= n:
            got = check(read(arc, c.byref(buf, at), n+1-at))
            if not got:
                break
            at += got
        return buf[:at]

    try:
        for f in supports:
            check(f(arc))
        check(start(arc, os.fsencode(path), 65536))
        entry = ptr()
        for _ in range(MAX_MEMBERS+1):
            if check(next_entry(arc, c.byref(entry))) == 1:
                return
            if filetype(entry) == 0o100000:
                take((name(entry) or b'').decode('utf8'), size(entry), load)
        raise ValueError('Too many archive members.')
    finally:
        free(arc)


def seven_zip():
    if os.name == 'nt':
        for env in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
            if os.environ.get(env):
                exe = Path(os.environ[env])/'7-Zip'/'7z.exe'
                if exe.is_file():
                    return str(exe)
    return shutil.which('7zz') or shutil.which('7z')


def _seven(exe, path, take):
    # List before reading. Stream literal members to stdout, never extract
    # paths. Bound actual bytes even if the header understates the size.
    def run(args, limit):
        with subprocess.Popen([exe, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
            timer = threading.Timer(90, proc.kill)
            timer.start()
            try:
                result = proc.stdout.read(limit+1)
                if len(result) > limit:
                    raise ValueError("7-Zip output exceeded the expected size.")
                if proc.wait():
                    raise ValueError("7-Zip could not read this mod. Check for damaged, encrypted or split files.")
                return result
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()

    info = run(['l','-slt','-ba','-sccUTF-8','--',str(path)], 4*MiB).decode('utf-8-sig')
    blocks = info.replace('\r\n','\n').strip().split('\n\n')
    if len(blocks) > MAX_MEMBERS:
        raise ValueError('Too many archive members.')
    for block in blocks:
        fields = dict(line.split(' = ',1) for line in block.splitlines() if ' = ' in line)
        if fields.get('Folder') == '+' or 'Path' not in fields:
            continue
        member = fields['Path']
        take(member, int(fields.get('Size', '-1')),
             lambda n: run(['x','-so','-spd','-y','--',str(path),member], n))


def read_mod(path, limits, *, budget=128*MiB):
    """Match complete basenames or .extensions case-insensitively."""
    path = Path(path).resolve()
    result = {}

    def take(name, size, load):
        nonlocal budget
        p = PurePosixPath(name.replace('\\','/').lower())
        limit = limits.get(p.name, limits.get(p.suffix))
        if limit is None or '__macosx' in p.parts or p.name.startswith('._'):
            return
        if (p.is_absolute() or '..' in p.parts or ':' in str(p) or
                any(c in name for c in '\r\n\0') or name.startswith('@')):
            raise ValueError(f'Invalid mod path: {p}')
        if len(result) >= 256:
            raise ValueError('Too many car files in one mod. Choose a smaller pack.')
        if p in result:
            raise ValueError(f'Duplicate file in mod archive: {p}')
        if not 0 <= size <= min(limit,budget):
            raise ValueError(f'Oversized mod file or archive: {p}')
        budget -= size
        blob = load(size)
        if len(blob) != size:
            raise ValueError(f'Truncated or oversized mod file: {p}')
        result[p] = blob

    with path.open('rb') as f:
        header = f.read(8)
    kind = 'rar' if header.startswith(b'Rar!\x1a\x07') else '7z' if header[:6]==b"7z\xbc\xaf\x27\x1c" else 'zip'
    if kind == 'zip':
        try:
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > MAX_MEMBERS:
                    raise ValueError('Too many archive members.')
                for z in archive.infolist():
                    if not z.is_dir():
                        take(z.filename, z.file_size, lambda n: archive.read(z))
        except (RuntimeError, zipfile.BadZipFile) as exc:
            raise ValueError('Expected a readable ZIP, RAR or 7z car archive.') from exc
    else:
        exe = seven_zip()
        if exe:
            _seven(exe, path, take)
        elif os.name != 'nt':
            try:
                _libarchive(path, kind, take)
            except (OSError, AttributeError) as exc:
                raise ValueError('Install 7-Zip or libarchive for RAR and 7z support.') from exc
        else:
            raise ValueError('Install 7-Zip from 7-zip.org, then reopen this RAR or 7z. ZIP works without it.')
    return result
