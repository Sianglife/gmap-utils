"""Offline tests for CLI environment loading."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
