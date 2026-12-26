# LiveAIO · 抖音看播助手

按送礼观众整理弹幕，把点曲、题字等请求拖进表演队列，演完一项勾掉一项。适用于 Windows 和 Microsoft Edge，一次跟随一个直播间。

[使用指南](docs/guide.md) · [备忘录](docs/guide.md#备忘录) · [气氛组](docs/guide.md#气氛组) · [测试与打包](docs/guide.md#离线测试与打包)

| 弹幕便签与排队 | 原生 @ 回复草稿 |
| --- | --- |
| ![送礼观众的点曲弹幕和批注](docs/images/gift-note.png) | ![在便签中准备回复正文](docs/images/reply-draft.png) |

## 快速开始

1. 双击 `LiveAIO-看播版.exe`。如果下载的是 GitHub 源码 ZIP，请参阅[从源码运行](docs/guide.md#从源码运行)。
2. 打开 **工具 → 弹幕便签**，用示例数据试排节目。口头点播可按 `Ctrl+N` 手动补录。
3. 在 **主页 → 跟随 Edge 看播** 打开直播间。保持便签开启，换房或退出程序会清空本场便签和队列。

**@ 回复** 只准备草稿，需在网页核对后手动发送。礼物有固定兑换规则时，用独立的[点播验证](docs/guide.md#点播验证)自动计算次数。

基于 [bitto205/LiveAll-In-One](https://github.com/bitto205/LiveAll-In-One) 开发，沿用 [Apache License 2.0](LICENSE)。
