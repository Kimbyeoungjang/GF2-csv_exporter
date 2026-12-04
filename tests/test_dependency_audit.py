from pathlib import Path
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT / 'packaging/dependency_audit.py'))
lock = runpy.run_path(str(ROOT / 'packaging/dependency_lock.py'))['load'](ROOT)


def test_all_locked_packages():
    def fetch(queries):
        assert len(queries) == len(lock) == 13
        assert {q['package']['name']: q['version'] for q in queries} == {n: p['version'] for n, p in lock.items()}
        assert all(q['package']['ecosystem'] == 'PyPI' for q in queries)
        return {'results': [{} for q in queries]}
    report = m['audit'](lock, fetch)
    assert report['status'] == 'no-matches'
    m['require_clear'](report)
    assert all(report['packages'][n]['sha256'] == e['sha256'] for n, e in lock.items())


def test_paginated_findings():
    calls = []
    def fetch(queries):
        calls.append(queries)
        if len(calls) == 1:
            return {'results': [{'next_page_token': 'page2'}] + [{} for q in queries[1:]]}
        assert len(queries) == 1 and queries[0] == {**calls[0][0], 'page_token': 'page2'}
        return {'results': [{'vulns': [{'id': 'PYSEC-TEST-1'}, {'id': 'PYSEC-TEST-1'}]}]}
    report = m['audit'](lock, fetch)
    assert report['status'] == 'findings'
    assert report['packages'][sorted(lock)[0]]['advisory_ids'] == ['PYSEC-TEST-1']
    with pytest.raises(ValueError, match='advisory matches'):
        m['require_clear'](report)


@pytest.mark.parametrize('bad',[None, {}, {'results': []}, {'results': 'invalid'}, {'results': [None]*13},
    {'results': [{'error':'failed'}]*13}, {'results': [{'vulns': None}]*13},
    {'results': [{'vulns': [{}]}]*13}, {'results': [{'next_page_token': ''}]*13},
    {'results': [{'next_page_token': 'repeat'}]*13}])
def test_invalid_or_incomplete_response(bad):
    with pytest.raises(ValueError):
        m['audit'](lock, lambda queries: bad)


def test_network_failure():
    def fetch(queries):
        raise OSError('network unavailable')
    with pytest.raises(OSError):
        m['audit'](lock, fetch)


def test_release_gate(monkeypatch):
    def fail(scope):
        assert scope == lock
        raise OSError('unavailable')
    monkeypatch.setitem(m['release_gate'].__globals__, 'audit', fail)
    m['release_gate']('1.6.1-RC25', lock)
    with pytest.raises(OSError):
        m['release_gate']('1.6.1', lock)


def test_no_cached_bypass(monkeypatch):
    monkeypatch.setitem(m['release_gate'].__globals__, 'audit', lambda scope: {'status':'findings','packages':{}})
    with pytest.raises(ValueError):
        m['release_gate']('1.6.1', lock)
    monkeypatch.setitem(m['release_gate'].__globals__, 'audit', lambda scope: {'status':'no-matches','packages':{}})
    m['release_gate']('1.6.1', lock)


def test_duplicate_response_keys():
    with pytest.raises(ValueError):
        m['unique_keys']([('results', []), ('results', [])])
