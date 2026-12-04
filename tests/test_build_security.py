import runpy
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[1]
policy = runpy.run_path(str(ROOT / 'packaging/build_inventory.py'))

@pytest.mark.parametrize('py,tls', [('3.13.1','3.0.15'), ('3.14.9','3.5.9'), ('3.14.10','3.0.22'), ('3.14.10','3.5.8'), ('3.14.10','3.6.1'), ('3.15.0','3.5.9'), ('3.14.10rc1','3.5.9'), ('3.14.10',None)])
def test_reject_insecure_or_unreviewed_versions(py,tls):
    with pytest.raises(ValueError):
        policy['validate_security_versions'](py,tls)

@pytest.mark.parametrize('py,tls', [('3.14.10','3.5.9'), ('3.14.11','3.5.10')])
def test_supported_version_floor(py,tls):
    policy['validate_security_versions'](py,tls)

def test_batch_checks_before_pip_and_no_old_fallback():
    batch = (ROOT/'build_exe.bat').read_text()
    text = (ROOT/'packaging/build_windows.py').read_text()
    assert 'py -3.14 -I' in batch and 'build_release.py' in batch
    assert "'build_windows.py'" in (ROOT/'packaging/build_release.py').read_text()
    assert text.index("run(base_python, inventory, 'preflight')") < text.index("run(python, '-m', 'pip'")
    assert 'py -3.13' not in batch
    assert "'--only-binary=:all:'" in text and "'--index-url', 'https://pypi.org/simple'" in text
    assert "'--no-index', '--no-deps', '--no-build-isolation', '.'" in text

@pytest.mark.parametrize('name', ['packet.spec','helper.spec'])
def test_exclude_pydivert_tests(name):
    text = (ROOT/'packaging'/name).read_text()
    assert 'filter_submodules=' in text and 'pydivert.tests' in text and 'exclude_datas=' in text
    compile(text,name,'exec')
