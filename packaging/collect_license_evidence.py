"""Collect local license evidence only. Run with the current build venv Python.
No network access, no execution of installed packages, no approval of licenses.
"""
import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path, PurePosixPath
import re
import sys
import sysconfig
import ssl
import zipfile

PACKAGES = {'altgraph', 'gfl2-packet-csv-exporter', 'packaging', 'pefile', 'pip',
    'psutil', 'pydivert', 'pyinstaller', 'pyinstaller-hooks-contrib',
    'pyside6-essentials', 'pywin32-ctypes', 'setuptools', 'shiboken6', 'wheel'}

def canon(name):
    return re.sub(r'[-_.]+', '-', name).lower()

def is_notice(name):
    return bool(re.fullmatch(r'(?:licen[cs]e|copying|copyright|notice|authors|third[_ -]?party(?:[_ -]?notices?)?)(?:[._ -].*)?', name, re.I))

def collect(output):
    if sys.prefix == sys.base_prefix:
        raise SystemExit('Use .venv-build/Scripts/python.exe, not system Python.')
    paths = sorted({str(Path(sysconfig.get_paths()[k]).resolve()) for k in ('purelib','platlib')})
    entries = {}
    report = {'python': sys.version.split()[0], 'openssl': ssl.OPENSSL_VERSION, 'packages': {}, 'missing_packages': [],
              'limitations': 'Installed metadata and local notice files only; native dependency versions, corresponding source, redistribution obligations, and legal review are separate.'}
    seen = set()
    for d in metadata.distributions(path=paths):
        key = canon(d.metadata.get('Name') or '')
        if key not in PACKAGES:
            continue
        if key in seen:
            raise SystemExit('Duplicate installed distribution: '+key)
        seen.add(key)
        info = {'version':d.version, 'declared_license_files':d.metadata.get_all('License-File') or [], 'license_expression':d.metadata.get('License-Expression') or '', 'files':[], 'uncollected_declared_files':[]}
        matched=set()
        for rel in d.files or []:
            parts=PurePosixPath(str(rel).replace('\\','/')).parts
            if not parts or '..' in parts or parts[0] in ('/', '.') or any(':' in part for part in parts):
                continue
            if Path(parts[-1]).suffix.lower() in {'.py', '.pyi', '.pyc', '.pyd', '.dll', '.exe', '.sys'}:
                continue
            relname='/'.join(parts)
            declared_matches={n for n in info['declared_license_files'] if relname.endswith('/'+n.replace('\\','/')) or relname==n.replace('\\','/')}
            if not (is_notice(parts[-1]) or declared_matches or any(part.lower() in {'licenses','licences'} for part in parts[:-1])):
                continue
            # Do not collect anything outside the build environment's installation directories.
            p=Path(d.locate_file(rel)).resolve()
            if not any(p.is_relative_to(Path(root)) for root in paths) or not p.is_file() or p.stat().st_size>8*1024*1024:
                continue
            raw=p.read_bytes()
            if b'\x00' in raw: continue
            name=f'packages/{key}/'+ '/'.join(parts)
            if name in entries: continue
            entries[name]=raw
            info['files'].append({'path':name,'sha256':hashlib.sha256(raw).hexdigest()})
            matched.update(declared_matches)
        info['uncollected_declared_files']=[n for n in info['declared_license_files'] if n not in matched]
        report['packages'][key]=info
    report['missing_packages']=sorted(PACKAGES-seen)
    for p in sorted(Path(sys.base_prefix).iterdir()):
        if p.is_file() and is_notice(p.name) and p.stat().st_size <= 8*1024*1024:
            raw=p.read_bytes()
            if b'\x00' not in raw: entries['python/'+p.name]=raw
    report['python_notice_files']=[{'path':n,'sha256':hashlib.sha256(entries[n]).hexdigest()} for n in sorted(entries) if n.startswith('python/')]
    with zipfile.ZipFile(output,'x',zipfile.ZIP_DEFLATED) as z:
        for name,raw in sorted(entries.items()): z.writestr(name,raw)
        z.writestr('EVIDENCE.json',json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
    print(f'Collected {len(entries)} files for {len(seen)} distributions: {output}')
    print('Evidence only; not approved third-party notices.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('license-evidence.zip'))
    collect(parser.parse_args().output)
