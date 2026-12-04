import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from gfl2_packet_csv import ipc, helper
from gfl2_packet_csv.helper_process import HelperProcess
from gfl2_packet_csv.session_lock import SessionLock, owner_alive


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(tmp_path))
    root = ipc.ipc_root()
    token = 'a' * 32
    event = ipc.event_path_for(token)
    ipc.prepare_event(event)
    control = ipc.control_path_for(token)
    lease = root / ('b' * 32 + '.owner.lock')
    lease.touch()
    return event, control, lease


def test_valid_session_and_ipc(paths):
    event, control, lease = paths
    ipc.validate_session_paths(event, control, lease)
    writer = ipc.IpcEventWriter(event)
    writer.emit('start', text='한글')
    offset, events = ipc.read_events(event, 0)
    assert offset == event.stat().st_size
    assert events == [{'type': 'start', 'text': '한글'}]
    ipc.write_control(control, 'cancel')
    assert ipc.read_control(control) == 'cancel'


@pytest.mark.parametrize('kind', ['wrong_root', 'wrong_token', 'wrong_name', 'missing_lease', 'wrong_lease'])
def test_invalid_session(paths, tmp_path, kind):
    event, control, lease = paths
    if kind == 'wrong_root': event = tmp_path / event.name
    if kind == 'wrong_token': control = control.with_name('c'*32 + '.control')
    if kind == 'wrong_name': event = event.with_name('other.events.jsonl')
    if kind == 'missing_lease': lease = None
    if kind == 'wrong_lease': lease = lease.with_name('gui.lock')
    with pytest.raises(OSError): ipc.validate_session_paths(event, control, lease)


@pytest.mark.parametrize('kind', ['symlink', 'hardlink'])
def test_link_rejected_for_event_control_and_lock(paths, tmp_path, kind):
    event, control, lease = paths
    target = tmp_path / 'target.txt'; target.write_text('cancel')
    lease.unlink()
    event.unlink()
    for path in paths:
        try:
            if kind == 'symlink': path.symlink_to(target)
            else: os.link(target, path)
        except OSError: pytest.skip('links unavailable')
    with pytest.raises(OSError): ipc.IpcEventWriter(event).emit('start')
    with pytest.raises(OSError): ipc.read_events(event, 0)
    with pytest.raises(OSError): ipc.write_control(control, 'terminate')
    assert ipc.read_control(control) == ''
    assert not owner_alive(lease)
    with pytest.raises(OSError):
        with SessionLock(lease): pass
    assert target.read_text() == 'cancel'


def test_root_link_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(tmp_path))
    target = tmp_path / 'target'; target.mkdir()
    try: (tmp_path / 'gfl2-packet-csv-ipc').symlink_to(target, target_is_directory=True)
    except OSError: pytest.skip('links unavailable')
    with pytest.raises(OSError): ipc.ipc_root()


def test_special_file_rejected(paths):
    event, _, _ = paths
    if not hasattr(os, 'mkfifo'): pytest.skip('FIFO unavailable')
    event.unlink()
    os.mkfifo(event)
    with pytest.raises(OSError): ipc.IpcEventWriter(event).emit('start')


@pytest.mark.parametrize('payload', ['bad', 'cancel' + ' '*100, 'terminate\nleave_game'])
def test_invalid_control(paths, payload):
    _, control, _ = paths
    control.write_text(payload)
    assert ipc.read_control(control) == ''
    with pytest.raises(ValueError): ipc.write_control(control, payload)


def test_owner_lock_lifetime(paths):
    _, _, lease = paths
    assert not owner_alive(lease)
    with SessionLock(lease): assert owner_alive(lease)
    assert not owner_alive(lease)


def test_helper_rejects_invalid_paths_before_writing(paths, tmp_path, monkeypatch):
    _, control, lease = paths
    target = tmp_path / 'target'; target.write_text('untouched')
    run = Mock(); monkeypatch.setattr(helper, 'run_helper', run)
    assert helper.main(['--output', str(tmp_path), '--bundle-dir', str(tmp_path),
                        '--event-file', str(target), '--control-file', str(control),
                        '--owner-lease', str(lease)]) == 12
    run.assert_not_called(); assert target.read_text() == 'untouched'


def test_helper_valid_session_dispatch(paths, tmp_path, monkeypatch):
    event, control, lease = paths
    run = Mock(return_value=0); monkeypatch.setattr(helper, 'run_helper', run)
    assert helper.main(['--output', str(tmp_path), '--bundle-dir', str(tmp_path),
                        '--event-file', str(event), '--control-file', str(control),
                        '--owner-lease', str(lease)]) == 0
    run.assert_called_once()


@pytest.mark.parametrize('kind', ['relative', 'wrong_name', 'symlink', 'hardlink'])
def test_helper_rejects_unsafe_executable(tmp_path, kind):
    p = tmp_path / 'windows-packet-capture.exe'
    target = tmp_path / 'other.exe'; target.write_bytes(b'fake')
    if kind == 'relative': p = Path(p.name)
    elif kind == 'wrong_name': p = target
    else:
        try:
            if kind == 'symlink': p.symlink_to(target)
            else: os.link(target, p)
        except OSError: pytest.skip('links unavailable')
    with pytest.raises(OSError): HelperProcess.launch(p, '')
