"""Idempotent JSON-to-MongoDB export. This module never invokes a crawler."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4

from bson import BSON, ObjectId
from pymongo import ASCENDING, MongoClient

from .place_store import read_json
from .operation import OperationCancelled, check_cancelled, operation_control, progress
from .review_data import accumulate, digest, review_entries, revision, timestamp

MAX_BSON = 16 * 1024 * 1024


class ExportConflict(ValueError):
    pass


def _checked(document):
    if len(BSON.encode(document)) >= MAX_BSON:
        raise ValueError("Document exceeds MongoDB's 16 MiB limit; source was not truncated.")
    return document


def _counts():
    return {"inserted": 0, "updated": 0, "skipped": 0, "conflicts": 0, "failed": 0}


def _report():
    return {"status": "completed", "places": _counts(), "reviews": _counts(),
            "items": {**_counts(), "deleted": 0}, "errors": [], "listStatus": None}


def _error(report, category, key, error, *, place_ref=None):
    report[category]["conflicts" if isinstance(error, ExportConflict) else "failed"] += 1
    entry = {"category": category, "key": str(key), "message": str(error)}
    if place_ref is not None:
        entry["placeRef"] = str(place_ref)
    report["errors"].append(entry)
    report["status"] = "partial"


def _change(report, category, decision):
    report[category][{"insert": "inserted", "update": "updated", "skip": "skipped"}[decision]] += 1


def _index(collection, keys, **options):
    keys = [(keys, ASCENDING)] if isinstance(keys, str) else keys
    name = "_".join(f"{field}_{direction}" for field, direction in keys)
    existing = collection.index_information().get(name)
    if existing is not None:
        if (list(existing["key"]) != keys
                or bool(existing.get("unique")) != bool(options.get("unique"))
                or existing.get("partialFilterExpression") != options.get("partialFilterExpression")):
            raise ValueError(f"Existing {collection.name}.{name} index has incompatible options.")
        return
    collection.create_index(keys, **options)


def ensure_indexes(db):
    _index(db.places, "urls", unique=True, partialFilterExpression={"canonical": True})
    _index(db.places, "placeId", unique=True, partialFilterExpression={
        "canonical": True, "placeId": {"$type": "string"},
    })
    _index(db.places, "mergedInto")
    _index(db.reviews, [("placeRef", ASCENDING), ("reviewId", ASCENDING)],
           unique=True, partialFilterExpression={"canonical": True})
    _index(db.reviews, [("placeRef", ASCENDING), ("publishedAt", ASCENDING)])
    _index(db.reviews, [("placeRef", ASCENDING), ("fetchedAt", ASCENDING)])


def resolve_place(db, place_ref):
    """Resolve retained duplicate IDs without changing historical list references."""
    seen = set()
    while place_ref not in seen:
        seen.add(place_ref)
        place = db.places.find_one({"_id": place_ref})
        if place is None:
            raise ValueError("Place reference does not exist.")
        if place.get("canonical", True):
            return place
        place_ref = place.get("mergedInto")
    raise ExportConflict("Place redirect cycle detected.")


def _family(db, root):
    ids = {root}
    while True:
        expanded = ids | {p["_id"] for p in db.places.find({"mergedInto": {"$in": list(ids)}})}
        if expanded == ids:
            return list(db.places.find({"_id": {"$in": list(ids)}}))
        ids = expanded


def _cas(collection, old, fields):
    """Compare-and-set protects source versions against interleaved writers."""
    _checked({**old, **fields, "version": old.get("version", 0) + 1})
    outcome = collection.update_one({"_id": old["_id"], "version": old.get("version", 0)},
                                    {"$set": fields, "$inc": {"version": 1}})
    if outcome.matched_count != 1:
        raise ExportConflict("Concurrent update detected; rerun export to reconcile.")
    # Return our own revision, not a later writer's state read after the CAS.
    return {**old, **fields, "version": old.get("version", 0) + 1}


def _details(source):
    raw = source.get("details")
    if not isinstance(raw, dict) or not raw:
        return None
    raw = deepcopy(raw)
    raw.pop("reviews", None)
    raw.setdefault("reviewsCount", None)
    return raw


def _place(db, source, report):
    urls = list(dict.fromkeys(source["urls"]))
    place_id = source.get("placeId")
    query = [{"urls": {"$in": urls}}]
    if place_id:
        query.append({"placeId": place_id})
    matches = list(db.places.find({"$or": query}))
    roots = {resolve_place(db, p["_id"])["_id"] for p in matches}
    family = {p["_id"]: p for root in roots for p in _family(db, root)}
    known_ids = {p.get("placeId") for p in family.values() if p.get("placeId")}
    if place_id:
        known_ids.add(place_id)
    if len(known_ids) > 1:
        raise ExportConflict("URL aliases point to different known place IDs.")
    place_id = next(iter(known_ids), None)
    incoming = _details(source)
    chosen = None
    chosen_at = None
    unresolved = False
    versions = [({**doc["details"], "reviewsCount": doc.get("reviewsCount")}
                 if doc.get("details") is not None else None, doc.get("scrapedAt"))
                for doc in sorted(family.values(), key=lambda p: str(p["_id"]))]
    if incoming:
        versions.append((incoming, incoming.get("scrapedAt")))
    for payload, fetched_at in versions:
        if not payload:
            continue
        decision = revision(chosen, payload, chosen_at, fetched_at)
        if decision == "conflict":
            unresolved = True
        elif decision in {"insert", "update"}:
            chosen, chosen_at, unresolved = payload, fetched_at, False
    if unresolved:
        if len(roots) > 1:
            raise ExportConflict("Duplicate place details have an unresolved version conflict.")
        _error(report, "places", urls[0], ExportConflict(
            "Place details have equal/unknown times and different content."))
    all_urls = list(dict.fromkeys([*(u for p in family.values() for u in p.get("urls", [])), *urls]))
    fields = {"urls": all_urls, "placeId": place_id,
              "details": {k: v for k, v in chosen.items() if k != "reviewsCount"} if chosen else None,
              "scrapedAt": timestamp(chosen_at), "reviewsCount": (chosen or {}).get("reviewsCount"),
              "canonical": True}
    if not roots:
        root = {"_id": ObjectId(), "version": 0, "reviewEpoch": 0,
                "storedReviewsCount": 0, "reviewsCountStatus": "pending", **fields}
        db.places.insert_one(_checked(root))
        _change(report, "places", "insert")
        return root, [root]
    root_id = min(roots, key=str)
    root = family[root_id]
    merge = len(roots) > 1
    if merge and any(p.get("reviewOwner") and timestamp(p.get("reviewLeaseUntil"))
                     and timestamp(p["reviewLeaseUntil"]) > datetime.now(timezone.utc)
                     for p in family.values()):
        raise ExportConflict("Another writer is exporting reviews for a merge candidate; rerun export.")
    if merge:
        root = _cas(db.places, root, {"mergePending": True, "reviewsCountStatus": "pending"})
    for other in family.values():
        if other["_id"] != root_id and other.get("canonical", True):
            _cas(db.places, other, {"canonical": False, "mergedInto": root_id})
    changed = any((timestamp(root.get(k)) if k == "scrapedAt" else root.get(k)) != v
                  for k, v in fields.items())
    if changed:
        root = _cas(db.places, root, fields)
    _change(report, "places", "update" if changed or merge else "skip")
    return root, _family(db, root_id)


def _renew_reviews(db, root_id, writer):
    if writer is None:
        return
    result = db.places.update_one({"_id": root_id, "canonical": True, "reviewOwner": writer},
                                 {"$set": {"reviewLeaseUntil": datetime.now(timezone.utc) + timedelta(seconds=30)}})
    if result.matched_count != 1:
        raise ExportConflict("Review export ownership lost; rerun export.")


def _review(db, root_id, raw, fetched_at, report, writer=None):
    _renew_reviews(db, root_id, writer)
    review_id = raw.get("reviewId")
    if not isinstance(review_id, str) or not review_id:
        raise ValueError("Review lacks reviewId; preserved locally and not guessed.")
    existing = db.reviews.find_one({"placeRef": root_id, "reviewId": review_id, "canonical": True})
    decision = revision(existing.get("data") if existing else None, raw,
                        existing.get("fetchedAt") if existing else None, fetched_at)
    if decision == "conflict":
        raise ExportConflict("Review has equal/unknown fetch times and different content.")
    if decision == "skip":
        _change(report, "reviews", decision)
        return existing["_id"]
    fields = {"placeRef": root_id, "reviewId": review_id, "data": deepcopy(raw),
              "publishedAtDate": raw.get("publishedAtDate"),
              "publishedAt": timestamp(raw.get("publishedAtDate")),
              "fetchedAt": timestamp(fetched_at), "canonical": True}
    # Mark the count dirty before a write, including a response-lost outcome.
    db.places.update_one({"_id": root_id}, {"$inc": {"reviewEpoch": 1},
                                              "$set": {"reviewsCountStatus": "pending"}})
    if existing:
        updated = _cas(db.reviews, existing, fields)
    else:
        updated = {"_id": ObjectId(), "version": 0, **fields}
        db.reviews.insert_one(_checked(updated))
    # A stale writer finishing after a lease transfer must dirty the count again.
    current_root = resolve_place(db, root_id)
    db.places.update_one({"_id": current_root["_id"]}, {
        "$inc": {"reviewEpoch": 1}, "$set": {"reviewsCountStatus": "pending"},
    })
    _renew_reviews(db, root_id, writer)
    _change(report, "reviews", decision)
    return updated["_id"]


def _reviews(db, root, family, source, report):
    current = resolve_place(db, root["_id"])
    if current["_id"] != root["_id"]:
        raise ExportConflict("Place was merged by another writer; rerun export.")
    if (current.get("reviewOwner") and timestamp(current.get("reviewLeaseUntil"))
            and timestamp(current["reviewLeaseUntil"]) > datetime.now(timezone.utc)):
        raise ExportConflict("Another writer owns this place's reviews; rerun export.")
    writer = uuid4().hex
    _cas(db.places, current, {"reviewOwner": writer, "reviewsCountStatus": "pending",
                              "reviewLeaseUntil": datetime.now(timezone.utc) + timedelta(seconds=30)})
    try:
        _reviews_body(db, root, family, source, report, writer)
    finally:
        # Do not let a cleanup failure replace the original error/KeyboardInterrupt.
        try:
            db.places.update_one({"_id": root["_id"], "reviewOwner": writer}, {
                "$set": {"reviewOwner": None, "reviewLeaseUntil": None}, "$inc": {"version": 1},
            })
        except Exception as error:
            _error(report, "places", root["_id"], RuntimeError(f"Review lease cleanup failed ({type(error).__name__})."))


def _reviews_body(db, root, family, source, report, writer):
    family_ids = [p["_id"] for p in family]
    entries = accumulate(review_entries(source))
    progress("reviews", status="writing", processed=0, expected=len(entries))
    for index, entry in enumerate(entries, 1):
        check_cancelled()
        try:
            _review(db, root["_id"], entry["data"], entry.get("fetchedAt"), report, writer)
        except Exception as error:
            _error(report, "reviews", entry["data"].get("reviewId", "missing ID"), error,
                   place_ref=root["_id"])
        if index % 50 == 0 or index == len(entries):
            progress("reviews", status="writing", processed=index, expected=len(entries))
    # Resume interrupted merges: retained duplicate places/reviews remain readable.
    for old in list(db.reviews.find({"placeRef": {"$in": family_ids}, "canonical": True})):
        if old["placeRef"] == root["_id"]:
            continue
        check_cancelled()
        try:
            target = _review(db, root["_id"], old["data"], old.get("fetchedAt"), report, writer)
            _cas(db.reviews, old, {"canonical": False, "mergedInto": target})
        except Exception as error:
            _error(report, "reviews", old.get("reviewId"), error, place_ref=root["_id"])
    progress("reviews", status="counting")
    check_cancelled()
    before = db.places.find_one({"_id": root["_id"]})
    totals = list(db.reviews.aggregate([
        {"$match": {"placeRef": {"$in": family_ids}, "canonical": True}},
        {"$group": {"_id": "$reviewId"}}, {"$count": "count"},
    ]))
    count = totals[0]["count"] if totals else 0
    foreign = db.reviews.count_documents({"placeRef": {"$in": [i for i in family_ids if i != root["_id"]]},
                                          "canonical": True})
    result = db.places.update_one({"_id": root["_id"], "reviewEpoch": before.get("reviewEpoch", 0),
                                  "canonical": True, "reviewOwner": writer},
                                 {"$set": {"storedReviewsCount": count,
                                           "reviewsCountStatus": "pending" if foreign else "current",
                                           "mergePending": bool(foreign)}})
    if result.matched_count != 1:
        raise ExportConflict("Reviews changed while counting; count remains pending, rerun export.")


def _load_places(path):
    store = read_json(Path(path))
    if not isinstance(store, dict) or not isinstance(store.get("places"), dict):
        raise ValueError("Expected a places.json object with a places mapping.")
    for place in store["places"].values():
        if (not isinstance(place, dict) or not isinstance(place.get("urls"), list)
                or not place["urls"] or not all(isinstance(u, str) and u for u in place["urls"])
                or (place.get("placeId") is not None and
                    (not isinstance(place["placeId"], str) or not place["placeId"]))):
            raise ValueError("Invalid place identity/URL aliases.")
        details = place.get("details")
        if (isinstance(details, dict) and details.get("placeId") and place.get("placeId")
                and details["placeId"] != place["placeId"]):
            raise ExportConflict("Source placeId and detail placeId disagree.")
        accumulate(review_entries(place))
    return list(store["places"].values())


def _snapshot(path, places):
    snapshot = read_json(Path(path))
    if snapshot.get("status") != "completed" or snapshot.get("completed") is not True:
        raise ValueError("MongoDB export requires a completed snapshot.")
    list_id = snapshot.get("listId")
    if (not isinstance(list_id, str) or not list_id or list_id in {"lists", "places", "reviews"}
            or list_id.startswith("system.") or any(c in list_id for c in ['$', '\x00', '.'])
            or len(list_id.encode()) > 100):
        raise ValueError("Invalid or reserved listId collection name.")
    captured_at = timestamp(snapshot.get("capturedAt"))
    if captured_at is None:
        raise ValueError("Snapshot capturedAt must be a valid source timestamp.")
    items = snapshot.get("items")
    if not isinstance(items, list):
        raise ValueError("Snapshot items must be an array.")
    lookup = {}
    for place in places:
        for url in place["urls"]:
            if url in lookup and lookup[url] is not place:
                raise ValueError("Source store has ambiguous URL aliases.")
            lookup[url] = place
    selected = []
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict) or item.get("position") != position:
            raise ValueError("Snapshot positions must be consecutive, starting at 1.")
        url = item.get("googleMapsUrl")
        if url not in lookup:
            raise ValueError("Snapshot URL is missing from the shared place store.")
        if item.get("placeId") and lookup[url].get("placeId") not in {None, item["placeId"]}:
            raise ExportConflict("Snapshot and shared place IDs disagree.")
        if all(place is not lookup[url] for place in selected):
            selected.append(lookup[url])
    return snapshot, captured_at, selected


@contextmanager
def _connection(db, uri, database):
    if db is not None:
        yield db
        return
    uri = uri or os.environ.get("MONGODB_URI")
    database = database or os.environ.get("MONGODB_DATABASE")
    if not uri or not database:
        raise ValueError("Set MONGODB_URI and MONGODB_DATABASE (or pass explicit settings).")
    client = None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000,
                             socketTimeoutMS=10000)
        client.admin.command("ping")
    except Exception as error:
        if client is not None:
            client.close()
        raise RuntimeError(f"MongoDB connection failed ({type(error).__name__}); check configuration.") from None
    try:
        yield client[database]
    finally:
        client.close()


def _begin_list(db, snapshot, captured_at):
    list_id = snapshot["listId"]
    now = datetime.now(timezone.utc)
    signature = digest(snapshot)
    old = db.lists.find_one({"_id": list_id})
    if old:
        published = timestamp(old.get("capturedAt"))
        pending = timestamp(old.get("pendingCapturedAt"))
        newest = max([t for t in [published, pending] if t is not None], default=captured_at)
        if newest > captured_at:
            return None, "skipped"
        if published == captured_at and old.get("snapshotHash") not in {None, signature}:
            raise ExportConflict("Same capturedAt has different snapshot content.")
        if pending == captured_at and old.get("pendingHash") not in {None, signature}:
            raise ExportConflict("An unfinished export has different content at the same capturedAt.")
        if old.get("owner") and timestamp(old.get("leaseUntil")) > now:
            raise ExportConflict("Another export owns this list; retry when it finishes or its lease expires.")
    token = uuid4().hex
    fields = {"pendingCapturedAt": captured_at, "pendingHash": signature,
              "exportStatus": "writing", "owner": token, "leaseUntil": now + timedelta(seconds=30)}
    if old:
        _cas(db.lists, old, fields)
    else:
        db.lists.insert_one(_checked({"_id": list_id, "version": 0, **fields}))
    return token, "writing"


def _renew_list(db, list_id, token):
    result = db.lists.update_one({"_id": list_id, "owner": token},
                                {"$set": {"leaseUntil": datetime.now(timezone.utc) + timedelta(seconds=30)}})
    if result.matched_count != 1:
        raise ExportConflict("List export ownership lost; rerun export.")


def _items(db, snapshot, captured_at, refs, token, report):
    list_id = snapshot["listId"]
    collection = db[list_id]
    collection.create_index("placeRef")
    collection.create_index([("listVersion", ASCENDING), ("position", ASCENDING)])
    owned = db.lists.find_one({"_id": list_id, "owner": token})
    if owned is None:
        raise ExportConflict("List export ownership lost; rerun export.")
    # Each lease has its own immutable membership version. A stale writer can
    # finish a write, but cannot modify the version published by its successor.
    # None selects legacy rows that predate versioned memberships.
    previous_version = owned.get("publishedVersion")
    previous = {row["position"]: row for row in collection.find({"listVersion": previous_version})}
    progress("items", status="writing", processed=0, expected=len(snapshot["items"]))
    for index, item in enumerate(snapshot["items"], 1):
        check_cancelled()
        _renew_list(db, list_id, token)
        fields = {"position": item["position"], "placeRef": refs[item["googleMapsUrl"]],
                  "googleMapsUrl": item["googleMapsUrl"], "note": item.get("note"),
                  "sourceCapturedAt": captured_at}
        old = previous.get(item["position"])
        if old:
            decision = "skip" if all(
                (timestamp(old.get(k)) if k == "sourceCapturedAt" else old.get(k)) == v
                for k, v in fields.items()
            ) else "update"
        else:
            decision = "insert"
        collection.insert_one(_checked({"_id": f"{token}:{item['position']}", "version": 0,
                                        "listVersion": token, **fields}))
        _change(report, "items", decision)
        if index % 50 == 0 or index == len(snapshot["items"]):
            progress("items", status="writing", processed=index, expected=len(snapshot["items"]))
    _renew_list(db, list_id, token)
    # Never delete every version except ours: ownership can change between the
    # lease check and deletion. Only the previously observed version is retired.
    check_cancelled()
    collection.delete_many({"listVersion": previous_version})
    report["items"]["deleted"] = len(set(previous) - {i["position"] for i in snapshot["items"]})


def _export(places_path, snapshot_path=None, *, db=None, uri=None, database=None):
    check_cancelled()
    progress("export", status="validating")
    places = _load_places(places_path)
    snapshot = None
    if snapshot_path is not None:
        snapshot, captured_at, places = _snapshot(snapshot_path, places)
    report = _report()
    check_cancelled()
    with _connection(db, uri, database) as database_handle:
        db = database_handle
        ensure_indexes(db)
        token = None
        try:
            if snapshot:
                token, report["listStatus"] = _begin_list(db, snapshot, captured_at)
            refs = {}
            for index, source in enumerate(places, 1):
                check_cancelled()
                progress("export", status="writing", processed=index - 1, expected=len(places), report=report)
                check_cancelled()
                if token:
                    _renew_list(db, snapshot["listId"], token)
                try:
                    root, family = _place(db, source, report)
                    for url in source["urls"]:
                        refs[url] = root["_id"]
                    _reviews(db, root, family, source, report)
                except Exception as error:
                    _error(report, "places", source["urls"][0], error)
            check_cancelled()
            if token and not report["errors"]:
                _items(db, snapshot, captured_at, refs, token, report)
                progress("items", status="publishing")
                check_cancelled()
                metadata = {k: v for k, v in snapshot.items() if k not in {"items", "_id"}}
                metadata.update(capturedAt=captured_at, snapshotHash=digest(snapshot), exportStatus="completed",
                                publishedVersion=token, owner=None, pendingCapturedAt=None,
                                pendingHash=None, leaseUntil=None)
                _renew_list(db, snapshot["listId"], token)
                outcome = db.lists.update_one({"_id": snapshot["listId"], "owner": token},
                                              {"$set": _checked(metadata), "$inc": {"version": 1}})
                if outcome.matched_count != 1:
                    raise ExportConflict("List ownership changed before completion.")
                report["listStatus"] = "completed"
        except OperationCancelled as error:
            error.result = report
            raise
        except Exception as error:
            _error(report, "items", snapshot["listId"] if snapshot else "export", error)
        finally:
            if token and report["listStatus"] != "completed":
                # A hard kill can leave writing; both writing and failed are unqueryable.
                try:
                    db.lists.update_one({"_id": snapshot["listId"], "owner": token},
                                        {"$set": {"exportStatus": "failed", "owner": None, "leaseUntil": None}})
                except Exception as error:
                    _error(report, "items", snapshot["listId"], RuntimeError(
                        f"List cleanup failed ({type(error).__name__}); writing remains incomplete."))
                report["listStatus"] = "failed"
    progress("export", status=report["status"], processed=len(places), expected=len(places), report=report)
    return report


def export_snapshot(snapshot: Path, *, places_path=Path("places.json"), db=None, uri=None, database=None,
                    cancel_requested=None, on_progress=None):
    with operation_control(cancel_requested, on_progress):
        return _export(places_path, snapshot, db=db, uri=uri, database=database)


def full_dump_place(places_path=Path("places.json"), *, db=None, uri=None, database=None,
                    cancel_requested=None, on_progress=None):
    with operation_control(cancel_requested, on_progress):
        return _export(places_path, db=db, uri=uri, database=database)


def get_list_items(db, list_id):
    return get_published_list(db, list_id)[1]


def get_published_list(db, list_id):
    """Return metadata and rows protected by the same publication check."""
    metadata = db.lists.find_one({"_id": list_id})
    if not metadata or metadata.get("exportStatus") != "completed":
        raise ValueError("List export is incomplete; rerun export before querying.")
    items = list(db[list_id].find({"listVersion": metadata.get("publishedVersion")})
                 .sort("position", ASCENDING))
    if db.lists.find_one({"_id": list_id, "exportStatus": "completed",
                          "version": metadata["version"],
                          "publishedVersion": metadata.get("publishedVersion")}) is None:
        raise ExportConflict("List changed during query; retry after export completes.")
    return metadata, items


def get_reviews(db, place_ref, *, offset=0, limit=70):
    if offset < 0 or limit <= 0:
        raise ValueError("Review offset must be nonnegative and limit must be positive.")
    place = resolve_place(db, place_ref)
    if place.get("reviewsCountStatus") != "current" or place.get("mergePending"):
        raise ValueError("Review export/count reconciliation is incomplete.")
    reviews = list(db.reviews.find({"placeRef": place["_id"], "canonical": True})
                   .sort([("publishedAt", -1), ("reviewId", 1)]).skip(offset).limit(limit))
    if db.places.find_one({"_id": place["_id"], "canonical": True,
                           "reviewsCountStatus": "current", "version": place["version"],
                           "reviewEpoch": place["reviewEpoch"]}) is None:
        raise ExportConflict("Reviews changed during query; retry after export completes.")
    return reviews
