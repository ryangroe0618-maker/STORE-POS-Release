# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_submodules
from pathlib import Path


hiddenimports = (
    collect_submodules("shipping_scan")
    + [
        "requests",
    ]
)

datas = [
    ("출고 스캔.py", "."),
    ("README_통합관리.md", "."),
    ("START_WINDOWS.cmd", "."),
    ("업데이트_확인.ps1", "."),
    ("GROW_ERP_강제업데이트.cmd", "."),
    ("GitHub_업데이트.bat", "."),
    ("GROW_ERP_시작.vbs", "."),
]

pos_dir = Path("스퀘어원 행사 pos")
for path in pos_dir.rglob("*"):
    if not path.is_file():
        continue
    if "__pycache__" in path.parts or "cache" in path.parts or path.suffix == ".pyc":
        continue
    if path.name in {"pos_sales.db", "pos_login_cache.json"}:
        continue
    datas.append((str(path), str(path.parent)))

a = Analysis(
    ["실행.py"],
    pathex=[],
    binaries=[],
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
    name="GROW_ERP",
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
    name="GROW_ERP",
)
