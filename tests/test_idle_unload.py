import threading
import unittest
from unittest.mock import Mock, patch

from utils.idle_unload import IDLE_SECONDS, IdleUnload


class IdleTests(unittest.TestCase):
    def test_timer_waits_for_last_user_even_on_exception(self):
        self.assertEqual(IDLE_SECONDS, 180)
        done = threading.Event()
        resource = IdleUnload("test", done.set, 0.03)
        with resource.use():
            pass
        with resource.use():
            with self.assertRaises(ValueError), resource.use():
                raise ValueError()
            self.assertFalse(done.wait(0.12))
        self.assertTrue(done.wait(2))

    def test_reuse_extends_deadline(self):
        done = Mock()
        r = IdleUnload("test", done)
        with patch("utils.idle_unload.threading.Timer"), patch(
            "utils.idle_unload.time.monotonic", side_effect=[0, 170, 180, 350]
        ):
            with r.use():
                pass
            with r.use():
                pass
            r._expire()
            done.assert_not_called()
            r._expire()
            done.assert_called_once_with()

    def test_new_call_waits_for_cleanup(self):
        started, finish, used = (threading.Event() for _ in range(3))

        def cleanup():
            started.set()
            finish.wait(2)

        r = IdleUnload("test", cleanup, 0.02)
        with r.use():
            pass
        self.assertTrue(started.wait(2))

        def call():
            with r.use():
                used.set()

        worker = threading.Thread(target=call)
        worker.start()
        try:
            self.assertFalse(used.wait(0.08))
        finally:
            finish.set()
            worker.join(2)
        self.assertTrue(used.is_set())

    def test_translation_restarts(self):
        from utils import translate_opus as tr
        from pathlib import Path
        import json

        def respond(path):
            meta = json.loads(Path(path.strip()).read_text(encoding="utf8"))
            Path(meta["out"]).write_text('{"ok":true,"texts":["hello"]}', encoding="utf8")

        idle = IdleUnload("translation", tr._stop_daemon, 0.03)
        with patch.object(tr, "_DAEMON", None), patch.object(tr, "_TRANSLATION", idle), \
                patch.object(tr, "opus_direction_ready", return_value=True), \
                patch("utils.app_paths.is_frozen", return_value=True), \
                patch("subprocess.Popen") as spawn:
            for _ in range(2):
                proc = Mock()
                proc.poll.return_value = None
                proc.stdin.write.side_effect = respond
                reaped = threading.Event()
                proc.wait.side_effect = lambda **kw: reaped.set()
                spawn.return_value = proc
                self.assertEqual(tr.translate_batch(["你好"]), ["hello"])
                self.assertTrue(reaped.wait(2))
                proc.stdin.close.assert_called_once()
                proc.wait.assert_called_once()
                self.assertIsNone(tr._DAEMON)
            self.assertEqual(spawn.call_count, 2)

    def test_reader_pause_protects_worker(self):
        from MarkdownViewer.cosy_speak import QwenReader
        started, resume, closed = (threading.Event() for _ in range(3))
        reader = QwenReader(Mock(), player=Mock())
        reader._idle.seconds = 0.03

        def say(*args):
            reader._model = Mock()
            reader._model.close.side_effect = closed.set
            started.set()
            resume.wait(2)

        reader._say = say
        try:
            reader.start("测试", 1, {})
            self.assertTrue(started.wait(2))
            reader.pause()
            self.assertFalse(closed.wait(0.12))
            reader.resume()
            resume.set()
            self.assertTrue(closed.wait(2))
        finally:
            resume.set()
            reader.close()
            reader._thread.join(2)

    def test_ocr_releases_daemon(self):
        from utils import ocr_util as ocr
        proc = Mock()
        proc.poll.return_value = None
        closed = threading.Event()
        proc.wait.side_effect = lambda **kw: closed.set()
        idle = IdleUnload("OCR", ocr._kill_ocr_daemon, 0.03)
        with patch.object(ocr, "_OCR_DAEMON", proc), patch.object(
            ocr, "_OCR_IDLE", idle
        ), patch.object(ocr, "_run_ocr_daemon", return_value={"ok": True}):
            self.assertTrue(ocr._run_ocr_job({})["ok"])
            self.assertTrue(closed.wait(2))
            self.assertIsNone(ocr._OCR_DAEMON)

    def test_auk_shutdown_after_result(self):
        from utils.auk_client import AukClient
        client = AukClient()
        client._idle.seconds = 0.03
        proc = client.proc = Mock()
        proc.poll.return_value = None
        proc.stdout.readline.return_value = '{"ok":true}'
        closed = threading.Event()
        proc.wait.side_effect = lambda **kw: closed.set()
        with patch.object(client, "_ensure"):
            self.assertTrue(client.run({})["ok"])
            self.assertTrue(closed.wait(2))
            self.assertIsNone(client.proc)
            self.assertIn("shutdown", proc.stdin.write.call_args.args[0])
