from types import SimpleNamespace
from unittest.mock import Mock
import shutil
import sys
import pytest
from gfl2_packet_csv import reference_sync as sync
from gfl2_packet_csv.activity_log import safe_activity_text
from gfl2_packet_csv.reference_data import load_index
from test_gui_lifecycle import methods
from test_reference_sync import api, configure, offline


def test_legacy_active_migrates_without_deleting(tmp_path):
    entry = sync._read_entry(sync.SEED_INDEX)
    cache = tmp_path / 'reference_data'
    old = sync._legacy_version_path(cache, entry)
    old.parent.mkdir(parents=True)
    shutil.copyfile(sync.SEED_INDEX, old)
    shutil.copyfile(sync.SEED_INDEX.parent / entry['file'], old.parent / entry['file'])
    (cache / 'active.json').write_bytes(sync._encoded(entry))
    offline(tmp_path)
    selected = sync.refresh(tmp_path)
    assert selected.index == sync._version_path(cache, entry)
    assert old.exists() and (old.parent / entry['file']).exists()
    assert load_index(selected.index).sha256 == entry['reference_sha256']
    assert len(str(old)) > len(str(selected.index))


def test_windows_path_length_budget():
    from pathlib import PureWindowsPath
    cache = PureWindowsPath(r'D:\gfl\GFL2-Packet-CSV-Exporter-v1.6.2-win64\reference_data')
    entry = sync._read_entry(sync.SEED_INDEX)
    old = sync._legacy_version_path(cache, entry).parent / entry['file']
    new = sync._version_path(cache, entry).parent / 'pack.zip'
    assert len(str(old)) >= 260 > len(str(new))
    assert len(str(old)) - len(str(new)) > 130


def test_activation_permission_failure_is_private(tmp_path, monkeypatch, api):
    entry, _, _, get = api
    offline(tmp_path)
    old = sync.refresh(tmp_path)
    configure(tmp_path)
    exc = PermissionError(13, 'private file path'); exc.winerror = 5
    def fail(*args):
        raise exc
    monkeypatch.setattr(sync, '_atomic', fail)
    result = sync.refresh(tmp_path, get=get)
    assert result.index == old.index and result.failure_code == 'io-error'
    assert result.failure_detail == 'stage=activate winerror=5 errno=13'
    line = '[참조 데이터] 갱신 실패 원인: 파일 입출력 오류 · ' + result.failure_detail
    assert safe_activity_text(line + '\nprivate file path') == line + '\n'


def test_replace_retries_only_bounded_windows_conflicts(monkeypatch):
    exc = PermissionError(13, 'private'); exc.winerror = 32
    replace = Mock(side_effect=[exc, exc, None])
    monkeypatch.setattr(sync.os, 'replace', replace)
    monkeypatch.setattr(sync.time, 'sleep', Mock())
    sync._replace('source', 'target')
    assert replace.call_count == 3
    replace.side_effect = exc
    replace.reset_mock()
    with pytest.raises(PermissionError):
        sync._replace('source', 'target')
    assert replace.call_count == 5


def window(busy=False):
    return SimpleNamespace(_closing=False, _manual_update_check=False,
        _update_check_started=True, _capture_active=busy, _reference_checking=False,
        _helper_process=None, _pending_release=None, update_btn=Mock(),
        status_label=Mock(), _download_update=Mock())


def update_methods(available=True, frozen=True):
    return methods('_handle_update_result', '_resume_pending_update',
        sys=SimpleNamespace(frozen=frozen), automatic_update_available=lambda r:available,
        is_newer_version=lambda a,b:True, __version__='1.6.2')


def test_verified_release_autoinstalls_without_dialog():
    env = update_methods(); w = window(); release = SimpleNamespace(version='1.6.4')
    env['_handle_update_result'](w, release)
    w._download_update.assert_called_once_with(release)
    env['QMessageBox'].assert_not_called()


def test_busy_capture_defers_until_helper_exits():
    env = update_methods(); w = window(True); release = SimpleNamespace(version='1.6.4')
    env['_handle_update_result'](w, release)
    assert w._pending_release is release
    w._download_update.assert_not_called()
    w._capture_active = False; w._helper_process = object()
    env['_resume_pending_update'](w)
    w._download_update.assert_not_called()
    w._helper_process = None
    env['_resume_pending_update'](w)
    w._download_update.assert_called_once_with(release)
    assert w._pending_release is None


@pytest.mark.parametrize('available,frozen', [(False,True),(True,False)])
def test_unverified_or_source_build_never_autoinstalls(available,frozen):
    env = update_methods(available, frozen); w = window()
    env['_handle_update_result'](w, SimpleNamespace(version='1.6.4'))
    w._download_update.assert_not_called()


def test_packaging_manifests_keep_privilege_split_and_long_paths():
    from pathlib import Path
    from xml.etree import ElementTree as ET
    root = Path(__file__).resolve().parents[1] / 'packaging'
    for name, level in [('packet', 'asInvoker'), ('helper', 'requireAdministrator')]:
        tree = ET.parse(root / (name + '.manifest'))
        assert tree.find('.//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel').get('level') == level
        assert tree.find('.//{http://schemas.microsoft.com/SMI/2016/WindowsSettings}longPathAware').text == 'true'
        assert f'"{name}.manifest"' in (root / (name + '.spec')).read_text()


def test_short_api_alias_and_legacy_compatibility(tmp_path, api, monkeypatch):
    import json
    from pathlib import Path
    import runpy
    from test_reference_sync import BASE
    entry, files, _, get = api
    site = tmp_path / 'site'
    for url, raw in files.items():
        dest = site / 'api/v1' / url.removeprefix(BASE + '/')
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    manifest = json.loads(files[BASE + '/manifest.json'])
    (site / 'latest.json').write_text(json.dumps({'data_version':manifest['data_version'], 'exporter_reference':manifest['exporter_reference']}))
    module = runpy.run_path(str(Path(__file__).parents[1] / 'packaging/compact_api_reference.py'))
    rel = module['compact_api'](site)
    assert module['compact_api'](site) == rel
    assert (site / 'api/v1/exporter-reference' / entry['reference_sha256'] / entry['file']).exists()
    for p in (site / 'api/v1').rglob('*'):
        if p.is_file():
            files[BASE + '/' + p.relative_to(site / 'api/v1').as_posix()] = p.read_bytes()
    root = tmp_path / 'client'; root.mkdir(); configure(root)
    monkeypatch.setattr(sync, 'SEED_INDEX', tmp_path / 'missing')
    result = sync.refresh(root, get=get)
    assert result.status == 'updated'
    assert sync._read_entry(result.index)['file'] == 'pack.zip'
    assert load_index(result.index).sha256 == entry['reference_sha256']
    assert api[2][-1] == BASE + '/' + rel + 'pack.zip'


def test_canonical_compact_api_without_legacy_paths(tmp_path, api, monkeypatch):
    import json
    from test_reference_sync import BASE
    entry, files, calls, get = api
    prefix = BASE + '/exporter-reference/'
    manifest = json.loads(files[BASE + '/manifest.json'])
    table = manifest['source_table_version']
    relative = f'table/{table}/{entry["sha256"][:16]}/'
    path = 'exporter-reference/' + relative
    new_entry = {**entry, 'file': 'pack.zip'}
    manifest['exporter_reference']['compact_path'] = path
    manifest['exporter_reference_packs'] = {entry['reference_sha256']:path}
    files[BASE+'/manifest.json'] = json.dumps(manifest).encode()
    files[prefix+'latest.json'] = json.dumps(new_entry).encode()
    files[prefix+relative+'reference_data.json'] = json.dumps(new_entry).encode()
    files[prefix+relative+'pack.zip'] = files.pop(prefix+entry['reference_sha256']+'/'+entry['file'])
    files.pop(prefix+entry['reference_sha256']+'/reference_data.json')
    root=tmp_path/'client';root.mkdir();configure(root)
    monkeypatch.setattr(sync,'SEED_INDEX',tmp_path/'missing')
    result=sync.refresh(root,get=get)
    assert result.status=='updated'
    assert load_index(result.index).sha256==entry['reference_sha256']
    assert not any(prefix+entry['reference_sha256']+'/' in url for url in calls)
