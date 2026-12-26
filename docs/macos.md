# Mac 看播测试版

面向 macOS 14 或更新版本。请将 Google Chrome 或 Microsoft Edge 安装到「应用程序」。只安装 Safari 时不能跟随看播。

## 安装与使用

1. 在苹果菜单的「关于本机」查看芯片。Apple M 系列选 `LiveAIO-macOS-arm64.zip`，Intel 处理器选 `LiveAIO-macOS-x86_64.zip`。带 `universal2` 的通用包包含两种架构，文件更大。
2. 登录 GitHub，打开 [Mac 构建记录](https://github.com/pjn9527/LiveAll-In-One/actions?query=branch%3Atest%2Fmacos-viewer)，选择成功的构建，在 **Artifacts** 下载对应的 ZIP。解压后将整个 `LiveAIO.app` 拖到「应用程序」。成品无需安装 Python。
3. 打开 **工具 → 弹幕便签**，先用示例排一首曲子。正式看播时，点 **主页 → 跟随浏览器看播 → 打开看播窗口**，进入一个直播间。

测试包采用本机临时签名，未做 Apple 开发者签名与公证。若系统无法验证开发者，请先核对来源和构建摘要里的 SHA-256，参阅 [Apple 的安全说明](https://support.apple.com/zh-cn/102445)。也可以按下文在本机从源码构建。

默认先尝试 Chrome，启动失败时尝试 Edge。可在 **设置 → 系统 → 看播浏览器** 固定选择。看播窗口独立于日常浏览器，若要保存会话，先用 **设置 → 账号 → 登录**。

| 操作 | Mac 快捷键 |
| --- | --- |
| 手动添加节目 | ⌘N |
| 标记便签实测时间 | ⇧⌘M |
| 撤销上次点播核对 | ⌘Z |
| 打开设置 / 退出程序 | ⌘, / ⌘Q |

开启关闭时收至菜单栏后，可用菜单栏图标找回主窗口。升级前按 ⌘Q 退出，再替换应用。登录状态、配置和日志保存在 `~/Library/Application Support/LiveAIO/Viewer/`，请勿分享该目录。本场便签和队列在退出或换房时清空。

## 在 Mac 本地构建

准备 Python 3.12、Xcode 命令行工具和上述任一浏览器。解压源码后，在项目根目录运行以下命令。脚本会在 `build/` 建立独立环境，安装依赖，打包并从 ZIP 解压验证，完成后在访达中选中应用。

```bash
bash build_macos.command
```

如果只想从源码试用，可执行以下命令。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-viewer.txt
.venv/bin/python viewer_main.py
```

在 `build/viewer-dist/` 可以找到本机架构的应用、ZIP 和校验值。自检只使用虚构数据与临时浏览器配置。真实直播中的消息完整性、登录和原生 @ 仍需结合实际账号与房间验证。[更多功能](guide.md)。

开发者也可用 universal2 Python 和同一套构建依赖运行 `python build_macos_universal.py`，再运行 `python tests/check_mac_bundle.py --universal`。通用包会检查应用和原生依赖是否都包含两种架构，运行测试只覆盖执行命令的那台 Mac。
