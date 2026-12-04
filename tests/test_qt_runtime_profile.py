from pathlib import Path
import runpy
import pytest
from test_build_inventory import built

ROOT = Path(__file__).resolve().parents[1]
PROFILE = runpy.run_path(str(ROOT / 'packaging/qt_runtime_profile.py'))


@pytest.mark.parametrize('name', sorted(PROFILE['OMIT']))
def test_omit_paths(name):
    assert PROFILE['omitted'](name)
    assert PROFILE['omitted']('_internal/' + name)
    assert PROFILE['omitted'](name.upper().replace('/', '\\'))


@pytest.mark.parametrize('name', [
    'PySide6/plugins/platforms/qwindows.dll',
    'PySide6/plugins/platforms/qoffscreen.dll',
    'PySide6/plugins/styles/qmodernwindowsstyle.dll',
    'PySide6/plugins/imageformats/qjpeg.dll',
    'PySide6/plugins/imageformats/qsvg.dll',
    'PySide6/plugins/imageformats/qgif.dll',
    'PySide6/plugins/imageformats/qwebp.dll',
    'PySide6/plugins/tls/qschannelbackend.dll',
    'other/opengl32sw.dll', 'pydivert/windivert_dll/WinDivert64.sys',
])
def test_keep_paths(name):
    assert not PROFILE['omitted'](name)


def test_toc_preserves_order_and_sources():
    keep = [('PySide6/plugins/platforms/qwindows.dll', 'source', 'BINARY'),
            ('other/qicns.dll', 'source2', 'DATA')]
    drop = ('PySide6/plugins/imageformats/qicns.dll', 'source3', 'BINARY')
    assert PROFILE['filter_toc']([keep[0], drop, keep[1]]) == keep


def test_inventory_rejects_reintroduced_file(built):
    t, env, before, dist = built
    file = dist / '_internal/PySide6/opengl32sw.dll'
    file.parent.mkdir()
    file.write_bytes(b'not a real PE')
    with pytest.raises(ValueError, match='excluded Qt runtime'):
        t.finish(before, dist)
    assert not (dist / t.RECORD).exists()


def test_verify_rejects_even_if_record_contains_excluded_file(built):
    t, env, before, dist = built
    record = t.finish(before, dist)
    file = dist / '_internal/PySide6/plugins/imageformats/qtiff.dll'
    file.parent.mkdir(parents=True)
    file.write_bytes(b'not a real PE')
    record['runtime'][file.relative_to(dist).as_posix()] = {'size': file.stat().st_size, 'sha256': t.sha(file)}
    t.write_json(dist / t.RECORD, record)
    with pytest.raises(ValueError, match='excluded Qt runtime'):
        t.verify(dist)
