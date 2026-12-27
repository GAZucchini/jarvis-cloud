# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas = [('static', 'static'), ('router_config.json', '.')]
binaries = []
hiddenimports = [
    'uvicorn.logging',
    'uvicorn.loops.auto',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.http.h11_impl',
    'uvicorn.lifespan.on',
    'google.genai',
    'googleapiclient',
    'googleapiclient.discovery',
    'google_auth_oauthlib',
    'google_auth_oauthlib.flow',
    'google.auth.transport.requests',
    'google.oauth2.credentials',
    'cryptography.hazmat.bindings._rust',
    '_cffi_backend',
    'cffi',
]

tmp_datas, tmp_binaries, tmp_hiddenimports = collect_all('cryptography')
datas += tmp_datas
binaries += tmp_binaries + collect_dynamic_libs('cryptography')
hiddenimports += tmp_hiddenimports

abi3t_dll = Path(sys.base_prefix) / 'abi3t-compat' / 'python3t.dll'
if abi3t_dll.is_file():
    binaries.append((str(abi3t_dll), '.'))

a = Analysis(
    ['desktop.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='JARVIS',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon='static/favicon.ico',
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
    name='JARVIS',
)
