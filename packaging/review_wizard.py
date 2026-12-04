"""Interactive evidence entry for an existing release review; never auto-approves."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import tempfile

LABELS = {
    'python-openssl': 'Python/OpenSSL: license, notices, provenance and obligations',
    'qt-pyside-shiboken': 'Qt/PySide/Shiboken: license, corresponding source/relink obligations',
    'pyinstaller': 'PyInstaller: license, bootloader and bundled components',
    'pydivert-windivert': 'PyDivert/WinDivert: license and native driver redistribution',
    'psutil': 'psutil: license and notices',
    'other-bundled-components': 'Other bundled components: remaining libraries, runtime DLLs and notices',
    'native_security': 'Native security: actual DLL/driver versions, provenance, signatures and advisories',
    'gui-helper-uac': 'GUI, helper, UAC approval/cancel/retry',
    'capture-complete-and-partial': 'Complete/partial capture and existing backup protection',
    'csv-import-compatibility': 'Actual V35/V36 CSV import',
    'diagnostics-privacy': 'Debug on/off, logs and diagnostic privacy',
    'reference-online-offline': 'Online reference update and offline fallback',
    'update-success-and-rollback': 'Update success/failure/rollback',
    'ipc-output-access': 'IPC access, locks, ACL and link handling',
}


def save(path, data):
    fd, name = tempfile.mkstemp(prefix='.review-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write('\n')
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def ask(prompt, reader):
    try:
        return reader(prompt).strip()
    except EOFError:
        return ''


def guide(path, record, notices, review, reader=input):
    """Update only explicitly attested entries, keeping the build/notice binding intact."""
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=review['unique_keys'])
    expected = review['draft'](record, notices)
    if not isinstance(data, dict) or set(data) != set(expected) or any(
        data[k] != expected[k] for k in ('schema','version','build_sha256','notices')):
        raise ValueError('Review does not match this build/notices; refresh the review first')
    if set(data['sections']) != set(expected['sections']) or set(data['windows_validation']) != set(expected['windows_validation']):
        raise ValueError('Invalid review sections')
    if data['native_security'].get('inventory_sha256') != expected['native_security']['inventory_sha256']:
        raise ValueError('Native inventory binding mismatch')
    names = sorted(notices)
    print('\n[review] Enter actual evidence only. Enter skips an item; Q defers remaining items. No blanket approval.')
    print('[review] License evidence and notices must be inspected and completed before marking reviewed.')
    items = [(k, data['sections'][k], 'reviewed', 'obligations_and_evidence', True) for k in review['SECTIONS']]
    items += [('native_security', data['native_security'], 'reviewed', 'provenance_and_advisory_evidence', False)]
    items += [(k, data['windows_validation'][k], 'passed', 'evidence', False) for k in review['WINDOWS_CHECKS']]
    for key, item, status, field, license_item in items:
        if (item.get('status') == status and isinstance(item.get(field), str) and item[field].strip()
            and (not license_item or (isinstance(item.get('notice_files'), list) and item['notice_files']
                 and all(isinstance(n, str) and n in notices for n in item['notice_files'])
                 and len(set(item['notice_files'])) == len(item['notice_files'])))):
            continue
        print(f'\n[review] {key}: {LABELS[key]}')
        choice = ask('Type YES only if actually reviewed/tested; Enter to skip, Q to defer: ', reader)
        if choice.upper() == 'Q':
            return False
        if choice != 'YES':
            continue
        note = ask('Actual evidence/obligations (not just YES or OK): ', reader)
        if not note or note.casefold() in {'yes','ok','pass','passed','reviewed','done','확인','완료','통과'}:
            print('[review] No specific evidence entered; item unchanged.')
            continue
        refs = []
        if license_item:
            for i, name in enumerate(names, 1):
                print(f'  {i}: {name}')
            raw = ask('Reviewed notice file numbers, comma-separated (Enter to skip): ', reader)
            try:
                indices = [int(n.strip()) for n in raw.split(',')]
                if not indices or len(set(indices)) != len(indices) or any(i < 1 or i > len(names) for i in indices):
                    raise ValueError
                refs = [names[i-1] for i in indices]
            except ValueError:
                print('[review] Invalid or missing notice selection; item unchanged.')
                continue
        item.update(status=status, **{field:note})
        if license_item:
            item['notice_files'] = refs
        save(path, data)
    try:
        review['verify'](path, record, notices)
    except ValueError as exc:
        print(f'[review] Pending: {exc}')
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', help='Existing release run ID')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9]{8}T[0-9]{12}Z', args.run_id):
        parser.error('Invalid run ID')
    root = Path(__file__).resolve().parent
    if root.name == 'packaging':
        root = root.parent
    def tool(name):
        return runpy.run_path(str(root / 'packaging' / (name+'.py')))
    run = root / 'internal' / 'release-work' / args.run_id
    dist = root / 'dist' / 'GFL2-Packet-CSV-Exporter'
    review = tool('release_review')
    record = tool('build_inventory')['verify'](dist, root)
    binding = json.loads((run/'build-binding.json').read_text(encoding='utf-8'))
    if binding != {'version':record['version'], 'build_sha256':review['record_digest'](record)}:
        raise ValueError('Build does not match the selected run')
    notices = review['notice_inventory'](tool('package_release')['notice_entries'](run/'third_party_notices'))
    print(f'[review] Exact build: {dist}\n[review] Evidence: {run / "license-evidence.zip"}\n[review] Notices: {run / "third_party_notices"}')
    if guide(run/'redistribution-review.json', record, notices, review):
        print(f'[review] Recorded review complete. Run: build_exe.bat --resume {args.run_id}')
        return 0
    print('[review] Pending; existing build retained. Re-run this helper after completing verification.')
    return 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'[review] Failed: {exc}')
        raise SystemExit(1)
