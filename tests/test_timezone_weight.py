"""重量单位联动和右栏布局，不请求实时汇率。"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
from pages.page_timezone_fx import PageTimezoneFx


class WeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch.object(PageTimezoneFx, "_load_saved_cities", return_value=[]):
            self.page = PageTimezoneFx()
        self.addCleanup(self.page.close)
        self.addCleanup(self.page.deleteLater)
        self.fields = self.page.weight_inputs

    def edit(self, key, value):
        field = self.fields[key]
        field.selectAll()
        QTest.keyClicks(field, value)

    def test_mass_and_currency_independent(self):
        before = {k: v.text() for k, v in self.page._fx_inputs.items()}
        self.assertEqual(self.fields["jin"].text(), "2.00")
        self.edit("lb", "1")
        self.assertEqual(self.fields["oz"].text(), "16.00")
        self.assertEqual(self.fields["g"].text(), "453.59")
        self.edit("liang", "1.25")
        self.assertEqual(self.fields["g"].text(), "62.50")
        self.assertEqual(self.fields["kg"].text(), "0.06")
        self.assertEqual(self.fields["t"].text(), "0.00")
        self.assertEqual(before, {k: v.text() for k, v in self.page._fx_inputs.items()})

    def test_clear_and_zero(self):
        self.edit("kg", "0")
        self.assertTrue(all(float(v.text()) == 0 for v in self.fields.values()))
        QTest.keyClick(self.fields["kg"], Qt.Key_Backspace)
        self.assertTrue(all(not v.text() for v in self.fields.values()))
        self.edit("g", ".5")
        self.assertEqual(self.fields["liang"].text(), "0.01")

    def test_double_click_and_precision(self):
        self.page.show()
        self.app.processEvents()
        self.edit("lb", "1")
        grams = self.fields["g"]
        self.assertTrue(grams.alignment() & Qt.AlignRight)
        QTest.mouseDClick(grams, Qt.LeftButton, pos=grams.rect().center())
        self.assertEqual(grams.selectedText(), "453.59")
        QTest.keyClicks(grams, "1.239")
        self.assertEqual(grams.text(), "1.23")
        self.assertEqual(self.fields["liang"].text(), "0.02")

    def test_small_view(self):
        self.page.resize(840, 510)
        self.page.show()
        self.app.processEvents()
        scroll = self.page.converter_scroll
        self.assertEqual(list(self.fields), ["kg", "jin", "g", "liang", "lb", "oz", "t"])
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.page.clock_scroll.verticalScrollBar().maximum(), 0)
        for field in [*self.fields.values(), *self.page._fx_inputs.values()]:
            self.assertTrue(scroll.viewport().rect().contains(
                field.mapTo(scroll.viewport(), field.rect().bottomRight())))
