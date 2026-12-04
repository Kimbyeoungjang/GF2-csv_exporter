"""Release review Windows evidence must match the exact build."""
import json
import pytest
from test_release_review import reviewed, m


def test_windows_draft_pending(reviewed):
    record, notices, _, path, _ = reviewed
    draft = m['draft'](record, notices)
    assert set(draft['windows_validation']) == set(m['WINDOWS_CHECKS'])
    assert all(v == {'status': 'pending', 'evidence': ''} for v in draft['windows_validation'].values())
    assert draft['schema'] == 2


@pytest.mark.parametrize('change', ['pending', 'failed', 'empty', 'nonstring', 'missing',
                                    'extra', 'shape', 'wrong_type', 'old_schema', 'no_checks'])
def test_windows_review_rejects_incomplete(reviewed, change):
    record, notices, review, path, _ = reviewed
    checks = review['windows_validation']
    key = 'update-success-and-rollback'
    if change == 'pending': checks[key]['status'] = 'pending'
    elif change == 'failed': checks[key]['status'] = 'failed'
    elif change == 'empty': checks[key]['evidence'] = '  '
    elif change == 'nonstring': checks[key]['evidence'] = True
    elif change == 'missing': checks.pop(key)
    elif change == 'extra': checks['unknown'] = checks[key]
    elif change == 'shape': checks[key]['unexpected'] = True
    elif change == 'wrong_type': review['windows_validation'] = []
    elif change == 'old_schema': review['schema'] = 1
    elif change == 'no_checks': review.pop('windows_validation')
    path.write_text(json.dumps(review))
    with pytest.raises(ValueError):
        m['verify'](path, record, notices)


def test_windows_review_is_build_bound(reviewed):
    record, notices, review, path, _ = reviewed
    path.write_text(json.dumps(review))
    m['verify'](path, record, notices)
    record['runtime']['example.dll']['sha256'] = 'b' * 64
    with pytest.raises(ValueError, match='does not match build'):
        m['verify'](path, record, notices)
