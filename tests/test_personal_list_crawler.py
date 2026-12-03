import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.place_store import PlaceStore, read_json
from gmap_utils.selenium_list_crawler import ListItem, ListMetadata
from main import main

LIST = "https://maps.app.goo.gl/example"
OLD = "https://www.google.com/maps/place/old"
NEW = "https://www.google.com/maps/place/new"
BAD = "https://www.google.com/maps/place/ambiguous"


class PersonalListCrawlerTests(unittest.TestCase):
    def setUp(self):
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
            *(ListItem(url, note="") for url in urls),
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
            code = main(["enrich", str(original), "--places", str(self.places)])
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

    def test_progress_is_saved_before_browser_continues(self):
        output = self.folder / "result.json"
        partial = self.folder / "result.partial.json"

        def events():
            yield ListMetadata(name="Favorites", expected_count=2)
            yield ListItem(OLD, note="")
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
        self.assertEqual(snapshot["items"][0]["note"], "")
        self.assertIn("ITEM_URL_FAILED", {issue["code"] for issue in snapshot["issues"]})
        with self.assertRaisesRegex(ValueError, "completed snapshot"):
            enrich_snapshot(result, places_path=self.places)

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
