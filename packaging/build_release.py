"""Unattended Windows build and release; report only failed or missing evidence."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).absolute().parents[1]
DIST_NAME = 'GFL2-Packet-CSV-Exporter'
RUN_ID = re.compile(r'[0-9]{8}T[0-9]{12}Z')
PENDING = 2


def run_id():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def tool(name):
    return runpy.run_path(str(ROOT / 'packaging' / (name + '.py')))


def write_new_json(path, data):
    with path.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write('\n')


def checksum(path):
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    with path.with_name(path.name + '.sha256').open('x', encoding='ascii') as f:
        f.write(f'{digest}  {path.name}\n')


def zip_importer(source, target):
    entries = {p.relative_to(source).as_posix(): p.read_bytes()
               for p in source.rglob('*') if p.is_file()}
    if not entries:
        raise ValueError('Empty importer source')
    with zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, raw in sorted(entries.items()):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(target) as z:
        if z.testzip() or set(z.namelist()) != set(entries) or any(z.read(n) != b for n, b in entries.items()):
            raise ValueError('Importer ZIP verification failed')


def seed_notices(evidence, destination, packager):
    """Copy only collected notice text as *unreviewed* candidates, never approve."""
    destination.mkdir()
    try:
        with zipfile.ZipFile(evidence) as z:
            if z.testzip():
                raise ValueError('License evidence ZIP CRC failed')
            report = json.loads(z.read('EVIDENCE.json'))
            refs = [f for p in report['packages'].values() for f in p['files']]
            refs += report['python_notice_files']
            for i, ref in enumerate(refs, 1):
                raw_name = ref['path']
                path = PurePosixPath(raw_name)
                if (path.is_absolute() or '..' in path.parts or '\\' in raw_name or
                        any(':' in part for part in path.parts) or len(path.parts) < 2 or
                        path.parts[0] not in {'packages', 'python'}):
                    raise ValueError('Invalid license evidence path')
                raw = z.read(raw_name)
                if hashlib.sha256(raw).hexdigest() != ref['sha256']:
                    raise ValueError('License evidence digest mismatch')
                if not raw.strip() or b'\x00' in raw:
                    continue
                group = path.parts[1] if path.parts[0] == 'packages' else 'python'
                if not re.fullmatch(r'[a-z0-9-]+', group):
                    raise ValueError('Invalid license evidence group')
                # Short paths avoid Windows path length problems. Evidence ZIP retains original names.
                leaf = re.sub(r'[^A-Za-z0-9_.-]', '_', path.name)[:48]
                # Preserve the actual license text, even when upstream uses a nonstandard suffix.
                if Path(leaf).suffix.lower() not in {'', '.txt', '.md', '.rst', '.html', '.htm'}:
                    leaf += '.txt'
                group = packager['notice_group'](group)
                name = f'{group}/{i:04d}-{leaf}'
                packager['validate_member']('THIRD_PARTY/' + name, notices=True)
                target = destination / name
                target.parent.mkdir(exist_ok=True)
                with target.open('xb') as f:
                    f.write(raw)
    except BaseException:
        shutil.rmtree(destination)
        raise


def evidence_issues(evidence, record, notices):
    """Check collected notice bytes and coverage against the actual build.

    This does not attest legal obligations, native advisories, or live game tests.
    """
    issues = []
    env = record['environment']
    expected = env['installed_distributions']
    covered = {(v['size'], v['sha256']) for v in notices.values()}
    with zipfile.ZipFile(evidence) as z:
        if z.testzip() or len(set(z.namelist())) != len(z.namelist()):
            raise ValueError('License evidence ZIP corrupt or contains duplicate names')
        report = json.loads(z.read('EVIDENCE.json'))
        if report['python'] != env['python'] or not report['openssl'].startswith('OpenSSL ' + env['openssl'] + ' '):
            issues.append('License evidence Python/OpenSSL differs from build')
        packages = report['packages']
        for name in sorted(set(expected) | set(packages)):
            item = packages.get(name)
            if name not in expected or item is None or item['version'] != expected[name]['version']:
                issues.append('License evidence package/version mismatch: ' + name)
                continue
            if item['uncollected_declared_files']:
                issues.append('Declared license files not collected: ' + name)
            if len(item['declared_license_files']) != expected[name]['declared_license_files']:
                issues.append('License declaration inventory mismatch: ' + name)
        for name in report['missing_packages']:
            issues.append('License evidence package missing: ' + name)
        if not report['python_notice_files']:
            issues.append('CPython notice files missing')
        refs = [f for item in packages.values() for f in item['files']] + report['python_notice_files']
        for ref in refs:
            raw = z.read(ref['path'])
            digest = hashlib.sha256(raw).hexdigest()
            if digest != ref['sha256']:
                raise ValueError('License evidence digest mismatch: ' + ref['path'])
            if raw.strip() and b'\x00' not in raw and (len(raw), digest) not in covered:
                issues.append('Collected notice missing from distribution: ' + ref['path'])
    return sorted(set(issues))


class Pipeline:
    def __init__(self, root, driver, inventory, review, packager, env):
        self.root = root
        self.driver = driver
        self.inventory = inventory
        self.review = review
        self.packager = packager
        self.env = env
        self.dist = root / 'dist' / DIST_NAME
        self.work = root / 'internal' / 'release-work'
        self.output = root / 'release'
        self.base = Path(sys.executable)
        self.venv = root / '.venv-build' / 'Scripts' / 'python.exe'

    def step(self, label, script, *args, venv=False):
        print(f'\n[release] {label}', flush=True)
        subprocess.run([str(self.venv if venv else self.base), '-I', '-X', 'utf8',
                        str(self.root / 'packaging' / script), *map(str, args)],
                       cwd=self.root, env=self.env, check=True)

    def dirs(self):
        for p in (self.work.parent, self.work, self.output):
            if not self.driver['existing_dir'](p):
                p.mkdir()
            self.driver['plain'](p, directory=True)

    def select(self, resume):
        self.dirs()
        if resume is None:
            run = self.work / run_id()
            run.mkdir()
            return run
        if resume == 'latest':
            names = sorted(p.name for p in self.work.iterdir() if RUN_ID.fullmatch(p.name))
            if not names:
                raise ValueError('No previous release run')
            resume = names[-1]
        if not RUN_ID.fullmatch(resume):
            raise ValueError('Invalid release run ID')
        run = self.work / resume
        self.driver['plain'](run, directory=True)
        self.driver['check_tree'](run)
        if (self.output / resume).exists():
            raise ValueError('This release run has already been published locally')
        return run

    def bind(self, run, resume):
        print('\n[release] Verify exact Windows build', flush=True)
        record = self.inventory['verify'](self.dist, self.root)
        binding = run / 'build-binding.json'
        expected = {'version': record['version'], 'build_sha256': self.review['record_digest'](record)}
        if resume:
            if json.loads(binding.read_text(encoding='utf-8')) != expected:
                raise ValueError('Current build differs from this run; start a new build/review')
        else:
            write_new_json(binding, expected)
        return record

    def prepare(self, run):
        evidence = run / 'license-evidence.zip'
        if not evidence.exists():
            try:
                self.step('Collect license evidence', 'collect_license_evidence.py', '--output', evidence, venv=True)
            except BaseException:
                evidence.unlink(missing_ok=True)
                raise
        notices = run / 'third_party_notices'
        if not notices.exists():
            prior = self.root / 'third_party_notices'
            if self.driver['existing_dir'](prior):
                self.driver['check_tree'](prior)
                self.packager['copy_compatible_notices'](prior, notices)
            else:
                seed_notices(evidence, notices, self.packager)
        return notices

    def audit(self, run):
        # Never authorize a release with a previously saved OSV result.
        report = run / ('osv-audit-' + run_id() + '.json')
        self.step('Live dependency vulnerability audit', 'dependency_audit.py', '--output', report)

    def draft(self, run, record, notices, refresh=False):
        path = run / 'redistribution-review.json'
        hashes = self.review['notice_inventory'](self.packager['notice_entries'](notices))
        expected = self.review['draft'](record, hashes)
        if path.exists():
            if refresh:
                path.rename(run / ('previous-review-' + run_id() + '.json'))
            else:
                previous = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=self.review['unique_keys'])
                if not isinstance(previous, dict) or any(previous.get(k) != expected[k] for k in ('version', 'schema', 'build_sha256', 'notices')):
                    raise ValueError('Review build/notices changed; resume with --refresh-review to create a new pending draft')
                return path, hashes
        # Reuse only a completed record for the identical build and notice bytes.
        # Never carry a review across changed runtime binaries or source hashes.
        if not refresh:
            candidates = [self.root / 'redistribution-review.json']
            for old in sorted(self.work.iterdir(), reverse=True):
                if old != run and RUN_ID.fullmatch(old.name):
                    self.driver['plain'](old, directory=True)
                    candidates.append(old / 'redistribution-review.json')
            for prior in candidates:
                if not prior.is_file():
                    continue
                self.driver['plain'](prior)
                try:
                    self.review['verify'](prior, record, hashes)
                except (ValueError, KeyError, TypeError):
                    continue  # stale/incomplete evidence is not reused
                expected = json.loads(prior.read_text(encoding='utf-8'))
                print('[release] Reused matching completed review', flush=True)
                break
        write_new_json(path, expected)
        return path, hashes

    def publish(self, run, record, notices, path, *, local_only=False):
        # Stage the entire deliverable set, then expose only a completed directory.
        version = record['version']
        parent = run if local_only else self.output
        with tempfile.TemporaryDirectory(prefix='.release-stage-', dir=parent) as td:
            stage = Path(td) / 'artifacts'
            stage.mkdir()
            source = stage / f'{DIST_NAME}-v{version}-source.zip'
            importer = stage / f'gf2-account-import-v{version}-source.zip'
            self.step('Generate public source ZIP', 'public_source.py', source)
            checksum(source)
            imported = Path(td) / 'account-import-source'
            self.step('Generate offline importer', 'build_offline_import.py', imported)
            zip_importer(imported, importer)
            checksum(importer)
            # Existing packager re-verifies build, review, notices and live OSV, then tests updater extraction.
            extra = ('--local-only',) if local_only else ()
            self.step('Verify and package local Windows build' if local_only else 'Verify and package stable Windows release',
                      'package_release.py', '--dist', self.dist, '--notices', notices, '--review', path, *extra, '--output', stage)
            binary_name = self.packager['LOCAL_NAME' if local_only else 'NAME']
            expected = {source.name, source.name + '.sha256', importer.name, importer.name + '.sha256',
                        binary_name, binary_name + '.sha256'}
            if {p.name for p in stage.iterdir()} != expected:
                raise ValueError('Incomplete or unexpected release artifacts')
            for p in stage.glob('*.zip'):
                with zipfile.ZipFile(p) as z:
                    if z.testzip():
                        raise ValueError('Release ZIP CRC failed: ' + p.name)
                with p.open('rb') as f:
                    digest = hashlib.file_digest(f, 'sha256').hexdigest()
                if p.with_name(p.name + '.sha256').read_text(encoding='ascii').split() != [digest, p.name]:
                    raise ValueError('Release ZIP checksum mismatch: ' + p.name)
            target = run / ('local-artifacts-' + run_id()) if local_only else self.output / run.name
            if target.exists():
                raise FileExistsError('Release output already exists')
            stage.rename(target)
        print(f'\n[release] {"Local build complete (not approved for publication)" if local_only else "Complete"}: {target}', flush=True)

    def execute(self, *, resume=None, refresh=False, interactive=False, strict_release=False):
        run = self.select(resume)
        print(f'[release] Local work: {run}', flush=True)
        print(f'[release] Resume: build_exe.bat --resume {run.name}', flush=True)
        if resume is None:
            # The existing build driver performs preflight before any dependency installation.
            self.step('Clean Windows EXE build (includes preflight)', 'build_windows.py')
        record = self.bind(run, resume is not None)
        notices = self.prepare(run)
        self.audit(run)
        entries = self.packager['notice_entries'](notices)
        if not entries:
            automatic_issues = ['No notice files in distribution notice directory']
            review_issues = []
        else:
            path, hashes = self.draft(run, record, notices, refresh)
            automatic_issues = evidence_issues(run / 'license-evidence.zip', record, hashes)
            review_issues = self.review['missing'](path, record, hashes)
        issues = automatic_issues + review_issues
        report = {'schema': 1, 'build_sha256': self.review['record_digest'](record),
                  'status': ('pending' if automatic_issues or (strict_release and review_issues) else 'local-only' if review_issues else 'ready'),
                  'missing_or_failed': issues, 'automatic_issues': automatic_issues, 'publication_review_issues': review_issues,
                  'automated_passed': ['exact-build-integrity', 'live-pypi-osv'],
                  'notice_coverage': 'missing-or-unverified' if automatic_issues else 'verified',
                  'limitations': 'Notice byte coverage is not legal approval; Windows live checks and native security require actual evidence.'}
        report_path = run / ('release-readiness-' + run_id() + '.json')
        write_new_json(report_path, report)
        if automatic_issues or (strict_release and review_issues):
            blocking = issues if strict_release else automatic_issues
            print(f'\n[release] Pending: {len(blocking)} blocking items', flush=True)
            for issue in blocking:
                print('  - ' + issue, flush=True)
            print(f'[release] Report: {report_path}\n[release] Evidence directory: {run}', flush=True)
            print(f'[release] Resume after resolving only these items: build_exe.bat --resume {run.name}' + (' --strict-release' if strict_release else ''), flush=True)
            return PENDING
        if review_issues:
            print('[release] Automated checks passed; creating local ZIPs. Publication review remains in the readiness report.', flush=True)
            print(f'[release] Report: {report_path}', flush=True)
            self.publish(run, record, notices, path, local_only=True)
            return 0
        self.review['verify'](path, record, hashes)
        self.publish(run, record, notices, path)
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-only', action='store_true', help='Only build EXEs, without release packaging')
    parser.add_argument('--resume', nargs='?', const='latest', help='Resume the exact build, without rebuilding')
    parser.add_argument('--refresh-review', action='store_true', help='Archive old review and create a fresh pending draft after notice changes')
    parser.add_argument('--strict-release', action='store_true', help='Require completed publication review; no local-only fallback')
    parser.add_argument('--no-pause', action='store_true', help='Compatibility option; workflow never prompts, exit 2 for blocking issues')
    args = parser.parse_args(argv)
    if (args.build_only and (args.resume or args.refresh_review or args.strict_release)) or (args.refresh_review and not args.resume):
        parser.error('Invalid build/resume/refresh combination')
    if sys.platform != 'win32' or sys.prefix != sys.base_prefix or not sys.flags.isolated:
        parser.error('Use trusted base Windows CPython: py -3.14 -I packaging/build_release.py')
    driver = tool('build_windows')
    driver['guard'](ROOT)
    lock = ROOT / '.gf2-release.lock'
    with lock.open('x', encoding='ascii') as f:
        f.write(str(os.getpid()) + '\n')
    try:
        with tempfile.TemporaryDirectory(prefix='.gf2-release-', dir=ROOT) as td:
            scratch = Path(td)
            for name in ('temp', 'pyinstaller'):
                (scratch / name).mkdir()
            env = driver['build_env'](os.environ, windows=driver['windows_directory'](), base=Path(sys.base_prefix),
                                      venv=None, scratch=scratch)
            pipeline = Pipeline(ROOT, driver, tool('build_inventory'), tool('release_review'), tool('package_release'), env)
            if args.build_only:
                pipeline.step('Windows EXE build only', 'build_windows.py')
                return 0
            return pipeline.execute(resume=args.resume, refresh=args.refresh_review,
                                    interactive=False, strict_release=args.strict_release)
    finally:
        lock.unlink()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f'[release] Failed: {exc}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print('\n[release] Cancelled; existing completed artifacts were not replaced.', file=sys.stderr)
        sys.exit(130)
