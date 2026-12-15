import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.place_store import PlaceStore, read_json, write_json
from gmap_utils.selenium_list_crawler import CrawlIssue, ListItem, ListMetadata
from main import main

LIST = "https://maps.app.goo.gl/example"
OLD = "https://www.google.com/maps/place/old"
NEW = "https://www.google.com/maps/place/new"
BAD = "https://www.google.com/maps/place/ambiguous"


class PersonalListCrawlerTests(unittest.TestCase):
    def setUp(self):
        dotenv_patcher = patch("main.load_dotenv")
        dotenv_patcher.start()
        self.addCleanup(dotenv_patcher.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.places = self.folder / "places.json"
        patcher = patch("gmap_utils.personal_list_crawler.fetch_list_urls")
        self.addCleanup(patcher.stop)
        self.adapter = patcher.start()

    def capture(self, name, *urls, list_id=None):
        self.adapter.return_value = iter([
            ListMetadata(name="Favorites", expected_count=len(urls)),
            *(ListItem(url) for url in urls),
            ListMetadata(name="Favorites", expected_count=len(urls), end_reached=True),
        ])
        return capture_list(
            LIST, output=self.folder / name, places_path=self.places, list_id=list_id,
        )

    def test_cli_enrichment_keeps_aliases_and_newest_details_without_editing_snapshot(self):
        original = self.capture("first.json", NEW, BAD, OLD)
        original_bytes = original.read_bytes()
        list_id = read_json(original)["listId"]
        responses = [
            [{"placeId": "same", "scrapedAt": "2026-12-02T00:00:00Z",
              "title": "new", "url": "ignored", "inputStartUrl": "also ignored"}],
            [{"placeId": "one"}, {"placeId": "two"}],
            [{"placeId": "same", "scrapedAt": "2026-12-01T00:00:00Z", "title": "old"}],
        ]
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   side_effect=responses) as fetch, redirect_stdout(io.StringIO()) as stdout:
            code = main(["enrich", str(original), "--places", str(self.places),
                         "--richDetail"])
        self.assertEqual(code, 1)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["succeeded"], 2)
        self.assertEqual(report["errors"][0]["googleMapsUrl"], BAD)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [[NEW], [BAD], [OLD]])

        store = PlaceStore(self.places)
        place = store.lookup(OLD)
        self.assertEqual(place, store.lookup(NEW))
        self.assertEqual(set(place["urls"]), {OLD, NEW})
        self.assertEqual(place["details"]["title"], "new")
        self.assertIsNone(store.lookup(BAD)["details"])
        self.assertEqual(original.read_bytes(), original_bytes)

        rerun = read_json(self.capture("second.json", OLD, list_id=list_id))
        self.assertEqual(rerun["listId"], list_id)
        self.assertEqual(rerun["items"][0]["placeId"], "same")

    def test_default_skips_cached_details_but_fetches_placeholders(self):
        snapshot = self.capture("known.json", OLD, NEW, OLD)
        store = PlaceStore(self.places)
        store.save_details(OLD, [{"placeId": "known", "title": "Cached"}])
        cached = store.lookup(OLD)
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   return_value=[{"placeId": "new"}]) as fetch:
            report = enrich_snapshot(snapshot, places_path=self.places)
            rerun = enrich_snapshot(snapshot, places_path=self.places)
        fetch.assert_called_once_with([NEW], max_reviews=70, language="en")
        self.assertEqual(report, {"succeeded": 1, "skipped": 1,
                                  "failed": 0, "errors": []})
        self.assertEqual(store.lookup(OLD), cached)
        self.assertEqual(rerun["skipped"], 2)

    def test_default_fetches_unknown_urls_once_and_then_skips_them(self):
        snapshot = self.capture("unknown.json", NEW, NEW)
        other_store = self.folder / "other-places.json"
        before = snapshot.read_bytes()
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   return_value=[{"placeId": "new"}]) as fetch:
            report = enrich_snapshot(snapshot, places_path=other_store)
            rerun = enrich_snapshot(snapshot, places_path=other_store)
        fetch.assert_called_once_with([NEW], max_reviews=70, language="en")
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["skipped"], 0)
        self.assertEqual(rerun["skipped"], 1)
        self.assertEqual(snapshot.read_bytes(), before)

    def test_missing_or_invalid_details_are_fetched_and_saved(self):
        for name, fields in (
            ("missing", {}),
            ("null", {"details": None}),
            ("empty", {"details": {}}),
            ("not-a-dictionary", {"details": ["invalid"]}),
        ):
            with self.subTest(details=name):
                snapshot = self.capture(f"details-{name}.json", OLD)
                data = read_json(self.places)
                place = data["places"][OLD]
                place.pop("details")
                place["placeId"] = "known"
                place.update(fields)
                write_json(self.places, data)
                # No timestamp: an empty old dictionary must not win a tie.
                records = [{"placeId": "known", "title": "Fetched"}]
                with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                           return_value=records) as fetch:
                    report = enrich_snapshot(snapshot, places_path=self.places)
                    rerun = enrich_snapshot(snapshot, places_path=self.places)
                fetch.assert_called_once_with([OLD], max_reviews=70, language="en")
                self.assertEqual(report, {"succeeded": 1, "skipped": 0,
                                          "failed": 0, "errors": []})
                self.assertEqual(PlaceStore(self.places).lookup(OLD)["details"], records[0])
                self.assertEqual(rerun["skipped"], 1)

    def test_changing_review_limit_or_language_reuses_cached_details(self):
        snapshot = self.capture("cached-options.json", OLD)
        PlaceStore(self.places).save_details(OLD, [{"title": "Cached"}])
        before = self.places.read_bytes()
        for max_reviews, language in ((500, "en"), (100, "zh-TW"), (500, "zh-TW")):
            with self.subTest(max_reviews=max_reviews, language=language):
                with patch("gmap_utils.personal_list_crawler.fetch_place_details") as fetch:
                    report = enrich_snapshot(
                        snapshot, places_path=self.places,
                        max_reviews=max_reviews, language=language,
                    )
                fetch.assert_not_called()
                self.assertEqual(report, {"succeeded": 0, "skipped": 1,
                                          "failed": 0, "errors": []})
                self.assertEqual(self.places.read_bytes(), before)

    def test_cli_defaults_to_skipping_existing_places(self):
        snapshot = self.capture("cli-known.json", OLD)
        PlaceStore(self.places).save_details(OLD, [{"placeId": "known"}])
        with patch("gmap_utils.personal_list_crawler.fetch_place_details") as fetch, \
                redirect_stdout(io.StringIO()) as stdout:
            code = main(["enrich", str(snapshot), "--places", str(self.places)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())["skipped"], 1)
        fetch.assert_not_called()

    def test_rich_detail_refreshes_already_cached_details(self):
        snapshot = self.capture("refresh.json", OLD)
        store = PlaceStore(self.places)
        store.save_details(OLD, [{"placeId": "known", "scrapedAt": "2026-12-01T00:00:00Z"}])
        refreshed = {"placeId": "known", "scrapedAt": "2026-12-04T00:00:00Z"}
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   return_value=[refreshed]) as fetch:
            report = enrich_snapshot(
                snapshot, places_path=self.places, richDetail=True,
                max_reviews=500, language="zh-TW",
            )
        fetch.assert_called_once_with([OLD], max_reviews=500, language="zh-TW")
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["skipped"], 0)
        self.assertEqual(store.lookup(OLD)["details"], refreshed)

    def test_progress_is_saved_before_browser_continues(self):
        output = self.folder / "result.json"
        partial = self.folder / "result.partial.json"

        def events():
            yield ListMetadata(name="Favorites", expected_count=2)
            yield ListItem(OLD)
            self.assertEqual(read_json(partial)["succeeded_count"], 1)
            yield ListItem(None, error="Could not open item")
            yield ListMetadata(name="Favorites", expected_count=2, end_reached=True)

        self.adapter.return_value = events()
        result = capture_list(LIST, output=output, places_path=self.places)
        snapshot = read_json(result)
        self.assertEqual(result, partial)
        self.assertFalse(output.exists())
        self.assertEqual(snapshot["status"], "partial")
        self.assertEqual(snapshot["failed_count"], 1)
        self.assertIsNone(snapshot["items"][0]["note"])
        self.assertIn("ITEM_URL_FAILED", {issue["code"] for issue in snapshot["issues"]})
        with self.assertRaisesRegex(ValueError, "completed snapshot"):
            enrich_snapshot(result, places_path=self.places)

    def test_out_of_scope_notes_do_not_generate_warnings(self):
        snapshot = read_json(self.capture("without-notes.json", OLD, NEW))
        self.assertTrue(snapshot["completed"])
        self.assertEqual(snapshot["warnings"], [])
        self.assertTrue(all(item["note"] is None for item in snapshot["items"]))

    def test_temporary_store_write_error_is_retried_without_losing_place_id(self):
        store = PlaceStore(self.places)
        store.save_details(OLD, [{"placeId": "known", "title": "Cached"}])
        original = PlaceStore.remember
        attempted = []

        def remember(place_store, url):
            attempted.append(url)
            if len(attempted) == 1:
                raise OSError("temporary write failure")
            return original(place_store, url)

        with patch.object(PlaceStore, "remember", autospec=True, side_effect=remember):
            result = self.capture("retry-store.json", OLD, NEW)
        snapshot = read_json(result)
        self.assertEqual(attempted, [OLD, OLD, NEW])
        self.assertEqual(result, self.folder / "retry-store.json")
        self.assertTrue(snapshot["completed"])
        self.assertEqual(snapshot["issues"], [])
        self.assertEqual(snapshot["succeeded_count"], 2)
        self.assertEqual(snapshot["items"][0]["placeId"], "known")
        self.assertIsNotNone(store.lookup(NEW))

    def test_store_write_failure_twice_preserves_url_and_continues(self):
        original = PlaceStore.remember
        for exception in (OSError, RuntimeError):
            with self.subTest(exception=exception.__name__):
                attempted = []
                progress_events = []
                output = self.folder / f"failed-store-{exception.__name__}.json"
                partial = output.with_suffix(".partial.json")

                def remember(place_store, url):
                    attempted.append(url)
                    if url == OLD:
                        raise exception(f"failure {attempted.count(OLD)}")
                    return original(place_store, url)

                def events():
                    yield ListMetadata(name="Favorites", expected_count=2)
                    yield ListItem(OLD)
                    checkpoint = read_json(partial)
                    self.assertEqual(checkpoint["items"][0]["googleMapsUrl"], OLD)
                    self.assertEqual(checkpoint["issues"][0]["code"], "EXPORT_FAILED")
                    yield ListItem(NEW)
                    yield ListMetadata(name="Favorites", expected_count=2, end_reached=True)

                self.adapter.return_value = events()
                with patch.object(PlaceStore, "remember", autospec=True, side_effect=remember):
                    result = capture_list(LIST, output=output, places_path=self.places,
                                          on_progress=progress_events.append)
                snapshot = read_json(result)
                self.assertEqual(attempted, [OLD, OLD, NEW])
                self.assertEqual(result, partial)
                self.assertFalse(output.exists())
                self.assertEqual(snapshot["status"], "partial")
                self.assertEqual(snapshot["succeeded_count"], 2)
                self.assertEqual(snapshot["failed_count"], 0)
                self.assertTrue(snapshot["all_urls_resolved"])
                self.assertTrue(snapshot["count_matches"])
                self.assertEqual(
                    [item["googleMapsUrl"] for item in snapshot["items"]], [OLD, NEW],
                )
                self.assertIsNone(snapshot["items"][0]["placeId"])
                self.assertEqual(len(snapshot["issues"]), 1)
                issue = snapshot["issues"][0]
                self.assertEqual(issue["code"], "EXPORT_FAILED")
                self.assertEqual(issue["position"], 1)
                self.assertIn("2 次", issue["message"])
                self.assertIn(exception.__name__, issue["message"])
                self.assertIn("failure 2", issue["message"])
                self.assertIn(issue["message"], [event.get("message") for event in progress_events])
                self.assertIsNotNone(PlaceStore(self.places).lookup(NEW))

    def test_interrupt_during_store_write_preserves_captured_url(self):
        with patch.object(PlaceStore, "remember", side_effect=KeyboardInterrupt) as remember:
            result = self.capture("interrupted-store.json", OLD, NEW)
        snapshot = read_json(result)
        remember.assert_called_once_with(OLD)
        self.assertEqual(snapshot["status"], "interrupted")
        self.assertEqual(snapshot["succeeded_count"], 1)
        self.assertEqual(snapshot["items"][0]["googleMapsUrl"], OLD)
        self.assertIn("USER_INTERRUPTED", {issue["code"] for issue in snapshot["issues"]})

    def test_empty_apify_records_are_rejected_without_creating_store(self):
        store = PlaceStore(self.places)
        for records in ([], [{}], [{}, {}], [None, [], "invalid"]):
            with self.subTest(records=records):
                with self.assertRaisesRegex(ValueError, "no non-empty place records"):
                    store.save_details(OLD, records)
                self.assertFalse(self.places.exists())

    def test_mixed_apify_records_keep_nonempty_dictionaries(self):
        snapshot = self.capture("mixed-records.json", NEW)
        details = {"placeId": "new", "title": "Valid"}
        records = [{}, details, {}, None]
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   return_value=records):
            report = enrich_snapshot(snapshot, places_path=self.places)
        self.assertEqual(report, {"succeeded": 1, "skipped": 0, "failed": 0, "errors": []})
        place = PlaceStore(self.places).lookup(NEW)
        self.assertEqual(place["placeId"], "new")
        self.assertEqual(place["details"], details)
        self.assertEqual(records, [{}, details, {}, None])

    def test_empty_apify_records_preserve_cache_and_continue_to_next_url(self):
        snapshot = self.capture("empty-records.json", OLD, NEW)
        snapshot_bytes = snapshot.read_bytes()
        store = PlaceStore(self.places)
        store.save_details(OLD, [{"placeId": "old", "title": "Cached"}])
        cached = store.lookup(OLD)
        details = {"placeId": "new", "title": "New"}
        with patch("gmap_utils.personal_list_crawler.fetch_place_details",
                   side_effect=[[{}], [details]]) as fetch:
            report = enrich_snapshot(snapshot, places_path=self.places, richDetail=True)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [[OLD], [NEW]])
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["errors"][0]["googleMapsUrl"], OLD)
        self.assertIn("no non-empty place records", report["errors"][0]["message"])
        self.assertEqual(store.lookup(OLD), cached)
        self.assertEqual(store.lookup(NEW)["details"], details)
        self.assertEqual(snapshot.read_bytes(), snapshot_bytes)

    def test_ignored_empty_records_do_not_hide_conflicting_place_ids(self):
        store = PlaceStore(self.places)
        store.save_details(OLD, [{"placeId": "old", "title": "Cached"}])
        before = self.places.read_bytes()
        with self.assertRaisesRegex(ValueError, "multiple distinct place IDs"):
            store.save_details(OLD, [{}, {"placeId": "old"}, {"placeId": "new"}])
        self.assertEqual(self.places.read_bytes(), before)

    def test_interruption_and_verified_empty_list(self):
        def events():
            yield ListItem(OLD)
            raise KeyboardInterrupt

        self.adapter.return_value = events()
        interrupted = capture_list(
            LIST, output=self.folder / "stop.json", places_path=self.places,
        )
        self.assertEqual(read_json(interrupted)["status"], "interrupted")
        self.assertEqual(read_json(interrupted)["succeeded_count"], 1)

        empty = self.capture("empty.json")
        self.assertTrue(read_json(empty)["completed"])
        self.assertFalse((self.folder / "empty.partial.json").exists())

    def test_unknown_total_and_changed_total_do_not_complete(self):
        for name, counts, issue_code in (
            ("unknown", [None], "TOTAL_UNAVAILABLE"),
            ("changed", [2, 1], "LIST_CHANGED"),
        ):
            with self.subTest(name=name):
                self.adapter.return_value = iter([
                    *(ListMetadata(expected_count=count) for count in counts),
                    ListItem(OLD),
                    ListMetadata(expected_count=counts[-1], end_reached=True),
                ])
                result = capture_list(
                    LIST, output=self.folder / f"{name}.json", places_path=self.places,
                )
                snapshot = read_json(result)
                self.assertFalse(snapshot["completed"])
                self.assertIn(issue_code, {issue["code"] for issue in snapshot["issues"]})

    def test_list_changed_keeps_only_detailed_issue(self):
        message = "清單總數於執行期間改變：開始 44 筆，結束 45 筆"
        self.adapter.return_value = iter([
            ListMetadata(expected_count=44),
            ListItem(OLD),
            ListMetadata(expected_count=45, issues=(CrawlIssue("LIST_CHANGED", message),)),
        ])
        result = capture_list(
            LIST, output=self.folder / "changed-detail.json", places_path=self.places,
        )
        issues = read_json(result)["issues"]
        changed = [issue for issue in issues if issue["code"] == "LIST_CHANGED"]
        self.assertEqual(changed, [{"code": "LIST_CHANGED", "message": message}])

    def test_any_unknown_total_prevents_completion_even_if_it_recovers(self):
        for index, counts in enumerate(((2, None), (None, 2), (2, None, 2), (None, None))):
            with self.subTest(counts=counts):
                self.adapter.return_value = iter([
                    ListMetadata(name="Favorites", expected_count=counts[0]),
                    ListItem(OLD),
                    ListItem(NEW),
                    *(ListMetadata(name="Favorites", expected_count=count,
                                   end_reached=position == len(counts) - 1)
                      for position, count in enumerate(counts[1:], 1)),
                ])
                output = self.folder / f"unknown-{index}.json"
                result = capture_list(LIST, output=output, places_path=self.places)
                snapshot = read_json(result)
                self.assertEqual(result, output.with_suffix(".partial.json"))
                self.assertFalse(output.exists())
                self.assertEqual(snapshot["status"], "partial")
                self.assertFalse(snapshot["completed"])
                self.assertEqual(snapshot["succeeded_count"], 2)
                self.assertEqual(snapshot["expected_count"], counts[-1])
                self.assertEqual(
                    [issue["code"] for issue in snapshot["issues"]],
                    ["TOTAL_UNAVAILABLE"],
                )

    def test_list_changed_fallback_uses_detailed_message(self):
        self.adapter.return_value = iter([
            ListMetadata(expected_count=44),
            ListItem(OLD),
            ListMetadata(expected_count=45),
        ])
        result = capture_list(
            LIST, output=self.folder / "changed-fallback.json", places_path=self.places,
        )
        changed = [issue for issue in read_json(result)["issues"]
                   if issue["code"] == "LIST_CHANGED"]
        self.assertEqual(changed, [{
            "code": "LIST_CHANGED",
            "message": "清單總數於執行期間改變：開始 44 筆，結束 45 筆",
        }])
