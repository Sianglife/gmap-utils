"""The standalone exporter and optional main hook never restart a failed crawl."""

import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from gmap_utils.mongo_cli import main as export_main
from main import main

OK = {'status': 'completed', 'errors': []}
ENRICH = {'succeeded': 1, 'failed': 0, 'skipped': 0, 'errors': []}
COMPLETE = {'status': 'completed', 'completed': True}


class MongoCliTests(unittest.TestCase):
    def setUp(self):
        for target in ['main.load_dotenv', 'gmap_utils.mongo_cli.load_dotenv']:
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)
        for redirect in [redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())]:
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)

    def test_standalone_single_and_full_dump_forward_options(self):
        with patch('gmap_utils.mongo_cli.export_snapshot', return_value=OK) as single:
            self.assertEqual(export_main(['export', 'list.json', '--places', 'p.json', '--database', 'test']), 0)
        single.assert_called_once_with(Path('list.json'), places_path=Path('p.json'), database='test')
        with patch('gmap_utils.mongo_cli.full_dump_place', return_value=OK) as full:
            self.assertEqual(export_main(['full_dump_place', '--places', 'p.json']), 0)
        full.assert_called_once_with(Path('p.json'), database=None)

    def test_standalone_failure_and_interrupt_exit_codes(self):
        with patch('gmap_utils.mongo_cli.full_dump_place', return_value={'status': 'partial'}):
            self.assertEqual(export_main(['full_dump_place']), 1)
        for error, code in [(ValueError('bad settings'), 1), (KeyboardInterrupt(), 130)]:
            with patch('gmap_utils.mongo_cli.full_dump_place', side_effect=error):
                self.assertEqual(export_main(['full_dump_place']), code)

    def test_capture_exports_without_running_enrichment(self):
        with (patch('main.capture_list', return_value=Path('actual.json')),
              patch('main.read_json', return_value=COMPLETE),
              patch('main.enrich_snapshot') as enrich,
              patch('main.export_snapshot', return_value=OK) as export):
            self.assertEqual(main(['capture', 'https://example.com/list', '--exportMongo']), 0)
        enrich.assert_not_called()
        export.assert_called_once_with(Path('actual.json'), places_path=Path('places.json'))

    def test_all_and_enrich_export_after_partial_apify_failure_keep_failure_exit(self):
        for command in [['all', 'https://example.com/list'], ['enrich', 'actual.json']]:
            with (
                self.subTest(command=command),
                patch('main.capture_list', return_value=Path('actual.json')),
                patch('main.read_json', return_value=COMPLETE),
                patch('main.enrich_snapshot', return_value={**ENRICH, 'failed': 1}) as enrich,
                patch('main.export_snapshot', return_value=OK) as export,
            ):
                calls = []
                enrich.side_effect = lambda *a, **kw: calls.append('enrich') or {**ENRICH, 'failed': 1}
                export.side_effect = lambda *a, **kw: calls.append('export') or OK
                self.assertEqual(main([*command, '--exportMongo', '--places', 'p.json']), 1)
                self.assertEqual(calls, ['enrich', 'export'])
                export.assert_called_once_with(Path('actual.json'), places_path=Path('p.json'))

    def test_capture_incomplete_or_interrupt_never_auto_exports(self):
        for snapshot, expected in [({'status': 'partial', 'completed': False}, 1),
                                   ({'status': 'interrupted', 'completed': False}, 130)]:
            with (patch('main.capture_list', return_value=Path('actual.json')),
                  patch('main.read_json', return_value=snapshot),
                  patch('main.export_snapshot') as export):
                self.assertEqual(main(['all', 'https://example.com/list', '--exportMongo']), expected)
                export.assert_not_called()
        with (patch('main.enrich_snapshot', side_effect=KeyboardInterrupt),
              patch('main.export_snapshot') as export):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 130)
            export.assert_not_called()

    def test_without_flag_existing_commands_do_not_export(self):
        with (patch('main.enrich_snapshot', return_value=ENRICH), patch('main.export_snapshot') as export):
            self.assertEqual(main(['enrich', 'list.json']), 0)
            export.assert_not_called()

    def test_export_failure_after_success_is_nonzero_without_repeating_enrichment(self):
        with (patch('main.enrich_snapshot', return_value=ENRICH) as enrich,
              patch('main.export_snapshot', side_effect=ConnectionError('DB offline')) as export):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 1)
            enrich.assert_called_once()
            export.assert_called_once()

    def test_batch_style_partial_status_is_not_masked_by_successful_export(self):
        with (patch('main.enrich_snapshot', return_value={**ENRICH, 'status': 'partial'}),
              patch('main.export_snapshot', return_value=OK)):
            self.assertEqual(main(['enrich', 'list.json', '--exportMongo']), 1)
