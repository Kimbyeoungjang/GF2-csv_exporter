"""Exercise real GUI method bodies without requiring Qt/Windows."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import shutil
import pytest
from gfl2_packet_csv.account_export_scope import ACCOUNT_LABELS

ROOT = Path(__file__).resolve().parents[1]

def methods(*names, **extra):
    tree = ast.parse((ROOT / 'src/gfl2_packet_csv/gui.py').read_text(encoding='utf-8'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'PacketExporterWindow')
    from gfl2_packet_csv.ipc import ipc_error_label
    env = dict(ipc_error_label=ipc_error_label, Path=Path, QMessageBox=Mock(), shutil=shutil, ACCOUNT_LABELS=ACCOUNT_LABELS, **extra)
    exec(compile(ast.Module(body=[n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[]), 'gui-methods', 'exec'), env)
    return env


def test_close_during_update_is_ignored():
    env = methods('closeEvent')
    w = SimpleNamespace(_updating=True, _closing=False, status_label=Mock())
    event = Mock()
    env['closeEvent'](w, event)
    event.ignore.assert_called_once()
    assert '업데이트 준비 중' in w.status_label.setText.call_args.args[0]
    assert not w._closing


def test_capture_preparation_error_restores_retry(tmp_path):
    env = methods('_reference_ready', '_discard_unstarted_capture')
    event = tmp_path / 'session.events'; event.write_text('temporary')
    backup = tmp_path / 'backup.zip'; backup.write_bytes(b'preserve')
    w = SimpleNamespace(_closing=False, _reference_checking=True, _update_check_started=False,
                        _capture_active=False, _helper_process=None, _event_path=event,
                        _control_path=tmp_path/'session.control',
                        _begin_capture=Mock(side_effect=PermissionError('denied')))
    w._discard_unstarted_capture = lambda: env['_discard_unstarted_capture'](w)
    for name in ('start_button', 'update_btn', 'save_debug_checkbox', 'local_reference_button', 'status_label', 'activity_log'):
        setattr(w,name,Mock())
    env['_reference_ready'](w, SimpleNamespace(index='ref', identity='hash'))
    assert not w._reference_checking and w._event_path is None and w._control_path is None
    assert not event.exists() and backup.read_bytes() == b'preserve'
    w.start_button.setEnabled.assert_called_once_with(True)
    assert '캡처 준비 실패' in w.status_label.setText.call_args.args[0]


def test_capture_preparation_does_not_discard_live_helper():
    env = methods('_reference_ready')
    w = Mock(_closing=False, _reference_checking=True, _update_check_started=False, _capture_active=True)
    w._begin_capture.side_effect = OSError('unexpected')
    with pytest.raises(OSError):
        env['_reference_ready'](w, SimpleNamespace(index='ref', identity='hash'))
    w._discard_unstarted_capture.assert_not_called()


def test_failed_installer_launch_cleans_only_stage(tmp_path):
    from contextlib import nullcontext
    stage = tmp_path / 'stage'; stage.mkdir(); (stage/'payload').write_text('new')
    recovery = tmp_path/'recovery.zip'; recovery.write_bytes(b'old')
    launch = Mock(side_effect=OSError('failed'))
    env = methods('_download_finished', capture_lock=nullcontext, launch_staged_update=launch, _application_root=lambda:tmp_path)
    w = Mock(_updating=True)
    env['_download_finished'](w, (SimpleNamespace(work_dir=stage),None))
    assert not stage.exists() and recovery.read_bytes() == b'old'
    assert not w._updating
    w.start_button.setEnabled.assert_called_once_with(True)
    assert '업데이트 실패' in w.status_label.setText.call_args.args[0]


def test_section_count_default(tmp_path):
    from test_helper_process import fake_window
    w = fake_window(tmp_path/'events')
    w._handle_helper_event({'type':'account_section','label':'데이터','completed':13})
    assert '13/13종' in w.activity_log.append.call_args.args[0]


def test_successful_installer_launch_allows_quit(tmp_path):
    from contextlib import nullcontext
    launch = Mock()
    app = Mock()
    env = methods('_download_finished', capture_lock=nullcontext, launch_staged_update=launch,
                  _application_root=lambda:tmp_path, QApplication=SimpleNamespace(instance=lambda:app))
    w = Mock(_updating=True, _closing=False)
    env['_download_finished'](w, (SimpleNamespace(work_dir=tmp_path),None))
    assert not w._updating and w._closing
    launch.assert_called_once()
    app.quit.assert_called_once()
