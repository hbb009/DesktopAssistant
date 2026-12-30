# -*- coding: utf-8 -*-
from __future__ import annotations

import importlib.util
import os
import sys
import traceback
from pathlib import Path


def _find_root() -> Path:
    here = Path(__file__).resolve()
    for cand in (here.parent, *here.parents):
        if (cand / "mainv921.py").is_file() or any(cand.glob("mainv9*.py")):
            return cand
    return here.parents[1] if len(here.parents) > 1 else here.parent


ROOT = _find_root()
MODEL = ROOT / "model"


def hr(t: str):
    print("\n" + "=" * 60)
    print(t)
    print("=" * 60)


def diag_cosyvoice():
    hr("CosyVoice：复刻 _import_automodel() 的真实顺序")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

    home = MODEL / "CosyVoice"
    matcha = home / "third_party" / "Matcha-TTS"
    for p in (str(home), str(matcha)):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
    print(f"CosyVoice 源码目录：{home}（存在={home.is_dir()}）")
    print(f"Matcha-TTS 子模块：{matcha}（存在={matcha.is_dir()}）")

    print("\n① import torch")
    try:
        import torch
        print(f"   成功：{torch.__version__}，CUDA 可用={torch.cuda.is_available()}")
    except Exception:
        print("   失败，完整堆栈：")
        traceback.print_exc()
        return

    print("\n② from cosyvoice.cli.cosyvoice import AutoModel（app 报的空 ImportError 就是这里）")
    try:
        from cosyvoice.cli.cosyvoice import AutoModel  # noqa: F401
        print("   成功（AutoModel）")
        return
    except Exception:
        print("   AutoModel 导入失败，完整堆栈：")
        traceback.print_exc()

    print("\n③ 退回 from cosyvoice.cli.cosyvoice import CosyVoice")
    try:
        from cosyvoice.cli.cosyvoice import CosyVoice  # noqa: F401
        print("   成功（CosyVoice）")
    except Exception:
        print("   同样失败，完整堆栈：")
        traceback.print_exc()


def main():
    diag_cosyvoice()


if __name__ == "__main__":
    main()
