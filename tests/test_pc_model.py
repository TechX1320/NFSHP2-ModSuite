"""Synthetic PC object, wheel and material tests. No game data required."""
import struct
from types import SimpleNamespace

import pytest

from car_art import Picture
from car_materials import bind_parts, LAMPS
from hp2_pc_model import _mesh, _tables, read_parts, fit_wheels, Source
from hp2_pc_paint import _members
from u1bridge.core import bhash


def _data():
    data = bytearray(320)
    for j in range(4):
        struct.pack_into('<10f', data, j*40, j, 1, -1, 0, 0, 1, 0, 0, .25, .75)
    struct.pack_into('<7H', data, 160, 0, 1, 2, 2, 2, 1, 3)
    struct.pack_into('<I', data, 256, 40)
    struct.pack_into('<II32xII', data, 272, 0, 4, 160, 7)
    return data


def _object(data):
    # Minimal object with one primitive and two offsets into its own data.
    names = b'\0.shstrtab\0.data\0.symtab\0.strtab\0.rel.data\0'
    strings = b'\0__geoprimdatabuffer_0_4\0'
    syms = bytes(16)+struct.pack('<IIIBBH', 0, 0, 0, 3, 0, 2)
    syms += struct.pack('<IIIBBH', 1, 200, 0, 1, 0, 2)
    rel = struct.pack('<4I', 272, 258, 312, 258)
    obj = bytearray(52+40*6)
    obj[:7] = b'\x7fELF\1\1\1'
    struct.pack_into('<HH', obj, 16, 1, 8)
    struct.pack_into('<I', obj, 32, 52)
    struct.pack_into('<3H', obj, 46, 40, 6, 1)
    for i, (kind, section) in enumerate(zip((3, 1, 2, 3, 9), (names, data, syms, strings, rel)), 1):
        name = names.split(b'\0')[i]
        struct.pack_into('<6I', obj, 52+i*40, names.index(name), kind, 0, 0, len(obj), len(section))
        obj.extend(section)
    return bytes(obj)


def test_pc_positions_and_strip_parity():
    pytest.importorskip('numpy')
    data, prim, offsets = _tables(_object(_data()))
    assert prim == {0: 200} and offsets == {272, 312}
    xyz, normal, uv, triangles = _mesh(data, prim[0], offsets)
    assert tuple(xyz[3]) == (1, -3, 1)
    assert tuple(normal[0]) == (0, 0, 1)
    assert tuple(uv[2]) == (.25, .75)
    assert triangles.tolist() == [[2, 1, 0], [3, 1, 2]]


@pytest.mark.parametrize('pos,fmt,value', [
    (160, 'H', 4), (0, 'f', float('nan')), (256, 'I', 32), (316, 'I', 400000),
])
def test_invalid_model_before_compile(pos, fmt, value):
    pytest.importorskip('numpy')
    data = _data()
    struct.pack_into('<'+fmt, data, pos, value)
    with pytest.raises(ValueError):
        _mesh(data, 200, {272, 312})


def test_pc_object_and_catalog_bounds():
    obj = _object(_data())
    with pytest.raises(ValueError, match='section'):
        _tables(obj[:-1])
    with pytest.raises(ValueError, match='part list'):
        read_parts(Source(obj, b'', ('WRONG',), '', '', ''))
    table = b''.join(struct.pack('>II', 36, 10)+n+b'\0' for n in (b'a',b'b'))
    with pytest.raises(ValueError, match='BIGF'):
        dict(_members(b'BIGF'+struct.pack('>III',46,2,36)+table+bytes(10)))


def test_fit_four_pc_wheels():
    np = pytest.importorskip('numpy')
    wheels = {}
    for axle, x in (('FRONT',1.35), ('REAR',-1.35)):
        for side, y in (('LEFT',.8), ('RIGHT',-.8)):
            wheels[axle,side] = (np.array([[x-.33,y-.1,0],[x+.33,y+.1,.66]]),)
    fit = fit_wheels(wheels, bytes(416))
    assert [w.y for w in fit.wheels] == pytest.approx([.8,-.8,-.8,.8])
    assert fit.wheels[0].x-fit.wheels[2].x == pytest.approx(2.7)
    assert fit.shift == pytest.approx(0)
    wheels['REAR','RIGHT'][0][:,0] += .1
    with pytest.raises(ValueError, match='disagree'):
        fit_wheels(wheels, bytes(416))


def test_long_texture_names_and_mesh_bindings():
    picture = Picture(bytes(164), b'', b'')
    for suffix in LAMPS:
        for n in range(4,13):
            name = 'A'*n+suffix
            assert picture.named(name).name == name
    solid = SimpleNamespace(textures=[bhash('BMWM5_TIRE'), bhash('BMWM5_BRAKELIGHT_LEFT'),
                                      bhash('COMMON')], raw_tex_table=b'cached')
    bind_parts(SimpleNamespace(solids=lambda: [solid]), 'BMWM5', 'PATROL')
    assert solid.raw_tex_table is None
    assert solid.textures == [bhash('PATROL_TIRE'), bhash('PATROL_BRAKELIGHT_LEFT'), bhash('COMMON')]


def test_uv_seam_survives_mesh_reduction():
    np = pytest.importorskip('numpy')
    pytest.importorskip('PIL')
    from u1bridge.assemble import _collapse
    pos = np.array([[0,0,0],[1,0,0],[0,1,0],[0,-1,0]])
    uv = np.array([[0,0],[1,0],[0,1],[1,1],[1,0],[0,1]])
    faces = np.array([[0,1,2],[3,5,4]])
    p, attrs, tri = _collapse(pos, uv, faces, np.array([0,1,2,0,3,1]))
    assert len(tri) == 2
    assert attrs[(p==0).all(axis=1)].tolist() == [[0,0],[1,1]]


def test_embedded_part_table_overrides_stale_ini():
    from hp2_pc_model import _parts, _wheel
    names = ('ALPHA_OPAQUE_RUBBER_WFLShape','ALPHA_OPAQUE_RUBBER_WRRShape')
    data = bytearray(152)
    labels = b'car\0'+b''.join(n.encode()+b'\0' for n in names)
    data[:len(labels)] = labels
    struct.pack_into('<II',data,96,4,5+len(names[0]))
    struct.pack_into('<II',data,140,2,96)
    for ini in ((),names[::-1]):
        assert _parts(data,2,{144,96,100},ini) == names
    with pytest.raises(ValueError,match='part list'):
        _parts(data,2,{144,96},())
    assert _wheel(names[0].upper())==('FRONT','LEFT')
    assert _wheel(names[1].upper())==('REAR','RIGHT')
    assert _wheel('RUBBER_WHEEL_REAR_LEFTSHAPE')==('REAR','LEFT')
    assert _wheel('GEOM_STEERINGWHEELSHAPE') is None


def test_normals_and_empty_placeholder():
    np = pytest.importorskip('numpy')
    data = _data()
    struct.pack_into('<f',data,20,1.26)
    _, normals, _, _ = _mesh(data,200,{272,312})
    assert np.linalg.norm(normals[0])==pytest.approx(1)
    data[:40]=bytes(40)
    struct.pack_into('<I',data,276,1)
    struct.pack_into('<I',data,316,4)
    struct.pack_into('<4H',data,160,0,0,0,1)
    assert len(_mesh(data,200,{272,312})[3])==0
    struct.pack_into('<H',data,166,2)
    with pytest.raises(ValueError,match='index'):
        _mesh(data,200,{272,312})


def test_tread_band_and_circular_seam():
    np = pytest.importorskip('numpy')
    pytest.importorskip('PIL')
    from u1bridge.tires import map_tread, wheel_page
    from PIL import Image
    page=wheel_page(Image.new('RGB',(512,512),'red'))
    assert page.size==(128,128) and page.mode=='P'
    assert set(np.unique(np.asarray(page)[96:]))=={12,13,14,15}
    mesh=SimpleNamespace(v=[(-1.,-.2,.1),(-1.,.2,.1),(-1.,.2,-.1),(0,0,0)],
                         vt=[(.5,.1)]*4,vc=[None]*4)
    faces=[('',[(i,i,i) for i in ids]) for ids in ((0,1,2),(1,2,3))]
    map_tread(mesh,faces)
    u,v=zip(*(mesh.vt[c[1]] for c in faces[0][1]))
    assert max(u)-min(u)<.1 and max(v)<.25
    assert all(mesh.vt[c[1]][1]>.25 for c in faces[1][1])
