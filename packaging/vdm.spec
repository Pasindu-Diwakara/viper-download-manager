# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir build specification for VDM."""

import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "assets" / "vdm.ico"
CONSOLE_MODE = os.environ.get("VDM_CONSOLE", "0") == "1"

hidden_imports = [
    "aiohttp",
    "aiohttp_socks",
    "python_socks",
    "keyring",
    "keyring.backends.Windows",
    "win32ctypes",
    "yt_dlp",
    "cryptography.hazmat.primitives.ciphers",
    "PySide6.QtSvg",
    *collect_submodules("aiohttp"),
    *collect_submodules("yt_dlp.extractor"),
]

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "extension"), "extension"),
    (str(ROOT / "LICENSE"), "."),
    *collect_data_files("PySide6", includes=["plugins/platforms/*", "plugins/styles/*", "plugins/iconengines/*", "plugins/imageformats/*"]),
]
if (ROOT / "bin").exists():
    datas.append((str(ROOT / "bin"), "bin"))

excludes = [
    "tkinter",
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtPdf",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.Qt3DCore",
    "matplotlib",
    "numpy",
    "pandas",
    "scipy",
]

a = Analysis(
    [str(ROOT / "run_vdm.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0 if CONSOLE_MODE else 1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VDM",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE_MODE,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="VDM",
)
