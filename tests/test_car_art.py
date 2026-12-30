"""Synthetic PS2 and PC paint streams only. Retail assets stay off GitHub."""
from dataclasses import replace
import struct
from zipfile import ZipFile

import pytest

import car_art as art
from car_addition import Compiled
from ea_comp_lzc import build_lzc_bytes
from hp2_pc_paint import catalog
from hp2_tpk import HP2_MAIN_MAGIC, HP2_INFO_MAGIC, HP2_INDEX_MAGIC
from roster import Roster, Addition
from tests.test_car_additions import make_disc
from u1bridge.core import bhash


def _sample():
    header = struct.pack('<IIII84sI', HP2_MAIN_MAGIC, 0, HP2_INFO_MAGIC, 84, b'TEST', HP2_INDEX_MAGIC)
    record = bytearray(164)
    struct.pack_into('<IHHB', record, 32, 0, 16, 16, 4)
    struct.pack_into('<IIII', record, 48, 0, 128, 128, 64)
    p = art.Picture(bytes(record), bytes(128), b'\x7f'*64).named('STOCK')
    return art._pack(header, p.record, p.image+p.palette+bytes(64))+struct.pack('<II', 0, 0), p


def test_append_preserves_existing_images_and_reverses():
    original, p = _sample()
    one = replace(p.named('TEST_SKIN1'), image=b'\xff'*128)
    two = one.named('TEST_SKIN8')
    out = art.rebuild(original, original, [], [one, two])
    pack = art._locate(out)[2]
    stock, a, b = pack.entries
    assert art.read_picture(pack, stock) == p
    assert a.name_hash == bhash(one.name) and b.name_hash == bhash(two.name)
    assert a.image_offset == b.image_offset and a.image_offset != stock.image_offset
    assert not pack.data_start % 128 and not a.palette_offset % 128
    assert art.rebuild(original, out, [one.name, two.name], []) == original
    with pytest.raises(ValueError, match='outside'):
        art.rebuild(original, out, [], [])
    with pytest.raises(ValueError, match='Duplicate'):
        art.rebuild(original, original, [], [one, one])


def test_art_staged_with_model_and_reversible(tmp_path, monkeypatch):
    original, p = _sample()
    extra = [(art.CARS, original), (art.FRONT, original), (art.PACKED, build_lzc_bytes(original))]
    disc = make_disc(tmp_path, monkeypatch, extra=extra)
    r = Roster(disc)
    spec = Addition(19, 'TEST', 6, 0, False, 'TEST', make='Test')
    raw = b'synthetic'
    old = Compiled(19,'TEST',raw,build_lzc_bytes(raw),'ok',[])
    r.apply([spec], imports={'TEST':old})
    before = Roster(disc)
    skins = {n:p.named(n) for n in ('TEST_SKIN1','TEST_SKIN6','TEST_SKIN1B','TEST_SKIN6B')}
    bundle = replace(old, art={art.CARS:skins,art.FRONT:{'CARLOGO_TEST':p.named('CARLOGO_TEST')}},
                     skin=6,make='Test',raw=b'new mesh',packed=build_lzc_bytes(b'new mesh'))
    before.apply(before.current, imports={'TEST':bundle})
    r = Roster(disc)
    assert r.rows[-1] == before.rows[-1]
    assert r.assets['CARS/TEST/GEOMETRY.BIN'] == bundle.raw
    assert r.plan.save_code == before.plan.save_code
    changes = disc.changes()
    disc._validate(changes)
    del changes[art.CARS]
    with pytest.raises(ValueError, match='Missing staged'):
        disc._validate(changes)
    twin = replace(r.current[0], key='TESTHP', keep=None, clone_of=64, hp=True, boost=10)
    r.apply(r.current+[twin])
    menu = art._locate(disc.changes()[art.FRONT])[2]
    assert {e.name for e in menu.entries} == {'STOCK','CARLOGO_TEST','CARLOGO_TESTHP'}
    r = Roster(disc)
    r.apply([r.current[1]])
    disc._validate(disc.changes())
    Roster(disc).apply([])
    assert not disc.changes()


def test_pc_bigf_fsh_decode_and_bounds(tmp_path):
    body = bytearray(48+256**2)
    body[:4], body[16:20] = b'SHPI', b'skin'
    struct.pack_into('<I', body, 20, 32)
    struct.pack_into('<IHH', body, 32, 0x61, 256, 256)
    def make(size):
        header = struct.pack('>4sIIIII', b'BIGF',len(body)+48,1,47,48,size)
        path = tmp_path/'mod.zip'
        with ZipFile(path,'w') as z:
            z.writestr('Cars/M5/skin.viv', (header+b'skin00.fsh\0').ljust(48,b'\0')+body)
            z.writestr('Cars/M5/vehicle.ini', '[skin00]\ncolor_id=red\n[paintcolor0]\npaintr=220\npaintg=0\npaintb=10')
            z.writestr('unrelated.exe', b'ignored')
        return path
    with pytest.raises(ValueError,match='past'):
        catalog(make(len(body)+1))
    design, = catalog(make(len(body)))
    assert design.color == (220,0,10) and design.car == 'm5'
    assert list(tmp_path.iterdir()) == [tmp_path/'mod.zip']
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    assert design.decode().size == (256,256)
    with pytest.raises(ValueError,match='dimensions'):
        replace(design,fsh=design.fsh[:-1]).decode()


def test_streaming_table_boundaries():
    from edition_slus import RosterPlan
    small = RosterPlan((19,))
    large = replace(small, large_textures=True)
    header, picture = _sample()

    def pack(n):
        return art._pack(header, picture.record*n, bytes(256))

    assert art.index_end(pack(783)) == 128520
    assert art.index_end(pack(791)) == 129832
    art.check_limit(pack(798), small)
    with pytest.raises(ValueError, match='131,144.*131,072'):
        art.check_limit(pack(799), small)
    for n in (799, 807, 863, 1198):
        art.check_limit(pack(n), large)
    with pytest.raises(ValueError, match='196,608'):
        art.check_limit(pack(1199), large)
    for invalid in (header[:10], header[:109], pack(0), bytes(160)):
        with pytest.raises(ValueError):
            art.index_end(invalid)


def test_reapply_oversized_beta6_workspace_and_remove(tmp_path, monkeypatch):
    from direct_iso import SLUS
    menu, p = _sample()
    records = b''.join(p.named(f'STOCK{i}').record for i in range(783))
    bank = art._pack(menu, records, p.image+p.palette+bytes(64))
    disc = make_disc(tmp_path, monkeypatch, extra=[
        (art.CARS, bank), (art.FRONT, menu), (art.PACKED, build_lzc_bytes(menu))])
    specs, bundles = [], {}
    for key in ('TEST', 'OTHER'):
        raw = key.encode()
        skins = {key+s: p.named(key+s) for s in ('_SKIN1', '_SKIN6', '_SKIN1B', '_SKIN6B',
                                                   '_TIRE', '_WHEEL_BLUR', '_SHADOWFE', '_SHADOWIG')}
        bundles[key] = Compiled(19, key, raw, build_lzc_bytes(raw), 'ok', [],
                                art={art.CARS: skins, art.FRONT: {'CARLOGO_'+key: p.named('CARLOGO_'+key)}}, skin=6)
        specs.append(Addition(19, key, 6, 0, False, key))
    Roster(disc).apply(specs, imports=bundles)
    good = disc.changes()
    disc._validate(good)
    assert Roster(disc).plan.large_textures
    # Simulate the older test executable with no read extension.
    path = disc.path(SLUS)
    legacy = bytearray(good[SLUS])
    legacy[26] = 0
    path.write_bytes(legacy)
    with pytest.raises(ValueError, match='131,144'):
        disc._validate(disc.changes())
    old = Roster(disc)
    assert old.repair_textures
    old.apply(old.current)
    assert disc.changes() == good
    repaired = Roster(disc)
    assert not repaired.repair_textures
    assert repaired.plan.save_code == old.plan.save_code
    repaired.apply(repaired.current[:1])
    assert not Roster(disc).plan.large_textures
    Roster(disc).apply([])
    assert not disc.changes()
