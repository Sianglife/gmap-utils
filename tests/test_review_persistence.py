"""Review retention is independent of selecting one place-detail record."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from gmap_utils.apify_details import ObservedRecords
from gmap_utils.place_store import PlaceStore, write_json

A, B = 'https://maps.google.com/a', 'https://maps.google.com/b'
T1, T2, T3 = '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', '2026-12-03T00:00:00Z'


def record(review_id, text='text', when=T1):
    return {'placeId': 'same', 'scrapedAt': when, 'reviews': [
        {'reviewId': review_id, 'text': text, 'publishedAtDate': '2025-01-01'},
    ]}


class ReviewPersistenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'places.json'
        self.store = PlaceStore(self.path)

    def reviews(self, url=A):
        return self.store.lookup(url)['reviews']

    def test_all_chunks_retained_while_latest_details_remain_compatible(self):
        records = [record('one'), record('two', when=T2)]
        before = deepcopy(records)
        self.store.save_details(A, records)
        self.assertEqual({r['data']['reviewId'] for r in self.reviews()}, {'one', 'two'})
        self.assertEqual(self.store.lookup(A)['details'], records[1])
        self.assertEqual(records, before)

    def test_cumulative_across_fetches_and_zero_reviews_does_not_erase(self):
        self.store.save_details(A, [record('one')])
        self.store.save_details(A, [record('two', when=T2)])
        self.store.save_details(A, [{'placeId': 'same', 'scrapedAt': T3, 'reviews': []}])
        self.assertEqual(len(self.reviews()), 2)

    def test_alias_merge_preserves_both_paid_review_sets_in_one_json(self):
        self.store.remember(A)
        self.store.remember(B)
        self.store.save_details(A, [record('one')])
        self.store.save_details(B, [record('two', when=T2)])
        self.assertEqual(self.store.lookup(A), self.store.lookup(B))
        self.assertEqual(len(self.reviews()), 2)
        self.assertEqual(len(list(self.path.parent.glob('*.json'))), 1)

    def test_unchanged_newer_observation_prevents_late_old_edit(self):
        self.store.save_details(A, [record('one', 'current', T1)])
        self.store.save_details(A, [record('one', 'current', T3)])
        self.store.save_details(A, [record('one', 'outdated', T2)])
        self.assertEqual(self.reviews()[0]['data']['text'], 'current')
        self.assertEqual(self.reviews()[0]['fetchedAt'], T3)

    def test_source_observation_metadata_preserved_without_changing_raw_payload(self):
        raw = {'placeId': 'same', 'reviews': [{'reviewId': 'one', 'publishedAtDate': '2020-01-01'}]}
        self.store.save_details(A, ObservedRecords([raw], T2))
        self.assertEqual(self.reviews()[0]['fetchedAt'], T2)
        self.assertEqual(self.reviews()[0]['data']['publishedAtDate'], '2020-01-01')
        before = deepcopy(self.reviews())
        self.store.save_details(A, ObservedRecords([raw], T2))
        self.assertEqual(self.reviews(), before)

    def test_legacy_reviews_migrated_without_inventing_fetch_time(self):
        raw = {'reviewId': 'legacy', 'text': 'legacy'}
        write_json(self.path, {'listIds': [], 'places': {A: {
            'urls': [A], 'placeId': None, 'details': {'reviews': [raw]},
        }}})
        self.store.save_details(A, [record('new')])
        entries = {e['data']['reviewId']: e for e in self.reviews()}
        self.assertIsNone(entries['legacy']['fetchedAt'])
        self.assertEqual(entries['legacy']['data'], raw)

    def test_missing_ids_and_equal_time_conflicts_are_not_lost_locally(self):
        self.store.save_details(A, [record('one', 'first')])
        unknown = {'text': 'no ID'}
        second = record('one', 'conflicting')
        second['reviews'].append(unknown)
        self.store.save_details(A, [second])
        self.assertEqual(len(self.reviews()), 3)
        self.assertIn(unknown, [e['data'] for e in self.reviews()])

    def test_conflicting_place_ids_do_not_assign_reviews_to_wrong_place(self):
        with self.assertRaises(ValueError):
            self.store.save_details(A, [record('one'), {'placeId': 'other', 'reviews': []}])
        self.assertFalse(self.path.exists())
