import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PyQt5.QtWidgets import QApplication
from utils import photo_viewer_cfg as viewer, user_prefs as prefs
from utils.focus_process import FocusProcess
from utils.prefs_writer import PrefsWriter
from utils.ui_watchdog import UiWatchdog


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_coalescing_and_barrier(self):
        started, release = threading.Event(), threading.Event()
        writes = []

        def write(p):
            started.set()
            release.wait(2)
            writes.append(p["a"][0])
            return True

        writer = PrefsWriter(write)
        writer.submit({"a": [1]}, Mock())
        self.assertTrue(started.wait(1))
        writer.submit({"a": [2]}, Mock())
        last = {"a": [3]}
        writer.submit(last, Mock())
        last["a"][0] = 99
        release.set()
        self.assertTrue(writer.submit({"a": [4]}))
        self.assertEqual(writes, [1, 3, 4])

    def test_retry_and_failure_reporting(self):
        completed = threading.Event()
        writer = PrefsWriter(Mock(side_effect=[False, True, False]))
        writer.submit({}, lambda *args: completed.set())
        self.assertTrue(completed.wait(2))
        self.assertFalse(writer.submit({}))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "user.txt"
        for ctx in (patch.object(prefs, "user_file_path", return_value=str(self.path)),
                    patch.object(viewer, "_user_file", return_value=str(self.path)),
                    patch.dict(viewer._SAVED_AUTO_FIT, known=False),
                    patch.dict(viewer._CFG_CACHE, mark=None, section=None)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_noop_and_external_auto_fit(self):
        p = prefs.default_prefs()
        self.assertTrue(prefs.save_user_prefs(p))
        with patch.object(os, "replace", wraps=os.replace) as replace:
            self.assertTrue(prefs.save_user_prefs(p))
            replace.assert_not_called()
        new = not p["photo_viewer"]["auto_fit"]
        self.assertTrue(viewer.write_auto_fit(new))
        self.assertTrue(prefs.save_user_prefs(p))
        self.assertEqual(p["photo_viewer"]["auto_fit"], new)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf8"))["photo_viewer"]["auto_fit"], new)

    def test_stale_snapshots_do_not_revert_viewer(self):
        p = prefs.default_prefs()
        self.assertTrue(prefs.save_user_prefs(p))
        new = not p["photo_viewer"]["auto_fit"]
        self.assertTrue(viewer.write_auto_fit(new))
        for _ in range(2):
            done = threading.Event()
            prefs.prefs_writer.submit(p, lambda *args: done.set())
            self.assertTrue(done.wait(2))
            self.assertEqual(json.loads(self.path.read_text(encoding="utf8"))["photo_viewer"]["auto_fit"], new)

    def test_busy_lock_never_overwrites(self):
        self.path.write_text("existing", encoding="utf8")
        with viewer.prefs_file_lock(str(self.path)) as lock:
            self.assertTrue(lock.held)
            self.assertFalse(prefs.save_user_prefs({}))
            self.assertEqual(self.path.read_text(), "existing")

    def test_ui_receives_latest_save_on_main_thread(self):
        from PyQt5.QtCore import QObject, pyqtSignal, Qt, QTimer
        from ui_main import MainWindow

        class Host(QObject):
            _prefs_saved = pyqtSignal(object, object)
            _on_prefs_saved = MainWindow._on_prefs_saved
            _queue_user_prefs = MainWindow._queue_user_prefs
            _collect_user_prefs = staticmethod(prefs.default_prefs)

            def _sync_auto_fit_after_save(self, snapshot):
                self.saved_thread = threading.get_ident()

        host = Host()
        host.saved_thread = None
        host._prefs_timer = QTimer(host)
        host._prefs_saved.connect(host._on_prefs_saved, Qt.QueuedConnection)
        with viewer.prefs_file_lock(str(self.path)):
            host._queue_user_prefs()
            time.sleep(.05)
            self.assertFalse(self.path.exists())
        deadline = time.monotonic() + 2
        while not host.saved_thread and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertEqual(host.saved_thread, threading.get_ident())

    def test_watchdog_samples_once_per_threshold(self):
        with patch("utils.ui_watchdog.log") as log:
            watch = UiWatchdog(self.app)
            try:
                watch.last -= 1.3
                time.sleep(.25)
                watch.last -= 2
                time.sleep(.25)
                watch.beat()
                messages = [x.args[0] for x in log.warning.call_args_list]
                self.assertEqual(sum("stalled" in m for m in messages), 2)
                self.assertEqual(watch.samples["300ms+"], 1)
            finally:
                watch.close()
                watch.thread.join(1)
            self.assertFalse(watch.thread.is_alive())

    def test_focus_helper_exit_recovery(self):
        helper = FocusProcess()
        self.addCleanup(helper.close)
        helper.start()
        self.assertEqual(helper.probe(-1), {})
        helper.proc.kill()
        helper.proc.wait(timeout=2)
        self.assertIsNone(helper.probe(-1))
        self.assertIsNone(helper.probe(-1))
        self.assertIsNone(helper.proc)
        helper.resume = 0
        self.assertEqual(helper.probe(-1), {})
        self.assertEqual(helper.failures, 0)

    def test_focus_timeout_discards_process(self):
        helper = FocusProcess()
        helper.proc, helper.conn = Mock(), Mock()
        helper.conn.poll.return_value = False
        self.assertIsNone(helper.probe(1))
        self.assertIsNone(helper.proc)
        self.assertGreater(helper.resume, time.monotonic())

    def test_invalidated_focus_cannot_be_reused(self):
        from utils.quick_input_hook import _FocusWorker
        started, release = threading.Event(), threading.Event()
        helper = Mock()

        def slow(hwnd):
            started.set()
            release.wait(2)
            return {"editable": True, "hwnd": hwnd}

        helper.probe.side_effect = slow
        worker = _FocusWorker(helper)
        try:
            worker.query(5, 0)
            self.assertTrue(started.wait(1))
            worker.invalidate()
            release.set()
            self.assertTrue(worker.busy.acquire(timeout=1))
            worker.busy.release()
            self.assertIsNone(worker._cache)
        finally:
            release.set()
            worker.stop()
            worker.thread.join(2)
        helper.close.assert_called_once()
