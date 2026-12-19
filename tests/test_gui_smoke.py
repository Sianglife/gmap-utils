"""Offline desktop tests for machines with a real Tcl/Tk display.

No database, Selenium or Apify is contacted. Skip explicitly on headless CI.
"""

import os
from contextlib import nullcontext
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
        self.assertEqual(app.export_button["text"], "匯出至 MongoDB")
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

    def test_apify_language_dropdown_offers_canonical_choices(self):
        from gmap_utils.config import load_settings
        from gmap_utils.gui.dialogs import ScrapeDialog

        self.env.write_text("APIFY_LANGUAGE=zh-tw\n", encoding="utf-8")
        dialog = ScrapeDialog(self.app)
        dialog.source.set("https://maps.app.goo.gl/demo")
        dialog.enrich.set(True)
        selector = dialog.advanced.language_select
        self.assertTrue(selector.instate(["readonly"]))
        self.assertEqual(tuple(selector["values"]), ("zh-TW", "en"))
        self.assertEqual(selector.get(), "zh-TW")
        selector.current(1)
        with (patch.object(self.app, "start_task") as start,
              patch.object(dialog, "error", side_effect=AssertionError)):
            dialog.submit()
        start.assert_called_once()
        self.assertEqual(start.call_args.args[1].language, "en")
        self.assertEqual(load_settings(self.env).language, "en")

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

    def test_list_file_menu_saves_both_formats_for_the_selected_list(self):
        from gmap_utils.place_store import read_json

        app = self.app
        self.assertTrue(app.list_files.instate(["disabled"]))
        snapshot_path = self.env.with_name("restored.json")
        places_path = self.env.with_name("list-places.json")
        archived_bytes = b'{"listId": "selected"}\n'
        places = {"listIds": ["selected"], "places": {}}
        db = object()

        def run_query(key, operation, done, *, settings):
            if key == "list-file":
                self.assertTrue(app.list_files.instate(["disabled"]))
                done(operation(), None)

        with (patch.object(app, "query", side_effect=run_query),
              patch("gmap_utils.gui.app.connect", return_value=nullcontext(db)),
              patch("gmap_utils.gui.app.read_list_snapshot", return_value=archived_bytes) as snapshot_read,
              patch("gmap_utils.gui.app.read_list_place_store", return_value=places) as places_read,
              patch("gmap_utils.gui.app.filedialog.asksaveasfilename",
                    side_effect=[str(snapshot_path), str(places_path)]) as save_dialog,
              patch("gmap_utils.gui.app.messagebox.showerror", side_effect=AssertionError),
              patch("gmap_utils.gui.app.messagebox.showinfo")):
            app.catalog.insert("", "end", iid="selected", values=("台北 / 咖啡:名單", 0))
            app.catalog.selection_set("selected")
            self.root.update()
            self.assertTrue(app.list_files.instate(["!disabled"]))
            menu = app.list_files.nametowidget(app.list_files["menu"])
            menu.invoke(0)
            menu.invoke(1)
        self.assertEqual([call.kwargs["initialfile"] for call in save_dialog.call_args_list],
                         ["台北 _ 咖啡_名單.json", "list-places.json"])
        snapshot_read.assert_called_once_with(db, "selected")
        places_read.assert_called_once_with(db, "selected")
        self.assertEqual(snapshot_path.read_bytes(), archived_bytes)
        self.assertEqual(read_json(places_path), places)

    def test_apify_failures_show_a_prompt_even_if_mongodb_export_succeeds(self):
        from gmap_utils.services import TaskResult

        app = self.app
        reason = "Input language must be zh-TW"
        for succeeded, code, title in ((0, 1, "Apify 補齊失敗"),
                                       (2, 1, "Apify 補齊部分失敗"),
                                       (2, 130, "任務已取消")):
            with (self.subTest(title=title), patch.object(app, "refresh_catalog"),
                  patch("gmap_utils.gui.app.messagebox.showerror") as error,
                  patch("gmap_utils.gui.app.messagebox.showwarning") as warning):
                result = TaskResult(code=code, export={"status": "completed"}, enrichment={
                    "succeeded": succeeded, "skipped": 0, "failed": 1,
                    "errors": [{"googleMapsUrl": "https://www.google.com/maps/place/a", "message": reason}],
                })
                app.task.events.put(("finished", result))
                app.poll()
                self.assertEqual(app.task_label["text"], title)
                self.assertIn(reason, app.log.get("1.0", "end"))
                if code == 130:
                    error.assert_not_called()
                    warning.assert_not_called()
                else:
                    notify, other = (warning, error) if succeeded else (error, warning)
                    notify.assert_called_once()
                    other.assert_not_called()
                    self.assertEqual(notify.call_args.args[0], title)
                    self.assertIn(reason, notify.call_args.args[1])
