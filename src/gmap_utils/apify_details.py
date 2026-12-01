"""Fetch Google Maps place details and comments through Apify."""

from typing import Any


def fetch_place_details(map_urls: list[str]) -> list[dict[str, Any]]:
    """Fetch closure status, opening hours, scores, review counts, and reviews.

    Planned fields: permanentlyClosed, temporarilyClosed, openingHours,
    totalScore, reviewsCount, and reviews.
    """
    raise NotImplementedError("Apify detail and comment fetching is not implemented yet.")
