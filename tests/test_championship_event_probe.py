from __future__ import annotations

import json
import struct
from pathlib import Path

from championship_event_probe import (
    apply_event_probe_patch,
    find_reference_title_matches,
    read_decoded_value,
    restore_event_probe_backup,
)
from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes


def test_reference_title_match_finds_ascii_and_utf16():
    data = b"xNational Forest Challengex" + "Ford TS50 Lap Knockout".encode("utf-16le")
    matches = find_reference_title_matches(data)
    assert any(item.event_number == 1 and item.encoding == "ascii" for item in matches)
    assert any(item.event_number == 3 and item.encoding == "utf-16le" for item in matches)


def test_raw_probe_patch_is_guarded_manifested_and_restorable(tmp_path):
    source = tmp_path / "FRONTB.BUN"
    payload = bytearray(b"\0" * 64)
    struct.pack_into("<I", payload, 20, 13)
    source.write_bytes(payload)

    result = apply_event_probe_patch(
        source,
        decoded_offset=20,
        value_type="u32",
        expected_value="13",
        replacement_value="2",
        note="synthetic track-id probe",
    )

    assert struct.unpack_from("<I", source.read_bytes(), 20)[0] == 2
    assert Path(result.backup_path).read_bytes() == bytes(payload)
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["decoded_offset"] == 20
    assert "experimental" in manifest["warning"].lower()
    assert read_decoded_value(source, 20, "u32").startswith("2 ")

    restore_event_probe_backup(source)
    assert source.read_bytes() == bytes(payload)


def test_lzc_probe_patch_preserves_outer_size_and_roundtrips(tmp_path):
    source = tmp_path / "FRONTB.LZC"
    decoded = bytearray((b"championship-data-" * 300) + b"\0" * 256)
    struct.pack_into("<H", decoded, 40, 13)
    initial = build_lzc_bytes(bytes(decoded))
    # Give the synthetic fixture replacement slack, as the real suite does with templates.
    template = initial + b"\0" * 256
    source.write_bytes(template)

    result = apply_event_probe_patch(
        source,
        decoded_offset=40,
        value_type="u16",
        expected_value="13",
        replacement_value="4",
    )

    assert result.compressed is True
    assert source.stat().st_size == len(template)
    patched = decompress_lzc_bytes(source.read_bytes())
    assert struct.unpack_from("<H", patched, 40)[0] == 4


def test_probe_rejects_unexpected_value_without_writing(tmp_path):
    source = tmp_path / "FRONTB.BUN"
    payload = bytearray(b"\0" * 32)
    struct.pack_into("<I", payload, 8, 13)
    source.write_bytes(payload)

    try:
        apply_event_probe_patch(
            source,
            decoded_offset=8,
            value_type="u32",
            expected_value="99",
            replacement_value="2",
        )
    except ValueError as exc:
        assert "Expected" in str(exc)
    else:
        raise AssertionError("Unexpected-value guard did not reject the patch")

    assert source.read_bytes() == bytes(payload)
    assert not Path(str(source) + ".championship.bak").exists()
    assert not Path(str(source) + ".championship_patch.json").exists()
