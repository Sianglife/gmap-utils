"""Offline tests for Apify integration boundaries."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gmap_utils.apify_details import fetch_place_details


class FetchPlaceDetailsTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("gmap_utils.apify_details.ApifyClient")
        self.client_class = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = self.client_class.return_value
        self.client.actor.return_value.call.return_value = {
            "id": "run-1",
            "status": "SUCCEEDED",
            "defaultDatasetId": "dataset-1",
        }
        self.url = "https://www.google.com/maps/place/example"

    def test_fetches_complete_dataset_and_preserves_records(self):
        records = [
            {"placeId": "one", "permanentlyClosed": True, "reviews": []},
            {"placeId": "two", "totalScore": 4.5, "reviewsCount": 123},
        ]
        self.client.dataset.return_value.iterate_items.return_value = iter(records)
        with patch.dict(os.environ, {"APIFY_TOKEN": "env-token"}):
            result = fetch_place_details([self.url, self.url], language="zh-TW")
        self.assertEqual(result, records)
        self.client_class.assert_called_once_with(token="env-token")
        self.client.actor.assert_called_once_with("compass/crawler-google-places")
        self.client.actor.return_value.call.assert_called_once_with(
            run_input={
                "startUrls": [{"url": self.url}],
                "scrapePlaceDetailPage": True,
                "skipClosedPlaces": False,
                "maxReviews": 70,
                "reviewsSort": "newest",
                "language": "zh-TW",
            }
        )
        self.client.dataset.assert_called_once_with("dataset-1")

    def test_explicit_token_overrides_environment_and_reviews_can_be_disabled(self):
        with patch.dict(os.environ, {"APIFY_TOKEN": "env-token"}):
            fetch_place_details([self.url], token="explicit-token", max_reviews=0)
        self.client_class.assert_called_once_with(token="explicit-token")
        run_input = self.client.actor.return_value.call.call_args.kwargs["run_input"]
        self.assertEqual(run_input["maxReviews"], 0)

    def test_typed_run_response_from_client_v3(self):
        self.client.actor.return_value.call.return_value = SimpleNamespace(
            id="run-1", status="SUCCEEDED", default_dataset_id="dataset-1"
        )
        self.client.dataset.return_value.iterate_items.return_value = iter([])
        self.assertEqual(fetch_place_details([self.url], token="token"), [])
        self.client.dataset.assert_called_once_with("dataset-1")

    def test_run_finished_time_is_provenance_without_changing_raw_records(self):
        self.client.actor.return_value.call.return_value['finishedAt'] = '2026-12-04T00:00:00Z'
        raw = {'reviews': [{'reviewId': 'one', 'publishedAtDate': '2020-01-01'}]}
        self.client.dataset.return_value.iterate_items.return_value = iter([raw])
        result = fetch_place_details([self.url], token='token')
        self.assertEqual(result, [raw])
        self.assertEqual(result.fetched_at, '2026-12-04T00:00:00Z')
        self.assertNotIn('fetchedAt', raw)

    def test_empty_input_does_not_start_run(self):
        self.assertEqual(fetch_place_details([]), [])
        self.client_class.assert_not_called()

    def test_missing_token_does_not_start_run(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "APIFY_TOKEN"):
                fetch_place_details([self.url])
        self.client_class.assert_not_called()

    def test_invalid_input_does_not_start_run(self):
        cases = [
            {"map_urls": self.url},
            {"map_urls": [""]},
            {"map_urls": [None]},
            {"map_urls": ["file:///tmp/place"]},
            {"map_urls": [self.url], "max_reviews": -1},
            {"map_urls": [self.url], "max_reviews": True},
            {"map_urls": [self.url], "language": " "},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                fetch_place_details(**kwargs, token="token")
        self.client_class.assert_not_called()

    def test_unsuccessful_runs_do_not_return_partial_data(self):
        for status in ("FAILED", "TIMED-OUT", "ABORTED", "RUNNING", None):
            self.client.actor.return_value.call.return_value = (
                {"id": "run-1", "status": status} if status else None
            )
            with self.subTest(status=status), self.assertRaises(RuntimeError):
                fetch_place_details([self.url], token="token")
        self.client.dataset.assert_not_called()

    def test_missing_dataset_raises(self):
        self.client.actor.return_value.call.return_value = {"status": "SUCCEEDED"}
        with self.assertRaisesRegex(RuntimeError, "dataset"):
            fetch_place_details([self.url], token="token")

    def test_api_errors_propagate_without_retrying_run(self):
        self.client.actor.return_value.call.side_effect = ConnectionError("offline")
        with self.assertRaises(ConnectionError):
            fetch_place_details([self.url], token="token")
        self.client.actor.return_value.call.assert_called_once()
        self.client.dataset.assert_not_called()


if __name__ == "__main__":
    unittest.main()
