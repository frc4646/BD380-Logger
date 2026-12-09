"""Render the app icon to an .iconset folder.

Usage: python packaging/make_icon.py <out.iconset>
Then:  iconutil -c icns <out.iconset>
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from bd380.gui.icon import render


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "BD380Logger.iconset")
    out.mkdir(parents=True, exist_ok=True)
    _app = QGuiApplication(sys.argv[:1])
    for base in (16, 32, 128, 256, 512):
        render(base).save(str(out / f"icon_{base}x{base}.png"))
        render(base * 2).save(str(out / f"icon_{base}x{base}@2x.png"))


if __name__ == "__main__":
    main()
