import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples.fetch_list_urls import main
from gmap_utils.selenium_list_crawler import ListItem, ListMetadata


class FetchListUrlsExampleTests(unittest.TestCase):
    def run_example(
        self, expected, actual, end_reached, *, name="Favorites", warnings=(),
        metadata_counts=None,
    ):
        counts = metadata_counts if metadata_counts is not None else (expected, expected)
        events = [
            ListMetadata(name=name, expected_count=counts[0], warnings=warnings),
            *(ListItem(url=f"https://example.com/{index}") for index in range(actual)),
            *(ListMetadata(name=name, expected_count=count, warnings=warnings,
                           end_reached=end_reached and index == len(counts) - 1)
              for index, count in enumerate(counts[1:], 1)),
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

    def test_prints_list_name_at_end_of_summary(self):
        status, summary = self.run_example(2, 2, True, name="我的收藏")
        self.assertEqual(status, 0)
        self.assertEqual(summary.splitlines()[-1], "清單名稱：我的收藏")

    def test_missing_name_prints_unknown_and_warning_once_without_failing(self):
        warning = "清單名稱讀取失敗（已嘗試 2 次）：TimeoutException: name not ready"
        status, summary = self.run_example(2, 2, True, name=None, warnings=(warning,))
        self.assertEqual(status, 0)
        self.assertEqual(summary.splitlines()[-1], "清單名稱：未知")
        self.assertIn("警告內容：", summary)
        self.assertEqual(summary.count(warning), 1)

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

    def test_any_unknown_total_reports_error_even_if_later_counts_match(self):
        for actual, counts in (
            (2, (2, None)),
            (2, (None, 2)),
            (2, (2, None, 2)),
            (2, (None, None)),
            (0, (0, None, 0)),
        ):
            with self.subTest(counts=counts):
                status, summary = self.run_example(
                    actual, actual, True, metadata_counts=counts,
                )
                self.assertEqual(status, 1)
                self.assertEqual(summary.count("TOTAL_UNAVAILABLE"), 1)
                self.assertNotIn("COUNT_MISMATCH", summary)
                self.assertNotIn("LOAD_INCOMPLETE", summary)
                final_count = counts[-1] if counts[-1] is not None else "未知"
                self.assertIn(f"預期數量：{final_count}", summary)

    def test_complete_and_verified_empty_lists_succeed(self):
        for count in (0, 20):
            with self.subTest(count=count):
                status, summary = self.run_example(count, count, True)
                self.assertEqual(status, 0)
                self.assertNotIn("COUNT_MISMATCH", summary)
                self.assertNotIn("LOAD_INCOMPLETE", summary)
