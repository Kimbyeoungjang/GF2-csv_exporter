import runpy
from pathlib import Path
from types import SimpleNamespace
import pytest

policy = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'packaging/build_inventory.py'))
version = policy['openssl_runtime_version']
validate = policy['validate_security_versions']

@pytest.mark.parametrize('patch', [9, 10, 255])
def test_stable_runtime(patch):
    result = version(f'OpenSSL 3.5.{patch} 29 Sep 2026', (3, 5, 0, patch, 0), 0x30500000 | (patch << 4))
    assert result == f'3.5.{patch}'
    validate('3.14.10', result)

@pytest.mark.parametrize('minor,patch', [(0, 15), (5, 8), (6, 1)])
def test_old_or_unreviewed_runtime(minor, patch):
    result = version(f'OpenSSL 3.{minor}.{patch} 29 Sep 2026', (3, minor, 0, patch, 0), 0x30000000 | (minor << 20) | (patch << 4))
    with pytest.raises(ValueError):
        validate('3.14.10', result)

@pytest.mark.parametrize('text,info,number', [
    ('OpenSSL 3.5.9-dev 29 Sep 2026', (3,5,0,9,0), 0x30500090),
    ('LibreSSL 3.5.9 29 Sep 2026', (3,5,0,9,0), 0x30500090),
    ('OpenSSL 3.5.9 29 Sep 2026', (3,5,0,8,0), 0x30500090),
    ('OpenSSL 3.5.9 29 Sep 2026', (3,5,0,9,0), 0x30500080),
    ('OpenSSL 3.5.9 29 Sep 2026', (3,5,9), 0x30500090),
    ('OpenSSL 3.5.9 29 Sep 2026', (3,5,0,9,1), 0x30500091),
])
def test_reject_inconsistent_or_prerelease(text,info,number):
    with pytest.raises(ValueError):
        version(text,info,number)


def test_actual_user_preflight_regression(monkeypatch):
    f = policy['preflight']
    g = f.__globals__
    monkeypatch.setitem(g, 'sys', SimpleNamespace(platform='win32', maxsize=2**63-1, implementation=SimpleNamespace(name='cpython'), version_info=SimpleNamespace(releaselevel='final')))
    monkeypatch.setitem(g, 'platform', SimpleNamespace(machine=lambda:'AMD64', python_version=lambda:'3.14.10'))
    monkeypatch.setitem(g, 'sysconfig', SimpleNamespace(get_config_var=lambda _:0))
    monkeypatch.setitem(g, 'ssl', SimpleNamespace(OPENSSL_VERSION='OpenSSL 3.5.9 29 Sep 2026', OPENSSL_VERSION_INFO=(3,5,0,9,0), OPENSSL_VERSION_NUMBER=0x30500090))
    assert f() == ('3.14.10','3.5.9')
