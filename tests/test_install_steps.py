import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, call
from contextlib import redirect_stdout

from tools import install_step1 as basic, install_step2 as full, setup_components as setup


class InstallerTests(unittest.TestCase):
    def test_basic_has_no_model_install(self):
        with patch.object(basic, "run", return_value=0) as run, patch.object(basic, "pause"), \
                patch.object(basic, "_fix_stdio"), patch.object(basic.os, "chdir"), redirect_stdout(io.StringIO()):
            self.assertEqual(basic.main(), 0)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn(str(basic.ROOT / "requirements.txt"), commands[-2])
        self.assertEqual(commands[-1][3:], ["--only", "ffmpeg", "--only", "deno", "--only", "git"])

    def test_two_manifests_and_runtime_isolation(self):
        root = setup.ROOT
        self.assertEqual({p.name for p in root.glob("requirements*.txt")},
                         {"requirements.txt", "requirements-models.txt"})
        active = [s for s in (root / "requirements-models.txt").read_text("utf8").splitlines()
                  if not s.startswith("#")]
        self.assertFalse(any(s.startswith(("faster-whisper", "neutts", "qwen-")) for s in active))
        with tempfile.TemporaryDirectory() as tmp, patch.object(setup, "ROOT", Path(tmp)), \
                patch.object(setup, "run", return_value=True) as run:
            manifest = "requirements-models.txt"
            (Path(tmp) / manifest).write_bytes((root / manifest).read_bytes())
            for name in ("whisper", "neutts-mini", *full.RUNTIMES):
                run.reset_mock()
                self.assertTrue(setup.install_runtime(name))
                create, install = [c.args[0] for c in run.call_args_list[:2]]
                self.assertEqual("--system-site-packages" in create, name in full.RUNTIMES)
                self.assertIn(name, Path(install[0]).parts)
                for package in setup.runtime_packages(name):
                    self.assertIn(package, install)
            self.assertIn("faster-whisper>=1.2.1,<2", setup.runtime_packages("whisper"))
            self.assertEqual(setup.runtime_packages("neutts-mini"), ["neutts==2.0.1"])

    def test_only_retained_models_are_installed(self):
        self.assertEqual(set(full.models.CATALOG), {"whisper-small", "cosyvoice", "cosyvoice-code", "qwen25-omni"})
        self.assertFalse(any("paddle" in k or "ocr" in k for k in setup.ALL_KEYS))
        self.assertFalse(any("qwen-asr" in p for p in setup.runtime_packages("qwen-voice")))
        self.assertIn("transformers>=4.57,<5", setup.runtime_packages("qwen-voice"))

    def test_all_models_skip_existing_weights(self):
        with patch.object(setup, "run", return_value=True) as run, \
                patch.object(setup, "install_runtime", return_value=True) as runtime, \
                patch.object(full, "install_mini", return_value=True) as mini, \
                patch.object(full.models, "_ready", return_value=True), \
                patch.object(full.models, "download") as download, redirect_stdout(io.StringIO()):
            self.assertEqual(full.install_all("hf"), 0)
            self.assertIn("deps", run.call_args.args[0])
            self.assertEqual(runtime.call_args_list, [call(n) for n in full.RUNTIMES])
            mini.assert_called_once()
            download.assert_not_called()

    def test_failed_weight_does_not_stop_remaining_models(self):
        with patch.object(setup, "run", return_value=True), \
                patch.object(setup, "install_runtime", return_value=True), \
                patch.object(full, "install_mini", return_value=True) as mini, \
                patch.object(full.models, "_ready", return_value=False), \
                patch.object(full.models, "download", side_effect=OSError) as download, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(full.install_all("hf"), 1)
            self.assertEqual({c.args[0] for c in download.call_args_list}, set(full.models.CATALOG)-{"cosyvoice-code"})
            mini.assert_called_once()
