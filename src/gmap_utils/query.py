"""Read-only MongoDB queries shared by the desktop viewer and CLI."""

from contextlib import contextmanager
from hashlib import sha256
import json

from bson import ObjectId
from gridfs import GridFS
from pymongo import MongoClient

from .mongodb_export import get_list_items, get_reviews, read_place_reviews, resolve_place
from .review_data import digest, timestamp

FILTERS = ("all", "open", "temporarily-closed", "permanently-closed", "closed", "unknown")
SORTS = ("position", "name", "rating", "reviews")


@contextmanager
def connect(settings):
    if not settings.uri or not settings.database:
        raise ValueError("請先設定 MongoDB URI 與 Database Name。")
    client = None
    try:
        try:
            client = MongoClient(settings.uri, serverSelectionTimeoutMS=5000,
                                 connectTimeoutMS=5000, socketTimeoutMS=10000)
            client.admin.command("ping")
        except Exception as error:
            raise RuntimeError(f"MongoDB 連線失敗（{type(error).__name__}），請檢查設定。") from None
        yield client[settings.database]
    finally:
        if client is not None:
            client.close()


def test_connection(settings):
    with connect(settings):
        return True


def list_catalog(db):
    return list(db.lists.find({"exportStatus": "completed"}).sort([("name", 1), ("_id", 1)]))


def closure_status(details):
    if not isinstance(details, dict):
        return "unknown"
    if details.get("permanentlyClosed") is True:
        return "permanently-closed"
    if details.get("temporarilyClosed") is True:
        return "temporarily-closed"
    if details.get("permanentlyClosed") is False and details.get("temporarilyClosed") is False:
        return "open"
    return "unknown"


def place_row(place, item):
    details = place.get("details") or {}
    if not isinstance(details, dict):
        details = {}
    url = item.get("googleMapsUrl") or next(iter(place.get("urls") or []), None)
    return {
        "position": item.get("position"), "placeRef": str(place["_id"]),
        "placeId": place.get("placeId"), "url": url, "note": item.get("note"),
        "name": details.get("title") or details.get("name") or url or "未知地點",
        "rating": details.get("totalScore"), "reviews": place.get("reviewsCount"),
        "openingHours": details.get("openingHours"), "status": closure_status(details),
    }


def filter_rows(rows, *, status="all", search="", sort="position", descending=False):
    if status not in FILTERS or sort not in SORTS:
        raise ValueError("無效的篩選或排序條件。")
    text = search.strip().casefold()
    accepted = {"temporarily-closed", "permanently-closed"} if status == "closed" else {status}
    result = [row for row in rows
              if (status == "all" or row["status"] in accepted)
              and (not text or text in str(row["name"]).casefold())]
    def value(row):
        raw = row.get(sort)
        if sort == "name":
            return str(raw).casefold() if raw is not None else None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return raw
        return None
    known = [row for row in result if value(row) is not None]
    unknown = [row for row in result if value(row) is None]
    return sorted(known, key=value, reverse=descending) + unknown


def list_places(db, list_id):
    rows = []
    for item in get_list_items(db, list_id):
        place = resolve_place(db, item["placeRef"])
        rows.append(place_row(place, item))
    return rows


def read_list_snapshot(db, list_id):
    published = db.lists.find_one({"_id": list_id, "exportStatus": "completed"})
    if published is None:
        raise ValueError("找不到已發布的清單。")
    if published.get("snapshotHash") and published.get("capturedAt"):
        files = GridFS(db, collection="list_snapshots")
        for archive in files.find({"metadata.listId": list_id,
                                   "metadata.capturedAt": published["capturedAt"]}):
            content = archive.read()
            if sha256(content).hexdigest() != archive.metadata.get("sha256"):
                continue
            if digest(json.loads(content.decode("utf-8"))) == published["snapshotHash"]:
                return content
    raise ValueError("MongoDB 沒有這個已發布版本的原始清單 JSON。")


def _place_store_record(db, place):
    details = place.get("details")
    if details is not None:
        details = {**details, "reviewsCount": place.get("reviewsCount")}
        scraped_at = timestamp(place.get("scrapedAt"))
        if scraped_at is not None and timestamp(details.get("scrapedAt")) is None:
            details["scrapedAt"] = scraped_at.isoformat()
    reviews = []
    for review in read_place_reviews(db, place):
        fetched_at = timestamp(review.get("fetchedAt"))
        reviews.append({"data": review["data"], "fetchedAt": fetched_at.isoformat() if fetched_at else None})
    return {"urls": list(place.get("urls") or []), "placeId": place.get("placeId"),
            "details": details, "reviews": reviews}


def read_list_place_store(db, list_id):
    records = {}
    for item in get_list_items(db, list_id):
        place = resolve_place(db, item["placeRef"])
        if place["_id"] not in records:
            records[place["_id"]] = _place_store_record(db, place)
        urls = records[place["_id"]]["urls"]
        url = item.get("googleMapsUrl")
        if url and url not in urls:
            urls.append(url)
    places = {}
    used_urls = set()
    for record in records.values():
        urls = record["urls"]
        if not urls or used_urls.intersection(urls):
            raise ValueError("清單含缺少網址或網址重疊的地點，無法儲存 places.json。")
        used_urls.update(urls)
        places[urls[0]] = record
    return {"listIds": [list_id], "places": places}


def place_details(db, identifier, *, offset=0, limit=70):
    if offset < 0 or limit <= 0:
        raise ValueError("評論 offset 必須非負，limit 必須大於 0。")
    place = db.places.find_one({"placeId": identifier, "canonical": True})
    if place is None and ObjectId.is_valid(identifier):
        place = db.places.find_one({"_id": ObjectId(identifier)})
    if place is None:
        place = db.places.find_one({"urls": identifier, "canonical": True})
    if place is None:
        raise ValueError("找不到指定地點。")
    place = resolve_place(db, place["_id"])
    warning = None
    try:
        reviews = get_reviews(db, place["_id"], offset=offset, limit=limit)
    except ValueError as error:
        reviews, warning = [], str(error)
    return {"place": place, "reviews": reviews, "offset": offset, "limit": limit,
            "reviewWarning": warning}
