"""The standalone exporter and optional main hook never restart a failed crawl."""

import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import call, patch

from gmap_utils.mongo_cli import main as export_main
from main import main
from gmap_utils.config import Settings

OK = {'status': 'completed', 'errors': [], 'items': {}, 'listStatus': 'completed'}
ENRICH = {'succeeded': 1, 'failed': 0, 'skipped': 0, 'errors': []}
COMPLETE = {'status': 'completed', 'completed': True}


class MongoCliTests(unittest.TestCase):
    def setUp(self):
        for target in ['main.load_settings', 'gmap_utils.mongo_cli.load_settings']:
            p = patch(target, return_value=Settings(uri='mongodb://example.invalid', database='default'))
            p.start()
            self.addCleanup(p.stop)
        for redirect in [redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())]:
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)

    def test_standalone_single_and_full_dump_forward_options(self):
        with patch('gmap_utils.mongo_cli.export_snapshot', return_value=OK) as single:
            self.assertEqual(export_main(['export', 'list.json', '--places', 'p.json', '--database', 'test']), 0)
        single.assert_called_once_with(Path('list.json'), places_path=Path('p.json'), uri='mongodb://example.invalid', database='test')
        with patch('gmap_utils.mongo_cli.full_dump_place', return_value=OK) as full:
            self.assertEqual(export_main(['full_dump_place', '--places', 'p.json']), 0)
        full.assert_called_once_with(Path('p.json'), uri='mongodb://example.invalid', database='default')

    def test_standalone_failure_and_interrupt_exit_codes(self):
        with patch('gmap_utils.mongo_cli.full_dump_place', return_value={'status': 'partial'}):
            self.assertEqual(export_main(['full_dump_place']), 1)
        for error, code in [(ValueError('bad settings'), 1), (KeyboardInterrupt(), 130)]:
            with patch('gmap_utils.mongo_cli.full_dump_place', side_effect=error):
                self.assertEqual(export_main(['full_dump_place']), code)

    def test_capture_exports_without_running_enrichment(self):
        with (patch('gmap_utils.services.capture_list', return_value=Path('actual.json')),
              patch('gmap_utils.services.read_json', return_value=COMPLETE),
              patch('gmap_utils.services.enrich_snapshot') as enrich,
              patch('gmap_utils.services.export_snapshot', return_value=OK) as export):
            self.assertEqual(main(['capture', 'https://example.com/list', '--exportMongo']), 0)
        enrich.assert_not_called()
        export.assert_called_once_with(Path('actual.json'), places_path=Path('places.json'), uri='mongodb://example.invalid', database='default')

    def test_all_and_enrich_export_saved_details_and_keep_partial_apify_failure_exit(self):
        for command in [['all', 'https://example.com/list'], ['enrich', 'actual.json']]:
            with (
                self.subTest(command=command),
                patch('gmap_utils.services.capture_list', return_value=Path('actual.json')),
                patch('gmap_utils.services.read_json', return_value=COMPLETE),
                patch('gmap_utils.services.enrich_snapshot', return_value={**ENRICH, 'failed': 1}) as enrich,
                patch('gmap_utils.services.export_snapshot', return_value=OK) as export,
            ):
                calls = []
                enrich.side_effect = lambda *a, **kw: calls.append('enrich') or {**ENRICH, 'failed': 1}
                export.side_effect = lambda *a, **kw: calls.append('export') or OK.copy()
                self.assertEqual(main([*command, '--exportMongo', '--places', 'p.json']), 1)
                options = dict(places_path=Path('p.json'), uri='mongodb://example.invalid', database='default')
                if command[0] == 'all':
                    self.assertEqual(calls, ['export', 'enrich', 'export'])
                    self.assertEqual(export.call_args_list, [
                        call(Path('actual.json'), **options),
                        call(Path('actual.json'), publish_list=False, **options),
                    ])
                else:
                    self.assertEqual(calls, ['enrich', 'export'])
                    export.assert_called_once_with(Path('actual.json'), **options)

    def test_capture_incomplete_or_interrupt_never_auto_exports(self):
        for snapshot, expected in [({'status': 'partial', 'completed': False}, 1),
                                   ({'status': 'interrupted', 'completed': False}, 130)]:
            with (patch('gmap_utils.services.capture_list', return_value=Path('actual.json')),
                  patch('gmap_utils.services.read_json', return_value=snapshot),
                  patch('gmap_utils.services.export_snapshot') as export):
                self.assertEqual(main(['all', 'https://example.com/list', '--exportMongo']), expected)
                export.assert_not_called()
        with (patch('gmap_utils.services.enrich_snapshot', side_effect=KeyboardInterrupt),
              patch('gmap_utils.services.export_snapshot') as export):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 130)
            export.assert_not_called()

    def test_default_exports_and_explicit_disable_skips(self):
        with (patch('gmap_utils.services.capture_list', return_value=Path('actual.json')),
              patch('gmap_utils.services.read_json', return_value=COMPLETE),
              patch('gmap_utils.services.enrich_snapshot', return_value=ENRICH),
              patch('gmap_utils.services.export_snapshot', return_value=OK) as export):
            self.assertEqual(main(['enrich', 'list.json']), 0)
            export.assert_called_once()
            export.reset_mock()
            self.assertEqual(main(['enrich', 'list.json', '--no-export-mongo']), 0)
            self.assertEqual(main(['all', 'https://example.com/list', '--no-export-mongo']), 0)
            export.assert_not_called()

    def test_export_failure_after_success_is_nonzero_without_repeating_enrichment(self):
        with (patch('gmap_utils.services.enrich_snapshot', return_value=ENRICH) as enrich,
              patch('gmap_utils.services.export_snapshot', side_effect=ConnectionError('DB offline')) as export):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 1)
            enrich.assert_called_once()
            export.assert_called_once()

    def test_batch_style_partial_status_is_not_masked_by_successful_export(self):
        with (patch('gmap_utils.services.enrich_snapshot', return_value={**ENRICH, 'status': 'partial'}),
              patch('gmap_utils.services.export_snapshot', return_value=OK)):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 1)
