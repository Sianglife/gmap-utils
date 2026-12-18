"""Read-only local JSON discovery, snapshot versions and bidirectional links."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from gmap_utils.place_store import read_json
from gmap_utils.review_data import accumulate, digest, review_entries, timestamp


@dataclass
class Snapshot:
    path: Path
    data: dict

    @property
    def complete(self):
        return self.data.get('status') == 'completed' and self.data.get('completed') is True

    @property
    def label(self):
        return f"{self.data.get('capturedAt', '未知時間')} · {self.data.get('status', '未知')} · {self.path.name}"


@dataclass
class Repository:
    workspace: Path
    places_path: Path
    places: dict = field(default_factory=dict)
    list_ids: list = field(default_factory=list)
    snapshots: dict = field(default_factory=dict)
    latest: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    stale: bool = False
    _urls: dict = field(default_factory=dict)
    _ids: dict = field(default_factory=dict)

    def index(self):
        for key, place in self.places.items():
            for url in place.get('urls', []):
                self._urls.setdefault(url, set()).add(key)
            if place.get('placeId'):
                self._ids.setdefault(place['placeId'], set()).add(key)
        for list_id in self.all_list_ids():
            candidates = [s for s in self.versions(list_id) if s.complete and timestamp(s.data.get('capturedAt'))]
            if not candidates:
                continue
            newest = max(timestamp(s.data['capturedAt']) for s in candidates)
            top = [s for s in candidates if timestamp(s.data['capturedAt']) == newest]
            if len({digest(s.data) for s in top}) > 1:
                self.errors.append(f'{list_id}: 同時間快照內容衝突，請明確選擇版本。')
            else:
                self.latest[list_id] = top[0]
        return self

    def all_list_ids(self):
        return sorted(set(self.list_ids) | {s.data['listId'] for s in self.snapshots.values()})

    def versions(self, list_id):
        minimum = datetime.min.replace(tzinfo=timezone.utc)
        return sorted([s for s in self.snapshots.values() if s.data['listId'] == list_id],
                      key=lambda s: (timestamp(s.data.get('capturedAt')) or minimum, str(s.path)), reverse=True)

    def resolve(self, item):
        candidates = self._urls.get(item.get('googleMapsUrl'), set())
        if len(candidates) == 1:
            key = next(iter(candidates))
            known = self.places[key].get('placeId')
            if known and item.get('placeId') and known != item['placeId']:
                return None
            return key
        if candidates:
            return None
        candidates = self._ids.get(item.get('placeId'), set())
        return next(iter(candidates)) if len(candidates) == 1 else None

    def memberships(self, place_key):
        return [(s, item.get('position')) for s in self.latest.values()
                for item in s.data['items'] if self.resolve(item) == place_key]

    def reviews(self, place_key):
        place = self.places[place_key]
        safe = {**place, 'details': dict(place.get('details') or {})}
        if not isinstance(safe['details'].get('reviews', []), list):
            safe['details']['reviews'] = []
        entries = review_entries(safe)
        valid = [e for e in entries if isinstance(e, dict) and isinstance(e.get('data'), dict)]
        result = accumulate(valid)
        minimum = datetime.min.replace(tzinfo=timezone.utc)
        return sorted(result, key=lambda e: timestamp(e['data'].get('publishedAtDate')) or minimum, reverse=True)

    def title(self, key):
        place = self.places[key]
        details = place.get('details') or {}
        return details.get('title') or next(iter(place.get('urls', [])), key)


def load_repository(workspace, places_path=None, lists_dir=None, extra_paths=(), recursive=False, previous=None):
    workspace = Path(workspace).expanduser().resolve()
    places_path = Path(places_path or workspace / 'places.json').expanduser().resolve()
    directory = Path(lists_dir or workspace).expanduser().resolve()
    repo = Repository(workspace, places_path)
    try:
        raw = read_json(places_path)
        if not isinstance(raw, dict) or not isinstance(raw.get('places'), dict):
            raise ValueError('places.json 缺少 places mapping')
        for key, place in raw['places'].items():
            if (not isinstance(place, dict) or not isinstance(place.get('urls'), list)
                    or not all(isinstance(u, str) for u in place['urls'])
                    or (place.get('details') is not None and not isinstance(place['details'], dict))
                    or not isinstance(place.get('reviews', []), list)
                    or (place.get('placeId') is not None and not isinstance(place['placeId'], str))):
                repo.errors.append(f'{places_path.name}: 略過無效地點 {key}')
                continue
            legacy = (place.get('details') or {}).get('reviews', [])
            if not isinstance(legacy, list):
                repo.errors.append(f'{key}: 舊評論欄位格式無效，原始資料仍可查看。')
            repo.places[key] = place
        repo.list_ids = [i for i in raw.get('listIds', []) if isinstance(i, str)]
    except FileNotFoundError:
        repo.errors.append(f'{places_path}: 尚無地點檔案。')
    except (OSError, ValueError, TypeError) as error:
        repo.errors.append(f'{places_path}: {error}')
        if previous and previous.places_path == places_path:
            repo.places, repo.list_ids, repo.stale = previous.places, previous.list_ids, True
            repo.errors.append('保留上次地點資料，尚未成功刷新。')
    candidates = set(Path(p).expanduser().resolve() for p in extra_paths)
    if directory.is_dir():
        candidates.update(directory.rglob('*.json') if recursive else directory.glob('*.json'))
    elif directory.is_file():
        candidates.add(directory)
    else:
        repo.errors.append(f'{directory}: 清單檔案或目錄不存在。')
    for path in sorted(candidates):
        if path == places_path:
            continue
        try:
            data = read_json(path)
            if not isinstance(data, dict) or not isinstance(data.get('listId'), str) or not isinstance(data.get('items'), list):
                continue
            if not all(isinstance(i, dict) for i in data['items']):
                raise ValueError('清單項目不是物件')
            repo.snapshots[str(path)] = Snapshot(path, data)
        except (OSError, ValueError, TypeError) as error:
            repo.errors.append(f'{path}: {error}')
            if previous and str(path) in previous.snapshots:
                repo.snapshots[str(path)] = previous.snapshots[str(path)]
                repo.stale = True
    return repo.index()
