"""Limit the frozen elevated helper to the GUI's normal backup layout.

This is a path policy, not an access-control boundary against a local process
that can replace the installation or race filesystem operations.
"""
from __future__ import annotations

import stat
from pathlib import Path


def _directory_chain(path: Path) -> None:
    if not path.is_absolute() or '..' in path.parts:
        raise OSError('invalid helper output directory')
    # Do not resolve first: that would hide junctions and symbolic links.
    for part in (path, *path.parents):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise OSError('unsafe helper output directory')


def validate_frozen_output(executable: Path, output: Path, bundle: Path) -> None:
    executable, output, bundle = map(Path, (executable, output, bundle))
    if not executable.is_absolute() or executable.name.casefold() != 'windows-packet-capture.exe':
        raise OSError('invalid helper location')
    # Source startup builds the helper in bin; the release puts it beside GUI.
    root = executable.parent
    candidates = [root]
    if root.name.casefold() == 'bin':
        candidates.append(root.parent)
    if bundle not in candidates or output != bundle / 'gfl2_packet_backup':
        raise OSError('invalid helper output layout')
    _directory_chain(root)
    _directory_chain(bundle)
    _directory_chain(output)
    # A pre-existing link at a known output directory's child must not be
    # followed by later backup verification or diagnostic publication.
    for child in output.iterdir():
        info = child.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)
                or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
            raise OSError('unsafe existing backup entry')
