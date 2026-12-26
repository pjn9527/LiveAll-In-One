"""Run the packaged app from a fresh extraction, without real accounts or network pages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def check(mode, *, universal=False):
    if sys.platform != "darwin":
        raise SystemExit("请在 macOS 上运行 .app 自检。")
    dist = Path(__file__).resolve().parents[1] / "build" / "viewer-dist"
    label = "universal2" if universal else platform.machine()
    archive = dist / f"LiveAIO-macOS-{label}.zip"
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    assert archive.with_suffix(".zip.sha256").read_text("ascii").split()[0] == digest
    with tempfile.TemporaryDirectory(prefix="LiveAIO Mac 测试 ") as temp:
        root = Path(temp)
        subprocess.run(["ditto", "-x", "-k", archive, root], check=True)
        app = root / "LiveAIO.app"
        executable = app / "Contents" / "MacOS" / "LiveAIO"
        assert os.access(executable, os.X_OK)
        assert not any(p.name in {"state.json", "config.json", "proxy_shell.exe"} for p in app.rglob("*"))
        env = dict(os.environ, HOME=temp, TMPDIR=temp, TEMP=temp, TMP=temp)
        # 不允许开发环境的 Python 模块、外置 Node 或浏览器目录掩盖漏打包的问题。
        for name in ("PYTHONPATH", "PYTHONHOME", "PLAYWRIGHT_NODEJS_PATH", "PLAYWRIGHT_BROWSERS_PATH"):
            env.pop(name, None)
        result = subprocess.run([executable, "--self-test", mode], cwd=root, env=env, timeout=150)
        reports = list(root.glob("LiveAIO-check-*/result.json"))
        if len(reports) != 1:
            raise RuntimeError(f"看播版未能完成自检，退出码 {result.returncode}")
        report = json.loads(reports[0].read_text("utf-8"))
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        result.check_returncode()
        assert report["ok"] and report["gift_images"] >= 426
        assert all(report[k] == "ok" for k in ("note_queue", "gift_notes", "manual_entry", "reply_draft_offline"))
        if mode == "both":
            assert report["chrome_offline"] and report["edge_offline"]
        assert report.get("chrome_offline") or report.get("edge_offline")
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
    print(f"{archive.name}  SHA-256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universal", action="store_true")
    parser.add_argument("mode", nargs="?", choices=("auto", "chrome", "msedge", "both"), default="auto")
    args = parser.parse_args()
    check(args.mode, universal=args.universal)
