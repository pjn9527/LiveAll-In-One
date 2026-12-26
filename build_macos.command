#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then
    echo "请在 macOS 上构建 LiveAIO。"
    exit 1
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PYTHON="${LIVEAIO_PYTHON:-python3.12}"
if ! command -v "$PYTHON" >/dev/null; then
    echo "请先安装 Python 3.12，再重新运行本文件。详见 docs/macos.md。"
    exit 1
fi
venv="build/mac-venv-$(uname -m)"
"$PYTHON" -m venv "$venv"
python="$venv/bin/python"
"$python" -m pip install --only-binary=:all: -r requirements-viewer.txt pyinstaller==6.22.3
"$python" build_viewer.py
"$python" tests/check_mac_bundle.py
open -R "$PWD/build/viewer-dist/LiveAIO.app"
