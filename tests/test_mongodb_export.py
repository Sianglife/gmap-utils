"""Same export contract runs against mongomock and opt-in real MongoDB."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import mongomock
from gridfs import GridFS
from mongomock.gridfs import enable_gridfs_integration
from pymongo import MongoClient

from gmap_utils.mongodb_export import (
    ExportConflict, _cas, export_snapshot, full_dump_place, get_list_items, get_reviews, resolve_place,
)
from gmap_utils.place_store import read_json, write_json

A, B, C = [f'https://maps.google.com/{c}' for c in 'abc']
T1, T2, T3 = ['2026-12-0' + str(n) + 'T00:00:00Z' for n in (1, 2, 3)]


def review(review_id='one', text='original', published='2020-01-01'):
    return {'reviewId': review_id, 'text': text, 'publishedAtDate': published}


def place(url=A, place_id=None, when=T1, reviews=None, title='Place'):
    return {'urls': [url], 'placeId': place_id, 'details': {
        'title': title, 'scrapedAt': when, 'reviewsCount': 1000,
        'reviews': [review()] if reviews is None else reviews,
    }}


class MongoExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        enable_gridfs_integration()

    def setUp(self):
        uri = os.environ.get('MONGODB_TEST_URI')
        self.client = MongoClient(uri, serverSelectionTimeoutMS=5000) if uri else mongomock.MongoClient()
        # Atlas limits database names to 38 bytes; retain an 80-bit random suffix.
        self.db = self.client['gmap_export_test_' + uuid4().hex[:20]]
        self.addCleanup(self.client.close)
        # readWrite permits dropping collections, but not necessarily dropDatabase.
        self.addCleanup(self.cleanup_database)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.places = self.root / 'places.json'
        self.snapshot = self.root / 'list.json'
        self.sources = {A: place(A), B: place(B, reviews=[review('two')]), C: place(C, reviews=[])}
        self.list_id = 'favorites'
        self.save()
        self.make_snapshot(A, B, A)

    def cleanup_database(self):
        for name in self.db.list_collection_names():
            self.db.drop_collection(name)

    def save(self):
        write_json(self.places, {'listIds': [self.list_id], 'places': self.sources})

    def make_snapshot(self, *urls, when=T1):
        write_json(self.snapshot, {'listId': self.list_id, 'name': 'Favorites',
                   'sourceUrl': 'https://maps.app.goo.gl/list', 'capturedAt': when,
                   'status': 'completed', 'completed': True,
                   'items': [{'position': i, 'googleMapsUrl': url, 'placeId': None, 'note': None}
                             for i, url in enumerate(urls, 1)]})

    def export(self):
        return export_snapshot(self.snapshot, places_path=self.places, db=self.db)

    def dump(self):
        return full_dump_place(self.places, db=self.db)

    def root_place(self, url=A):
        return self.db.places.find_one({'urls': url, 'canonical': True})

    def test_only_referenced_places_exported_and_json_not_modified(self):
        before = self.places.read_bytes(), self.snapshot.read_bytes()
        report = self.export()
        self.assertEqual(report['status'], 'completed', report)
        self.assertEqual(self.db.places.count_documents({}), 2)
        self.assertEqual(self.db.reviews.count_documents({}), 2)
        self.assertIsNone(self.root_place(C))
        items = get_list_items(self.db, self.list_id)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]['placeRef'], items[2]['placeRef'])
        self.assertEqual(before, (self.places.read_bytes(), self.snapshot.read_bytes()))
        self.assertNotIn('items', self.db.lists.find_one())
        self.assertNotIn('reviews', self.root_place()['details'])

    def test_full_dump_includes_reviews_and_never_modifies_lists(self):
        self.export()
        before = list(self.db.lists.find()), list(self.db[self.list_id].find())
        report = self.dump()
        self.assertEqual(report['status'], 'completed', report)
        self.assertIsNotNone(self.root_place(C))
        self.assertEqual(before, (list(self.db.lists.find()), list(self.db[self.list_id].find())))

    def test_rerun_has_no_duplicates_and_skips_identical_records(self):
        self.export()
        report = self.export()
        self.assertEqual(report['places']['skipped'], 2)
        self.assertEqual(report['reviews']['skipped'], 2)
        self.assertEqual(report['items']['skipped'], 3)
        self.assertEqual(self.db.places.count_documents({}), 2)
        self.assertEqual(self.db.reviews.count_documents({}), 2)

    def test_completed_json_archives_keep_original_bytes_and_distinct_captures(self):
        first = self.snapshot.read_bytes()
        self.export()
        self.export()
        self.make_snapshot(A, when=T2)
        second = self.snapshot.read_bytes()
        self.export()

        archive = GridFS(self.db, collection="list_snapshots")
        files = self.db["list_snapshots.files"].find({"metadata.listId": self.list_id})
        archived = {archive.get(file["_id"]).read() for file in files}
        self.assertEqual(archived, {first, second})
        self.assertEqual(self.db["list_snapshots.files"].count_documents({}), 2)

    def test_google_total_and_db_total_distinct_and_published_date_retained(self):
        self.export()
        doc = self.root_place()
        self.assertEqual((doc['reviewsCount'], doc['storedReviewsCount']), (1000, 1))
        raw = get_reviews(self.db, doc['_id'])[0]
        self.assertEqual(raw['publishedAtDate'], '2020-01-01')
        self.assertEqual(raw['data']['publishedAtDate'], '2020-01-01')
        self.assertEqual(raw['placeRef'], doc['_id'])
        self.assertNotEqual(str(raw['fetchedAt']), raw['publishedAtDate'])

    def test_newer_snapshot_removes_members_but_not_places_or_reviews(self):
        self.export()
        self.make_snapshot(A, when=T2)
        report = self.export()
        self.assertEqual(report['items']['deleted'], 2)
        self.assertEqual(len(get_list_items(self.db, self.list_id)), 1)
        self.assertEqual(self.db.places.count_documents({}), 2)
        self.assertEqual(self.db.reviews.count_documents({}), 2)

    def test_empty_latest_list_removes_all_members_without_deleting_paid_data(self):
        self.export()
        self.make_snapshot(when=T2)
        self.assertEqual(self.export()['status'], 'completed')
        self.assertEqual(get_list_items(self.db, self.list_id), [])
        self.assertEqual(self.db.places.count_documents({}), 2)

    def test_older_list_does_not_overwrite_newer_metadata_or_members(self):
        self.make_snapshot(A, when=T2)
        self.export()
        before = list(self.db.lists.find()), list(self.db[self.list_id].find())
        self.make_snapshot(B, when=T1)
        self.assertEqual(self.export()['listStatus'], 'skipped')
        self.assertEqual(before, (list(self.db.lists.find()), list(self.db[self.list_id].find())))

    def test_same_capture_time_different_content_reports_conflict(self):
        self.export()
        before = list(self.db[self.list_id].find())
        self.make_snapshot(A)
        report = self.export()
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['items']['conflicts'], 1)
        self.assertEqual(before, list(self.db[self.list_id].find()))
        self.assertEqual(self.db.lists.find_one()['exportStatus'], 'completed')

    def test_placeholder_can_insert_without_erasing_existing_valid_details(self):
        self.export()
        existing = self.root_place()['details']
        self.sources[A]['details'] = None
        self.sources[C]['details'] = None
        self.save()
        self.assertEqual(self.dump()['status'], 'completed')
        self.assertEqual(self.root_place()['details'], existing)
        self.assertIsNone(self.root_place(C)['details'])

    def test_old_details_skip_but_unseen_old_reviews_still_insert(self):
        self.sources[A] = place(A, when=T3, title='new')
        self.save()
        self.dump()
        self.sources[A] = place(A, when=T1, reviews=[review('old-unseen')], title='old')
        self.save()
        self.dump()
        self.assertEqual(self.root_place()['details']['title'], 'new')
        self.assertEqual(self.root_place()['storedReviewsCount'], 2)

    def test_equal_timestamp_detail_conflict_preserves_db(self):
        self.dump()
        original = self.root_place()['details']
        self.sources[A]['details']['title'] = 'conflicting'
        self.save()
        report = self.dump()
        self.assertEqual(report['places']['conflicts'], 1)
        self.assertEqual(self.root_place()['details'], original)

    def test_unknown_detail_timestamps_conflict_instead_of_using_export_time(self):
        self.sources[A]['details'].pop('scrapedAt')
        self.save()
        self.dump()
        self.sources[A]['details']['title'] = 'unknown edit'
        self.save()
        self.assertEqual(self.dump()['places']['conflicts'], 1)
        self.assertEqual(self.root_place()['details']['title'], 'Place')

    def test_review_updates_use_fetch_time_not_published_time(self):
        self.dump()
        self.sources[A] = place(A, when=T2, reviews=[review(text='edited', published='2019-01-01')])
        self.save()
        self.dump()
        doc = get_reviews(self.db, self.root_place()['_id'])[0]
        self.assertEqual(doc['data']['text'], 'edited')
        self.assertEqual(doc['publishedAtDate'], '2019-01-01')
        self.sources[A] = place(A, when=T1, reviews=[review(text='late stale', published='2030-01-01')])
        self.save()
        self.dump()
        self.assertEqual(get_reviews(self.db, self.root_place()['_id'])[0]['data']['text'], 'edited')

    def test_unchanged_later_review_observation_blocks_an_intermediate_stale_edit(self):
        self.dump()
        self.sources[A] = place(A, when=T3)
        self.save()
        self.dump()
        self.sources[A] = place(A, when=T2, reviews=[review(text='out of order')])
        self.save()
        self.dump()
        self.assertEqual(get_reviews(self.db, self.root_place()['_id'])[0]['data']['text'], 'original')

    def test_reviews_missing_from_new_source_remain_in_db(self):
        self.dump()
        self.sources[A] = place(A, when=T2, reviews=[])
        self.save()
        self.dump()
        self.assertEqual(self.root_place()['storedReviewsCount'], 1)
        self.assertEqual(len(get_reviews(self.db, self.root_place()['_id'])), 1)

    def test_missing_review_id_preserved_in_source_and_other_reviews_continue(self):
        self.sources[A] = place(A, reviews=[{'text': 'unidentified'}, review('valid')])
        self.save()
        before = self.places.read_bytes()
        report = self.export()
        self.assertEqual(report['reviews']['failed'], 1)
        self.assertEqual(report['listStatus'], 'failed')
        self.assertEqual(self.db.reviews.count_documents({}), 2)
        self.assertEqual(self.places.read_bytes(), before)
        with self.assertRaises(ValueError):
            get_list_items(self.db, self.list_id)

    def test_local_cumulative_reviews_and_legacy_cache_deduplicate(self):
        raw = review()
        self.sources[A]['reviews'] = [{'data': raw, 'fetchedAt': T2},
                                      {'data': review('two-more'), 'fetchedAt': T2}]
        self.save()
        self.dump()
        self.assertEqual(self.root_place()['storedReviewsCount'], 2)
        self.assertEqual(len(get_reviews(self.db, self.root_place()['_id'])), 2)

    def test_same_time_review_content_conflict_does_not_overwrite(self):
        self.dump()
        self.sources[A]['details']['reviews'][0]['text'] = 'conflict'
        self.save()
        report = self.dump()
        self.assertEqual(report['reviews']['conflicts'], 1)
        self.assertEqual(get_reviews(self.db, self.root_place()['_id'])[0]['data']['text'], 'original')

    def test_alias_merging_keeps_old_ids_and_deduplicates_reviews(self):
        self.sources[B]['details']['reviews'] = [review(), review('unique-b')]
        self.save()
        self.export()
        original_ids = [p['_id'] for p in self.db.places.find()]
        old_refs = [i['placeRef'] for i in get_list_items(self.db, self.list_id)]
        self.sources = {A: place(A, 'known', T2, [review()])}
        self.sources[A]['urls'] = [A, B]
        self.save()
        report = self.dump()
        self.assertEqual(report['status'], 'completed', report)
        self.assertEqual(self.db.places.count_documents({}), 2)
        resolved = [resolve_place(self.db, ref)['_id'] for ref in original_ids]
        self.assertEqual(resolved[0], resolved[1])
        self.assertEqual([i['placeRef'] for i in get_list_items(self.db, self.list_id)], old_refs)
        canonical = resolve_place(self.db, original_ids[0])
        self.assertEqual(canonical['storedReviewsCount'], 2)
        self.assertEqual(len(get_reviews(self.db, original_ids[1])), 2)
        self.assertEqual(self.db.reviews.count_documents({'canonical': True}), 2)

    def test_newest_incoming_details_can_disambiguate_older_duplicate_details(self):
        self.sources[A] = place(A, title='old A')
        self.sources[B] = place(B, title='old B')
        self.save()
        self.dump()
        self.sources = {A: place(A, 'known', T3, title='new truth')}
        self.sources[A]['urls'] = [A, B]
        self.save()
        report = self.dump()
        self.assertEqual(report['status'], 'completed', report)
        self.assertEqual(self.root_place()['details']['title'], 'new truth')

    def test_different_known_place_ids_refuse_merge_without_deleting_anything(self):
        self.sources[A]['placeId'], self.sources[B]['placeId'] = 'id-a', 'id-b'
        self.save()
        self.dump()
        self.sources = {A: place(A, 'id-a', T2)}
        self.sources[A]['urls'] = [A, B]
        self.save()
        report = self.dump()
        self.assertEqual(report['places']['conflicts'], 1)
        self.assertEqual(self.db.places.count_documents({'canonical': True}), 3)

    def test_partial_review_write_failure_keeps_success_and_rerun_repairs_count(self):
        from gmap_utils.mongodb_export import _review
        def fail_b(db, root_id, raw, fetched_at, report, writer=None):
            if raw.get('reviewId') == 'two':
                raise OSError('injected write failure')
            return _review(db, root_id, raw, fetched_at, report, writer)
        with patch('gmap_utils.mongodb_export._review', side_effect=fail_b):
            report = self.export()
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(self.db.reviews.count_documents({}), 1)
        self.assertEqual(self.db.lists.find_one()['exportStatus'], 'failed')
        self.assertEqual(self.export()['status'], 'completed')
        self.assertEqual(self.db.reviews.count_documents({}), 2)

    def test_interrupted_item_write_keeps_partial_rows_and_replay_finishes(self):
        def partial(db, snapshot, captured, refs, token, report):
            db[self.list_id].insert_one({'_id': 1, 'version': 0, 'position': 1,
                                        'placeRef': refs[A], 'sourceCapturedAt': captured})
            raise KeyboardInterrupt
        with patch('gmap_utils.mongodb_export._items', side_effect=partial):
            with self.assertRaises(KeyboardInterrupt):
                self.export()
        self.assertEqual(self.db[self.list_id].count_documents({}), 1)
        with self.assertRaises(ValueError):
            get_list_items(self.db, self.list_id)
        self.assertEqual(self.export()['status'], 'completed')
        self.assertEqual(len(get_list_items(self.db, self.list_id)), 3)

    def test_post_response_lost_replay_is_idempotent(self):
        from gmap_utils.mongodb_export import _review
        calls = 0
        def lost(*args, **kwargs):
            nonlocal calls
            result = _review(*args, **kwargs)
            calls += 1
            if calls == 1:
                raise ConnectionError('server wrote, response lost')
            return result
        with patch('gmap_utils.mongodb_export._review', side_effect=lost):
            self.assertEqual(self.export()['status'], 'partial')
        self.assertEqual(self.export()['status'], 'completed')
        self.assertEqual(self.db.reviews.count_documents({}), 2)

    def test_compare_and_set_rejects_stale_writer(self):
        self.dump()
        old = self.root_place()
        _cas(self.db.places, old, {'testValue': 'first'})
        with self.assertRaises(ExportConflict):
            _cas(self.db.places, old, {'testValue': 'stale'})
        self.assertEqual(self.root_place()['testValue'], 'first')

    def test_cas_return_value_cannot_adopt_an_intervening_writers_newer_revision(self):
        self.dump()
        collection = self.db.places
        old = self.root_place()
        original = collection.update_one
        def interleave(*args, **kwargs):
            result = original(*args, **kwargs)
            original({'_id': old['_id']}, {'$set': {'testValue': 'newer'}, '$inc': {'version': 1}})
            return result
        with patch.object(collection, 'update_one', side_effect=interleave):
            own = _cas(collection, old, {'testValue': 'own'})
        self.assertEqual(own['version'], old['version'] + 1)
        self.assertEqual(self.root_place()['testValue'], 'newer')
        with self.assertRaises(ExportConflict):
            _cas(collection, own, {'testValue': 'stale continuation'})

    def test_active_list_writer_is_not_overwritten_and_expired_lease_recovers(self):
        self.export()
        self.db.lists.update_one({'_id': self.list_id}, {'$set': {
            'owner': 'other', 'exportStatus': 'writing',
            'leaseUntil': datetime.now(timezone.utc) + timedelta(minutes=1),
        }})
        self.assertEqual(self.export()['items']['conflicts'], 1)
        self.assertEqual(self.db.lists.find_one()['owner'], 'other')
        self.db.lists.update_one({'_id': self.list_id}, {'$set': {
            'leaseUntil': datetime.now(timezone.utc) - timedelta(seconds=1),
        }})
        self.assertEqual(self.export()['status'], 'completed')

    def assert_expired_item_writer_cannot_pollute_newer_list(self, *new_urls):
        self.make_snapshot(A)
        collection_type = type(self.db[self.list_id])
        original = collection_type.insert_one
        resumed = False

        def resume_after_takeover(collection, *args, **kwargs):
            nonlocal resumed
            if collection.name == self.list_id and not resumed:
                resumed = True
                # Pause after the old writer's lease check, immediately before insert.
                self.db.lists.update_one({'_id': self.list_id}, {'$set': {
                    'leaseUntil': datetime.now(timezone.utc) - timedelta(seconds=1),
                }})
                self.make_snapshot(*new_urls, when=T2)
                newer = self.export()
                self.assertEqual(newer['status'], 'completed', newer)
                self.assertEqual([i['googleMapsUrl'] for i in get_list_items(self.db, self.list_id)],
                                 list(new_urls))
            return original(collection, *args, **kwargs)

        with patch.object(collection_type, 'insert_one', new=resume_after_takeover):
            stale = self.export()
        self.assertTrue(resumed)
        self.assertEqual(stale['status'], 'partial')
        self.assertEqual(stale['items']['conflicts'], 1)
        metadata = self.db.lists.find_one({'_id': self.list_id})
        self.assertEqual(metadata['exportStatus'], 'completed')
        self.assertEqual(metadata['capturedAt'].replace(tzinfo=timezone.utc),
                         datetime.fromisoformat(T2))
        self.assertEqual([i['googleMapsUrl'] for i in get_list_items(self.db, self.list_id)],
                         list(new_urls))

    def test_expired_item_insert_cannot_repopulate_newer_empty_list(self):
        self.assert_expired_item_writer_cannot_pollute_newer_list()

    def test_expired_item_insert_cannot_overwrite_newer_position(self):
        self.assert_expired_item_writer_cannot_pollute_newer_list(B)

    def test_expired_cleanup_cannot_delete_newer_published_members(self):
        self.export()
        self.make_snapshot(A, when=T2)
        collection_type = type(self.db[self.list_id])
        original = collection_type.delete_many
        resumed = False

        def resume_after_takeover(collection, *args, **kwargs):
            nonlocal resumed
            if collection.name == self.list_id and not resumed:
                resumed = True
                self.db.lists.update_one({'_id': self.list_id}, {'$set': {
                    'leaseUntil': datetime.now(timezone.utc) - timedelta(seconds=1),
                }})
                self.make_snapshot(B, when=T3)
                self.assertEqual(self.export()['status'], 'completed')
            return original(collection, *args, **kwargs)

        with patch.object(collection_type, 'delete_many', new=resume_after_takeover):
            stale = self.export()
        self.assertTrue(resumed)
        self.assertEqual(stale['items']['conflicts'], 1)
        items = get_list_items(self.db, self.list_id)
        self.assertEqual([i['googleMapsUrl'] for i in items], [B])
        metadata = self.db.lists.find_one({'_id': self.list_id})
        self.assertEqual(metadata['exportStatus'], 'completed')
        self.assertEqual(items[0]['listVersion'], metadata['publishedVersion'])

    def test_legacy_members_remain_readable_and_migrate_on_export(self):
        self.export()
        collection = self.db[self.list_id]
        legacy = list(collection.find())
        collection.delete_many({})
        for item in legacy:
            item['_id'] = item['position']
            item.pop('listVersion')
            collection.insert_one(item)
        self.db.lists.update_one({'_id': self.list_id}, {'$unset': {'publishedVersion': ''}})
        self.assertEqual([i['googleMapsUrl'] for i in get_list_items(self.db, self.list_id)], [A, B, A])
        report = self.export()
        self.assertEqual(report['status'], 'completed', report)
        self.assertEqual(report['items']['skipped'], 3)
        self.assertEqual(collection.count_documents({}), 3)
        metadata = self.db.lists.find_one({'_id': self.list_id})
        self.assertEqual([i['googleMapsUrl'] for i in get_list_items(self.db, self.list_id)], [A, B, A])
        self.assertTrue(all(i['listVersion'] == metadata['publishedVersion'] for i in collection.find()))

    def test_invalid_sources_fail_before_creating_collections(self):
        for list_id in ['places', 'reviews', 'lists', 'system.bad', '$bad', 'bad.name']:
            snapshot = read_json(self.snapshot)
            snapshot['listId'] = list_id
            write_json(self.snapshot, snapshot)
            with self.assertRaises(ValueError):
                self.export()
        self.assertEqual(self.db.list_collection_names(), [])
        self.make_snapshot(A)
        snapshot = read_json(self.snapshot)
        snapshot.update(status='partial', completed=False)
        write_json(self.snapshot, snapshot)
        with self.assertRaises(ValueError):
            self.export()

    def test_missing_source_alias_and_invalid_position_fail_before_db_writes(self):
        self.make_snapshot('https://missing.example/place')
        with self.assertRaises(ValueError):
            self.export()
        self.make_snapshot(A)
        snapshot = read_json(self.snapshot)
        snapshot['items'][0]['position'] = 0
        write_json(self.snapshot, snapshot)
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.db.list_collection_names(), [])

    def test_document_size_failure_does_not_truncate_source_or_overwrite_db(self):
        self.dump()
        before = self.root_place()['details']
        self.sources[A] = place(A, when=T2, reviews=[review(text='x' * 4096)])
        self.save()
        raw = self.places.read_bytes()
        with patch('gmap_utils.mongodb_export.MAX_BSON', 2048):
            report = self.dump()
        self.assertEqual(report['reviews']['failed'], 1)
        self.assertEqual(self.places.read_bytes(), raw)
        self.assertEqual(get_reviews(self.db, self.root_place()['_id'])[0]['data']['text'], 'original')

    def test_count_recalculation_error_is_repaired_on_replay(self):
        with patch.object(type(self.db.reviews), 'aggregate', side_effect=ConnectionError('count unavailable')):
            self.assertEqual(self.export()['status'], 'partial')
        self.assertEqual(self.root_place()['reviewsCountStatus'], 'pending')
        with self.assertRaises(ValueError):
            get_reviews(self.db, self.root_place()['_id'])
        self.assertEqual(self.export()['status'], 'completed')
        self.assertEqual(self.root_place()['storedReviewsCount'], 1)

    def test_active_review_writer_blocks_competing_review_updates_then_recovers(self):
        self.dump()
        root = self.root_place()
        self.db.places.update_one({'_id': root['_id']}, {'$set': {
            'reviewOwner': 'other', 'reviewLeaseUntil': datetime.now(timezone.utc) + timedelta(minutes=1),
        }})
        report = self.dump()
        self.assertEqual(report['places']['conflicts'], 1)
        self.assertEqual(self.root_place()['reviewOwner'], 'other')
        self.db.places.update_one({'_id': root['_id']}, {'$set': {
            'reviewLeaseUntil': datetime.now(timezone.utc) - timedelta(seconds=1),
        }})
        self.assertEqual(self.dump()['status'], 'completed')
        self.assertIsNone(self.root_place()['reviewOwner'])

    def test_review_count_race_never_publishes_an_outdated_count_as_current(self):
        self.dump()
        original = type(self.db.reviews).aggregate
        raced = False
        def inject(collection, *args, **kwargs):
            nonlocal raced
            result = list(original(collection, *args, **kwargs))
            if not raced:
                raced = True
                self.db.places.update_one({'_id': self.root_place()['_id']}, {'$inc': {'reviewEpoch': 1}})
            return iter(result)
        with patch.object(type(self.db.reviews), 'aggregate', new=inject):
            report = self.dump()
        self.assertEqual(report['places']['conflicts'], 1)
        self.assertEqual(self.root_place()['reviewsCountStatus'], 'pending')
        self.assertEqual(self.dump()['status'], 'completed')
        self.assertEqual(self.root_place()['reviewsCountStatus'], 'current')

    def test_interrupted_place_redirect_merge_is_reconciled_from_retained_documents(self):
        self.export()
        from gmap_utils.mongodb_export import _cas
        triggered = False
        def crash(collection, old, fields):
            nonlocal triggered
            value = _cas(collection, old, fields)
            if fields.get('canonical') is False and 'mergedInto' in fields and not triggered:
                triggered = True
                raise KeyboardInterrupt
            return value
        self.sources = {A: place(A, 'same', T3)}
        self.sources[A]['urls'] = [A, B]
        self.save()
        with patch('gmap_utils.mongodb_export._cas', side_effect=crash):
            with self.assertRaises(KeyboardInterrupt):
                self.dump()
        self.assertEqual(self.db.places.count_documents({}), 2)
        self.assertEqual(self.dump()['status'], 'completed')
        self.assertEqual(self.root_place()['storedReviewsCount'], 2)
        self.assertEqual(len(get_reviews(self.db, self.root_place()['_id'])), 2)

    def test_newest_source_review_resolves_older_duplicate_edit_during_merge(self):
        self.sources[B]['details']['reviews'] = [review(text='old different text')]
        self.save()
        self.export()
        self.sources = {A: place(A, 'same', T3, reviews=[review(text='newest')])}
        self.sources[A]['urls'] = [A, B]
        self.save()
        report = self.dump()
        self.assertEqual(report['status'], 'completed', report)
        self.assertEqual(self.root_place()['storedReviewsCount'], 1)
        self.assertEqual(get_reviews(self.db, self.root_place()['_id'])[0]['data']['text'], 'newest')

    def test_incompatible_existing_index_reports_error_instead_of_silently_skipping(self):
        self.db.places.create_index('urls')
        with self.assertRaisesRegex(ValueError, 'incompatible options'):
            self.dump()
        self.assertEqual(self.db.places.count_documents({}), 0)

    def test_status_aware_queries_reject_changes_during_read(self):
        self.export()
        original = type(self.db.lists).find_one
        reads = 0
        def update_between_checks(collection, *args, **kwargs):
            nonlocal reads
            if collection.name == 'lists':
                reads += 1
                if reads == 2:
                    self.db.lists.update_one({'_id': self.list_id}, {'$inc': {'version': 1}})
            return original(collection, *args, **kwargs)
        with patch.object(type(self.db.lists), 'find_one', new=update_between_checks):
            with self.assertRaises(ExportConflict):
                get_list_items(self.db, self.list_id)
        root = self.root_place()
        reads = 0
        def review_change(collection, *args, **kwargs):
            nonlocal reads
            if collection.name == 'places':
                reads += 1
                if reads == 2:
                    self.db.places.update_one({'_id': root['_id']}, {'$inc': {'reviewEpoch': 1}})
            return original(collection, *args, **kwargs)
        with patch.object(type(self.db.places), 'find_one', new=review_change):
            with self.assertRaises(ExportConflict):
                get_reviews(self.db, root['_id'])

    def test_inconsistent_source_and_detail_place_ids_reject_before_db_writes(self):
        self.sources[A]['placeId'] = 'one'
        self.sources[A]['details']['placeId'] = 'other'
        self.save()
        with self.assertRaises(ExportConflict):
            self.dump()
        self.assertEqual(self.db.list_collection_names(), [])

    def test_missing_connection_settings_error_is_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'MONGODB_URI'):
                full_dump_place(self.places)
