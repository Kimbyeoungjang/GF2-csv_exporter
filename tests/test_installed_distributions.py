"""Exercise real importlib.metadata discovery, not mocked distributions."""
import importlib.metadata as metadata
import runpy
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


def inventory():
    return runpy.run_path(str(ROOT / 'packaging/build_inventory.py'))


def dist(parent, folder, name='gfl2-packet-csv-exporter', version='1.6.1rc19'):
    path = parent / folder
    path.mkdir(parents=True)
    filename = 'PKG-INFO' if folder.endswith('.egg-info') else 'METADATA'
    (path / filename).write_text(f'Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nLicense-Expression: GPL-3.0-only\n', encoding='utf-8')


def test_editable_source_metadata_not_counted(tmp_path, monkeypatch):
    site, src = tmp_path / 'site-packages', tmp_path / 'src'
    dist(site, 'gfl2_packet_csv_exporter-1.6.1rc19.dist-info')
    dist(src, 'gfl2_packet_csv_exporter.egg-info')
    monkeypatch.setattr(sys, 'path', [str(site), str(src)])
    # Reproduce the actual old all-search-path discovery issue.
    assert len(list(metadata.distributions())) == 2
    result = inventory()['installed_inventory']([site, site])
    assert list(result) == ['gfl2-packet-csv-exporter']
    assert result['gfl2-packet-csv-exporter']['version'] == '1.6.1rc19'


@pytest.mark.parametrize('version', ['1.6.1rc19', '1.6.1rc18'])
def test_real_duplicate_install_still_rejected(tmp_path, version):
    dist(tmp_path, 'gfl2_packet_csv_exporter-1.6.1rc19.dist-info')
    dist(tmp_path, 'gfl2_packet_csv_exporter.egg-info', version=version)
    with pytest.raises(ValueError, match='Duplicate installed distribution'):
        inventory()['installed_inventory']([tmp_path])


def test_distinct_install_paths_and_normalized_names(tmp_path):
    pure, plat = tmp_path / 'pure', tmp_path / 'plat'
    dist(pure, 'psutil-7.dist-info', 'psutil', '7')
    dist(plat, 'pydivert-3.dist-info', 'PyDivert', '3')
    assert set(inventory()['installed_inventory']([pure, plat])) == {'psutil', 'pydivert'}


def test_build_installs_noneditable_and_clears_inherited_paths():
    driver = (ROOT / 'packaging/build_windows.py').read_text(encoding='utf-8')
    assert "'install', '--no-index', '--no-deps', '--no-build-isolation', '.'" in driver
    assert "'-e'" not in driver
    assert "'PYTHONNOUSERSITE': '1'" in driver
    assert "[str(exe), '-I'" in driver
