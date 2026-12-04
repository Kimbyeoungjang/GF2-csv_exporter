"""Developer-only live OSV audit of the exact reviewed PyPI wheel lock.
Not a native-library audit, malware scan, or proof of absence of vulnerabilities.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import runpy
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
URL = 'https://api.osv.dev/v1/querybatch'
MAX_BYTES = 4 * 1024 * 1024
MAX_PAGES = 16


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('OSV redirect refused')


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate OSV response key')
        result[key] = value
    return result


def query(queries):
    request = urllib.request.Request(URL, data=json.dumps({'queries': queries}).encode('utf-8'),
                                     headers={'Content-Type': 'application/json', 'Accept': 'application/json'}, method='POST')
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as response:
        if response.status != 200 or response.geturl() != URL or response.headers.get_content_type() != 'application/json':
            raise ValueError('Unexpected OSV response')
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('OSV response exceeds size limit')
    return json.loads(data, object_pairs_hook=unique_keys)


def audit(lock, fetch=None):
    if not lock:
        raise ValueError('Empty dependency audit scope')
    if fetch is None:
        fetch = query
    packages = {name: {**entry, 'advisory_ids': []} for name, entry in sorted(lock.items())}
    pending = {name: None for name in packages}
    seen_tokens = {name: set() for name in packages}
    for _ in range(MAX_PAGES):
        if not pending:
            break
        queries = []
        for name, token in pending.items():
            item = {'package': {'name': name, 'ecosystem': 'PyPI'}, 'version': packages[name]['version']}
            if token is not None:
                item['page_token'] = token
            queries.append(item)
        data = fetch(queries)
        if not isinstance(data, dict) or set(data) != {'results'} or not isinstance(data['results'], list) or len(data['results']) != len(queries):
            raise ValueError('Incomplete or invalid OSV batch response')
        next_pending = {}
        for name, result in zip(pending, data['results']):
            if not isinstance(result, dict) or set(result) - {'vulns', 'next_page_token'}:
                raise ValueError('Invalid OSV package response')
            vulns = result.get('vulns', [])
            if not isinstance(vulns, list):
                raise ValueError('Invalid OSV advisory list')
            for vuln in vulns:
                if not isinstance(vuln, dict) or not isinstance(vuln.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}', vuln['id']):
                    raise ValueError('Invalid OSV advisory identifier')
                packages[name]['advisory_ids'].append(vuln['id'])
            if 'next_page_token' in result:
                token = result['next_page_token']
                if not isinstance(token, str) or not token or len(token) > 8192 or token in seen_tokens[name]:
                    raise ValueError('Invalid or repeated OSV page token')
                seen_tokens[name].add(token)
                next_pending[name] = token
        pending = next_pending
    if pending:
        raise ValueError('OSV pagination limit exceeded')
    for package in packages.values():
        package['advisory_ids'] = sorted(set(package['advisory_ids']))
    return {'schema': 1, 'source': URL, 'checked_utc': datetime.now(timezone.utc).isoformat(),
            'scope': 'locked PyPI wheels only', 'packages': packages,
            'status': 'findings' if any(p['advisory_ids'] for p in packages.values()) else 'no-matches'}


def require_clear(report):
    if report['status'] != 'no-matches' or any(p['advisory_ids'] for p in report['packages'].values()):
        raise ValueError('OSV advisory matches require dependency review before stable release')


def release_gate(version, lock):
    # Never use a cached or hand-edited report to authorize stable packaging.
    if '-RC' not in version:
        require_clear(audit(lock))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        lock = runpy.run_path(str(ROOT / 'packaging/dependency_lock.py'))['load'](ROOT)
        report = audit(lock)
        with args.output.open('x', encoding='utf-8') as f:
            json.dump(report, f, indent=2, sort_keys=True)
            f.write('\n')
        print('OSV:', report['status'], '; packages:', len(report['packages']))
        require_clear(report)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Dependency audit failed: {exc}\n')
