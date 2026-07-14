#!/usr/bin/env python3
"""Data-driven path recovery rules for hash-named HP2 PS2 ZZDATA entries.

Keep archive-name knowledge here rather than in the Tk UI or extraction workflow.
Each entry is validated before it is moved into the normal extracted-tree layout.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KnownArchiveFile:
    archive_name: str
    destination: str
    expected_size: int
    expected_sha256: str
    role: str


KNOWN_ARCHIVE_FILES = (
    KnownArchiveFile(
        archive_name="CA52719E",
        destination="CARS/DIABLO/GEOMETRY.BIN",
        expected_size=527_872,
        expected_sha256="4777bfa6db5a2eb888b410efafb240ad83fedb4f2ddf5f0d43cc346c093c9823",
        role="Diablo decompressed car geometry",
    ),
    KnownArchiveFile(
        archive_name="CA529E4E",
        destination="CARS/DIABLO/GEOMETRY.LZC",
        expected_size=343_767,
        expected_sha256="5c1a843bed534cbba478e195de820b5dd2ab55662efb11086229f11070af887b",
        role="Diablo EA-COMP car geometry",
    ),
)

KNOWN_ARCHIVE_PATHS = {item.archive_name: item.destination for item in KNOWN_ARCHIVE_FILES}
