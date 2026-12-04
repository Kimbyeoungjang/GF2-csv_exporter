import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT / 'packaging/build_release.py'))
review = runpy.run_path(str(ROOT / 'packaging/release_review.py'))
packager = runpy.run_path(str(ROOT / 'packaging/package_release.py'))
driver = runpy.run_path(str(ROOT / 'packaging/build_windows.py'))


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    root = tmp_path / 'project'
    root.mkdir()
    record = {'version': '1.6.1', 'native_inventory': {'runtime.dll': {'sha256': 'a' * 64}}, 'runtime': {}, 'environment': {'python':'3.14.10', 'openssl':'3.5.9', 'installed_distributions': {'psutil': {'version':'7.2.2', 'declared_license_files': 1}}}}
    pipeline = m['Pipeline'](root, driver, {'verify': lambda *args: record}, review, packager, {})
    calls = []
    def step(label, script, *args, **kwargs):
        calls.append(script)
        if script == 'collect_license_evidence.py':
            raw = b'Synthetic license'
            name = 'packages/psutil/LICENSE'
            with zipfile.ZipFile(args[-1], 'x') as z:
                z.writestr(name, raw)
                z.writestr('python/LICENSE.txt', raw)
                z.writestr('EVIDENCE.json', json.dumps({'python':'3.14.10', 'openssl':'OpenSSL 3.5.9 synthetic', 'missing_packages': [], 'packages': {'psutil': {'version':'7.2.2', 'declared_license_files':['LICENSE'], 'uncollected_declared_files':[], 'files': [
                    {'path': name, 'sha256': hashlib.sha256(raw).hexdigest()}]}}, 'python_notice_files': [{'path':'python/LICENSE.txt', 'sha256':hashlib.sha256(raw).hexdigest()}]}))
        elif script == 'dependency_audit.py':
            args[-1].write_text('{}')
        elif script == 'public_source.py':
            with zipfile.ZipFile(args[0], 'x') as z:
                z.writestr('README.md', 'Synthetic source')
        elif script == 'build_offline_import.py':
            args[0].mkdir()
            (args[0] / 'README.md').write_text('Synthetic importer')
        elif script == 'package_release.py':
            out = args[-1] / packager['LOCAL_NAME' if '--local-only' in args else 'NAME']
            with zipfile.ZipFile(out, 'x') as z:
                z.writestr('README.md', 'Synthetic package')
            m['checksum'](out)
    monkeypatch.setattr(pipeline, 'step', step)
    return pipeline, record, calls


def pending(workflow):
    p, record, calls = workflow
    assert p.execute(interactive=False, strict_release=True) == m['PENDING']
    run = next(p.work.iterdir())
    assert not list(p.output.iterdir())
    assert calls == ['build_windows.py', 'collect_license_evidence.py', 'dependency_audit.py']
    return run


def complete(run):
    path = run / 'redistribution-review.json'
    data = json.loads(path.read_text())
    for section in data['sections'].values():
        section.update(status='reviewed', notice_files=list(data['notices']), obligations_and_evidence='Synthetic test evidence')
    data['native_security'].update(status='reviewed', provenance_and_advisory_evidence='Synthetic test evidence')
    for item in data['windows_validation'].values():
        item.update(status='passed', evidence='Synthetic test evidence')
    path.write_text(json.dumps(data))


def test_pending_does_not_publish_and_resume_does_not_rebuild(workflow):
    p, _, calls = workflow
    run = pending(workflow)
    assert p.execute(resume=run.name, interactive=False, strict_release=True) == m['PENDING']
    complete(run)
    assert p.execute(resume='latest', interactive=False, strict_release=True) == 0
    assert calls.count('build_windows.py') == 1
    assert calls.count('collect_license_evidence.py') == 1
    assert calls.count('dependency_audit.py') == 3
    assert calls[-3:] == ['public_source.py', 'build_offline_import.py', 'package_release.py']
    assert len(list((p.output / run.name).iterdir())) == 6
    with pytest.raises(ValueError, match='already been published'):
        p.execute(resume=run.name, interactive=False, strict_release=True)


def test_resume_refuses_changed_build(workflow):
    p, record, calls = workflow
    run = pending(workflow)
    record['runtime']['new.dll'] = {'sha256': 'b' * 64}
    with pytest.raises(ValueError, match='differs from this run'):
        p.execute(resume=run.name, interactive=False, strict_release=True)
    assert not list(p.output.iterdir())


def test_changed_notices_require_new_pending_review(workflow):
    p, _, calls = workflow
    run = pending(workflow)
    complete(run)
    (run / 'third_party_notices' / 'additional.txt').write_text('Additional synthetic notice')
    with pytest.raises(ValueError, match='refresh-review'):
        p.execute(resume=run.name, interactive=False, strict_release=True)
    assert p.execute(resume=run.name, refresh=True, interactive=False, strict_release=True) == m['PENDING']
    assert len(list(run.glob('previous-review-*.json'))) == 1
    assert not list(p.output.iterdir())
    complete(run)
    assert p.execute(resume=run.name, interactive=False, strict_release=True) == 0


@pytest.mark.parametrize('script', ['dependency_audit.py', 'public_source.py', 'build_offline_import.py', 'package_release.py'])
def test_failed_step_leaves_no_public_artifacts(workflow, monkeypatch, script):
    p, _, calls = workflow
    run = pending(workflow)
    complete(run)
    step = p.step
    def fail(label, name, *args, **kwargs):
        if name == script:
            raise subprocess.CalledProcessError(1, name)
        return step(label, name, *args, **kwargs)
    monkeypatch.setattr(p, 'step', fail)
    with pytest.raises(subprocess.CalledProcessError):
        p.execute(resume=run.name, interactive=False, strict_release=True)
    assert not list(p.output.iterdir())
    assert (run / 'redistribution-review.json').exists()
    monkeypatch.setattr(p, 'step', step)
    assert p.execute(resume=run.name, interactive=False, strict_release=True) == 0
    assert calls.count('build_windows.py') == 1


def test_seed_notices_rejects_traversal_and_bad_hash(tmp_path):
    for name, digest in [('packages/../bad', 'a'*64), ('packages/psutil/LICENSE', 'a'*64)]:
        evidence = tmp_path / 'evidence.zip'
        with zipfile.ZipFile(evidence, 'w') as z:
            z.writestr(name, b'Synthetic')
            z.writestr('EVIDENCE.json', json.dumps({'packages': {'psutil': {'files': [{'path': name, 'sha256': digest}]}}, 'python_notice_files': []}))
        out = tmp_path / 'notices'
        with pytest.raises(ValueError):
            m['seed_notices'](evidence, out, packager)
        assert not out.exists()


def test_invalid_run_id(workflow):
    p, _, _ = workflow
    with pytest.raises(ValueError, match='Invalid release run ID'):
        p.execute(resume='../bad', interactive=False, strict_release=True)


def test_build_failure_cannot_resume_unbound_old_dist(workflow, monkeypatch):
    p, _, _ = workflow
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, 'build')
    monkeypatch.setattr(p, 'step', fail)
    with pytest.raises(subprocess.CalledProcessError):
        p.execute(interactive=False, strict_release=True)
    with pytest.raises(FileNotFoundError):
        p.execute(resume='latest', interactive=False, strict_release=True)
    assert not list(p.output.iterdir())


def test_empty_notices_are_pending(workflow):
    p, _, _ = workflow
    run = pending(workflow)
    for file in (run / 'third_party_notices').rglob('*'):
        if file.is_file():
            file.unlink()
    assert p.execute(resume=run.name, interactive=False, strict_release=True) == m['PENDING']
    assert not list(p.output.iterdir())


def test_refresh_preserves_invalid_old_review(workflow):
    p, _, _ = workflow
    run = pending(workflow)
    (run / 'redistribution-review.json').write_text('{unfinished')
    assert p.execute(resume=run.name, refresh=True, interactive=False, strict_release=True) == m['PENDING']
    assert next(run.glob('previous-review-*.json')).read_text() == '{unfinished'



def test_unattended_default_reports_all_missing_without_prompt(workflow, monkeypatch):
    p, _, _ = workflow
    def forbidden(*args):
        raise AssertionError('Unexpected input')
    monkeypatch.setattr('builtins.input', forbidden)
    assert p.execute(interactive=True, strict_release=True) == m['PENDING']
    run = next(p.work.iterdir())
    report = json.loads(next(run.glob('release-readiness-*.json')).read_text())
    assert report['status'] == 'pending'
    assert len(report['missing_or_failed']) == 14
    assert report['notice_coverage'] == 'verified'
    complete(run)
    assert p.execute(resume=run.name, interactive=True, strict_release=True) == 0


def test_missing_collected_notice_blocks_even_completed_review(workflow):
    p, record, _ = workflow
    run = pending(workflow)
    for path in (run / 'third_party_notices').rglob('*'):
        if path.is_file():
            path.write_text('Different notice content')
    assert p.execute(resume=run.name, refresh=True, strict_release=True) == m['PENDING']
    complete(run)
    assert p.execute(resume=run.name, strict_release=True) == m['PENDING']
    report = json.loads(sorted(run.glob('release-readiness-*.json'))[-1].read_text())
    assert any('Collected notice missing' in v for v in report['missing_or_failed'])
    assert not list(p.output.iterdir())


def test_exact_prior_review_reused_without_prompt(workflow):
    p, _, _ = workflow
    run = pending(workflow)
    complete(run)
    (p.root / 'redistribution-review.json').write_bytes((run / 'redistribution-review.json').read_bytes())
    assert p.execute(strict_release=True) == 0


def test_stale_prior_review_not_reused(workflow):
    p, record, _ = workflow
    run = pending(workflow)
    complete(run)
    (p.root / 'redistribution-review.json').write_bytes((run / 'redistribution-review.json').read_bytes())
    record['runtime']['changed'] = {'sha256': 'b' * 64}
    assert p.execute(strict_release=True) == m['PENDING']
    assert not list(p.output.iterdir())


def test_prior_run_matching_review_reused_automatically(workflow):
    p, _, _ = workflow
    run = pending(workflow)
    complete(run)
    assert p.execute(strict_release=True) == 0


def test_evidence_version_mismatch_is_reported(workflow):
    p, record, _ = workflow
    run = pending(workflow)
    complete(run)
    # Test the machine check independently of the immutable build binding.
    different = {**record, 'environment': {**record['environment'], 'python':'3.14.11'}}
    hashes = review['notice_inventory'](packager['notice_entries'](run / 'third_party_notices'))
    assert 'License evidence Python/OpenSSL differs from build' in m['evidence_issues'](run / 'license-evidence.zip', different, hashes)


def test_default_creates_local_artifacts_without_review(workflow, monkeypatch):
    p, _, calls = workflow
    monkeypatch.setattr('builtins.input', lambda *a: pytest.fail('unexpected prompt'))
    assert p.execute() == 0
    run = next(p.work.iterdir())
    target = next(run.glob('local-artifacts-*'))
    assert (target / packager['LOCAL_NAME']).is_file()
    assert len(list(target.iterdir())) == 6
    assert not list(p.output.iterdir())
    report = json.loads(next(run.glob('release-readiness-*.json')).read_text())
    assert report['status'] == 'local-only'
    assert not report['automatic_issues']
    assert len(report['publication_review_issues']) == 14
    complete(run)
    assert p.execute(resume=run.name) == 0
    assert calls.count('build_windows.py') == 1
    assert (p.output / run.name / packager['NAME']).is_file()


def test_default_does_not_package_actual_missing_notices(workflow):
    p, _, _ = workflow
    run = pending(workflow)
    for file in (run / 'third_party_notices').rglob('*'):
        if file.is_file():
            file.unlink()
    assert p.execute(resume=run.name) == m['PENDING']
    assert not list(run.glob('local-artifacts-*'))


def test_own_distribution_notice_uses_updater_safe_group(tmp_path):
    from gfl2_packet_csv.update_engine import _notice_leaf
    evidence = tmp_path / 'evidence.zip'
    name = 'packages/gfl2-packet-csv-exporter/example.dist-info/licenses/LICENSE'
    raw = b'Synthetic project license'
    with zipfile.ZipFile(evidence, 'w') as z:
        z.writestr(name, raw)
        z.writestr('EVIDENCE.json', json.dumps({'packages': {'gfl2-packet-csv-exporter': {'files': [
            {'path': name, 'sha256': hashlib.sha256(raw).hexdigest()}]}}, 'python_notice_files': []}))
    destination = tmp_path / 'notices'
    m['seed_notices'](evidence, destination, packager)
    entries = packager['notice_entries'](destination)
    assert list(entries) == ['THIRD_PARTY/exporter-license/0001-LICENSE']
    assert all(_notice_leaf(n) for n in entries)
    assert next(iter(entries.values())).read_bytes() == raw


def test_existing_notice_copy_preserves_bytes_and_rejects_collisions(tmp_path):
    original = tmp_path / 'original'
    legacy = original / 'gfl2-packet-csv-exporter/0002-LICENSE'
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b'Synthetic project license')
    with pytest.raises(ValueError, match='Notice path rejected by updater'):
        packager['notice_entries'](original)
    entries = packager['copy_compatible_notices'](original, tmp_path / 'normalized')
    assert entries['THIRD_PARTY/exporter-license/0002-LICENSE'].read_bytes() == legacy.read_bytes()
    assert legacy.is_file()
    duplicate = original / 'exporter-license/0002-LICENSE'
    duplicate.parent.mkdir()
    duplicate.write_bytes(b'Different')
    with pytest.raises(ValueError, match='collision'):
        packager['copy_compatible_notices'](original, tmp_path / 'collision')
    assert not (tmp_path / 'collision').exists()


def test_other_reserved_notice_prefix_still_rejected(tmp_path):
    original = tmp_path / 'original'
    invalid = original / 'gfl2_packet_backup/NOTICE.txt'
    invalid.parent.mkdir(parents=True)
    invalid.write_bytes(b'Synthetic invalid notice')
    with pytest.raises(ValueError):
        packager['copy_compatible_notices'](original, tmp_path / 'normalized')
    assert not (tmp_path / 'normalized').exists()
