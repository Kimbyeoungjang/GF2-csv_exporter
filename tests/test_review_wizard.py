import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[1]
wizard = runpy.run_path(str(ROOT/'packaging/review_wizard.py'))
review = runpy.run_path(str(ROOT/'packaging/release_review.py'))


def fixture(tmp_path):
    record = {'version':'1.6.1', 'native_inventory':{}}
    notices = {'THIRD_PARTY/license.txt':{'size':3,'sha256':'a'*64}}
    path = tmp_path/'review.json'
    path.write_text(json.dumps(review['draft'](record, notices)))
    return path, record, notices


def test_blanket_yes_does_not_approve(tmp_path):
    path, record, notices = fixture(tmp_path)
    answers = iter(['YES','YES','Q'])
    assert not wizard['guide'](path, record, notices, review, lambda _: next(answers))
    assert json.loads(path.read_text()) == review['draft'](record, notices)


def test_partial_evidence_survives_defer(tmp_path):
    path, record, notices = fixture(tmp_path)
    answers = iter(['YES','Synthetic test: license and obligations inspected','1','Q'])
    assert not wizard['guide'](path, record, notices, review, lambda _: next(answers))
    data = json.loads(path.read_text())
    assert data['sections']['python-openssl']['status'] == 'reviewed'
    assert data['sections']['qt-pyside-shiboken']['status'] == 'pending'
    answers = iter(['Q'])
    assert not wizard['guide'](path, record, notices, review, lambda _: next(answers))
    assert json.loads(path.read_text()) == data


def test_complete_explicit_evidence(tmp_path):
    path, record, notices = fixture(tmp_path)
    answers = iter(['YES','Synthetic evidence','1']*6 + ['YES','Synthetic evidence']*8)
    assert wizard['guide'](path, record, notices, review, lambda _: next(answers))
    review['verify'](path, record, notices)


def test_invalid_notice_selection_not_approved(tmp_path):
    path, record, notices = fixture(tmp_path)
    answers = iter(['YES','Synthetic evidence','2','Q'])
    assert not wizard['guide'](path, record, notices, review, lambda _: next(answers))
    assert json.loads(path.read_text()) == review['draft'](record, notices)
