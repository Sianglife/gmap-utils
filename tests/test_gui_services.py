"""Offline verification of the desktop and CLI shared feature contract."""

from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

import mongomock
from bson import ObjectId
from gridfs import GridFS
from mongomock.gridfs import enable_gridfs_integration

from gmap_utils.config import Settings, file_values, load_settings, save_settings
from gmap_utils.mongodb_export import export_snapshot, full_dump_place
from gmap_utils.personal_list_crawler import enrich_snapshot
from gmap_utils.place_store import read_json, write_json, PlaceStore
from gmap_utils.query import (list_catalog, list_places, filter_rows, place_details,
                              read_list_place_store, read_list_snapshot)
from gmap_utils.selenium_list_crawler import ListItem, ListMetadata
from gmap_utils.services import TaskRequest, run_task
from gmap_utils.task_manager import TaskManager
from main import main, make_parser

LIST = "https://maps.app.goo.gl/demo"
A = "https://www.google.com/maps/place/a"
B = "https://www.google.com/maps/place/b"


class SettingsTests(unittest.TestCase):
    def test_defaults_and_no_process_environment_mutation(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            env = Path(folder) / ".env"
            self.assertTrue(load_settings(env).auto_export)
            self.assertEqual(load_settings(env).max_reviews, 70)
            save_settings({"APIFY_TOKEN": "secret", "AUTO_EXPORT_MONGO": "false"}, env)
            self.assertEqual(load_settings(env).token, "secret")
            self.assertNotIn("APIFY_TOKEN", os.environ)
            self.assertFalse(load_settings(env).auto_export)

    def test_retains_other_environment_entries_and_round_trips_path(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"UNCHANGED": "expanded"}, clear=True):
            env = Path(folder) / ".env"
            env.write_text("# my comment\nOTHER=kept\n", encoding="utf-8-sig")
            path = r"\\server\shared\places.json"
            token = "foo\\'bar${UNCHANGED}\\"
            save_settings({"PLACES_PATH": path, "APIFY_TOKEN": token}, env)
            self.assertIn("# my comment\nOTHER=kept", env.read_text(encoding="utf-8"))
            self.assertEqual(file_values(env)["PLACES_PATH"], path)
            self.assertEqual(load_settings(env).token, token)

    def test_existing_references_expand_with_process_environment_precedence(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"MONGO_HOST": "process.example"}, clear=True):
            env = Path(folder) / ".env"
            env.write_text(
                "MONGO_HOST=file.example\nMONGO_PORT=27018\n"
                "MONGODB_URI='mongodb://${MONGO_HOST}:${MONGO_PORT}'\n"
                "MONGODB_DATABASE=${DB_NAME:-maps}\n",
                encoding="utf-8-sig",
            )
            settings = load_settings(env)
            self.assertEqual(settings.uri, "mongodb://process.example:27018")
            self.assertEqual(settings.database, "maps")
            self.assertNotIn("MONGO_PORT", os.environ)
            save_settings({"MAX_REVIEWS": "10"}, env)
            self.assertIn("MONGODB_URI='mongodb://${MONGO_HOST}:${MONGO_PORT}'", env.read_text(encoding="utf-8"))
            os.environ.pop("MONGO_HOST")
            self.assertEqual(load_settings(env).uri, "mongodb://file.example:27018")

    def test_environment_override_and_reloading_after_save(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"MAX_REVIEWS": "11"}, clear=True):
            path = Path(folder) / ".env"
            save_settings({"MAX_REVIEWS": "3", "APIFY_TOKEN": "old"}, path)
            self.assertEqual(load_settings(path).max_reviews, 11)
            save_settings({"APIFY_TOKEN": "new"}, path)
            self.assertEqual(load_settings(path).token, "new")
            self.assertEqual(file_values(path)["MAX_REVIEWS"], "3")

    def test_reject_invalid_updates_without_replacing_file(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            path = Path(folder) / ".env"
            save_settings({"MAX_REVIEWS": "3"}, path)
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                save_settings({"MAX_REVIEWS": "-1"}, path)
            with self.assertRaises(ValueError):
                save_settings({"APIFY_TOKEN": "bad\nentry"}, path)
            self.assertEqual(path.read_bytes(), before)


class ContinueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        enable_gridfs_integration()

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = self.root / "places.json"
        self.settings = Settings(places_path=self.store, uri="mongodb://example.invalid", database="test")
        self.source = self.root / "old.partial.json"
        write_json(self.source, {"listId": "existing", "sourceUrl": LIST, "status": "partial",
                                 "completed": False, "items": [{"position": 1, "googleMapsUrl": A}]})

    def test_partial_enrich_only_reuses_cache_without_export_or_source_edit(self):
        before = self.source.read_bytes()
        with (patch("gmap_utils.personal_list_crawler.fetch_place_details",
                    return_value=[{"placeId": "a", "title": "A"}]) as fetch,
              patch("gmap_utils.services.export_snapshot") as export):
            req = TaskRequest("continue", snapshot=self.source, enrich=True)
            first = run_task(req, self.settings)
            second = run_task(req, self.settings)
        self.assertEqual(first.code, 0)
        self.assertEqual(first.enrichment["succeeded"], 1)
        self.assertEqual(second.enrichment["skipped"], 1)
        fetch.assert_called_once()
        export.assert_not_called()
        self.assertEqual(self.source.read_bytes(), before)

    def test_partial_still_rejected_by_ordinary_enrich(self):
        with self.assertRaises(ValueError):
            enrich_snapshot(self.source, places_path=self.store)

    def test_continue_recaptures_fresh_snapshot_same_id_old_untouched(self):
        old = self.source.read_bytes()
        out = self.root / "new.json"
        events = [ListMetadata(name="New", expected_count=1), ListItem(B),
                  ListMetadata(name="New", expected_count=1, end_reached=True)]
        with patch("gmap_utils.personal_list_crawler.fetch_list_urls", return_value=iter(events)):
            result = run_task(TaskRequest("continue", snapshot=self.source, output=out, capture=True),
                              replace(self.settings, auto_export=False))
        self.assertEqual(result.code, 0)
        new = read_json(out)
        self.assertEqual(new["listId"], "existing")
        self.assertEqual([x["googleMapsUrl"] for x in new["items"]], [B])
        self.assertEqual(self.source.read_bytes(), old)

    def test_recapture_failure_does_not_enrich_or_publish(self):
        with (patch("gmap_utils.services.capture_list", return_value=self.source),
              patch("gmap_utils.services.enrich_snapshot") as enrich,
              patch("gmap_utils.services.export_snapshot") as export):
            result = run_task(TaskRequest("continue", snapshot=self.source, capture=True, enrich=True),
                              self.settings)
        self.assertEqual(result.code, 1)
        enrich.assert_not_called()
        export.assert_not_called()

    def test_completed_capture_is_published_before_apify_and_details_then_sync(self):
        client = mongomock.MongoClient()
        db = client.test
        out = self.root / "new.json"
        events = [ListMetadata(name="New", expected_count=1), ListItem(A),
                  ListMetadata(name="New", expected_count=1, end_reached=True)]

        def enrich(path, **kwargs):
            self.assertEqual(path, out)
            snapshot = read_json(path)
            self.assertEqual(list_catalog(db)[0]["_id"], snapshot["listId"])
            self.assertEqual(db["list_snapshots.files"].count_documents({}), 1)
            PlaceStore(self.store).save_details(A, [{"placeId": "a", "title": "Updated"}])
            return {"succeeded": 1, "skipped": 0, "failed": 0}

        with (patch("gmap_utils.personal_list_crawler.fetch_list_urls", return_value=iter(events)),
              patch("gmap_utils.mongodb_export.MongoClient", return_value=client),
              patch("gmap_utils.services.enrich_snapshot", side_effect=enrich) as apify):
            result = run_task(TaskRequest("all", list_url=LIST, output=out), self.settings)

        apify.assert_called_once()
        self.assertEqual(result.code, 0)
        self.assertEqual(result.export["items"]["inserted"], 1)
        published = list_catalog(db)[0]
        self.assertEqual(published["version"], 1)
        self.assertEqual(list_places(db, published["_id"])[0]["name"], "Updated")

    def test_completed_capture_still_exports_if_cancelled_before_apify(self):
        stopped = Event()
        out = self.root / "new.json"
        write_json(out, {"status": "completed", "completed": True})

        def capture(*args, **kwargs):
            stopped.set()
            return out

        with (patch("gmap_utils.services.capture_list", side_effect=capture),
              patch("gmap_utils.services.export_snapshot", return_value={"status": "completed"}) as export,
              patch("gmap_utils.services.enrich_snapshot") as enrich):
            result = run_task(TaskRequest("all", list_url=LIST), self.settings, cancel=stopped.is_set)

        export.assert_called_once()
        enrich.assert_not_called()
        self.assertEqual(result.code, 130)

    def test_reject_output_over_source_and_no_operation(self):
        for req in (TaskRequest("continue", snapshot=self.source),
                    TaskRequest("continue", snapshot=self.source, output=self.source, capture=True)):
            with self.assertRaises(ValueError):
                run_task(req, self.settings)

    def test_multiple_stages_respect_cancellation_and_checkpoint(self):
        stopped = Event()
        events = [ListMetadata(name="List", expected_count=2), ListItem(A), ListItem(B),
                  ListMetadata(name="List", expected_count=2, end_reached=True)]
        def progress(message, done, total):
            if done == 1:
                stopped.set()
        with (patch("gmap_utils.personal_list_crawler.fetch_list_urls", return_value=iter(events)),
              patch("gmap_utils.services.export_snapshot") as export,
              patch("gmap_utils.services.enrich_snapshot") as enrich):
            result = run_task(TaskRequest("all", list_url=LIST, output=self.root / "cancel.json"),
                              self.settings, emit=progress, cancel=stopped.is_set)
        export.assert_not_called()
        enrich.assert_not_called()
        self.assertEqual(result.code, 130)
        data = read_json(result.path)
        self.assertEqual(data["status"], "interrupted")
        self.assertEqual(len(data["items"]), 1)
        self.assertFalse((self.root/"cancel.json").exists())


class ViewerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        enable_gridfs_integration()

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = mongomock.MongoClient().test
        path = root/"places.json"
        snapshot = root/"list.json"
        self.places_path = path
        self.snapshot = snapshot
        store = PlaceStore(path)
        store.remember(A)
        store.remember(B)
        store.save_details(A, [{"placeId":"a", "title":"Bravo", "reviewsCount":10, "totalScore":4.9,
                                "permanentlyClosed":False, "temporarilyClosed":False,
                                "reviews":[{"reviewId":"r1", "stars":5, "text":"Hi",
                                            "publishedAtDate":"2026-01-01T00:00:00Z"}],
                                "scrapedAt":"2026-01-02T00:00:00Z"}])
        store.save_details(B, [{"placeId":"b", "title":"Alpha", "reviewsCount":5, "totalScore":3.5,
                                "permanentlyClosed": True, "scrapedAt":"2026-01-02T00:00:00Z"}])
        write_json(snapshot, {"listId":"l1","sourceUrl":LIST,"name":"My list","status":"completed",
                              "completed":True,"capturedAt":"2026-01-02T00:00:00Z","succeeded_count":2,
                              "items":[{"position":1,"googleMapsUrl":A},{"position":2,"googleMapsUrl":B}]})
        report = export_snapshot(snapshot, places_path=path, db=self.db)
        self.assertEqual(report["status"], "completed")

    def test_catalog_memberships_sort_filter_and_review_pagination(self):
        self.assertEqual(list_catalog(self.db)[0]["name"], "My list")
        rows = list_places(self.db, "l1")
        self.assertEqual([row["name"] for row in rows], ["Bravo","Alpha"])
        self.assertEqual([row["name"] for row in filter_rows(rows, sort="name")], ["Alpha","Bravo"])
        self.assertEqual([row["name"] for row in filter_rows(rows, status="closed")], ["Alpha"])
        self.assertEqual([row["name"] for row in filter_rows(rows, search="BRAV")], ["Bravo"])
        self.assertEqual(place_details(self.db, "a", limit=1)["reviews"][0]["data"]["text"], "Hi")
        self.assertEqual(place_details(self.db, rows[0]["placeRef"], offset=1)["reviews"], [])

    def test_restore_reads_exact_archive_for_published_version(self):
        self.assertEqual(read_list_snapshot(self.db, "l1"), self.snapshot.read_bytes())
        files = GridFS(self.db, collection="list_snapshots")
        original = files.find_one({"metadata.listId": "l1"})
        other_content = b'{"listId":"l1"}'
        files.put(other_content, metadata={**original.metadata, "sha256": sha256(other_content).hexdigest()})
        files.delete(original._id)
        with self.assertRaises(ValueError):
            read_list_snapshot(self.db, "l1")

    def test_selected_list_place_store_round_trips_all_reviews_and_aliases(self):
        alias = "https://www.google.com/maps/place/a-alias"
        unrelated = "https://www.google.com/maps/place/unrelated"
        store = PlaceStore(self.places_path)
        store.remember(unrelated)
        store.save_details(alias, [{"placeId": "a", "title": "Bravo", "reviewsCount": 100,
                                    "scrapedAt": "2026-01-03T00:00:00Z",
                                    "reviews": [{"reviewId": f"new-{i}", "text": str(i)} for i in range(71)]}])
        snapshot = read_json(self.snapshot)
        snapshot.update(capturedAt="2026-01-03T00:00:00Z", succeeded_count=3)
        snapshot["items"].append({"position": 3, "googleMapsUrl": alias})
        write_json(self.snapshot, snapshot)
        self.assertEqual(full_dump_place(self.places_path, db=self.db)["status"], "completed")
        self.assertEqual(export_snapshot(self.snapshot, places_path=self.places_path, db=self.db)["status"], "completed")
        data = read_list_place_store(self.db, "l1")
        self.assertEqual(data["listIds"], ["l1"])
        self.assertEqual(len(data["places"]), 2)
        place = next(record for record in data["places"].values() if record["placeId"] == "a")
        self.assertEqual(set(place["urls"]), {A, alias})
        self.assertEqual(place["details"]["reviewsCount"], 100)
        self.assertEqual(len(place["reviews"]), 72)
        self.assertTrue(all(review["fetchedAt"] for review in place["reviews"]))
        restored = self.places_path.with_name("restored-places.json")
        write_json(restored, data)
        self.assertEqual(PlaceStore(restored).lookup(alias), place)
        self.assertEqual(export_snapshot(self.snapshot, places_path=restored, db=self.db)["status"], "completed")

    def test_cli_viewer_filters_and_detail_same_functions(self):
        from contextlib import contextmanager
        @contextmanager
        def db_context(_):
            yield self.db
        with patch("main.connect", db_context), patch("main.load_settings", return_value=Settings()):
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(main(["list", "-l", "l1", "--filter", "closed"]), 0)
            self.assertEqual(json.loads(stream.getvalue())[0]["placeId"], "b")
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(main(["place", "a", "--limit", "1"]), 0)
            self.assertEqual(json.loads(stream.getvalue())["place"]["placeId"], "a")


class TaskManagerTests(unittest.TestCase):
    def test_only_one_background_job_and_cooperative_cancel(self):
        manager = TaskManager()
        entered = Event()
        release = Event()
        def operation(emit, cancelled):
            entered.set()
            emit("working", 1, 2)
            release.wait(2)
            return cancelled()
        manager.start(operation)
        self.assertTrue(entered.wait(2))
        with self.assertRaises(RuntimeError):
            manager.start(operation)
        manager.cancel()
        release.set()
        events = [manager.events.get(timeout=2), manager.events.get(timeout=2)]
        self.assertEqual(events[0][0], "progress")
        self.assertEqual(events[1], ("finished", True))


class CliContractTests(unittest.TestCase):
    def test_continue_flags_and_defaults(self):
        p = make_parser()
        default = p.parse_args(["continue", "x.json"])
        self.assertIsNone(default.do_capture)
        self.assertIsNone(default.do_enrich)
        selected = p.parse_args(["continue", "x.json", "--no-capture", "--enrich"])
        self.assertFalse(selected.do_capture)
        self.assertTrue(selected.do_enrich)

    def test_main_reports_partial_and_export_failure_without_repeating(self):
        settings = Settings(auto_export=True, uri="mongodb://example.invalid", database="db")
        with (patch("main.load_settings", return_value=settings),
              patch("gmap_utils.services.enrich_snapshot",
                    return_value={"succeeded":1,"skipped":0,"failed":0,"errors":[]}) as enrich,
              patch("gmap_utils.services.export_snapshot", side_effect=RuntimeError("offline")) as export,
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            self.assertEqual(main(["enrich", "x.json"]), 1)
        enrich.assert_called_once()
        export.assert_called_once()

    def test_config_show_masks_token_and_secrets(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            root = Path(folder)
            save_settings({"APIFY_TOKEN":"top-secret","MONGODB_URI":"mongodb://pw"}, root/".env")
            out = io.StringIO()
            with patch("main.__file__", str(root/"main.py")), redirect_stdout(out):
                self.assertEqual(main(["config","show"]), 0)
            self.assertNotIn("top-secret", out.getvalue())
            self.assertNotIn("mongodb://pw", out.getvalue())

    def test_direct_export_does_not_crawl(self):
        settings = Settings(uri="mongodb://example.invalid", database="db")
        with (patch("gmap_utils.services.export_snapshot", return_value={"status":"completed"}) as export,
              patch("gmap_utils.services.capture_list") as capture, patch("gmap_utils.services.enrich_snapshot") as enrich):
            self.assertEqual(run_task(TaskRequest("export", snapshot=Path("x.json")), settings).code, 0)
        export.assert_called_once()
        capture.assert_not_called()
        enrich.assert_not_called()
