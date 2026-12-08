"""工具窗口的单例管理与退出清理。"""
from __future__ import annotations

from typing import Callable

from util.log_util import get_tagged_logger

logger = get_tagged_logger("工具", "tools.common")

_TOOLS_PAGE = None


class ToolSingleton:
    """工具窗单例 mixin：配合 QMainWindow，避免重复 __new__/__init__ 样板。"""

    _instance = None

    def __new__(cls, parent=None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @staticmethod
    def guard_init(obj) -> bool:
        if getattr(obj, "_initialized", False):
            return False
        obj._initialized = True
        return True


def bind_tools_page(page) -> None:
    global _TOOLS_PAGE
    _TOOLS_PAGE = page


def unregister_tool_from_page(tool_name: str) -> None:
    page = _TOOLS_PAGE
    if page is not None and hasattr(page, "unregister_tool"):
        page.unregister_tool(tool_name)


def release_tool_singleton(
    tool_cls: type,
    *,
    cleanup: Callable | None = None,
) -> None:
    inst = getattr(tool_cls, "_instance", None)
    if inst is None:
        return
    if cleanup is not None:
        cleanup(inst)
    tool_cls._instance = None
    if hasattr(inst, "_initialized"):
        inst._initialized = False


def shutdown_all_tools() -> None:
    """退出主程序时关闭已打开的工具窗口。"""
    from tools import get_tools

    closed = 0
    for meta in get_tools():
        inst = getattr(meta.cls, "_instance", None)
        if inst is None:
            continue
        cleanup = getattr(inst, "_cleanup_for_release", None)
        inst.close()
        release_tool_singleton(meta.cls, cleanup=cleanup)
        unregister_tool_from_page(meta.name)
        closed += 1
    if closed:
        logger.info("已关闭 %d 个工具窗口", closed)
