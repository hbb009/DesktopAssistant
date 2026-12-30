"""Read-only checks for the separate model environments, run off the GUI thread."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from importlib import metadata

from utils.app_paths import app_root

# Key, purpose, environment, distribution, import used by the corresponding worker.
RUNTIMES = {
    "omni": ("语音录入", "qwen-voice", "transformers", "from transformers import Qwen2_5OmniProcessor, Qwen2_5OmniThinkerForConditionalGeneration"),
    "mini": ("快速朗读", "neutts-mini", "neutts", "from neutts import NeuTTSMini"),
}


def run_probe(args, cancelled=lambda: False, timeout=8):
    import time
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1")
    env.setdefault("NUMBA_CACHE_DIR", str(Path(tempfile.gettempdir()) / "DesktopAssistant" / "numba"))
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        end = time.monotonic() + timeout
        while True:
            try:
                output = proc.communicate(timeout=0.15)[0].decode("utf8", "replace").strip()
                break
            except subprocess.TimeoutExpired:
                if cancelled() or time.monotonic() >= end:
                    # Windows venv launchers may have a Python child holding the output pipe.
                    if os.name == "nt":
                        import psutil
                        try:
                            for child in psutil.Process(proc.pid).children(recursive=True):
                                child.kill()
                        except psutil.Error:
                            pass
                    proc.kill()
                    proc.communicate()
                    raise TimeoutError("检测中止或超时")
        if proc.returncode:
            raise RuntimeError(output.splitlines()[-1][:300] if output else f"退出码 {proc.returncode}")
        return output


def runtime_state(key, deep=False, cancelled=lambda: False):
    """Use the runtime's own sys.path, including shared packages from its base Python."""
    from packaging.requirements import Requirement
    root = Path(app_root())
    if key == "voice":
        from utils.whisper_runtime import isolated_whisper_command
        command = isolated_whisper_command()
        if not command:
            return True, "已安装", metadata.version("faster-whisper"), "主环境 · faster-whisper"
        python = Path(command[0])
        folder, package, statement = "whisper", "faster-whisper", "from faster_whisper import WhisperModel"
    else:
        _, folder, package, statement = RUNTIMES[key]
        python = root / "runtime" / folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        return False, "缺环境", "", str(python)
    manifest = root / "requirements-models.txt"
    prefix = f"# @runtime {folder} "
    specs = next((line[len(prefix):].split() for line in manifest.read_text("utf8").splitlines()
                  if line.startswith(prefix)), [])
    if not specs:
        return False, "缺清单", "", f"{manifest} · {folder}"
    deps = [Requirement(spec) for spec in specs]
    code = """
import importlib.metadata as m, json, sys
versions = {}
for name in sys.argv[1:]:
    try:
        versions[name] = m.version(name)
    except m.PackageNotFoundError:
        versions[name] = ''
print(json.dumps(versions))
"""
    args = [str(python), "-B", "-c"]
    versions = json.loads(run_probe(args + [code, *(d.name for d in deps)], cancelled).splitlines()[-1])
    version = versions.get(package, "")
    detail = str(python) + "\n" + "\n".join(f"{k}  {v or '缺失'}" for k, v in versions.items())
    for dep in deps:
        if not versions[dep.name]:
            return False, "缺依赖", version, detail
        if not dep.specifier.contains(versions[dep.name], prereleases=True):
            return False, "版本不符", version, detail + f"\n需要 {dep}"
    if deep:
        try:
            run_probe(args + [statement], cancelled, timeout=60)
        except (OSError, RuntimeError, TimeoutError) as exc:
            return False, "加载失败", version, detail + "\n" + str(exc)
    return True, "加载通过" if deep else "已安装", version, detail
