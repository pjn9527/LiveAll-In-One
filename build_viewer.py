"""从项目虚拟环境构建单文件看播版，所有中间产物都在 build/ 内。"""
import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"


def main():
    BUILD.mkdir(exist_ok=True)
    icon = BUILD / "viewer.ico"
    logo = QImage(str(ROOT / "image" / "icon.png"))
    if not logo.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(icon), "ICO"):
        raise RuntimeError("不能生成 Windows 图标")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BUILD / "packaging-tools")
    env["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "cache")
    command = [
        sys.executable, "-B", "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
        "--name", "LiveAIO", "--icon", str(icon), "--log-level", "WARN",
        "--distpath", str(BUILD / "viewer-dist"), "--workpath", str(BUILD / "viewer-work"),
        "--specpath", str(BUILD / "viewer-spec"), "--paths", str(ROOT),
        "--hidden-import", "google._upb._message",
        "--collect-data", "playwright",
    ]
    for name in ("listener.listener3", "listener.listener4", "mitmproxy", "mitmproxy_rs", "pydivert"):
        command += ["--exclude-module", name]
    # 仅打包公开资源。禁止整体复制工程、配置、登录状态和历史日志。
    for filename, target in (("listener/prepare_reply.js", "listener"),
                             ("gift/gift_info.json", "gift"), ("gift/icon/*.png", "gift/icon"),
                             ("image/icon.png", "image"), ("LICENSE", ".")):
        command += ["--add-data", f"{ROOT / filename}{os.pathsep}{target}"]
    subprocess.run([*command, str(ROOT / "viewer_main.py")], cwd=ROOT, env=env, check=True)
    print(BUILD / "viewer-dist" / "LiveAIO.exe")


if __name__ == "__main__":
    main()
