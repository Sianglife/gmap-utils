"""Exercise startup in fresh processes so prior Qt imports cannot hide DLL issues."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def test_help_without_optional_dependencies(self):
        result = subprocess.run(
            [sys.executable, '-S', str(ROOT / 'GUI.py'), '--help'],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--workspace', result.stdout)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Install .[gui] for Qt startup test')
    def test_app_import_in_fresh_process(self):
        result = subprocess.run(
            [sys.executable, '-c', 'from gui.app import main; print("Qt startup imports OK")'],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Qt startup imports OK', result.stdout)
