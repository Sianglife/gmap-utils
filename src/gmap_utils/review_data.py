"""Shared source-time comparison and lossless local review accumulation."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any


def timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc)
        return parsed.replace(microsecond=(parsed.microsecond // 1000) * 1000)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        parsed = parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc)
        return parsed.replace(microsecond=(parsed.microsecond // 1000) * 1000)
    except ValueError:
        return None


def digest(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), default=str).encode()).hexdigest()


def revision(old: dict | None, new: dict, old_time: Any, new_time: Any) -> str:
    """Return insert/update/skip/conflict without treating export time as source time."""
    if old is None:
        return "insert"
    a, b = timestamp(old_time), timestamp(new_time)
    if old == new:
        return "update" if b is not None and (a is None or b > a) else "skip"
    if b is not None and (a is None or b > a):
        return "update"
    if a is not None and (b is None or a > b):
        return "skip"
    return "conflict"


def review_entries(place: dict) -> list[dict]:
    """Read accumulated envelopes and legacy details.reviews without mutation."""
    entries = list(place.get("reviews", []))
    details = place.get("details") or {}
    if isinstance(details, dict):
        for raw in details.get("reviews", []) or []:
            entries.append({"data": raw, "fetchedAt": details.get("scrapedAt")})
    return entries


def accumulate(entries: list[dict]) -> list[dict]:
    """Keep latest identified reviews; preserve unresolved conflicts and missing IDs."""
    selected: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("data"), dict):
            raise ValueError("A review entry must contain a data object.")
        raw = entry["data"]
        review_id = raw.get("reviewId")
        key = "id:" + review_id if isinstance(review_id, str) and review_id else "raw:" + digest(raw)
        previous = selected.get(key)
        decision = revision(previous["data"] if previous else None, raw,
                            previous.get("fetchedAt") if previous else None, entry.get("fetchedAt"))
        if decision in {"insert", "update"}:
            selected[key] = entry
        elif decision == "conflict":
            # Retain paid data locally; export reports the unresolved version conflict.
            selected["conflict:" + digest(entry)] = entry
    return list(selected.values())
