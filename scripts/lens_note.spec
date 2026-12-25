# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for lens-note portable Qt desktop bundle."""

import os
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).parent

datas = [
    (str(PROJECT_ROOT / "templates" / "report_template.html"), "templates"),
    (str(PROJECT_ROOT / "templates" / "gear_report_template.html"), "templates"),
    (str(PROJECT_ROOT / "gear_aliases.json"), "."),
]

excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "tkinter",
    "_tkinter",
]

a = Analysis(
    [str(PROJECT_ROOT / "lens_note.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LensNote",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="lens-note",
)

if sys.platform == "darwin":
    raw_ver = os.environ.get("LENS_NOTE_VERSION", "0.0.0").lstrip("v")
    safe_ver = raw_ver if re.fullmatch(r"\d+(?:\.\d+){0,2}", raw_ver) else "0.0.0"
    app = BUNDLE(
        coll,
        name="LensNote.app",
        bundle_identifier="com.alterdarkaling.lensnote",
        info_plist={
            "CFBundleDisplayName": "lens-note",
            "CFBundleName": "lens-note",
            "CFBundleShortVersionString": safe_ver,
            "CFBundleVersion": safe_ver,
            "NSHighResolutionCapable": True,
        },
    )
