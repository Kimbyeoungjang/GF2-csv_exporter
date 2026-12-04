from pathlib import Path
import os
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = runpy.run_path(str(ROOT/'packaging/build_windows.py'))
INVENTORY = runpy.run_path(str(ROOT/'packaging/build_inventory.py'))


@pytest.fixture
def source(tmp_path):
    root = tmp_path / 'source'
    root.mkdir()
    for folder in ('src', 'packaging'):
        (root / folder).mkdir()
    for name in ('pyproject.toml', 'build_exe.bat', 'start_packet_csv_exporter.bat', 'LICENSE'):
        (root / name).touch()
    return root


def test_clean_tree(source):
    DRIVER['guard'](source)
    (source / 'dist').mkdir()
    (source / 'dist' / 'unrelated.txt').write_text('preserve')
    DRIVER['guard'](source)


@pytest.mark.parametrize('name', ['src', 'packaging', '.venv-build', 'build', 'helper-dist', 'helper-build', 'dist', 'dist/GFL2-Packet-CSV-Exporter'])
def test_linked_build_path(source, tmp_path, name):
    outside = tmp_path / 'outside'
    outside.mkdir()
    target = source / name
    if target.is_dir():
        target.rmdir()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='link or reparse'):
        DRIVER['guard'](source)


def test_nested_link(source, tmp_path):
    path = source / 'helper-build'
    path.mkdir()
    (path / 'nested').symlink_to(tmp_path / 'missing')
    with pytest.raises(ValueError, match='link or reparse'):
        DRIVER['guard'](source)


def test_linked_parent(source, tmp_path):
    alias = tmp_path / 'alias'
    alias.symlink_to(source, target_is_directory=True)
    with pytest.raises(ValueError, match='link or reparse'):
        DRIVER['guard'](alias)


def test_hard_link(source, tmp_path):
    outside = tmp_path / 'other'
    outside.touch()
    os.link(outside, source / 'src' / 'bad.py')
    with pytest.raises(ValueError, match='Hard-linked'):
        DRIVER['guard'](source)


def test_environment_allowlist(tmp_path):
    poison = dict.fromkeys(['Path', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PIP_INDEX_URL',
                           'PIP_TRUSTED_HOST', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH',
                           'PYINSTALLER_CONFIG_DIR', 'TEMP', 'TMP', 'HTTP_PROXY', 'SSL_CERT_FILE',
                           'REQUESTS_CA_BUNDLE', 'COMSPEC', 'SYSTEMROOT'], 'untrusted')
    poison['UserProfile'] = 'profile'
    windows, base, venv, scratch = [tmp_path / n for n in ('windows', 'base', 'venv', 'scratch')]
    env = DRIVER['build_env'](poison, windows=windows, base=base, venv=venv, scratch=scratch)
    assert 'untrusted' not in env.values()
    assert env['USERPROFILE'] == 'profile'
    assert env['PATH'].split(os.pathsep) == list(map(str, (venv/'Scripts',base,windows/'System32',windows)))
    assert env['PIP_CONFIG_FILE'] == os.devnull
    assert env['TEMP'] == env['TMP'] == str(scratch/'temp')
    assert env['PYINSTALLER_CONFIG_DIR'] == str(scratch/'pyinstaller')
    env = DRIVER['build_env'](poison, windows=windows, base=base, venv=None, scratch=scratch)
    assert str(venv/'Scripts') not in env['PATH']


def test_record_ignores_predictable_temp(tmp_path):
    p = tmp_path / 'record.json'
    other = tmp_path / 'other'
    other.write_text('preserve')
    p.with_suffix('.json.tmp').symlink_to(other)
    INVENTORY['write_json'](p, {'a': 1})
    assert other.read_text() == 'preserve'
    assert p.with_suffix('.json.tmp').is_symlink()
    assert not list(tmp_path.glob('.build-record-*'))


def test_record_rejects_link_destination(tmp_path):
    p = tmp_path / 'record.json'
    other = tmp_path / 'other'
    other.write_text('preserve')
    p.symlink_to(other)
    with pytest.raises(ValueError, match='Link'):
        INVENTORY['write_json'](p, {'a': 1})
    assert other.read_text() == 'preserve'


def test_record_failure_preserves_original(tmp_path, monkeypatch):
    p = tmp_path / 'record.json'
    p.write_text('old')
    def fail(*args):
        raise OSError('synthetic')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        INVENTORY['write_json'](p, {'a': 1})
    assert p.read_text() == 'old'
    assert not list(tmp_path.glob('.build-record-*'))


def test_driver_commands_and_outputs(source, monkeypatch, tmp_path):
    import subprocess
    from types import SimpleNamespace
    env_globals = DRIVER['build'].__globals__
    base = tmp_path / 'cpython'
    base.mkdir()
    base_python = base / 'python.exe'
    fake_sys = SimpleNamespace(platform='win32', prefix=str(base), base_prefix=str(base),
                               flags=SimpleNamespace(isolated=1), executable=str(base_python))
    monkeypatch.setitem(env_globals, 'sys', fake_sys)
    monkeypatch.setitem(env_globals, 'windows_directory', lambda: tmp_path / 'windows')
    calls = []
    dist = source / 'dist' / DRIVER['DIST_NAME']
    dist.mkdir(parents=True)
    (dist / 'stale.txt').touch()
    (dist.parent / 'unrelated.txt').write_text('keep')
    venv = source / '.venv-build'
    venv.mkdir()
    (venv / 'stale.txt').touch()
    def fake_run(args, *, cwd, env, check):
        assert cwd == source and check and args[1] == '-I'
        calls.append((args, dict(env)))
        if 'venv' in args:
            assert not venv.exists()
            venv.mkdir()
        if 'PyInstaller' in args:
            if args[-1].endswith('helper.spec'):
                (source / 'helper-dist').mkdir()
                (source / 'helper-dist' / 'windows-packet-capture.exe').write_bytes(b'helper')
            else:
                assert not dist.exists()
                dist.mkdir()
                (dist / (DRIVER['DIST_NAME'] + '.exe')).write_bytes(b'gui')
    monkeypatch.setattr(subprocess, 'run', fake_run)
    DRIVER['build'](source)
    assert len(calls) == 11
    assert calls[0][0][0] == calls[1][0][0] == str(base_python)
    assert all(args[0] == str(venv/'Scripts/python.exe') for args, _ in calls[2:])
    assert str(venv/'Scripts') not in calls[0][1]['PATH']
    assert all(str(venv/'Scripts') in env['PATH'] for _, env in calls[2:])
    assert calls[-1][0][-3] == 'finish'
    assert (dist/'windows-packet-capture.exe').read_bytes() == b'helper'
    assert (dist.parent/'unrelated.txt').read_text() == 'keep'
    assert not (source/'.gf2-build.lock').exists()
    assert not list(source.glob('.gf2-build-*/'))


def test_driver_rejects_existing_lock(source, monkeypatch, tmp_path):
    from types import SimpleNamespace
    fake_sys = SimpleNamespace(platform='win32', prefix='base', base_prefix='base',
                               flags=SimpleNamespace(isolated=1), executable='python.exe')
    monkeypatch.setitem(DRIVER['build'].__globals__, 'sys', fake_sys)
    lock = source/'.gf2-build.lock'
    lock.write_text('another builder')
    with pytest.raises(FileExistsError):
        DRIVER['build'](source)
    assert lock.read_text() == 'another builder'
