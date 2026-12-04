"""Validate the reviewed Windows wheel lock and pip installation evidence."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

LOCK = 'packaging/windows-build-lock.txt'
APP = 'gfl2-packet-csv-exporter'


def canonical(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def load(root):
    result = {}
    for line in (Path(root) / LOCK).read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        match = re.fullmatch(r'([a-z0-9-]+)==([0-9]+(?:\.[0-9]+)+) --hash=sha256:([0-9a-f]{64})', line)
        if not match or match[1] in result:
            raise ValueError('Invalid or duplicate wheel lock entry')
        result[match[1]] = {'version': match[2], 'sha256': match[3]}
    if not result or APP in result:
        raise ValueError('Invalid wheel lock')
    return result


def report(path, expected):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('version') != '1' or not isinstance(data.get('install'), list):
        raise ValueError('Invalid pip installation report')
    found = {}
    for entry in data['install']:
        meta = entry.get('metadata', {})
        name = canonical(meta.get('name', ''))
        info = entry.get('download_info', {})
        url = urlsplit(info.get('url', ''))
        if (name in found or url.scheme != 'https' or url.netloc != 'files.pythonhosted.org'
                or not url.path.endswith('.whl') or entry.get('is_yanked') or entry.get('is_direct')):
            raise ValueError('Unexpected wheel source or duplicate in pip report')
        found[name] = {'version': meta.get('version'), 'sha256': info.get('archive_info', {}).get('hashes', {}).get('sha256')}
    if found != expected:
        raise ValueError('Installed wheel report does not match reviewed lock')
    return found


def validate(packages, evidence, expected, version):
    if evidence != expected:
        raise ValueError('Wheel lock evidence mismatch')
    versions = {name: entry.get('version') for name, entry in packages.items()}
    target = {name: entry['version'] for name, entry in expected.items()}
    target[APP] = version.lower().replace('-rc', 'rc')
    if versions != target:
        raise ValueError('Installed dependency versions differ from reviewed lock')


def require_stable_qt(version, expected):
    # RCs can be privately packaged for validation, but this known affected
    # Qt version is not permitted in a stable release.
    if '-RC' in version:
        return
    qt = [expected.get(n, {}).get('version', '') for n in ('pyside6-essentials', 'shiboken6')]
    if (not all(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', v) for v in qt)
            or qt[0] != qt[1] or tuple(map(int, qt[0].split('.'))) < (6, 12, 1)):
        raise ValueError('Stable release blocked: reviewed matching Qt security update required')
