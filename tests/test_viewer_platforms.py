import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import build_viewer
from util import features, paths, playwright_bootstrap
from viewer_main import prepare


class ViewerPlatformTests(unittest.TestCase):
    def test_universal_build_checks_helper_binaries_too(self):
        with (tempfile.TemporaryDirectory() as temp,
              patch("build_viewer.subprocess.check_output", return_value="x86_64 arm64\n") as lipo):
            app = Path(temp) / "LiveAIO.app"
            node = app / "Contents/Frameworks/playwright/driver/node"
            node.parent.mkdir(parents=True)
            node.write_bytes(bytes.fromhex("cafebabe"))
            node.chmod(0o755)
            build_viewer.verify_mac_libraries(app)
            lipo.return_value = "x86_64\n"
            with self.assertRaisesRegex(RuntimeError, "node"):
                build_viewer.verify_mac_libraries(app)
            with self.assertRaisesRegex(RuntimeError, "node"):
                build_viewer.verify_mac_libraries(app, {"arm64"})
            lipo.return_value = "arm64\n"
            build_viewer.verify_mac_libraries(app, {"arm64"})

    def test_cross_build_requests_arm64_explicitly(self):
        with patch.object(build_viewer, "sys", SimpleNamespace(platform="darwin", executable="python")):
            args = build_viewer.build_command(Path("icon"), mac_target="arm64")
            self.assertEqual(args[args.index("--target-arch") + 1], "arm64")

    def test_mac_architecture_check_accepts_universal_and_rejects_wrong_arch(self):
        executable = Path("LiveAIO.app/Contents/MacOS/LiveAIO")
        with patch("build_viewer.subprocess.check_output", return_value="x86_64 arm64\n") as lipo:
            build_viewer.verify_mac_arch(executable, "arm64")
            lipo.assert_called_once_with(["lipo", "-archs", executable], text=True)
            lipo.return_value = "x86_64\n"
            with self.assertRaisesRegex(RuntimeError, "arm64"):
                build_viewer.verify_mac_arch(executable, "arm64")

    def test_mac_data_outside_bundle_survives_update(self):
        with (tempfile.TemporaryDirectory() as temp,
              patch.object(Path, "home", return_value=Path(temp)),
              patch.object(paths, "sys", SimpleNamespace(platform="darwin", _MEIPASS=temp)),
              patch.object(paths, "_viewer_home", None)):
            root = paths.default_viewer_home()
            self.assertEqual(root, Path(temp) / "Library/Application Support/LiveAIO/Viewer")
            catalog = Path(temp) / "gift/gift_info.json"
            catalog.parent.mkdir()
            catalog.write_text("{}", encoding="utf-8")
            prepare(root)
            self.assertEqual(paths.resource_root(), Path(temp))
            self.assertEqual(paths.config_file(), root / "config.json")
            self.assertEqual(paths.log_dir(), root / "log")
            self.assertEqual(paths.state_file(), root / "state.json")
            local = root / "gift/gift_info.json"
            self.assertEqual(local.read_text("utf-8"), "{}")
            local.write_text('{"learned":1}', encoding="utf-8")
            paths.state_file().write_text("test", encoding="utf-8")
            prepare(root)
            self.assertEqual(local.read_text("utf-8"), '{"learned":1}')
            self.assertEqual(paths.state_file().read_text("utf-8"), "test")
            self.assertEqual(catalog.read_text("utf-8"), "{}")

    def test_windows_keeps_existing_profile(self):
        with (patch.object(paths, "sys", SimpleNamespace(platform="win32")),
              patch.dict(os.environ, {"LOCALAPPDATA": "local"})):
            self.assertEqual(paths.default_viewer_home(), Path("local/LiveAIO/Viewer"))

    def test_mac_never_offers_windows_capture_routes_or_windows_user_agent(self):
        mac = SimpleNamespace(platform="darwin")
        with (patch.object(features, "sys", mac), patch.object(features, "viewer_only", return_value=False),
              patch.object(playwright_bootstrap, "sys", mac)):
            self.assertFalse(features.route3_enabled())
            self.assertEqual(features.picker_routes(), ("edge", "1", "2"))
            self.assertEqual(playwright_bootstrap.legacy_browser_options(), {})
            self.assertEqual(playwright_bootstrap.system_channels("msedge"), ("msedge",))
            self.assertIn("优先打开 Chrome", playwright_bootstrap.automatic_browser_hint())

    def test_platform_packaging_uses_explicit_resources_only(self):
        for target in ("darwin", "win32"):
            with self.subTest(target=target), patch.object(
                    build_viewer, "sys", SimpleNamespace(platform=target, executable="python")):
                args = build_viewer.build_command(Path("icon"))
                self.assertIn("--onedir" if target == "darwin" else "--onefile", args)
                self.assertEqual("--osx-bundle-identifier" in args, target == "darwin")
                self.assertEqual(args[-1], str(build_viewer.ROOT / "viewer_main.py"))
                data = [args[i + 1].rsplit(os.pathsep, 1)[0] for i, a in enumerate(args) if a == "--add-data"]
                self.assertEqual({Path(item).name for item in data}, {
                    "prepare_reply.js", "gift_info.json", "*.png", "icon.png", "LICENSE"})
