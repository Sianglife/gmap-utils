"""Resume old capture checkpoints without losing positions or repeating successes."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from gmap_utils.personal_list_crawler import capture_list
from gmap_utils.place_store import PlaceStore, read_json, write_json
from gmap_utils.selenium_list_crawler import ListItem, ListMetadata

LIST = 'https://maps.app.goo.gl/list'
A, B = 'https://maps.google.com/a', 'https://maps.google.com/b'


class ResumeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / 'list.json'
        self.partial = self.root / 'list.partial.json'
        self.places = self.root / 'places.json'
        patcher = patch('gmap_utils.personal_list_crawler.fetch_list_urls')
        self.adapter = patcher.start()
        self.addCleanup(patcher.stop)

    def interrupted(self, *items, total=4):
        def events():
            yield ListMetadata(name='Favorites', expected_count=total)
            yield from items
            raise KeyboardInterrupt
        self.adapter.return_value = events()
        capture_list(LIST, output=self.output, places_path=self.places)
        self.adapter.reset_mock()
        return read_json(self.partial)

    def resume(self, *events, **options):
        self.adapter.return_value = iter(events)
        return capture_list(LIST, output=options.pop('output', self.output),
                            places_path=self.places, resume=True, **options)

    def test_old_checkpoint_retries_failure_skips_successes_and_preserves_identity(self):
        before = self.interrupted(ListItem(A), ListItem(None, error='failed'), ListItem(B), total=3)
        closed = []
        def events():
            try:
                yield ListMetadata(name='Favorites', expected_count=3)
                yield ListItem(A, position=2)
                checkpoint = read_json(self.partial)
                self.assertEqual(checkpoint['succeeded_count'], 3)
                self.assertEqual(checkpoint['failed_count'], 0)
                self.assertEqual([item['position'] for item in checkpoint['items']], [1, 2, 3])
                yield ListMetadata(name='Favorites', expected_count=3, end_reached=True)
            finally:
                closed.append(True)
        self.adapter.return_value = events()
        path = capture_list(LIST, output=self.output, places_path=self.places, resume=True)
        self.adapter.assert_called_once_with(LIST, headless=False, skip_positions=frozenset({1, 3}))
        after = read_json(path)
        self.assertEqual(path, self.output)
        self.assertEqual(after['listId'], before['listId'])
        self.assertEqual(after['capturedAt'], before['capturedAt'])
        self.assertEqual([item['googleMapsUrl'] for item in after['items']], [A, A, B])
        self.assertEqual(after['issues'], [])
        self.assertTrue(after['completed'])
        self.assertFalse(self.partial.exists())
        self.assertEqual(closed, [True])
        self.assertEqual(read_json(self.places)['listIds'], [before['listId']])

    def test_resume_reuses_registered_urls_without_rewriting_store(self):
        self.interrupted(ListItem(A), ListItem(B), ListItem(A), total=3)
        PlaceStore(self.places).save_details(A, [{'placeId': 'known-place'}])
        events = []
        with (patch('gmap_utils.place_store.read_json', wraps=read_json) as reads,
              patch('gmap_utils.place_store.write_json', wraps=write_json) as writes):
            path = self.resume(ListMetadata(expected_count=3),
                               ListMetadata(expected_count=3, end_reached=True),
                               on_progress=events.append)
        self.assertEqual(path, self.output)
        self.assertLessEqual(reads.call_count, 2)
        writes.assert_not_called()
        self.assertEqual([item['placeId'] for item in read_json(path)['items']],
                         ['known-place', None, 'known-place'])
        phases = [event['status'] for event in events if event.get('message')]
        self.assertEqual(phases, ['preparing', 'restoring', 'opening_browser'])

    def test_resume_can_be_stopped_and_resumed_again(self):
        before = self.interrupted(ListItem(A))
        stop = Event()
        def progress(event):
            if event['succeeded'] == 2:
                stop.set()
        self.resume(ListMetadata(expected_count=4), ListItem(B, position=2),
                    cancel_requested=stop.is_set, on_progress=progress)
        middle = read_json(self.partial)
        self.assertEqual(middle['status'], 'interrupted')
        self.assertEqual(middle['succeeded_count'], 2)
        self.assertEqual(middle['discovered_count'], 2)
        path = self.resume(ListMetadata(expected_count=4), ListItem(A, position=3),
                           ListItem(B, position=4), ListMetadata(expected_count=4, end_reached=True))
        self.assertEqual(read_json(path)['succeeded_count'], 4)
        self.assertEqual(read_json(path)['listId'], before['listId'])
        self.assertEqual(self.adapter.call_args.kwargs['skip_positions'], frozenset({1, 2}))

    def test_running_checkpoint_accepts_partial_filename(self):
        before = self.interrupted(ListItem(A), total=2)
        before['status'] = 'running'
        write_json(self.partial, before)
        path = self.resume(ListMetadata(expected_count=2), ListItem(B, position=2),
                           ListMetadata(expected_count=2, end_reached=True), output=self.partial)
        self.assertEqual(path, self.output)
        self.assertTrue(read_json(path)['completed'])

    def test_second_failure_keeps_one_failed_position(self):
        self.interrupted(ListItem(None, error='old error'), ListItem(A), total=2)
        path = self.resume(ListMetadata(expected_count=2), ListItem(None, error='new error', position=1),
                           ListMetadata(expected_count=2, end_reached=True))
        after = read_json(path)
        self.assertEqual(after['failed_count'], 1)
        self.assertEqual(after['discovered_count'], 2)
        self.assertEqual(after['succeeded_count'], 1)
        failures = [issue for issue in after['issues'] if issue['code'] == 'ITEM_URL_FAILED']
        self.assertEqual(failures, [{'code': 'ITEM_URL_FAILED', 'position': 1, 'message': 'new error'}])

    def test_changed_total_stops_before_fetching_any_more_items(self):
        before = self.interrupted(ListItem(A), total=2)
        closed = []
        def events():
            try:
                yield ListMetadata(expected_count=3)
                self.fail('Must close the iterator before clicking another place')
            finally:
                closed.append(True)
        self.adapter.return_value = events()
        path = capture_list(LIST, output=self.output, places_path=self.places, resume=True)
        after = read_json(path)
        self.assertEqual(after['items'], before['items'])
        self.assertEqual(after['expected_count'], 2)
        self.assertIn('LIST_CHANGED', {issue['code'] for issue in after['issues']})
        self.assertFalse(self.output.exists())
        self.assertEqual(closed, [True])
        with self.assertRaisesRegex(ValueError, 'List changed'):
            self.resume()

    def test_resume_repairs_shared_store_failure_without_recapturing_url(self):
        self.adapter.return_value = iter([ListMetadata(expected_count=2), ListItem(A), ListItem(B),
                                         ListMetadata(expected_count=2, end_reached=True)])
        with patch.object(PlaceStore, 'remember', side_effect=OSError('store unavailable')):
            capture_list(LIST, output=self.output, places_path=self.places)
        self.assertIsNone(PlaceStore(self.places).lookup(A))
        with patch('gmap_utils.place_store.write_json', wraps=write_json) as writes:
            path = self.resume(ListMetadata(expected_count=2), ListMetadata(expected_count=2, end_reached=True))
        writes.assert_called_once()
        self.assertTrue(read_json(path)['completed'])
        self.assertIsNotNone(PlaceStore(self.places).lookup(A))
        self.assertIsNotNone(PlaceStore(self.places).lookup(B))
        self.assertEqual(self.adapter.call_args.kwargs['skip_positions'], frozenset({1, 2}))

    def test_resume_can_recheck_a_previously_unknown_total(self):
        self.interrupted(ListItem(A), total=None)
        path = self.resume(ListMetadata(expected_count=2), ListItem(B, position=2),
                           ListMetadata(expected_count=2, end_reached=True))
        self.assertTrue(read_json(path)['completed'])
        self.assertEqual(read_json(path)['issues'], [])

    def test_interruption_while_saving_retried_url_keeps_consistent_resumable_counts(self):
        self.interrupted(ListItem(None, error='failed'), total=1)
        with patch.object(PlaceStore, 'remember', side_effect=KeyboardInterrupt):
            path = self.resume(ListMetadata(expected_count=1), ListItem(A, position=1))
        after = read_json(path)
        self.assertEqual(after['status'], 'interrupted')
        self.assertEqual(after['discovered_count'], 1)
        self.assertEqual(after['succeeded_count'], 1)
        self.assertEqual(after['failed_count'], 0)
        path = self.resume(ListMetadata(expected_count=1), ListMetadata(expected_count=1, end_reached=True))
        self.assertTrue(read_json(path)['completed'])
        self.assertIsNotNone(PlaceStore(self.places).lookup(A))

    def test_wrong_url_or_list_id_preserves_both_files_and_never_opens_browser(self):
        self.interrupted(ListItem(A))
        before = self.partial.read_bytes(), self.places.read_bytes()
        for options in ({'list_url': 'https://maps.app.goo.gl/other'}, {'list_id': 'other'}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                capture_list(options.get('list_url', LIST), output=self.output, places_path=self.places,
                             resume=True, list_id=options.get('list_id'))
            self.assertEqual((self.partial.read_bytes(), self.places.read_bytes()), before)
        self.adapter.assert_not_called()

    def test_malformed_checkpoints_are_rejected_without_overwriting_them(self):
        checkpoint = self.interrupted(ListItem(A))
        for update in ({'items': []}, {'discovered_count': True}, {'capturedAt': 'invalid'},
                       {'items': [None]}, {'issues': 'invalid'}, {'completed': True},
                       {'items': [{**checkpoint['items'][0], 'position': 0}]}):
            with self.subTest(update=update):
                write_json(self.partial, {**checkpoint, **update})
                before = self.partial.read_bytes(), self.places.read_bytes()
                with self.assertRaises(ValueError):
                    self.resume()
                self.assertEqual((self.partial.read_bytes(), self.places.read_bytes()), before)
        self.adapter.assert_not_called()

    def test_resume_requires_explicit_path_and_existing_partial_and_protects_completed_output(self):
        with self.assertRaisesRegex(ValueError, 'explicit output'):
            capture_list(LIST, places_path=self.places, resume=True)
        with self.assertRaises(FileNotFoundError):
            self.resume()
        self.interrupted(ListItem(A))
        with self.assertRaises(FileExistsError):
            capture_list(LIST, output=self.output, places_path=self.places)
        write_json(self.output, {'keep': 'completed output'})
        before = self.output.read_bytes(), self.partial.read_bytes()
        with self.assertRaises(FileExistsError):
            self.resume()
        self.assertEqual((self.output.read_bytes(), self.partial.read_bytes()), before)
        self.adapter.assert_not_called()
