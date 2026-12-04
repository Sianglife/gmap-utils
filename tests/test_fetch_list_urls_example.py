import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples.fetch_list_urls import main
from gmap_utils.selenium_list_crawler import ListItem, ListMetadata


class FetchListUrlsExampleTests(unittest.TestCase):
    def run_example(self, expected, actual, end_reached):
        events = [
            ListMetadata(expected_count=expected),
            *(ListItem(url=f"https://example.com/{index}") for index in range(actual)),
            ListMetadata(expected_count=expected, end_reached=end_reached),
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "urls.txt"
            with (
                patch("sys.argv", ["example", "https://example.com/list", "--output", str(output)]),
                patch("examples.fetch_list_urls.fetch_list_urls", return_value=(event for event in events)),
                redirect_stdout(io.StringIO()) as summary,
            ):
                status = main()
            self.assertEqual(len(output.read_text(encoding="utf-8").splitlines()), actual)
            return status, summary.getvalue()

    def test_partial_list_reports_count_mismatch_and_incomplete_loading(self):
        status, summary = self.run_example(44, 20, False)
        self.assertEqual(status, 1)
        self.assertIn("COUNT_MISMATCH", summary)
        self.assertIn("44", summary)
        self.assertIn("20", summary)
        self.assertIn("LOAD_INCOMPLETE", summary)

    def test_matching_count_still_requires_confirmed_end(self):
        status, summary = self.run_example(20, 20, False)
        self.assertEqual(status, 1)
        self.assertNotIn("COUNT_MISMATCH", summary)
        self.assertIn("LOAD_INCOMPLETE", summary)

    def test_unknown_total_reports_error(self):
        status, summary = self.run_example(None, 20, False)
        self.assertEqual(status, 1)
        self.assertIn("TOTAL_UNAVAILABLE", summary)

    def test_complete_and_verified_empty_lists_succeed(self):
        for count in (0, 20):
            with self.subTest(count=count):
                status, summary = self.run_example(count, count, True)
                self.assertEqual(status, 0)
                self.assertNotIn("COUNT_MISMATCH", summary)
                self.assertNotIn("LOAD_INCOMPLETE", summary)
