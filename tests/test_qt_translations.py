from pathlib import Path
import runpy
import pytest
from test_build_inventory import built

ROOT = Path(__file__).resolve().parents[1]
PROFILE = runpy.run_path(str(ROOT / 'packaging/qt_runtime_profile.py'))

@pytest.mark.parametrize('name', ['qt_en.qm', 'qt_ko.qm', 'qtbase_en.qm', 'qtbase_ko.qm', 'qt_help_en.qm', 'qt_help_ko.qm'])
def test_supported_catalogs(name):
    assert not PROFILE['omitted']('PySide6/translations/' + name)
    assert not PROFILE['omitted']('_internal\\PYSIDE6\\TRANSLATIONS\\' + name.upper())

@pytest.mark.parametrize('name', ['qt_ja.qm', 'qtbase_zh_CN.qm', 'qt_help_pt_BR.qm', 'qt_de.qm', 'qtbase_uk.qm', 'qt_fr.qm'])
def test_other_catalogs(name):
    assert PROFILE['omitted']('PySide6/translations/' + name)
    assert PROFILE['omitted']('_internal\\PYSIDE6\\TRANSLATIONS\\' + name.upper())

@pytest.mark.parametrize('name', ['gfl2_packet_csv/static_tables/doll_ja.csv', 'other/translations/qt_ja.qm', 'PySide6/translations/LICENSE.txt', 'PySide6/other/qt_ja.qm', 'PySide6/translations/README.md'])
def test_unrelated_data(name):
    assert not PROFILE['omitted'](name)


def test_toc_filter():
    ko = ('PySide6/translations/qtbase_ko.qm', 'source1', 'DATA')
    ja = ('PySide6/translations/qtbase_ja.qm', 'source2', 'DATA')
    en = ('PySide6/translations/qt_en.qm', 'source3', 'DATA')
    assert PROFILE['filter_toc']([ko, ja, en]) == [ko, en]


def test_finish_rejects_foreign_translation(built):
    t, env, before, dist = built
    f = dist / '_internal/PySide6/translations/qtbase_ja.qm'
    f.parent.mkdir(parents=True)
    f.write_bytes(b'catalog')
    with pytest.raises(ValueError, match='excluded Qt runtime'):
        t.finish(before, dist)
    assert not (dist / t.RECORD).exists()


def test_verify_rejects_recorded_foreign_translation(built):
    t, env, before, dist = built
    record = t.finish(before, dist)
    f = dist / '_internal/PySide6/translations/qtbase_ja.qm'
    f.parent.mkdir(parents=True)
    f.write_bytes(b'catalog')
    record['runtime'][f.relative_to(dist).as_posix()] = {'size': f.stat().st_size, 'sha256': t.sha(f)}
    t.write_json(dist / t.RECORD, record)
    with pytest.raises(ValueError, match='excluded Qt runtime'):
        t.verify(dist)
