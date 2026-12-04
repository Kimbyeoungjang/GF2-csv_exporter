import importlib.util
from pathlib import Path
import pytest
from test_native_tls import make_runtime, pe

ROOT = Path(__file__).resolve().parents[1]

def tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'packaging' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

@pytest.fixture
def built(tmp_path, monkeypatch):
    t = tool('build_inventory')
    env = {'platform': 'win32', 'architecture': 'x64', 'python': '3.14.10', 'openssl': '3.5.9',
           'installed_distributions': {**{n: {'version': e['version']} for n, e in t.dependency_lock['load'](ROOT).items()}, 'gfl2-packet-csv-exporter': {'version': t.release_version().lower().replace('-rc', 'rc')}}}
    env['wheel_lock'] = t.dependency_lock['load'](ROOT)
    monkeypatch.setattr(t, 'environment', lambda: env)
    dist = tmp_path / 'dist'
    env.update(make_runtime(dist))
    before = tmp_path / 'before.json'
    t.write_json(before, t.snapshot())
    (dist / '_internal/runtime.dll').write_bytes(pe())
    return t, env, before, dist


def test_finish_and_verify(built):
    t, env, before, dist = built
    record = t.finish(before, dist)
    assert t.verify(dist) == record
    assert set(record['runtime']) == {*t.EXES, '_internal/runtime.dll', '_internal/libcrypto-3.dll', '_internal/libssl-3.dll'}


def test_environment_change_rejects_finish(built):
    t, env, before, dist = built
    env['installed_distributions']['psutil']['version'] = '2'
    with pytest.raises(ValueError, match='changed'):
        t.finish(before, dist)
    assert not (dist / t.RECORD).exists()


@pytest.mark.parametrize('change', ['exe', 'added', 'removed'])
def test_runtime_change_rejects_packaging(built, change):
    t, env, before, dist = built
    t.finish(before, dist)
    if change == 'exe':
        (dist / t.EXES[0]).write_bytes(b'MZdifferent')
    elif change == 'added':
        (dist / '_internal/extra.dll').write_bytes(b'extra')
    else:
        (dist / '_internal/runtime.dll').unlink()
    with pytest.raises(ValueError, match='runtime|Incomplete'):
        t.verify(dist)


def test_stale_source_record_rejected(built):
    t, env, before, dist = built
    record = t.finish(before, dist)
    record['source_sha256'] = '0' * 64
    t.write_json(dist / t.RECORD, record)
    with pytest.raises(ValueError, match='current source'):
        t.verify(dist)


def test_missing_record_rejected(built):
    t, env, before, dist = built
    with pytest.raises(FileNotFoundError):
        t.verify(dist)


def test_missing_required_dependency_rejected(built):
    t, env, before, dist = built
    record = t.finish(before, dist)
    del record['environment']['installed_distributions']['pydivert']
    t.write_json(dist / t.RECORD, record)
    with pytest.raises(ValueError, match='environment'):
        t.verify(dist)
