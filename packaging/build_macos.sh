#!/usr/bin/env bash
# Build "BD380 Logger.app" into dist/.
#   packaging/build_macos.sh            # uses .venv/bin/python
#   PYTHON=python3 packaging/build_macos.sh
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-.venv/bin/python}"

"$PYTHON" -m pip install --quiet -e . "pyinstaller>=6.10"

mkdir -p build
rm -rf build/BD380Logger.iconset
"$PYTHON" packaging/make_icon.py build/BD380Logger.iconset
iconutil -c icns build/BD380Logger.iconset -o build/BD380Logger.icns

"$PYTHON" -m PyInstaller --noconfirm --clean \
    --distpath dist --workpath build/pyinstaller \
    packaging/BD380Logger.spec

# Ad-hoc sign the whole bundle so macOS keeps the Bluetooth permission across launches.
codesign --force --deep --sign - "dist/BD380 Logger.app"

echo
echo "Built: dist/BD380 Logger.app"
echo "Install: drag it to /Applications (or: ditto \"dist/BD380 Logger.app\" \"/Applications/BD380 Logger.app\")"
