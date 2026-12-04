"""Developer-only Windows build driver with dedicated work paths and environment.

The source tree and initial CPython launcher must already be trusted. This
is not a sandbox or protection against concurrent same-user modification.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).absolute().parents[1]
DIST_NAME = 'GFL2-Packet-CSV-Exporter'
WORK_DIRS = ('.venv-build', 'build', 'helper-dist', 'helper-build')


def plain(path: Path, *, directory: bool = False):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Build path contains a link or reparse point: ' + path.name)
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError('Expected a build directory: ' + path.name)
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise ValueError('Unexpected build path type: ' + path.name)
    return info


def existing_dir(path: Path):
    try:
        plain(path, directory=True)
    except FileNotFoundError:
        return False
    return True


def check_tree(path: Path):
    info = plain(path)
    if stat.S_ISDIR(info.st_mode):
        for child in path.iterdir():
            check_tree(child)
    elif info.st_nlink != 1:
        raise ValueError('Hard-linked build file: ' + path.name)


def guard(root: Path):
    # Inspect lexical parents before any recursive cleanup or installation.
    for parent in reversed((root, *root.parents)):
        plain(parent, directory=True)
    for name in ('src', 'packaging'):
        plain(root / name, directory=True)
        check_tree(root / name)
    for name in ('pyproject.toml', 'build_exe.bat', 'start_packet_csv_exporter.bat', 'LICENSE'):
        if not stat.S_ISREG(plain(root / name).st_mode):
            raise ValueError('Expected a source file: ' + name)
    for name in WORK_DIRS:
        if existing_dir(root / name):
            check_tree(root / name)
    if existing_dir(root / 'dist') and existing_dir(root / 'dist' / DIST_NAME):
        check_tree(root / 'dist' / DIST_NAME)


def windows_directory():
    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetWindowsDirectoryW(buf, len(buf))
    if not 0 < n < len(buf):
        raise OSError('Cannot determine Windows system directory')
    return Path(buf.value)


def build_env(inherited, *, windows, base, venv, scratch):
    # Do not propagate PATH, Python/Pip/Qt/PyInstaller overrides, proxy or
    # custom certificate configuration. Preserve only ordinary OS identity
    # and profile variables required by Windows tooling.
    allowed = {'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'APPDATA', 'LOCALAPPDATA',
               'PROGRAMDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432',
               'USERNAME', 'USERDOMAIN', 'OS', 'NUMBER_OF_PROCESSORS',
               'PROCESSOR_ARCHITECTURE', 'PROCESSOR_IDENTIFIER'}
    env = {k.upper(): v for k, v in inherited.items() if k.upper() in allowed}
    system = windows / 'System32'
    env.update({'SYSTEMROOT': str(windows), 'WINDIR': str(windows),
                'COMSPEC': str(system / 'cmd.exe'), 'PATHEXT': '.COM;.EXE;.BAT;.CMD',
                'PATH': os.pathsep.join(map(str, ((venv / 'Scripts',) if venv is not None else ()) + (base, system, windows))),
                'TEMP': str(scratch / 'temp'), 'TMP': str(scratch / 'temp'),
                'PYINSTALLER_CONFIG_DIR': str(scratch / 'pyinstaller'),
                'PYTHONNOUSERSITE': '1', 'PIP_CONFIG_FILE': os.devnull})
    return env


def build(root=ROOT):
    root = Path(root).absolute()
    if sys.platform != 'win32' or sys.prefix != sys.base_prefix or not sys.flags.isolated:
        raise ValueError('Run with trusted base Windows CPython: py -3.14 -I packaging/build_windows.py')
    guard(root)
    base_python = Path(sys.executable)
    venv = root / '.venv-build'
    python = venv / 'Scripts' / 'python.exe'
    dist = root / 'dist' / DIST_NAME
    # Exclusive build lock prevents cooperating builders from sharing outputs.
    lock = root / '.gf2-build.lock'
    with lock.open('x', encoding='ascii') as handle:
        handle.write(str(os.getpid()) + '\n')
    try:
        with tempfile.TemporaryDirectory(prefix='.gf2-build-', dir=root) as td:
            scratch = Path(td)
            for name in ('temp', 'pyinstaller'):
                (scratch / name).mkdir()
            env = build_env(os.environ, windows=windows_directory(), base=Path(sys.base_prefix),
                            venv=None, scratch=scratch)

            def run(exe, *args):
                subprocess.run([str(exe), '-I', *map(str, args)], cwd=root, env=env, check=True)

            inventory = root / 'packaging/build_inventory.py'
            run(base_python, inventory, 'preflight')
            # Remove stale setuptools build data before installing the project.
            path = root / 'build'
            if existing_dir(path):
                check_tree(path)
                shutil.rmtree(path)
            if existing_dir(venv):
                check_tree(venv)
                # venv --clear does not guarantee stale-directory metadata is gone.
                shutil.rmtree(venv)
            # Until the venv exists, do not expose its Scripts folder on PATH.
            run(base_python, '-m', 'venv', '--clear', venv)
            env = build_env(os.environ, windows=Path(env['SYSTEMROOT']), base=Path(sys.base_prefix),
                            venv=venv, scratch=scratch)
            run(python, inventory, 'preflight')
            run(python, root / 'packaging/release_identity.py')
            run(python, '-m', 'pip', '--isolated', 'install', '--index-url', 'https://pypi.org/simple',
                '--no-cache-dir', '--only-binary=:all:', '--require-hashes', '--force-reinstall',
                '-r', root / 'packaging/windows-build-lock.txt', '--report', venv / 'dependency-install.json')
            run(python, '-m', 'pip', '--isolated', 'install', '--no-index', '--no-deps', '--no-build-isolation', '.')
            run(python, '-m', 'pip', '--isolated', 'check')
            before = venv / 'build-inputs.json'
            run(python, inventory, 'begin', before)
            # Preserve old EXEs if preflight or dependency installation fails.
            # Never remove the dist parent or unrelated contents.
            for path in (root / 'helper-dist', root / 'helper-build', dist):
                if existing_dir(path):
                    check_tree(path)
                    shutil.rmtree(path)
            run(python, '-m', 'PyInstaller', '--noconfirm', '--clean', '--distpath', root / 'helper-dist',
                '--workpath', root / 'helper-build', root / 'packaging/helper.spec')
            run(python, '-m', 'PyInstaller', '--noconfirm', '--clean', '--distpath', root / 'dist',
                '--workpath', scratch / 'gui-work', root / 'packaging/packet.spec')
            helper = root / 'helper-dist/windows-packet-capture.exe'
            if not stat.S_ISREG(plain(helper).st_mode):
                raise ValueError('Helper executable missing')
            if not stat.S_ISREG(plain(dist / (DIST_NAME + '.exe')).st_mode):
                raise ValueError('GUI executable missing')
            check_tree(dist)
            with helper.open('rb') as source, (dist / helper.name).open('xb') as target:
                shutil.copyfileobj(source, target)
            run(python, inventory, 'finish', before, dist)
    finally:
        lock.unlink()
    print('Build complete: dist/' + DIST_NAME)


if __name__ == '__main__':
    try:
        build()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print('Build failed:', exc, file=sys.stderr)
        sys.exit(1)
