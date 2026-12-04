# -*- mode: python ; coding: utf-8 -*-
import os
import runpy
from PyInstaller.utils.hooks import collect_all

SPEC_DIR = os.path.abspath(SPECPATH)
PROJECT_ROOT = os.path.abspath(os.path.join(SPEC_DIR, os.pardir))
ENTRY_SCRIPT = os.path.join(SPEC_DIR, "packet_entry.py")
SRC_DIR = os.path.join(PROJECT_ROOT, "src")

pydivert_datas, pydivert_binaries, pydivert_hidden = collect_all("pydivert", filter_submodules=lambda n: n != "pydivert.tests" and not n.startswith("pydivert.tests."), exclude_datas=["tests", "tests/**"])
# Drop tests from collected data even if a hook changes its glob behavior.
pydivert_datas = [(src, dest) for src, dest in pydivert_datas
                  if not dest.replace("\\", "/").startswith("pydivert/tests")]
# importlib.resources catalogs must be explicitly bundled in frozen builds.
static_datas = [
    (os.path.join(SRC_DIR, "gfl2_packet_csv", package, "*.csv"),
     os.path.join("gfl2_packet_csv", package))
    for package in ("static_tables", "static_achievements")
]

a = Analysis(
    [ENTRY_SCRIPT],
    pathex=[SRC_DIR],
    binaries=pydivert_binaries,
    datas=pydivert_datas + static_datas + [(os.path.join(SRC_DIR, "gfl2_packet_csv", "reference_seed", "*"), "gfl2_packet_csv/reference_seed")],
    hiddenimports=pydivert_hidden + ["gfl2_packet_csv.static_tables", "gfl2_packet_csv.static_achievements"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["mitmproxy", "pydivert.tests"],
    noarchive=False,
)
# Qt's OpenSSL backend can collect a different OpenSSL from PATH.
# The GUI uses urllib for HTTPS; retain Schannel and CPython's TLS DLLs.
blocked_qt_tls = runpy.run_path(os.path.join(SPEC_DIR, "native_tls_audit.py"))["blocked_qt_tls"]
a.binaries = [entry for entry in a.binaries if not blocked_qt_tls(entry[0])]
a.datas = [entry for entry in a.datas if not blocked_qt_tls(entry[0])]
# Keep the GUI-specific exclusion policy shared with the build verifier.
filter_qt_toc = runpy.run_path(os.path.join(SPEC_DIR, "qt_runtime_profile.py"))["filter_toc"]
a.binaries = filter_qt_toc(a.binaries)
a.datas = filter_qt_toc(a.datas)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GFL2-Packet-CSV-Exporter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    argv_emulation=False,
    manifest=os.path.join(SPEC_DIR, "packet.manifest"),
    uac_admin=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GFL2-Packet-CSV-Exporter",
)
