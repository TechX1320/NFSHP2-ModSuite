"""Synthetic CFG1 records and additive conversion tests. No game files."""
from dataclasses import replace
import struct
from zipfile import ZipFile

import pytest

from car_addition import Compiled, read_package
from ea_comp_lzc import build_lzc_bytes
from roster import Addition, Roster
from tests.test_car_additions import make_disc
from u1bridge import config


def _record():
    row = bytearray(config.SIZE)
    struct.pack_into('<32s32s32s', row, 0, b'TEST', b'TEST', b'CARS\\TEST\\GEOMETRY.BIN')
    struct.pack_into('<16s', row, 192, b'BRAND')
    for i, side in enumerate((1, -1, -1, 1)):
        struct.pack_into('<3f4x2f4xf', row, 288+48*i, 1.325 if i<2 else -1.325,
                         .74*side, .02, .3266, .245, .88*side)
    struct.pack_into('<6fif8f4f9f9f', row, 704, .93, 3500., 3.545, 3.545, .5, .2, 6, 10.,
                     -3., 0., 3.8, 2.8, 2., 1.5, 1., .8, 850., 8000., 9000., .3,
                     *([.25]*9), *([.125]*9))
    return row


def _file(row):
    # Literal groups, including the initial unused back-reference flags.
    body = b'\0' + b''.join(b'\0'+row[i:i+8] for i in range(0, len(row), 8))
    return struct.pack('<4sI32s', b'CFG1', 19, b'NFS-CfgEd by nfsu360') + bytes((b-37)%256 for b in body)


def test_cfg_package_and_info(tmp_path):
    data = _file(_record())
    cfg = config.decode(data)
    assert cfg.wheelbase == pytest.approx(2.65)
    assert cfg.wheels[0].draw_y == pytest.approx(.0175, abs=1e-6)
    assert '2.650 m' in cfg.describe() and '8,000 rpm' in cfg.describe()
    assert cfg.specs()['gears'] == 6
    path = tmp_path/'model.zip'
    with ZipFile(path, 'w') as z:
        z.writestr('Test/GEOMETRY.BIN', b'geo')
        z.writestr('Test/TEXTURES.BIN', b'paint')
        z.writestr('setup.u1car', data)
    assert read_package(path, with_config=True) == (b'geo', b'paint', cfg)
    with ZipFile(path, 'a') as z:
        z.writestr('Test/another.U1CAR', data)
    with pytest.raises(ValueError, match='Ambiguous'):
        read_package(path, with_config=True)
    assert read_package(path) == (b'geo', b'paint')
    src = tmp_path/'sample.u1car'
    src.write_bytes(data)
    folder = tmp_path/'TEST'
    folder.mkdir()
    (folder/'GEOMETRY.BIN').write_bytes(b'geo')
    assert read_package(src, with_config=True) == (b'geo', None, cfg)


def test_cfg_checks():
    data = _file(_record())
    for invalid in (b'', data[:4], data[:-1], data+b'junk', data[:4]+bytes(4)+data[8:]):
        with pytest.raises(ValueError):
            config.decode(invalid)
    for offset, value in [(288, float('nan')), (292, 0.), (304, 1.2), (336, .7), (316, 0.)]:
        bad = _record()
        struct.pack_into('<f', bad, offset, value)
        with pytest.raises(ValueError):
            config.decode(_file(bad))
    bad = _record()
    struct.pack_into('<i', bad, 728, 8)
    cfg = config.parse_record(bad)
    with pytest.raises(ValueError, match='powertrain'):
        cfg.powertrain()


def test_fit_tune_and_visual_refresh(tmp_path, monkeypatch):
    disc = make_disc(tmp_path, monkeypatch)
    r = Roster(disc)
    stock = r.rows[:]
    cfg = config.decode(_file(_record()))
    fit = cfg.fit(stock[19])
    raw = b'geometry'
    bundle = Compiled(19, 'TEST', raw, build_lzc_bytes(raw), 'ok', [], skin=6,
                      make='BRAND', fit=fit, powertrain=cfg.powertrain())
    spec = Addition(19, 'TEST', 6, 0, False, 'TEST', make='BRAND')
    r.apply([spec], imports={'TEST': bundle})
    r = Roster(disc)
    assert r.rows[:64] == stock
    row = r.rows[64]
    assert row[288:416] == bundle.preview_row(stock[19])[288:416]
    assert struct.unpack_from('<5f', row, 288) == pytest.approx((1.325, .74, .3266, .3266, .245))
    assert struct.unpack_from('<f', row, 624+8)[0] == pytest.approx(3.545)
    assert struct.unpack_from('<9f', row, 704) == (.375,)*9
    assert row[740:800] == stock[19][740:800]
    with pytest.raises(ValueError, match='preserve'):
        r.apply(r.current, imports={'TEST': bundle})
    twin = replace(r.current[0], key='TESTHP', keep=None, clone_of=64, hp=True, boost=10)
    r.apply(r.current+[twin])
    r = Roster(disc)
    refresh = replace(bundle, powertrain=b'', fit=replace(fit, shift=.1))
    r.apply(r.current, imports={'TEST': refresh})
    updated = Roster(disc)
    for k in (64, 65):
        assert updated.rows[k][416:] == r.rows[k][416:]
        assert struct.unpack_from('<f', updated.rows[k], 296)[0] == pytest.approx(.12)
    assert updated.plan.save_code == r.plan.save_code
    updated.apply(updated.current, imports={'TEST': replace(refresh, fit=None)})
    reset = Roster(disc)
    for k in (64, 65):
        assert reset.rows[k][288:416] == stock[19][288:416]
        assert reset.rows[k][416:] == updated.rows[k][416:]
