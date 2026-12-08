"""主页和设置共用同一个助手账号及登录窗口。"""
import asyncio

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

import util.theme as theme
from listener.login import get_login_ui_state, login_async, logout
from util.paths import state_file


class _LoginThread(QThread):
    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = str(path)
        self.error = ""
        self.loop = None
        self.task = None

    async def _login(self):
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.current_task()
        if not self.isInterruptionRequested() and not await login_async(self.path):
            self.error = "登录未完成或已取消"

    def run(self):
        try:
            asyncio.run(self._login())
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.error = f"登录失败：{exc}"

    def stop(self):
        self.requestInterruption()
        if self.loop and self.task and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                pass  # 登录线程已经退出


class AccountSession(QObject):
    changed = Signal()
    signed_out = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.path = state_file()
        self.worker = None
        self.error = ""
        self.viewer_open = False
        parent.aboutToQuit.connect(self._shutdown)

    def set_viewer_open(self, opened):
        if self.viewer_open != opened:
            self.viewer_open = opened
            self.changed.emit()

    def login(self):
        if self.worker is not None:
            return
        self.error = ""
        self.worker = _LoginThread(self.path, self)
        self.worker.finished.connect(self._login_done)
        self.changed.emit()
        self.worker.start()

    def _login_done(self):
        self.error = self.worker.error
        self.worker.deleteLater()
        self.worker = None
        self.changed.emit()

    def logout(self):
        if self.worker is not None:
            return
        try:
            logout(str(self.path))
        except OSError as exc:
            self.error = f"退出失败：{exc}"
        else:
            self.error = ""
            self.signed_out.emit()
        self.changed.emit()

    def _shutdown(self):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait()


def account_session() -> AccountSession:
    app = QApplication.instance()
    session = app.findChild(AccountSession, options=Qt.FindDirectChildrenOnly)
    return session if session is not None else AccountSession(app)


class AccountControls(QWidget):
    def __init__(self):
        super().__init__()
        self.session = account_session()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.login_btn = QPushButton("登录")
        self.logout_btn = QPushButton("退出登录")
        self.logout_btn.setToolTip("退出助手账号，并关闭正在使用它的直播连接")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.status, 1)
        for btn, action in ((self.login_btn, self.session.login), (self.logout_btn, self.session.logout)):
            btn.setFixedHeight(34)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(action)
            row.addWidget(btn)
        self.session.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        busy = self.session.worker is not None
        text, can_login = get_login_ui_state(str(self.session.path))
        if self.session.viewer_open and can_login:
            text = "本次看播可在 Edge 窗口内登录"
        self.status.setText("正在登录…" if busy else self.session.error or text)
        self.login_btn.setVisible(busy or (can_login and not self.session.viewer_open))
        self.login_btn.setEnabled(not busy)
        self.logout_btn.setVisible(not busy and (self.session.viewer_open or self.session.path.is_file()))
        self.login_btn.setStyleSheet(theme.qss_outlined(h=34))
        self.logout_btn.setStyleSheet(theme.qss_outlined(h=34))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
