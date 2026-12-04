import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from gfl2_packet_csv import update_engine as engine


@pytest.fixture
def staged(tmp_path):
    work = tmp_path / 'work'
    payload = work / 'payload'
    payload.mkdir(parents=True)
    archive = work / 'release.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        runtime = {engine.EXECUTABLE: b'gui', engine.HELPER: b'helper', '_internal/runtime.dll': b'dll'}
        for name, data in runtime.items():
            z.writestr(name, data)
        for name in engine.RELEASE_DOCS:
            if name == 'BUILD_INFO.json':
                z.writestr(name, json.dumps({'schema': 1, 'version': '1.6.1', 'runtime': {n: {'size': len(d), 'sha256': hashlib.sha256(d).hexdigest()} for n,d in runtime.items()}}))
            else:
                z.writestr(name, b'test release document')
        z.writestr('THIRD_PARTY/NOTICE.txt', b'test notice')
    inventory = engine._safe_extract(archive, payload, progress=lambda _: None)
    return engine.StagedUpdate(work, payload, payload_inventory=inventory)


def test_exact_inventory(staged):
    engine._verify_staged_payload(staged)
    assert dict((name, (size, digest)) for name, size, digest in staged.payload_inventory)[engine.HELPER] == (6, hashlib.sha256(b'helper').hexdigest())


@pytest.mark.parametrize('change', ['same_size', 'different_size', 'missing', 'extra', 'empty_dir', 'symlink', 'directory_link'])
def test_staging_changes_rejected(staged, tmp_path, change):
    target = staged.stage_dir / '_internal/runtime.dll'
    if change == 'same_size':
        target.write_bytes(b'bad')
    elif change == 'different_size':
        target.write_bytes(b'bad longer')
    elif change == 'missing':
        target.unlink()
    elif change == 'extra':
        (target.parent / 'extra.dll').write_bytes(b'x')
    elif change == 'empty_dir':
        (target.parent / 'empty').mkdir()
    elif change == 'symlink':
        target.unlink()
        other = tmp_path / 'other'; other.write_bytes(b'dll')
        target.symlink_to(other)
    else:
        other = tmp_path / 'other'; target.parent.rename(other)
        target.parent.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError):
        engine._verify_staged_payload(staged)


def test_missing_inventory_rejected(staged):
    with pytest.raises(ValueError):
        engine._verify_staged_payload(engine.StagedUpdate(staged.work_dir, staged.stage_dir))


def test_environment_excludes_untrusted_search_paths(monkeypatch, tmp_path):
    monkeypatch.setenv('Path', 'untrusted')
    monkeypatch.setenv('PSModulePath', 'untrusted')
    monkeypatch.setenv('_PYI_APPLICATION_HOME_DIR', 'untrusted')
    exe = tmp_path / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = engine._installer_environment(exe)
    assert 'Path' not in env and 'untrusted' not in env['PATH']
    assert env['PSModulePath'] == str(exe.parent / 'Modules')
    assert '_PYI_APPLICATION_HOME_DIR' not in env
    assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'


def test_system_powershell_uses_api(monkeypatch, tmp_path):
    system = tmp_path / 'System32'
    exe = system / 'WindowsPowerShell/v1.0/powershell.exe'
    exe.parent.mkdir(parents=True); exe.touch()
    def get_dir(buf, size):
        buf.value = str(system)
        return len(buf.value)
    monkeypatch.setattr(engine.ctypes, 'WinDLL', lambda *a, **k: SimpleNamespace(GetSystemDirectoryW=get_dir), raising=False)
    assert engine._system_powershell() == exe
    exe.unlink()
    with pytest.raises(OSError):
        engine._system_powershell()


def test_recovery_preserves_inventory(staged, tmp_path):
    app = tmp_path / 'app'; app.mkdir()
    for name in (engine.EXECUTABLE, engine.HELPER):
        (app/name).write_bytes(b'old')
    (app/'_internal').mkdir(); (app/'_internal/runtime.dll').write_bytes(b'old')
    recovered = engine.prepare_recovery(staged, app)
    assert recovered.payload_inventory == staged.payload_inventory
    assert recovered.recovery_path.is_file()


def test_launch_uses_absolute_system_executable(staged, monkeypatch, tmp_path):
    app = tmp_path/'app'; app.mkdir()
    recovery = app/engine.RECOVERY_NAME; recovery.touch()
    staged = engine.StagedUpdate(staged.work_dir, staged.stage_dir, recovery, staged.payload_inventory)
    exe = tmp_path/'System32/WindowsPowerShell/v1.0/powershell.exe'
    popen = Mock()
    # Replace module references rather than global os.name (affects pathlib on Linux).
    monkeypatch.setattr(engine, 'os', SimpleNamespace(name='nt', getpid=lambda:123, environ={}, pathsep=';'))
    monkeypatch.setattr(engine, 'sys', SimpleNamespace(frozen=True))
    monkeypatch.setattr(engine, '_system_powershell', lambda:exe)
    monkeypatch.setattr(engine.subprocess, 'Popen', popen)
    engine.launch_staged_update(staged, app)
    args, kwargs = popen.call_args
    assert args[0][0] == str(exe)
    assert kwargs['cwd'] == str(exe.parents[2])
    assert kwargs['env']['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    # Do not overwrite any existing installer script.
    with pytest.raises(FileExistsError):
        engine.launch_staged_update(staged, app)
    assert popen.call_count == 1
