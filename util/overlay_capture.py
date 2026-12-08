"""为 Qt 窗口预留 Alpha 通道。"""
from PySide6.QtGui import QSurfaceFormat

_app_prepared = False


def prepare_app_alpha_format() -> None:
    """在 QApplication 创建前调用一次。"""
    global _app_prepared
    if _app_prepared:
        return
    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)
    _app_prepared = True
