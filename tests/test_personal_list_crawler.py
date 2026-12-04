import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.place_store import PlaceStore, read_json, write_json
from gmap_utils.selenium_list_crawler import CrawlIssue, ListItem, ListMetadata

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
                    result = capture_list(LIST, output=output, places_path=self.places)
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
