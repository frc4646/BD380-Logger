# PyInstaller spec for the BD380 Logger macOS app.
# Build with: packaging/build_macos.sh

import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "bd380" / "__init__.py").read_text()).group(1)
ICON = ROOT / "build" / "BD380Logger.icns"

a = Analysis(
    [str(ROOT / "packaging" / "bd380_gui.py")],
    pathex=[str(ROOT)],
    hiddenimports=collect_submodules("bleak.backends.corebluetooth"),
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BD380 Logger",
    console=False,
    argv_emulation=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name="BD380 Logger")

app = BUNDLE(
    coll,
    name="BD380 Logger.app",
    icon=str(ICON) if ICON.exists() else None,
    bundle_identifier="io.github.bd380logger",
    version=VERSION,
    info_plist={
        "CFBundleName": "BD380 Logger",
        "CFBundleDisplayName": "BD380 Logger",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSBluetoothAlwaysUsageDescription":
            "BD380 Logger connects to your SkyRC BD380 over Bluetooth to record discharge tests.",
    },
)
