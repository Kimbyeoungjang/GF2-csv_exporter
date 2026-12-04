import json
from pathlib import Path
import runpy
import struct
import zlib
import pytest
from test_native_tls import pe, make_runtime
from test_build_inventory import built
from test_release_review import reviewed

m = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'packaging/native_inventory.py'))


def archive(entries):
    data, toc = bytearray(), bytearray()
    for name, raw, kind in entries:
        packed = zlib.compress(raw)
        n = name.encode() + b'\0'
        toc += m['TOC'].pack(18+len(n), len(data), len(packed), len(raw), 1, kind) + n
        data += packed
    return pe() + data + toc + m['COOKIE'].pack(m['MAGIC'], len(data)+len(toc)+88, len(data), len(toc), 314, b'python314.dll')


def machine(code):
    raw = bytearray(pe())
    struct.pack_into('<H', raw, 68, code)
    return bytes(raw)


def test_inventory_external_and_embedded(tmp_path):
    make_runtime(tmp_path)
    (tmp_path/'_internal/Qt6Core.dll').write_bytes(pe(b'qt'))
    (tmp_path/'_internal/renamed.data').write_bytes(pe(b'other'))
    helper = 'windows-packet-capture.exe'
    (tmp_path/helper).write_bytes(archive([('pydivert/WinDivert64.sys', pe(), b'x'), ('pydivert/WinDivert32.sys', machine(0x14c), b'x'), ('module.pyd', pe(), b'b'), ('other.dat', pe(), b'b'), ('not-native.txt', b'text', b'x')]))
    out = m['audit'](tmp_path)
    assert out[helper+'::pydivert/WinDivert32.sys']['machine'] == 'x86'
    assert out[helper+'::pydivert/WinDivert64.sys']['machine'] == 'x64'
    assert helper+'::module.pyd' in out and helper+'::other.dat' in out
    assert '_internal/Qt6Core.dll' in out and '_internal/renamed.data' in out
    assert not any('not-native' in n for n in out)
    assert out == m['audit'](tmp_path)


@pytest.mark.parametrize('raw',[b'bad',b'MZ'+b'\0'*70,machine(0xffff)])
def test_invalid_pe(raw):
    with pytest.raises(ValueError): m['describe'](raw)


@pytest.mark.parametrize('name',['../bad.dll','C:/bad.dll','/bad.dll','nested//bad.dll'])
def test_bad_member_path(name):
    with pytest.raises(ValueError,match='path'): m['embedded'](archive([(name, pe(), b'b')]))


def test_duplicate_casefold():
    with pytest.raises(ValueError,match='Duplicate'): m['embedded'](archive([('a.dll',pe(),b'b'),('A.DLL',pe(),b'x')]))


def test_invalid_native_data():
    with pytest.raises(ValueError,match='header'): m['embedded'](archive([('driver.sys',b'fake',b'x')]))


def test_corrupt_compressed_data():
    raw = bytearray(archive([('driver.sys',pe(),b'x')]))
    raw[74] ^= 255
    with pytest.raises(ValueError,match='compressed|size mismatch'): m['embedded'](raw)


def test_decompression_budget(monkeypatch):
    monkeypatch.setitem(m['embedded'].__globals__,'MAX_TOTAL',100)
    with pytest.raises(ValueError,match='budget'): m['embedded'](archive([('a.dll',pe(),b'b'),('b.dll',pe(),b'b')]))


def test_native_record_reverified(built):
    t, _, before, dist = built
    record = t.finish(before,dist)
    assert record['native_inventory'] == m['audit'](dist)
    record['native_inventory'].pop('_internal/runtime.dll')
    t.write_json(dist/t.RECORD,record)
    with pytest.raises(ValueError,match='Native inventory differs'): t.verify(dist)


@pytest.mark.parametrize('change',['pending','no_evidence','hash','missing'])
def test_native_security_gate(reviewed,change):
    record,notices,review,path,_ = reviewed
    section = review['native_security']
    if change=='pending': section['status']='pending'
    elif change=='no_evidence': section['provenance_and_advisory_evidence']=' '
    elif change=='hash': section['inventory_sha256']='0'*64
    else: review.pop('native_security')
    path.write_text(json.dumps(review))
    tool = runpy.run_path(str(Path(__file__).resolve().parents[1]/'packaging/release_review.py'))
    with pytest.raises(ValueError): tool['verify'](path,record,notices)
