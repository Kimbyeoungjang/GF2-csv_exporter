import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from gfl2_packet_csv import update_engine as engine


DOCS = {n: b'new-' + n.encode() for n in engine.RELEASE_DOCS}
DOCS['THIRD_PARTY/qt/LICENSE.txt'] = b'new notice'
RUNTIME = {engine.EXECUTABLE: b'gui', engine.HELPER: b'helper', '_internal/runtime.dll': b'runtime'}
DOCS['BUILD_INFO.json'] = json.dumps({'schema': 1, 'version': '1.6.1', 'runtime': {n: {'size': len(d), 'sha256': hashlib.sha256(d).hexdigest()} for n,d in RUNTIME.items()}}).encode()


def stage(tmp_path, entries, *, required=True):
    work = tmp_path / 'work'
    out = work / 'payload'
    out.mkdir(parents=True)
    archive = work / 'release.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for n, data in entries.items():
            z.writestr('GFL2-Packet-CSV-Exporter/' + n, data)
    inventory = engine._safe_extract(archive, out, progress=lambda _: None, require_release_docs=required)
    return engine.StagedUpdate(work, out, payload_inventory=inventory)


def test_release_docs_staged_and_verified(tmp_path):
    update = stage(tmp_path, RUNTIME | DOCS | {'settings.json': b'private', 'gfl2_user_csv_bundle.zip': b'private'})
    assert set(n for n, _, _ in update.payload_inventory) == set(RUNTIME | DOCS)
    engine._verify_staged_payload(update)
    (update.stage_dir / 'README.md').write_bytes(b'x' * len(DOCS['README.md']))
    with pytest.raises(ValueError):
        engine._verify_staged_payload(update)


@pytest.mark.parametrize('missing', [*engine.RELEASE_DOCS, 'THIRD_PARTY/qt/LICENSE.txt'])
def test_incomplete_release_docs_rejected(tmp_path, missing):
    with pytest.raises(ValueError):
        stage(tmp_path, RUNTIME | {n:v for n,v in DOCS.items() if n != missing})
    assert not list((tmp_path / 'work/payload').iterdir())


def test_runtime_only_rejected_for_automatic_update(tmp_path):
    with pytest.raises(ValueError):
        stage(tmp_path, RUNTIME)


@pytest.mark.parametrize('entry', ['THIRD_PARTY/test.csv', 'THIRD_PARTY/gfl2_packet_backup/notice.txt',
                                   'THIRD_PARTY/qt/license.txt', 'BUILD_INFO.json/', 'THIRD_PARTY'])
def test_invalid_release_docs_path(tmp_path, entry):
    with pytest.raises(ValueError):
        stage(tmp_path, RUNTIME | DOCS | {entry: b'invalid'})


def make_app(tmp_path, entries):
    app = tmp_path / 'app'
    app.mkdir()
    for n,data in entries.items():
        p = app / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return app


def test_recovery_preserves_old_docs_and_excludes_user_data(tmp_path):
    update = stage(tmp_path, RUNTIME | DOCS)
    old = {n: b'old-' + data for n,data in (RUNTIME | DOCS).items()}
    old['THIRD_PARTY/obsolete.txt'] = b'previous license'
    app = make_app(tmp_path, old | {'settings.json': b'private', 'logs/test.txt': b'private'})
    recovered = engine.prepare_recovery(update, app)
    with zipfile.ZipFile(recovered.recovery_path) as z:
        assert set(z.namelist()) == set(old)
        assert all(z.read(n) == data for n,data in old.items())
    assert (app / 'settings.json').read_bytes() == b'private'


@pytest.mark.parametrize('kind', ['link', 'hardlink', 'private-csv'])
def test_bad_existing_notice_does_not_replace_recovery(tmp_path, kind):
    update = stage(tmp_path, RUNTIME | DOCS)
    app = make_app(tmp_path, RUNTIME | DOCS)
    recovery = app / engine.RECOVERY_NAME
    recovery.write_bytes(b'previous recovery')
    target = tmp_path / 'private.txt'; target.write_bytes(b'private')
    if kind == 'link':
        (app / 'THIRD_PARTY/link.txt').symlink_to(target)
    elif kind == 'hardlink':
        (app / 'THIRD_PARTY/link.txt').hardlink_to(target)
    else:
        (app / 'THIRD_PARTY/private.csv').write_bytes(b'private')
    with pytest.raises(ValueError):
        engine.prepare_recovery(update, app)
    assert recovery.read_bytes() == b'previous recovery'


def test_installer_includes_docs_in_same_transaction():
    line = next(s for s in engine._UPDATER_PS.splitlines() if s.startswith('$items ='))
    assert all("'" + n + "'" in line for n in (*engine.RELEASE_DOCS, engine.NOTICE_DIR))
    assert engine._UPDATER_PS.count('foreach ($name in $items)') == 2
    assert 'foreach ($name in $installed)' in engine._UPDATER_PS
    assert 'foreach ($name in $moved)' in engine._UPDATER_PS


@pytest.mark.parametrize('change', ['runtime-changed', 'bad-record', 'duplicate-record', 'extra-runtime', 'empty-notice'])
def test_release_record_mismatch(tmp_path, change):
    entries = RUNTIME | DOCS
    if change == 'runtime-changed': entries[engine.EXECUTABLE] = b'bad'
    elif change == 'bad-record': entries['BUILD_INFO.json'] = b'{}'
    elif change == 'duplicate-record': entries['BUILD_INFO.json'] = b'{"schema":1,"schema":1}'
    elif change == 'extra-runtime': entries['_internal/extra.dll'] = b'extra'
    else: entries['THIRD_PARTY/empty.txt'] = b''
    with pytest.raises(ValueError):
        stage(tmp_path, entries)


def test_expected_release_version(tmp_path):
    staged = stage(tmp_path, RUNTIME | DOCS)
    with pytest.raises(ValueError):
        engine._verify_release_record(staged.stage_dir, staged.payload_inventory, expected_version='1.6.2')
