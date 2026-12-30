#!/usr/bin/env python3
"""Open and transactionally save HP2 TexturePacks, including embedded packs.

HP2 keeps several useful texture libraries as standalone BIN files, while the
frontend/global/in-game packs are embedded in the decoded FRONTB/GLOBALB/
INGAMEB bundles. This module presents both layouts as one fixed-size
TexturePack document and preserves BIN/BUN + LZC synchronization on save.
"""
from __future__ import annotations

import os
import shutil
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes
from hp2_tpk import HP2_MAIN_MAGIC, HP2TexturePack

PAIR_STEMS = {"FRONTB", "GLOBALB", "INGAMEB"}


def _atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def find_texture_pack_regions(decoded: bytes) -> Tuple[Tuple[int, int, str], ...]:
    """Return validated ``(offset, total_size, pack_name)`` regions."""
    magic = struct.pack("<I", HP2_MAIN_MAGIC)
    found = []
    cursor = 0
    while True:
        offset = decoded.find(magic, cursor)
        if offset < 0:
            break
        cursor = offset + 1
        if offset + 8 > len(decoded):
            continue
        payload_size = struct.unpack_from("<I", decoded, offset + 4)[0]
        total_size = payload_size + 8
        if total_size < 0x70 or offset + total_size > len(decoded):
            continue
        try:
            pack = HP2TexturePack.from_bytes(decoded[offset:offset + total_size])
        except Exception:
            continue
        found.append((offset, total_size, pack.info_name))
    return tuple(found)


@dataclass(frozen=True)
class TextureSourceDocument:
    selected_path: Path
    decoded_bytes: bytes
    pack_offset: int
    pack_size: int
    pack_name: str
    bun_path: Optional[Path] = None
    lzc_path: Optional[Path] = None
    standalone_path: Optional[Path] = None

    @property
    def is_bundle_pair(self) -> bool:
        return self.bun_path is not None and self.lzc_path is not None

    @property
    def source_description(self) -> str:
        if self.is_bundle_pair:
            return f"embedded {self.pack_name} pack in synchronized {self.bun_path.name}/{self.lzc_path.name}"
        if self.pack_offset:
            return f"embedded {self.pack_name} pack at 0x{self.pack_offset:X} in {self.selected_path.name}"
        return f"standalone {self.pack_name} TexturePack"

    def pack_bytes(self) -> bytes:
        return self.decoded_bytes[self.pack_offset:self.pack_offset + self.pack_size]

    def with_pack_bytes(self, pack_bytes: bytes) -> bytes:
        if len(pack_bytes) != self.pack_size:
            raise ValueError(
                f"TexturePack byte length changed from {self.pack_size:,} to {len(pack_bytes):,}. "
                "Record replacement must preserve the embedded pack size."
            )
        out = bytearray(self.decoded_bytes)
        out[self.pack_offset:self.pack_offset + self.pack_size] = pack_bytes
        return bytes(out)


def _pair_paths(path: Path) -> Tuple[Optional[Path], Optional[Path]]:
    stem = path.stem.upper()
    if stem not in PAIR_STEMS:
        return None, None
    bun = path.with_name(path.stem + ".BUN")
    lzc = path.with_name(path.stem + ".LZC")
    if path.suffix.upper() == ".BUN":
        bun = path
    elif path.suffix.upper() == ".LZC":
        lzc = path
    if bun.is_file() and lzc.is_file():
        return bun, lzc
    return None, None


def open_texture_source(path: Path, *, preferred_pack_index: int = 0) -> TextureSourceDocument:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)

    bun_path, lzc_path = _pair_paths(path)
    standalone_path: Optional[Path] = path
    if bun_path and lzc_path:
        lzc_raw = lzc_path.read_bytes()
        decoded = decompress_lzc_bytes(lzc_raw)
        bun_raw = bun_path.read_bytes()
        if decoded != bun_raw:
            raise ValueError(
                f"{bun_path.name} is not byte-identical to decompressed {lzc_path.name}. "
                "Restore or synchronize the pair before editing embedded textures."
            )
        standalone_path = None
    elif path.suffix.upper() == ".LZC":
        decoded = decompress_lzc_bytes(path.read_bytes())
    else:
        decoded = path.read_bytes()

    regions = find_texture_pack_regions(decoded)
    if not regions:
        raise ValueError(f"No supported HP2 TexturePack was found in {path.name}.")
    if preferred_pack_index < 0 or preferred_pack_index >= len(regions):
        raise IndexError("TexturePack selection is outside the detected region list.")
    offset, size, name = regions[preferred_pack_index]
    return TextureSourceDocument(
        selected_path=path,
        decoded_bytes=decoded,
        pack_offset=offset,
        pack_size=size,
        pack_name=name,
        bun_path=bun_path,
        lzc_path=lzc_path,
        standalone_path=standalone_path,
    )


def _backup(path: Path) -> Path:
    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    return backup


def open_original_texture_source(document: TextureSourceDocument) -> TextureSourceDocument:
    """Open the clean ``.bak`` baseline when available, otherwise current bytes."""
    if document.is_bundle_pair:
        assert document.bun_path and document.lzc_path
        bun_backup = document.bun_path.with_suffix(document.bun_path.suffix + ".bak")
        lzc_backup = document.lzc_path.with_suffix(document.lzc_path.suffix + ".bak")
        if bun_backup.is_file() and lzc_backup.is_file():
            decoded = decompress_lzc_bytes(lzc_backup.read_bytes())
            if decoded != bun_backup.read_bytes():
                raise ValueError("Original bundle backups are not synchronized.")
            regions = find_texture_pack_regions(decoded)
            match = next((r for r in regions if r[0] == document.pack_offset and r[1] == document.pack_size), None)
            if match is None:
                raise ValueError("Original bundle backup does not contain the same embedded TexturePack region.")
            return TextureSourceDocument(
                selected_path=document.selected_path,
                decoded_bytes=decoded,
                pack_offset=match[0],
                pack_size=match[1],
                pack_name=match[2],
                bun_path=document.bun_path,
                lzc_path=document.lzc_path,
            )
        return document

    source = document.standalone_path or document.selected_path
    backup = source.with_suffix(source.suffix + ".bak")
    if not backup.is_file():
        return document
    backup_doc = open_texture_source(backup)
    if backup_doc.pack_size != document.pack_size:
        raise ValueError("Original texture backup has a different TexturePack size.")
    return TextureSourceDocument(
        selected_path=document.selected_path,
        decoded_bytes=backup_doc.decoded_bytes,
        pack_offset=backup_doc.pack_offset,
        pack_size=backup_doc.pack_size,
        pack_name=backup_doc.pack_name,
        standalone_path=source,
    )


def save_texture_source(document: TextureSourceDocument, pack_bytes: bytes) -> TextureSourceDocument:
    """Save one modified pack and verify every written container/pair."""
    decoded_new = document.with_pack_bytes(pack_bytes)

    if document.is_bundle_pair:
        assert document.bun_path and document.lzc_path
        bun_path, lzc_path = document.bun_path, document.lzc_path
        lzc_old = lzc_path.read_bytes()
        if (bun_path.read_bytes() != document.decoded_bytes
                or decompress_lzc_bytes(lzc_old) != document.decoded_bytes):
            raise RuntimeError("The bundle changed since the texture was opened. Reopen it before saving.")
        _backup(bun_path)
        _backup(lzc_path)
        # Prefer the original slot when compression still fits; build_lzc_bytes
        # naturally grows when the new stream exceeds the old padded length.
        lzc_new = build_lzc_bytes(
            decoded_new,
            template=lzc_old,
            preserve_template_size=True,
            max_chain=256,
        )
        if decompress_lzc_bytes(lzc_new) != decoded_new:
            raise RuntimeError("Recompressed bundle failed LZC/BUN round-trip verification.")

        bun_tmp = bun_path.with_name(bun_path.name + ".texture.tmp")
        lzc_tmp = lzc_path.with_name(lzc_path.name + ".texture.tmp")
        try:
            bun_tmp.write_bytes(decoded_new)
            lzc_tmp.write_bytes(lzc_new)
            if bun_tmp.read_bytes() != decompress_lzc_bytes(lzc_tmp.read_bytes()):
                raise RuntimeError("Temporary bundle pair is not synchronized.")
            os.replace(bun_tmp, bun_path)
            os.replace(lzc_tmp, lzc_path)
        finally:
            bun_tmp.unlink(missing_ok=True)
            lzc_tmp.unlink(missing_ok=True)
        if bun_path.read_bytes() != decompress_lzc_bytes(lzc_path.read_bytes()):
            raise RuntimeError("Saved bundle pair is not synchronized.")
        return open_texture_source(document.selected_path)

    source = document.standalone_path or document.selected_path
    _backup(source)
    _atomic_write(source, decoded_new)
    saved = open_texture_source(source)
    if saved.decoded_bytes != decoded_new:
        raise RuntimeError("Saved texture source does not match verified editor bytes.")
    return saved
