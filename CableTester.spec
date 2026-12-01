# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 設定：把 GUI 打包成 macOS .app
# 用法：./build_app.sh（或 python -m PyInstaller --noconfirm --clean CableTester.spec）

APP_NAME = "CableTester"
VERSION = "1.0.0"

a = Analysis(
    ["cable_test_gui.py"],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=["cable_test"],
    excludes=["matplotlib.backends.backend_qtagg", "matplotlib.backends.backend_qt5agg",
              "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    argv_emulation=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME)

app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    bundle_identifier="io.github.cabletester",
    info_plist={
        "CFBundleDisplayName": "Cable Tester",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHighResolutionCapable": True,
        # 沒有這一項，macOS 會直接拒絕錄音
        "NSMicrophoneUsageDescription":
            "Cable Tester 需要使用音訊介面的輸入來錄下測試訊號，以量測導線品質。",
    },
)
