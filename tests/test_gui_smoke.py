"""Offline desktop tests for machines with a real Tcl/Tk display.

No database, Selenium or Apify is contacted. Skip explicitly on headless CI.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class DesktopSmokeTests(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter as tk
        except ImportError as error:
            self.skipTest(f"Tk unavailable: {error}")
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        from gmap_utils.gui.app import App
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.env = Path(temporary.name) / ".env"
        environment = patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        with patch.object(App, "refresh_catalog"):
            self.app = App(self.root, self.env)
        self.addCleanup(self.close_app)

    def close_app(self):
        for timer in self.root.tk.call("after", "info"):
            self.root.after_cancel(timer)
        self.app.close()

    def test_four_views_construct_and_close(self):
        from gmap_utils.gui.dialogs import ScrapeDialog, SettingsDialog
        app = self.app
        self.root.update_idletasks()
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
            self.root.update_idletasks()
            self.assertTrue(dialog.winfo_exists())
            dialog.destroy()

    def test_force_refresh_is_saved_only_after_confirmation(self):
        from gmap_utils.config import load_settings
        from gmap_utils.gui.dialogs import ScrapeDialog

        self.env.write_text("RICH_DETAIL=false\n", encoding="utf-8")
        before = self.env.read_bytes()
        dialog = ScrapeDialog(self.app)
        dialog.source.set("https://maps.app.goo.gl/demo")
        dialog.enrich.set(True)
        dialog.advanced.rich.set(True)
        dialog.advanced.max_reviews.set("20")

        def confirm(*args, **kwargs):
            self.assertEqual(self.env.read_bytes(), before)
            return ask.call_count == 2

        with (patch.object(self.app, "start_task") as start,
              patch.object(dialog, "error", side_effect=AssertionError) as error,
              patch("gmap_utils.gui.dialogs.messagebox.askyesno", side_effect=confirm) as ask):
            dialog.submit()
            start.assert_not_called()
            self.assertEqual(self.env.read_bytes(), before)
            self.assertTrue(dialog.winfo_exists())
            dialog.submit()
            error.assert_not_called()
        self.assertEqual(ask.call_count, 2)
        start.assert_called_once()
        self.assertTrue(load_settings(self.env).rich_detail)
        self.assertEqual(start.call_args.args[1], load_settings(self.env))

    def test_saving_other_fields_preserves_env_references(self):
        from gmap_utils.config import load_settings
        from gmap_utils.gui.dialogs import SettingsDialog

        expression = "MONGODB_URI=mongodb://${MONGO_HOST}:27017"
        self.env.write_text(f"MONGO_HOST=db.example\n{expression}\n", encoding="utf-8")
        dialog = SettingsDialog(self.app)
        self.assertEqual(dialog.uri.get(), "mongodb://db.example:27017")
        dialog.database.set("maps")
        with (patch.object(self.app, "refresh_catalog"),
              patch.object(dialog, "error", side_effect=AssertionError)):
            dialog.submit()
        self.assertIn(expression, self.env.read_text(encoding="utf-8"))
        self.assertEqual(load_settings(self.env).database, "maps")

    def test_duplicate_places_keep_selected_membership_and_note(self):
        app = self.app
        first = {"position": 1, "placeRef": "canonical", "name": "Cafe", "rating": None,
                 "reviews": None, "openingHours": None, "status": "open", "note": "First note",
                 "url": "https://www.google.com/maps/place/first"}
        second = {**first, "position": 2, "note": "Second note",
                  "url": "https://www.google.com/maps/place/second"}
        app.all_rows = [first, second]
        app.apply_filters()

        def detail_query(key, operation, done, *, settings):
            self.assertEqual(key, "place")
            done({"place": {}, "reviews": []}, None)

        with patch.object(app, "query", side_effect=detail_query):
            app.places.selection_set(app.places.get_children()[1])
            self.root.update()
            self.assertIn("Second note", app.detail.get("1.0", "end"))
            app.order_by("position")
            self.root.update()
            selected, = app.places.selection()
            self.assertEqual(int(app.places.set(selected, "position")), 2)
            self.assertEqual(app.place_url, second["url"])
            self.assertIn("Second note", app.detail.get("1.0", "end"))
            app.review_page(20)
            self.assertIn("Second note", app.detail.get("1.0", "end"))
