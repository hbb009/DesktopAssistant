import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from MarkdownViewer import cosy_speak as speech


class ReaderMiniTests(unittest.TestCase):
    def test_auto_and_manual(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            for name in speech.MODEL_FILES:
                f = root / "model" / speech.MODEL / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.touch()
            self.assertEqual(speech.resolve_voice(root)["voice"], "Dylan")
            for name in ("runtime/neutts-mini/Scripts/python.exe", f"model/{speech.MINI}/ready-v2"):
                f = root / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.touch()
            f.write_text("2.0.1", encoding="ascii")
            self.assertEqual(speech.tts_model_label(root), "NeuTTS Mini 1")
            self.assertEqual(speech.resolve_voice(root, "女")["voice"], "mei")
            self.assertEqual(speech.resolve_voice(root)["voice"], "wei")
            (root / "userdata").mkdir()
            (root / "userdata/user.txt").write_text(json.dumps({
                "voice_input": {"reader_engine": "qwen", "reader_voices": {"男": "Eric"}}
            }), encoding="utf8")
            self.assertEqual(speech.resolve_voice(root)["voice"], "Eric")

    def test_local_weights_offline(self):
        import os
        from MarkdownViewer import neutts_worker as worker
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ):
            root = Path(home)
            runtime = root / "runtime/neutts-mini/Scripts/python.exe"
            runtime.parent.mkdir(parents=True)
            runtime.touch()
            folder = root / "model" / speech.MINI
            folder.mkdir(parents=True)
            for name in ("config.json", "neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf"):
                (folder / name).touch()
            self.assertFalse(speech.mini_ready(root))
            package = Mock()
            ready = folder / "ready-v2"
            with patch.object(worker, "CACHE", folder), patch.object(worker, "READY", ready), \
                    patch.dict("sys.modules", {"neutts": package, "huggingface_hub": None}):
                worker.load()
                package.NeuTTSMini.assert_called_once_with(str(folder))
                self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")
                with patch("subprocess.run", side_effect=RuntimeError):
                    self.assertRaises(RuntimeError, worker.install)
                self.assertFalse(ready.exists())
                with patch("subprocess.run") as verify:
                    worker.install()
                    verify.assert_called_once()
                self.assertTrue(speech.mini_ready(root))
                (folder / "neutts-decoder-q8_0.gguf").unlink()
                self.assertFalse(speech.mini_ready(root))

    def test_pipe(self):
        worker = speech._ReaderWorker.__new__(speech._ReaderWorker)
        worker.proc = Mock(stdin=io.BytesIO())
        frame = b'{"rate":24000,"bytes":2}\n\x00\x00'
        worker.proc.stdout = io.BytesIO(frame*2 + b'{"done":true}\n' + frame)
        worker.streaming = True
        self.assertEqual(list(worker.generate("好", "mei")), [(bytes(2), 24000)]*2)
        worker.streaming = False
        self.assertEqual(list(worker.generate("好", "Dylan")), [(bytes(2), 24000)])

    def test_callback_starvation_pause_and_resume(self):
        buf = speech._StreamBuffer()
        player = speech._AudioPlay()
        player._buffer = buf
        out = np.zeros((3,1), dtype=np.int16)
        player._fill_stream(out,3,None,None)
        buf.append(np.arange(1,5,dtype="<i2").tobytes())
        player.sync(True)
        player._fill_stream(out,3,None,None)
        self.assertEqual(player._position,0)
        player.sync(False)
        player._fill_stream(out,3,None,None)
        self.assertEqual(out.flatten().tolist(), [1,2,3])
        buf.append(np.arange(5,7,dtype="<i2").tobytes())
        player._fill_stream(out,3,None,None)
        self.assertEqual(out.flatten().tolist(), [4,5,6])

    def test_first_block_starts_before_end(self):
        player = Mock()
        done = threading.Event()
        def emit(gen, kind, msg):
            if kind == "done":
                done.set()
        reader = speech.QwenReader(emit, player)
        def generate(text, voice):
            yield bytes(4), 24000
            player.start.assert_called_once()
            yield bytes(6), 24000
        with patch.object(speech, "_ReaderWorker") as worker:
            worker.return_value.generate.side_effect = generate
            try:
                reader.start("测试朗读。", 2, {"model_dir": Path("mini"), "voice": "wei"})
                self.assertTrue(done.wait(2))
                buf = player.start.call_args.args[0]
                self.assertEqual(buf.length, 5)
                self.assertTrue(buf.done)
            finally:
                reader.close()
                reader._thread.join(2)

    def test_long_first_sentence(self):
        text = "朗读" * 100
        pieces = speech.speak_pieces(text)
        self.assertLessEqual(len(pieces[0]), 24)
        self.assertEqual("".join(pieces), text)
