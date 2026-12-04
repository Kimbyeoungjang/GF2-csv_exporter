"""Optional, user-approved GitHub Release updater for the frozen Windows Exporter.

Only the GUI/runtime and fixed release documentation files are replaced. Existing CSV,
packet backup, settings and logs are never touched. Downloads are staged and
checked before the running executable is asked to exit.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import urlsplit

from .atomic_output import write_verified_zip
from .update_check import _version_key

REPOSITORY = "Kimbyeoungjang/GF2-csv_exporter"
RELEASE_PREFIX = f"https://github.com/{REPOSITORY}/releases/download/"
EXECUTABLE = "GFL2-Packet-CSV-Exporter.exe"
HELPER = "windows-packet-capture.exe"
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024
MAX_EXTRACTED_BYTES = 900 * 1024 * 1024
MAX_MEMBERS = 25_000
RECOVERY_NAME = "gfl2_update_recovery.zip"
RELEASE_DOCS = ("BUILD_INFO.json", "LICENSE.txt", "README.md", "RELEASE_NOTES.md")
NOTICE_DIR = "THIRD_PARTY"


def _notice_leaf(name: str) -> bool:
    # Notice directory is reserved for distribution-provided text only.
    leaf = PurePosixPath(name).name.lower()
    return (PurePosixPath(leaf).suffix in {"", ".txt", ".md", ".rst", ".html", ".htm"}
            and not any(part.lower().startswith(("gfl2_", "gfl2-", "research_capture", ".env"))
                        or part.lower() in {"logs", "__pycache__", ".git"}
                        for part in PurePosixPath(name).parts[1:]))


def _complete_release_docs(names) -> bool:
    names = set(names)
    return set(RELEASE_DOCS) <= names and any(n.startswith(NOTICE_DIR + "/") for n in names)



@dataclass(frozen=True)
class StagedUpdate:
    work_dir: Path
    stage_dir: Path
    recovery_path: Path | None = None
    payload_inventory: tuple[tuple[str, int, str], ...] = ()


def automatic_update_available(release) -> bool:
    """Only a size- and SHA-256-bound official release is auto-installable."""
    version = getattr(release, "version", None)
    tag = getattr(release, "tag_name", None)
    url = getattr(release, "asset_url", None)
    size = getattr(release, "asset_size", None)
    digest = getattr(release, "asset_digest", None)
    if not isinstance(version, str) or not isinstance(tag, str):
        return False
    # Require exact, canonical version spelling, not merely equivalent keys.
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-RC[1-9][0-9]*)?", version):
        return False
    if tag not in {version, "v" + version, "V" + version} or _version_key(tag) is None:
        return False
    expected = RELEASE_PREFIX + tag + "/GFL2-Packet-CSV-Exporter-v" + version + "-win64.zip"
    return (url == expected and type(size) is int and 0 < size <= MAX_DOWNLOAD_BYTES
            and isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) is not None)


def _flat_name(name: str) -> str | None:
    # Some releases contain all files below one wrapping top-level directory.
    if "\\" in name or name.startswith("/") or "\x00" in name:
        raise ValueError("업데이트 ZIP에 허용하지 않은 경로가 있습니다.")
    parts = name.removesuffix("/").split("/")
    # Windows path aliases, NTFS alternate data streams, and reserved
    # device names are rejected even when tests run on another OS.
    if not parts or any(x in (".", "..", "") or x.endswith((" ", "."))
                        or re.search(r'[<>:"|?*\x00-\x1f]', x)
                        or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', x.split('.')[0], re.I)
                        for x in parts):
        raise ValueError("업데이트 ZIP 경로가 올바르지 않습니다.")
    if len(parts) >= 2 and parts[0].startswith("GFL2-Packet-CSV-Exporter") and parts[0] != EXECUTABLE:
        parts = parts[1:]
    if not parts:
        return None
    flat = "/".join(parts)
    if (flat in {EXECUTABLE, HELPER, "_internal", NOTICE_DIR, *RELEASE_DOCS}
            or flat.startswith(("_internal/", NOTICE_DIR + "/"))):
        return flat
    return None


def _safe_extract(archive_path: Path, output: Path, *, progress: Callable[[int], None],
                  require_release_docs: bool = False, expected_version: str | None = None) -> tuple[tuple[str, int, str], ...]:
    extracted = 0
    inventory = []
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            raise ValueError("업데이트 ZIP의 파일 수가 비정상적으로 많습니다.")
        if sum(i.file_size for i in infos) > MAX_EXTRACTED_BYTES:
            raise ValueError("업데이트 ZIP 압축 해제 크기가 제한을 초과합니다.")
        # Validate the entire selected tree before writing any files. Windows
        # aliases can occur in parent directories even when leaf names differ.
        nodes: dict[str, tuple[str, bool]] = {}
        explicit: set[str] = set()
        files: list[tuple[zipfile.ZipInfo, str]] = []
        for info in infos:
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_IFMT(mode) == stat.S_IFLNK:
                raise ValueError("업데이트 ZIP에 심볼릭 링크가 포함되어 있습니다.")
            flat = _flat_name(info.orig_filename)
            if not flat:
                continue
            directory = info.is_dir()
            if ((flat in {"_internal", NOTICE_DIR} and not directory)
                    or (flat in {EXECUTABLE, HELPER, *RELEASE_DOCS} and directory)
                    or (flat.startswith(NOTICE_DIR + "/") and not directory and not _notice_leaf(flat))):
                raise ValueError("업데이트 ZIP에 파일과 폴더 경로 충돌이 있습니다.")
            parts = flat.split("/")
            for i in range(1, len(parts) + 1):
                path = "/".join(parts[:i])
                key = path.casefold()
                node = (path, directory or i < len(parts))
                if key in nodes and nodes[key] != node:
                    raise ValueError("업데이트 ZIP에 중복 또는 충돌 경로가 있습니다.")
                nodes[key] = node
            if flat.casefold() in explicit:
                raise ValueError("업데이트 ZIP에 중복 경로가 있습니다.")
            explicit.add(flat.casefold())
            if not directory:
                files.append((info, flat))
        selected = {flat: info for info, flat in files}
        if any(name not in selected or selected[name].file_size == 0 for name in (EXECUTABLE, HELPER)):
            raise ValueError("업데이트 패키지에 필수 실행 파일이 없습니다.")
        if not any(name.startswith("_internal/") and info.file_size > 0 for name, info in selected.items()):
            raise ValueError("업데이트 패키지에 _internal 런타임 파일이 없습니다.")
        has_docs = any(n in RELEASE_DOCS or n == NOTICE_DIR or n.startswith(NOTICE_DIR + "/")
                       for n, _ in nodes.values())
        if require_release_docs or has_docs:
            if (not _complete_release_docs(selected)
                    or any(not selected[n].file_size for n in RELEASE_DOCS)
                    or any(not info.file_size for n, info in selected.items()
                           if n.startswith(NOTICE_DIR + "/"))):
                raise ValueError("업데이트 패키지에 배포 정보 또는 라이선스 파일이 누락되었습니다.")
        total = max(1, sum(info.file_size for info, _ in files))
        for info, flat in files:
            dest = output.joinpath(*PurePosixPath(flat).parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(info) as source, dest.open("xb") as target:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)
                    digest.update(chunk)
                    extracted += len(chunk)
                    if extracted > MAX_EXTRACTED_BYTES:
                        raise ValueError("업데이트 ZIP 크기가 제한을 초과했습니다.")
                    progress(min(99, 90 + int(9 * extracted / total)))
            inventory.append((flat, info.file_size, digest.hexdigest()))
    if require_release_docs or has_docs:
        _verify_release_record(output, inventory, expected_version=expected_version)
    return tuple(sorted(inventory))


def _verify_release_record(output: Path, inventory, *, expected_version=None):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("배포 정보에 중복 키가 있습니다.")
            out[key] = value
        return out

    path = output / "BUILD_INFO.json"
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("배포 정보 크기가 제한을 초과했습니다.")
    record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    expected = {n: {"size": size, "sha256": digest} for n, size, digest in inventory
                if n in (EXECUTABLE, HELPER) or n.startswith("_internal/")}
    if (not isinstance(record, dict) or type(record.get("schema")) is not int or record["schema"] != 1
            or not isinstance(record.get("version"), str)
            or (expected_version is not None and record["version"] != expected_version)
            or record.get("runtime") != expected):
        raise ValueError("배포 정보와 업데이트 런타임이 일치하지 않습니다.")


def _same_volume_work_dir(app_dir: Path) -> Path:
    """No system-temp fallback: cross-volume directory moves are not atomic."""
    root = app_dir.resolve(strict=True)
    device = root.stat().st_dev
    for parent in (root.parent, root):
        try:
            if parent.stat().st_dev != device:
                continue
            work = Path(tempfile.mkdtemp(prefix=".gfl2_exporter_update_", dir=parent))
            if work.stat().st_dev == device:
                return work
            shutil.rmtree(work, ignore_errors=True)
        except OSError:
            continue
    raise ValueError("프로그램과 동일한 드라이브에 업데이트 임시 폴더를 만들 수 없습니다.")


def download_and_stage(release, app_dir: Path, *, progress: Callable[[int], None]) -> StagedUpdate:
    """Build a validated staging folder. On ANY error, leave the app unchanged."""
    if not automatic_update_available(release):
        raise ValueError("공식 릴리스 버전, 파일 크기 또는 SHA-256을 확인할 수 없습니다. 릴리스 페이지에서 수동 설치하세요.")
    url = release.asset_url
    digest = release.asset_digest
    advertised = release.asset_size
    working = _same_volume_work_dir(app_dir)
    try:
        archive_file = working / "release.zip"
        progress(0)
        req = urllib.request.Request(url, headers={"User-Agent": "GFL2-CSV-Exporter-updater/1.6"})
        sha = hashlib.sha256()
        count = 0
        with urllib.request.urlopen(req, timeout=30) as response, archive_file.open("wb") as out:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("안전하지 않은 다운로드 리디렉션입니다.")
            response_size = int(response.headers.get("Content-Length") or 0)
            if not 0 <= response_size <= MAX_DOWNLOAD_BYTES:
                raise ValueError("업데이트 다운로드 크기가 제한을 초과합니다.")
            total = advertised or response_size
            while block := response.read(1024 * 256):
                count += len(block)
                if count > MAX_DOWNLOAD_BYTES:
                    raise ValueError("다운로드 용량이 제한을 초과했습니다.")
                sha.update(block)
                out.write(block)
                if total:
                    progress(min(90, int(count * 90 / total)))
        if (advertised and count != advertised) or (response_size and count != response_size):
            raise ValueError("다운로드 파일 크기가 릴리스 정보와 다릅니다.")
        if sha.hexdigest().lower() != digest.split(":", 1)[1].lower():
            raise ValueError("다운로드 체크섬이 일치하지 않습니다.")
        stage = working / "payload"
        stage.mkdir()
        inventory = _safe_extract(archive_file, stage, progress=progress, require_release_docs=True, expected_version=release.version)
        archive_file.unlink(missing_ok=True)
        progress(100)
        return StagedUpdate(work_dir=working, stage_dir=stage, payload_inventory=inventory)
    except Exception:
        shutil.rmtree(working, ignore_errors=True)
        raise


def _plain_stat(path: Path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("복구 백업에 링크 또는 재분석 지점이 있습니다.")
    return info


def prepare_recovery(staged: StagedUpdate, app_dir: Path) -> StagedUpdate:
    """Keep a verified, independent previous-runtime ZIP before installer launch.

    Only the fixed runtime and reserved release documentation are included. No account CSV/settings/logs.
    The archive remains after successful install and is replaced atomically on
    the next update attempt. It is a manual recovery asset, not auto-rollback.
    """
    root = app_dir.resolve(strict=True)
    expected: dict[str, tuple[int, str]] = {}
    aliases: set[str] = set()
    total = 0

    def add(path: Path) -> None:
        nonlocal total
        info = _plain_stat(path)
        name = path.relative_to(root).as_posix()
        if not stat.S_ISREG(info.st_mode) or _flat_name(name) != name or name.casefold() in aliases:
            raise ValueError("복구 백업 파일 경로가 올바르지 않습니다.")
        if name.startswith(NOTICE_DIR + "/") and not _notice_leaf(name):
            raise ValueError("라이선스 폴더에 배포 고지가 아닌 파일이 있습니다.")
        if name in RELEASE_DOCS or name.startswith(NOTICE_DIR + "/"):
            if info.st_nlink != 1:
                raise ValueError("배포 정보에 다중 하드 링크가 있습니다.")
        aliases.add(name.casefold())
        total += info.st_size
        if len(expected) >= MAX_MEMBERS or total > MAX_EXTRACTED_BYTES:
            raise ValueError("복구 백업 크기 제한을 초과했습니다.")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        expected[name] = (info.st_size, digest.hexdigest())

    for name in (EXECUTABLE, HELPER):
        add(root / name)
    internal = root / "_internal"
    if not stat.S_ISDIR(_plain_stat(internal).st_mode):
        raise ValueError("기존 런타임 폴더가 없습니다.")
    pending = [internal]
    while pending:
        directory = pending.pop()
        for path in sorted(directory.iterdir()):
            info = _plain_stat(path)
            name = path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):
                if _flat_name(name + "/placeholder") != name + "/placeholder" or name.casefold() in aliases:
                    raise ValueError("복구 백업 폴더 경로가 올바르지 않습니다.")
                aliases.add(name.casefold())
                pending.append(path)
            else:
                add(path)
    if len(expected) <= 2:
        raise ValueError("기존 런타임 파일이 없습니다.")
    # A previous manually installed release may lack some or all documents.
    # Back up exactly those that exist, including the old notice directory.
    for name in RELEASE_DOCS:
        path = root / name
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        add(path)
    notices = root / NOTICE_DIR
    try:
        notice_info = _plain_stat(notices)
    except FileNotFoundError:
        notice_info = None
    if notice_info is not None:
        if not stat.S_ISDIR(notice_info.st_mode):
            raise ValueError("라이선스 폴더 경로가 올바르지 않습니다.")
        pending = [notices]
        while pending:
            for path in sorted(pending.pop().iterdir()):
                info = _plain_stat(path)
                name = path.relative_to(root).as_posix()
                if stat.S_ISDIR(info.st_mode):
                    if (_flat_name(name + "/placeholder") != name + "/placeholder"
                            or not _notice_leaf(name + "/placeholder") or name.casefold() in aliases):
                        raise ValueError("라이선스 폴더 경로가 올바르지 않습니다.")
                    aliases.add(name.casefold())
                    pending.append(path)
                else:
                    add(path)
    recovery = root / RECOVERY_NAME
    write_verified_zip(recovery, root, expected)
    return StagedUpdate(staged.work_dir, staged.stage_dir, recovery, staged.payload_inventory)


_UPDATER_PS = r'''param(
    [Parameter(Mandatory=$true)][string]$AppDir,
    [Parameter(Mandatory=$true)][string]$WorkDir,
    [Parameter(Mandatory=$true)][int]$AppPid
)
$ErrorActionPreference = 'Stop'
$stage = Join-Path $WorkDir 'payload'
$backup = Join-Path $WorkDir 'backup'
$items = @('GFL2-Packet-CSV-Exporter.exe','windows-packet-capture.exe','_internal','BUILD_INFO.json','LICENSE.txt','README.md','RELEASE_NOTES.md','THIRD_PARTY')
$form = $null
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'GFL2 CSV Exporter 업데이트'
    $form.Width = 390
    $form.Height = 115
    $form.StartPosition = 'CenterScreen'
    $form.ControlBox = $false
    $form.TopMost = $true
    $label = New-Object System.Windows.Forms.Label
    $label.Text = '프로그램 종료 대기 중…'
    $label.SetBounds(16,12,340,21)
    $progress = New-Object System.Windows.Forms.ProgressBar
    $progress.SetBounds(16,40,340,15)
    $progress.Style = 'Blocks'
    $progress.Minimum = 0
    $progress.Maximum = 100
    $progress.Value = 0
    $form.Controls.Add($label)
    $form.Controls.Add($progress)
    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
} catch { $form = $null }
function Set-InstallStatus([string]$message, [int]$percent) {
    if ($null -ne $form) {
        $label.Text = $message
        $progress.Value = [Math]::Max(0, [Math]::Min(100, $percent))
        [System.Windows.Forms.Application]::DoEvents()
    }
}
New-Item -Path $backup -ItemType Directory -Force | Out-Null
$moved = @()
$installed = @()
$newProcess = $null
try {
    try { Wait-Process -Id $AppPid -Timeout 120 -ErrorAction Stop } catch {
        if (Get-Process -Id $AppPid -ErrorAction SilentlyContinue) {
            throw 'Exporter가 아직 실행 중입니다.'
        }
    }
    Set-InstallStatus '기존 프로그램 백업 중…' 10
    foreach ($name in $items) {
        $dest = Join-Path $AppDir $name
        if (Test-Path -LiteralPath $dest) {
            Move-Item -LiteralPath $dest -Destination $backup -ErrorAction Stop
            $moved += $name
        }
    }
    Set-InstallStatus '새 버전 설치 중…' 45
    foreach ($name in $items) {
        Move-Item -LiteralPath (Join-Path $stage $name) -Destination $AppDir -ErrorAction Stop
        $installed += $name
    }
    Set-InstallStatus '새 버전 시작 중…' 90
    $newProcess = Start-Process -FilePath (Join-Path $AppDir 'GFL2-Packet-CSV-Exporter.exe') -WorkingDirectory $AppDir -PassThru
    # Observe early crashes without treating an intentional clean exit as failure.
    # This is a bounded process check, not a GUI readiness handshake.
    Set-InstallStatus '새 버전 실행 확인 중…' 95
    $startupWatch = [System.Diagnostics.Stopwatch]::StartNew()
    while ($startupWatch.ElapsedMilliseconds -lt 10000) {
        if ($newProcess.WaitForExit(100)) { break }
        if ($null -ne $form) { [System.Windows.Forms.Application]::DoEvents() }
    }
    if ($newProcess.HasExited -and $newProcess.ExitCode -ne 0) {
        throw "New process exited during startup: $($newProcess.ExitCode)"
    }
    Set-InstallStatus '업데이트 완료' 100
    if ($null -ne $form) { $form.Close() }
} catch {
    $reason = $_.Exception.Message
    # If monitoring itself fails, never remove binaries of a possibly live process.
    if ($null -ne $newProcess) {
        $canRestore = $false
        try { $canRestore = $newProcess.HasExited } catch { }
        if (-not $canRestore) {
            if ($null -ne $form) { $form.Close() }
            Set-Content -LiteralPath (Join-Path $WorkDir 'update_error.txt') -Value @($reason, 'New process may still be running; backup retained for manual recovery.') -Encoding UTF8
            exit 1
        }
    }
    $rollbackErrors = @()
    foreach ($name in $installed) {
        $dest = Join-Path $AppDir $name
        try {
            if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction Stop }
            if (Test-Path -LiteralPath $dest) { throw "Removal failed: $name" }
        } catch { $rollbackErrors += "Remove $name : $($_.Exception.Message)" }
    }
    foreach ($name in $moved) {
        $old = Join-Path $backup $name
        $dest = Join-Path $AppDir $name
        try {
            if (-not (Test-Path -LiteralPath $old)) { throw "Backup missing: $name" }
            if (Test-Path -LiteralPath $dest) { throw "Destination occupied: $name" }
            Move-Item -LiteralPath $old -Destination $AppDir -ErrorAction Stop
            if (-not (Test-Path -LiteralPath $dest) -or (Test-Path -LiteralPath $old)) { throw "Restore failed: $name" }
        } catch { $rollbackErrors += "Restore $name : $($_.Exception.Message)" }
    }
    if ($null -ne $form) { $form.Close() }
    $errorLines = @($reason) + $rollbackErrors
    Set-Content -LiteralPath (Join-Path $WorkDir 'update_error.txt') -Value $errorLines -Encoding UTF8
    $oldExe = Join-Path $AppDir 'GFL2-Packet-CSV-Exporter.exe'
    if ($rollbackErrors.Count -eq 0 -and (Test-Path -LiteralPath $oldExe) -and -not (Get-Process -Id $AppPid -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $oldExe -WorkingDirectory $AppDir
    }
    exit 1
}
# Remove staging and previous binaries only after the startup observation succeeds.
Remove-Item -LiteralPath $WorkDir -Force -Recurse -ErrorAction SilentlyContinue
'''


def _verify_staged_payload(staged: StagedUpdate) -> None:
    """Check the exact bytes extracted from the verified archive before launch."""
    if not staged.payload_inventory or staged.stage_dir != staged.work_dir / "payload":
        raise ValueError("업데이트 파일 검증 정보가 없습니다.")
    for directory in (staged.work_dir, staged.stage_dir):
        if not stat.S_ISDIR(_plain_stat(directory).st_mode):
            raise ValueError("업데이트 작업 폴더가 올바르지 않습니다.")
    expected = {name: (size, digest) for name, size, digest in staged.payload_inventory}
    if len(expected) != len(staged.payload_inventory):
        raise ValueError("업데이트 파일 검증 정보가 중복됩니다.")
    directories = {parent.as_posix() for name in expected for parent in PurePosixPath(name).parents
                   if parent != PurePosixPath(".")}
    seen = set()
    pending = [staged.stage_dir]
    while pending:
        for path in pending.pop().iterdir():
            info = _plain_stat(path)
            name = path.relative_to(staged.stage_dir).as_posix()
            if stat.S_ISDIR(info.st_mode) and name in directories:
                pending.append(path)
                continue
            if not stat.S_ISREG(info.st_mode) or name not in expected or name in seen:
                raise ValueError("업데이트 작업 파일 목록이 변경되었습니다.")
            size, digest = expected[name]
            if info.st_size != size:
                raise ValueError("업데이트 작업 파일 크기가 변경되었습니다.")
            with path.open("rb") as handle:
                actual = hashlib.file_digest(handle, "sha256").hexdigest()
            if actual != digest:
                raise ValueError("업데이트 작업 파일 체크섬이 변경되었습니다.")
            seen.add(name)
    if seen != set(expected):
        raise ValueError("업데이트 작업 파일이 누락되었습니다.")


def _system_powershell() -> Path:
    # Do not trust PATH, the current directory, or SystemRoot from the environment.
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    get_dir = kernel.GetSystemDirectoryW
    get_dir.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    get_dir.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_dir(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise OSError("Windows 시스템 폴더를 확인할 수 없습니다.")
    directory = Path(buffer.value)
    executable = directory / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not directory.is_absolute() or not executable.is_file():
        raise OSError("Windows PowerShell을 확인할 수 없습니다.")
    return executable


def _installer_environment(powershell: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"PATH", "PSMODULEPATH", "PYINSTALLER_RESET_ENVIRONMENT"}
           and not key.upper().startswith("_PYI_")}
    system_dir = powershell.parents[2]
    env["PATH"] = os.pathsep.join(map(str, (system_dir, system_dir.parent, powershell.parent)))
    env["PSModulePath"] = str(powershell.parent / "Modules")
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def launch_staged_update(staged: StagedUpdate, app_dir: Path, *, process_id: int | None = None) -> None:
    """Spawn a separate installer so the currently running EXE can exit."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("자동 교체는 Windows 배포용 EXE에서만 지원합니다.")
    if staged.recovery_path != app_dir.resolve() / RECOVERY_NAME or not staged.recovery_path.is_file():
        raise RuntimeError("설치 전 복구 ZIP이 준비되지 않았습니다.")
    _verify_staged_payload(staged)
    if not _complete_release_docs(name for name, _, _ in staged.payload_inventory):
        raise ValueError("설치 전 배포 정보 또는 라이선스 파일이 누락되었습니다.")
    powershell = _system_powershell()
    stage_root = staged.work_dir.resolve()
    script = stage_root / "apply_update.ps1"
    with script.open("x", encoding="utf-8-sig") as handle:
        handle.write(_UPDATER_PS)
    subprocess.Popen(
        [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-File", str(script),
         "-AppDir", str(app_dir.resolve()), "-WorkDir", str(stage_root),
         "-AppPid", str(process_id or os.getpid())],
        cwd=str(powershell.parents[2]),
        env=_installer_environment(powershell),
        creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) |
                       getattr(subprocess, "DETACHED_PROCESS", 0)),
        close_fds=True,
    )
