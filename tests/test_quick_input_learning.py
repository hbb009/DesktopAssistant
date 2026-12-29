"""Run from project root: python -m unittest discover -s tests -p test_quick_input_learning.py"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QMimeData, QPoint, Qt, QTimer, QUrl
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPushButton
from pages.page_quick_input import (
    CodeCards, PageQuickInput, TxtFileDrop, WordListDrop, add_box_action, first_txt_path,
)
from styles.style_all import tk
from utils.quick_input import (
    InputEngine, describe_word_import, is_word_list_text, read_word_list, word_import_notice,
    word_list_entries,
)


class WordListTextTests(unittest.TestCase):
    def test_single_word_is_not_a_list(self):
        self.assertFalse(is_word_list_text(""))
        self.assertFalse(is_word_list_text("词元"))
        self.assertFalse(is_word_list_text("词元 ciyuan cy"))

    def test_lines_and_separators_are_a_list(self):
        self.assertTrue(is_word_list_text("词元\n词元经济\n夯\n"))
        self.assertTrue(is_word_list_text("词元、词元经济"))

    def test_import_notice_is_the_result_not_the_single_word_error(self):
        short, full, kind = word_import_notice(
            "2026互联网新词.txt", {"added": 40, "existed": 0, "failed": []})
        self.assertEqual((short, kind), ("已加入 40 个词", "ok"))
        self.assertIn("加入 40 个词", full)
        self.assertNotIn("请输入一个词", short + full)
        again, text, tone = word_import_notice(
            "2026互联网新词.txt", {"added": 0, "existed": 40, "failed": []})
        self.assertEqual(tone, "ok")
        self.assertIn("都已在词库里", again)
        self.assertNotIn("请输入一个词", again + text)

    def test_empty_add_keeps_the_file_result(self):
        self.assertEqual(add_box_action("", "已加入 40 个词。"), ("keep", ""))
        self.assertEqual(add_box_action("   ", ""), ("empty", ""))
        self.assertEqual(add_box_action("词元", ""), ("one", "词元"))
        self.assertEqual(add_box_action("词元、夯", "")[0], "list")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "词.txt"
        path.write_text("词元\n", encoding="utf-8")
        self.assertEqual(add_box_action(str(path), ""), ("file", str(path)))


class LearningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "personal.sqlite3"
        self.open_page()

    def open_page(self):
        root = Path(__file__).resolve().parents[1]
        self.engine = InputEngine(root / "assets/quick_input", self.database)
        self.page = PageQuickInput(self.engine)
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self.page.close)
        self.addCleanup(self.engine.db.close)

    def select(self, code, word):
        QTest.keyClicks(self.page.editor, code)
        self.assertIn(word, self.page.words)
        while word not in self.page.words[self.page.offset:self.page.offset+self.page.visible_count]:
            self.page.turn(1)
        self.page.choices[self.page.words.index(word)-self.page.offset].click()

    def test_english_word_entries_with_composition_enabled(self):
        from unittest.mock import patch
        page = self.page
        page.system_switch.blockSignals(True)
        page.system_switch.setChecked(True)
        page.system_switch.blockSignals(False)

        def enter(dialog):
            term = next(w for w in dialog.findChildren(QLineEdit)
                        if w.placeholderText() == "输入新词或查找已有词条")
            buttons = {w.text(): w for w in dialog.findChildren(QPushButton)}
            buttons["中文"].click()
            QTest.keyClicks(term, "PixelForge")
            self.assertEqual(term.text(), "PixelForge")
            buttons["保存并关闭"].click()
            return dialog.result()

        with patch("pages.page_quick_input.WordDialog.exec_", enter):
            self.assertTrue(page.add_word_dialog())
        self.assertTrue(page.english_mode.isChecked())
        QTest.keyClicks(page.quick_word, "pixelcloud")
        page.quick_add.click()
        for word in ("PixelForge", "pixelcloud"):
            self.assertEqual(self.engine.custom_codes(word), [word.lower()])
            self.assertIn(word, self.engine.english.suggest(word[:5]))

    def test_quick_word_button_and_return(self):
        page = self.page
        page.editor.setPlainText("保留原文")
        word = "桌面助手"
        expected = self.engine.suggested_codes(word)
        self.assertTrue(expected)
        page.quick_word.setText(word)
        page.quick_add.click()
        self.assertEqual(self.engine.custom_codes(word), expected)
        self.assertEqual(page.quick_word.text(), "")
        self.engine.add_custom_word(word, ["zzztest"])
        page.quick_word.setText(word)
        QTest.keyClick(page.quick_word, Qt.Key_Return)
        self.assertIn("zzztest", self.engine.custom_codes(word))
        self.assertEqual(page.quick_word.text(), "")
        self.assertEqual(page.editor.toPlainText(), "保留原文")

    def test_quick_word_without_codes_retains_text_on_cancel(self):
        from unittest.mock import patch
        page = self.page
        page.quick_word.setText("测试123")
        with patch.object(page, "add_word_dialog", return_value=False) as dialog:
            page.quick_add.click()
            dialog.assert_called_once_with(initial="测试123")
        self.assertEqual(page.quick_word.text(), "测试123")

    def test_chinese_after_non_chinese_prefix(self):
        for prefix in ("!", "123", "abc", "，", "Ａ", "3.14+"):
            self.page.editor.setPlainText(prefix)
            self.page.editor.moveCursor(self.page.editor.textCursor().End)
            self.select("ni", "你")
            self.assertEqual(self.page.editor.toPlainText(), prefix + "你")

    def test_enter_cancels_composition_and_prediction(self):
        for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            QTest.keyClicks(self.page.editor, "ni")
            self.assertTrue(self.page.words)
            QTest.keyClick(self.page.editor, key)
            self.assertFalse(self.page.code)
            self.assertEqual(self.page.editor.toPlainText(), "")
            self.page.refresh("", ["好"])
            QTest.keyClick(self.page.editor, key)
            self.assertFalse(self.page.words)
            self.assertEqual(self.page.editor.toPlainText(), "")
        QTest.keyClick(self.page.editor, Qt.Key_Return)
        self.assertEqual(self.page.editor.toPlainText(), "\n")

    def test_physical_keyboard_feedback(self):
        kb, editor = self.page.keyboard, self.page.editor
        for key, btn in ((Qt.Key_1, kb.keys["1"]), (Qt.Key_Question, kb.keys["/"]),
                         (Qt.Key_Return, kb.enter), (Qt.Key_Control, kb.mods["ctrl_l"])):
            QTest.keyClick(editor, key)
            self.assertTrue(btn.isDown())
        QTest.keyPress(editor, Qt.Key_Shift)
        self.assertTrue(kb.mods["shift"].isDown())
        self.assertIn(kb.keys["1"].text(), ("!", "！"))
        QTest.qWait(140)
        self.assertFalse(kb.enter.isDown())
        self.assertTrue(kb.mods["shift"].isDown())
        QTest.keyRelease(editor, Qt.Key_Shift)
        self.assertFalse(kb.mods["shift"].isDown())
        self.page.english_mode.setChecked(True)
        QTest.keyPress(editor, Qt.Key_A)
        self.assertTrue(kb.keys["a"].isDown())
        self.page.hide()
        self.assertFalse(kb.keys["a"].isDown())

    def test_compact_english_ct_and_tab(self):
        p = self.page
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "Ct")
        self.assertEqual(p.english_prefix.words[0], "Ctrl")
        self.assertIn("Ctrip", p.english_prefix.words)
        popup = p.english_popup
        self.assertTrue(popup.isVisible())
        self.assertFalse(popup.spelling)
        self.assertLessEqual(popup.height(), round(popup.px(34)))
        self.assertAlmostEqual(popup.boxes[0].top(), popup.px(4))
        QTest.keyClick(p.editor, Qt.Key_Tab)
        self.assertEqual(p.editor.toPlainText(), "Ct\t")
        self.assertFalse(popup.isVisible())

    def test_right_panel_switch_back_to_chinese(self):
        p = self.page
        QTest.mouseClick(p.english_mode, Qt.LeftButton)
        QTest.keyClicks(p.editor, "cre")
        self.assertTrue(p.english_prefix.words)
        QTest.mouseClick(p.english_mode, Qt.LeftButton)
        self.assertFalse(p.keyboard.right.isChecked())
        self.assertFalse(p.english_prefix.text)
        self.assertEqual(p.english_mode_name.text(), "中文")
        self.select("ni", "你")
        self.assertEqual(p.editor.toPlainText(), "cre你")
        QTest.mouseClick(p.english_mode_name, Qt.LeftButton)
        self.assertTrue(p.english_mode.isChecked())
        QTest.mouseDClick(p.english_mode_name, Qt.LeftButton)
        self.assertFalse(p.english_mode.isChecked())

    def test_symbols_separate_from_letters_and_numbers(self):
        p = self.page
        p.english_mode.setChecked(True)
        p.width_toggle.setChecked(True)
        p.digit_width.setChecked(False)
        QTest.keyClicks(p.editor, "a")
        QTest.keyClick(p.editor, Qt.Key_Escape)
        QTest.keyClicks(p.editor, "5,")
        p.width_toggle.setChecked(False)
        p.digit_width.setChecked(True)
        QTest.keyClicks(p.editor, "b")
        QTest.keyClick(p.editor, Qt.Key_Escape)
        QTest.keyClicks(p.editor, "6,")
        self.assertEqual(p.editor.toPlainText(), "a5，ｂ６,")

    def test_english_number_and_space(self):
        p = self.page
        p.digit_width.setChecked(True)
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "cre")
        self.assertEqual(p.english_prefix.words[0], "create")
        self.assertTrue(p.english_popup.isVisible())
        QTest.keyClick(p.editor, Qt.Key_1)
        self.assertEqual(p.editor.toPlainText(), "ｃｒｅａｔｅ")
        self.assertTrue(p.digit_width.isChecked())
        self.assertFalse(p.english_popup.isVisible())
        QTest.keyClick(p.editor, Qt.Key_Space)
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "cre ")
        self.assertEqual(p.editor.toPlainText(), "ｃｒｅａｔｅ ｃｒｅａｔｅ")
        QTest.keyClick(p.editor, Qt.Key_Space)
        self.assertTrue(p.editor.toPlainText().endswith(" "))
        QTest.keyClick(p.editor, Qt.Key_Tab)
        self.assertTrue(p.digit_width.isChecked())

    def test_english_case_custom_words_and_personal_ranking(self):
        p = self.page
        english = self.engine.english
        self.assertEqual(english.suggest("C")[:5], ["Can", "Come", "Could", "Create", "Change"])
        self.assertEqual(english.suggest("CRE")[0], "CREATE")
        p.quick_word.setText("PixelStudio")
        p.quick_add.click()
        self.assertEqual(english.suggest("Pix")[0], "PixelStudio")
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "cre2")
        self.assertEqual(p.editor.toPlainText(), "creative")
        self.assertEqual(english.suggest("cre")[0], "creative")
        from utils.english_completion import EnglishLexicon
        self.assertEqual(EnglishLexicon(self.engine.db).suggest("cre")[0], "creative")

    def test_english_settings_and_escape(self):
        p = self.page
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "cre")
        QTest.keyClick(p.editor, Qt.Key_Backspace)
        self.assertEqual(p.english_prefix.text, "cr")
        QTest.keyClick(p.editor, Qt.Key_Escape)
        self.assertFalse(p.english_popup.isVisible())
        self.assertEqual(p.editor.toPlainText(), "cr")
        QTest.keyClicks(p.editor, "cre")
        self.assertTrue(p.english_popup.isVisible())
        QTest.keyClick(p.editor, Qt.Key_1)
        self.assertEqual(p.editor.toPlainText(), "crcreate")

    def test_english_mode_width(self):
        p = self.page
        p.width_toggle.setChecked(True)
        p.digit_width.setChecked(True)
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "hello,")
        p.keyboard.keys["5"].click()
        p.soft_key(Qt.Key_1, "!", Qt.ShiftModifier)
        p.width_toggle.setChecked(False)
        p.keyboard.keys[","].click()
        self.assertEqual(p.editor.toPlainText(), "ｈｅｌｌｏ，５！,")
        self.assertTrue(p.english_mode.isChecked())

    def test_english_minus_with_full_width_symbols(self):
        p = self.page
        p.digit_width.setChecked(True)
        p.english_mode.setChecked(True)
        QTest.keyClicks(p.editor, "abc-")
        self.assertTrue(p.english_mode.isChecked())
        p.english_mode.toggle()
        self.select("ni", "你")
        self.assertEqual(p.editor.toPlainText(), "ａｂｃ-你")

    def test_soft_keyboard_english_ends_at_boundary(self):
        kb = self.page.keyboard
        for right, end in ((True, Qt.Key_Space), (False, Qt.Key_Return)):
            self.page.editor.clear()
            (kb.right if right else kb.mods["shift"]).click()
            kb.keys["a"].click()
            kb.keys["b"].click()
            self.assertEqual(self.page.english_mode.isChecked(), right)
            if end == Qt.Key_Return:
                kb.enter.click()
            else:
                QTest.keyClick(self.page.editor, end)
            self.assertEqual(self.page.english_mode.isChecked(), right)
            if right:
                kb.right.click()
            self.select("ni", "你")
            self.assertEqual(self.page.editor.toPlainText(), ("about" if right else "Ab\n") + "你")

    def test_activation_starts_in_chinese_once(self):
        page = self.page
        page.english_mode.setChecked(True)
        page.system_switch.setChecked(True)  # 页内点击已先切换按钮
        page.set_system_mode(True)
        self.assertFalse(page.english_mode.isChecked())
        self.assertEqual(page.english_mode_name.text(), "中文")
        page.english_mode.click()
        page.set_system_mode(True)  # 同步状态不能覆盖手动选择
        self.assertTrue(page.english_mode.isChecked())
        page.set_system_mode(False)
        page.set_system_mode(True)
        self.assertFalse(page.english_mode.isChecked())
        self.select("ni", "你")

    def test_activation_clears_temporary_english(self):
        page = self.page
        page.soft_key(Qt.Key_A, "A", Qt.ShiftModifier)
        self.assertTrue(page._temporary_english)
        page.set_system_mode(True)
        self.assertFalse(page._temporary_english)
        self.assertFalse(page.english_prefix.text)
        self.select("ni", "你")

    def test_caps_and_shift_symbol_are_not_english(self):
        self.page.soft_key(Qt.Key_1, "!", Qt.ShiftModifier)
        self.page.soft_key(Qt.Key_N, "N")
        self.page.soft_key(Qt.Key_I, "I")
        self.assertEqual(self.page.code, "ni")
        self.assertIn("你", self.page.words)
        self.assertFalse(self.page.english_mode.isChecked())

    def test_exact_choice_survives_restart_and_shared_choice(self):
        self.engine.learn("ren", "人")
        self.select("r", "的")
        self.page.close()
        self.engine.db.close()
        self.open_page()
        QTest.keyClicks(self.page.editor, "r")
        self.assertEqual(self.page.words[0], "的")

    def test_phrase_discovery_confirmation_and_restart(self):
        phrase = "蓝图墨水"
        codes = ("lantumoshui", "ltms", "lantums")
        for occurrence in range(2):
            self.select("lantu", "蓝图")
            self.select("moshui", "墨水")
            QTest.keyClicks(self.page.editor, ".")
            if occurrence == 0:
                self.assertNotIn(phrase,self.engine.candidates("ltms"))
        self.page.close()
        self.engine.db.close()
        self.open_page()
        for code in codes:
            words = self.engine.candidates(code)
            self.assertIn(phrase, words)
            self.assertNotEqual(words[0], phrase)
        self.select("ltms", phrase)
        for code in codes:
            self.assertEqual(self.engine.candidates(code)[0], phrase)
        self.page.editor.undo()
        self.assertNotEqual(self.engine.candidates("ltms")[0], phrase)

    def test_one_step_across_exact_prefix_and_page_boundary(self):
        e = self.engine
        e.add_custom_word("尸傀", ["sk"])
        e.add_custom_word("可以", ["skny"])
        def words():
            return e.candidates("sk", "混输", True)
        self.assertEqual(words()[:2], ["尸傀", "可以"])
        self.select("sk", "可以")
        self.assertEqual(words()[:2], ["可以", "尸傀"])
        before = words()
        target = before[10]
        for i in range(10, 0, -1):
            e.learn("sk", target, "混输", True)
            before[i-1], before[i] = before[i], before[i-1]
            self.assertEqual(words()[:11], before[:11])
        e.learn("sk", target, "混输", True)
        self.assertEqual(words()[:11], before[:11])
        self.page.close()
        e.db.close()
        self.open_page()
        self.assertEqual(self.engine.candidates("sk", "混输", True)[:11], before[:11])

    def test_manual_code_before_old_choice(self):
        e = self.engine
        with e.db:
            e.db.execute("INSERT INTO learned(code,word,hits) VALUES('skc','可能',5)")
            e.db.execute("INSERT INTO recent_choices VALUES('mode/混输/skc','可能')")
        e.add_custom_word("可以", ["skc"])
        QTest.keyClicks(self.page.editor, "skc ")
        self.assertEqual(self.page.editor.toPlainText(), "可以")
        e.pin("skc", "可能")
        self.assertEqual(e.candidates("skc")[0], "可能")

    def test_manual_code_before_preexisting_order(self):
        e = self.engine
        e.learn("skc", "可能", "混输", True)
        e.add_custom_word("可以", ["skc"])
        self.assertEqual(e.candidates("skc", "混输", True)[0], "可以")

    def test_resave_moves_to_first_once_even_after_learning(self):
        e = self.engine
        for w in ("甲", "乙", "丙"):
            e.add_custom_word(w, ["zzq"])
        self.assertEqual(e.candidates("zzq")[:3], ["丙", "乙", "甲"])
        e.learn("zzq", "乙")
        self.assertEqual(e.add_custom_word("甲", ["zzq"]), 0)
        self.assertEqual(e.candidates("zzq")[0], "甲")
        e.learn("zzq", "乙")
        self.assertEqual(e.candidates("zzq")[0], "乙")
        e.update_word_codes("甲", ["zzq"])
        self.assertEqual(e.candidates("zzq")[0], "甲")
        e.import_custom_text("丙 zzq")
        self.assertEqual(e.candidates("zzq")[0], "丙")

    def test_all_exact_matches_and_manual_single_letter_survive_restart(self):
        words = [f"自造{i}" for i in range(10)]
        for word in words:
            self.engine.add_custom_word(word, ["x", "xyz"])
        self.engine.add_custom_word(words[0], ["x", "xyz"])
        self.page.close()
        self.engine.db.close()
        self.open_page()
        for code in ("x", "xyz"):
            result = self.engine.candidates(code)
            self.assertEqual(result[0], words[0])
            self.assertTrue(set(words).issubset(result))

    def test_legacy_choice_undo_and_pin(self):
        e = self.engine
        e.add_custom_word("尸傀", ["sk"])
        e.add_custom_word("可以", ["skny"])
        with e.db:
            # 模拟升级前尚未保存独立排序的旧词库。
            e.db.execute("DELETE FROM candidate_order WHERE code='sk'")
            e.db.execute("INSERT INTO learned(code,word,hits) VALUES('sk','可以',5)")
            e.db.execute("INSERT INTO recent_choices VALUES('mode/混输/sk','可以')")
        before = e.candidates("sk")
        self.assertEqual(before[0], "可以")
        self.assertEqual(e.candidates("sk"), before)
        change = e.learn("sk", before[3])
        self.assertEqual(e.candidates("sk")[2], before[3])
        e.undo_choice(change)
        self.assertEqual(e.candidates("sk"), before)
        e.pin("sk", "尸傀")
        for _ in range(3):
            e.learn("sk", "可以")
        self.assertEqual(e.candidates("sk")[:2], ["尸傀", "可以"])

    def test_boundaries_and_pin(self):
        for _ in range(2):
            self.select("lantu","蓝图")
            QTest.keyClicks(self.page.editor,",")
            self.select("moshui","墨水")
            QTest.keyClick(self.page.editor,Qt.Key_Return)
        self.assertNotIn("蓝图墨水",self.engine.candidates("ltms"))
        self.engine.pin("r","看")
        self.select("r","的")
        self.assertEqual(self.engine.candidates("r")[0],"看")

    def test_word_list_file_import(self):
        path = self.database.parent / "词表.txt"
        path.write_text("自造词 zaozi zz\n# 注释\n\n蓝图、墨水\n词元\n词元经济\n人工智能治理\n夯\n" + ("字" * 40) + "\n", encoding="utf-8")
        result = self.page.import_word_list_file(path)
        self.assertEqual(result["added"], 7)
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("自造词", self.engine.candidates("zaozi"))
        self.assertIn("自造词", self.engine.candidates("zz"))
        self.assertIn("自造词", self.engine.candidates("zao")[:4])
        self.assertEqual(self.engine.candidates("ciyuan")[:2], ["词元", "词元经济"])
        self.assertEqual(self.engine.candidates("ciyu")[0], "词元")
        self.assertNotEqual(self.engine.candidates("c")[0], "词元")
        self.assertEqual(self.engine.candidates("rgznzl")[0], "人工智能治理")
        self.assertIn("人工智能治理", self.engine.candidates("rengong")[:3])
        self.assertNotIn("h", [code for code, in self.engine.db.execute(
            "SELECT code FROM custom_words WHERE word=?", ("夯",))])
        self.assertIsNotNone(self.engine.db.execute(
            "SELECT 1 FROM custom_words WHERE word=?", ("蓝图",)).fetchone())
        self.assertIsNotNone(self.engine.db.execute(
            "SELECT 1 FROM custom_words WHERE word=?", ("墨水",)).fetchone())
        self.assertEqual(self.page._word_list_dir, str(path.parent))
        again = self.engine.import_custom_text("自造词 zaozi zz\n蓝图\n墨水\n")
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["existed"], 3)
        capped = self.engine.import_custom_text("人\n蓝图\n", limit=1)
        self.assertTrue(capped["capped"])
        self.assertEqual(capped["added"] + capped["existed"], 1)
        message = describe_word_import(path.name, result)
        self.assertIn("加入 7 个词", message)
        self.assertIn("1 条没加上", message)
        gbk = self.database.parent / "gbk.txt"
        gbk.write_bytes("墨水\n".encode("gbk"))
        self.assertIn("墨水", read_word_list(gbk))
        utf8 = self.database.parent / "utf8.txt"
        utf8.write_text("蓝图\n", encoding="utf-8")
        self.assertIn("蓝图", read_word_list(utf8))
        with self.assertRaises(ValueError):
            read_word_list(self.database.parent / "词表.md")

    def test_word_list_drop_zone(self):
        entries = list(word_list_entries("hello world\niPhone\tok\n"))
        self.assertEqual(entries, [(1, "hello", None), (1, "world", None), (2, "iPhone", ["ok"])])
        self.assertEqual(first_txt_path([r"D:\a.md", r"D:\词.txt"]), r"D:\词.txt")
        widget = WordListDrop()
        widget.setFixedSize(280, 90)
        clicks = []
        dropped = []
        widget.browse_requested.connect(lambda: clicks.append(True))
        widget.files_dropped.connect(dropped.append)
        widget.show()
        self.app.processEvents()
        QTest.mouseClick(widget, Qt.LeftButton)
        self.assertEqual(clicks, [True])
        path = self.database.parent / "drop.txt"
        path.write_text("人\n", encoding="utf-8")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        pos = QPoint(widget.width() // 2, widget.height() // 2)
        enter = QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(widget, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(widget, drop)
        self.assertEqual([Path(item) for item in dropped[0]], [path])
        widget.set_file(path)
        widget.set_result("已加入 40 个词", "ok", "已从「drop.txt」加入 40 个词。")
        self.app.processEvents()
        self.assertEqual(widget.path.text(), "drop.txt")
        self.assertEqual(widget.status.text(), "已加入 40 个词")
        self.assertIn(tk("ok"), widget.status.styleSheet())
        self.assertNotIn("请输入一个词", widget.status.text())
        self.assertLess(widget.sizeHint().height(), 160)
        widget.close()

    def test_dialog_drop_imports_instead_of_filling_the_word_box(self):
        dialog = QDialog()
        field = QLineEdit(dialog)
        field.setAcceptDrops(False)
        field.setText("不要被盖掉")
        dialog.setAcceptDrops(True)
        dialog.resize(320, 180)
        got = []
        watcher = TxtFileDrop(dialog)
        watcher.files_dropped.connect(got.append)
        dialog.installEventFilter(watcher)
        dialog.show()
        self.app.processEvents()
        path = self.database.parent / "drop-dialog.txt"
        path.write_text("词元\n", encoding="utf-8")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        pos = QPoint(30, 30)
        enter = QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(dialog, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(dialog, drop)
        self.assertEqual([Path(item) for item in got[0]], [path])
        self.assertEqual(field.text(), "不要被盖掉")
        dialog.close()

    def test_code_entry_follows_cards(self):
        codes = CodeCards()
        self.addCleanup(codes.close)
        codes.show()
        self.assertTrue(codes.entry.isHidden())
        codes.set_codes([], has_word=True)
        self.assertTrue(codes.plus.isHidden())
        codes.draft.setText("abc")
        self.assertEqual(codes.values(), ["abc"])
        QTest.keyClick(codes.draft, Qt.Key_Return)
        self.assertFalse(codes.plus.isHidden())
        for code in ("def", "ghi", "jkl"):
            codes.draft.setText(code)
            codes.plus.click()
            row, col = divmod(len(codes.cards), 3)
            self.assertIs(codes.grid.itemAtPosition(row, col).widget(), codes.entry)
        self.assertEqual(codes.values(), ["abc", "def", "ghi", "jkl"])
        for card in codes.cards[:]:
            codes.remove(card)
        self.assertTrue(codes.plus.isHidden())

    def test_save_closes_word_dialog(self):
        from unittest.mock import patch
        def review(dialog):
            term = next(widget for widget in dialog.findChildren(QLineEdit)
                        if widget.placeholderText() == "输入新词或查找已有词条")
            codes = dialog.findChild(CodeCards, "NewWordCodes")
            buttons = {w.text(): w for w in dialog.findChildren(QPushButton)}
            self.assertNotIn("关闭", buttons)
            add = buttons["保存并关闭"]
            term.setText("自造词")
            self.assertTrue(codes.cards)
            codes.draft.setText("123")
            add.click()
            self.assertNotEqual(dialog.result(), QDialog.Accepted)
            self.assertEqual(term.text(), "自造词")
            codes.draft.setText("zzztest")
            codes.plus.click()
            add.click()
            self.assertEqual(dialog.result(), QDialog.Accepted)
            return dialog.result()

        with patch("pages.page_quick_input.WordDialog.exec_", review):
            self.page.add_word_dialog()
        self.assertIn("zzztest", self.engine.custom_codes("自造词"))
