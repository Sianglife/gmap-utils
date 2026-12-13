"""Capture personal list snapshots and enrich the shared place store."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from .apify_details import fetch_place_details
from .operation import DEFAULT_MAX_REVIEWS, check_cancelled, operation_control, progress
from .place_store import PlaceStore, file_lock, read_json, write_json
from .selenium_list_crawler import ListItem, ListMetadata, fetch_list_urls


def _valid_url(value: str | None) -> bool:
    if not value:
        return False
    try:
        url = urlsplit(value)
        return url.scheme in {"http", "https"} and bool(url.hostname)
    except ValueError:
        return False


def capture_list(
    list_url: str, *, output: Path | None = None,
    places_path: Path = Path("places.json"), list_id: str | None = None,
    headless: bool = False, cancel_requested=None, on_progress=None,
) -> Path:
    """Capture with optional cooperative controls; default CLI behavior is unchanged."""
    with operation_control(cancel_requested, on_progress):
        return _capture_list(list_url, output=output, places_path=places_path,
                             list_id=list_id, headless=headless)


def _capture_list(
    list_url: str,
    *,
    output: Path | None = None,
    places_path: Path = Path("places.json"),
    list_id: str | None = None,
    headless: bool = False,
) -> Path:
    """Return the formal snapshot path or the preserved partial snapshot path."""
    started = datetime.now(timezone.utc)
    snapshot_id = list_id if list_id is not None else str(uuid4())
    if output is None:
        stamp = started.strftime("%Y%m%dT%H%M%S%fZ")
        output = Path(f"list-{stamp}.json")
    output = output.resolve()
    if output.suffix != ".json" or output.name.endswith(".partial.json"):
        raise ValueError("Choose a .json snapshot path without the .partial.json suffix.")
    partial = output.with_name(f"{output.stem}.partial.json")
    store = PlaceStore(places_path)
    snapshot_paths = {output, partial, output.with_name(output.name + ".lock")}
    store_paths = {store.path, store.path.with_name(store.path.name + ".lock")}
    if snapshot_paths & store_paths:
        raise ValueError("The snapshot and place store must use separate paths.")

    with file_lock(output):
        if output.exists() or partial.exists():
            raise FileExistsError(f"Snapshot or partial output already exists: {output}")
        store.register_list(snapshot_id, existing=list_id is not None)
        snapshot = _capture(list_url, snapshot_id, started, store, partial, headless)
        if snapshot["status"] != "completed":
            return partial
        try:
            write_json(output, snapshot)
        except OSError as error:
            snapshot["issues"].append({"code": "EXPORT_FAILED", "message": str(error)})
            snapshot["status"] = "partial" if snapshot["succeeded_count"] else "failed"
            snapshot["completed"] = False
            write_json(partial, snapshot)
            return partial
        partial.unlink()
        return output


def _capture(
    list_url: str, list_id: str, started: datetime, store: PlaceStore,
    partial: Path, headless: bool,
) -> dict[str, Any]:
    metadata = ListMetadata()
    issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    snapshot: dict[str, Any] = {
        "listId": list_id,
        "sourceUrl": list_url,
        "capturedAt": started.isoformat(),
        "items": items,
        "issues": issues,
        "warnings": warnings,
    }

    def record_unknown_total() -> None:
        if not any(issue["code"] == "TOTAL_UNAVAILABLE" for issue in issues):
            issues.append({"code": "TOTAL_UNAVAILABLE", "message": "List total was unavailable."})

    def checkpoint(status: str) -> None:
        expected = metadata.expected_count
        discovered = succeeded + failed
        snapshot.update(
            status=status,
            completed=status == "completed",
            name=metadata.name,
            expected_count=expected,
            discovered_count=discovered,
            succeeded_count=succeeded,
            failed_count=failed,
            pending_count=0,
            end_reached=metadata.end_reached,
            count_matches=None if expected is None else discovered == succeeded == expected,
            all_urls_resolved=failed == 0,
        )
        if status != "completed":
            write_json(partial, snapshot)
        progress("capture", path=str(partial), status=status, expected=expected,
                 processed=discovered, succeeded=succeeded, failed=failed)

    checkpoint("running")
    terminal_status = None
    try:
        check_cancelled()
        if _valid_url(list_url):
            events = iter(fetch_list_urls(list_url, headless=headless))
            try:
                for event in events:
                    if isinstance(event, ListMetadata):
                        previous_count = metadata.expected_count
                        metadata = event
                        if event.expected_count is None:
                            record_unknown_total()
                        for issue in event.issues:
                            entry = {"code": issue.code, "message": issue.message}
                            if issue.code == "LIST_CHANGED":
                                issues[:] = [
                                    existing for existing in issues
                                    if existing["code"] != "LIST_CHANGED"
                                ]
                            if entry not in issues:
                                issues.append(entry)
                        if (previous_count is not None
                                and event.expected_count is not None
                                and previous_count != event.expected_count
                                and not any(issue["code"] == "LIST_CHANGED" for issue in issues)):
                            issues.append({
                                "code": "LIST_CHANGED",
                                "message": (
                                    f"清單總數於執行期間改變：開始 {previous_count} 筆，"
                                    f"結束 {event.expected_count} 筆"
                                ),
                            })
                        for warning in event.warnings:
                            entry = {"message": warning}
                            if entry not in warnings:
                                warnings.append(entry)
                    elif isinstance(event, ListItem):
                        position = succeeded + failed + 1
                        if event.url is not None and _valid_url(event.url):
                            item = {
                                "listId": list_id,
                                "position": position,
                                "googleMapsUrl": event.url,
                                "note": event.note,
                                "placeId": None,
                            }
                            items.append(item)
                            succeeded += 1
                            for attempt in range(2):
                                try:
                                    item["placeId"] = store.remember(event.url)
                                    break
                                except Exception as error:
                                    if attempt == 1:
                                        issues.append({
                                            "code": "EXPORT_FAILED",
                                            "position": position,
                                            "message": (
                                                "共用地點儲存寫入失敗（已嘗試 2 次）："
                                                f"{type(error).__name__}: {error}"
                                            ),
                                        })
                            if event.note_warning:
                                warnings.append({
                                    "position": position,
                                    "message": event.note_warning,
                                })
                        else:
                            failed += 1
                            issues.append({
                                "code": "ITEM_URL_FAILED",
                                "position": position,
                                "message": event.error or "Place URL was unavailable.",
                            })
                    else:
                        raise TypeError(f"Unexpected Selenium event: {type(event).__name__}")
                    checkpoint("running")
                    check_cancelled()
            finally:
                close = getattr(events, "close", None)
                if close is not None:
                    close()
        else:
            issues.append({"code": "LIST_UNAVAILABLE", "message": "Invalid list URL."})
    except KeyboardInterrupt:
        terminal_status = "interrupted"
        issues.append({"code": "USER_INTERRUPTED", "message": "Capture interrupted."})
    except OSError as error:
        issues.append({"code": "EXPORT_FAILED", "message": str(error)})
    except Exception as error:
        issues.append({"code": "BROWSER_ERROR", "message": str(error)})

    if metadata.name is None:
        warnings.append({"message": "List name was unavailable."})
    if not metadata.end_reached:
        issues.append({"code": "LOAD_INCOMPLETE", "message": "List end was not confirmed."})
    expected = metadata.expected_count
    if expected is None:
        record_unknown_total()
    elif expected != succeeded or failed:
        issues.append({"code": "COUNT_MISMATCH", "message": "List counts do not match."})

    if terminal_status is None:
        terminal_status = "partial" if succeeded else "failed"
        if not issues:
            terminal_status = "completed"
    checkpoint(terminal_status)
    return snapshot


def enrich_snapshot(
    path: Path, *, places_path: Path = Path("places.json"),
    max_reviews: int = DEFAULT_MAX_REVIEWS, language: str = "en",
    richDetail: bool = False, cancel_requested=None, on_progress=None,
) -> dict[str, Any]:
    with operation_control(cancel_requested, on_progress):
        return _enrich_snapshot(path, places_path=places_path, max_reviews=max_reviews,
                                language=language, richDetail=richDetail)


def _enrich_snapshot(
    path: Path, *, places_path: Path = Path("places.json"),
    max_reviews: int = DEFAULT_MAX_REVIEWS, language: str = "en",
    richDetail: bool = False,
) -> dict[str, Any]:
    """Fetch distinct URLs, skipping cached details unless richDetail is true.

    Only non-empty detail dictionaries are cached. Changing max_reviews or
    language does not invalidate them; use richDetail to request a refresh.
    Results remain associated with the locally requested URL, and the source
    snapshot is not modified.
    """
    snapshot = read_json(path)
    if snapshot.get("status") != "completed" or snapshot.get("completed") is not True:
        raise ValueError("Apify enrichment requires a completed snapshot.")
    store = PlaceStore(places_path)
    if store.path == path.resolve():
        raise ValueError("The snapshot and place store must use separate paths.")

    urls = dict.fromkeys(item["googleMapsUrl"] for item in snapshot["items"])
    errors = []
    succeeded = 0
    skipped = 0
    for index, url in enumerate(urls, 1):
        check_cancelled()
        progress("enrich", processed=index - 1, expected=len(urls), status="processing",
                 succeeded=succeeded, skipped=skipped, failed=len(errors))
        check_cancelled()
        try:
            if not richDetail:
                place = store.lookup(url)
                details = place.get("details") if place is not None else None
                if isinstance(details, dict) and details:
                    skipped += 1
                    progress("enrich", processed=index, expected=len(urls), status="cached")
                    continue
            records = fetch_place_details([url], max_reviews=max_reviews, language=language)
            store.save_details(url, records)
        except Exception as error:
            errors.append({"googleMapsUrl": url, "message": str(error)})
        else:
            succeeded += 1
        progress("enrich", processed=index, expected=len(urls), status="saved",
                 succeeded=succeeded, skipped=skipped, failed=len(errors))
    return {"succeeded": succeeded, "skipped": skipped,
            "failed": len(errors), "errors": errors}
