"""IPC path and Windows open-policy tests (native calls mocked off Windows)."""
import ctypes
import os
import stat
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from gfl2_packet_csv import ipc
from gfl2_packet_csv.helper_process import HelperProcess


@pytest.mark.parametrize('flags,expected', [
    (os.O_RDONLY, (0x80000000, 3)),
    (os.O_WRONLY | os.O_APPEND | os.O_CREAT, (0x40000000, 4)),
    (os.O_RDWR | os.O_CREAT, (0xC0000000, 4)),
    (os.O_RDWR | os.O_CREAT | os.O_EXCL, (0xC0000000, 1)),
])
def test_windows_open_disposition(flags, expected):
    assert ipc._windows_open_parameters(flags) == expected


@pytest.mark.parametrize('flags', [os.O_WRONLY | os.O_TRUNC, os.O_EXCL, os.O_APPEND, os.O_WRONLY | os.O_RDWR])
def test_reject_destructive_or_invalid_flags(tmp_path, flags):
    p = tmp_path / 'event'; p.write_bytes(b'preserve')
    with pytest.raises(ValueError):
        with ipc.open_ipc_fd(p, flags): pytest.fail('unexpected descriptor')
    assert p.read_bytes() == b'preserve'


def fake_kernel(monkeypatch, *, attributes=0x80, file_type=1, info_ok=True, conversion_ok=True):
    kernel = Mock()
    kernel.CreateFileW.return_value = 123
    kernel.GetFileType.return_value = file_type
    def fill(handle, info_class, pointer, size):
        assert info_class == 9
        pointer._obj.attributes = attributes
        return info_ok
    kernel.GetFileInformationByHandleEx.side_effect = fill
    monkeypatch.setattr(ctypes, 'WinDLL', Mock(return_value=kernel), raising=False)
    monkeypatch.setattr(ctypes, 'WinError', lambda code: OSError(code, 'mock'), raising=False)
    monkeypatch.setattr(ctypes, 'get_last_error', lambda: 5, raising=False)
    for name, value in [('O_BINARY', 0x8000), ('O_NOINHERIT', 0x80)]:
        if not hasattr(os, name): monkeypatch.setattr(os, name, value, raising=False)
    convert = Mock(return_value=42)
    if not conversion_ok: convert.side_effect = OSError('conversion failed')
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(open_osfhandle=convert))
    return kernel, convert


def test_windows_no_follow_non_delete_sharing_and_ownership_transfer(tmp_path, monkeypatch):
    kernel, convert = fake_kernel(monkeypatch)
    p = tmp_path / 'event'
    assert ipc._open_windows_fd(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND) == 42
    kernel.CreateFileW.assert_called_once_with(str(p), 0x40000000, 3, None, 4, 0x00200080, None)
    convert.assert_called_once_with(123, os.O_BINARY | os.O_NOINHERIT | os.O_APPEND)
    kernel.CloseHandle.assert_not_called()


@pytest.mark.parametrize('kwargs', [dict(attributes=0x400), dict(attributes=0x10), dict(file_type=3), dict(info_ok=False), dict(conversion_ok=False)])
def test_windows_reject_handle_and_close_on_error(tmp_path, monkeypatch, kwargs):
    kernel, convert = fake_kernel(monkeypatch, **kwargs)
    with pytest.raises(OSError): ipc._open_windows_fd(tmp_path / 'event', os.O_RDONLY)
    kernel.CloseHandle.assert_called_once_with(123)
    if kwargs.get('conversion_ok', True): convert.assert_not_called()


def test_windows_invalid_handle_does_not_close(tmp_path, monkeypatch):
    kernel, convert = fake_kernel(monkeypatch)
    kernel.CreateFileW.return_value = ctypes.c_void_p(-1).value
    with pytest.raises(OSError): ipc._open_windows_fd(tmp_path / 'event', os.O_RDONLY)
    kernel.CloseHandle.assert_not_called(); convert.assert_not_called()


def test_linked_ancestor_rejected_for_root_and_helper(tmp_path, monkeypatch):
    target = tmp_path / 'target'; target.mkdir(); sub = target / 'sub'; sub.mkdir()
    alias = tmp_path / 'alias'
    try: alias.symlink_to(target, target_is_directory=True)
    except OSError: pytest.skip('links unavailable')
    (sub / 'windows-packet-capture.exe').touch()
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(alias / 'sub'))
    with pytest.raises(OSError): ipc.ipc_root()
    assert not (sub / 'gfl2-packet-csv-ipc').exists()
    with pytest.raises(OSError): HelperProcess.launch(alias / 'sub' / 'windows-packet-capture.exe', '')
    with pytest.raises(OSError): ipc.IpcEventWriter(alias / 'sub' / 'event')
    with pytest.raises(OSError): ipc.write_control(alias / 'sub' / 'control', 'cancel')


def test_new_root_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(tmp_path))
    root = ipc.ipc_root()
    if os.name != 'nt': assert stat.S_IMODE(root.stat().st_mode) & 0o077 == 0
    assert ipc.ipc_root() == root


def test_stale_cleanup_does_not_remove_hardlink(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(tmp_path))
    root = ipc.ipc_root()
    target = tmp_path / 'target'; target.write_bytes(b'preserve')
    linked = root / ('a' * 32 + '.control')
    try: os.link(target, linked)
    except OSError: pytest.skip('hardlinks unavailable')
    old = root / ('b' * 32 + '.control'); old.touch()
    os.utime(target, (1, 1)); os.utime(old, (1, 1))
    assert ipc.cleanup_stale_ipc(max_age_seconds=60) == 1
    assert linked.exists() and target.read_bytes() == b'preserve' and not old.exists()


def test_replaced_identity_never_yields_descriptor(tmp_path, monkeypatch):
    p = tmp_path / 'event'; p.write_bytes(b'old')
    replacement = tmp_path / 'replacement'; replacement.write_bytes(b'new')
    real_open = ipc._open_native_fd
    def changed(path, flags):
        replacement.replace(path)
        return real_open(path, flags)
    monkeypatch.setattr(ipc, '_open_native_fd', changed)
    with pytest.raises(OSError):
        with ipc.open_ipc_fd(p, os.O_WRONLY | os.O_APPEND): pytest.fail('identity mismatch')
    assert p.read_bytes() == b'new'


def test_control_reader_delete_sharing_only(tmp_path, monkeypatch):
    kernel, _ = fake_kernel(monkeypatch)
    p = tmp_path / 'x.control'
    ipc._open_windows_fd(p, os.O_RDONLY, share_delete=True)
    kernel.CreateFileW.assert_called_once_with(str(p), 0x80000000, 7, None, 3, 0x00200080, None)
    lock = tmp_path / 'gui.lock'; lock.touch()
    with pytest.raises(ValueError):
        with ipc.open_ipc_fd(lock, os.O_RDONLY, share_delete=True): pass


def test_control_replace_retries_only_transient_windows_errors(tmp_path, monkeypatch):
    path = tmp_path / 'x.control'
    ipc.write_control(path, 'cancel')
    real = os.replace
    calls = []
    def replace(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            exc = PermissionError('private path'); exc.winerror = 32
            raise exc
        real(src, dst)
    monkeypatch.setattr(os, 'replace', replace)
    monkeypatch.setattr(ipc.time, 'sleep', lambda _: None)
    ipc.write_control(path, 'terminate')
    assert len(calls) == 3 and ipc.read_control(path) == 'terminate'
    assert list(tmp_path.iterdir()) == [path]


def test_gui_event_created_exclusively_and_reused(tmp_path):
    path = tmp_path / 'x.events.jsonl'
    ipc.prepare_event(path)
    before = path.stat()
    ipc.IpcEventWriter(path, create=False).emit('helper_started')
    assert os.path.samestat(before, path.stat())
    with pytest.raises(FileExistsError): ipc.prepare_event(path)
    assert ipc.read_events(path, 0)[1] == [{'type': 'helper_started'}]


def test_safe_ipc_codes_no_private_paths():
    from gfl2_packet_csv.activity_log import safe_activity_text
    exc = PermissionError(13, 'PRIVATE', r'C:\Users\PRIVATE'); exc.winerror = 32
    label = ipc.ipc_error_label(exc, 'read')
    assert label == '[IPC 오류] read: PermissionError winerror=32 errno=13'
    assert safe_activity_text(label) == label + '\n'
    assert 'PRIVATE' not in safe_activity_text(label + ' PRIVATE')


def test_helper_cannot_recreate_missing_gui_event(tmp_path):
    path = tmp_path / 'x.events.jsonl'
    with pytest.raises(FileNotFoundError):
        ipc.IpcEventWriter(path, create=False).emit('start')
    assert not path.exists()
