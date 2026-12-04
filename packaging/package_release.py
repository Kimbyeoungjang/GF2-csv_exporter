"""Package a verified Windows build; local artifacts are not publication approval."""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import stat
import re
import runpy
import shutil
import sys
import tempfile
import zipfile

ROOT = 'GFL2-Packet-CSV-Exporter'
# Also supports the standalone, unhashed project-root recovery copy.
HERE = Path(__file__).resolve().parent
SOURCE = HERE if (HERE / 'packaging/release_identity.py').is_file() else HERE.parent
release_version = runpy.run_path(str(SOURCE / 'packaging/release_identity.py'))['release_version']
NAME = ROOT + '-v' + release_version() + '-win64.zip' 
LOCAL_NAME = NAME.replace('-win64.zip', '-win64-LOCAL-ONLY.zip')
EXES = (ROOT + '.exe', 'windows-packet-capture.exe')


def plain(p: Path):
    s = p.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
        raise ValueError(f'Link or reparse point: {p}')
    return s


def files(p: Path):
    s = plain(p)
    if stat.S_ISREG(s.st_mode):
        yield p
    elif stat.S_ISDIR(s.st_mode):
        for child in sorted(p.iterdir()):
            yield from files(child)
    else:
        raise ValueError(f'Not a regular file or directory: {p}')


# Reject runtime/user artifacts even when accidentally copied into a reviewed
# notices or frozen runtime directory. A clean build is still required.
_BLOCKED_PREFIXES = ('gfl2_user_csv', 'gfl2_packet_diagnostics', 'gfl2_packet_debug',
                     'gfl2-exporter-log', 'research_capture', 'debug_diagnostics',
                     'gfl2_packet_backup', '.gfl2_update', '.env')
_BLOCKED_SUFFIXES = {'.log', '.pcap', '.pcapng', '.dmp', '.bin', '.tmp', '.control',
                     '.jsonl', '.pem', '.key', '.pfx', '.p12', '.whl', '.pyc'}


def validate_member(name: str, *, notices: bool = False):
    parts = name.lower().split('/')
    leaf = parts[-1]
    if (any(part.startswith(_BLOCKED_PREFIXES) or part in {'logs', 'reference_data', '__pycache__', '.git'}
            for part in parts) or Path(leaf).suffix in _BLOCKED_SUFFIXES
            or leaf in {'reference_api_url.txt', 'equipment_user.json', 'manifest.json', 'active.json'}
            or leaf.endswith(('.panel-state.csv', '.equipment-state.csv', '.common-key-copy-links.csv'))):
        raise ValueError(f'Unexpected local/private release member: {name}')
    if leaf.endswith('.csv') and not (not notices and any(
            name.startswith('_internal/gfl2_packet_csv/' + group + '/')
            for group in ('static_tables', 'static_achievements'))):
        raise ValueError(f'Unreviewed CSV release member: {name}')
    if leaf.endswith(('.zip', '.7z', '.rar', '.tar', '.gz')) and not (not notices and (
            name == '_internal/base_library.zip' or
            re.fullmatch(r'_internal/gfl2_packet_csv/reference_seed/gf2-reference-[0-9a-f]{64}\.zip', name))):
        raise ValueError(f'Unreviewed nested archive: {name}')
    if notices and Path(leaf).suffix not in {'', '.txt', '.md', '.rst', '.html', '.htm'}:
        raise ValueError(f'Not a license/notice text file: {name}')


def notice_entries(notices: Path):
    # Check the exact updater policy before building a large archive.
    sys.path.insert(0, str(SOURCE / 'src'))
    from gfl2_packet_csv.update_engine import _flat_name, _notice_leaf
    if not stat.S_ISDIR(plain(notices).st_mode):
        raise ValueError('Notices must be a directory')
    entries = {}
    for p in files(notices):
        name = 'THIRD_PARTY/' + p.relative_to(notices).as_posix()
        validate_member(name, notices=True)
        if _flat_name(name) != name or not _notice_leaf(name):
            raise ValueError('Notice path rejected by updater: ' + name)
        entries[name] = p
    return entries


# The project's own distribution name matches the updater's reserved user-data
# prefix. Map only that exact notice group, not arbitrary rejected paths.
def notice_group(group: str) -> str:
    return 'exporter-license' if group == 'gfl2-packet-csv-exporter' else group


def copy_compatible_notices(source: Path, destination: Path):
    """Copy unchanged notice bytes into a new tree using updater-safe names."""
    if not stat.S_ISDIR(plain(source).st_mode):
        raise ValueError('Notices must be a directory')
    destination.mkdir()
    try:
        seen = set()
        for p in files(source):
            parts = list(p.relative_to(source).parts)
            if len(parts) > 1:
                parts[0] = notice_group(parts[0])
            name = '/'.join(parts)
            if name.casefold() in seen:
                raise ValueError('Notice path collision after normalization: ' + name)
            seen.add(name.casefold())
            validate_member('THIRD_PARTY/' + name, notices=True)
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with p.open('rb') as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst)
        return notice_entries(destination)
    except BaseException:
        shutil.rmtree(destination)
        raise


def package(dist: Path, notices: Path, output: Path, review: Path | None = None, *, local_only: bool = False):
    # Use the same archive validator as the shipping updater.
    sys.path.insert(0, str(SOURCE / 'src'))
    from gfl2_packet_csv.update_engine import _safe_extract, MAX_DOWNLOAD_BYTES, MAX_EXTRACTED_BYTES, MAX_MEMBERS
    source = SOURCE
    if NAME != ROOT + "-v" + release_version(source) + "-win64.zip":
        raise ValueError("Release identity changed after loading packager")
    if not stat.S_ISDIR(plain(dist).st_mode) or not stat.S_ISDIR(plain(notices).st_mode):
        raise ValueError('dist and notices must be directories')
    entries = {}
    for exe in EXES:
        p = dist / exe
        if not stat.S_ISREG(plain(p).st_mode) or p.stat().st_size == 0:
            raise ValueError(f'Missing executable: {p}')
        with p.open('rb') as f:
            if f.read(2) != b'MZ':
                raise ValueError(f'Not a Windows executable: {p}')
        entries[exe] = p
    internal = dist / '_internal'
    if not stat.S_ISDIR(plain(internal).st_mode):
        raise ValueError('Missing _internal directory')
    for p in files(internal):
        name = p.relative_to(dist).as_posix()
        validate_member(name)
        entries[name] = p
    # Frozen static resources must be identical to the reviewed public source;
    # arbitrary CSVs placed inside their directory are not allowed through.
    resource_root = source / 'src/gfl2_packet_csv'
    expected = {}
    for group, patterns in (('static_tables', ('*.csv',)),
                            ('static_achievements', ('*.csv',)),
                            ('reference_seed', ('*.zip', '*.json'))):
        for pattern in patterns:
            for p in (resource_root / group).glob(pattern):
                expected['_internal/gfl2_packet_csv/' + group + '/' + p.name] = p
    actual = {n for n in entries if any(n.startswith('_internal/gfl2_packet_csv/' + group + '/')
              and Path(n).suffix.lower() in {'.csv', '.zip', '.json'}
              for group in ('static_tables', 'static_achievements', 'reference_seed'))}
    if actual != set(expected):
        raise ValueError('Frozen reference resource inventory differs from reviewed source')
    for name, p in expected.items():
        with p.open('rb') as a, entries[name].open('rb') as b:
            if hashlib.file_digest(a, 'sha256').digest() != hashlib.file_digest(b, 'sha256').digest():
                raise ValueError('Frozen reference content differs from reviewed source: ' + name)
    if not any(k.startswith('_internal/') and p.stat().st_size for k,p in entries.items()):
        raise ValueError('Empty _internal directory')
    inventory = runpy.run_path(str(source / 'packaging/build_inventory.py'))
    record = inventory['verify'](dist, source)
    entries[inventory['RECORD']] = dist / inventory['RECORD']
    review_tool = runpy.run_path(str(source / 'packaging/release_review.py'))
    notice_files = notice_entries(notices)
    notice_hashes = review_tool['notice_inventory'](notice_files)
    if not local_only:
        review_tool['verify'](review, record, notice_hashes)
    audit_tool = runpy.run_path(str(source / 'packaging/dependency_audit.py'))
    audit_tool['release_gate'](record['version'], record['environment']['wheel_lock'])
    entries.update(notice_files)
    entries['LICENSE.txt'] = source / 'LICENSE'
    entries['README.md'] = source / 'README.md'
    entries['RELEASE_NOTES.md'] = source / 'RELEASE_NOTES_ko.md'
    if len(entries) > MAX_MEMBERS or sum(p.stat().st_size for p in entries.values()) > MAX_EXTRACTED_BYTES:
        raise ValueError('Updater archive size/member limit exceeded')
    if len({n.casefold() for n in entries}) != len(entries):
        raise ValueError('Case-insensitive duplicate path')
    output.mkdir(parents=True, exist_ok=True)
    archive_name = LOCAL_NAME if local_only else NAME
    target = output / archive_name
    checksum = output / (archive_name + '.sha256')
    if target.exists() or checksum.exists():
        raise FileExistsError('Output already exists; choose an empty output folder')
    with tempfile.TemporaryDirectory(prefix='.gf2-release-', dir=output) as td:
        work = Path(td)
        archive = work / archive_name
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for name,p in sorted(entries.items()):
                if local_only and name == 'README.md':
                    z.writestr(ROOT + '/' + name, b'# LOCAL BUILD ONLY - NOT APPROVED FOR PUBLICATION\n\n' + p.read_bytes())
                else:
                    z.write(p, ROOT + '/' + name)
        if archive.stat().st_size > MAX_DOWNLOAD_BYTES:
            raise ValueError('Updater download size limit exceeded')
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise ValueError('ZIP CRC verification failed')
        stage = work / 'stage'
        stage.mkdir()
        _safe_extract(archive, stage, progress=lambda _: None)
        for name,p in entries.items():
            if name in EXES or name.startswith('_internal/'):
                with (stage / name).open('rb') as b:
                    actual_digest = hashlib.file_digest(b, 'sha256').hexdigest()
                if {'size': (stage / name).stat().st_size, 'sha256': actual_digest} != record['runtime'][name]:
                    raise ValueError(f'Runtime file mismatch: {name}')
        with zipfile.ZipFile(archive) as z:
            import json
            if json.loads(z.read(ROOT + '/' + inventory['RECORD'])) != record:
                raise ValueError('Build record changed during packaging')
            for name, expected_notice in notice_hashes.items():
                raw = z.read(ROOT + '/' + name)
                if {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()} != expected_notice:
                    raise ValueError('Notice changed during packaging: ' + name)
        with archive.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()
        archive.rename(target)
        checksum.write_text(f'{digest}  {archive_name}\n', encoding='ascii')
    print(f'OK: {target}\nSHA256: {digest}')



def existing_run(run_id):
    """Recover a local package from a bound build without changing hashed source."""
    import json
    import os
    workflow = runpy.run_path(str(SOURCE / 'packaging/build_release.py'))
    driver = runpy.run_path(str(SOURCE / 'packaging/build_windows.py'))
    if not workflow['RUN_ID'].fullmatch(run_id):
        raise ValueError('Invalid release run ID')
    if sys.platform != 'win32' or not sys.flags.isolated or sys.prefix != sys.base_prefix:
        raise ValueError('Use trusted base Windows CPython with -I')
    driver['guard'](SOURCE)
    lock = SOURCE / '.gf2-release.lock'
    with lock.open('x', encoding='ascii') as f:
        f.write(str(os.getpid()) + '\n')
    try:
        run = SOURCE / 'internal/release-work' / run_id
        for folder in (run.parent.parent, run.parent, run):
            driver['plain'](folder, directory=True)
        driver['check_tree'](run)
        dist = SOURCE / 'dist' / ROOT
        inventory = runpy.run_path(str(SOURCE / 'packaging/build_inventory.py'))
        review_tool = runpy.run_path(str(SOURCE / 'packaging/release_review.py'))
        record = inventory['verify'](dist, SOURCE)
        binding = {'version': record['version'], 'build_sha256': review_tool['record_digest'](record)}
        if json.loads((run / 'build-binding.json').read_text(encoding='utf-8')) != binding:
            raise ValueError('Current build differs from selected run')
        with tempfile.TemporaryDirectory(prefix='.local-stage-', dir=run) as td:
            notices = Path(td) / 'notices'
            # Keep the original evidence and review untouched. Only rename the
            # reserved project-license directory in the temporary package tree.
            hashes = review_tool['notice_inventory'](copy_compatible_notices(run / 'third_party_notices', notices))
            issues = workflow['evidence_issues'](run / 'license-evidence.zip', record, hashes)
            if issues:
                raise ValueError('Actual notice evidence issues: ' + '; '.join(issues))
            stage = Path(td) / 'artifacts'
            stage.mkdir()
            source_zip = stage / (ROOT + '-v' + record['version'] + '-source.zip')
            importer = stage / ('gf2-account-import-v' + record['version'] + '-source.zip')
            runpy.run_path(str(SOURCE / 'packaging/public_source.py'))['build'](source_zip, SOURCE)
            workflow['checksum'](source_zip)
            imported = Path(td) / 'importer'
            runpy.run_path(str(SOURCE / 'packaging/build_offline_import.py'))['generate'](imported)
            workflow['zip_importer'](imported, importer)
            workflow['checksum'](importer)
            package(dist, notices, stage, local_only=True)
            target = run / ('local-artifacts-' + workflow['run_id']())
            stage.rename(target)
        print('Local artifacts ready (not publication approval):', target)
    finally:
        lock.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path)
    parser.add_argument('--notices', type=Path, help='Reviewed third-party notices and license materials')
    parser.add_argument('--output', type=Path, default=Path('release'))
    parser.add_argument('--local-only', action='store_true', help='Local test artifact; not an official release asset')
    parser.add_argument('--existing-run', help='Package an existing verified run locally without rebuilding')
    parser.add_argument('--review', type=Path, help='Completed local redistribution review (required for stable release)')
    args = parser.parse_args()
    try:
        if args.existing_run:
            if args.dist or args.notices or args.review or args.local_only:
                parser.error('--existing-run cannot be combined with manual packaging options')
            existing_run(args.existing_run)
        else:
            if args.dist is None or args.notices is None:
                parser.error('--dist and --notices are required')
            package(args.dist, args.notices, args.output, args.review, local_only=args.local_only)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.exit(1, f'Packaging failed: {exc}\n')
