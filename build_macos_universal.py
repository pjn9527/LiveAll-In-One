"""Build both CPU slices together using universal2 Python and Qt on a Mac."""
from importlib.metadata import version
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build_viewer import BUILD, ROOT, archive_mac, build_command, make_icon, verify_mac_arch


def prepare_driver(root):
    # 两个平台的 Playwright wheel 各带一个原生 Node。仅合并临时副本中的驱动，
    # 由 PyInstaller 构建整个 universal2 应用，不拼接已冻结的应用。
    import playwright

    package = root / "playwright"
    shutil.copytree(Path(playwright.__file__).parent, package, ignore=shutil.ignore_patterns("__pycache__"))
    slices = []
    for target in ("macosx_10_13_x86_64", "macosx_11_0_arm64"):
        cpu = "arm64" if target.endswith("arm64") else "x86_64"
        folder = root / cpu
        subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
                        "--platform", target, "--dest", folder, f"playwright=={version('playwright')}"], check=True)
        wheel, = folder.glob(f"playwright-*-{target}.whl")
        with ZipFile(wheel) as z:
            binary = Path(z.extract("playwright/driver/node", folder))
        verify_mac_arch(binary, cpu)
        slices.append(binary)
    node = package / "driver" / "node"
    subprocess.run(["lipo", "-create", *slices, "-output", node], check=True)
    node.chmod(0o755)


def main():
    if sys.platform != "darwin":
        raise SystemExit("请在 Mac 上使用 universal2 Python 3.12 构建。")
    for cpu in ("arm64", "x86_64"):
        verify_mac_arch(Path(sys.executable).resolve(), cpu)
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as staging:
        prepare_driver(Path(staging))
        env = dict(os.environ, PYTHONPATH=staging, PYINSTALLER_CONFIG_DIR=str(BUILD / "cache-universal"))
        subprocess.run(build_command(make_icon(), universal=True), cwd=ROOT, env=env, check=True)
    print(archive_mac(BUILD / "viewer-dist", universal=True))


if __name__ == "__main__":
    main()
