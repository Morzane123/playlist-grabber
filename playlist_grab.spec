# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：onedir + QtWebEngine，顺手剔掉用不到的大件。"""

import os

block_cipher = None

datas = [("pgrab/assets", "pgrab/assets")]

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "PyQt6.QtWebEngineWidgets",
        "PyQt6.QtWebEngineCore",
        "PyQt6.QtWebChannel",
        "PyQt6.QtNetwork",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "pydoc_data",
        "PyQt6.QtQml",
        "PyQt6.QtQuick",
        "PyQt6.QtQuick3D",
        "PyQt6.QtQuickWidgets",
        "PyQt6.QtMultimedia",
        "PyQt6.QtMultimediaWidgets",
        "PyQt6.QtBluetooth",
        "PyQt6.QtPositioning",
        "PyQt6.QtDesigner",
        "PyQt6.QtTest",
    ],
    noarchive=False,
)

# 扔掉 72MB 的 DevTools 前端资源（普通用户用不到）
_DROP = ("devtools", "qtwebengine_devtools")
a.datas = [d for d in a.datas if not any(k in str(d[0]).lower() for k in _DROP)]
a.binaries = [b for b in a.binaries if not any(k in str(b[0]).lower() for k in _DROP)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PlaylistGrab",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join("pgrab", "assets", "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PlaylistGrab",
)
