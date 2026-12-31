import importlib.util
import sys
import unittest
from pathlib import Path


def load_reader():
    root = Path(__file__).resolve().parents[1] / "MarkdownViewer"
    sys.path.insert(0, str(root))
    path = root / "reader.pyw"
    spec = importlib.util.spec_from_file_location("md_reader_edit", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ReaderEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_reader()

    def test_round_trip_keeps_newline_and_bom(self):
        data, enc = self.r.encode_for_save("甲\n乙", "Windows (CRLF)", "UTF-8 BOM")
        self.assertEqual(enc, "UTF-8 BOM")
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", data)
        text, found = self.r.decode_bytes(data)
        self.assertEqual(self.r.normalize_newlines(text), "甲\n乙")
        self.assertEqual(self.r.detect_newline(data), "Windows (CRLF)")
        self.assertEqual(found, "UTF-8 BOM")

    def test_gbk_fallback(self):
        data, enc = self.r.encode_for_save("你好🙂", "Unix (LF)", "GBK")
        self.assertEqual(enc, "UTF-8")
        self.assertEqual(data.decode("utf-8"), "你好🙂")

    def test_source_cursor_skips_markdown_mark(self):
        src = "# 标题\n\n正文在这里"
        self.assertEqual(self.r.source_cursor(src, "标题"), src.index("标题") + len("标题"))
        self.assertEqual(self.r.index_at(src, self.r.source_cursor(src, "标题")), "1.4")

    def test_edit_keys(self):
        self.assertTrue(self.r.is_text_edit("a", 0))
        self.assertTrue(self.r.is_text_edit("BackSpace", 0))
        self.assertTrue(self.r.is_text_edit("v", 0x4))
        self.assertFalse(self.r.is_text_edit("s", 0x4))
        self.assertFalse(self.r.is_text_edit("Left", 0))
        self.assertFalse(self.r.is_text_edit("space", 0x8))


if __name__ == "__main__":
    unittest.main()
