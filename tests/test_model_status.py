import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication
from PyQt5.QtTest import QTest
from pages import page_about as about
from utils import model_status as status
from tools import download_models, install_step2


class ModelStatusTests(unittest.TestCase):
    def test_installer_coverage(self):
        folders = {f for _, _, f in about._MODEL_ROWS}
        self.assertTrue({v["local"] for v in download_models.CATALOG.values()} <= folders)
        self.assertIn("NeuTTS-Mini-1", folders)
        self.assertEqual({v[1] for v in status.RUNTIMES.values()},
                         {"neutts-mini", *install_step2.RUNTIMES})
        self.assertIn("--neutts-only", str(about._model_guide("mini")))
        self.assertIn("--only qwen25-omni", str(about._model_guide("qwen")))
        self.assertEqual(folders, {"AuK", "AuK-src", "CosyVoice", "Fun-CosyVoice3-0.5B",
                                  "Qwen2.5-Omni-3B", "NeuTTS-Mini-1", "faster-whisper-small",
                                  "BiRefNet-general", "upscayl"})
        self.assertEqual(set(install_step2.RUNTIMES), {"qwen-voice"})
        self.assertEqual(set(status.RUNTIMES), {"mini", "omni"})
        self.assertIn("2安装-模型.bat", str(about._install_steps()))

    def test_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(about, "_model_root", return_value=tmp):
            root = Path(tmp) / "NeuTTS-Mini-1"
            root.mkdir()
            self.assertFalse(about._model_state("mini")[0])
            for name in ("config.json", "neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf"):
                (root / name).write_bytes(b"x")
            self.assertFalse(about._model_state("mini")[0])
            (root / "ready-v2").write_text("local")
            self.assertTrue(about._model_state("mini")[0])
            (root / "config.json").write_bytes(b"")
            self.assertFalse(about._model_state("mini")[0])

    def test_runtime_versions_and_import_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(status, "app_root", return_value=tmp):
            self.assertFalse(status.runtime_state("mini")[0])
            exe = Path(tmp) / "runtime/neutts-mini" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            exe.parent.mkdir(parents=True)
            exe.touch()
            (Path(tmp) / "requirements-models.txt").write_text("# @runtime neutts-mini neutts==2.0.1")
            for v, expected in (("", "缺依赖"), ("1.0", "版本不符"), ("2.0.1", "已安装")):
                with patch.object(status, "run_probe", return_value=json.dumps({"neutts": v})) as probe:
                    self.assertEqual(status.runtime_state("mini")[1], expected)
                    self.assertEqual(probe.call_count, 1)
            with patch.object(status, "run_probe", side_effect=[
                    json.dumps({"neutts": "2.0.1"}), RuntimeError("broken")]):
                self.assertEqual(status.runtime_state("mini", True)[1], "加载失败")

    def test_tab_refresh_and_recheck(self):
        from pages.page_overview import PageOverview
        self.__class__.app = QApplication.instance() or QApplication([])
        page = PageOverview()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        self.addCleanup(page.shutdown)
        panel = page.about_section
        states = {k: (True, "已安装", "2.0.1", "details") for k in about._row_keys()}
        with patch.object(about, "_collect_component_states", return_value=states) as collect:
            page._select_tab(3)
            for count in (1, 2):
                self.assertFalse(panel.btn_check_all.isEnabled())
                self.assertTrue(panel._component_worker.wait(3000))
                QTest.qWait(20)
                self.assertTrue(panel.btn_check_all.isEnabled())
                self.assertTrue(panel.btn_mini_check.isEnabled())
                self.assertEqual(panel.lbl_mini_intro.text(), "neutts 2.0.1")
                self.assertEqual(collect.call_count, count)
                if count == 1:
                    panel.btn_check_all.click()
            collect.return_value = {"mini": states["mini"]}
            panel.btn_mini_check.click()
            self.assertFalse(panel.btn_check_all.isEnabled())
            self.assertTrue(panel._component_worker.wait(3000))
            QTest.qWait(20)
            collect.assert_called_with(["mini"], deep=True)
            self.assertTrue(panel.btn_mini_check.isEnabled())
            self.assertTrue(panel.btn_check_all.isEnabled())
