import importlib.util
import json
import runpy
import tomllib
from pathlib import Path
import pytest
from gfl2_packet_csv import __version__, update_check
ROOT = Path(__file__).resolve().parents[1]
identity = runpy.run_path(str(ROOT / 'packaging/release_identity.py'))['release_version']

def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'packaging' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

@pytest.mark.parametrize('version', ['1.6.1-RC15', '1.6.1'])
def test_release_identity_accepts_consistent_rc_and_final(tmp_path, version):
    p = tmp_path / 'src/gfl2_packet_csv'
    p.mkdir(parents=True)
    (p / '__init__.py').write_text(f'__version__ = "{version}"\n')
    (tmp_path / 'pyproject.toml').write_text(f'[project]\nversion = "{version}"\n')
    (tmp_path / 'start_packet_csv_exporter.bat').write_text(f'set "APP_VERSION={version}"\n')
    assert identity(tmp_path) == version
    (tmp_path / 'pyproject.toml').write_text('[project]\nversion = "1.6.0"\n')
    with pytest.raises(ValueError, match='pyproject'):
        identity(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(f'[project]\nversion = "{version}"\n')
    (tmp_path / 'start_packet_csv_exporter.bat').write_text('set "APP_VERSION=1.6.0"\n')
    with pytest.raises(ValueError, match='startup script'):
        identity(tmp_path)

def test_binary_name_matches_updater(monkeypatch):
    tool = load_tool('package_release')
    assert tool.NAME == f'GFL2-Packet-CSV-Exporter-v{__version__}-win64.zip'
    url = 'https://github.com/example/project/releases/download/v' + __version__ + '/' + tool.NAME
    payload = dict(tag_name='v'+__version__, html_url='https://github.com/example/project/releases', assets=[dict(name=tool.NAME, browser_download_url=url, size=123)])
    import io
    monkeypatch.setattr(update_check.urllib.request, 'urlopen', lambda *a, **kw: io.BytesIO(json.dumps(payload).encode()))
    assert update_check.fetch_latest_release('example/project').asset_url == url

def test_offline_metadata_uses_release_identity(tmp_path):
    dest = tmp_path / 'offline'
    load_tool('build_offline_import').generate(dest)
    assert tomllib.loads((dest / 'pyproject.toml').read_text())['project']['version'] == __version__
    assert f'__version__ = "{__version__}"' in (dest / 'src/gf2_account_import/__init__.py').read_text()
    assert f'Exporter {__version__}' in (dest / 'README.md').read_text()
