"""用 Qt 离屏后端检查窗口策略。macOS 原生菜单、Dock 交互另需真机验证。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from pages import main_page, settings_page
from tools import notes_tool, shutdown_all_tools


class ViewerWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        if cls.app is None:
            cls.app = QApplication(["viewer-windows", "-platform", "offscreen"])
            cls.addClassCleanup(cls.app.shutdown)

    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("config._FILE", str(home / "config.json")))
        self.enterContext(patch("pages.account.state_file", return_value=home / "state.json"))
        self.enterContext(patch("tools.tool_common._TOOLS_PAGE"))
        self.enterContext(patch("util.theme.on_change"))
        self.enterContext(patch("tools.notes_tool.log_dir", return_value=home))
        self.addCleanup(self.app.setQuitOnLastWindowClosed, self.app.quitOnLastWindowClosed())
        self.addCleanup(shutdown_all_tools)

    def window(self, platform):
        for module in (main_page, settings_page, notes_tool):
            self.enterContext(patch.object(module, "sys", SimpleNamespace(platform=platform)))
        window = main_page.MainPage()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        return window

    def test_mac_uses_native_window_and_shared_menu(self):
        win = self.window("darwin")
        self.assertFalse(win.windowFlags() & Qt.FramelessWindowHint)
        self.assertIsNone(win.findChild(main_page.TitleBar))
        self.assertIsNone(win._mac_menu.parent())
        actions = win._mac_menu.actions()[0].menu().actions()
        prefs = next(a for a in actions if a.menuRole() == QAction.PreferencesRole)
        self.assertTrue(any(a.menuRole() == QAction.QuitRole for a in actions))
        prefs.trigger()
        self.assertTrue(win.isVisible())
        self.assertIs(win._stack.currentWidget(), win._settings_page)
        notes = notes_tool.NotesTool()
        keys = [item.key() for item in notes.findChildren(QShortcut)]
        self.assertIn(QKeySequence("Ctrl+Shift+M"), keys)
        self.assertNotIn(QKeySequence("Ctrl+M"), keys)
        self.assertIn(QKeySequence(QKeySequence.New), keys)

    def test_tray_restores_main_window_and_quit_is_not_intercepted(self):
        win = self.window("darwin")
        win.show()
        with (patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True),
              patch.object(win._tray, "show"), patch.object(win._tray, "hide"),
              patch.object(QApplication, "quit") as quit_app):
            self.assertFalse(win.close())
            self.assertFalse(win.isVisible())
            show, _, quit_action = win._tray.contextMenu().actions()
            show.trigger()
            self.assertTrue(win.isVisible())
            quit_action.trigger()
            event = QCloseEvent()
            win.closeEvent(event)
            self.assertTrue(event.isAccepted())
            quit_app.assert_called_once()

    def test_no_tray_does_not_leave_unreachable_windows(self):
        win = self.window("win32")
        self.assertTrue(win.windowFlags() & Qt.FramelessWindowHint)
        self.assertIsNotNone(win.findChild(main_page.TitleBar))
        with (patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False),
              patch.object(win, "_quit_application") as quit_app):
            win.apply_minimize_to_tray_setting(True)
            self.assertTrue(self.app.quitOnLastWindowClosed())
            self.assertTrue(win.close())
            quit_app.assert_called_once()
