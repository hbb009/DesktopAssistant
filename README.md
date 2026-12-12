<div align="center">

# 桌面助手 v9.21

**给 AI 人的口袋瑞士军刀 🔧🧠**

让每一个操作，都能为您省下宝贵的时间

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2B-0078D6.svg)

[功能](#-功能) · [快速开始](#-快速开始) · [文档](#-文档) · [常见问题](#-常见问题) · [更新日志](CHANGELOG.md)

</div>

<p align="center">
  <img width="960" alt="桌面助手主界面" src="https://github.com/user-attachments/assets/d4ef402c-007c-4f21-ac8f-0511ed1957ff" />
</p>

桌面助手是一个 Windows 桌面工具箱，把下载、截图录屏、图片和音视频处理、本地语音与 OCR、本地大模型对话等常用操作集中在一个窗口里。大部分 AI 能力在本机运行。

v9.17 起以 MIT 许可重新开源：仓库只放源码，模型权重和个人数据不进仓库；编译好的 exe 通过 [GitHub Releases](https://github.com/hbb009/DesktopAssistant/releases) 发布。

## ✨ 功能

| 分区 | 功能 |
|------|------|
| **置顶常用** | **急速输入法**（拼音 + 五笔混输；开启跨应用输入后，在其它程序的输入框里把字母转成汉字，不再注册系统输入法） · **下载助手**（视频 / 音频 / 图集） · **速存图文**（Chrome / Edge 里 Alt+1 存图） · **截图工具**（含本地 OCR） · **区域录屏** |
| **助手 · 主手脚** | **开机员** · **网站集**（网址收藏夹） · **粘贴助手** · **图片处理**（缩放 / 切割 / 抠图 / 放大） · **视频音频**（视频处理 / 音频处理 / 语音录入） · **积分计算** · **比例计算** · **提示词** · **文本编辑** |
| **工具 · 小偏门** | **中转站**（局域网文件和信息互传） · **时区汇率** · **BEN3**（抠图 / 抠视频） · **Ollama**（本地对话与 Agent） · **订阅用量** · **磁盘分析** |
| **其它** | 底栏「系统总览」（环境信息、资源监控、设置）、顶栏「电子钟」；附带看图器 `PhotoViewer` 和文件阅读器 `MarkdownViewer` |

侧栏按钮可以拖拽排序，分区标题可以改名。每个功能的详细说明见 [docs/功能说明.md](docs/功能说明.md)。

## 🚀 快速开始

**环境要求：** Windows 10 及以上，Python 3.10 或 3.11（其它版本装不上部分依赖）。Git 和 Deno 会在第 1 步自动安装。

**方式一：编译版**

从 [Releases](https://github.com/hbb009/DesktopAssistant/releases) 下载，整夹解压后运行 `mainv921.exe`。详见 [docs/安装与模型.md](docs/安装与模型.md)。

**方式二：源码运行**

```bat
git clone https://github.com/hbb009/DesktopAssistant.git
cd DesktopAssistant
```

然后依次双击：

```bat
1安装-组件.bat
2安装-模型.bat
3启动-程序.bat
```

1. **安装组件**：安装 Python 依赖、ffmpeg 等，不下载大模型。
2. **安装模型**：按需选择要下载到 `model\` 的模型。OCR、语音、翻译等功能需要对应模型。
3. **启动程序**：检查环境后无窗口启动。也可以直接运行 `python mainv921.py`。

手动安装、可选模型（AuK、BiRefNet、Upscayl、千问等）和排障方法见 [docs/安装与模型.md](docs/安装与模型.md)。

## 📚 文档

- [功能说明](docs/功能说明.md)：按侧栏分区逐项介绍
- [安装、模型与配置](docs/安装与模型.md)：安装细节、可选组件、编译版发布、数据目录
- [常见问题](docs/常见问题.md)：完整的问题排查列表
- [开发说明](docs/开发说明.md)：代码结构与开发规范
- [更新日志](CHANGELOG.md)
- [GitHub 分发说明](docs/GITHUB分发说明.md)

## ❓ 常见问题

- **启动没反应或提示缺包**：先运行 `1安装-组件.bat`，窗口会打印原因。
- **提示 Python 版本不对**：只支持 3.10 / 3.11，装好后新开命令行窗口。
- **提示找不到 ffmpeg**：`winget install Gyan.FFmpeg`，然后新开窗口再启动。
- **OCR、语音等功能没反应**：确认第 2 步已下载对应模型，详见 [常见问题](docs/常见问题.md)。
- **急速输入法在某个程序里只能打英文**：确认已开启跨应用输入（Alt＋·）；以管理员身份运行的程序和全屏游戏不支持。

## 📄 许可证

[MIT](LICENSE) © 2026 博斌 胡
