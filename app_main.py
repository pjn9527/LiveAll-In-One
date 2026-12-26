"""LiveAIO 主程序（提权完成后加载）。"""
from __future__ import annotations

import asyncio
import sys

from PySide6.QtCore import QObject, QThread, QTimer, QtMsgType, Signal, qInstallMessageHandler
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from gift.gift_info import observe_gift
from util.overlay_capture import prepare_app_alpha_format
from util.log_util import ensure_console_logging, ensure_startup_log, get_tagged_logger
from util.models import GiftMessage, GiftProgressMessage, RoomEnterStatusMessage
from util.paths import app_root, resource_root, state_file as default_state_file, viewer_only
from util.playwright_bootstrap import system_channels
from util.room_anchors import record_anchor

APP_NAME = "LiveAIO"
logger = get_tagged_logger("main", __name__)


def _qt_msg_handler(msg_type, _, msg):
    if "Fixedsys" in msg or "CreateFontFaceFromHDC" in msg:
        return
    if msg_type in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg):
        print(msg)
    elif msg_type == QtMsgType.QtWarningMsg:
        print(f"Qt Warning: {msg}", file=sys.stderr)
    else:
        print(f"Qt: {msg}", file=sys.stderr)


def _set_process_name(name: str) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        SetProcessDescription = ctypes.windll.kernel32.SetProcessDescription
        SetProcessDescription.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR)
        SetProcessDescription.restype = wintypes.HRESULT
        SetProcessDescription(
            ctypes.windll.kernel32.GetCurrentProcess(), name,
        )
    except Exception:
        pass


def _load_app_icon() -> QIcon | None:
    icon_path = resource_root() / "image" / "icon.png"
    if not icon_path.is_file():
        return None
    icon = QIcon(str(icon_path))
    # QIcon.isNull() 只表示对象是否初始化；用 pixmap 可验证资源是否可实际解码渲染。
    if icon.pixmap(64, 64).isNull():
        return None
    return icon


class ListenerThread(QThread):
    message_received = Signal(object)
    status_changed = Signal(bool)
    room_changed = Signal(str)
    browser_opened = Signal(str)
    anchor_changed = Signal(str, object)

    def __init__(
        self,
        live_id: str,
        route: str = "2",
        state_file: str = "",
        headless: bool = True,
        debug: bool = False,
        force_system: bool = False,
        browser_channel: str = "auto",
    ):
        super().__init__()
        self._live_id = live_id
        self._route = route
        self._state_file = state_file or str(default_state_file())
        self._headless = headless
        self._debug = debug
        self._browser_channel = browser_channel
        self._force_system = force_system or browser_channel in ("msedge", "chrome")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._viewer_task: asyncio.Task | None = None
        self.error = ""

    def run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            ensure_console_logging()
            logger.info("Listener 线程启动，线路=%s", self._route)
            self._loop.run_until_complete(self._listen())
        except asyncio.CancelledError:
            pass
        except RuntimeError as e:
            if "Event loop stopped before Future completed" not in str(e):
                self.error = str(e)
                logger.error("Listener 线程异常: %s", e)
        except Exception as e:
            self.error = str(e)
            logger.error("Listener 线程异常: %s", e)
        finally:
            if self._route == "3":
                try:
                    from listener.listener3 import _teardown_local_redirector
                    if self._loop and not self._loop.is_closed():
                        self._loop.run_until_complete(_teardown_local_redirector())
                except Exception:
                    pass
            try:
                if self._loop and not self._loop.is_closed():
                    pending = [t for t in asyncio.all_tasks(self._loop) if not t.done()]
                    for t in pending:
                        t.cancel()
                    if pending:
                        self._loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
            except Exception:
                pass
            # Windows Proactor：关 loop 前收尾 asyncgen / executor，给管道 transport 收尾机会
            try:
                if self._loop and not self._loop.is_closed():
                    self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            except Exception:
                pass
            try:
                if self._loop and not self._loop.is_closed() and hasattr(
                    self._loop, "shutdown_default_executor"
                ):
                    self._loop.run_until_complete(self._loop.shutdown_default_executor())
            except Exception:
                pass
            try:
                if self._loop and not self._loop.is_closed():
                    self._loop.run_until_complete(asyncio.sleep(0.05))
            except Exception:
                pass
            try:
                if self._loop and not self._loop.is_closed():
                    self._loop.close()
            except Exception:
                pass
            self._loop = None

    def _on_message(self, msg):
        if isinstance(msg, GiftProgressMessage):
            # 部分礼物只有首条消息。学习目录与确认数量是两件独立的事。
            gift = msg.gift
            if gift.gift_id:
                observe_gift(gift.gift, gift.gift_id, gift.reported_unit_diamonds)
        elif isinstance(msg, GiftMessage):
            observe_gift(msg.gift, msg.gift_id, msg.reported_unit_diamonds)
        elif isinstance(msg, RoomEnterStatusMessage) and msg.anchor:
            room = self._live_id
            if self._route not in ("edge", "1", "2"):
                room = msg.web_room_id or msg.id_str
            if room and (not msg.web_room_id or room in (msg.web_room_id, msg.id_str)):
                anchor = record_anchor(room, msg.anchor)
                logger.info("直播间 %s · %s", room, anchor.display_text())
                self.anchor_changed.emit(room, anchor)
        self.message_received.emit(msg)

    def _follow_room(self, room: str):
        self._live_id = room
        self.room_changed.emit(room)

    async def _listen(self):
        if self.isInterruptionRequested():
            return
        if self._route == "edge":
            from listener.edge_viewer import follow_rooms
            self._viewer_task = asyncio.current_task()
            if not self.isInterruptionRequested():
                await follow_rooms(
                    self._state_file, self._follow_room, self._on_message,
                    initial_room=self._live_id, channel=self._browser_channel,
                    on_browser=self.browser_opened.emit,
                )
            return
        if self._route == "4":
            from listener.listener4 import start_listener
            await start_listener(
                callback=self._on_message,
                on_status=lambda c: self.status_changed.emit(c),
            )
            return
        if self._route == "3":
            from listener.listener3 import start_listener
            await start_listener(
                callback=self._on_message,
                on_status=lambda c: self.status_changed.emit(c),
            )
            return
        if self._route == "1":
            from listener.listener1 import _run
        else:
            from listener.listener2 import _run
        await _run(
            live_id=self._live_id,
            callback=self._on_message,
            state_file=self._state_file,
            headless=self._headless,
            debug=self._debug,
            on_status=lambda c: self.status_changed.emit(c),
            force_system=self._force_system,
            browser_channel=self._browser_channel,
        )

    def stop(self):
        self.requestInterruption()
        if self._route == "edge":
            if self._viewer_task and self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._viewer_task.cancel)
            return
        if self._route == "4":
            try:
                from listener.listener4 import request_listener_stop
                if request_listener_stop():
                    return
            except Exception:
                pass
        if self._route == "1":
            try:
                from listener.listener1 import request_listener_stop
                if request_listener_stop():
                    return
            except Exception:
                pass
        if self._route == "2":
            try:
                from listener.listener2 import request_listener_stop
                if request_listener_stop():
                    return
            except Exception:
                pass
        if self._loop and not self._loop.is_closed():
            if self._route == "3":
                import listener.listener3 as l3
                try:
                    fut = asyncio.run_coroutine_threadsafe(l3.shutdown(), self._loop)
                    fut.result(timeout=8)
                except Exception:
                    pass
            if self._loop.is_running():
                self._loop.call_soon_threadsafe(self._loop.stop)


class App(QObject):
    message_received = Signal(object)
    status_changed = Signal(bool)

    def __init__(self, argv: list):
        super().__init__()
        self._qt = QApplication(argv)
        self._qt.setApplicationName(APP_NAME)
        self._qt.setApplicationDisplayName(APP_NAME)
        self._qt.setOrganizationName(APP_NAME)
        icon = _load_app_icon()
        if icon is not None:
            self._qt.setWindowIcon(icon)
        import config as _cfg
        self._qt.setQuitOnLastWindowClosed(not _cfg.get("minimize_to_tray", True))
        _set_process_name(APP_NAME)
        self._thread: ListenerThread | None = None
        self._pending_connect: tuple[str, str] | None = None
        self._stopping = False

        from pages.main_page import MainPage
        self._win = MainPage()
        from pages.account import account_session
        self._account = account_session()
        self._account.signed_out.connect(self._on_logout)
        if icon is not None:
            self._win.setWindowIcon(icon)

        self.message_received.connect(self._win.broadcast_message)
        self.status_changed.connect(self._win.broadcast_status)

        from pages.home_page import HomePage
        home = self._win.get_page(HomePage)
        if home:
            home.set_callbacks(
                on_connect=self.connect,
                on_disconnect=self.stop_listener,
            )

    def connect(self, live_id: str, route: str = "2"):
        from pages.home_page import HomePage
        home = self._win.get_page(HomePage)
        if home:
            home.preempt_other_listeners(route)

        self._pending_connect = (live_id, route)
        logger.info("请求连接 listener，线路=%s", route)
        if self._thread and not self._thread.isRunning():
            self._thread = None
        if self._thread and self._thread.isRunning():
            if home:
                home.begin_listener_switch(route)
            if not self._stopping:
                self._stopping = True
                self._stop_listener()
            return
        if home:
            home.end_listener_switch()
        self._start_listener()

    def _start_listener(self) -> None:
        pending = self._pending_connect
        if not pending:
            return
        live_id, route = pending
        self._pending_connect = None

        import config as _cfg
        force_system = viewer_only() or bool(_cfg.get("use_system_browser", False))
        self._stopping = False
        self._thread = ListenerThread(live_id, route=route, force_system=force_system,
                                      browser_channel=_cfg.viewer_browser())
        self._thread.message_received.connect(self._on_stream_message)
        self._set_tool_room(live_id if route in ("1", "2") else "")
        self._thread.anchor_changed.connect(self._on_anchor)
        self._thread.status_changed.connect(self.status_changed)
        self._account.set_viewer_open(route == "edge")
        if route == "edge":
            self._thread.browser_opened.connect(self._on_browser_opened)
            self._thread.room_changed.connect(self._on_follow_room)
        self._thread.finished.connect(self._on_listener_finished)
        self._thread.start()

    def _set_tool_room(self, room: str) -> None:
        from pages.tools_page import ToolsPage
        self._win.get_page(ToolsPage).set_room(room)

    def _on_stream_message(self, msg) -> None:
        thread = self.sender()
        if not thread or thread is not self._thread or self._stopping:
            return
        if isinstance(msg, RoomEnterStatusMessage) and thread._route in ("3", "4"):
            self._set_tool_room(msg.web_room_id or msg.id_str)
        self.message_received.emit(msg)

    def _on_browser_opened(self, channel: str) -> None:
        thread = self.sender()
        if thread is self._thread and thread is not None and not self._stopping:
            from pages.home_page import HomePage
            self._win.get_page(HomePage).follow_page.set_browser(
                channel, fallback=channel != system_channels(thread._browser_channel)[0])

    def _on_follow_room(self, room: str) -> None:
        if self.sender() is self._thread and not self._stopping:
            self._set_tool_room(room)
            from pages.home_page import HomePage
            home = self._win.get_page(HomePage)
            home.follow_page.set_room(room)

    def _on_anchor(self, room: str, anchor) -> None:
        thread = self.sender()
        if thread is self._thread and thread is not None and not self._stopping:
            from pages.home_page import HomePage
            self._win.get_page(HomePage).show_room_anchor(thread._route, room, anchor)

    def _on_logout(self) -> None:
        account_routes = ("edge", "1", "2")
        if self._pending_connect and self._pending_connect[1] in account_routes:
            self._cancel_pending()
        if self._thread and self._thread._route in account_routes and not self._stopping:
            self._stop_listener()

    def _on_listener_finished(self) -> None:
        thread = self.sender()
        if not isinstance(thread, QThread):
            return
        if thread is not self._thread:
            thread.deleteLater()
            return
        pending = self._pending_connect
        self._thread = None
        self._set_tool_room("")
        if thread._route == "edge":
            self._account.set_viewer_open(False)
        self._stopping = False
        if thread.isRunning():
            thread.wait(3000)
        thread.deleteLater()
        from pages.home_page import HomePage
        home = self._win.get_page(HomePage)
        if home:
            home.end_listener_switch()
            if not pending:
                home.clear_listener_state(thread._route)
                if thread._route == "edge" and thread.error:
                    home.follow_page.show_error(thread.error)
        if pending:
            self._start_listener()

    def _stop_listener(self) -> None:
        thread = self._thread
        if not thread or not thread.isRunning():
            return
        self._stopping = True
        thread.stop()

    def _cancel_pending(self) -> None:
        if self._pending_connect:
            _, route = self._pending_connect
            self._pending_connect = None
            from pages.home_page import HomePage
            self._win.get_page(HomePage).clear_listener_state(route)

    def stop_listener(self, *, switching: bool = False) -> None:
        if not switching:
            self._cancel_pending()
        if self._stopping:
            return
        logger.info("请求断开 listener%s", "（切换线路）" if switching else "")
        self._stop_listener()

    def disconnect(self, *, switching: bool = False) -> None:
        self.stop_listener(switching=switching)

    def disconnect_and_wait(self, timeout_ms: int = 5000) -> None:
        self._pending_connect = None
        thread = self._thread
        if not thread:
            return
        if thread.isRunning():
            self._stopping = True
            thread.stop()
            if not thread.wait(timeout_ms) and thread._route == "edge":
                # 浏览器和 Playwright 清理有各自的超时；持有线程直到窗口实际关闭。
                thread.wait()
        self._thread = None
        self._stopping = False

    def run(self) -> int:
        self._win.show()
        result = self._qt.exec()
        self.disconnect_and_wait()
        return result


def _warmup_background() -> None:
    from util.playwright_bootstrap import configure_playwright_browsers, log_browser_mode
    configure_playwright_browsers(app_root())
    log_browser_mode()


def _defer_save_location() -> None:
    try:
        from listener.listener4 import save_location
        save_location()
    except Exception:
        pass


def run_app() -> int:
    ensure_startup_log()
    prepare_app_alpha_format()
    qInstallMessageHandler(_qt_msg_handler)
    logger.info("%s 启动", APP_NAME)

    if sys.platform == "win32" and not viewer_only():
        from util.browser_trim import trim_playwright_browsers
        trim_playwright_browsers(app_root() / "browsers")

    app = App(sys.argv)
    QTimer.singleShot(0, _warmup_background)
    if viewer_only() and sys.argv[1:2] == ["--open-notes"]:
        # 仅在切换版本时显式传入当前房间，一般启动不自动看播，也不存储上次房间。
        from pages.tools_page import ToolsPage
        from tools import get_tools
        page = app._win.get_page(ToolsPage)
        page._open_tool(next(meta for meta in get_tools() if meta.name == "弹幕便签"))
        if len(sys.argv) == 4 and sys.argv[2] == "--resume-room":
            room = sys.argv[3]
            if room.isascii() and room.isdigit() and len(room) <= 20:
                from pages.home_page import HomePage
                app._win.get_page(HomePage)._enter_route("edge")
                QTimer.singleShot(0, lambda: app.connect(room, "edge"))
    if sys.platform == "win32" and not viewer_only():
        QTimer.singleShot(0, _defer_save_location)
    return app.run()
