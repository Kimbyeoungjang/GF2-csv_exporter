"""Local, human-completed redistribution review bound to a specific build.
A completed record is an attestation, not independent legal or security proof.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy

SECTIONS = ('python-openssl', 'qt-pyside-shiboken', 'pyinstaller',
            'pydivert-windivert', 'psutil', 'other-bundled-components')

# Evidence is a human attestation for the exact BUILD_INFO, not an automated
# Windows test runner. Final published-archive verification remains separate.
WINDOWS_CHECKS = ('gui-helper-uac', 'capture-complete-and-partial',
                  'csv-import-compatibility', 'diagnostics-privacy',
                  'reference-online-offline', 'update-success-and-rollback',
                  'ipc-output-access')


def record_digest(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


def notice_inventory(entries):
    result = {}
    for name, path in sorted(entries.items()):
        raw = path.read_bytes()
        if not raw.strip() or b'\x00' in raw:
            raise ValueError('Empty or binary notice: ' + name)
        result[name] = {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    if not result or len({n.casefold() for n in result}) != len(result):
        raise ValueError('Missing or duplicate notice files')
    return result


def draft(record, notices):
    return {'schema': 2, 'version': record['version'],
            'build_sha256': record_digest(record), 'notices': notices,
            'native_security': {'status': 'pending', 'inventory_sha256': record_digest(record['native_inventory']),
                                'provenance_and_advisory_evidence': ''},
            'windows_validation': {key: {'status': 'pending', 'evidence': ''} for key in WINDOWS_CHECKS},
            'sections': {key: {'status': 'pending', 'notice_files': [],
                               'obligations_and_evidence': ''} for key in SECTIONS}}


def unique_keys(pairs):
    result = {}
    for key, val in pairs:
        if key in result:
            raise ValueError('Duplicate key in release review')
        result[key] = val
    return result


def missing(path, record, notices):
    """Return every unresolved review item; malformed bindings fail closed."""
    if path is None:
        if '-RC' in record['version']:
            return []
        raise ValueError('Stable release requires completed redistribution review (--review)')
    review = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
    expected = draft(record, notices)
    if not isinstance(review, dict) or set(review) != set(expected) or any(
            review[key] != expected[key] for key in expected if key not in {'sections', 'native_security', 'windows_validation'}):
        raise ValueError('Release review does not match build or notices')
    issues = []
    sections = review['sections']
    if not isinstance(sections, dict) or set(sections) != set(SECTIONS):
        raise ValueError('Incomplete redistribution review sections')
    for key, section in sections.items():
        if not isinstance(section, dict) or set(section) != {'status', 'notice_files', 'obligations_and_evidence'}:
            raise ValueError('Invalid redistribution review section: ' + key)
        refs = section['notice_files']
        note = section['obligations_and_evidence']
        if (section['status'] != 'reviewed' or not isinstance(refs, list) or not refs
                or any(not isinstance(n, str) or n not in notices for n in refs)
                or len(set(refs)) != len(refs) or not isinstance(note, str) or not note.strip()):
            issues.append('Incomplete redistribution review: ' + key)
    native = review['native_security']
    if (not isinstance(native, dict) or set(native) != set(expected['native_security'])
            or native['inventory_sha256'] != expected['native_security']['inventory_sha256']):
        raise ValueError('Invalid native security review binding')
    if (native['status'] != 'reviewed'
            or not isinstance(native['provenance_and_advisory_evidence'], str)
            or not native['provenance_and_advisory_evidence'].strip()):
        issues.append('Incomplete native security review')
    checks = review['windows_validation']
    if not isinstance(checks, dict) or set(checks) != set(WINDOWS_CHECKS):
        raise ValueError('Incomplete Windows validation checks')
    for key, check in checks.items():
        if (not isinstance(check, dict) or set(check) != {'status', 'evidence'}
                or check['status'] != 'passed' or not isinstance(check['evidence'], str)
                or not check['evidence'].strip()):
            issues.append('Incomplete Windows validation: ' + key)
    return issues


def verify(path, record, notices):
    issues = missing(path, record, notices)
    if issues:
        raise ValueError(issues[0])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--notices', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        folder = Path(__file__).resolve().parent
        inventory = runpy.run_path(str(folder / 'build_inventory.py'))
        packager = runpy.run_path(str(folder / 'package_release.py'))
        record = inventory['verify'](args.dist)
        entries = packager['notice_entries'](args.notices)
        review = draft(record, notice_inventory(entries))
        with args.output.open('x', encoding='utf-8') as f:
            json.dump(review, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write('\n')
        print('Pending review draft only: complete manually after reviewing obligations and evidence.')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Review draft failed: {exc}\n')
