"""阅读器的 NeuTTS Mini 1 / Qwen3-TTS 中文朗读和分段播放。"""
from collections import deque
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



_FIRST = 24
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
        if not bits and len(buf) >= 10 and ch in "，,：:、":
            ended = True
        if ended or len(buf) >= (rest if bits else first):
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


class _StreamBuffer:
    """Single producer and one audio callback. Temporary starvation is not EOF."""
    def __init__(self):
        self.blocks = deque()
        self.length = 0
        self.done = False
        self.offset = 0

    def append(self, pcm):
        import numpy as np
        samples = np.frombuffer(pcm, dtype="<i2")
        self.length += len(samples)
        self.blocks.append(samples)

    def read(self, out):
        pos = 0
        while self.blocks and pos < len(out):
            block = self.blocks[0]
            n = min(len(out) - pos, len(block) - self.offset)
            out[pos:pos+n] = block[self.offset:self.offset+n]
            pos += n
            self.offset += n
            if self.offset == len(block):
                self.blocks.popleft()
                self.offset = 0
        return pos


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
        if isinstance(pcm, _StreamBuffer):
            self._buffer = pcm
            self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16",
                                           callback=self._fill_stream)
            self._stream.start()
            return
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

    def _fill_stream(self, out, frames, timing, status):
        import sounddevice as sd
        out.fill(0)
        if self._paused:
            return
        self._position += self._buffer.read(out[:, 0])
        if self._buffer.done and not self._buffer.blocks:
            raise sd.CallbackStop

    def sync(self, paused):
        self._paused = paused

    def finished(self):
        return self._stream is None or not self._stream.active

    def progress(self):
        if getattr(self, "_buffer", None) is not None and self._buffer.done:
            self._length = self._buffer.length
        return self._position / self._length if self._length else None

    def close(self):
        if self._stream is not None:
            try:
                self._stream.abort()
            finally:
                self._stream.close()
                self._stream = None
        self._buffer = None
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


MINI = "NeuTTS-Mini-1"
MINI_VOICES = {"男": {"wei": "普通话", "hao": "普通话"}, "女": {"mei": "普通话"}}


def mini_ready(root):
    root = Path(root)
    directory = root / "model" / MINI
    if not (root / "runtime/neutts-mini/Scripts/python.exe").is_file():
        return False
    try:
        source = (directory / "ready-v2").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return False
    if source == "local":
        return all((directory / name).is_file() for name in (
            "config.json", "neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf"))
    return source == "2.0.1"


def resolve_voice(root, gender="男"):
    model = Path(root) / "model" / MODEL
    ready = _model_ready(model)
    try:
        with (Path(root) / "userdata" / "user.txt").open(encoding="utf-8") as f:
            prefs = json.load(f)
    except (OSError, ValueError):
        prefs = {}
    settings = prefs.get("voice_input") if isinstance(prefs, dict) else None
    settings = settings if isinstance(settings, dict) else {}
    gender = gender or "男"
    if settings.get("reader_engine") != "qwen" and mini_ready(root):
        choices = MINI_VOICES[gender]
        voice = settings.get("mini_voice") if gender == "男" else "mei"
        return {"ok": True, "error": "", "model_dir": Path(root) / "model" / MINI,
                "voice": voice if voice in choices else next(iter(choices))}
    return {"ok": ready, "error": "" if ready else "缺少 Qwen3-TTS 模型",
            "model_dir": model, "voice": selected_voice(settings, gender or "男")}


def tts_model_label(root=None):
    cfg = resolve_voice(root or ".")
    if not cfg["ok"]:
        return TTS_MISSING
    return "NeuTTS Mini 1" if cfg["model_dir"].name == MINI else MODEL


class _ReaderWorker:
    def __init__(self, directory):
        self.directory = directory
        self.streaming = directory.name == MINI
        runtime = "neutts-mini" if self.streaming else "reader-tts"
        python = directory.parent.parent / "runtime" / runtime / "Scripts" / "python.exe"
        if not python.is_file():
            raise RuntimeError(f"缺少阅读器推理环境 runtime/{runtime}")
        script = Path(__file__).with_name("neutts_worker.py" if self.streaming else "qwen_tts_worker.py")
        self.proc = subprocess.Popen(
            [str(python), "-B", str(script), str(directory)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"},
        )

    def response(self):
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("阅读器推理进程已退出")
        result = json.loads(line)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def generate(self, text, voice):
        self.proc.stdin.write((json.dumps({"text": text, "voice": voice}) + "\n").encode("ascii"))
        self.proc.stdin.flush()
        while True:
            meta = self.response()
            if meta.get("done"):
                return
            pcm = self.proc.stdout.read(meta["bytes"])
            if len(pcm) != meta["bytes"]:
                raise RuntimeError("朗读音频传输中断")
            yield pcm, meta["rate"]
            if not self.streaming:
                return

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
        self._idle = IdleUnload("Reader-TTS", self._release_model)
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._paused = False
        self._live = None
        self._thread = threading.Thread(target=self._loop, name="reader-tts", daemon=True)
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
        if self._model is not None and self._model.directory != cfg["model_dir"]:
            self._release_model()
        if self._model is None:
            self._emit(gen, "status", "加载模型…")
            with self._lock:
                if self._live != gen:
                    return
                self._model = _ReaderWorker(cfg["model_dir"])
            self._model.response()
        if self._live != gen:
            return
        self._emit(gen, "status", "合成中…")
        try:
            for piece in speak_pieces(text):
                if self._live != gen:
                    return
                blocks = self._model.generate(piece, cfg["voice"])
                pcm, rate = next(blocks)
                buffer = None
                if self._model.streaming:
                    buffer = _StreamBuffer()
                    buffer.append(pcm)
                if not self._wait_for_turn(gen):
                    if buffer is not None:
                        self._release_model()
                    return
                with self._lock:
                    if self._live == gen:
                        self._play.start(buffer or pcm, rate)
                        self._play.sync(self._paused)
                self._emit(gen, "play", piece)
                self._emit(gen, "status", "朗读中")
                if buffer is not None:
                    for block, _ in blocks:
                        if self._live != gen:
                            # Discard the interrupted pipe, including unread frames.
                            self._release_model()
                            return
                        buffer.append(block)
                    buffer.done = True
            self._wait_for_turn(gen)
        finally:
            with self._lock:
                self._play.close()
