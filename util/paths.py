"""运行时根目录（开发目录 / Nuitka 打包目录）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_viewer_home: Path | None = None


def default_viewer_home() -> Path:
    """桌面看播版的可写目录，独立于应用包和启动时的工作目录。"""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ["LOCALAPPDATA"])
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "LiveAIO" / "Viewer"


def use_viewer_home(folder: Path) -> None:
    """单文件看播版把可写数据放在当前用户目录，独立于解包路径。"""
    global _viewer_home
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _viewer_home = folder


def viewer_only() -> bool:
    return _viewer_home is not None


def resource_root() -> Path:
    if viewer_only():
        return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return app_root()


def is_compiled() -> bool:
    if getattr(sys, "frozen", False):
        return True
    try:
        import __main__
        return hasattr(__main__, "__compiled__")
    except Exception:
        return False


def app_root() -> Path:
    """持久化数据目录。源码版仍使用仓库根目录。"""
    if _viewer_home is not None:
        return _viewer_home
    if is_compiled():
        return Path(os.path.abspath(sys.argv[0])).resolve().parent
    return Path(__file__).resolve().parent.parent


def config_file() -> Path:
    return app_root() / "config.json"


def log_dir() -> Path:
    return app_root() / "log"


def room_anchors_file() -> Path:
    return log_dir() / "room_anchors.json"


def state_file() -> Path:
    return app_root() / "state.json"
