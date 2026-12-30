# -*- coding: utf-8 -*-
"""v9.21 组件一键安装 —— ffmpeg / torch / CosyVoice / 权重

requirements.txt 与 requirements-models.txt 只管纯 pip 包。
录屏要的 ffmpeg 是系统二进制，torch 要按本机 CUDA 选轮子，
CosyVoice 还要 git clone 源码 + 9GB 权重 —— 这些都塞不进 requirements。
本脚本把这几步串起来。

  python tools/setup_components.py              # 交互菜单
  python tools/setup_components.py --check      # 只体检，不装任何东西
  python tools/setup_components.py --all        # 全装（含 9GB 权重）
  python tools/setup_components.py --only ffmpeg --only torch
  python tools/setup_components.py --all --mirror modelscope   # 国内走魔搭

可选 key：ffmpeg / deno / git / deps / torch / cosyvoice-code / cosyvoice-deps
          / weights-whisper / weights-cosyvoice
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

def _find_root() -> Path:
    """定位项目根：从本文件往上找，认 mainv921.py（或任意 mainv9*.py）。

    这样脚本放在 tools/ 或直接放项目根都不会算错。
    """
    here = Path(__file__).resolve()
    for cand in (here.parent, *here.parents):
        if (cand / "mainv921.py").is_file() or any(cand.glob("mainv9*.py")):
            return cand
    return here.parents[1] if len(here.parents) > 1 else here.parent


ROOT = _find_root()
MODEL = ROOT / "model"
PY = sys.executable

IS_WIN = sys.platform.startswith("win")

# CUDA 版本 → torch 官方 wheel index。就近向下取。
TORCH_INDEX = [
    (12.8, "cu128"),
    (12.6, "cu126"),
    (12.4, "cu124"),
    (12.1, "cu121"),
    (11.8, "cu118"),
]


# ── 小工具 ────────────────────────────────────────────────────────────

def hr(title: str = ""):
    print("\n" + "=" * 60)
    if title:
        print(title)
        print("=" * 60)


def run(cmd, check=True, **kw):
    """回显并执行。cmd 为 list。"""
    print("  $", " ".join(str(c) for c in cmd))
    try:
        return subprocess.run(cmd, check=check, **kw).returncode == 0
    except FileNotFoundError:
        print("  ! 找不到可执行文件：", cmd[0])
        return False
    except subprocess.CalledProcessError as e:
        print("  ! 命令失败，返回码", e.returncode)
        return False


def pip(*args) -> bool:
    # 默认超时较短，遇到慢源容易连续 ReadTimeout。
    return run([
        PY, "-m", "pip", "install", "--default-timeout=120",
        "-c", str(ROOT / "constraints-models.txt"), *args,
    ])


def ask(prompt: str, default: bool = True) -> bool:
    # --yes：采用每道题的默认选项（不会对「仍要重装吗？[y/N]」误点是）
    if ASSUME_YES:
        return default
    tail = "[Y/n]" if default else "[y/N]"
    try:
        a = input(f"{prompt} {tail} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not a:
        return default
    return a in {"y", "yes", "是"}


ASSUME_YES = False


# ── 环境探测 ──────────────────────────────────────────────────────────

def detect_cuda() -> float | None:
    """从 nvidia-smi 读驱动支持的最高 CUDA 版本；无 N 卡返回 None。"""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return None
    m = re.search(r"CUDA Version:\s*([\d.]+)", out)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def pick_tag(cuda: float | None, table) -> str | None:
    """CUDA 版本 → wheel tag；无卡或太老返回 None（走 CPU）。"""
    if cuda is None:
        return None
    for need, tag in table:
        if cuda >= need:
            return tag
    return None


def has_pkg(name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def probe_import(mod: str, timeout: int = 40) -> tuple[bool, str]:
    """真的起一个子进程 import 一次，抓 has_pkg 测不出来的运行时错误

    （典型如 Windows 下 cuDNN DLL 加载失败）。返回 (是否成功, 最后一行错误)。
    """
    try:
        r = subprocess.run([PY, "-c", f"import {mod}"],
                           capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return False, str(e)
    if r.returncode == 0:
        return True, ""
    err = (r.stderr or r.stdout or "").strip()
    lines = [l for l in err.splitlines() if l.strip()]
    return False, (lines[-1] if lines else "导入失败（无错误输出）")


# ── 各组件安装 ────────────────────────────────────────────────────────

def do_ffmpeg() -> bool:
    """录屏组件。ffmpeg 是系统二进制，只能靠包管理器。"""
    hr("① ffmpeg（区域录屏）")
    if shutil.which("ffmpeg"):
        print("  已在 PATH 中：", shutil.which("ffmpeg"))
        return True
    if not IS_WIN:
        print("  非 Windows，请用系统包管理器安装，例如：")
        print("    sudo apt install ffmpeg   /   brew install ffmpeg")
        return False

    if shutil.which("winget"):
        print("  用 winget 安装（会弹 UAC，选「是」）")
        ok = run([
            "winget", "install", "--id", "Gyan.FFmpeg", "-e",
            "--accept-package-agreements", "--accept-source-agreements",
        ], check=False)
        if ok:
            print("\n  ★ winget 装完需要【新开一个命令行窗口】PATH 才生效。")
            return True
    if shutil.which("scoop"):
        if run(["scoop", "install", "ffmpeg"], check=False):
            return True

    print("  自动安装失败。手动任选一种：")
    print("    winget install Gyan.FFmpeg")
    print("    scoop install ffmpeg")
    print("    或从 https://www.gyan.dev/ffmpeg/builds/ 下载后把 bin 目录加进 PATH")
    return False


def find_deno() -> str:
    """Deno：PATH → winget 链接目录 → 官方安装脚本目录 → Program Files（与 YouTube 页同一套候选）。"""
    p = shutil.which("deno")
    if p:
        return p
    if IS_WIN:
        local = os.environ.get("LOCALAPPDATA", "")
        for cand in (
            os.path.join(local, "Microsoft", "WinGet", "Links", "deno.exe") if local else "",
            os.path.join(os.path.expanduser("~"), ".deno", "bin", "deno.exe"),
            r"C:\Program Files\Deno\deno.exe",
        ):
            if cand and os.path.isfile(cand):
                return cand
    return ""


def find_git() -> str:
    """Git：PATH → 常见安装目录（winget 刚装完、当前窗口 PATH 还没刷新时也能找到）。"""
    p = shutil.which("git")
    if p:
        return p
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", ""),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if not base:
                continue
            cand = os.path.join(base, "Git", "cmd", "git.exe")
            if os.path.isfile(cand):
                return cand
    return ""


def _winget_install(pkg_id: str) -> bool:
    if not (IS_WIN and shutil.which("winget")):
        print("  ! 没有找到 winget（Windows 10 需在 Microsoft Store 安装「应用安装程序」）")
        return False
    print("  用 winget 安装（可能弹 UAC，选「是」）")
    return run([
        "winget", "install", "--id", pkg_id, "-e",
        "--accept-package-agreements", "--accept-source-agreements",
    ], check=False)


def do_deno() -> bool:
    """YouTube 签名/JS 挑战要的 JS 运行时。装失败不影响其它功能。"""
    hr("① b Deno（YouTube JS 挑战）")
    found = find_deno()
    if found:
        print("  已安装：", found)
        return True
    if _winget_install("DenoLand.Deno") and find_deno():
        print("  ★ 装完需要【新开一个命令行窗口】PATH 才生效。")
        return True
    if find_deno() == "":
        print("  Deno 未装上（只影响 YouTube 下载）。手动安装：")
        print("    winget install DenoLand.Deno")
        print("  装完新开命令行窗口再启动桌面助手。")
        return False
    return True


def do_git() -> bool:
    """克隆 CosyVoice 源码要用 git。装失败不影响其它功能。"""
    hr("① c Git（克隆 CosyVoice 源码）")
    found = find_git()
    if found:
        print("  已安装：", found)
        return True
    if _winget_install("Git.Git") and find_git():
        print("  ★ 装完需要【新开一个命令行窗口】PATH 才生效（本次安装会直接用完整路径）。")
        return True
    print("  Git 未装上（只影响 CosyVoice 源码克隆）。手动安装：")
    print("    winget install Git.Git")
    print("  或从 https://git-scm.com/ 下载安装后新开命令行窗口。")
    return False


def runtime_packages(name: str) -> list[str]:
    prefix = f"# @runtime {name} "
    for line in (ROOT / "requirements-models.txt").read_text("utf-8").splitlines():
        if line.startswith(prefix) and line[len(prefix):].strip():
            return line[len(prefix):].split()
    raise ValueError(f"模型清单没有运行环境 {name}")


def install_runtime(name: str) -> bool:
    packages = runtime_packages(name)
    runtime = ROOT / "runtime" / name
    interpreter = runtime / ("Scripts/python.exe" if IS_WIN else "bin/python")
    shared_torch = name == "qwen-voice"
    flags = ["--system-site-packages"] if shared_torch else []
    if not interpreter.is_file() and not run([PY, "-m", "venv", *flags, str(runtime)]):
        return False
    if name == "whisper":
        worker = ROOT / "utils" / "whisper_job.py"
        if worker.is_file():
            shutil.copy2(worker, runtime / worker.name)
    options = []
    if name == "neutts-mini":
        options.append("--only-binary=:all:")
        local = MODEL / "NeuTTS-Mini-1"
        if local.is_dir():
            options.extend(["--find-links", str(local)])
    if not run([str(interpreter), "-m", "pip", "install", "--default-timeout=120",
                *options, *packages]):
        return False
    # Shared CUDA environments also see unrelated packages from the host.
    return shared_torch or run([str(interpreter), "-m", "pip", "check"])


def do_deps() -> bool:
    hr("模型主环境及独立 Whisper 运行库")
    model_deps = pip("-r", str(ROOT / "requirements-models.txt"))
    whisper_deps = install_runtime("whisper")
    return model_deps and whisper_deps


def do_torch(cuda: float | None) -> bool:
    """语音克隆的运行基础。必须按本机 CUDA 选轮子，不能写进 requirements。"""
    hr("③ PyTorch（语音克隆）")
    tag = pick_tag(cuda, TORCH_INDEX)
    if has_pkg("torch"):
        try:
            import torch  # noqa
            print(f"  已安装 torch {torch.__version__}，CUDA 可用={torch.cuda.is_available()}")
        except Exception:
            print("  已安装 torch（导入失败，可能是版本损坏）")
        if not ask("  仍要重新安装吗？", default=False):
            return True
    if tag:
        print(f"  检测到 CUDA {cuda} → 使用 {tag} 轮子")
        ok = pip("torch", "torchaudio", "--index-url",
                 f"https://download.pytorch.org/whl/{tag}")
        if not ok:
            print(f"  ! {tag} 源可能还没有对应版本，回退 CPU 版")
            ok = pip("torch", "torchaudio")
        return ok
    print("  未检测到 NVIDIA 显卡（或驱动过旧）→ 装 CPU 版")
    print("  注意：CPU 跑 CosyVoice 合成会很慢，但功能可用。")
    return pip("torch", "torchaudio")


def do_cosyvoice_code() -> bool:
    """CosyVoice 官方推理源码（几十 MB 的 Python 代码，不是模型）。"""
    hr("⑤ CosyVoice 运行库源码")
    dest = MODEL / "CosyVoice"
    if (dest / "cosyvoice" / "cli" / "cosyvoice.py").is_file():
        print("  已存在：", dest)
        return True
    git = find_git()
    if not git:
        print("  ! 没有 git。先装：winget install Git.Git（或 --only git）")
        return False
    if dest.exists() and any(dest.iterdir()):
        print(f"  ! {dest} 已存在但不完整，请先删掉再跑本脚本")
        return False
    MODEL.mkdir(parents=True, exist_ok=True)
    return run([git, "clone", "--recursive",
                "https://github.com/FunAudioLLM/CosyVoice.git", str(dest)], check=False)


# CosyVoice 官方 requirements.txt 里这些不装：
# torch/torchaudio —— 已按本机 CUDA 单独装过，版本被官方锁死会互相打架；
# deepspeed / tensorrt-cu12* —— 官方文件里标了仅 linux；
# onnxruntime / onnxruntime-gpu —— 官方 Windows 会装 CPU 版 1.18.0，Linux 才是 GPU 1.18.0。
# 我们在 do_cosyvoice_deps 末尾统一装 onnxruntime-gpu==1.26.0（CUDA 12 + cuDNN 9）。
# 1.27+ 是按 CUDA 13 编的，不要装。不要同时装 CPU 版 onnxruntime。
# --extra-index-url —— 那行是给 torch 用的 pip 源，这里不装 torch 就不需要。
_COSYVOICE_SKIP_PREFIX = ("--extra-index-url", "torch==", "torchaudio==",
                          "deepspeed", "tensorrt-cu12", "onnxruntime")

# requirements.txt 解析失败时的兜底清单（跟官方仓库同步过，Windows 可装的部分）
_COSYVOICE_DEPS_FALLBACK = [
    "conformer==0.3.2", "diffusers==0.29.0", "fastapi==0.115.6",
    "fastapi-cli==0.0.4", "gdown==5.1.0", "gradio==5.4.0", "grpcio==1.57.0",
    "grpcio-tools==1.57.0", "hydra-core==1.3.2", "HyperPyYAML==1.2.3",
    "inflect==7.3.1", "librosa==0.10.2", "lightning==2.2.4",
    "matplotlib==3.7.5", "modelscope==1.20.0", "networkx==3.1",
    "omegaconf==2.3.0", "onnx==1.16.0",
    "openai-whisper==20231117", "protobuf==4.25", "pyarrow==18.1.0",
    "pydantic==2.7.0", "pyworld==0.3.4", "rich==13.7.1", "soundfile==0.12.1",
    "tensorboard==2.14.0", "transformers==4.51.3", "x-transformers==2.11.24",
    "uvicorn==0.30.0", "wetext==0.0.4", "wget==3.2",
]


def _freeze_constraints() -> Path | None:
    """把已装好的 torch/torchaudio 版本钉进一个 constraints 文件。

    下面循环单独装 30 多个包，每个包自己也会声明依赖 torch（且大多不锁版本）。
    没有这层约束的话，某个包的解析过程可能会把已经按你显卡装好的 CUDA 版
    torch 悄悄换成别的版本——而这几个包恰恰是最不该被动到的。

    不锁 numpy：官方 CosyVoice 会把 numpy 钉在 1.26.4。本项目的
    onnxruntime-gpu==1.26.0 支持 numpy 1.x（>=1.21.6），与 1.26.4 兼容。
    1.27+ 是按 CUDA 13 编的，不要装。这里不把 numpy 写进 constraints，
    以免和官方 requirements 里的 numpy==1.26.4 打架。
    """
    try:
        from importlib.metadata import version, PackageNotFoundError
    except ImportError:
        return None
    pins = []
    for name in ("torch", "torchaudio"):
        try:
            pins.append(f"{name}=={version(name)}")
        except PackageNotFoundError:
            pass
    if not pins:
        return None
    f = ROOT / "tools" / "_pip_constraints.tmp.txt"
    try:
        f.write_text("\n".join(pins) + "\n", encoding="utf-8")
        return f
    except Exception:
        return None


def do_cosyvoice_deps() -> bool:
    """CosyVoice 自己的 pip 依赖（hyperpyyaml 等）。

    只 clone 源码不够——CosyVoice 的推理代码本身还要几十个包，
    这是之前脚本漏掉的一步，报错 `No module named 'hyperpyyaml'` 就是这里。

    三个坑一起修：
    1. openai-whisper==20231117 的 setup.py 是老式写法，装的时候要用 pkg_resources，
       而新版 setuptools（81+）已经把 pkg_resources 删了，装它就会炸
       （CosyVoice 官方仓库也有人报过一模一样的问题：
       github.com/FunAudioLLM/CosyVoice/issues/1844）。
       光在当前环境里把 setuptools 钉住不够 —— pip 默认会给每个包单独建一个
       "隔离构建环境"，那个临时环境会自己去装最新版 setuptools，不认你钉的版本。
       所以这里钉住版本之后，还要对这类老包加 --no-build-isolation，
       让它直接用当前环境里（已经钉住的）setuptools，不再单独建临时环境。
    2. 之前是把几十个包塞进一条 pip 命令，只要有一个包构建失败，
       pip 会整条回滚、一个都不装——包括本来能装上的 hyperpyyaml。
       改成一个个装，互不连累。
    3. 单独装的每个包自己也会拉依赖（很多都不锁 torch 版本），
       解析过程可能悄悄把你按显卡装好的 torch 换掉。用 constraints
       文件把 torch/torchaudio 钉死，只允许装、不允许动版本（numpy 不锁，
       原因见 _freeze_constraints 的说明）。
    """
    hr("⑥ CosyVoice 自身依赖（hyperpyyaml 等，clone 源码不会带上）")
    req = MODEL / "CosyVoice" / "requirements.txt"
    pkgs: list[str] = []
    if req.is_file():
        for line in req.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith(_COSYVOICE_SKIP_PREFIX):
                continue
            pkgs.append(line)
    if not pkgs:
        print("  未找到/解析不了 model/CosyVoice/requirements.txt，用内置兜底清单")
        pkgs = list(_COSYVOICE_DEPS_FALLBACK)

    print("  先钉住 setuptools<81（新版删了 pkg_resources，老包装不了）")
    pip("setuptools<81", "wheel")

    cons = _freeze_constraints()
    if cons:
        print("  已钉住 torch/torchaudio 当前版本，避免被子依赖悄悄换掉")
    cons_args = ("-c", str(cons)) if cons else ()

    # 用老式 setup.py + pkg_resources 的包，需要 --no-build-isolation 才装得上
    legacy_pkg_prefix = ("openai-whisper", "pyworld")

    print(f"  共 {len(pkgs)} 个包（已跳过 torch/torchaudio/deepspeed/tensorrt/官方 onnxruntime，"
          "这些要么单独装过要么由下面统一处理），逐个装，互不连累：")
    failed = []
    try:
        for spec in pkgs:
            is_legacy = spec.lower().startswith(legacy_pkg_prefix)
            extra = ("--no-build-isolation",) if is_legacy else ()
            if not pip(*extra, *cons_args, spec):
                failed.append(spec)
    finally:
        if cons:
            try:
                cons.unlink()
            except OSError:
                pass

    # 官方 Windows 会装 CPU 版 1.18.0，和 GPU 版不能同时装。
    # 统一装 1.26.0（CUDA 12 + cuDNN 9）。1.27+ 是按 CUDA 13 编的，不装。
    print("  安装 onnxruntime-gpu==1.26.0（CUDA 12 + cuDNN 9；不与 CPU 版 onnxruntime 同时装）")
    run([PY, "-m", "pip", "uninstall", "-y", "onnxruntime"], check=False)
    if not pip("--force-reinstall", "--no-deps", "onnxruntime-gpu==1.26.0"):
        failed.append("onnxruntime-gpu==1.26.0")

    if failed:
        print(f"\n  ! {len(failed)} 个没装上：" + "、".join(failed))
        print("  其余包已正常装好，不受影响。常见原因：")
        print("    - openai-whisper / pyworld 等老包需要 C++ 编译环境：")
        print("      装 Visual Studio Build Tools，勾选「使用 C++ 的桌面开发」")
        print("    - 也可以单独重试：pip install <包名>")
        return False
    return True


def do_weights(key: str, mirror: str) -> bool:
    """转交给项目自带的 download_models.py。"""
    names = {
        "weights-whisper": "whisper-small",
        "weights-cosyvoice": "cosyvoice",
    }
    titles = {
        "weights-whisper": "⑧ faster-whisper-small 权重",
        "weights-cosyvoice": "⑨ Fun-CosyVoice3-0.5B 权重（约 9GB，很慢）",
    }
    hr(titles[key])
    if weights_ready(key):
        print("  已在 model/ 中，跳过下载（不会重复下载、不会覆盖）。")
        return True
    return run([PY, str(ROOT / "tools" / "download_models.py"),
                "--only", names[key], "--mirror", mirror], check=False)


# ── 体检：直接调用程序自己的检测函数，与「关于」页结果一致 ──────────────

def weights_ready(key: str) -> bool:
    """复用 download_models.py 的 _ready()，判断权重是否已在 model/ 里。

    与下载脚本同一套判据，避免菜单说要下、实际却 [跳过] 的错位。
    """
    local = {
             "weights-whisper": "faster-whisper-small",
             "weights-cosyvoice": "Fun-CosyVoice3-0.5B"}.get(key)
    if not local:
        return False
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        from download_models import _ready  # type: ignore
        return bool(_ready(local))
    except Exception:
        d = MODEL / local
        if not d.is_dir():
            return False
        return any(f.is_file() and f.stat().st_size > 1_000_000
                   and ".git" not in f.parts for f in d.rglob("*"))


def check_all(verbose: bool = True) -> dict:
    """返回各组件状态字典；verbose 时同时打印体检表。

    """
    if verbose:
        hr("组件体检")
    sys.path.insert(0, str(ROOT))
    st: dict = {}
    rows = []

    # 录屏
    try:
        from utils.region_recorder import find_ffmpeg
        p = find_ffmpeg()
        st["ffmpeg"] = bool(p)
        rows.append(("录屏组件 (ffmpeg)", bool(p), p or "未找到，运行 --only ffmpeg"))
    except Exception as e:
        st["ffmpeg"] = False
        rows.append(("录屏组件 (ffmpeg)", False, f"检测异常 {e}"))

    # 语音转写。voice_input 顶层 import 了 PyQt5，主依赖没装时会炸，故降级直查包。
    try:
        from utils.voice_input import voice_deps_ok
        ok, missing = voice_deps_ok()
    except Exception:
        missing = [n for n, m in (("sounddevice", "sounddevice"),
                                  ("numpy", "numpy"),
                                  ("faster-whisper", "faster_whisper"))
                   if not has_pkg(m)]
        ok = not missing
    st["voice_pkg"] = ok
    st["weights-whisper"] = weights_ready("weights-whisper")
    rows.append(("语音组件 (whisper)", ok,
                 "就绪" if ok else "缺 " + ", ".join(missing)))


    # 语音克隆：三层缺口分开报
    try:
        from utils.cosyvoice_clone import weights_status
        cs = weights_status()
        has_w = bool(cs.get("has_weights"))
        has_s = bool(cs.get("has_source"))
        has_t = bool(cs.get("torch_pkg"))
    except Exception:
        # 同样绕开 PyQt5：直接看磁盘
        has_w = weights_ready("weights-cosyvoice")
        has_s = (MODEL / "CosyVoice" / "cosyvoice" / "cli" / "cosyvoice.py").is_file()
        has_t = has_pkg("torch")
    st["weights-cosyvoice"] = has_w
    st["cosyvoice-code"] = has_s
    st["torch"] = has_t
    # 第四层：CosyVoice 自己的 pip 依赖（hyperpyyaml 等）。clone 源码不会带上这些。
    has_deps = has_pkg("hyperpyyaml")
    st["cosyvoice-deps"] = has_deps
    miss = []
    if not has_w:
        miss.append("权重 Fun-CosyVoice3-0.5B")
    if not has_s:
        miss.append("源码 model/CosyVoice")
    if not has_t:
        miss.append("PyTorch")
    if not has_deps:
        miss.append("依赖包 hyperpyyaml 等（见 --only cosyvoice-deps）")
    rows.append(("语音克隆 (CosyVoice)", not miss,
                 "就绪" if not miss else "缺 " + "、".join(miss)))

    # YouTube JS 挑战 / 克隆源码用的系统工具（可自动装：--only deno / --only git）
    deno = find_deno()
    st["deno"] = bool(deno)
    rows.append(("Deno (YouTube)", bool(deno), deno or "未找到，运行 --only deno 或 winget install DenoLand.Deno"))
    git = find_git()
    st["git"] = bool(git)
    rows.append(("Git (克隆源码)", bool(git), git or "未找到，运行 --only git 或 winget install Git.Git"))

    # 手动安装的可选组件：缺了只提示，不算体检失败（判据与程序代码一致）
    opt = []
    auk_need = [MODEL / "AuK" / "auk_base.safetensors", MODEL / "AuK" / "config.yaml",
                MODEL / "AuK-src" / "src" / "auk"]
    auk_miss = [str(p.relative_to(ROOT)) for p in auk_need if not p.exists()]
    opt.append(("AuK (音频处理·AUK)", not auk_miss,
                "就绪" if not auk_miss else "缺 " + "、".join(auk_miss)))
    qwen = MODEL / "Qwen2.5-Omni-3B"
    qwen_ok = qwen.is_dir() and any(qwen.iterdir())
    opt.append(("Qwen2.5-Omni-3B (录入和 AuK)", qwen_ok,
                "就绪" if qwen_ok else "缺 model/Qwen2.5-Omni-3B"))
    bi = MODEL / "BiRefNet-general"
    bi_onnx = [f for f in bi.glob("*.onnx") if f.stat().st_size > 10_000_000] if bi.is_dir() else []
    opt.append(("BiRefNet (图片处理·抠图)", bool(bi_onnx),
                bi_onnx[0].name if bi_onnx else "缺 model/BiRefNet-general/*.onnx"))
    up = MODEL / "upscayl"
    up_exe = (up / "upscayl-bin.exe").is_file()
    up_models = any(((d / "realesrgan-x4plus.bin").is_file() and (d / "realesrgan-x4plus.param").is_file())
                    for d in (up / "models", up))
    pf_exe = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Upscayl" / "resources" / "bin" / "upscayl-bin.exe"
    up_ok = (up_exe and up_models) or pf_exe.is_file()
    if up_ok:
        up_note = "就绪" if (up_exe and up_models) else f"用本机 Upscayl：{pf_exe}"
    else:
        up_note = "缺 model/upscayl/upscayl-bin.exe + models/realesrgan-x4plus.bin/.param"
    opt.append(("Upscayl (图片处理·放大)", up_ok, up_note))
    for name, ok, _n in opt:
        st["opt:" + name] = ok

    if verbose:
        print()
        for name, ok, note in rows:
            print(f"  [{'OK' if ok else '--'}] {name:24} {note}")
        print()
        print("  手动安装的可选组件（缺了只影响对应功能，见 README「手动安装的可选组件」）：")
        for name, ok, note in opt:
            print(f"  [{'OK' if ok else '..'}] {name:24} {note}")
        print()
    st["_all_ok"] = all(r[1] for r in rows)
    return st


# ── 主流程 ────────────────────────────────────────────────────────────

ALL_KEYS = ["ffmpeg", "deno", "git", "deps", "torch", "cosyvoice-code", "cosyvoice-deps",
            "weights-whisper", "weights-cosyvoice"]

# 装失败只警告、不让整体返回失败的系统工具（只影响 YouTube / 源码克隆）
SOFT_KEYS = {"deno", "git"}

EXTRA_KEYS = []

# 仅用于估算「还需下载多少」，已在本地的不计入
DL_SIZE_GB = {"weights-whisper": 0.5, "weights-cosyvoice": 9.0}

# key → 该项是否已满足（读体检结果）
DONE_OF = {
    "ffmpeg": "ffmpeg",
    "deno": "deno",
    "git": "git",
    "deps": "voice_pkg",
    "torch": "torch",
    "cosyvoice-code": "cosyvoice-code",
    "cosyvoice-deps": "cosyvoice-deps",
    "weights-whisper": "weights-whisper",
    "weights-cosyvoice": "weights-cosyvoice",
}

MENU_SPEC = [
    ("1", ["ffmpeg"], "修录屏"),
    ("2", ["deps", "weights-whisper"], "修克隆逐字稿"),
    ("4", ["git", "torch", "cosyvoice-code", "cosyvoice-deps", "weights-cosyvoice"], "修语音克隆"),
    ("5", ALL_KEYS, "全部"),
    ("6", ["deno"], "修 YouTube（Deno）"),
]


def _todo(keys, st) -> list:
    """剔除已满足的项，只留真正要做的。"""
    return [k for k in keys if not st.get(DONE_OF.get(k, k))]


def _menu_note(keys, st) -> str:
    """按实际缺口生成说明，已就绪的不再吓唬人报体积。"""
    todo = _todo(keys, st)
    if not todo:
        return "已就绪，无需操作"
    gb = sum(DL_SIZE_GB.get(k, 0) for k in todo)
    desc = "、".join({
        "ffmpeg": "ffmpeg", "deno": "Deno", "git": "Git", "deps": "pip 依赖", "torch": "torch",
        "cosyvoice-code": "源码", "cosyvoice-deps": "依赖包",
        "weights-whisper": "whisper 权重",
        "weights-cosyvoice": "克隆权重",
    }[k] for k in todo)
    return f"{desc}" + (f"，需下载约 {gb:.1f}GB" if gb else "，无需下载")


def build_menu(st) -> list:
    rows = []
    missing = _todo(ALL_KEYS, st)
    if missing:
        gb = sum(DL_SIZE_GB.get(k, 0) for k in missing)
        rows.append(("0", missing,
                     "只装缺的（推荐）—— " +
                     ("无需下载" if not gb else f"需下载约 {gb:.1f}GB")))
    for code, keys, title in MENU_SPEC:
        rows.append((code, _todo(keys, st), f"{title}（{_menu_note(keys, st)}）"))
    rows.append(("c", [], "只体检，不装"))
    return rows


def main() -> int:
    global ASSUME_YES
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--only", action="append", default=[],
                    help="指定组件，可重复；可选 " + " / ".join(ALL_KEYS + EXTRA_KEYS))
    ap.add_argument("--all", action="store_true", help="全部安装")
    ap.add_argument("--check", action="store_true", help="检查组件")
    ap.add_argument("--check-deep", action="store_true", dest="check_deep",
                    help="检查组件（兼容旧参数）")
    ap.add_argument("--mirror", choices=["hf", "modelscope"], default="hf",
                    help="权重下载源，国内建议 modelscope")
    ap.add_argument("--yes", action="store_true", help="所有确认一律 y")
    args = ap.parse_args()
    ASSUME_YES = args.yes

    print("桌面助手 v9.21 · 组件安装")
    print("项目根：", ROOT)
    print("Python：", PY)

    cuda = detect_cuda()
    if cuda:
        print(f"显卡：检测到 NVIDIA，驱动支持 CUDA {cuda}")
    else:
        print("显卡：未检测到 NVIDIA（将使用 CPU 版 torch）")

    if args.check or args.check_deep:
        check_all()
        return 0

    keys = list(args.only)
    if args.all:
        # --all 也只做缺的，不重复下已在 model/ 里的权重
        keys = _todo(ALL_KEYS, check_all(verbose=False))
        if not keys:
            print("\n所有组件均已就绪，无需安装。")
            check_all()
            return 0
    if not keys:
        st = check_all()
        menu = build_menu(st)
        if st.get("_all_ok"):
            print("所有组件均已就绪。如需重装可用 --only <组件名>。")
            return 0
        hr("要装什么？")
        for k, _, desc in menu:
            print(f"  {k}. {desc}")
        print("  q. 退出")
        try:
            c = input("\n选择：").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 0
        if c in {"", "q"}:
            return 0
        if c == "c":
            check_all()
            return 0
        hit = next((m for m in menu if m[0] == c), None)
        if not hit:
            print("无效选择")
            return 2
        keys = hit[1]
        if not keys:
            print("该项已就绪，无需操作。")
            return 0

    bad = [k for k in keys if k not in ALL_KEYS and k not in EXTRA_KEYS]
    if bad:
        print("未知组件：", ", ".join(bad))
        return 2

    # 固定顺序执行，避免先下权重后装库
    results = {}
    order = ALL_KEYS + [k for k in EXTRA_KEYS if k in keys and k not in ALL_KEYS]
    for k in [x for x in order if x in keys]:
        if k == "ffmpeg":
            results[k] = do_ffmpeg()
        elif k == "deno":
            results[k] = do_deno()
        elif k == "git":
            results[k] = do_git()
        elif k == "deps":
            results[k] = do_deps()
        elif k == "torch":
            results[k] = do_torch(cuda)
        elif k == "cosyvoice-code":
            results[k] = do_cosyvoice_code()
        elif k == "cosyvoice-deps":
            results[k] = do_cosyvoice_deps()
        else:
            results[k] = do_weights(k, args.mirror)

    hr("安装结果")
    for k, ok in results.items():
        soft = (not ok) and k in SOFT_KEYS
        print(f"  [{'OK' if ok else ('..' if soft else '!!')}] {k}" + ("（可稍后手动安装，不影响其它功能）" if soft else ""))

    if set(keys) - {"ffmpeg", "deno", "git"}:
        check_all()
        print("★ 装完请【完全退出并重启】桌面助手")
    if any(k == "ffmpeg" for k in results):
        print("★ 装过 ffmpeg 的话，要新开一个命令行窗口 PATH 才生效。")
    return 0 if all(ok for k, ok in results.items() if k not in SOFT_KEYS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
