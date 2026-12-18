"""Offline tests for CLI environment loading."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from main import main


class MainEnvironmentTests(unittest.TestCase):
    def run_enrich(self, *, encoding=None, environment_token=None):
        observed = []

        def enrich(*args, **kwargs):
            observed.append(os.environ.get("APIFY_TOKEN"))
            return {"succeeded": 0, "skipped": 0, "failed": 0, "errors": []}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if encoding is not None:
                (root / ".env").write_text("APIFY_TOKEN=file-token\n", encoding=encoding)
            environment = {} if environment_token is None else {"APIFY_TOKEN": environment_token}
            with (
                patch("main.__file__", str(root / "main.py")),
                patch.dict(os.environ, environment, clear=True),
                patch("main.enrich_snapshot", side_effect=enrich) as fetch,
                redirect_stdout(io.StringIO()),
            ):
                status = main(["enrich", "snapshot.json"])
            fetch.assert_called_once()
        self.assertEqual(status, 0)
        return observed

    def test_loads_project_env_independently_of_working_directory(self):
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                self.assertEqual(self.run_enrich(encoding=encoding), ["file-token"])

    def test_existing_environment_variable_takes_priority(self):
        self.assertEqual(
            self.run_enrich(encoding="utf-8", environment_token="environment-token"),
            ["environment-token"],
        )

    def test_missing_env_file_does_not_prevent_cli_execution(self):
        self.assertEqual(self.run_enrich(), [None])


class MainAllTests(unittest.TestCase):
    def run_all(self, *options, snapshot=None, report=None, capture_error=None):
        if snapshot is None:
            snapshot = {"status": "completed", "completed": True}
        if report is None:
            report = {"succeeded": 1, "skipped": 0, "failed": 0, "errors": []}
        with (
            patch("main.load_dotenv"),
            patch("main.capture_list", return_value=Path("generated-list.json"),
                  side_effect=capture_error) as capture,
            patch("main.read_json", return_value=snapshot),
            patch("main.enrich_snapshot", return_value=report) as enrich,
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            operations = Mock()
            operations.attach_mock(capture, "capture")
            operations.attach_mock(enrich, "enrich")
            status = main(["all", "https://example.com/list", *options])
        return status, stdout.getvalue(), stderr.getvalue(), capture, enrich, operations

    def test_all_captures_then_enriches_returned_snapshot_with_defaults(self):
        status, stdout, _, capture, enrich, operations = self.run_all()
        self.assertEqual(status, 0)
        self.assertEqual(operations.mock_calls, [
            call.capture("https://example.com/list", output=None, places_path=Path("places.json"),
                         list_id=None, headless=False, resume=False),
            call.enrich(Path("generated-list.json"), places_path=Path("places.json"),
                        max_reviews=70, language="en", richDetail=False),
        ])
        self.assertIn("completed: generated-list.json", stdout)
        self.assertIn('"succeeded": 1', stdout)

    def test_all_forwards_capture_and_enrichment_options_including_rich_detail_aliases(self):
        for flag in ("--richDetail", "--rich-detail"):
            with self.subTest(flag=flag):
                status, _, _, capture, enrich, _ = self.run_all(
                    "-o", "chosen.json", "--places", "shared.json", "--list-id", "list-1",
                    "--headless", "--max-reviews", "0", "--language", "zh-TW", flag,
                )
                self.assertEqual(status, 0)
                capture.assert_called_once_with(
                    "https://example.com/list", output=Path("chosen.json"),
                    places_path=Path("shared.json"), list_id="list-1", headless=True, resume=False,
                )
                enrich.assert_called_once_with(
                    Path("generated-list.json"), places_path=Path("shared.json"),
                    max_reviews=0, language="zh-TW", richDetail=True,
                )

    def test_all_does_not_enrich_incomplete_or_interrupted_captures(self):
        for state, expected_status in (("partial", 1), ("failed", 1), ("interrupted", 130)):
            with self.subTest(state=state):
                status, stdout, _, _, enrich, _ = self.run_all(
                    snapshot={"status": state, "completed": False},
                )
                self.assertEqual(status, expected_status)
                self.assertIn(state, stdout)
                enrich.assert_not_called()

    def test_all_reports_enrichment_failure(self):
        status, stdout, _, capture, enrich, _ = self.run_all(report={
            "succeeded": 0, "skipped": 0, "failed": 1,
            "errors": [{"googleMapsUrl": "https://example.com/place", "message": "failed"}],
        })
        self.assertEqual(status, 1)
        capture.assert_called_once()
        enrich.assert_called_once()
        self.assertIn('"failed": 1', stdout)

    def test_all_forwards_resume_with_original_output_path(self):
        status, _, _, capture, enrich, _ = self.run_all('--resume', '-o', 'list.partial.json')
        self.assertEqual(status, 0)
        self.assertTrue(capture.call_args.kwargs['resume'])
        self.assertEqual(capture.call_args.kwargs['output'], Path('list.partial.json'))
        self.assertEqual(enrich.call_args.args[0], Path('generated-list.json'))

    def test_all_does_not_enrich_after_capture_exception(self):
        status, _, stderr, _, enrich, _ = self.run_all(capture_error=OSError("write failed"))
        self.assertEqual(status, 1)
        self.assertIn("write failed", stderr)
        enrich.assert_not_called()

    def test_all_can_enrich_a_verified_empty_capture(self):
        status, _, _, _, enrich, _ = self.run_all(
            report={"succeeded": 0, "skipped": 0, "failed": 0, "errors": []},
        )
        self.assertEqual(status, 0)
        enrich.assert_called_once()
