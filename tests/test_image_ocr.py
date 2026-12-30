"""图片处理的离线 OCR，不调用网络或实际模型。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from utils.windows_ocr import _parse_lines


class ImageOcrTests(unittest.TestCase):
    def test_chinese_spacing_and_english_line(self):
        records = [
            ("main", [["文", 0, 0, 20, 20], ["字", 21, 0, 20, 20], ["123", 50, 0, 40, 20]]),
            ("main", [["Free", 0, 30, 50, 20], ["1234S", 60, 30, 80, 20]]),
            ("en", [["123", 50, 0, 40, 20]]),
            ("en", [["Free", 0, 31, 50, 20], ["12345", 60, 31, 80, 20]]),
        ]
        raw = "\n".join(json.dumps({"lang": lang, "words": words}) for lang, words in records)
        self.assertEqual(_parse_lines(raw), "文字 123\nFree 12345")
        self.assertEqual(_parse_lines(""), "")

    def test_worker_cleanup_and_engine_choice(self):
        from pages.page_image_proc import _ImgProcOcrWorker
        with tempfile.TemporaryDirectory() as directory, patch(
            "utils.windows_ocr.recognize", return_value="快速识别"
        ) as quick:
            image = Path(directory) / "中文 文件.png"
            image.touch()
            worker = _ImgProcOcrWorker(str(image))
            results = []
            worker.finished_ok.connect(lambda text, engine: results.append((text, engine)))
            worker.run()
            self.assertEqual(results, [("快速识别", "windows")])
            self.assertFalse(image.exists())
            quick.assert_called_once()

    def test_screenshot_uses_windows_and_cleans_up(self):
        from pages.page_screenshot import _OcrWorker
        with tempfile.TemporaryDirectory() as tmp, patch("utils.windows_ocr.recognize", return_value="截图") as recognize:
            image = Path(tmp) / "shot.png"
            image.touch()
            worker = _OcrWorker(str(image))
            results = []
            worker.finished_ok.connect(lambda text, engine: results.append((text, engine)))
            worker.run()
            self.assertEqual(results, [("截图", "windows")])
            self.assertFalse(image.exists())
            recognize.assert_called_once()

    def test_blank_image_is_not_copyable_text(self):
        from pages.page_image_proc import _ImgProcOcrWorker
        with patch("utils.windows_ocr.recognize", return_value=""):
            worker = _ImgProcOcrWorker("unused", cleanup=False)
            messages = []
            worker.finished_err.connect(messages.append)
            worker.run()
            self.assertIn("未识别到文字", messages[0])

class OnlineOcrTests(unittest.TestCase):
    def test_upload_and_results(self):
        from utils import online_ocr
        from PIL import Image
        response = Mock(status_code=200)
        response.json.return_value = {
            "OCRExitCode": 1, "ParsedResults": [{"ParsedText": "中文\r\nHello"}],
        }
        with tempfile.TemporaryDirectory() as d, patch("requests.post", return_value=response) as post:
            path = Path(d) / "私有文件名.png"
            Image.new("RGBA", (40, 30)).save(path)
            self.assertEqual(online_ocr.recognize(path, "test"), "中文\nHello")
            self.assertEqual(post.call_args.kwargs["files"]["file"][0], "image.png")
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertEqual(post.call_args.kwargs["data"]["OCREngine"], "2")
            self.assertEqual(online_ocr.recognize(path, "test", lambda: True), "")
            with self.assertRaises(RuntimeError):
                online_ocr.recognize(path, "")
            post.assert_called_once()

    def test_upload_size_and_original(self):
        from PIL import Image
        from utils.online_ocr import _upload_image
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "noise.png"
            Image.effect_noise((1200, 1200), 70).save(path)
            size = path.stat().st_size
            self.assertGreater(size, 1000000)
            name, raw, mime = _upload_image(path)
            self.assertEqual(mime, "image/jpeg")
            self.assertLess(len(raw), 1000000)
            self.assertEqual(path.stat().st_size, size)

    def test_api_errors_never_echo_secret(self):
        from utils.online_ocr import _read_result
        for code in (200, 403, 429, 502):
            response = Mock(status_code=code)
            response.json.return_value = {"IsErroredOnProcessing": True, "ErrorMessage": "key SECRET"}
            with self.assertRaises(RuntimeError) as error:
                _read_result(response)
            self.assertNotIn("SECRET", str(error.exception))


class ImageActionBarTests(unittest.TestCase):
    def test_separate_buttons_above_preview(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication
        from pages.page_image_proc import PageImageProc
        from PIL import Image
        self.__class__.app = QApplication.instance() or QApplication([])
        with patch.object(PageImageProc, "_on_ocr_clicked") as start:
            page = PageImageProc()
            self.addCleanup(page.deleteLater)
            self.addCleanup(page.close)
            page.setAttribute(Qt.WA_DontShowOnScreen)
            # 最小窗口宽度扣除紧凑侧栏和主内容左右边距。
            page.resize(920 - 178 - 18 - 16, 560)
            page.show()
            self.app.processEvents()
            bar = page.btn_ocr.parentWidget()
            self.assertLess(bar.geometry().bottom(), page.out_scroll.parentWidget().y())
            buttons = (page.btn_ocr, page.btn_local_ocr, page.btn_transfer)
            for button in buttons:
                self.assertIs(button.parentWidget(), bar)
                self.assertFalse(button.isEnabled())
            with tempfile.TemporaryDirectory() as folder:
                image = Path(folder) / "test.png"
                Image.new("RGB", (20, 20)).save(image)
                page._load_image(str(image))
                self.assertTrue(all(b.isEnabled() for b in buttons))
                page.btn_local_ocr.click()
                start.assert_called_once_with(online=False)
                page.btn_ocr.click()
                self.assertEqual(start.call_count, 2)
                self.assertNotIn("online", start.call_args.kwargs)

                from pages.page_image_proc import OutputImageCard
                page._empty_output.hide()
                page.out_scroll.show()
                cards = [OutputImageCard(str(image)) for _ in range(5)]
                for card in cards:
                    page._out_lay.addWidget(card)
                for _ in range(4):
                    self.app.processEvents()
                self.assertEqual({(c.width(), c.height()) for c in cards}, {(133, 132)})
                self.assertEqual(len({c.y() for c in cards}), 1)
                self.assertLess(cards[-1].geometry().right(), page.out_scroll.viewport().width())
