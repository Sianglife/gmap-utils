"""Atomic JSON persistence for crawl output and shared place records."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .review_data import accumulate, review_entries, timestamp


@contextmanager
def _atomic_output(path: Path, *, mode: str, encoding: str | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(
        mode=mode, encoding=encoding, dir=path.parent, delete=False
    )
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            yield temporary
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def write_json(path: Path, data: Any) -> None:
    with _atomic_output(path, mode="w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def write_bytes(path: Path, content: bytes) -> None:
    with _atomic_output(path, mode="wb") as stream:
        stream.write(content)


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

    @contextmanager
    def _edit(self) -> Iterator[dict[str, Any]]:
        with file_lock(self.path):
            try:
                store = read_json(self.path)
            except FileNotFoundError:
                store = {"listIds": [], "places": {}}
            yield store
            write_json(self.path, store)

    def register_list(self, list_id: str, *, existing: bool) -> None:
        with self._edit() as store:
            if existing:
                if list_id not in store["listIds"]:
                    raise ValueError(f"Unknown listId: {list_id}")
            else:
                store["listIds"].append(list_id)

    def ensure_list(self, list_id: str) -> None:
        """Register a list identity recovered from an explicitly selected snapshot."""
        with self._edit() as store:
            if list_id not in store["listIds"]:
                store["listIds"].append(list_id)

    def lookup(self, url: str) -> dict[str, Any] | None:
        try:
            places = read_json(self.path)["places"]
        except FileNotFoundError:
            return None
        return next((place for place in places.values() if url in place["urls"]), None)

    def remember(self, url: str) -> str | None:
        with self._edit() as store:
            places = store["places"]
            for place in places.values():
                if url in place["urls"]:
                    return place["placeId"]
            places[url] = {"urls": [url], "placeId": None, "details": None}
            return None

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
