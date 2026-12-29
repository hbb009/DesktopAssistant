# -*- coding: utf-8 -*-
"""Step 2: install all model runtimes and weights."""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

if __package__:
    from . import setup_components as setup, download_models as models
else:
    import setup_components as setup
    import download_models as models

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def _fix_stdio():
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


COMPONENTS = ("deps", "torch", "paddle", "paddleocr", "cosyvoice-code", "cosyvoice-deps")
RUNTIMES = ("qwen-voice", "reader-tts", "hy-mt2")


def install_mini() -> bool:
    folder = ROOT / "model" / "NeuTTS-Mini-1"
    local = all((folder / name).is_file() for name in (
        "config.json", "neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf"))
    if not local and not (folder / "ready-v2").is_file():
        url = "https://huggingface.co/neuphonic/neutts-mini-1"
        print("NeuTTS 首次下载需要登录并接受模型条款。", url)
        if not setup.ask("打开网页并安装 NeuTTS？", default=False):
            return False
        webbrowser.open(url)
        if not setup.ask("已接受条款，继续下载？", default=False):
            return False
    if not setup.install_runtime("neutts-mini"):
        return False
    python = ROOT / "runtime/neutts-mini/Scripts/python.exe"
    return setup.run([str(python), "-B", str(ROOT / "MarkdownViewer/neutts_worker.py"), "--install"])


def install_all(mirror: str) -> int:
    failed = []

    def attempt(name, action, *args):
        try:
            if action(*args):
                return
        except Exception as exc:
            print(f"{name} 安装出错：{exc}")
        failed.append(name)

    command = [PY, str(ROOT / "tools/setup_components.py"), "--yes"]
    for key in COMPONENTS:
        command.extend(["--only", key])
    attempt("主模型组件或 Whisper", setup.run, command)
    for name in RUNTIMES:
        attempt(name, setup.install_runtime, name)
    for key, info in models.CATALOG.items():
        if key == "cosyvoice-code":  # installed before CosyVoice dependencies
            continue
        if not models._ready(info["local"]):
            attempt(key, install_weight, key, mirror)
        else:
            print("[已存在]", info["title"])
    attempt("NeuTTS Mini 1", install_mini)
    print("AuK、BiRefNet 和 Upscayl 需自行准备，详见 docs/安装与模型.md。")
    if failed:
        print("未完成或跳过的项目：", "、".join(failed))
        return 1
    print("模型安装结束，可运行 3启动-程序.bat。")
    return 0


def install_weight(key, mirror):
    models.download(key, mirror)
    return models._ready(models.CATALOG[key]["local"])


def main() -> int:
    _fix_stdio()
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--mirror", choices=["hf", "modelscope"], default="hf")
    parser.add_argument("--neutts-only", action="store_true")
    args = parser.parse_args()
    if sys.version_info[:2] not in ((3, 10), (3, 11)):
        print("请使用 Python 3.10 或 3.11。")
        return 1
    if args.neutts_only:
        return 0 if install_mini() else 1
    print("2/2 安装全部模型组件和权重。请先运行 1安装-组件.bat。")
    print("将安装 OCR、Whisper、千问转写和朗读、CosyVoice、翻译、NeuTTS 等。")
    print("已有完整权重会跳过。全新安装可能下载数十 GB。")
    print("AuK、BiRefNet 和 Upscayl 需自行准备。")
    if not setup.ask("开始安装？", default=True):
        return 0
    return install_all(args.mirror)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已取消。")
        raise SystemExit(130)
