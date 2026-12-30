"""Use tiny generated containers. No third-party car files required."""
import os
import struct
from zipfile import ZipFile
from zlib import crc32

import pytest

from car_addition import read_package
from mod_archive import read_mod, seven_zip
from hp2_pc_paint import catalog


def _rar():
    def header(kind, flags, data):
        blob = struct.pack('<BHH',kind,flags,7+len(data))+data
        return struct.pack('<H',crc32(blob)&65535)+blob

    name, data = b'Car/geometry.bin', b'mesh'
    info = struct.pack('<IIBIIBBHI',4,4,2,crc32(data),0,20,0x30,len(name),32)
    return (b'Rar!\x1a\x07\x00'+header(0x73,0,bytes(6))+header(0x74,0x8000,info+name)+
            data+header(0x7b,0,b''))


# A 7z containing only Car/geometry.bin with the same four bytes.
SEVEN = bytes.fromhex(
    '377abcaf271c00049f337edb71000000000000001400000000000000fbf0cbf00100036d65736800'
    'e0006600615d0000813307ae0fce3fc3e7880708fda933bce234e5a32509a7da1311ebc8188ebf912'
    'a900ff776d5241edc78b2b6c8c2a0a2c09956959b95334ff19bb5973c79be8fba52fffbdcf2ed9'
    '3b8d624624a5d03bdc29bd2adf96b616b19858228b40000000017060801096900070b0100012121'
    '01180c670000')


@pytest.mark.parametrize('ext,blob',[('7z',SEVEN),('rar',_rar()),('zip',_rar())])
def test_stream_real_archive(tmp_path,ext,blob):
    if os.name=='nt' and not seven_zip():
        pytest.skip('Optional 7-Zip reader absent')
    src = tmp_path/('My mod.'+ext)
    src.write_bytes(blob)
    assert read_package(src)==(b'mesh',None)
    with pytest.raises(ValueError,match='Oversized'):
        read_mod(src,{'geometry.bin':3})
    assert list(tmp_path.iterdir())==[src]


def test_only_bounded_safe_members(tmp_path):
    src = tmp_path/'mod.zip'
    for name, msg in [('../geometry.bin','Invalid'), ('C:/geometry.bin','Invalid'),
                      ('car/GEOMETRY.BIN','Duplicate')]:
        with ZipFile(src,'w') as z:
            z.writestr('Car/geometry.bin',b'mesh')
            z.writestr(name,b'mesh')
        with pytest.raises(ValueError,match=msg):
            read_package(src)
    with ZipFile(src,'w') as z:
        z.writestr('car/geometry.bin',b'mesh')
        z.writestr('CAR/TEXTURES.BIN',b'tex')
        z.writestr('install.exe',b'ignored')
    assert read_package(src)==(b'mesh',b'tex')
    with pytest.raises(ValueError,match='Oversized'):
        read_mod(src,{'.bin':5},budget=5)


def test_missing_geomdata_can_pick_model(tmp_path):
    def viv(names):
        start = 16+sum(9+len(name) for name in names)
        table = b''.join(struct.pack('>II',start+i,1)+name+b'\0' for i,name in enumerate(names))
        return struct.pack('>4sIII',b'BIGF',start+len(names),len(names),start)+table+bytes(len(names))

    path = tmp_path/'nested.zip'
    with ZipFile(path,'w') as z:
        z.writestr('Vehicle/Car.viv',viv([b'car.o',b'car.fsh']))
        z.writestr('vehicle/skin.viv',viv([b'skin00.fsh']))
    design, = catalog(path)
    assert design.model is not None and design.model.parts == ()


def test_legacy_comparison_rar(tmp_path):
    if os.name == 'nt' and not seven_zip():
        pytest.skip('Optional 7-Zip reader absent')
    from ug1_geometry import _extract_package
    src = tmp_path/'test.rar'
    src.write_bytes(_rar())
    temp = tmp_path/'compare'
    temp.mkdir()
    assert _extract_package(src, temp)==temp
    assert (temp/'GEOMETRY.BIN').read_bytes()==b'mesh'
