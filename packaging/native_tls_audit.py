"""Bounded, non-executing audit of the two frozen CPython TLS runtimes.

Matches native TLS bytes to the local CPython build inputs; not a signature,
malware scan, general PE dependency audit or vulnerability database.
"""
import hashlib
import re
import struct
import zlib
from pathlib import Path, PurePosixPath

TLS = frozenset(('libcrypto-3.dll', 'libssl-3.dll'))
MAX_EXE = 128 * 1024 * 1024
MAX_DLL = 32 * 1024 * 1024
COOKIE = struct.Struct('!8sIIII64s')
TOC = struct.Struct('!IIIIBc')
MAGIC = b'MEI\x0c\x0b\x0a\x0b\x0e'


def leaf(name):
    return PurePosixPath(name.replace('\\', '/')).name.casefold()


def tls_name(name):
    n = leaf(name)
    return n.endswith('.dll') and n.startswith(('libcrypto', 'libssl', 'ssleay', 'libeay'))


def blocked_qt_tls(name):
    n = leaf(name)
    return n == 'qopensslbackend.dll' or (tls_name(n) and n not in TLS)


def digest(raw):
    return {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def bounded_read(path, maximum):
    with Path(path).open('rb') as f:
        raw = f.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError('Native TLS audit size limit exceeded')
    return raw


def validate_pe(raw):
    if len(raw) < 64 or raw[:2] != b'MZ':
        raise ValueError('Expected Windows PE TLS binary')
    offset = struct.unpack_from('<I', raw, 60)[0]
    if offset < 64 or offset + 6 > len(raw) or raw[offset:offset+4] != b'PE\0\0' or raw[offset+4:offset+6] != b'd\x86':
        raise ValueError('Expected x64 PE TLS binary')


def crypto_version(raw):
    validate_pe(raw)
    found = set(re.findall(rb'OpenSSL ([0-9]+\.[0-9]+\.[0-9]+) +[0-9]{1,2} [A-Za-z]{3} [0-9]{4}\x00', raw))
    if len(found) != 1:
        raise ValueError('Unknown or ambiguous OpenSSL DLL version')
    return found.pop().decode('ascii')


def python_tls_inputs(base, version):
    """Find the canonical Windows CPython DLLs, never search PATH."""
    result = {}
    base = Path(base)
    for name in sorted(TLS):
        candidates = [p for p in (base / 'DLLs' / name, base / name) if p.is_file()]
        if not candidates:
            raise ValueError('CPython TLS input missing: ' + name)
        blobs = [bounded_read(p, MAX_DLL) for p in candidates]
        if any(b != blobs[0] for b in blobs[1:]):
            raise ValueError('Ambiguous CPython TLS inputs: ' + name)
        raw = blobs[0]
        validate_pe(raw)
        if name.startswith('libcrypto') and crypto_version(raw) != version:
            raise ValueError('CPython TLS input version mismatch')
        result[name] = digest(raw)
    return result


def carchive_tls(path):
    """Inspect a PyInstaller CArchive without loading or executing its contents.

    Only decompress the two TLS DLL members, with strict bounds. Reject an
    unknown archive layout rather than silently treating it as TLS-free.
    """
    raw = bounded_read(path, MAX_EXE)
    validate_pe(raw)
    i = raw.rfind(MAGIC)
    if i < 0 or i + COOKIE.size > len(raw):
        raise ValueError('PyInstaller archive cookie missing')
    _, length, offset, tocsize, pyver, _ = COOKIE.unpack_from(raw, i)
    start = i + COOKIE.size - length
    end = start + offset + tocsize
    if start < 0 or offset < 0 or tocsize <= 0 or end != i or pyver != 314:
        raise ValueError('Invalid or unsupported PyInstaller archive')
    p = start + offset
    seen = set()
    result = {}
    while p < end:
        if p + TOC.size > end:
            raise ValueError('Truncated PyInstaller TOC')
        size, pos, packed, unpacked, compressed, kind = TOC.unpack_from(raw, p)
        if size <= TOC.size or p + size > end or pos + packed > offset or compressed not in (0, 1):
            raise ValueError('Invalid PyInstaller TOC entry')
        name = raw[p+TOC.size:p+size].rstrip(b'\0').decode('utf-8')
        p += size
        if '\0' in name or not name:
            raise ValueError('Invalid PyInstaller member name')
        key = name.replace('\\', '/').casefold()
        # PyInstaller may repeat runtime option names; binary entries may not.
        if kind == b'b' and key in seen:
            raise ValueError('Duplicate PyInstaller binary member')
        if kind == b'b':
            seen.add(key)
        if blocked_qt_tls(name):
            raise ValueError('Unexpected frozen TLS component: ' + leaf(name))
        if not tls_name(name):
            continue
        n = leaf(name)
        if n in result or kind != b'b' or not (0 < unpacked <= MAX_DLL and 0 < packed <= MAX_DLL):
            raise ValueError('Invalid frozen TLS member: ' + n)
        data = raw[start+pos:start+pos+packed]
        if compressed:
            try:
                decoder = zlib.decompressobj()
                data = decoder.decompress(data, unpacked+1)
                if not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:
                    raise ValueError('Invalid compressed TLS member')
            except zlib.error as exc:
                raise ValueError('Invalid compressed TLS member') from exc
        if len(data) != unpacked:
            raise ValueError('Frozen TLS member size mismatch')
        validate_pe(data)
        result[n] = data
    return result


def audit(dist, env):
    dist = Path(dist)
    expected = env.get('openssl_files')
    if not isinstance(expected, dict) or set(expected) != TLS:
        raise ValueError('Missing CPython TLS input hashes; rebuild')
    internal = dist / '_internal'
    external = {}
    for p in internal.rglob('*'):
        if not p.is_file():
            continue
        if blocked_qt_tls(p.name):
            raise ValueError('Unexpected frozen TLS component: ' + p.name)
        if tls_name(p.name):
            n = leaf(p.name)
            if n in external or p.parent != internal:
                raise ValueError('Unexpected duplicate or nested TLS DLL: ' + n)
            external[n] = bounded_read(p, MAX_DLL)
    gui_embedded = carchive_tls(dist / 'GFL2-Packet-CSV-Exporter.exe')
    if gui_embedded:
        raise ValueError('Unexpected embedded GUI TLS DLL')
    helper = carchive_tls(dist / 'windows-packet-capture.exe')
    for label, binaries in (('GUI', external), ('Helper', helper)):
        if set(binaries) != TLS:
            raise ValueError(label + ' TLS DLL inventory incomplete')
        for n, raw in binaries.items():
            validate_pe(raw)
            if digest(raw) != expected[n]:
                raise ValueError(label + ' TLS DLL differs from CPython input: ' + n)
        if crypto_version(binaries['libcrypto-3.dll']) != env.get('openssl'):
            raise ValueError(label + ' OpenSSL version mismatch')
    return {'openssl': env['openssl'], 'gui': expected, 'helper': expected, 'qt_openssl_backend': False}
