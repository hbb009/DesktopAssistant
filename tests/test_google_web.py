import os
import tempfile
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFrame, QPlainTextEdit
from PyQt5.QtTest import QTest
from utils import google_web as web, translation_services as services
from pages.page_text_editor import PageTextEditor
from pages.page_google_translate import PageGoogleTranslate
from pages.page_prompt_editor import _PromptSheet


class WebTests(unittest.TestCase):
    def test_query_and_stable_result(self):
        page = web._Browser(lambda: False)
        source = "你好 & #+?"
        def result(text):
            return {"result": {"value": {"source": source, "output": text}}}
        page._call = Mock(side_effect=[{}, result("He"), result("Hello"), result("Hello")])
        with patch.object(web.time, "sleep"):
            self.assertEqual(page.translate(source, "zh-en"), "Hello")
        url = urlsplit(page._call.call_args_list[0].kwargs["url"])
        self.assertEqual(url.hostname, "translate.google.com")
        self.assertEqual(parse_qs(url.query)["text"], [source])
        self.assertEqual(parse_qs(url.query)["tl"], ["en"])

    def test_paragraphs_and_repeated_lines(self):
        with patch.object(web, "_Browser") as ctor:
            instance = ctor.return_value
            instance.translate.return_value = "早上好\n晚安"
            self.assertEqual(web.translate_batch(["  Good morning \r\n\nGood night", "Good night"], "en-zh"),
                             ["  早上好 \r\n\n晚安", "晚安"])
            instance.translate.assert_called_once_with("Good morning\nGood night", "en-zh")
            instance.close.assert_called_once()

    def test_no_crossed_segments(self):
        with patch.object(web, "_Browser") as ctor:
            ctor.return_value.translate.side_effect = ["合并", "甲", "乙"]
            self.assertEqual(web.translate_batch(["A", "B"], "en-zh"), ["甲", "乙"])

    def test_cancel_before_open(self):
        with patch.object(web, "_browsers", return_value=["example.exe"]), patch.object(web.subprocess, "Popen") as start:
            with self.assertRaises(InterruptedError):
                web.translate_batch(["Good morning"], "en-zh", lambda: True)
            start.assert_not_called()

    def test_limit(self):
        text = "a" * 4499 + "中文🌲" * 3000
        chunks = list(web._chunks(text))
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(c.encode("utf-16-le")) <= 2 * web._LIMIT for c in chunks))

    def test_cleanup_timeout(self):
        with patch.object(web, "_Browser") as ctor:
            ctor.return_value.translate.side_effect = TimeoutError()
            with self.assertRaisesRegex(RuntimeError, "超时"):
                web.translate_batch(["Good morning"], "en-zh")
            ctor.return_value.close.assert_called_once()


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.draft = Path(folder.name) / "draft.txt"
        path = patch("pages.page_google_translate.records_file", return_value=str(self.draft))
        path.start()
        self.addCleanup(path.stop)

    def test_service_preference(self):
        page = self.editor()
        self.assertEqual(page.service.currentData(), "google-web")
        page.service.setCurrentIndex(page.service.findData("mymemory"))
        self.assertEqual(self.editor().service.currentData(), "mymemory")
        page._service_path.write_text("unknown")
        self.assertEqual(self.editor().service.currentData(), "google-web")

    def test_direct_selection(self):
        page = self.editor()
        page.service.setCurrentIndex(page.service.findData("google-direct"))
        page.editor.setPlainText("A Hello B")
        cursor = page.editor.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(7, cursor.KeepAnchor)
        page.editor.setTextCursor(cursor)
        reply = Mock(status_code=200)
        reply.json.return_value = [[["你"], ["好"]]]
        with patch("requests.Session.get", return_value=reply) as get:
            page.btn_tr_zh.click()
            self.assertFalse(page.service.isEnabled())
            self.wait(lambda: page._worker is None)
            self.assertEqual(get.call_args.kwargs["params"]["q"], "Hello")
        self.assertTrue(page.service.isEnabled())
        self.assertEqual(page.editor.toPlainText(), "A 你好 B")
        page.undo.click()
        self.assertEqual(page.editor.toPlainText(), "A Hello B")

    def test_mymemory_chunks(self):
        reply = Mock(status_code=200)
        reply.json.return_value = {"responseStatus": 200, "responseData": {"translatedText": "A &amp; B"}}
        with patch("requests.Session.get", return_value=reply) as get:
            result = services.translate_batch(["  " + "你"*200 + "\n\n好"], "zh-en", lambda: False, "mymemory")
            self.assertEqual(len(get.call_args_list), 3)
            for call in get.call_args_list:
                self.assertEqual(call.kwargs["params"]["langpair"], "zh-CN|en")
                self.assertLessEqual(len(call.kwargs["params"]["q"].encode()), 500)
            self.assertEqual(result, ["  A & BA & B\n\nA & B"])

    def test_quota_no_fallback(self):
        page = self.editor()
        page.service.setCurrentIndex(page.service.findData("mymemory"))
        page.editor.setPlainText("Hello")
        with patch("requests.Session.get", return_value=Mock(status_code=429)), patch.object(web, "translate_batch") as google:
            page.btn_tr_zh.click()
            self.wait(lambda: page._worker is None)
            google.assert_not_called()
        self.assertEqual(page.editor.toPlainText(), "Hello")
        self.assertTrue(page.open_web.isHidden())
        self.assertIn("额度", page.status.text())

    def test_retired_local_provider_never_uploads(self):
        from utils.translate_opus import make_translate_worker
        page = self.editor()
        self.assertEqual(page.service.findData("local"), -1)
        with patch.object(web, "translate_batch") as google:
            with self.assertRaises(ValueError):
                make_translate_worker()(["Private"], "en-zh", service="local")
            google.assert_not_called()

    def test_wrap_and_frame(self):
        page = self.editor()
        text = "abc " * 120 + "\n第二行"
        page.editor.setPlainText(text)
        self.assertEqual(page.editor.frameShape(), QFrame.NoFrame)
        page.wrap.click()
        self.assertEqual(page.editor.lineWrapMode(), QPlainTextEdit.NoWrap)
        self.assertEqual(page.editor.horizontalScrollBarPolicy(), Qt.ScrollBarAsNeeded)
        page.wrap.click()
        self.assertEqual(page.editor.lineWrapMode(), QPlainTextEdit.WidgetWidth)
        self.assertEqual(page.editor.toPlainText(), text)
        self.assertFalse(page.undo.isEnabled())

    def test_five_steps(self):
        page = self.editor()
        editor = page.editor
        for letter in "abcdefg":
            editor.insertPlainText(letter)
        for _ in range(3):
            page.undo.click()
        for _ in range(4):
            QTest.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(editor.toPlainText(), "ab")
        self.assertFalse(page.undo.isEnabled())
        QTest.keyClick(editor, Qt.Key_Y, Qt.ControlModifier)
        self.assertEqual(editor.toPlainText(), "abc")
        for _ in range(6):
            page.redo.click()
        self.assertEqual(editor.toPlainText(), "abcdefg")
        self.assertFalse(page.redo.isEnabled())
        page.undo.click()
        QTest.keyClicks(editor, "new")
        self.assertFalse(page.redo.isEnabled())
        page.undo.click()
        self.assertEqual(editor.toPlainText(), "abcdef")

    def test_draft_shutdown_and_clear(self):
        page = self.editor()
        text = "  Hello 🌲\n中文\n"
        page.editor.setPlainText(text)
        page.shutdown()
        reopened = self.editor()
        self.assertEqual(reopened.editor.toPlainText(), text)
        reopened.clear.click()
        reopened.shutdown()
        self.assertEqual(self.editor().editor.toPlainText(), "")

    def test_translated_draft_autosaves(self):
        page = self.editor()
        page.editor.setPlainText("Hello")
        with patch.object(web, "translate_batch", return_value=["你好"]):
            page.btn_tr_zh.click()
            self.wait(lambda: page._worker is None)
        self.wait(lambda: self.draft.exists() and self.draft.read_text(encoding="utf-8") == "你好")
        with patch.object(web, "translate_batch") as run:
            self.assertEqual(self.editor().editor.toPlainText(), "你好")
            run.assert_not_called()

    def test_invalid_draft_is_preserved(self):
        self.draft.write_bytes(b"\xff")
        page = self.editor()
        page.editor.setPlainText("test")
        page.shutdown()
        self.assertEqual(self.draft.read_bytes(), b"\xff")

    def wait(self, done):
        for _ in range(150):
            QTest.qWait(10)
            if done():
                return
        self.fail("翻译线程没有完成")

    def editor(self):
        page = PageGoogleTranslate()
        self.addCleanup(page.close)
        self.addCleanup(page.shutdown)
        return page

    def test_selection(self):
        page = self.editor()
        page.editor.setPlainText("A Good morning B")
        cursor = page.editor.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(14, cursor.KeepAnchor)
        page.editor.setTextCursor(cursor)
        with patch.object(web, "translate_batch", return_value=["早上好"]) as run:
            page.btn_tr_zh.click()
            self.wait(lambda: page._worker is None)
            self.assertEqual(run.call_args.args[:2], (["Good morning"], "en-zh"))
        self.assertEqual(page.editor.toPlainText(), "A 早上好 B")

        self.assertEqual(page.editor.textCursor().selectedText(), "早上好")
        page.undo.click()
        self.assertEqual(page.editor.toPlainText(), "A Good morning B")
        page.redo.click()
        self.assertEqual(page.editor.toPlainText(), "A 早上好 B")

    def test_multiline_selection_with_emoji(self):
        page = self.editor()
        page.editor.setPlainText("🌲先 你好\n世界 后")
        cursor = page.editor.textCursor()
        cursor.setPosition(4)
        cursor.setPosition(9, cursor.KeepAnchor)
        page.editor.setTextCursor(cursor)
        with patch.object(web, "translate_batch", return_value=["Hello\nworld"]) as run:
            page.btn_tr_en.click()
            self.wait(lambda: page._worker is None)
            self.assertEqual(run.call_args.args[:2], (["你好\n世界"], "zh-en"))
        self.assertEqual(page.editor.toPlainText(), "🌲先 Hello\nworld 后")
        got = []
        page.append_requested.connect(got.append)
        page.send.click()
        self.assertEqual(got, ["Hello\nworld"])

    def test_full_and_clear(self):
        page = self.editor()
        page.editor.setPlainText("Good morning")
        with patch.object(web, "translate_batch", return_value=["早上好"]):
            page.btn_tr_zh.click()
            self.wait(lambda: page._worker is None)
        self.assertEqual(page.editor.toPlainText(), "早上好")
        page.clear.click()
        self.assertFalse(page.btn_tr_en.isEnabled())
        page.undo.click()
        self.assertEqual(page.editor.toPlainText(), "早上好")

    def test_cancel(self):
        page = self.editor()
        page.editor.setPlainText("Hello")
        with patch.object(web, "translate_batch", return_value=["你好"]):
            page.btn_tr_zh.click()
            page.cancel.click()
            QTest.qWait(60)
        self.assertEqual(page.editor.toPlainText(), "Hello")
        self.assertTrue(page.btn_tr_zh.isEnabled())

    def test_sidebar(self):
        import ui_main
        from utils.user_prefs import DEFAULT_SIDE_ORDER, fill_missing_side_keys
        self.assertEqual(DEFAULT_SIDE_ORDER[DEFAULT_SIDE_ORDER.index("@hdr:tool")+1], "google_translate")
        saved = ["prompt", "text_edit", "boot"]
        for order in (DEFAULT_SIDE_ORDER, fill_missing_side_keys(saved, DEFAULT_SIDE_ORDER)):
            self.assertEqual(order[order.index("text_edit")+1], "custom_keys")
            self.assertEqual(order[order.index("google_translate")+1], "yun")
        self.assertEqual(ui_main._PAGE_LOADERS["google_translate"][1], "PageGoogleTranslate")
        self.assertIn("google_translate", ui_main._NAV_BTN_ATTR)

    def test_changed_and_failed_preserve_source(self):
        page = self.editor()
        page.editor.setPlainText("Hello")
        with patch.object(web, "translate_batch", return_value=["你好"]):
            page.btn_tr_zh.click()
            page.editor.setPlainText("Hello!")
            self.wait(lambda: page._worker is None)
        with patch.object(web, "translate_batch", side_effect=RuntimeError("断网")):
            page.btn_tr_zh.click()
            self.wait(lambda: page._worker is None)
        self.assertEqual(page.editor.toPlainText(), "Hello!")
        self.assertTrue(page.btn_tr_en.isEnabled())

    def test_editor_online_requires_confirmation(self):
        from PyQt5.QtWidgets import QMessageBox
        page = PageTextEditor()
        self.addCleanup(page.close)
        page.editor.setPlainText("你好")
        with patch.object(QMessageBox, "question", side_effect=[QMessageBox.No, QMessageBox.Yes]), patch.object(web, "translate_batch", return_value=["hello"]) as run:
            page.btn_tr_en.click()
            run.assert_not_called()
            self.assertEqual(page.editor.toPlainText(), "你好")
            page.btn_tr_en.click()
            self.wait(lambda: not page._tr_busy)
            run.assert_called_once()
        self.assertEqual(page.editor.toPlainText(), "hello")

    def test_prompt_failure_does_not_resubmit(self):
        page = _PromptSheet()
        self.addCleanup(page.close)
        self.assertIn("Google", page.translate_label.text())
        with patch.object(page, "_compose_parts", return_value=[("scene", "红色汽车")]), \
             patch("pages.page_prompt_editor.message_box_warn"), \
             patch.object(web, "translate_batch", side_effect=RuntimeError("断网")) as run:
            page._refresh_full_prompt()
            page.btn_tr_en.click()
            self.wait(lambda: page._tr_status.startswith("error:"))
            page._refresh_full_prompt()
            self.assertEqual(run.call_count, 1)
            self.assertIn("红色汽车", page._full_prompt.toPlainText())
            self.assertTrue(page.btn_tr_en.isEnabled())

    def test_prompt_translation(self):
        page = _PromptSheet()
        self.addCleanup(page.close)
        self.assertIn("Google", page.translate_label.text())
        self.assertEqual(page._host_translate_model(), "google-web")
        with patch.object(page, "_compose_parts", return_value=[("scene", "Red car")]), \
             patch.object(web, "translate_batch", return_value=["红色汽车"]) as run:
            page._refresh_full_prompt()
            page.btn_tr_zh.click()
            self.wait(lambda: page._tr_status == "ready")
            self.assertEqual(run.call_count, 1)
            self.assertIn("红色汽车", page._full_prompt.toPlainText())
            with patch("pages.page_prompt_editor.QApplication.clipboard") as clipboard:
                page.btn_copy_prompt.click()
                clipboard.return_value.setText.assert_called_once_with("红色汽车")
            page.btn_tr_en.click()
            self.assertEqual(page._full_prompt.toPlainText(), "Red car")
            self.assertEqual(run.call_count, 1)

