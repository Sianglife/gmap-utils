"""Preview and apply membership changes in one authenticated browser session."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from .mongodb_export import get_published_list, resolve_place
from .place_store import write_json


def required(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"Missing or invalid {field}")
    return value


@dataclass(frozen=True)
class Place:
    url: str
    place_id: str | None = None
    name: str | None = None
    aliases: tuple[str, ...] = ()

    def __post_init__(self):
        for url in (self.url, *self.aliases):
            required(url, "place URL")
        if self.place_id is not None:
            required(self.place_id, "placeId")

    def record(self):
        return {"googleMapsUrl": self.url, "placeId": self.place_id, "name": self.name}


@dataclass(frozen=True)
class Published:
    source_url: str
    version: str
    places: tuple[Place, ...]


class Source(Protocol):
    def source_url(self, list_id: str) -> str: ...
    def read(self, list_id: str) -> Published: ...


class MongoSource:
    def __init__(self, db):
        self.db = db

    def source_url(self, list_id):
        doc = self.db.lists.find_one({"_id": list_id}, {"sourceUrl": 1})
        return required((doc or {}).get("sourceUrl"), "sourceUrl")

    def read(self, list_id):
        meta, rows = get_published_list(self.db, list_id)
        version = required(meta.get("publishedVersion"), "publishedVersion")
        total = meta.get("expected_count")
        if (type(total) is not int or total != len(rows)
                or meta.get("completed") is not True or meta.get("status") != "completed"
                or any(meta.get(k, True) is not True for k in
                       ("count_matches", "end_reached", "all_urls_resolved"))
                or any(meta.get(k, total) != total for k in ("succeeded_count", "discovered_count"))
                or meta.get("failed_count", 0) or meta.get("pending_count", 0)):
            raise ValueError("Incomplete published list or inconsistent expected_count")
        places = []
        for position, row in enumerate(rows, 1):
            if row["listVersion"] != version or row["position"] != position:
                raise ValueError("Invalid published membership version or position")
            root = resolve_place(self.db, row["placeRef"])
            url = row["googleMapsUrl"]
            if not isinstance(root["urls"], list) or url not in root["urls"]:
                raise ValueError(f"Unconfirmed place reference for {url}")
            places.append(Place(url, root.get("placeId"), (root.get("details") or {}).get("title"),
                                tuple(root["urls"])))
        return Published(meta["sourceUrl"], version, tuple(places))


@dataclass(frozen=True)
class Online:
    target_key: str
    name: str | None
    editable: bool
    total: int | None
    reached_end: bool
    places: tuple[Place, ...]
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    status: Literal["changed", "already", "failed", "unknown", "session_lost"]
    error: str | None = None


class Adapter(Protocol):
    def open(self, source_url: str) -> None: ...
    def read_current(self) -> Online: ...
    def set_membership(self, target_key: str, place: Place, present: bool) -> Outcome: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class Difference:
    kept: int
    remove: tuple[Place, ...]
    add: tuple[Place, ...]


def compare(expected, online, target_key=None):
    """Validate raw counts before collapsing exact identities on either side."""
    required(online.target_key, "verified target key")
    if target_key is not None and online.target_key != target_key:
        raise ValueError("Original target lost")
    if (online.editable is not True or online.reached_end is not True or online.errors
            or type(online.total) is not int or online.total != len(online.places)):
        raise ValueError(f"Online list incomplete or not editable: {online.errors}")

    # Only the published source can assert aliases. Never infer an alias from a name.
    aliases = {}
    ids = {}
    for place in expected:
        group = tuple(sorted(set((place.url, *place.aliases))))
        for url in group:
            if aliases.setdefault(url, group) != group:
                raise ValueError(f"Ambiguous URL {url}: {aliases[url]} and {group}")
    for place in (*expected, *online.places):
        group = aliases.get(place.url, (place.url,))
        if place.place_id and ids.setdefault(group, place.place_id) != place.place_id:
            raise ValueError(f"Conflicting placeIds for {group}: {ids[group]}, {place.place_id}")

    # A browser ID must not silently collapse distinct published roots
    # when their equivalence was never established in MongoDB.
    roots = {}
    for place in expected:
        group = aliases[place.url]
        identity = ids.get(group)
        if identity:
            prior = roots.setdefault(identity, place)
            if aliases[prior.url] != group and not (prior.place_id and place.place_id):
                raise ValueError(f"Ambiguous matches for {identity}: {prior.url}, {place.url}")

    def index(places):
        result = {}
        for place in places:
            group = aliases.get(place.url, (place.url,))
            key = ids.get(group, group)
            if key not in result or (place.place_id and not result[key].place_id):
                result[key] = place
        return result

    wanted, current = index(expected), index(online.places)
    remove = tuple(p for k, p in current.items() if k not in wanted)
    add = tuple(p for k, p in wanted.items() if k not in current)
    if remove and add and any(not p.place_id for p in (*remove, *add)):
        raise ValueError(f"Possible alternate URLs across unmatched places: {remove} / {add}")
    return Difference(len(wanted) - len(add), remove, add)


@dataclass(frozen=True)
class Preview:
    list_id: str
    published: Published
    target_key: str
    name: str | None
    time: datetime
    diff: Difference
    skip_verify: bool


def _verify(adapter, preview, report):
    try:
        delta = compare(preview.published.places, adapter.read_current(), preview.target_key)
    except Exception as error:
        report["verificationError"] = str(error)
        return
    if delta.remove or delta.add:
        report.update(verification="mismatch", extra=[p.record() for p in delta.remove],
                      missing=[p.record() for p in delta.add])
    else:
        report["verification"] = "verified"


def _apply(adapter, preview, directory, emit):
    run_id = uuid4().hex
    path = Path(directory) / f"{preview.time:%Y%m%dT%H%M%S%fZ}-{run_id}.json"
    steps = [(False, p) for p in preview.diff.remove] + [(True, p) for p in preview.diff.add]
    actions = [{"action": "add" if present else "remove", "place": p.record(),
                "status": "pending"} for present, p in steps]
    report = dict(runId=run_id, listId=preview.list_id, sourceUrl=preview.published.source_url,
                  targetKey=preview.target_key, listName=preview.name,
                  previewTime=preview.time.isoformat(), publishedVersion=preview.published.version,
                  onlineOnly=[p.record() for p in preview.diff.remove], actions=actions,
                  verification="skipped" if preview.skip_verify else "unverified")
    write_json(path, report)
    emit(f"Backup: {path}")
    try:
        for action, (present, place) in zip(actions, steps):
            action["status"] = "unknown"
            try:
                result = adapter.set_membership(preview.target_key, place, present)
                if not isinstance(result, Outcome) or result.status not in (
                        "changed", "already", "failed", "unknown", "session_lost"):
                    raise ValueError("Invalid adapter outcome")
            except Exception as error:
                # Unexpected exceptions offer no guarantee the session is still safe.
                result = Outcome("session_lost", str(error))
            action.update(status=result.status, error=result.error)
            if result.status == "session_lost":
                break
        else:
            if not preview.skip_verify:
                _verify(adapter, preview, report)
    except KeyboardInterrupt:
        report["interrupted"] = True
        raise
    finally:
        for action in actions:
            if action["status"] == "pending":
                action["status"] = "not_run"
        report["counts"] = dict(Counter(a["status"] for a in actions))
        try:
            write_json(path, report)
        except Exception as error:
            emit(f"Result update failed for {path}: {error}")
            if not report.get("interrupted"):
                raise
        finally:
            emit(report)
    success = all(a["status"] in ("changed", "already") for a in actions)
    return 0 if success and report["verification"] in ("verified", "skipped") else 1


def run_import(list_id, source: Source, adapter: Adapter, *, start, confirm, emit,
               record_dir=Path("import-records"), skip_verify=False):
    """Callbacks supply the two independent user decisions and receive reports."""
    try:
        url = required(source.source_url(list_id), "sourceUrl")
        adapter.open(url)
        if not start():
            emit("Cancelled")
            return 0
        published = source.read(list_id)
        if published.source_url != url:
            raise ValueError("Published sourceUrl changed during login")
        online = adapter.read_current()
        diff = compare(published.places, online)
        preview = Preview(list_id, published, online.target_key, online.name,
                          datetime.now(timezone.utc), diff, skip_verify)
        emit(preview)
        if not published.places and diff.remove:
            raise ValueError("Empty source cannot clear a nonempty list")
        if not diff.remove and not diff.add:
            emit("No changes")
            return 0
        if not confirm():
            emit("Cancelled")
            return 0
        return _apply(adapter, preview, record_dir, emit)
    finally:
        adapter.close()
