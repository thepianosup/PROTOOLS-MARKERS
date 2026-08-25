# -*- mode: python ; coding: utf-8 -*-
import os

import PySide6
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

hiddenimports = ['AppKit', 'Cocoa', 'Quartz']
hiddenimports += collect_submodules('grpc')
hiddenimports += collect_submodules('google.protobuf')
hiddenimports += ['rtmidi', 'rtmidi._rtmidi']
hiddenimports += collect_submodules('PySide6.QtWebEngineCore')
hiddenimports += collect_submodules('PySide6.QtWebEngineWidgets')
hiddenimports += collect_submodules('PySide6.QtWebChannel')

binaries = []
binaries += collect_dynamic_libs('PySide6.QtWebEngineCore')

pyside_base = os.path.dirname(PySide6.__file__)
qt_resources_dir = os.path.join(pyside_base, 'Qt', 'lib', 'QtWebEngineCore.framework', 'Resources')
qt_helpers_dir = os.path.join(pyside_base, 'Qt', 'lib', 'QtWebEngineCore.framework', 'Helpers')

a = Analysis(
    ['run_marker_tool.py'],
    pathex=[],
    binaries=binaries,
    datas=[
        (qt_resources_dir, 'PySide6/Qt/lib/QtWebEngineCore.framework/Resources'),
        (qt_helpers_dir, 'PySide6/Qt/lib/QtWebEngineCore.framework/Helpers'),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'argostranslate', 'ctranslate2', 'sentence_transformers', 'stanza',
        'torch', 'transformers', 'huggingface_hub', 'tokenizers', 'safetensors',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MarkerPilot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='MarkerPilot',
)
app = BUNDLE(
    coll,
    name='MarkerPilot.app',
    icon='icon.icns',
    bundle_identifier='com.protools.markerpilot',
)
