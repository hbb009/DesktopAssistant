"""阅读器的 Qwen3-TTS 中文朗读和分段播放。"""
import json
import os
import subprocess
import queue
import threading
import time
from pathlib import Path

# reader.pyw 也可从 MarkdownViewer 目录单独启动。
if not __package__:
    import sys
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.append(root)
from utils.idle_unload import IdleUnload



_FIRST = 32
_REST = 96
_MIN = 16
_ENDS = '。！？!?…\n'


def speak_pieces(text, first=_FIRST, rest=_REST):
    """按句切开，再收成一小段一小段。第一段短一些，好尽快出声。"""
    raw = (text or '').replace('\u00a0', ' ').strip()
    if not raw:
        return []
    first = max(8, int(first))
    rest = max(first, int(rest))
    bits = []
    buf = []
    for ch in raw:
        buf.append(ch)
        ended = ch in _ENDS or (ch in '；;' and len(buf) >= 12)
        if ended or len(buf) >= rest:
            piece = ''.join(buf).strip()
            if piece:
                bits.append(piece)
            buf = []
    tail = ''.join(buf).strip()
    if tail:
        bits.append(tail)
    chunks = []
    cur = ''
    limit = first
    for bit in bits:
        if cur and len(cur) + len(bit) > limit:
            chunks.append(cur)
            cur = bit
            limit = rest
        else:
            cur += bit
        if len(cur) >= limit:
            chunks.append(cur)
            cur = ''
            limit = rest
    if cur:
        chunks.append(cur)
    merged = []
    for ch in chunks:
        limit = first if len(merged) == 1 else rest + _MIN
        if merged and len(ch) < _MIN and len(merged[-1]) + len(ch) <= limit:
            merged[-1] += ch
        else:
            merged.append(ch)
    return merged


class _AudioPlay:
    """把模型生成的单声道 PCM 直接送到音频设备。"""
    def __init__(self):
        self._stream = None
        self._paused = False
        self._position = 0
        self._length = 0

    def start(self, pcm, rate):
        import numpy as np
        import sounddevice as sd

        self.close()
        samples = np.frombuffer(pcm, dtype="<i2")
        self._length = len(samples)
        self._position = 0

        def fill(out, frames, timing, status):
            out.fill(0)
            if self._paused:
                return
            start = self._position
            count = min(frames, len(samples) - start)
            out[:count, 0] = samples[start:start + count]
            self._position = start + count
            if self._position == len(samples):
                raise sd.CallbackStop

        self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", callback=fill)
        self._stream.start()

    def sync(self, paused):
        self._paused = paused

    def finished(self):
        return self._stream is None or not self._stream.active

    def progress(self):
        return self._position / self._length if self._length else None

    def close(self):
        if self._stream is not None:
            try:
                self._stream.abort()
            finally:
                self._stream.close()
                self._stream = None
        self._length = self._position = 0
        self._paused = False


MODEL = "Qwen3-TTS-12Hz-1.7B-CustomVoice"
TTS_MISSING = "TTS: 未安装"
VOICES = {"男": "Dylan", "女": "Serena"}
VOICE_CHOICES = {
    "男": {
        "Dylan": "北京话 · 清亮自然",
        "Uncle_Fu": "中文 · 低沉醇厚",
        "Eric": "四川话 · 明快微哑",
        "Ryan": "英语 · 节奏鲜明",
        "Aiden": "美式英语 · 清朗阳光",
    },
    "女": {
        "Serena": "中文 · 温暖柔和",
        "Vivian": "中文 · 清亮有棱角",
        "Ono_Anna": "日语 · 轻快俏皮",
        "Sohee": "韩语 · 温暖细腻",
    },
}
MODEL_FILES = ("config.json", "model.safetensors", "tokenizer_config.json",
               "speech_tokenizer/config.json", "speech_tokenizer/model.safetensors")


def selected_voice(settings, gender):
    voices = settings.get("reader_voices") if isinstance(settings, dict) else None
    voice = voices.get(gender) if isinstance(voices, dict) else None
    return voice if isinstance(voice, str) and voice in VOICE_CHOICES[gender] else VOICES[gender]


def _model_ready(model):
    return all((model / name).is_file() for name in MODEL_FILES)


def resolve_voice(root, gender="男"):
    model = Path(root) / "model" / MODEL
    ready = _model_ready(model)
    try:
        with (Path(root) / "userdata" / "user.txt").open(encoding="utf-8") as f:
            prefs = json.load(f)
    except (OSError, ValueError):
        prefs = {}
    settings = prefs.get("voice_input") if isinstance(prefs, dict) else None
    return {"ok": ready, "error": "" if ready else "缺少 Qwen3-TTS 模型",
            "model_dir": model, "voice": selected_voice(settings, gender or "男")}


def tts_model_label(root=None):
    return MODEL if _model_ready(Path(root or ".") / "model" / MODEL) else TTS_MISSING


class _GpuWorker:
    def __init__(self, directory):
        python = directory.parent.parent / "runtime" / "reader-tts" / "Scripts" / "python.exe"
        if not python.is_file():
            raise RuntimeError("缺少阅读器推理环境 runtime/reader-tts")
        script = Path(__file__).with_name("qwen_tts_worker.py")
        self.proc = subprocess.Popen(
            [str(python), "-B", str(script), str(directory)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"},
        )

    def response(self):
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("Qwen3-TTS 推理进程已退出")
        result = json.loads(line)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def generate(self, text, voice):
        self.proc.stdin.write((json.dumps({"text": text, "voice": voice}) + "\n").encode("ascii"))
        self.proc.stdin.flush()
        meta = self.response()
        pcm = self.proc.stdout.read(meta["bytes"])
        if len(pcm) != meta["bytes"]:
            raise RuntimeError("朗读音频传输中断")
        return pcm, meta["rate"]

    def terminate(self):
        if self.proc.poll() is None:
            self.proc.kill()

    def close(self):
        self.terminate()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


class QwenReader:
    """持有一个本地模型；播放当前段时在后台准备下一段。"""

    def __init__(self, emit, player=None):
        self._emit = emit
        self._play = player if player is not None else _AudioPlay()
        self._model = None
        self._idle = IdleUnload("Qwen3-TTS", self._release_model)
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._paused = False
        self._live = None
        self._thread = threading.Thread(target=self._loop, name="reader-qwen-tts", daemon=True)
        self._thread.start()

    def start(self, text, gen, cfg):
        with self._lock:
            self._live = gen
            self._paused = False
            self._play.close()
        self._q.put((text, gen, cfg))

    def pause(self):
        with self._lock:
            self._paused = True
            self._play.sync(True)

    def resume(self):
        with self._lock:
            self._paused = False
            self._play.sync(False)

    def stop(self):
        with self._lock:
            self._live = None
            self._paused = False
            self._play.close()

    def close(self):
        self.stop()
        with self._lock:
            if self._model is not None:
                self._model.terminate()
        self._q.put(None)

    def progress(self):
        with self._lock:
            return self._play.progress()

    def _loop(self):
        while True:
            task = self._q.get()
            if task is None:
                self._release_model()
                return
            text, gen, cfg = task
            if self._live != gen:
                continue
            try:
                with self._idle.use():
                    self._say(text, gen, cfg)
                if self._live == gen:
                    self._emit(gen, "done", "")
            except Exception as exc:
                self._release_model()
                if self._live == gen:
                    self._emit(gen, "error", str(exc))

    def _wait_for_turn(self, gen):
        while self._live == gen:
            with self._lock:
                if self._paused:
                    self._play.sync(True)
                elif self._play.finished():
                    return True
            time.sleep(0.04)
        return False

    def _release_model(self):
        with self._lock:
            model, self._model = self._model, None
        if model is not None:
            model.close()

    def _say(self, text, gen, cfg):
        if self._model is None:
            self._emit(gen, "status", "加载模型…")
            with self._lock:
                if self._live != gen:
                    return
                self._model = _GpuWorker(cfg["model_dir"])
            self._model.response()  # 模型已在指定 GPU 就绪
        if self._live != gen:
            return
        self._emit(gen, "status", "合成中…")
        try:
            for piece in speak_pieces(text):
                if self._live != gen:
                    return
                pcm, rate = self._model.generate(piece, cfg["voice"])
                if not self._wait_for_turn(gen):
                    return
                with self._lock:
                    if self._live != gen:
                        return
                    self._play.start(pcm, rate)
                    self._play.sync(self._paused)
                self._emit(gen, "play", piece)
                self._emit(gen, "status", "朗读中")
            self._wait_for_turn(gen)
        finally:
            with self._lock:
                self._play.close()
