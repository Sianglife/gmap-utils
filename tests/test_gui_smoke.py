"""Desktop construction smoke test for machines with a real Tcl/Tk display.

No database, Selenium or Apify is contacted. Skip explicitly on headless CI.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class DesktopSmokeTests(unittest.TestCase):
    def test_four_views_construct_and_close(self):
        try:
            import tkinter as tk
        except ImportError as error:
            self.skipTest(f"Tk unavailable: {error}")
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        from gmap_utils.gui.app import App
        from gmap_utils.gui.dialogs import ScrapeDialog, SettingsDialog
        with TemporaryDirectory() as folder, patch.object(App, "refresh_catalog"):
            app = App(root, Path(folder) / ".env")
            try:
                root.update_idletasks()
                self.assertEqual(len(app.panes.panes()), 3)
                self.assertIn("rating", app.places["columns"])
                app.toggle_sidebar()
                self.assertEqual(len(app.panes.panes()), 2)
                app.toggle_sidebar()
                self.assertEqual(len(app.panes.panes()), 3)
                for dialog_type, options in ((ScrapeDialog, {"continuing": False}),
                                             (ScrapeDialog, {"continuing": True}),
                                             (SettingsDialog, {})):
                    dialog = dialog_type(app, **options)
                    root.update_idletasks()
                    self.assertTrue(dialog.winfo_exists())
                    dialog.destroy()
            finally:
                app.close()
