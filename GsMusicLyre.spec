# -*- mode: python ; coding: utf-8 -*-
import os

extra_datas = [('web', 'web'), ('GsMusicLyre.ico', '.')]
if os.path.isdir('songs') and os.listdir('songs'):
    extra_datas.append(('songs', 'songs'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=extra_datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'customtkinter', 'pywin32', 'win32api', 'win32con', 'pywintypes', 'pythoncom',
        'numpy', 'scipy', 'pandas', 'matplotlib', 'cryptography', 'PIL',
        'sqlite3', 'unittest', 'pydoc', 'doctest', 'pdb', 'xmlrpc'
    ],
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='GsMusicLyre',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='GsMusicLyre.ico',
    uac_admin=False,
)
