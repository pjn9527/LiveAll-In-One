"""在目标平台构建 Windows EXE 或 macOS .app，所有产物位于 build/。"""
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"


def make_icon():
    source = ROOT / "image" / "icon.png"
    if sys.platform == "darwin":
        icon = BUILD / "LiveAIO.icns"
        with tempfile.TemporaryDirectory(dir=BUILD) as temp:
            iconset = Path(temp) / "LiveAIO.iconset"
            iconset.mkdir()
            for size in (16, 32, 128, 256, 512):
                for factor, suffix in ((1, ""), (2, "@2x")):
                    dest = iconset / f"icon_{size}x{size}{suffix}.png"
                    pixels = str(size * factor)
                    subprocess.run(["sips", "-z", pixels, pixels, source, "--out", dest],
                                   check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["iconutil", "-c", "icns", iconset, "-o", icon], check=True)
        return icon

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    icon = BUILD / "viewer.ico"
    logo = QImage(str(source))
    if not logo.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(icon), "ICO"):
        raise RuntimeError("不能生成 Windows 图标")
    return icon


def build_command(icon, *, mac_target=None):
    mac = sys.platform == "darwin"
    command = [
        sys.executable, "-B", "-m", "PyInstaller", "--onedir" if mac else "--onefile",
        "--windowed", "--noupx", "--noconfirm",
        "--name", "LiveAIO", "--icon", str(icon), "--log-level", "WARN",
        "--distpath", str(BUILD / "viewer-dist"), "--workpath", str(BUILD / "viewer-work"),
        "--specpath", str(BUILD / "viewer-spec"), "--paths", str(ROOT),
        "--hidden-import", "google._upb._message",
        "--collect-data", "playwright",
    ]
    if mac:
        command += ["--osx-bundle-identifier", "io.github.pjn9527.liveaio.viewer"]
        if mac_target:
            command += ["--target-arch", mac_target]
    for name in ("listener.listener3", "listener.listener4", "mitmproxy", "mitmproxy_rs", "pydivert"):
        command += ["--exclude-module", name]
    # 仅打包公开资源。禁止整体复制工程、配置、登录状态和历史日志。
    for filename, target in (("listener/prepare_reply.js", "listener"),
                             ("gift/gift_info.json", "gift"), ("gift/icon/*.png", "gift/icon"),
                             ("image/icon.png", "image"), ("LICENSE", ".")):
        command += ["--add-data", f"{ROOT / filename}{os.pathsep}{target}"]
    return [*command, str(ROOT / "viewer_main.py")]


def verify_mac_arch(executable, arch):
    # Xcode 的 lipo 会把 -verify_arch 后的所有参数都当作架构名。
    actual = subprocess.check_output(["lipo", "-archs", executable], text=True).split()
    if arch not in actual:
        raise RuntimeError(f"{executable.name} 的架构为 {actual}，缺少 {arch}")
    print(f"{executable.name}: {', '.join(actual)}")


def archive_mac(dist, *, mac_target=None):
    """保留 .app 符号链接和执行权限，再从压缩包解出一份核对签名。"""
    app = dist / "LiveAIO.app"
    arch = platform.machine()
    if arch not in ("arm64", "x86_64"):
        raise RuntimeError(f"无法识别 Mac 架构 {arch}")
    label = mac_target or arch
    if label not in {"x86_64", "arm64", "universal2"}:
        raise ValueError(label)
    archive = dist / f"LiveAIO-macOS-{label}.zip"
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        root = Path(temp)
        output = root / archive.name
        subprocess.run(["ditto", "-c", "-k", "--keepParent", app, output], check=True)
        subprocess.run(["ditto", "-x", "-k", output, root], check=True)
        restored = root / app.name
        subprocess.run(["codesign", "--verify", "--deep", "--strict", restored], check=True)
        executable = restored / "Contents" / "MacOS" / "LiveAIO"
        required = {"arm64", "x86_64"} if label == "universal2" else {label}
        for cpu in sorted(required):
            verify_mac_arch(executable, cpu)
        if mac_target:
            verify_mac_libraries(restored, required)
        output.replace(archive)
    with archive.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive


def verify_mac_libraries(app, required=frozenset({"arm64", "x86_64"})):
    """确保解压后的每个原生依赖都支持目标架构。"""
    root = app / "Contents" / "Frameworks"
    node = root / "playwright" / "driver" / "node"
    if not os.access(node, os.X_OK):
        raise RuntimeError("缺少 Playwright 驱动")
    count = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as f:
            magic = f.read(4).hex()
        if magic not in {"cffaedfe", "feedfacf", "cafebabe", "cafebabf"}:
            continue
        archs = subprocess.check_output(["lipo", "-archs", path], text=True).split()
        if not required.issubset(archs):
            raise RuntimeError(f"依赖缺少目标架构 {path.relative_to(app)} {archs}")
        count += 1
    if not count:
        raise RuntimeError("未找到可验证的 Mac 依赖")
    print(f"Verified {count} libraries and executables for {sorted(required)}")


def main():
    if sys.platform not in ("win32", "darwin"):
        raise SystemExit("请在目标 Windows 或 macOS 系统上构建看播版。")
    BUILD.mkdir(exist_ok=True)
    env = os.environ.copy()
    if sys.platform == "win32":
        env["PYTHONPATH"] = str(BUILD / "packaging-tools")
    env["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "cache")
    subprocess.run(build_command(make_icon()), cwd=ROOT, env=env, check=True)
    dist = BUILD / "viewer-dist"
    print(archive_mac(dist) if sys.platform == "darwin" else dist / "LiveAIO.exe")


if __name__ == "__main__":
    main()
