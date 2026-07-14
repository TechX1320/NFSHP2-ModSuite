"""Resolve optional proprietary test fixtures without machine-specific paths."""

from __future__ import annotations

import os
from pathlib import Path


def fixture_root() -> Path:
    """Return the external fixture root configured by the test operator.

    Proprietary game files are never bundled. Tests that need them should skip
    naturally when ``NFSHP2_TEST_FIXTURES`` is unset or the named file is absent.
    """

    value = os.environ.get("NFSHP2_TEST_FIXTURES", "").strip()
    if value:
        return Path(value).expanduser().resolve(strict=False)
    return Path(__file__).resolve().parent / "_external_fixtures_not_configured"


def fixture_path(relative: str | Path) -> Path:
    return fixture_root() / Path(relative)
