# -*- coding: utf-8 -*-
"""Step 1: install runtime components only (no slow OCR VL probe)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
# CosyVoice / paddlepaddle 等锁版本的依赖只在这两个版本上验证过
SUPPORTED_PY = ((3, 10), (3, 11))


def _fix_stdio():
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def hr(title: str = ""):
    print()
    print("=" * 60)
    if title:
        print(title)
        print("=" * 60)


def pause(msg: str = "按回车继续..."):
    try:
        input(msg)
    except EOFError:
        pass


def run(cmd: list[str]) -> int:
    print("  $", " ".join(str(c) for c in cmd))
    try:
        return subprocess.call(cmd, cwd=str(ROOT))
    except FileNotFoundError:
        print("[失败] 找不到命令:", cmd[0])
        return 1


def main() -> int:
    _fix_stdio()
    os.chdir(ROOT)
    hr("1/2 安装基础组件 · 桌面助手 v9.21")
    print("只安装主程序依赖、FFmpeg、Deno 和 Git。无需本地模型时可直接启动。")
    pause("按回车开始安装...")
    print("[1/4] 检查 Python ...")
    print("Python:", PY)
    if run([PY, "--version"]) != 0:
        print("[失败] 找不到可用 Python。请安装 3.10 或 3.11 并勾选 Add python.exe to PATH。")
        return 1
    ver = sys.version_info[:2]
    if ver not in SUPPORTED_PY:
        print(f"[失败] 当前 Python 是 {ver[0]}.{ver[1]}，桌面助手只支持 Python 3.10 或 3.11。")
        print("       CosyVoice、PaddlePaddle 等依赖锁定了版本，在其它版本上会装不上或运行出错。")
        print("       请安装 Python 3.10 / 3.11（勾选 Add python.exe to PATH），新开命令行窗口后再运行本 bat。")
        print("       已装多个版本时，可让 PATH 里的 python 指向 3.10 / 3.11。")
        return 1
    print(f"[成功] Python {ver[0]}.{ver[1]} 可用")

    print()
    print("[2/4] 升级 pip ...")
    if run([PY, "-m", "pip", "install", "-U", "pip"]) != 0:
        print("[失败] pip 升级失败。")
        return 1

    print()
    print("[3/4] 安装程序依赖 requirements.txt ...")
    if run([PY, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")]) != 0:
        print("[失败] requirements.txt 安装失败。")
        return 1
    print("[成功] requirements.txt 完成")

    print()
    print("[4/4] 安装 FFmpeg、Deno 和 Git ...")
    rc = run([PY, str(ROOT / "tools" / "setup_components.py"), "--yes",
              "--only", "ffmpeg", "--only", "deno", "--only", "git"])
    if rc:
        print("部分系统工具未装好，请检查上方提示。")
    print("需要本地模型请运行 2安装-模型.bat，启动程序用 3启动-程序.bat。")
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已取消。")
        raise SystemExit(130)
