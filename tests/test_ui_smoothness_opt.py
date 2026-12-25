"""Unit tests for UI smoothness & flow optimizations."""
import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PyQt5.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


class TestAppPathsCaching(unittest.TestCase):
    def setUp(self):
        from utils import app_paths
        self.app_paths = app_paths
        self._orig_cache = dict(app_paths._LAYOUT_ENSURED_ROOTS)
        app_paths.reset_data_layout_cache()

    def tearDown(self):
        self.app_paths._LAYOUT_ENSURED_ROOTS.clear()
        self.app_paths._LAYOUT_ENSURED_ROOTS.update(self._orig_cache)

    def test_ensure_data_layout_runs_once_per_root(self):
        import utils.downloaded_records  # pre-import so logger doesn't open app.log in d1
        self.app_paths.reset_data_layout_cache()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d1, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d2:
            with patch.object(self.app_paths, "app_root", return_value=d1),                  patch.object(self.app_paths, "_remove_empty_records_dir") as rm_rec,                  patch.object(self.app_paths, "cleanup_temp_once") as clean_tmp,                  patch("utils.downloaded_records.migrate_legacy_download_records") as mig:
                log1 = self.app_paths.ensure_data_layout()
                self.assertEqual(rm_rec.call_count, 1)
                self.assertEqual(mig.call_count, 1)
                # Subsequent calls hit cache without re-running checks or makedirs
                with patch("os.makedirs") as mk:
                    self.assertEqual(self.app_paths.ensure_data_layout(), log1)
                    self.assertEqual(self.app_paths.log_dir(), log1)
                    u1 = self.app_paths.userdata_dir()
                    m1 = self.app_paths.model_dir()
                    v1 = self.app_paths.voice_edit_dir()
                    self.assertEqual(mk.call_count, 0)
                self.assertTrue(u1.endswith("userdata"))
                self.assertTrue(m1.endswith("model"))
                self.assertTrue(v1.endswith("VoiceEdit"))
                self.assertEqual(rm_rec.call_count, 1)

                # force=True re-runs
                self.app_paths.ensure_data_layout(force=True)
                self.assertEqual(rm_rec.call_count, 2)

            # Different root runs fresh
            with patch.object(self.app_paths, "app_root", return_value=d2),                  patch.object(self.app_paths, "_remove_empty_records_dir") as rm_rec2,                  patch("utils.downloaded_records.migrate_legacy_download_records"):
                log2 = self.app_paths.ensure_data_layout()
                self.assertNotEqual(log1, log2)
                self.assertEqual(rm_rec2.call_count, 1)


class TestAsyncLogger(unittest.TestCase):
    def test_queue_handler_async_write_flush_and_suspend(self):
        from utils import logger as mod
        from logging.handlers import QueueHandler

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            mod.suspend_file_logging()
            try:
                with patch.object(mod, "_records_dir", return_value=tmp):
                    mod.resume_file_logging()
                    root = logging.getLogger("deskassist")
                    self.assertTrue(any(isinstance(h, QueueHandler) for h in root.handlers))
                    self.assertIsNotNone(mod._LOG_LISTENER)

                    lg = mod.get_logger("test_async_opt")
                    marker = f"async-log-marker-{time.time_ns()}"
                    lg.info(marker)
                    mod.flush_logging(timeout=2.0)

                    log_file = os.path.join(tmp, "app.log")
                    self.assertTrue(os.path.isfile(log_file))
                    content = Path(log_file).read_text(encoding="utf-8")
                    self.assertIn(marker, content)

                    # Suspending must stop listener & release file handle on Windows
                    mod.suspend_file_logging()
                    self.assertIsNone(mod._LOG_LISTENER)
                    os.remove(log_file)
                    self.assertFalse(os.path.exists(log_file))
            finally:
                mod.resume_file_logging()


class TestQuickInputLearnAsync(unittest.TestCase):
    def setUp(self):
        from utils.quick_input import InputEngine
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.tmp.name, "memory.db")
        res = Path(__file__).resolve().parent.parent / "assets" / "quick_input"
        self.engine = InputEngine(res, self.db_path)

    def tearDown(self):
        self.engine.close()
        self.tmp.cleanup()

    def test_learn_async_persists_invalidates_cache_and_thread_safe(self):
        before = self.engine.candidates("ni", "混输", True)
        self.assertGreaterEqual(len(before), 2)
        target = before[1]

        pending = self.engine.learn_async("ni", target, "混输", True)
        # Concurrent reads while background writer runs must never raise
        errors = []
        def reader():
            try:
                for _ in range(25):
                    self.engine.candidates("ni", "混输", True)
            except Exception as exc:
                errors.append(exc)
        t = threading.Thread(target=reader)
        t.start()
        for _ in range(5):
            self.engine.learn_async("wo", "我", "混输", True)
        self.assertTrue(self.engine.flush_learning(timeout=3.0))
        t.join(timeout=3.0)
        self.assertEqual(errors, [])
        self.assertTrue(pending.done.is_set())
        self.assertIsNone(pending.error)
        self.assertIsNotNone(pending.result)

        # Candidate cache must reflect the background write
        after = self.engine.candidates("ni", "混输", True)
        self.assertEqual(after[0], target)


class TestPreDownloadAsync(unittest.TestCase):
    def test_enqueue_async_updates_memory_and_flushes_to_disk(self):
        from utils import pre_download
        with tempfile.TemporaryDirectory() as tmp:
            store_file = os.path.join(tmp, "pre_download.txt")
            with patch.object(pre_download, "_store_path", return_value=store_file):
                store = pre_download.PreDownloadStore()
                ok1 = store.enqueue_async("douyin", "https://v.douyin.com/abc1/")
                ok2 = store.enqueue_async("douyin", "https://v.douyin.com/abc2/")
                dup = store.enqueue_async("douyin", "https://v.douyin.com/abc1/")
                self.assertTrue(ok1)
                self.assertTrue(ok2)
                self.assertFalse(dup)
                self.assertEqual(store.total_count(), 2)
                self.assertTrue(store.flush(timeout=3.0))

                reloaded = pre_download.PreDownloadStore()
                self.assertEqual(
                    reloaded.list_platform("douyin"),
                    ["https://v.douyin.com/abc1/", "https://v.douyin.com/abc2/"],
                )


class TestSettingsAndPromptOverhead(unittest.TestCase):
    def test_settings_section_timer_visibility_and_deferred_guide(self):
        from pages import settings_section as ss
        with patch.object(ss, "_list_guide_image_paths", return_value=[]) as scan:
            sec = ss.SettingsSection()
            # Cold-start __init__ must NOT scan guide images synchronously
            self.assertEqual(scan.call_count, 0)
            # Timer must be relaxed and NOT running while hidden
            self.assertGreaterEqual(sec._pv_fit_timer.interval(), 1500)
            self.assertFalse(sec._pv_fit_timer.isActive())

            sec.show()
            _APP.processEvents()
            self.assertTrue(sec._pv_fit_timer.isActive())
            self.assertGreaterEqual(scan.call_count, 1)

            sec.hide()
            _APP.processEvents()
            self.assertFalse(sec._pv_fit_timer.isActive())
            sec.deleteLater()

    def test_prompt_editor_paste_btn_diffing(self):
        from pages.page_prompt_editor import _PromptSheet
        dummy = _PromptSheet.__new__(_PromptSheet)
        btn = MagicMock()
        btn.objectName.return_value = "p"
        dummy._preset_paste_btns = [btn]
        dummy._frozen_keys = set()
        dummy._locked_keys = set()
        dummy._paste_btns_state = None
        dummy._clipboard_has_text = MagicMock(return_value=True)
        dummy._style_preset_paste_btn = MagicMock()

        dummy._refresh_preset_paste_btns()
        self.assertEqual(dummy._style_preset_paste_btn.call_count, 1)
        # Same state: must skip restyling
        dummy._refresh_preset_paste_btns()
        self.assertEqual(dummy._style_preset_paste_btn.call_count, 1)
        # Clipboard changes: must restyle
        dummy._clipboard_has_text.return_value = False
        dummy._refresh_preset_paste_btns()
        self.assertEqual(dummy._style_preset_paste_btn.call_count, 2)


class TestYunAndPasteSmoothness(unittest.TestCase):
    def test_yun_shutdown_bounded_timeout(self):
        from utils import yun_host
        fake_thread = MagicMock()
        fake_station = MagicMock()
        with patch.dict(yun_host._state, {"owned": True, "station": fake_station, "thread": fake_thread}, clear=False):
            yun_host.shutdown(timeout=5.0)
        fake_station.stop.set.assert_called_once()
        fake_thread.join.assert_called_once()
        timeout_used = fake_thread.join.call_args.kwargs.get("timeout")
        self.assertLessEqual(timeout_used, 1.0)

    def test_paste_record_cache_skips_redundant_reads(self):
        from pages import page_paste
        with tempfile.TemporaryDirectory() as tmp:
            rec_file = os.path.join(tmp, "paste_helper.txt")
            with patch.object(page_paste, "RECORD_FILE", rec_file),                  patch.object(page_paste, "_ensure_dir"):
                page_paste._save_records([{"id": "1", "theme": "t", "title": "t", "content": "c", "order": 0}])
                with patch("builtins.open", side_effect=AssertionError("should hit cache")):
                    recs = page_paste._load_records()
                self.assertEqual(len(recs), 1)
                self.assertEqual(recs[0]["content"], "c")


if __name__ == "__main__":
    unittest.main()
