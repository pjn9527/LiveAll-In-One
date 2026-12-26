import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import config
from pages.settings_page import SystemSettings


class BrowserSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        if cls.app is None:
            cls.app = QApplication(["browser-settings", "-platform", "offscreen"])
            cls.addClassCleanup(cls.app.shutdown)

    def setUp(self):
        self.enterContext(patch("util.theme.on_change"))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        self.enterContext(patch.object(config, "_FILE", str(self.path)))

    def panel(self):
        panel = SystemSettings()
        self.addCleanup(panel.deleteLater)
        return panel

    def test_old_or_unknown_preference_defaults_to_auto_without_writing(self):
        self.assertEqual(self.panel()._browser.currentText(), "自动")
        self.assertFalse(self.path.exists())
        for value in (None, "unknown", ["chrome"]):
            with self.subTest(value=value):
                config.set("viewer_browser", value)
                self.assertEqual(config.viewer_browser(), "auto")
                self.assertEqual(self.panel()._browser.currentText(), "自动")
                self.assertEqual(config.get("viewer_browser"), value)

    def test_selection_survives_reopening_and_preserves_other_settings(self):
        existing = {"route": "edge", "minimize_to_tray": False}
        self.path.write_text(json.dumps(existing), encoding="utf-8")
        panel = self.panel()
        for label, channel in (("Google Chrome", "chrome"), ("Microsoft Edge", "msedge"), ("自动", "auto")):
            with self.subTest(label=label):
                panel._browser._select(label)
                self.assertEqual(config.viewer_browser(), channel)
                self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                                 dict(existing, viewer_browser=channel))
                panel = self.panel()
                self.assertEqual(panel._browser.currentText(), label)
                self.assertIn("下次", panel._browser_hint.text())

    def test_failed_save_restores_previous_selection(self):
        config.set("viewer_browser", "chrome")
        panel = self.panel()
        with patch.object(config, "_write", side_effect=PermissionError):
            panel._browser._select("Microsoft Edge")
        self.assertEqual(config.viewer_browser(), "chrome")
        self.assertEqual(panel._browser.currentText(), "Google Chrome")
        self.assertIn("未能保存", panel._browser_hint.text())
