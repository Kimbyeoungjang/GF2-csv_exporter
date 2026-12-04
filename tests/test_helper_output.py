import json
import os
from pathlib import Path
from unittest.mock import Mock
import zipfile

import pytest
from gfl2_packet_csv import diagnostics, helper, ipc
from gfl2_packet_csv.helper_output import validate_frozen_output


@pytest.fixture
def layout(tmp_path):
    root = tmp_path / 'app'
    root.mkdir()
    output = root / 'gfl2_packet_backup'
    output.mkdir()
    exe = root / 'windows-packet-capture.exe'
    exe.touch()
    return exe, output, root


def test_frozen_release_layout(layout):
    validate_frozen_output(*layout)


def test_frozen_source_bin_layout(layout):
    exe, output, root = layout
    (root / 'bin').mkdir()
    validate_frozen_output(root / 'bin' / exe.name, output, root)


@pytest.mark.parametrize('kind', ['arbitrary_bundle', 'arbitrary_output', 'relative', 'missing', 'wrong_exe'])
def test_reject_nonstandard_layout(layout, kind):
    exe, output, root = layout
    if kind == 'arbitrary_bundle': root = root.parent
    elif kind == 'arbitrary_output': output = root
    elif kind == 'relative': exe = Path(exe.name)
    elif kind == 'missing': output.rmdir()
    else: exe = exe.with_name('other.exe')
    with pytest.raises(OSError): validate_frozen_output(exe, output, root)


@pytest.mark.parametrize('kind', ['directory', 'ancestor', 'child', 'hardlink'])
def test_reject_linked_output(layout, tmp_path, kind):
    exe, output, root = layout
    target = tmp_path / 'outside'
    target.mkdir()
    try:
        if kind == 'directory':
            output.rmdir(); output.symlink_to(target, target_is_directory=True)
        elif kind == 'ancestor':
            alias = tmp_path / 'alias'; alias.symlink_to(root, target_is_directory=True)
            exe, output, root = alias / exe.name, alias / output.name, alias
        else:
            source = target / 'private.txt'; source.write_text('untouched')
            if kind == 'child': (output / 'weapons.csv').symlink_to(source)
            else: os.link(source, output / 'weapons.csv')
    except OSError: pytest.skip('links unavailable')
    with pytest.raises(OSError): validate_frozen_output(exe, output, root)


def test_frozen_helper_rejects_output_before_dispatch(layout, tmp_path, monkeypatch):
    exe, output, root = layout
    monkeypatch.setattr(ipc.tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.setattr(helper.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(helper.sys, 'executable', str(exe))
    event = ipc.event_path_for('a'*32)
    ipc.prepare_event(event)
    control = ipc.control_path_for('a'*32)
    lease = ipc.ipc_root() / ('b'*32 + '.owner.lock'); lease.touch()
    run = Mock(); monkeypatch.setattr(helper, 'run_helper', run)
    assert helper.main(['--output', str(tmp_path), '--bundle-dir', str(root), '--event-file', str(event),
                        '--control-file', str(control), '--owner-lease', str(lease)]) == 13
    run.assert_not_called()
    assert ipc.read_events(event, 0)[1][0]['type'] == 'error'


def test_diagnostic_never_reads_or_removes_legacy_staging(tmp_path):
    legacy = tmp_path / 'debug_diagnostics'; legacy.mkdir()
    secret = legacy / 'matched_tcp_index.jsonl'; secret.write_text('SYNTHETIC_LEGACY_SECRET')
    recorder = diagnostics.SanitizedDebugRecorder(tmp_path)
    recorder.record_payload(11101, b'\x08\x01')
    recorder.finalize(reason='test')
    assert secret.read_text() == 'SYNTHETIC_LEGACY_SECRET'
    with zipfile.ZipFile(tmp_path / 'gfl2_packet_diagnostics.zip') as z:
        assert len(z.namelist()) == 4 and z.testzip() is None
        assert b'SYNTHETIC_LEGACY_SECRET' not in b''.join(z.read(n) for n in z.namelist())
        assert json.loads(z.read('game_payload_index.jsonl'))['payload_type'] == 11101


def test_diagnostic_preserves_previous_zip_on_failure(tmp_path, monkeypatch):
    bundle = tmp_path / 'gfl2_packet_diagnostics.zip'
    with zipfile.ZipFile(bundle, 'w') as z: z.writestr('previous', 'complete')
    old = bundle.read_bytes()
    recorder = diagnostics.SanitizedDebugRecorder(tmp_path)
    assert bundle.read_bytes() == old
    def fail(*args): raise OSError('synthetic failure')
    monkeypatch.setattr(recorder, '_write_jsonl', fail)
    with pytest.raises(OSError): recorder.finalize(reason='test')
    assert bundle.read_bytes() == old
    assert set(tmp_path.iterdir()) == {bundle}


def test_fixed_temp_file_not_used(tmp_path):
    fixed = tmp_path / 'gfl2_packet_diagnostics.zip.tmp'; fixed.write_text('untouched')
    recorder = diagnostics.SanitizedDebugRecorder(tmp_path)
    recorder.finalize(reason='test')
    assert fixed.read_text() == 'untouched'
    assert not (tmp_path / 'debug_diagnostics').exists()


def test_diagnostic_rejects_corrupt_archive_before_publication(tmp_path, monkeypatch):
    monkeypatch.setattr(zipfile.ZipFile, 'testzip', lambda self: 'game_payload_index.jsonl')
    recorder = diagnostics.SanitizedDebugRecorder(tmp_path)
    with pytest.raises(ValueError): recorder.finalize(reason='test')
    assert not list(tmp_path.iterdir())
