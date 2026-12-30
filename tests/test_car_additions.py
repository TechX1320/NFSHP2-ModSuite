"""Synthetic roster, ISO growth and model regressions. No commercial assets."""
from dataclasses import replace
import struct
from zipfile import ZipFile

import pytest

from car_addition import read_package, Compiled
from direct_iso import DirectISO, ISOIndex, SLUS
from ea_comp_lzc import build_lzc_bytes
from edition_slus import RosterPlan
from hp2_mesh import _parse_packet
from m5_edition import _text, _word
import roster
from roster import Addition, Roster, names_for
from tests.test_direct_iso import RAW, COMP
from tests.test_edition_runtime import _cars
from tests.test_growing_zzdata import _make_hp2_like_tail_iso
from u1bridge.core import Vertex, Strip, encode_strip, decode_strip
from u1bridge.jdlz import decompress
from zzdata_index import nfs_filename_hash, normalize_archive_path


def test_only_load_car_pair(tmp_path):
    path = tmp_path / "car.zip"
    with ZipFile(path, "w") as z:
        z.writestr("PC/geometry.bin", b"mesh")
        z.writestr("PC/TEXTURES.BIN", b"texture")
        z.writestr("other/TEXTURES.BIN", b"wrong")
        z.writestr("setup.exe", b"ignored")
        z.writestr("tune.u1car", b"ignored")
    assert read_package(path) == (b"mesh", b"texture")
    with ZipFile(path, "a") as z:
        z.writestr("other/GEOMETRY.BIN", b"ambiguous")
    with pytest.raises(ValueError, match="single-car"):
        read_package(path)
    assert list(tmp_path.iterdir()) == [path]


def test_texture_stream():
    raw = b"JDLZ\x02\x10\0\0" + struct.pack("<II", 6, 23) + b"\x08\x01abc\x02\0"
    assert decompress(raw) == b"abcabc"
    with pytest.raises(ValueError):
        decompress(raw[:-1])
    with pytest.raises(ValueError):
        decompress(raw[:-2]+b"\x0e\0")


def test_packet_restart_never_joins_panels():
    verts = [Vertex((float(x), float(y), 0.), (.5, .5), 0xffff, (0, 0, 127))
             for x, y in ((0, 0), (1, 0), (0, 1), (20, 0), (21, 0), (20, 1))]
    strip = Strip(verts, [True, True, False]*2, 0)
    raw = encode_strip(strip)
    assert decode_strip(raw).dead == strip.dead
    record = bytearray(64)
    struct.pack_into("<I", record, 28, 6 << 8 | 2 << 16)
    decoded = _parse_packet(0, raw, 0, 0, record)
    assert list(map(set, decoded.decoded_faces)) == [{0, 1, 2}, {3, 4, 5}]


def test_disconnected_surfaces_stay_separate():
    np = pytest.importorskip("numpy")
    from u1bridge.assemble import _reduce
    points = np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0], [1., 1, 0], [.5, .5, 0]])
    faces = np.array([[0,1,4], [1,3,4], [3,2,4], [2,0,4]])
    groups = [(points + (0, 0, z), np.ones_like(points), faces) for z in (0., .01)]
    out = _reduce(groups, 6, {})
    assert sum(len(f) for v, c, f in out) <= 6
    assert all(np.allclose(v[:, 2], z) for (v, c, f), z in zip(out, (0., .01)))


def make_disc(tmp_path, monkeypatch, many=False, extra=()):
    # Fake only the authenticated runtime for a synthetic disc. The real
    # runtime has separate instruction and opt-in clean-image tests.
    def signature(exe):
        return (RosterPlan(tuple(exe[1:1+exe[0]]), save_code=exe[16:26].decode(),
                           large_textures=bool(exe[26])) if exe[0] else None)
    def patch(exe, plan):
        return (bytes([len(plan.bases), *plan.bases]).ljust(16, b"\0")+plan.save_code.encode()
                +bytes([getattr(plan, "large_textures", False)])).ljust(len(exe), b"\0")
    monkeypatch.setattr(roster, "unstage_executable", lambda exe: (bytes(len(exe)), signature(exe) or RosterPlan(())))
    monkeypatch.setattr(roster, "patch_executable", patch)
    monkeypatch.setattr(roster, "trial_signature", signature)
    source = tmp_path / "original.iso"
    raw = _cars()
    data = [(RAW, raw), (COMP, build_lzc_bytes(raw)), (names_for("BMWM5")[0], b"old")]
    data.extend(extra)
    if many:
        data.extend((f"UNKNOWN/{k}.BIN", b"other data") for k in range(167))
    archive, index = bytearray(), bytearray()
    for name, payload in data:
        key = nfs_filename_hash(normalize_archive_path(name))
        index.extend(struct.pack("<IIi", key, len(archive)//2048, len(payload)))
        archive.extend(payload.ljust(((len(payload)+2047)//2048)*2048, b"\0"))
    _make_hp2_like_tail_iso(source, index, archive, slus=bytes(4096), system_cnf=b"BOOT")
    return DirectISO(source, tmp_path / "cache")


@pytest.mark.parametrize("many", (False, True))
def test_import_adds_unique_pair_and_can_remove_it(tmp_path, monkeypatch, many):
    disc = make_disc(tmp_path, monkeypatch, many)
    original = disc.source.read_bytes()
    model = b"new model"*300
    bundle = Compiled(19, "CUSTOM", model, build_lzc_bytes(model), "ok", [])
    item = Addition(19, "CUSTOM", 6, 0, False, "CUSTOM", make="Brand")
    out = tmp_path / "game.iso"
    r = Roster(disc)
    r.apply([item], imports={"CUSTOM": bundle})
    assert not out.exists() and disc.source.read_bytes() == original
    r = Roster(disc)
    twin = replace(r.current[0], key="CUSTOMHP", keep=None, clone_of=64, hp=True, boost=20)
    r.apply(r.current+[twin])
    r = Roster(disc)
    assert r.rows[:64] == _original_rows()
    assert _word(r.rows[-1], 0x53c) == 0
    assert r.rows[-1][0xe4] == 1
    assert _text(r.rows[64], 32) == _text(r.rows[65], 32) == b"CUSTOM"
    assert struct.unpack_from("<f", r.rows[65], 0x2c0)[0] == 120
    assert struct.unpack_from("<f", r.rows[65], 0x2e4)[0] == 100
    assert len(r.assets) == 2
    assert "ZDIR" in disc.layout_reason(None)
    disc.build(out)
    check = ISOIndex(out)
    check.resolve_car_paths()
    assert len(check.rows) == len(disc.rows)+2
    assert (check.zdir.offset != disc.zdir.offset) == many
    assert check.original(names_for("BMWM5")[0]) == b"old"
    assert check.original(names_for("CUSTOM")[0]) == model
    assert check.original(names_for("CUSTOM")[1]) == bundle.packed
    assert not disc.layout_reason(disc.output_status(out)[0])
    assert disc.build(out, quick_only=True).mode == "Already current"
    # A small performance edit should go to the relocated image in place.
    from globalb_pair import save_synchronized_globalb_pair
    from m5_edition import STRIDE
    edit = bytearray(r.bun)
    struct.pack_into("<f", edit, 16+65*STRIDE+0x2c0, 144.)
    save_synchronized_globalb_pair(bytes(edit), disc.path(COMP))
    result = disc.build(out, quick_only=True)
    assert result.mode == "Incremental"
    assert ISOIndex(out).original(RAW) == edit
    assert disc.build(out, quick_only=True).mode == "Already current"
    r = Roster(disc)
    r.apply([r.current[1]])
    assert Roster(disc).rows[64][0xe4] == 1
    assert struct.unpack_from("<f", Roster(disc).rows[64], 0x2c0)[0] == 144.
    Roster(disc).apply([])
    assert not disc.changes()
    disc.build(out)
    assert out.read_bytes() == original == disc.source.read_bytes()


def _original_rows():
    from m5_edition import _tables, _chunks
    return _tables(_chunks(_cars()))[1]


def test_reject_invalid_or_concurrent_edit_and_roll_back(tmp_path, monkeypatch):
    disc = make_disc(tmp_path, monkeypatch)
    r = Roster(disc)
    s = Addition(19, "FRESH", 6)
    for bad in ([s, s], [replace(s, key="BMWM5")], [replace(s, boost=-1)],
                [replace(s, skin=9)], [replace(s, model="FRESH")]):
        with pytest.raises(ValueError):
            r.apply(bad)
    assert not disc.changes()
    original = roster._atomic
    def fail(path, value):
        if path == disc.path(SLUS):
            raise OSError("write fault")
        original(path, value)
    monkeypatch.setattr(roster, "_atomic", fail)
    with pytest.raises(OSError, match="write fault"):
        r.apply([s])
    assert not disc.changes()
    disc.stage(SLUS).write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="changed"):
        r.apply([s])
    assert disc.changes() == {SLUS: b"changed"}


def test_optional_private_car_end_to_end():
    from tests.fixture_paths import fixture_path
    folder = fixture_path("UG1")
    if not all((folder/name).is_file() for name in ("CAR.zip", "GEOMETRY.BIN", "template.txt")):
        pytest.skip("supply an external U1 ZIP, HP2 donor BIN and template ID")
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from u1bridge.assemble import build
    from u1bridge.core import read_geometry
    from hp2_mesh import parse_track_model_library
    raw = (folder/"GEOMETRY.BIN").read_bytes()
    donor = (folder/"template.txt").read_text().strip()
    compiled, summary, preview = build(*read_package(folder/"CAR.zip"), donor, raw,
                                       "CUSTOM", (40, 80, 160))
    assert preview and len(compiled) == len(raw)
    assert all(read_geometry(compiled).solid("CUSTOM_"+c) is not None for c in "ABCD")
    view = parse_track_model_library(compiled)
    assert all(p.decoded_faces is not None for s in view.models for p in s.packets)
