import json
from pathlib import Path
import runpy
import pytest

m = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'packaging/release_review.py'))

@pytest.fixture
def reviewed(tmp_path):
    p = tmp_path / 'NOTICE.txt'; p.write_text('Synthetic notice')
    files = {'THIRD_PARTY/NOTICE.txt': p}
    notices = m['notice_inventory'](files)
    record = {'version':'1.6.1','runtime':{'example.dll':{'sha256':'a'*64}},'native_inventory':{'example.dll':{'sha256':'a'*64,'machine':'x64','size':72}}}
    review = m['draft'](record, notices)
    for section in review['sections'].values():
        section.update(status='reviewed', notice_files=list(notices), obligations_and_evidence='Synthetic review evidence')
    review['native_security'].update(status='reviewed', provenance_and_advisory_evidence='Synthetic review evidence')
    for check in review['windows_validation'].values():
        check.update(status='passed', evidence='Synthetic Windows test evidence')
    return record, notices, review, tmp_path/'review.json', files


def test_valid_review(reviewed):
    record, notices, review, path, _ = reviewed
    path.write_text(json.dumps(review))
    m['verify'](path, record, notices)


def test_stable_requires_review(reviewed):
    record, notices, _, _, _ = reviewed
    with pytest.raises(ValueError, match='requires completed'): m['verify'](None, record, notices)
    m['verify'](None, {**record,'version':'1.6.1-RC24'}, notices)

@pytest.mark.parametrize('change',['pending','missing_section','unknown_notice','no_evidence','build','notice','version','duplicate_refs','extra_key','duplicate_key'])
def test_reject_review(reviewed, change):
    record, notices, review, path, files = reviewed
    section = review['sections']['python-openssl']
    if change=='pending': section['status']='pending'
    elif change=='missing_section': review['sections'].pop('psutil')
    elif change=='unknown_notice': section['notice_files']=['THIRD_PARTY/unknown.txt']
    elif change=='no_evidence': section['obligations_and_evidence']=' '
    elif change=='build': record['runtime']['example.dll']['sha256']='b'*64
    elif change=='notice': next(iter(files.values())).write_text('Changed'); notices=m['notice_inventory'](files)
    elif change=='version': record['version']='1.6.2'
    elif change=='duplicate_refs': section['notice_files']*=2
    elif change=='extra_key': review['unreviewed']=True
    raw=json.dumps(review)
    if change=='duplicate_key': raw=raw[:-1]+', "schema": 1}'
    path.write_text(raw)
    with pytest.raises(ValueError): m['verify'](path,record,notices)

@pytest.mark.parametrize('raw',[b'',b' \n',b'\x00binary'])
def test_invalid_notice(tmp_path,raw):
    p=tmp_path/'NOTICE.txt';p.write_bytes(raw)
    with pytest.raises(ValueError):m['notice_inventory']({'THIRD_PARTY/NOTICE.txt':p})


def test_draft_is_not_approval(reviewed):
    record,notices,_,path,_=reviewed
    path.write_text(json.dumps(m['draft'](record,notices)))
    with pytest.raises(ValueError,match='Incomplete redistribution review'):m['verify'](path,record,notices)
