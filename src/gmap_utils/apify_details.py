"""Fetch Google Maps place details and comments through Apify."""

import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from apify_client import ApifyClient

APIFY_LANGUAGE_OPTIONS = ("zh-TW", "en")


def normalize_language(language: str) -> str:
    value = language.strip()
    return next((option for option in APIFY_LANGUAGE_OPTIONS if option.casefold() == value.casefold()), value)


class ObservedRecords(list):
    """A list with source observation metadata; raw actor records stay unchanged."""

    def __init__(self, records, fetched_at):
        super().__init__(records)
        self.fetched_at = fetched_at


def fetch_place_details(
    map_urls: list[str],
    *,
    token: str | None = None,
    max_reviews: int = 70,
    language: str = "en",
) -> list[dict[str, Any]]:
    """Fetch closure status, opening hours, scores, review counts, and reviews.

    Run ``compass/crawler-google-places`` for the supplied place URLs. Use
    ``token`` or the ``APIFY_TOKEN`` environment variable for authentication.
    ``max_reviews`` limits reviews per place (default: 70); set it to zero for details only.

    Return complete Apify records, including place identifiers and any available
    permanentlyClosed, temporarilyClosed, openingHours, totalScore, reviewsCount,
    and reviews fields. Results follow dataset order, not input order. Apify may
    split places with more than 5,000 reviews across multiple records.

    Empty input returns an empty list without starting a run. Invalid input or
    missing credentials raises ValueError; unsuccessful runs raise RuntimeError.
    API and dataset errors propagate to the caller. Runs incur Apify charges.
    """
    if not isinstance(map_urls, list):
        raise ValueError("map_urls must be a list of Google Maps place URLs.")
    if not map_urls:
        return []
    if isinstance(max_reviews, bool) or not isinstance(max_reviews, int) or max_reviews < 0:
        raise ValueError("max_reviews must be a non-negative integer.")
    if not isinstance(language, str) or not language.strip():
        raise ValueError("language must be a non-empty language code.")

    urls: list[str] = []
    for url in map_urls:
        if not isinstance(url, str):
            raise ValueError("Each place URL must be an HTTP or HTTPS URL.")
        url = url.strip()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Each place URL must be an HTTP or HTTPS URL.")
        urls.append(url)

    api_token = token if token is not None else os.environ.get("APIFY_TOKEN")
    if not api_token or not api_token.strip():
        raise ValueError("Set APIFY_TOKEN or pass token to fetch_place_details().")

    client = ApifyClient(token=api_token.strip())
    run = client.actor("compass/crawler-google-places").call(
        run_input={
            "startUrls": [{"url": url} for url in dict.fromkeys(urls)],
            "scrapePlaceDetailPage": True,
            "skipClosedPlaces": False,
            "maxReviews": max_reviews,
            "reviewsSort": "newest",
            "language": normalize_language(language),
        }
    )
    # Client v2 returns dictionaries; v3 returns typed response models.
    if isinstance(run, dict):
        status = run.get("status")
        run_id = run.get("id")
        dataset_id = run.get("defaultDatasetId")
    else:
        status = run.status if run is not None else None
        run_id = run.id if run is not None else None
        dataset_id = run.default_dataset_id if run is not None else None
    if status != "SUCCEEDED":
        raise RuntimeError(f"Apify place details run {run_id} did not succeed ({status}).")

    if not dataset_id:
        raise RuntimeError("Apify place details run returned no default dataset ID.")
    finished = run.get("finishedAt") if isinstance(run, dict) else getattr(run, "finished_at", None)
    if isinstance(finished, datetime):
        finished = finished.isoformat()
    return ObservedRecords(
        client.dataset(dataset_id).iterate_items(),
        finished or datetime.now(timezone.utc).isoformat(),
    )
