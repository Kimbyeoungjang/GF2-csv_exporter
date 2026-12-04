"""Record local Windows build inputs and runtime bytes; not a signature or license approval."""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import platform
import re
import runpy
import stat
import ssl
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RECORD = 'BUILD_INFO.json'
EXES = ('GFL2-Packet-CSV-Exporter.exe', 'windows-packet-capture.exe')
MIN_PYTHON = (3, 14, 10)
MIN_OPENSSL = (3, 5, 9)
native_tls = runpy.run_path(str(Path(__file__).with_name('native_tls_audit.py')))
native_inventory = runpy.run_path(str(Path(__file__).with_name('native_inventory.py')))
dependency_lock = runpy.run_path(str(Path(__file__).with_name('dependency_lock.py')))
qt_profile = runpy.run_path(str(Path(__file__).with_name('qt_runtime_profile.py')))
REQUIRED = {'pydivert', 'psutil', 'pyside6-essentials', 'shiboken6', 'pyinstaller'}


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def plain(path):
    s = path.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Link or reparse point in build inventory')
    return s


def walk(path):
    s = plain(path)
    if stat.S_ISREG(s.st_mode):
        yield path
    elif stat.S_ISDIR(s.st_mode):
        for child in sorted(path.iterdir()):
            yield from walk(child)
    else:
        raise ValueError('Non-regular build input')


def file_inventory(paths, root):
    result = {}
    for p in sorted(paths):
        if not stat.S_ISREG(plain(p).st_mode):
            raise ValueError('Expected regular build file')
        name = p.relative_to(root).as_posix()
        if name in result:
            raise ValueError('Duplicate build file')
        result[name] = {'size': p.stat().st_size, 'sha256': sha(p)}
    if len({n.casefold() for n in result}) != len(result):
        raise ValueError('Case-insensitive duplicate build file')
    return result


def source_identity(root=ROOT):
    root = Path(root)
    package = root / 'src/gfl2_packet_csv'
    paths = [root / n for n in ('pyproject.toml', 'build_exe.bat', 'start_packet_csv_exporter.bat', dependency_lock['LOCK'])]
    paths += [p for p in (root / 'packaging').iterdir() if p.suffix in {'.py', '.spec'}]
    paths += [p for p in walk(package) if p.suffix in {'.py', '.csv', '.json', '.zip'} and '__pycache__' not in p.parts]
    data = file_inventory(paths, root)
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def release_version(root=ROOT):
    return runpy.run_path(str(Path(root) / 'packaging/release_identity.py'))['release_version'](root)


def installed_inventory(paths):
    # Restrict discovery to installed distributions in the build environment.
    # Editable installs can expose both src/*.egg-info and site-packages/*.dist-info
    # via sys.path. The source metadata is not a second installed distribution.
    search_paths = sorted({os.path.normcase(str(Path(p).resolve())) for p in paths})
    packages = {}
    for d in metadata.distributions(path=search_paths):
        name = d.metadata.get('Name')
        if not name or not d.version:
            raise ValueError('Distribution metadata missing name/version')
        key = re.sub(r'[-_.]+', '-', name).lower()
        if key in packages:
            raise ValueError('Duplicate installed distribution: ' + key)
        packages[key] = {
            'version': d.version,
            'license_expression': d.metadata.get('License-Expression') or '',
            'license_classifiers': sorted(c for c in (d.metadata.get_all('Classifier') or []) if c.startswith('License ::')),
            'declared_license_files': len(d.metadata.get_all('License-File') or []),
        }
    return packages


def validate_security_versions(python, openssl):
    def parse(value):
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value):
            raise ValueError('Invalid runtime version record')
        return tuple(map(int, value.split('.')))
    py, tls = parse(python), parse(openssl)
    if py[:2] != (3, 14) or py < MIN_PYTHON:
        raise ValueError('Release builds require CPython 3.14.10 or newer 3.14.x')
    if tls[:2] != (3, 5) or tls < MIN_OPENSSL:
        raise ValueError('Release builds require OpenSSL 3.5.9 or newer 3.5.x LTS')


def openssl_runtime_version(text, info, number):
    # OpenSSL 3 encodes versions as 0xMNN00PP0. CPython returns
    # (major, minor, fix, patch, status), not three semantic components.
    match = re.fullmatch(r'OpenSSL ([0-9]+)\.([0-9]+)\.([0-9]+) +[0-9]{1,2} [A-Za-z]{3} [0-9]{4}', text) if isinstance(text, str) else None
    if not match:
        raise ValueError('Stable OpenSSL release required')
    major, minor, patch = map(int, match.groups())
    if (major != 3 or minor > 255 or patch > 255
            or not isinstance(info, tuple) or len(info) != 5
            or any(type(v) is not int for v in info)
            or info != (major, minor, 0, patch, 0)
            or type(number) is not int
            or number != ((major << 28) | (minor << 20) | (patch << 4))):
        raise ValueError('Inconsistent OpenSSL runtime version information')
    return f'{major}.{minor}.{patch}'


def preflight():
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or platform.machine().lower() not in {'amd64', 'x86_64'}:
        raise ValueError('Windows x64 Python required')
    if sys.implementation.name != 'cpython' or sys.version_info.releaselevel != 'final' or sysconfig.get_config_var('Py_GIL_DISABLED'):
        raise ValueError('Standard stable CPython required (not free-threaded)')
    py = platform.python_version()
    tls = openssl_runtime_version(ssl.OPENSSL_VERSION, ssl.OPENSSL_VERSION_INFO, ssl.OPENSSL_VERSION_NUMBER)
    validate_security_versions(py, tls)
    return py, tls


def environment():
    py, tls = preflight()
    if sys.prefix == sys.base_prefix:
        raise ValueError('Isolated build virtual environment required')
    paths = sysconfig.get_paths()
    packages = installed_inventory([paths['purelib'], paths['platlib']])
    if not REQUIRED <= packages.keys():
        raise ValueError('Required build dependencies missing')
    expected = dependency_lock['load'](ROOT)
    evidence = dependency_lock['report'](Path(sys.prefix) / 'dependency-install.json', expected)
    dependency_lock['validate'](packages, evidence, expected, release_version(ROOT))
    return {'wheel_lock': evidence, 'platform': 'win32', 'architecture': 'x64', 'python': py, 'openssl': tls, 'openssl_files': native_tls['python_tls_inputs'](sys.base_prefix, tls), 'installed_distributions': packages}


def snapshot(root=ROOT):
    return {'schema': 1, 'version': release_version(root), 'source_sha256': source_identity(root), 'environment': environment()}


def runtime_inventory(dist):
    dist = Path(dist)
    if not stat.S_ISDIR(plain(dist).st_mode) or not stat.S_ISDIR(plain(dist / '_internal').st_mode):
        raise ValueError('Missing runtime directory')
    entries = file_inventory([*(dist / n for n in EXES), *walk(dist / '_internal')], dist)
    if any(entries[n]['size'] == 0 for n in EXES) or not any(n.startswith('_internal/') for n in entries):
        raise ValueError('Incomplete runtime')
    qt_profile['verify_runtime'](entries)
    return entries


def write_json(path, value):
    path = Path(path)
    # Never follow or reuse a predictable pre-existing temporary file.
    try:
        info = plain(path)
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Build record destination must be a regular single-link file')
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         prefix='.build-record-', suffix='.tmp',
                                         dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def finish(before, dist, root=ROOT):
    old = json.loads(Path(before).read_text(encoding='utf-8'))
    current = snapshot(root)
    if old != current:
        raise ValueError('Build inputs or environment changed during build')
    current['runtime'] = runtime_inventory(dist)
    current['native_tls'] = native_tls['audit'](dist, current['environment'])
    current['native_inventory'] = native_inventory['audit'](dist)
    write_json(Path(dist) / RECORD, current)
    return current


def verify(dist, root=ROOT):
    path = Path(dist) / RECORD
    if not stat.S_ISREG(plain(path).st_mode):
        raise ValueError('Build record is not a regular file')
    record = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(record, dict) or record.get('schema') != 1 or record.get('version') != release_version(root) or record.get('source_sha256') != source_identity(root):
        raise ValueError('Build record does not match current source; rebuild')
    env = record.get('environment', {})
    if not isinstance(env, dict):
        raise ValueError('Build environment inventory incomplete')
    packages = env.get('installed_distributions', {})
    if (env.get('platform') != 'win32' or env.get('architecture') != 'x64'
            or not isinstance(packages, dict) or not REQUIRED <= packages.keys()
            or any(not isinstance(v, dict) or not isinstance(v.get('version'), str) or not v['version'] for v in packages.values())):
        raise ValueError('Build environment inventory incomplete')
    validate_security_versions(env.get('python'), env.get('openssl'))
    expected = dependency_lock['load'](root)
    dependency_lock['validate'](packages, env.get('wheel_lock'), expected, release_version(root))
    dependency_lock['require_stable_qt'](release_version(root), expected)
    if record.get('runtime') != runtime_inventory(dist):
        raise ValueError('Build runtime differs from recorded files; rebuild')
    if record.get('native_tls') != native_tls['audit'](dist, env):
        raise ValueError('Native TLS audit differs from build record; rebuild')
    if record.get('native_inventory') != native_inventory['audit'](dist):
        raise ValueError('Native inventory differs from build record; rebuild')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('preflight', 'begin', 'finish', 'verify'))
    parser.add_argument('before', type=Path, nargs='?')
    parser.add_argument('dist', type=Path, nargs='?')
    args = parser.parse_args()
    try:
        if args.action == 'preflight':
            py, tls = preflight()
            print(f'CPython {py}; OpenSSL {tls}')
            raise SystemExit(0)
        if args.action == 'verify':
            if args.before is None or args.dist is not None:
                parser.error('verify requires one runtime directory')
            verify(args.before)
            print('Build inventory: verify OK')
            raise SystemExit(0)
        if args.before is None:
            parser.error('begin/finish require before')
        if args.action == 'begin':
            write_json(args.before, snapshot())
        else:
            if args.dist is None:
                parser.error('finish requires dist')
            finish(args.before, args.dist)
        print('Build inventory:', args.action, 'OK')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Build inventory failed: {exc}\n')
