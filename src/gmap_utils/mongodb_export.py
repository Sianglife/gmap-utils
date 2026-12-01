"""Export crawled Google Maps place data to MongoDB."""

from typing import Any


def export_places(places: list[dict[str, Any]]) -> None:
    """Store the collected place details and comments in MongoDB."""
    raise NotImplementedError("MongoDB export is not implemented yet.")
