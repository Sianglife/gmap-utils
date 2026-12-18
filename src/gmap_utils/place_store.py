"""Atomic JSON persistence for crawl output and shared place records."""

import json
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .review_data import accumulate, review_entries, timestamp


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    )
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            json.dump(data, temporary, ensure_ascii=False, indent=2, allow_nan=False)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Serialize writers using a sidecar whose lock is released on process exit."""
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def _scraped_at(details: dict[str, Any] | None) -> datetime:
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    value = (details or {}).get("scrapedAt")
    if not isinstance(value, str):
        return oldest
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return oldest
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


class PlaceStore:
    def __init__(self, path: Path):
        self.path = path.resolve()

    def _read_or_empty(self) -> dict[str, Any]:
        try:
            return read_json(self.path)
        except FileNotFoundError:
            return {"listIds": [], "places": {}}

    @contextmanager
    def _edit(self) -> Iterator[dict[str, Any]]:
        with file_lock(self.path):
            store = self._read_or_empty()
            yield store
            write_json(self.path, store)

    def register_list(self, list_id: str, *, existing: bool) -> None:
        with file_lock(self.path):
            store = self._read_or_empty()
            if existing:
                if list_id not in store["listIds"]:
                    raise ValueError(f"Unknown listId: {list_id}")
                return
            store["listIds"].append(list_id)
            write_json(self.path, store)

    def lookup(self, url: str) -> dict[str, Any] | None:
        try:
            places = read_json(self.path)["places"]
        except FileNotFoundError:
            return None
        return next((place for place in places.values() if url in place["urls"]), None)

    def remember(self, url: str) -> str | None:
        return self.remember_many((url,))[url]

    def remember_many(self, urls: Iterable[str]) -> dict[str, str | None]:
        """Resolve existing URLs and register any missing URLs atomically."""
        pending = dict.fromkeys(urls)
        if not pending:
            return {}
        found: dict[str, str | None] = {}
        with file_lock(self.path):
            store = self._read_or_empty()
            places = store["places"]
            for place in places.values():
                for url in place["urls"]:
                    if url in pending:
                        found[url] = place["placeId"]
                        del pending[url]
                if not pending:
                    return found
            for url in pending:
                places[url] = {"urls": [url], "placeId": None, "details": None}
                found[url] = None
            write_json(self.path, store)
        return found

    def save_details(
        self, url: str, records: list[dict[str, Any]], *, observed_at: str | None = None,
    ) -> None:
        observed_at = observed_at or getattr(records, "fetched_at", None)
        records = [record for record in records if isinstance(record, dict) and record]
        if not records:
            raise ValueError("Apify returned no non-empty place records.")
        ids = {record["placeId"] for record in records if record.get("placeId")}
        if len(ids) > 1:
            raise ValueError("Apify returned multiple distinct place IDs for one URL.")
        place_id = next(iter(ids), None)
        latest = max(records, key=_scraped_at)
        with self._edit() as store:
            places = store["places"]
            matched = [
                key for key, place in places.items()
                if url in place["urls"] or (place_id and place["placeId"] == place_id)
            ]
            existing = [places[key] for key in matched]
            known_ids = {place["placeId"] for place in existing if place["placeId"]}
            if place_id and known_ids - {place_id}:
                raise ValueError("The URL already belongs to a different place ID.")

            urls = dict.fromkeys(
                alias for place in existing for alias in place["urls"]
            )
            urls[url] = None
            versions = [
                details for place in existing
                if isinstance(details := place.get("details"), dict) and details
            ]
            details = max([*versions, latest], key=_scraped_at)
            reviews = [entry for place in existing for entry in review_entries(place)]
            for record in records:
                fetched_at = record.get("scrapedAt") if timestamp(record.get("scrapedAt")) else observed_at
                for raw in record.get("reviews", []) or []:
                    reviews.append({"data": raw, "fetchedAt": fetched_at, "sourceUrl": url})
            reviews = accumulate(reviews)
            primary_url = matched[0] if matched else url
            for key in matched:
                del places[key]
            places[primary_url] = {
                "urls": list(urls),
                "placeId": place_id or next(iter(known_ids), None),
                "details": details,
                "reviews": reviews,
            }
