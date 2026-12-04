"""Add a compact, backward-compatible reference alias to an offline API site.
Run on the API generator's output BEFORE building the offline data package.
No network access, no Git push. Keep the legacy approved archive unchanged.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from gfl2_packet_csv.reference_data import parse_index, load_index
from gfl2_packet_csv.reference_sync import _approved, _atomic, _encoded, _io_path


def compact_api(site):
    site = _io_path(site)
    api = site / 'api/v1'
    def get(url, limit):
        path = api / url.removeprefix('local/')
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('metadata limit')
        return raw
    manifest_path = api / 'manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    ref = manifest['exporter_reference']
    # Validate current approval through the same checks as the consumer.
    _, entry, _ = _approved('local', get)
    if manifest.get('exporter_reference_packs') is not None:
        relative = ref['compact_path']
        if load_index(api / relative / 'reference_data.json').sha256 != entry['reference_sha256']:
            raise ValueError('reference identity mismatch')
        return relative  # API 2.28 already emits the canonical compact layout.
    table = manifest['source_table_version']
    if not isinstance(table, str) or not re.fullmatch(r'[0-9]{1,16}', table):
        raise ValueError('invalid table version')
    legacy = api / 'exporter-reference' / entry['reference_sha256']
    if load_index(legacy / 'reference_data.json').sha256 != entry['reference_sha256']:
        raise ValueError('reference identity mismatch')
    raw = (legacy / entry['file']).read_bytes()
    if len(raw) != entry['bytes'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError('reference pack mismatch')
    rel = f'exporter-reference/table/{table}/{entry["sha256"][:16]}/'
    target = api / rel
    alias = {**entry, 'file': 'pack.zip'}
    index = target / 'reference_data.json'
    if target.exists():
        if (parse_index(index.read_bytes()) != alias or
                load_index(index).sha256 != entry['reference_sha256']):
            raise ValueError('compact archive collision or corruption')
    else:
        _atomic(target / 'pack.zip', raw)
        _atomic(index, _encoded(alias))
        load_index(index)
    latest_path = site / 'latest.json'
    latest = json.loads(latest_path.read_bytes())
    if (latest.get('data_version') != manifest.get('data_version') or
            latest.get('exporter_reference', {}).get('reference_sha256') != entry['reference_sha256']):
        raise ValueError('site latest mismatch')
    ref['compact_path'] = rel
    latest['exporter_reference']['compact_path'] = rel
    _atomic(manifest_path, _encoded(manifest))
    _atomic(latest_path, _encoded(latest))
    return rel


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site', type=Path, help='root containing latest.json and api/v1')
    print(compact_api(parser.parse_args().site))
