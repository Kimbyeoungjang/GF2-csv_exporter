import json
from pathlib import Path
import pytest
from gfl2_packet_csv import reference_sync as sync

FIXTURES=Path(__file__).parent/'fixtures'

def prepare(tmp_path):
    root=tmp_path/'site/api/v1'; prefix=root/'exporter-reference'; root.mkdir(parents=True)
    seed=sync.SEED_INDEX; e=json.loads(seed.read_bytes())
    target=prefix/e['reference_sha256']; target.mkdir(parents=True)
    (root/'manifest.json').write_bytes((FIXTURES/'manifest.json').read_bytes())
    (prefix/'approval.json').write_bytes((FIXTURES/'approval.json').read_bytes())
    (prefix/'latest.json').write_bytes(seed.read_bytes())
    (target/'reference_data.json').write_bytes(seed.read_bytes())
    (target/e['file']).write_bytes((seed.parent/e['file']).read_bytes())
    return root,e

def test_manifest_uses_approved_not_old_index(tmp_path):
    root,e=prepare(tmp_path)
    result=sync.refresh(tmp_path,local_index=root/'manifest.json',get=lambda *a:pytest.fail('network'))
    assert result.identity==e['reference_sha256'] and result.status=='developer-local'
    assert not (tmp_path/'reference_data').exists()

@pytest.mark.parametrize('name',['latest.json','approval.json'])
def test_manifest_rejects_mismatch(tmp_path,name):
    root,e=prepare(tmp_path); p=root/'exporter-reference'/name; d=json.loads(p.read_bytes());d['reference_sha256']='f'*64;p.write_text(json.dumps(d))
    with pytest.raises(ValueError):sync.refresh(tmp_path,local_index=root/'manifest.json',get=lambda *a:pytest.fail('network'))
    assert not (tmp_path/'reference_test_data').exists()


def test_local_archive_only_manifest(tmp_path):
    from test_reference_sync import _archive_manifest
    root, e = prepare(tmp_path)
    p = root / 'manifest.json'
    p.write_bytes(_archive_manifest(p.read_bytes()))
    result = sync.refresh(tmp_path, local_index=p, get=lambda *a:pytest.fail('network'))
    assert result.identity == e['reference_sha256'] and result.status == 'developer-local'
