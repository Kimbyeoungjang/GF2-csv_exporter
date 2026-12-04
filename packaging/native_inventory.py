"""Non-executing inventory of frozen Windows PE files and CArchive binaries.
Not an Authenticode check, vulnerability scanner or proof of binary provenance.
"""
import hashlib
from pathlib import Path, PurePosixPath
import runpy
import struct
import zlib

TLS = runpy.run_path(str(Path(__file__).with_name('native_tls_audit.py')))
COOKIE, TOC, MAGIC = (TLS[k] for k in ('COOKIE', 'TOC', 'MAGIC'))
EXES = ('GFL2-Packet-CSV-Exporter.exe', 'windows-packet-capture.exe')
MAX_FILE = 128 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024
MAX_ENTRIES = 20000
SUFFIXES = {'.dll', '.pyd', '.sys', '.exe', '.ocx', '.drv', '.cpl', '.scr'}
MACHINES = {0x14c: 'x86', 0x8664: 'x64', 0xaa64: 'arm64', 0x1c4: 'arm32'}


def native_name(name):
    return PurePosixPath(name.replace('\\', '/')).suffix.lower() in SUFFIXES


def describe(raw):
    if len(raw) < 64 or raw[:2] != b'MZ':
        raise ValueError('Invalid native PE header')
    offset = struct.unpack_from('<I', raw, 60)[0]
    if offset < 64 or offset + 6 > len(raw) or raw[offset:offset+4] != b'PE\0\0':
        raise ValueError('Invalid native PE signature')
    machine = struct.unpack_from('<H', raw, offset+4)[0]
    if machine not in MACHINES:
        raise ValueError('Unsupported native PE machine')
    return {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'machine': MACHINES[machine]}


def member_name(raw):
    try:
        name = raw.rstrip(b'\0').decode('utf-8').replace('\\', '/')
    except UnicodeError as exc:
        raise ValueError('Invalid CArchive member encoding') from exc
    if (not name or ':' in name or any(ord(c) < 32 for c in name)
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise ValueError('Invalid CArchive native member path')
    return name


def embedded(raw):
    i = raw.rfind(MAGIC)
    if i < 0 or i + COOKIE.size > len(raw):
        raise ValueError('Native inventory CArchive cookie missing')
    _, length, offset, tocsize, pyver, _ = COOKIE.unpack_from(raw, i)
    start = i + COOKIE.size - length
    end = start + offset + tocsize
    if start < 0 or tocsize <= 0 or end != i or pyver != 314:
        raise ValueError('Invalid native inventory CArchive')
    p, count, total = start + offset, 0, 0
    seen, result = set(), {}
    while p < end:
        count += 1
        if count > MAX_ENTRIES or p + TOC.size > end:
            raise ValueError('Native inventory CArchive TOC limit')
        size, pos, packed, unpacked, compressed, kind = TOC.unpack_from(raw, p)
        if size <= TOC.size or p + size > end or pos + packed > offset or compressed not in (0, 1):
            raise ValueError('Invalid native inventory CArchive entry')
        name_raw = raw[p+TOC.size:p+size]
        p += size
        # Native extensions may be marked as data (e.g. a bundled driver).
        name_hint = name_raw.rstrip(b'\0').decode('utf-8', errors='replace')
        if kind != b'b' and not native_name(name_hint):
            continue
        name = member_name(name_raw)
        key = name.casefold()
        if key in seen:
            raise ValueError('Duplicate native CArchive member')
        seen.add(key)
        total += unpacked
        if packed > MAX_FILE or unpacked > MAX_FILE or total > MAX_TOTAL:
            raise ValueError('Native inventory decompression budget exceeded')
        data = raw[start+pos:start+pos+packed]
        if compressed:
            try:
                decoder = zlib.decompressobj()
                data = decoder.decompress(data, unpacked+1)
                if not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:
                    raise ValueError('Invalid compressed native member')
            except zlib.error as exc:
                raise ValueError('Invalid compressed native member') from exc
        if len(data) != unpacked:
            raise ValueError('Native member size mismatch')
        if native_name(name) or data.startswith(b'MZ'):
            result[name] = describe(data)
    return result


def audit(dist):
    dist = Path(dist)
    result = {}
    for name in EXES:
        raw = TLS['bounded_read'](dist / name, MAX_FILE)
        main = describe(raw)
        if main['machine'] != 'x64':
            raise ValueError('Expected x64 frozen executable')
        result[name] = main
        for member, info in embedded(raw).items():
            result[name + '::' + member] = info
    for path in sorted((dist / '_internal').rglob('*')):
        if not path.is_file():
            continue
        with path.open('rb') as f:
            magic = f.read(2)
        if native_name(path.name) or magic == b'MZ':
            result[path.relative_to(dist).as_posix()] = describe(TLS['bounded_read'](path, MAX_FILE))
    if len(result) > MAX_ENTRIES or len({n.casefold() for n in result}) != len(result):
        raise ValueError('Native inventory limit or duplicate path')
    return dict(sorted(result.items()))
