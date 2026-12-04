import runpy
import struct
import zlib
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT / 'packaging/native_tls_audit.py'))


def pe(payload=b''):
    raw = bytearray(72)
    raw[:2] = b'MZ'
    struct.pack_into('<I', raw, 60, 64)
    raw[64:70] = b'PE\0\0d\x86'
    return bytes(raw) + payload


def archive(members):
    data, toc = bytearray(), bytearray()
    for name, raw in members:
        packed = zlib.compress(raw)
        n = name.encode() + b'\0'
        toc += m['TOC'].pack(18+len(n), len(data), len(packed), len(raw), 1, b'b') + n
        data += packed
    return pe() + data + toc + m['COOKIE'].pack(m['MAGIC'], len(data)+len(toc)+88, len(data), len(toc), 314, b'python314.dll')


def make_runtime(dist):
    internal = dist / '_internal'
    internal.mkdir(parents=True, exist_ok=True)
    dlls = {'libcrypto-3.dll': pe(b'OpenSSL 3.5.9 29 Sep 2026\0'), 'libssl-3.dll': pe(b'synthetic ssl')}
    for name, raw in dlls.items():
        (internal / name).write_bytes(raw)
    (dist / 'GFL2-Packet-CSV-Exporter.exe').write_bytes(archive([('synthetic.dll', pe())]))
    (dist / 'windows-packet-capture.exe').write_bytes(archive(dlls.items()))
    return {'openssl': '3.5.9', 'openssl_files': {n:m['digest'](b) for n,b in dlls.items()}}


@pytest.fixture
def runtime(tmp_path):
    return tmp_path, make_runtime(tmp_path)


def test_tls_audit(runtime):
    p, env = runtime
    out = m['audit'](p, env)
    assert out['gui'] == out['helper'] == env['openssl_files']
    assert out['qt_openssl_backend'] is False


@pytest.mark.parametrize('name', ['libcrypto-3-x64.dll', 'LIBSSL-3-X64.DLL', 'qopensslbackend.dll', 'ssleay32.dll'])
def test_reject_extra_native_tls(runtime, name):
    p, env = runtime
    (p/'_internal'/name).write_bytes(pe())
    with pytest.raises(ValueError, match='Unexpected frozen TLS'):
        m['audit'](p, env)


def test_nested_duplicate(runtime):
    p, env = runtime
    q = p/'_internal'/'extra'; q.mkdir()
    (q/'libssl-3.dll').write_bytes(pe())
    with pytest.raises(ValueError, match='nested TLS'):
        m['audit'](p, env)


def test_reject_changed_ssl(runtime):
    p, env = runtime
    (p/'_internal/libssl-3.dll').write_bytes(pe(b'changed'))
    with pytest.raises(ValueError, match='differs from CPython'):
        m['audit'](p, env)


def test_reject_embedded_old_tls(runtime):
    p, env = runtime
    (p/'windows-packet-capture.exe').write_bytes(archive([('libssl-3-x64.dll',pe())]))
    with pytest.raises(ValueError, match='Unexpected frozen TLS'):
        m['audit'](p, env)


def test_reject_embedded_missing_tls(runtime):
    p, env = runtime
    (p/'windows-packet-capture.exe').write_bytes(archive([('other.dll',pe())]))
    with pytest.raises(ValueError, match='Helper TLS DLL inventory incomplete'):
        m['audit'](p, env)


def test_reject_embedded_corruption(runtime):
    p, env = runtime
    q = p/'windows-packet-capture.exe'
    raw = bytearray(q.read_bytes()); raw[74] ^= 255; q.write_bytes(raw)
    with pytest.raises(ValueError, match='compressed TLS|size mismatch'):
        m['audit'](p, env)


def test_python_tls_input_only_local(runtime):
    p, env = runtime
    base = p/'python'; (base/'DLLs').mkdir(parents=True)
    for n in m['TLS']:
        (base/'DLLs'/n).write_bytes((p/'_internal'/n).read_bytes())
    assert m['python_tls_inputs'](base,'3.5.9') == env['openssl_files']
    (base/'libssl-3.dll').write_bytes(pe(b'different'))
    with pytest.raises(ValueError, match='Ambiguous'):
        m['python_tls_inputs'](base,'3.5.9')


def test_spec_filter_retains_schannel():
    assert m['blocked_qt_tls']('PySide6/plugins/tls/qopensslbackend.dll')
    assert not m['blocked_qt_tls']('PySide6/plugins/tls/qschannelbackend.dll')
    assert not m['blocked_qt_tls']('libcrypto-3.dll')
    assert not m['blocked_qt_tls']('_ssl.pyd')
