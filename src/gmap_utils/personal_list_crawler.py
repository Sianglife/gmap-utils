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


def capture_paths(output: Path, *, resume: bool = False) -> tuple[Path, Path]:
    output = output.resolve()
    if resume and output.name.endswith(".partial.json"):
        output = output.with_name(output.name.removesuffix(".partial.json") + ".json")
    if output.suffix != ".json" or output.name.endswith(".partial.json"):
        raise ValueError("Choose a .json snapshot path without the .partial.json suffix.")
    return output, output.with_name(f"{output.stem}.partial.json")


def load_capture_checkpoint(
    output: Path, *, list_url: str, list_id: str | None = None,
) -> dict[str, Any]:
    """Validate before any writes; callers must hold the output lock when resuming."""
    output, partial = capture_paths(output, resume=True)
    if output.exists():
        raise FileExistsError(f"Completed output already exists: {output}")
    snapshot = read_json(partial)
    if (not isinstance(snapshot, dict)
            or snapshot.get("status") not in {"running", "partial", "failed", "interrupted"}
            or snapshot.get("completed") is not False):
        raise ValueError("Resume requires an unfinished capture snapshot.")
    if snapshot.get("sourceUrl") != list_url:
        raise ValueError("Resume URL must match the partial snapshot sourceUrl.")
    if not isinstance(snapshot.get("listId"), str) or not snapshot["listId"]:
        raise ValueError("Partial snapshot has no valid listId.")
    if list_id is not None and list_id != snapshot["listId"]:
        raise ValueError("Resume listId must match the partial snapshot.")
    try:
        datetime.fromisoformat(snapshot["capturedAt"].replace("Z", "+00:00"))
        counts = [snapshot[key] for key in ("discovered_count", "succeeded_count", "failed_count")]
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError
        discovered, succeeded, failed = counts
        items = snapshot["items"]
        if not isinstance(items, list) or succeeded != len(items) or discovered != succeeded + failed:
            raise ValueError
        positions = set()
        for item in items:
            position = item["position"]
            if (type(position) is not int or not 1 <= position <= discovered
                    or position in positions or item.get("listId") != snapshot["listId"]
                    or not _valid_url(item.get("googleMapsUrl"))):
                raise ValueError
            positions.add(position)
        expected = snapshot["expected_count"]
        if expected is not None and (type(expected) is not int or expected < 0):
            raise ValueError
        for key in ("issues", "warnings"):
            if not isinstance(snapshot[key], list) or any(not isinstance(entry, dict) for entry in snapshot[key]):
                raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError("Invalid capture checkpoint; progress cannot be resumed safely.") from error
    if any(issue.get("code") == "LIST_CHANGED" for issue in snapshot["issues"]):
        raise ValueError("List changed during capture; use a fresh output for a full capture.")
    return snapshot


def capture_list(
    list_url: str, *, output: Path | None = None,
    places_path: Path = Path("places.json"), list_id: str | None = None,
    headless: bool = False, resume: bool = False, cancel_requested=None, on_progress=None,
) -> Path:
    """Capture a new snapshot, or resume its partial when the list order is unchanged."""
    with operation_control(cancel_requested, on_progress):
        return _capture_list(list_url, output=output, places_path=places_path,
                             list_id=list_id, headless=headless, resume=resume)


def _capture_list(
    list_url: str,
    *,
    output: Path | None = None,
    places_path: Path = Path("places.json"),
    list_id: str | None = None,
    headless: bool = False,
    resume: bool = False,
) -> Path:
    """Return the formal snapshot path or the preserved partial snapshot path."""
    started = datetime.now(timezone.utc)
    snapshot_id = list_id if list_id is not None else str(uuid4())
    if output is None:
        if resume:
            raise ValueError("Resume requires an explicit output path (--output).")
        stamp = started.strftime("%Y%m%dT%H%M%S%fZ")
        output = Path(f"list-{stamp}.json")
    output, partial = capture_paths(output, resume=resume)
    store = PlaceStore(places_path)
    snapshot_paths = {output, partial, output.with_name(output.name + ".lock")}
    store_paths = {store.path, store.path.with_name(store.path.name + ".lock")}
    if snapshot_paths & store_paths:
        raise ValueError("The snapshot and place store must use separate paths.")

    progress("capture", status="preparing", processed=0, expected=None, succeeded=0, failed=0,
             message="正在取得檔案寫入鎖並檢查本機資料…")
    with file_lock(output):
        previous = None
        if resume:
            previous = load_capture_checkpoint(output, list_url=list_url, list_id=list_id)
            snapshot_id = previous["listId"]
        elif output.exists() or partial.exists():
            raise FileExistsError(f"Snapshot or partial output already exists: {output}")
        store.register_list(snapshot_id, existing=resume or list_id is not None)
        snapshot = _capture(list_url, snapshot_id, started, store, partial, headless, previous)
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
    partial: Path, headless: bool, previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    previous = previous or {}
    metadata = ListMetadata(name=previous.get("name"), expected_count=previous.get("expected_count"))
    issues = [dict(issue) for issue in previous.get("issues", []) if issue.get("code") == "ITEM_URL_FAILED"]
    warnings = [dict(warning) for warning in previous.get("warnings", []) if "position" in warning]
    items = [dict(item) for item in previous.get("items", [])]
    saved_positions = frozenset(item["position"] for item in items)
    succeeded = len(items)
    discovered = previous.get("discovered_count", 0)
    failed = discovered - succeeded
    snapshot: dict[str, Any] = {
        "listId": list_id,
        "sourceUrl": list_url,
        "capturedAt": previous.get("capturedAt", started.isoformat()),
        "items": items,
        "issues": issues,
        "warnings": warnings,
    }

    def record_unknown_total() -> None:
        if not any(issue["code"] == "TOTAL_UNAVAILABLE" for issue in issues):
            issues.append({"code": "TOTAL_UNAVAILABLE", "message": "List total was unavailable."})

    def report_progress(status: str, **data) -> None:
        progress("capture", status=status, expected=metadata.expected_count,
                 processed=discovered, succeeded=succeeded, failed=failed, **data)

    def checkpoint(status: str, *, message: str | None = None) -> None:
        expected = metadata.expected_count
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
        report_progress(status, path=str(partial), message=message)

    def remember_item(item: dict[str, Any]) -> str | None:
        for attempt in range(2):
            try:
                item["placeId"] = store.remember(item["googleMapsUrl"])
                return None
            except Exception as error:
                if attempt == 1:
                    message = (
                        f"第 {item['position']} 筆地點寫入共用資料失敗（已嘗試 2 次）。"
                        f"{type(error).__name__}: {error}"
                    )
                    issues.append({
                        "code": "EXPORT_FAILED", "position": item["position"],
                        "message": message,
                    })
                    return message

    checkpoint("running")
    terminal_status = None
    try:
        check_cancelled()
        if items:
            report_progress("restoring", message=f"正在核對 {len(items)} 筆已擷取地點的本機資料…")
            check_cancelled()
            try:
                place_ids = store.remember_many(item["googleMapsUrl"] for item in items)
            except Exception as error:
                report_progress("restoring", message=(
                    f"批次核對失敗（{type(error).__name__}）。正在逐筆重試。"
                ))
                for item in items:
                    check_cancelled()
                    checkpoint("running", message=remember_item(item))
            else:
                for item in items:
                    item["placeId"] = place_ids[item["googleMapsUrl"]]
                checkpoint("running")
            check_cancelled()
        if _valid_url(list_url):
            report_progress("opening_browser", message="正在啟動 Chrome 並載入 Google Maps 清單…")
            check_cancelled()
            options = {"skip_positions": saved_positions} if previous else {}
            events = iter(fetch_list_urls(list_url, headless=headless, **options))
            next_position = 1
            try:
                for event in events:
                    message = None
                    if isinstance(event, ListMetadata):
                        old_total = previous.get("expected_count")
                        if (previous and event.expected_count is not None
                                and ((old_total is not None and event.expected_count != old_total)
                                     or event.expected_count < discovered)):
                            issues.append({"code": "LIST_CHANGED", "message": (
                                f"續跑清單總數與檢查點不同：原本 {old_total} 筆，目前 {event.expected_count} 筆；"
                                "請使用新檔完整擷取。"
                            )})
                            break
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
                        if event.issues:
                            message = "\n".join(issue.message for issue in event.issues)
                    elif isinstance(event, ListItem):
                        while next_position in saved_positions:
                            next_position += 1
                        position = event.position if event.position is not None else next_position
                        next_position = position + 1
                        if type(position) is not int or position < 1 or position in saved_positions:
                            raise ValueError("Unexpected capture item position.")
                        discovered = max(discovered, position)
                        issues[:] = [issue for issue in issues
                                     if not (issue.get("code") == "ITEM_URL_FAILED" and issue.get("position") == position)]
                        if event.url is not None and _valid_url(event.url):
                            item = {
                                "listId": list_id,
                                "position": position,
                                "googleMapsUrl": event.url,
                                "note": event.note,
                                "placeId": None,
                            }
                            items.append(item)
                            items.sort(key=lambda item: item["position"])
                            succeeded += 1
                            failed = discovered - succeeded
                            message = remember_item(item) or f"已擷取第 {position} 筆地點的 URL。"
                            if event.note_warning:
                                warnings.append({
                                    "position": position,
                                    "message": event.note_warning,
                                })
                        else:
                            message = event.error or f"第 {position} 筆地點無法取得 URL。"
                            issues.append({
                                "code": "ITEM_URL_FAILED",
                                "position": position,
                                "message": event.error or "Place URL was unavailable.",
                            })
                        failed = discovered - succeeded
                    else:
                        raise TypeError(f"Unexpected Selenium event: {type(event).__name__}")
                    checkpoint("running", message=message)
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
