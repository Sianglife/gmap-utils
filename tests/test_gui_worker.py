from pathlib import Path
import os
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from gui.protocol import validate_job
from gui.worker import run_job
from gmap_utils.operation import OperationCancelled, DEFAULT_MAX_REVIEWS
from gmap_utils.place_store import write_json
from gmap_utils.personal_list_crawler import capture_list
from gmap_utils.selenium_list_crawler import ListMetadata, ListItem


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '資料 folder'; self.root.mkdir()
        self.snapshot = self.root / 'list.json'
        write_json(self.snapshot, {'status': 'completed', 'completed': True, 'items': []})
        self.events = []
        self.stop = Event()
        self.patch = patch('gui.worker.load_dotenv'); self.patch.start(); self.addCleanup(self.patch.stop)

    def job(self, mode='enrich', **kwargs):
        return {'mode': mode, 'workspace': str(self.root), 'snapshot': str(self.snapshot), **kwargs}

    def test_job_paths_resolve_to_workspace_and_defaults_match_backend(self):
        job = validate_job(self.job(snapshot='list.json', output='out.json'))
        self.assertEqual(job['snapshot'], str(self.snapshot))
        self.assertEqual(job['places'], str(self.root / 'places.json'))
        self.assertEqual(job['max_reviews'], DEFAULT_MAX_REVIEWS)

    def test_partial_snapshots_and_secret_payloads_rejected_before_start(self):
        for options in [{'mode': 'bad'}, {'max_reviews': -1}, {'max_reviews': True},
                        {'token': 'secret'}, {'exportMongo': True}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate_job(self.job(**options))
        write_json(self.snapshot, {'status': 'partial', 'completed': False})
        with self.assertRaises(ValueError):
            validate_job(self.job())
        write_json(self.snapshot, [])
        with self.assertRaises(ValueError):
            validate_job(self.job())

    def test_existing_output_and_missing_mongodb_target_rejected_before_start(self):
        for output in ['list.json', 'list.partial.json', 'places.txt']:
            with self.subTest(output=output), self.assertRaises(ValueError):
                validate_job(self.job(mode='capture', list_url='https://maps.app.goo.gl/test', output=output))
        write_json(self.root / 'places.json', {'places': {}})
        with patch.dict(os.environ, {'MONGODB_URI': ''}):
            with self.assertRaisesRegex(ValueError, 'MONGODB_URI'):
                validate_job(self.job(mode='export', database='explicit'))

    def test_capture_does_not_invoke_apify_or_export(self):
        with (patch('gui.worker.capture_list', return_value=self.snapshot) as capture,
              patch('gui.worker.enrich_snapshot') as enrich):
            result = run_job(self.job(mode='capture', list_url='https://maps.app.goo.gl/test', headless=True), self.events.append, self.stop)
        self.assertEqual(result['status'], 'completed')
        capture.assert_called_once()
        self.assertIs(capture.call_args.kwargs['headless'], False)
        enrich.assert_not_called()
        self.assertEqual(self.events[0]['type'], 'artifact')

    def interrupted_capture(self):
        def events():
            yield ListMetadata(expected_count=2)
            yield ListItem('https://maps.google.com/a')
            raise KeyboardInterrupt
        with patch('gmap_utils.personal_list_crawler.fetch_list_urls', return_value=events()):
            capture_list('https://maps.app.goo.gl/test', output=self.root / 'out.json',
                         places_path=self.root / 'places.json')
        return self.job(mode='all', list_url='https://maps.app.goo.gl/test',
                        output='out.partial.json', resume=True)

    def test_all_resumes_partial_in_same_workspace_and_enriches_formal_output(self):
        raw = self.interrupted_capture()
        job = validate_job(raw)
        self.assertEqual(job['output'], str(self.root / 'out.json'))
        with (patch('gmap_utils.personal_list_crawler.fetch_list_urls', return_value=iter([
                  ListMetadata(expected_count=2), ListItem('https://maps.google.com/b', position=2),
                  ListMetadata(expected_count=2, end_reached=True),
              ])) as adapter,
              patch('gui.worker.enrich_snapshot', return_value={'failed': 0}) as enrich):
            result = run_job(raw, self.events.append, self.stop)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['path'], str(self.root / 'out.json'))
        self.assertFalse((self.root / 'out.partial.json').exists())
        adapter.assert_called_once_with('https://maps.app.goo.gl/test', headless=False,
                                        skip_positions=frozenset({1}))
        self.assertEqual(enrich.call_args.args[0], self.root / 'out.json')

    def test_resume_requires_matching_source_and_explicit_output_before_start(self):
        raw = self.interrupted_capture()
        for update in ({'output': ''}, {'list_url': 'https://maps.app.goo.gl/other'},
                       {'list_id': 'other'}, {'resume': 'yes'}, {'mode': 'enrich'},
                       {'output': 'out.json', 'resume': False}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate_job({**raw, **update})

    def test_all_cancel_between_capture_and_enrich_never_starts_paid_call(self):
        def event(e):
            self.stop.set()
        with (patch('gui.worker.capture_list', return_value=self.snapshot),
              patch('gui.worker.enrich_snapshot') as enrich):
            with self.assertRaises(OperationCancelled):
                run_job(self.job(mode='all', list_url='https://maps.app.goo.gl/test'), event, self.stop)
        enrich.assert_not_called()

    def test_stop_on_start_is_deterministic_and_restores_cwd(self):
        before = Path.cwd()
        with patch('gui.worker.capture_list') as capture:
            with self.assertRaises(OperationCancelled):
                run_job(self.job(mode='capture', list_url='https://maps.app.goo.gl/test', stop_on_start=True),
                        self.events.append, self.stop)
        capture.assert_not_called()
        self.assertEqual(Path.cwd(), before)

    def test_export_calls_existing_backend_without_any_crawl(self):
        write_json(self.root / 'places.json', {'places': {}})
        with (patch.dict(os.environ, {'MONGODB_URI': 'mongodb://fixture.invalid'}),
              patch('gmap_utils.mongodb_export.export_snapshot', return_value={'status': 'partial'}) as export,
              patch('gui.worker.capture_list') as capture, patch('gui.worker.enrich_snapshot') as enrich):
            result = run_job(self.job(mode='export', database='explicit'), self.events.append, self.stop)
        export.assert_called_once_with(self.snapshot, places_path=self.root / 'places.json', database='explicit')
        self.assertEqual(result['status'], 'partial')
        capture.assert_not_called(); enrich.assert_not_called()

    def test_full_dump_does_not_need_snapshot_and_restores_cwd_on_error(self):
        write_json(self.root / 'places.json', {'places': {}})
        before = Path.cwd()
        with (patch.dict(os.environ, {'MONGODB_URI': 'mongodb://fixture.invalid'}),
              patch('gmap_utils.mongodb_export.full_dump_place', side_effect=ValueError('DB failure')) as export):
            with self.assertRaises(ValueError):
                run_job(self.job(mode='full_dump_place', snapshot=None, database='explicit'), self.events.append, self.stop)
        export.assert_called_once_with(self.root / 'places.json', database='explicit')
        self.assertEqual(Path.cwd(), before)
