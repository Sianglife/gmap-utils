"""Offline batch, billing-boundary, mapping and recovery contract tests."""

import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from threading import Event, Lock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import create_autospec, patch

from apify_client import ApifyClient

from gmap_utils.apify_details import ACTOR, ACTOR_ID
from gmap_utils.personal_list_crawler import enrich_snapshot
from gmap_utils.place_store import PlaceStore, file_lock, read_json, write_json
from main import main

A = "https://www.google.com/maps/place/a"
B = "https://www.google.com/maps/place/b"
C = "https://www.google.com/maps/place/c"


def result(url, place_id=None, **fields):
    return {"inputStartUrl": url, "placeId": place_id or url[-1], **fields}


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.snapshot = self.root / "list.json"
        self.places = self.root / "places.json"
        self.state = self.root / "list.json.apify.json"
        self.store = PlaceStore(self.places)
        self.make_snapshot(A, B, A)
        patcher = patch("gmap_utils.apify_details.ApifyClient")
        self.constructor = patcher.start()
        self.addCleanup(patcher.stop)
        environment = patch.dict(os.environ, {"APIFY_TOKEN": "test-only"})
        environment.start()
        self.addCleanup(environment.stop)
        self.client = self.constructor.return_value
        self.remote = {"id": "run-1", "status": "SUCCEEDED", "actId": ACTOR_ID,
                       "defaultDatasetId": "data-1", "defaultKeyValueStoreId": "kv-1"}
        self.client.actor.return_value.start.return_value = self.remote.copy()
        self.client.run.return_value.get.side_effect = lambda **kw: self.remote.copy()
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([
            result(B), result(A),
        ])
        polling = patch("gmap_utils.batch_enrichment.sleep")
        polling.start()
        self.addCleanup(polling.stop)
        silence = redirect_stderr(io.StringIO())
        silence.__enter__()
        self.addCleanup(silence.__exit__, None, None, None)

    def make_snapshot(self, *urls):
        write_json(self.snapshot, {"status": "completed", "completed": True,
                                  "items": [{"googleMapsUrl": url} for url in urls]})

    def enrich(self, **kwargs):
        return enrich_snapshot(self.snapshot, places_path=self.places, **kwargs)

    def input_urls(self):
        return [item["url"] for item in
                self.client.actor.return_value.start.call_args.kwargs["run_input"]["startUrls"]]

    def assert_counts(self, report, succeeded, skipped, failed):
        self.assertEqual([report[k] for k in ("succeeded", "skipped", "failed")],
                         [succeeded, skipped, failed])

    def test_one_start_for_distinct_urls_and_out_of_order_mapping(self):
        before = self.snapshot.read_bytes()
        report = self.enrich()
        self.assert_counts(report, 2, 0, 0)
        self.assertEqual(report["status"], "completed")
        self.constructor.assert_called_once_with(token="test-only", max_retries=0)
        self.client.actor.assert_called_once_with(ACTOR)
        self.client.actor.return_value.start.assert_called_once()
        self.assertEqual(self.input_urls(), [A, B])
        self.assertEqual(
            self.client.actor.return_value.start.call_args.kwargs["run_input"]["maxReviews"], 70,
        )
        self.assertEqual(self.store.lookup(A)["placeId"], "a")
        self.assertEqual(self.store.lookup(B)["placeId"], "b")
        self.assertEqual(before, self.snapshot.read_bytes())
        self.assertEqual(read_json(self.state)["runId"], "run-1")

    def test_cached_alias_skipped_and_placeholder_fetched_then_all_skip_without_token(self):
        self.store.save_details(A, [result(A, "shared")])
        self.store.save_details(C, [result(C, "shared")])
        self.store.remember(B)
        self.make_snapshot(C, B, C)
        cached = self.store.lookup(C)
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(B)])
        self.assert_counts(self.enrich(), 1, 1, 0)
        self.assertEqual(self.input_urls(), [B])
        self.assertEqual(self.store.lookup(C), cached)
        self.constructor.reset_mock()
        with patch.dict(os.environ, {}, clear=True):
            self.assert_counts(self.enrich(), 0, 2, 0)
        self.constructor.assert_not_called()

    def test_unknown_urls_fetch_once_then_reuse(self):
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.assert_counts(self.enrich(), 0, 2, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_missing_null_empty_and_non_dictionary_details_are_not_cache(self):
        for name, details in [("missing", ...), ("null", None), ("empty", {}), ("list", [])]:
            with self.subTest(name=name):
                self.snapshot = self.root / (name + ".json")
                self.make_snapshot(A)
                place = {"urls": [A], "placeId": "a"}
                if details is not ...:
                    place["details"] = details
                write_json(self.places, {"places": {A: place}, "listIds": []})
                self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A)])
                self.assert_counts(self.enrich(), 1, 0, 0)
                self.assert_counts(self.enrich(), 0, 1, 0)
                self.assertEqual(self.store.lookup(A)["details"], result(A))

    def test_changed_review_limit_and_language_reuse_successful_cache(self):
        self.enrich()
        self.constructor.reset_mock()
        for limit, lang in [(500, "en"), (100, "zh-TW"), (500, "zh-TW")]:
            self.assert_counts(self.enrich(max_reviews=limit, language=lang), 0, 2, 0)
        self.constructor.assert_not_called()

    def test_successful_rich_detail_repeats_as_a_new_batch(self):
        self.enrich()
        for _ in range(2):
            self.assert_counts(self.enrich(richDetail=True), 2, 0, 0)
        self.assertEqual(self.client.actor.return_value.start.call_count, 3)
        archives = [p for p in self.root.glob('*.apify.*.json') if 'diagnostics' not in p.name]
        self.assertEqual(len(archives), 2)

    def test_aliases_conflicts_and_newest_versions_are_preserved(self):
        self.make_snapshot(A, B, C)
        records = [result(A, "same", scrapedAt="2026-12-02T00:00:00Z", title="new"),
                   result(B, "one"), result(B, "two"),
                   result(C, "same", scrapedAt="2026-12-01T00:00:00Z", title="old")]
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter(records)
        report = self.enrich()
        self.assert_counts(report, 2, 0, 1)
        self.assertEqual(report["errors"][0]["googleMapsUrl"], B)
        self.assertEqual(self.store.lookup(A), self.store.lookup(C))
        self.assertEqual(self.store.lookup(A)["details"]["title"], "new")
        self.assertIsNone(self.store.lookup(B))

    def test_unmatched_records_are_diagnostic_only_even_for_one_url(self):
        self.make_snapshot(A)
        cached = result(A, title="cached")
        self.store.save_details(A, [cached])
        records = [{"placeId": "a", "url": A}, result(B),
                   {"inputStartUrl": [A], "placeId": "a"}]
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter(records)
        report = self.enrich(richDetail=True)
        self.assert_counts(report, 0, 0, 1)
        self.assertEqual(self.store.lookup(A)["details"], cached)
        self.assertEqual(read_json(Path(report["diagnosticsPath"]))["unmatchedRecords"], records)
        self.assertEqual(report["unmatched"], 3)

    def test_mixed_empty_and_valid_records(self):
        records = [{}, result(B), None, [], result(A), {}]
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter(records)
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.assertEqual(self.store.lookup(A)["details"], result(A))
        self.assertEqual(records, [{}, result(B), None, [], result(A), {}])

    def test_partial_keeps_cache_and_never_starts_again_implicitly(self):
        self.store.save_details(A, [result(A, title="cached")])
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([{}, result(B)])
        for _ in range(2):
            report = self.enrich(richDetail=True)
            self.assert_counts(report, 1, 0, 1)
            self.assertEqual(report["status"], "partial")
        self.assertEqual(self.store.lookup(A)["details"]["title"], "cached")
        self.client.actor.return_value.start.assert_called_once()

    def test_failed_aborted_timed_out_runs_salvage_results_without_restarting(self):
        for status in ["FAILED", "ABORTED", "TIMED-OUT"]:
            with self.subTest(status=status):
                self.snapshot = self.root / (status + ".json")
                self.make_snapshot(A, B)
                self.remote["status"] = status
                self.client.actor.return_value.start.return_value = self.remote.copy()
                self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A)])
                self.assertEqual(self.enrich(richDetail=True)["status"], "partial")
                count = self.client.actor.return_value.start.call_count
                self.assert_counts(self.enrich(richDetail=True), 1, 0, 1)
                self.assertEqual(self.client.actor.return_value.start.call_count, count)

    def test_explicit_new_run_retries_only_uncached_urls_and_archives_old_run(self):
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A)])
        self.enrich()
        self.remote["id"] = "run-2"
        self.client.actor.return_value.start.return_value = self.remote.copy()
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(B)])
        report = self.enrich(new_run=True)
        self.assert_counts(report, 1, 1, 0)
        self.assertEqual(report["runId"], "run-2")
        self.assertEqual(self.input_urls(), [B])
        archives = [p for p in self.root.glob("*.apify.*.json") if "diagnostics" not in p.name]
        self.assertEqual(read_json(archives[0])["runId"], "run-1")

    def test_polling_uses_the_actual_installed_sdk_run_interface(self):
        # Run this test under v2 and v3: autospec rejects unsupported wait kwargs.
        real_run = ApifyClient(token="unused", max_retries=0).run("run-1")
        run_client = create_autospec(type(real_run), instance=True)
        self.client.run.return_value = run_client
        self.client.actor.return_value.start.return_value["status"] = "RUNNING"
        run_client.get.side_effect = [{**self.remote, "status": "RUNNING"}, self.remote]
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.assertEqual(run_client.get.call_count, 2)
        run_client.get.assert_called_with()

    def test_interrupt_wait_then_resume_same_run(self):
        self.client.actor.return_value.start.return_value["status"] = "RUNNING"
        self.client.run.return_value.get.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.enrich()
        self.assertEqual(read_json(self.state)["runId"], "run-1")
        self.client.run.return_value.get.side_effect = lambda **kw: self.remote.copy()
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.client.actor.return_value.start.assert_called_once()
        self.client.run.return_value.abort.assert_not_called()

    def test_interrupt_saving_then_resume_ignores_new_cache_for_original_batch(self):
        original = PlaceStore.save_details
        seen = []
        def save(store, url, records):
            seen.append(url)
            if url == B:
                raise KeyboardInterrupt
            return original(store, url, records)
        with patch.object(PlaceStore, "save_details", new=save):
            with self.assertRaises(KeyboardInterrupt):
                self.enrich()
        self.assertIsNotNone(self.store.lookup(A))
        self.assertIsNone(self.store.lookup(B))
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_rich_detail_interrupt_resumes_instead_of_refreshing(self):
        self.client.dataset.return_value.iterate_items.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.enrich(richDetail=True)
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A), result(B)])
        self.assert_counts(self.enrich(richDetail=True), 2, 0, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_partial_dataset_read_does_not_commit_incomplete_groups(self):
        def broken():
            yield result(A, "one")
            raise ConnectionError("paging failed")
        self.client.dataset.return_value.iterate_items.side_effect = broken
        with self.assertRaises(ConnectionError):
            self.enrich()
        self.assertFalse(self.places.exists())
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([
            result(A, "one"), result(A, "two"), result(B),
        ])
        self.assert_counts(self.enrich(), 1, 0, 1)
        self.assertIsNone(self.store.lookup(A))
        self.client.actor.return_value.start.assert_called_once()

    def test_local_save_error_does_not_stop_other_urls_and_is_retryable_without_new_run(self):
        original = PlaceStore.save_details
        def fail_a(store, url, records):
            if url == A:
                raise OSError("disk full")
            return original(store, url, records)
        with patch.object(PlaceStore, "save_details", new=fail_a):
            self.assert_counts(self.enrich(), 1, 0, 1)
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_start_journal_exists_before_post_and_ambiguous_start_is_not_retried(self):
        def lost_response(**kwargs):
            self.assertEqual(read_json(self.state)["phase"], "starting")
            self.assertEqual(read_json(self.state)["urls"], [A, B])
            raise ConnectionError("response lost")
        self.client.actor.return_value.start.side_effect = lost_response
        with self.assertRaisesRegex(RuntimeError, "outcome unknown"):
            self.enrich()
        for opts in [{}, {"new_run": True}]:
            with self.assertRaisesRegex(ValueError, "outcome unknown"):
                self.enrich(**opts)
        self.client.actor.return_value.start.assert_called_once()

    def make_ambiguous_start(self):
        self.client.actor.return_value.start.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.enrich()
        self.client.actor.return_value.start.side_effect = None
        self.client.key_value_store.return_value.get_record.return_value = {
            "value": read_json(self.state)["input"],
        }

    def test_manual_run_recovery_verifies_actor_and_input_without_paid_start(self):
        self.make_ambiguous_start()
        self.assert_counts(self.enrich(run_id="run-1"), 2, 0, 0)
        self.client.key_value_store.assert_called_with("kv-1")
        self.client.key_value_store.return_value.get_record.assert_called_with("INPUT")
        self.client.actor.return_value.start.assert_called_once()

    def test_manual_recovery_rejects_wrong_actor_input_and_run_id(self):
        self.make_ambiguous_start()
        before = self.state.read_bytes()
        self.remote["actId"] = "other"
        with self.assertRaisesRegex(ValueError, "actor"):
            self.enrich(run_id="run-1")
        self.remote["actId"] = ACTOR_ID
        self.client.key_value_store.return_value.get_record.return_value = {"value": {}}
        with self.assertRaisesRegex(ValueError, "INPUT"):
            self.enrich(run_id="run-1")
        self.assertEqual(self.state.read_bytes(), before)
        self.client.key_value_store.return_value.get_record.return_value = {"value": read_json(self.state)["input"]}
        with self.assertRaisesRegex(ValueError, "unexpected run ID"):
            self.enrich(run_id="other-id")
        self.assertEqual(self.state.read_bytes(), before)

    def test_resume_rejects_changed_options_places_and_snapshot_contents(self):
        self.client.dataset.return_value.iterate_items.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.enrich()
        before = self.state.read_bytes()
        for opts in [{"max_reviews": 500}, {"language": "zh-TW"}, {"richDetail": True}]:
            with self.subTest(opts=opts), self.assertRaisesRegex(ValueError, "settings differ"):
                self.enrich(**opts)
        with self.assertRaisesRegex(ValueError, "settings differ"):
            enrich_snapshot(self.snapshot, places_path=self.root / 'different.json')
        self.make_snapshot(A, B, C)
        with self.assertRaisesRegex(ValueError, "settings differ"):
            self.enrich()
        self.assertEqual(self.state.read_bytes(), before)
        self.client.actor.return_value.start.assert_called_once()

    def test_new_run_can_use_new_parameters_after_known_failure(self):
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([])
        self.enrich()
        self.enrich(new_run=True, language="zh-TW", max_reviews=0)
        run_input = self.client.actor.return_value.start.call_args.kwargs["run_input"]
        self.assertEqual((run_input["language"], run_input["maxReviews"]), ("zh-TW", 0))
        self.assertEqual(self.client.actor.return_value.start.call_count, 2)

    def test_missing_dataset_or_remote_read_error_preserves_known_run(self):
        self.client.actor.return_value.start.return_value.pop("defaultDatasetId")
        with self.assertRaisesRegex(ValueError, "dataset ID"):
            self.enrich()
        self.assertEqual(read_json(self.state)["runId"], "run-1")
        self.client.run.return_value.get.side_effect = ConnectionError("offline")
        with self.assertRaises(ConnectionError):
            self.enrich()
        self.client.run.return_value.get.side_effect = lambda **kw: self.remote.copy()
        self.assert_counts(self.enrich(), 2, 0, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_concurrent_enrichments_share_one_paid_start(self):
        started, release, second_attempt = Event(), Event(), Event()
        counter_lock = Lock()
        attempts = 0

        @contextmanager
        def observed_lock(path):
            nonlocal attempts
            with counter_lock:
                attempts += 1
                if attempts == 2:
                    second_attempt.set()
            with file_lock(path):
                yield

        def start(**kwargs):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test did not release start")
            return self.remote.copy()

        self.client.actor.return_value.start.side_effect = start
        with patch("gmap_utils.batch_enrichment.file_lock", observed_lock), ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.enrich)
            try:
                self.assertTrue(started.wait(5))
                second = pool.submit(self.enrich)
                self.assertTrue(second_attempt.wait(5))
            finally:
                release.set()
            self.assert_counts(first.result(timeout=5), 2, 0, 0)
            self.assert_counts(second.result(timeout=5), 0, 2, 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_journal_write_failure_before_post_never_starts_run(self):
        with patch("gmap_utils.batch_enrichment.write_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.enrich()
        self.client.actor.return_value.start.assert_not_called()

    def test_crash_after_post_before_id_is_durable_blocks_automatic_retry(self):
        original = write_json
        def crash(path, state):
            if state.get("runId"):
                raise OSError("lost write after start")
            original(path, state)
        with patch("gmap_utils.batch_enrichment.write_json", side_effect=crash):
            with self.assertRaises(OSError):
                self.enrich()
        self.assertEqual(read_json(self.state)["phase"], "starting")
        with self.assertRaisesRegex(ValueError, "outcome unknown"):
            self.enrich()
        self.client.actor.return_value.start.assert_called_once()

    def test_manual_recovery_rejects_additional_input_instead_of_mixing_requests(self):
        self.make_ambiguous_start()
        expected = read_json(self.state)["input"]
        self.client.key_value_store.return_value.get_record.return_value = {
            "value": {**expected, "searchStringsArray": ["unrelated query"]},
        }
        with self.assertRaisesRegex(ValueError, "INPUT does not match"):
            self.enrich(run_id="run-1")
        self.assertIsNone(read_json(self.state)["runId"])

    def test_unmatched_extra_records_are_partial_even_if_all_input_urls_succeed(self):
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([
            result(A), result(B), {"title": "unknown"},
        ])
        report = self.enrich()
        self.assert_counts(report, 2, 0, 0)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["unmatched"], 1)
        self.enrich()
        self.client.actor.return_value.start.assert_called_once()

    def test_replacement_preserves_old_unmatched_diagnostics(self):
        unknown = {"title": "unmatched"}
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([unknown])
        self.enrich()
        self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A), result(B)])
        self.enrich(new_run=True)
        archives = [p for p in self.root.glob("*.apify.*.json") if "diagnostics" not in p.name]
        archived = read_json(archives[0])
        diagnostic = read_json(Path(archived["report"]["diagnosticsPath"]))
        self.assertEqual(diagnostic["unmatchedRecords"], [unknown])
        self.assertEqual(archived["report"]["statePath"], str(archives[0]))

    def test_cli_network_failure_reports_recovery_journal_without_traceback(self):
        self.client.actor.return_value.start.side_effect = ConnectionError("lost response")
        with patch("main.load_dotenv"), redirect_stderr(io.StringIO()) as stderr:
            code = main(["enrich", str(self.snapshot), "--places", str(self.places)])
        self.assertEqual(code, 1)
        self.assertIn("outcome unknown", stderr.getvalue())
        self.assertIn(str(self.state), stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_typed_v3_run_response(self):
        typed = SimpleNamespace(id="run-1", status="SUCCEEDED", default_dataset_id="data-1")
        self.client.actor.return_value.start.return_value = typed
        self.assert_counts(self.enrich(), 2, 0, 0)

    def test_invalid_input_journal_collisions_and_empty_snapshot_never_start(self):
        for opts in [{"max_reviews": -1}, {"max_reviews": True}, {"language": ""},
                     {"new_run": True, "run_id": "run-1"}, {"run_id": "run-1"}]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.enrich(**opts)
        with self.assertRaises(ValueError):
            enrich_snapshot(self.snapshot, places_path=self.state)
        self.make_snapshot()
        self.assert_counts(self.enrich(), 0, 0, 0)
        self.constructor.assert_not_called()

    def test_corrupt_journal_never_triggers_a_paid_start(self):
        write_json(self.state, {"version": 99})
        with self.assertRaisesRegex(ValueError, "Invalid recovery journal"):
            self.enrich()
        self.constructor.assert_not_called()

    def test_cli_partial_exit_code_and_recovery_options(self):
        with patch("main.load_dotenv"), redirect_stdout(io.StringIO()) as stdout:
            self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(A)])
            code = main(["enrich", str(self.snapshot), "--places", str(self.places)])
            self.assertEqual(code, 1)
            self.assertIn('"runId": "run-1"', stdout.getvalue())
            self.assertEqual(
                self.client.actor.return_value.start.call_args.kwargs["run_input"]["maxReviews"], 70,
            )
            self.client.dataset.return_value.iterate_items.side_effect = lambda: iter([result(B)])
            code = main(["enrich", str(self.snapshot), "--places", str(self.places), "--new-run"])
            self.assertEqual(code, 0)
            self.assertEqual(self.input_urls(), [B])

    def test_cli_interrupt_exit_and_manual_run_recovery(self):
        self.client.actor.return_value.start.side_effect = KeyboardInterrupt
        with patch("main.load_dotenv"), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["enrich", str(self.snapshot), "--places", str(self.places)]), 130)
            self.client.key_value_store.return_value.get_record.return_value = {"value": read_json(self.state)["input"]}
            self.assertEqual(main(["enrich", str(self.snapshot), "--places", str(self.places), "--run-id", "run-1"]), 0)
        self.client.actor.return_value.start.assert_called_once()

    def test_cli_rich_detail_aliases(self):
        with patch("main.load_dotenv"), redirect_stdout(io.StringIO()):
            for flag in ["--richDetail", "--rich-detail"]:
                self.assertEqual(main(["enrich", str(self.snapshot), "--places", str(self.places), flag]), 0)
        self.assertEqual(self.client.actor.return_value.start.call_count, 2)


if __name__ == "__main__":
    unittest.main()
