"""Isolated CPU worker. Only --install may contact Hugging Face."""
import json
import os
from pathlib import Path
import sys
import time

def reply(pipe, metadata, pcm=b""):
    pipe.write((json.dumps(metadata, ensure_ascii=True) + "\n").encode("ascii"))
    pipe.write(pcm)
    pipe.flush()


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "model" / "NeuTTS-Mini-1"
READY = CACHE / "ready-v2"


def audio(model, text, voice):
    import numpy as np
    produced = False
    for chunk in model.infer_stream(text, language="zh", speaker=voice):
        if chunk.size:
            produced = True
            yield (np.clip(chunk, -1, 1) * 32767).astype("<i2").tobytes()
    if not produced:
        raise RuntimeError("NeuTTS 未生成音频")


def local_model():
    return all((CACHE / name).is_file() for name in (
        "config.json", "neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf"))


def load():
    local = local_model()
    if local:
        os.environ["HF_HUB_OFFLINE"] = "1"
    from neutts import NeuTTSMini
    return NeuTTSMini(str(CACHE)) if local else NeuTTSMini()


def install():
    import subprocess
    CACHE.mkdir(parents=True, exist_ok=True)
    if "--verify" not in sys.argv:
        local = local_model()
        if local:
            print(f"使用已有模型 {CACHE}，无需下载或登录。", flush=True)
        else:
            from huggingface_hub import get_token, login
            if not get_token():
                login(add_to_git_credential=False)
            load()
        # Test a fresh, offline process with the same cache as the reader.
        subprocess.run([sys.executable, __file__, "--verify"], check=True)
        READY.write_text("local" if local else "2.0.1", encoding="ascii")
        print("中文离线测试通过，重新打开阅读器即可使用 NeuTTS Mini 1。")
        return
    os.environ["HF_HUB_OFFLINE"] = "1"
    start = time.perf_counter()
    model = load()
    for voice in ("wei", "mei", "hao"):
        before = time.perf_counter()
        chunks = audio(model, "你好，这是阅读器的中文朗读测试。", voice)
        first = next(chunks)
        now = time.perf_counter()
        size = len(first) + sum(map(len, chunks))
        print(f"{voice} 首块 {(now-before)*1000:.0f} ms，音频 {size/2/model.sample_rate:.2f} 秒")
        if voice == "wei":
            print(f"含模型加载到首块 {(now-start)*1000:.0f} ms")


def serve():
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        try:
            model = load()
            reply(pipe, {"rate": int(model.sample_rate)})
            for line in sys.stdin.buffer:
                req = json.loads(line)
                for pcm in audio(model, req["text"], req["voice"]):
                    reply(pipe, {"bytes": len(pcm), "rate": int(model.sample_rate)}, pcm)
                reply(pipe, {"done": True})
        except Exception as exc:
            reply(pipe, {"error": str(exc) or type(exc).__name__})
            return 1
    return 0


if __name__ == "__main__":
    os.environ["HF_HUB_CACHE"] = str(CACHE)
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    if "--install" in sys.argv or "--verify" in sys.argv:
        install()
    else:
        raise SystemExit(serve())
