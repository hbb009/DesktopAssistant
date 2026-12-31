import importlib.util
import unittest
from pathlib import Path


def load_viewer():
    path = Path(__file__).resolve().parents[1] / "PhotoViewer" / "viewer.pyw"
    spec = importlib.util.spec_from_file_location("photo_viewer_actual", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PhotoActualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v = load_viewer()

    def test_large_image_window_fills_work_area(self):
        # 两边都超过屏幕：窗口顶满工作区，不按 74% 把另一边也缩短。
        win_w, win_h = self.v.actual_window_size(1000, 1000, 36, 740, 800)
        self.assertEqual((win_w, win_h), (740, 800))

    def test_only_wide_side_hits_the_screen(self):
        # 宽超出、高放得下：宽顶到屏幕，高保持图片的 100%。
        win_w, win_h = self.v.actual_window_size(1000, 400, 36, 740, 800)
        self.assertEqual((win_w, win_h), (740, 436))

    def test_only_tall_side_hits_the_screen(self):
        win_w, win_h = self.v.actual_window_size(400, 1000, 36, 740, 800)
        self.assertEqual((win_w, win_h), (400, 800))

    def test_image_that_fits_uses_pixel_size(self):
        win_w, win_h = self.v.actual_window_size(800, 600, 60, 1920, 1080)
        self.assertEqual((win_w, win_h), (800, 660))

    def test_actual_mode_is_one(self):
        self.assertEqual(self.v.display_scale(4000, 3000, 800, 600, "actual", 0.74, 1920, 1080), 1.0)


if __name__ == "__main__":
    unittest.main()
