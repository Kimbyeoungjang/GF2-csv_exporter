import json
from pathlib import Path
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT/'packaging/dependency_lock.py'))


def fixture_report():
    lock = m['load'](ROOT)
    data = {'version':'1','install':[
        {'metadata':{'name':n,'version':e['version']},'download_info':{'url':f'https://files.pythonhosted.org/packages/{n}.whl','archive_info':{'hashes':{'sha256':e['sha256']}}},'is_direct':False,'is_yanked':False}
        for n,e in lock.items()]}
    return lock,data


def test_lock_report(tmp_path):
    expected,data=fixture_report();p=tmp_path/'report.json';p.write_text(json.dumps(data))
    assert len(expected)==13
    assert m['report'](p,expected)==expected


@pytest.mark.parametrize('change',['hash','version','missing','duplicate','origin','yanked','direct','http','sdist'])
def test_report_rejection(tmp_path,change):
    expected,data=fixture_report();e=data['install'][0]
    if change=='hash':e['download_info']['archive_info']['hashes']['sha256']='0'*64
    elif change=='version':e['metadata']['version']='99'
    elif change=='missing':data['install'].pop()
    elif change=='duplicate':data['install'].append(e)
    elif change=='origin':e['download_info']['url']='https://example.invalid/pkg.whl'
    elif change=='yanked':e['is_yanked']=True
    elif change=='direct':e['is_direct']=True
    elif change=='http':e['download_info']['url']='http://files.pythonhosted.org/pkg.whl'
    elif change=='sdist':e['download_info']['url']='https://files.pythonhosted.org/pkg.tar.gz'
    p=tmp_path/'report.json';p.write_text(json.dumps(data))
    with pytest.raises(ValueError):m['report'](p,expected)


@pytest.mark.parametrize('change',['extra','missing','version','evidence'])
def test_installed_rejection(change):
    expected=m['load'](ROOT); evidence=dict(expected)
    packages={n:{'version':e['version']} for n,e in expected.items()}
    packages[m['APP']]={'version':'1.6.1rc23'}
    m['validate'](packages,evidence,expected,'1.6.1-RC23')
    if change=='extra':packages['unknown']={'version':'1'}
    elif change=='missing':packages.pop('pip')
    elif change=='version':packages['pip']['version']='0'
    else:evidence.pop('pip')
    with pytest.raises(ValueError):m['validate'](packages,evidence,expected,'1.6.1-RC23')


def test_stable_release_hold():
    expected=m['load'](ROOT)
    m['require_stable_qt']('1.6.1-RC23',expected)
    m['require_stable_qt']('1.6.1',expected)
    for name in ('pyside6-essentials','shiboken6'):
        expected[name] = {**expected[name], 'version':'6.12.0'}
    with pytest.raises(ValueError,match='Stable release blocked'):m['require_stable_qt']('1.6.1',expected)


@pytest.mark.parametrize('change', ['mismatch', 'missing', 'invalid'])
def test_stable_qt_rejects_inconsistent_lock(change):
    expected=m['load'](ROOT)
    if change=='mismatch': expected['shiboken6']['version']='6.12.2'
    elif change=='missing': expected.pop('shiboken6')
    else: expected['shiboken6']['version']='invalid'
    with pytest.raises(ValueError,match='Stable release blocked'):m['require_stable_qt']('1.6.1',expected)


def test_batch_hash_gate():
    s=(ROOT/'packaging/build_windows.py').read_text()
    assert "'venv', '--clear', venv" in s and "'--require-hashes', '--force-reinstall'" in s
    assert 'windows-build-lock.txt' in s and '--upgrade' not in s
