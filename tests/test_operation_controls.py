"""Cancellation preserves successful writes and does not start the next paid action."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4
import unittest
from unittest.mock import patch

import mongomock
from pymongo import MongoClient
from gmap_utils.operation import OperationCancelled, operation_control, check_cancelled
from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.mongodb_export import export_snapshot, full_dump_place
from gmap_utils.place_store import read_json, write_json, PlaceStore
from gmap_utils.selenium_list_crawler import ListMetadata, ListItem

A, B = 'https://maps.google.com/a', 'https://maps.google.com/b'


class OperationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.places = self.root / 'places.json'
        self.snapshot = self.root / 'list.json'
        write_json(self.snapshot, {'listId': 'test-list', 'capturedAt': '2026-12-01T00:00:00Z',
            'status': 'completed', 'completed': True,
            'items': [{'position': i, 'googleMapsUrl': u} for i, u in enumerate([A, B], 1)]})
        self.stop = Event()

    def database(self):
        uri = os.environ.get('MONGODB_TEST_URI')
        client = MongoClient(uri, serverSelectionTimeoutMS=5000) if uri else mongomock.MongoClient()
        db = client['gmap_gui_test_' + uuid4().hex[:20]]
        self.addCleanup(client.close)
        def clean():
            for name in db.list_collection_names():
                db.drop_collection(name)
        self.addCleanup(clean)
        return db

    def test_capture_stops_after_durable_checkpoint_and_closes_iterator(self):
        closed = []
        def events():
            try:
                yield ListMetadata(name='Test', expected_count=2)
                yield ListItem(A)
                self.fail('Second item must not start after the stop request')
            finally:
                closed.append(True)
        def progress(e):
            if e['processed'] == 1:
                self.stop.set()
        with patch('gmap_utils.personal_list_crawler.fetch_list_urls', return_value=events()):
            path = capture_list('https://maps.app.goo.gl/list', output=self.root / 'capture.json',
                places_path=self.places, cancel_requested=self.stop.is_set, on_progress=progress)
        self.assertEqual(read_json(path)['status'], 'interrupted')
        self.assertEqual(read_json(path)['items'][0]['googleMapsUrl'], A)
        self.assertEqual(closed, [True])

    def test_enrich_waiting_response_is_saved_then_next_url_is_not_started(self):
        def fetched(*args, **kw):
            self.stop.set()
            return [{'placeId': 'paid', 'reviews': [{'reviewId': 'r', 'text': 'paid result'}]}]
        with patch('gmap_utils.personal_list_crawler.fetch_place_details', side_effect=fetched) as fetch:
            with self.assertRaises(OperationCancelled):
                enrich_snapshot(self.snapshot, places_path=self.places, cancel_requested=self.stop.is_set)
        fetch.assert_called_once()
        self.assertEqual(PlaceStore(self.places).lookup(A)['placeId'], 'paid')
        self.assertEqual(len(PlaceStore(self.places).lookup(A)['reviews']), 1)
        self.assertIsNone(PlaceStore(self.places).lookup(B))

    def test_export_cancel_retains_writes_and_releases_leases_then_replays(self):
        store = PlaceStore(self.places)
        for url in [A, B]:
            store.remember(url)
        db = self.database()
        def progress(e):
            if e.get('processed') == 1:
                self.stop.set()
        with self.assertRaises(OperationCancelled):
            export_snapshot(self.snapshot, places_path=self.places, db=db,
                            cancel_requested=self.stop.is_set, on_progress=progress)
        self.assertEqual(db.places.count_documents({}), 1)
        self.assertEqual(db.lists.find_one()['exportStatus'], 'failed')
        self.assertIsNone(db.lists.find_one()['owner'])
        self.assertEqual(export_snapshot(self.snapshot, places_path=self.places, db=db)['status'], 'completed')

    def test_cancel_in_review_group_releases_review_lease_and_marks_count_pending(self):
        PlaceStore(self.places).save_details(A, [{'reviews': [{'reviewId': 'one'}, {'reviewId': 'two'}]}])
        db = self.database()
        from gmap_utils.mongodb_export import _review
        def one_then_stop(*a, **kw):
            result = _review(*a, **kw)
            self.stop.set()
            return result
        with patch('gmap_utils.mongodb_export._review', side_effect=one_then_stop):
            with self.assertRaises(OperationCancelled):
                full_dump_place(self.places, db=db, cancel_requested=self.stop.is_set)
        self.assertEqual(db.reviews.count_documents({}), 1)
        self.assertIsNone(db.places.find_one()['reviewOwner'])
        self.assertEqual(db.places.find_one()['reviewsCountStatus'], 'pending')
        self.assertEqual(full_dump_place(self.places, db=db)['status'], 'completed')

    def test_context_does_not_leak_cancel_to_next_cli_operation(self):
        with operation_control(lambda: True):
            with self.assertRaises(OperationCancelled):
                check_cancelled()
        check_cancelled()
