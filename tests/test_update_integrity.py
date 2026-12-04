import hashlib
import io
import json
import zipfile
from dataclasses import replace
import pytest
from gfl2_packet_csv import update_check, update_engine as engine


def release(data=b'example'):
    return update_check.ReleaseInfo('1.6.1', 'v1.6.1', 'https://github.com/example/project/releases',
        engine.RELEASE_PREFIX + 'v1.6.1/GFL2-Packet-CSV-Exporter-v1.6.1-win64.zip',
        len(data), 'sha256:' + hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize('changes', [
    {'asset_digest': ''}, {'asset_digest': 'sha256:bad'}, {'asset_size': 0},
    {'asset_size': True}, {'asset_size': engine.MAX_DOWNLOAD_BYTES+1},
    {'tag_name': 'v1.6.0'}, {'version': '1.6.0'},
    {'asset_url': engine.RELEASE_PREFIX+'v1.6.0/GFL2-Packet-CSV-Exporter-v1.6.1-win64.zip'},
    {'asset_url': engine.RELEASE_PREFIX+'v1.6.1/GFL2-Packet-CSV-Exporter-v1.6.0-win64.zip'},
    {'asset_url': 'https://github.com/example/project/releases/download/v1.6.1/GFL2-Packet-CSV-Exporter-v1.6.1-win64.zip'},
])
def test_invalid_release_stops_before_download(tmp_path, monkeypatch, changes):
    bad = replace(release(), **changes)
    assert not engine.automatic_update_available(bad)
    monkeypatch.setattr(engine.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('unexpected download'))
    with pytest.raises(ValueError):
        engine.download_and_stage(bad, tmp_path, progress=lambda _: None)
    assert list(tmp_path.iterdir()) == []


def archive():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        runtime = {engine.EXECUTABLE: b'MZ synthetic gui', engine.HELPER: b'MZ synthetic helper', '_internal/runtime.dll': b'synthetic runtime'}
        for name, data in runtime.items():
            z.writestr(name, data)
        for name in engine.RELEASE_DOCS:
            if name == 'BUILD_INFO.json':
                z.writestr(name, json.dumps({'schema': 1, 'version': '1.6.1', 'runtime': {n: {'size': len(d), 'sha256': hashlib.sha256(d).hexdigest()} for n,d in runtime.items()}}))
            else:
                z.writestr(name, b'test release document')
        z.writestr('THIRD_PARTY/NOTICE.txt', b'test notice')
    return buf.getvalue()


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.headers = {'Content-Length': str(len(data))}
        self.url = url
    def geturl(self):
        return self.url


@pytest.mark.parametrize('case', ['valid', 'wrong_digest', 'wrong_size', 'http_redirect'])
def test_download_integrity(tmp_path, monkeypatch, case):
    data = archive()
    info = release(data)
    assert engine.automatic_update_available(info)
    if case == 'wrong_digest':
        info = replace(info, asset_digest='sha256:'+'0'*64)
    if case == 'wrong_size':
        info = replace(info, asset_size=len(data)+1)
    url = 'http://example.invalid/archive' if case == 'http_redirect' else 'https://example.invalid/archive'
    monkeypatch.setattr(engine.urllib.request, 'urlopen', lambda *a, **k: Response(data, url))
    app = tmp_path/'app'
    app.mkdir()
    original = app/engine.EXECUTABLE
    original.write_bytes(b'old application')
    if case == 'valid':
        staged = engine.download_and_stage(info, app, progress=lambda _: None)
        assert (staged.stage_dir/engine.EXECUTABLE).read_bytes() == b'MZ synthetic gui'
    else:
        with pytest.raises(ValueError):
            engine.download_and_stage(info, app, progress=lambda _: None)
        assert set(tmp_path.iterdir()) == {app}
    assert original.read_bytes() == b'old application'


def test_release_page_derived_from_requested_repository(monkeypatch):
    payload = {'tag_name':'v1.6.1', 'html_url':'https://example.invalid/not-a-release'}
    monkeypatch.setattr(update_check.urllib.request, 'urlopen', lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    info = update_check.fetch_latest_release('example/project')
    assert info.page_url == 'https://github.com/example/project/releases/tag/v1.6.1'
    assert not engine.automatic_update_available(info)
