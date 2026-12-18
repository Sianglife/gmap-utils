"""Single orchestration layer for GUI and CLI jobs; preserve source snapshots."""

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .config import Settings
from .mongodb_export import export_snapshot, full_dump_place
from .personal_list_crawler import capture_list, enrich_snapshot
from .place_store import PlaceStore, read_json


@dataclass(frozen=True)
class TaskRequest:
    mode: str
    list_url: str | None = None
    snapshot: Path | None = None
    output: Path | None = None
    list_id: str | None = None
    capture: bool = False
    enrich: bool = False


@dataclass
class TaskResult:
    code: int = 0
    path: Path | None = None
    capture_status: str | None = None
    enrichment: dict | None = None
    export: dict | None = None
    messages: list[str] = field(default_factory=list)


def _valid_url(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"https", "http"} and bool(parsed.hostname)
    except ValueError:
        return False


def load_source(path):
    snapshot = read_json(path)
    if (not isinstance(snapshot, dict)
            or snapshot.get("status") not in {"completed", "partial", "interrupted", "failed", "running"}
            or not isinstance(snapshot.get("items"), list)
            or not isinstance(snapshot.get("listId"), str) or not snapshot["listId"]
            or not _valid_url(snapshot.get("sourceUrl"))):
        raise ValueError("無效的清單 JSON。")
    if any(not isinstance(item, dict) or not _valid_url(item.get("googleMapsUrl"))
           for item in snapshot["items"]):
        raise ValueError("清單包含無效地點 URL。")
    if snapshot.get("status") == "completed" and snapshot.get("completed") is not True:
        raise ValueError("清單的完成標記不一致。")
    return snapshot


def _redact_report(value, settings):
    if isinstance(value, str):
        return settings.redact(value)
    if isinstance(value, list):
        return [_redact_report(item, settings) for item in value]
    if isinstance(value, dict):
        return {key: _redact_report(item, settings) for key, item in value.items()}
    return value


def run_task(request: TaskRequest, settings: Settings, *, emit=None, cancel=None):
    result = TaskResult(path=request.snapshot)
    def log(message, done=None, total=None):
        safe = settings.redact(message)
        result.messages.append(safe)
        if emit:
            emit(safe, done, total)
    def progress(message, done=None, total=None):
        if emit:
            emit(settings.redact(message), done, total)
    def cancelled():
        if cancel and cancel():
            result.code = 130
            log("任務已取消；已寫入資料保留。")
            return True
        return False

    def export(path=None, *, full=False, after_capture=False, publish_list=True):
        if not after_capture and cancelled():
            return
        log("匯出 MongoDB（完成目前匯出後才可停止）")
        try:
            if not settings.uri or not settings.database:
                raise ValueError("請先設定 MongoDB URI 與 Database Name。")
            kwargs = dict(places_path=settings.places_path, uri=settings.uri,
                          database=settings.database)
            if not publish_list:
                kwargs["publish_list"] = False
            report = full_dump_place(**kwargs) if full else export_snapshot(path, **kwargs)
            if not publish_list:
                report.update(items=result.export["items"], listStatus=result.export["listStatus"])
            result.export = _redact_report(report, settings)
            if result.export["status"] != "completed":
                log("MongoDB 匯出部分失敗；本機資料保留，可單獨重試匯出。")
            else:
                log("MongoDB 匯出完成。")
                return True
        except Exception as error:
            log(f"MongoDB 匯出失敗；本機資料保留：{error}")
        return False

    if request.mode in {"export", "full_dump_place"}:
        if request.mode == "export" and not request.snapshot:
            raise ValueError("請選擇要匯出的 JSON。")
        if export(request.snapshot, full=request.mode == "full_dump_place") is False:
            result.code = 1
        return result

    if request.mode not in {"capture", "enrich", "all", "continue"}:
        raise ValueError("未知任務。")
    capture = request.mode in {"capture", "all"} or (request.mode == "continue" and request.capture)
    enrich = request.mode in {"enrich", "all"} or (request.mode == "continue" and request.enrich)
    if not capture and not enrich:
        raise ValueError("請至少選擇一個抓取項目。")
    source = None
    if request.mode == "continue":
        if not capture and request.output is not None:
            raise ValueError("只抓取 Apify 時不需要指定快照輸出。")
        if not request.snapshot:
            raise ValueError("請選擇 JSON 或 partial JSON。")
        source = load_source(request.snapshot)
        if request.snapshot.resolve() == settings.places_path.resolve():
            raise ValueError("來源快照與 places.json 必須使用不同檔案。")
    if cancelled():
        return result
    capture_exported = False
    if capture:
        url = source["sourceUrl"] if source else request.list_url
        list_id = source["listId"] if source else request.list_id
        if not _valid_url(url):
            raise ValueError("請輸入有效 HTTP/HTTPS 清單 URL。")
        if source:
            if request.output and request.output.resolve() == request.snapshot.resolve():
                raise ValueError("輸出不得覆蓋來源 JSON。")
            PlaceStore(settings.places_path).ensure_list(list_id)
        log("開始擷取 Google Maps 清單")
        result.path = capture_list(url, output=request.output, places_path=settings.places_path,
                                   list_id=list_id, headless=settings.headless,
                                   **({"progress": progress, "cancel": cancel} if emit or cancel else {}))
        snapshot = read_json(result.path)
        result.capture_status = snapshot["status"]
        log(f"{result.capture_status}: {result.path}")
        if result.capture_status != "completed" or snapshot.get("completed") is not True:
            result.code = 130 if result.capture_status == "interrupted" else 1
            return result
        if settings.auto_export:
            # A completed JSON is ready to publish even if Apify has been
            # selected or cancellation arrived after capture finished.
            capture_exported = export(result.path, after_capture=True)
            if not capture_exported and not enrich:
                result.code = 1
    if cancelled():
        return result
    partial = source is not None and not capture and (
        source.get("status") != "completed" or source.get("completed") is not True)
    if enrich:
        if result.path is None:
            raise ValueError("請選擇清單 JSON。")
        log("開始 Apify 詳情補齊")
        options = dict(places_path=settings.places_path, max_reviews=settings.max_reviews,
                       language=settings.language, richDetail=settings.rich_detail)
        if settings.token:
            options["token"] = settings.token
        if partial:
            options["allow_partial"] = True
        if emit or cancel:
            options.update(progress=progress, cancel=cancel)
        result.enrichment = _redact_report(enrich_snapshot(result.path, **options), settings)
        if result.enrichment.get("status") == "interrupted":
            result.code = 130
            return result
        if result.enrichment["failed"] or result.enrichment.get("status", "completed") != "completed":
            result.code = 1
        log(f"Apify：成功 {result.enrichment['succeeded']}、略過 {result.enrichment['skipped']}、失敗 {result.enrichment['failed']}")
    if cancelled():
        return result
    if settings.auto_export and enrich and not partial:
        if export(result.path, publish_list=not capture_exported) is False:
            result.code = 1
    elif partial:
        log("未完整快照僅更新本機 places.json，不匯出 MongoDB。")
    return result
