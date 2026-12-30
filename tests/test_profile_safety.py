"""No user saves or executables are distributed with these tests."""
from hashlib import sha256
import struct
from zipfile import ZipFile
import pytest

import edition_slus as ee
import hp2_profiles as hp
from tests.fixture_paths import fixture_path
from direct_iso import SLUS
from tests.test_edition_runtime import _cars
from m5_edition import _tables, _chunks, add_editions


def synthetic_settings():
    data = bytearray(hp.SIZE)
    struct.pack_into("<I", data, 0, hp.SIZE)
    struct.pack_into("<I", data, hp.PLAYER, 0xfffffff0)
    struct.pack_into("<I", data, hp.SIZE-4, hp.SIZE-16)
    return data


def test_settings_read_only_checks_and_backup(tmp_path):
    data = synthetic_settings()
    path = tmp_path/"settings.db"
    path.write_bytes(data)
    assert hp.verify_settings(hp.read_settings(path)[1]) == sha256(data).hexdigest()
    with ZipFile(tmp_path/"save.zip", "w") as z:
        z.writestr(hp.folder("")+"/settings.db", data)
    assert hp.read_settings(tmp_path/"save.zip") == ("BASLUS-20362HP2", data)
    psu = bytearray(2048)
    struct.pack_into("<I", psu, 4, 3)
    psu[64:79] = b"BASLUS-20362HP2"
    psu[1600:1611] = b"settings.db"
    struct.pack_into("<I", psu, 1540, len(data))
    (tmp_path/"save.psu").write_bytes(psu+data)
    assert hp.read_settings(tmp_path/"save.psu") == ("BASLUS-20362HP2", data)
    copy = tmp_path/"test.db"
    assert hp.verified_copy(path, copy) == sha256(data).hexdigest()
    with pytest.raises(FileExistsError):
        hp.verified_copy(path, path)
    with pytest.raises(FileExistsError):
        hp.verified_copy(path, copy)
    assert path.read_bytes() == data == copy.read_bytes()
    with pytest.raises(ValueError, match="Expected"):
        hp.verify_settings(data[:-1])
    data[hp.PLAYER+hp.STRIDE] ^= 1
    with pytest.raises(ValueError, match="sum"):
        hp.verify_settings(data)


def test_slot_namespaces_keep_tunes_but_separate_layouts():
    _, rows, _ = _tables(_chunks(add_editions(_cars(), ee.TrialOptions())))
    code = hp.roster_code(rows, (19, 20))
    assert hp.CODE.fullmatch(code)
    assert hp.folder(code) != hp.folder("")
    assert hp.roster_code(rows[:64], ()) == ""
    assert hp.roster_code(rows[:65], (19,)) != code
    assert hp.roster_code(rows[:64]+rows[64:][::-1], (20, 19)) != code
    edit = bytearray(rows[-1])
    rows[-1] = edit
    struct.pack_into("<f", edit, 0x2c0, 1.32)
    assert hp.roster_code(rows, (19, 20)) == code
    edit[0x544] += 1
    assert hp.roster_code(rows, (19, 20)) != code
    assert hp.PLAYER + 2*hp.STRIDE <= hp.SIZE-4
    assert ee.MENU_STRIDE*(64+ee.MAX_ADDITIONS) <= hp.MENU_END


def test_isolated_card_identifier_on_private_executable():
    path = fixture_path(SLUS)
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != ee.CLEAN_SLUS_SHA256:
        pytest.skip("requires external clean US executable")
    exe = path.read_bytes()
    assert hp.read_code(exe) == ""
    for plan in (ee.TrialOptions((19,20), 0, save_code="H2MABCDEFG"),
                 ee.RosterPlan((63,)*10, save_code="H2MABCDEF2")):
        out = ee.patch_executable(exe, plan)
        assert hp.read_code(out) == plan.save_code
        assert ee.unstage_executable(out) == (exe, plan)
        assert exe[0x245700-ee.BIAS:0x2457c0-ee.BIAS] == out[0x245700-ee.BIAS:0x2457c0-ee.BIAS]
        assert exe[0x1878b0-ee.BIAS:0x1878e0-ee.BIAS] == out[0x1878b0-ee.BIAS:0x1878e0-ee.BIAS]
        broken = bytearray(out)
        broken[hp.CODE_AT] = 0
        assert ee.trial_signature(bytes(broken)) is None
