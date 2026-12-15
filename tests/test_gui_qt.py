"""Offscreen Qt tests. They do not substitute for Windows/macOS desktop acceptance."""
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HAS_QT = importlib.util.find_spec('PySide6') is not None
if HAS_QT:
    from gui.qt_runtime import prepare_qt_runtime
    prepare_qt_runtime()
    from PySide6.QtCore import QObject, QSettings, Signal
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtTest import QTest
    from gui.main_window import MainWindow
    from gui.tasks import TaskController
    from gui.pages.jobs import mask_secrets
    from gui.repository import load_repository
    from gmap_utils.place_store import write_json

    class FakeController(QObject):
        busy_changed = Signal(bool)
        event = Signal(dict)
        completed = Signal(dict)
        log = Signal(str)
        def __init__(self):
            super().__init__(); self.busy = False; self.stopping = False; self.stop_count = 0
        def stop(self):
            self.stopping = True; self.stop_count += 1
        def start(self, job):
            if self.busy:
                raise ValueError('busy')
            self.busy = True; self.busy_changed.emit(True)


def wait_until(condition, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError('Qt condition did not complete')


@unittest.skipUnless(HAS_QT, 'Install .[gui] for Qt tests')
class QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        reviews = [{'reviewId': str(i), 'text': f'Review {i}', 'publishedAtDate': '2020-01-01'} for i in range(83)]
        self.url = 'https://maps.google.com/a'
        write_json(self.root / 'places.json', {'listIds': ['favorites'], 'places': {self.url: {
            'urls': [self.url], 'placeId': None, 'details': {'title': 'Fixture place', 'reviews': reviews, 'reviewsCount': 1000},
        }}})
        self.snapshot = self.root / 'list.json'
        write_json(self.snapshot, {'listId': 'favorites', 'capturedAt': '2026-12-01T00:00:00Z',
                                  'status': 'completed', 'completed': True,
                                  'items': [{'position': 4, 'googleMapsUrl': self.url, 'placeId': None}]})
        self.controller = FakeController()
        self.window = MainWindow(workspace=self.root, controller=self.controller,
                                 settings=QSettings(str(self.root / 'settings.ini'), QSettings.Format.IniFormat))
        self.window.show()
        self.addCleanup(self.close_window)
        wait_until(lambda: not self.window.loads)

    def test_browse_list_file_loads_and_tracks_selected_json(self):
        with patch('gui.main_window.QFileDialog.getOpenFileName', return_value=(str(self.snapshot), 'JSON (*.json)')):
            self.window.choose_list_file()
        self.assertEqual(self.window.lists_dir.text(), str(self.snapshot))
        self.window.reload()
        wait_until(lambda: not self.window.loads)
        self.assertIn(str(self.snapshot), self.window.repo.snapshots)
        before = self.window.file_stamp()
        self.snapshot.write_text('{}', encoding='utf-8')
        self.assertNotEqual(self.window.file_stamp(), before)
        with patch('gui.main_window.QFileDialog.getOpenFileName', return_value=('', '')):
            self.window.choose_list_file()
        self.assertEqual(self.window.lists_dir.text(), str(self.snapshot))

    def close_window(self):
        self.controller.busy = False
        self.window.close()
        self.app.processEvents()

    def test_crawl_modes_have_no_headless_option_in_requests(self):
        page = self.window.crawl
        page.requested.disconnect(self.window.start_job)
        requests = []
        page.requested.connect(requests.append)
        self.assertNotIn('瀏覽器', [label for label, widget in page.rows])
        for mode in range(page.mode.count()):
            page.mode.setCurrentIndex(mode)
            page.submit()
            self.assertNotIn('headless', requests[-1])

    def test_resume_checkbox_uses_existing_file_picker_and_only_applies_to_capture(self):
        page = self.window.crawl
        page.requested.disconnect(self.window.start_job)
        requests = []
        page.requested.connect(requests.append)
        page.output.edit.setText('list.partial.json')
        page.resume.setChecked(True)
        self.assertFalse(page.output.save)
        for mode in ('capture', 'all'):
            page.mode.setCurrentIndex(page.mode.findData(mode))
            self.assertTrue(page.resume.isEnabled())
            page.submit()
            self.assertTrue(requests[-1]['resume'])
            self.assertEqual(requests[-1]['output'], 'list.partial.json')
        page.mode.setCurrentIndex(page.mode.findData('enrich'))
        self.assertFalse(page.resume.isEnabled())
        page.submit()
        self.assertNotIn('resume', requests[-1])
        page.resume.setChecked(False)
        self.assertTrue(page.output.save)

    def test_logs_default_collapsed_and_keep_messages_when_toggled(self):
        w = self.window
        self.assertFalse(w.log_toggle.isChecked())
        self.assertFalse(w.logs.isVisible())
        self.controller.log.emit('Message while collapsed')
        w.log_toggle.click()
        self.assertTrue(w.logs.isVisible())
        self.assertIn('Message while collapsed', w.logs.toPlainText())
        w.log_toggle.click()
        self.assertFalse(w.logs.isVisible())
        self.controller.log.emit('Another message')
        w.log_toggle.click()
        self.assertTrue(w.logs.isVisible())
        self.assertIn('Message while collapsed', w.logs.toPlainText())
        self.assertIn('Another message', w.logs.toPlainText())

    def test_four_pages_bidirectional_links_and_return_state(self):
        w = self.window
        self.assertEqual(w.tabs.count(), 4)
        w.tabs.setCurrentIndex(2)
        w.lists_table.search.setText('favorites')
        w.open_list('favorites')
        self.assertEqual(w.items.model.item(0, 0).text(), '4')
        w.open_item(0)
        self.assertEqual(w.route[0], 'place')
        self.assertEqual(w.memberships.model.rowCount(), 1)
        w.open_list('favorites', str(self.snapshot))
        self.assertEqual(w.route[0], 'list')
        w.back(); self.assertEqual(w.route[0], 'place')
        w.back(); self.assertEqual(w.route[0], 'list')
        w.back(); self.assertEqual(w.tabs.currentIndex(), 2)
        self.assertEqual(w.lists_table.search.text(), 'favorites')

    def test_reviews_default_70_then_load_local_without_starting_job(self):
        w = self.window; w.open_place(self.url)
        self.assertIn('70 / 83', w.review_label.text())
        w.load_more_reviews()
        self.assertIn('83 / 83', w.review_label.text())
        self.assertFalse(w.more_reviews.isEnabled())
        self.assertFalse(self.controller.busy)
        w.go_crawl()
        self.assertEqual(w.tabs.currentIndex(), 0)
        self.assertFalse(w.crawl.rich.isChecked())

    def test_shared_job_slot_disables_both_start_buttons_even_when_stopping(self):
        self.controller.start({})
        self.assertFalse(self.window.crawl.start.isEnabled())
        self.assertFalse(self.window.export.start.isEnabled())
        self.controller.stop()
        self.assertFalse(self.window.export.start.isEnabled())
        self.assertTrue(self.window.places_table.isEnabled())
        self.controller.busy = False; self.controller.busy_changed.emit(False)
        self.assertTrue(self.window.export.start.isEnabled())

    def test_safe_close_is_default_and_window_waits_for_worker_cleanup(self):
        self.controller.start({})
        defaults = []
        def choose(box):
            defaults.append(box.defaultButton().text())
            return 0
        with (patch.object(QMessageBox, 'exec', new=choose),
              patch.object(QMessageBox, 'clickedButton', new=lambda box: box.defaultButton())):
            self.window.close()
        self.assertEqual(defaults, ['安全停止後關閉'])
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.pending_close)
        self.assertEqual(self.controller.stop_count, 1)
        self.controller.busy = False; self.controller.busy_changed.emit(False)
        self.assertFalse(self.window.isVisible())

    def test_cancel_close_keeps_task_running(self):
        self.controller.start({})
        with (patch.object(QMessageBox, 'exec', return_value=0),
              patch.object(QMessageBox, 'clickedButton', return_value=None)):
            self.window.close()
        self.assertFalse(self.window.pending_close)
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.controller.stop_count, 0)

    def test_wrong_generation_and_changed_sources_cannot_replace_current_view(self):
        w = self.window
        old = w.repo
        w.source_changed()
        w.loaded(w.generation - 1, load_repository(self.root / 'other'))
        self.assertIs(w.repo, old)
        w.refresh_timer.stop()

    def test_export_preview_includes_all_local_reviews_not_just_page(self):
        self.assertIn('83', self.window.export.preview.text())
        self.assertIn('listId: favorites', self.window.export.snapshot_info.text())
        self.window.export.file.edit.setText('list.json')
        self.assertIn('83', self.window.export.preview.text())

    def test_manual_export_source_outside_scan_is_loaded_before_preview(self):
        directory = self.root / 'not-scanned'; directory.mkdir()
        snapshot = directory / 'outside.json'
        snapshot.write_bytes(self.snapshot.read_bytes())
        self.window.export.file.edit.setText('not-scanned/outside.json')
        wait_until(lambda: str(snapshot) in self.window.repo.snapshots)
        self.assertIn(str(snapshot), self.window.export.snapshot_info.text())
        self.assertIn('83', self.window.export.preview.text())
        self.window.export.scope.setCurrentIndex(1)
        self.assertFalse(self.window.export.snapshot.isEnabled())
        self.assertIn('83', self.window.export.preview.text())

    def test_completed_artifact_retires_missing_partial_source(self):
        partial = self.root / 'list.partial.json'
        partial.write_bytes(self.snapshot.read_bytes())
        self.window.task_event({'type': 'progress', 'path': str(partial)})
        self.window.refresh_timer.stop()
        self.window.reload()
        wait_until(lambda: not self.window.loads)
        partial.unlink()
        self.window.task_finished({'status': 'completed', 'path': str(self.snapshot)})
        wait_until(lambda: not self.window.loads)
        self.assertNotIn(str(partial), self.window.extra_paths)
        self.assertNotIn(str(partial), self.window.repo.snapshots)
        self.assertFalse(self.window.repo.stale)

    def test_unknown_fields_and_view_preferences(self):
        self.window.open_place(self.url)
        self.assertIn('地址：未知', self.window.place_info.toPlainText())
        self.window.tabs.setCurrentIndex(3)
        self.window.places_table.search.setText('Fixture')
        self.window.close()
        self.assertEqual(self.window.settings.value('tab', type=int), 3)
        self.assertEqual(self.window.settings.value('places_search'), 'Fixture')
        self.assertIsNotNone(self.window.settings.value('geometry'))

    def test_task_progress_zero_total_is_not_unknown(self):
        self.window.task_event({'type': 'progress', 'expected': 0, 'processed': 0})
        self.assertIn('/ 0', self.window.status.text())
        self.window.refresh_timer.stop()

    def test_capture_progress_message_appears_in_status_and_log(self):
        message = '正在核對 225 筆已擷取地點的本機資料…'
        self.controller.event.emit({'type': 'progress', 'stage': 'capture', 'status': 'restoring',
                                    'processed': 254, 'expected': 465, 'message': message})
        self.assertIn(message, self.window.status.text())
        self.assertIn('254 / 465', self.window.status.text())
        self.assertIn(message, self.window.logs.toPlainText())
        self.window.refresh_timer.stop()

    def test_mode_fields_are_disabled_when_not_applicable(self):
        page = self.window.crawl
        from gmap_utils.operation import DEFAULT_MAX_REVIEWS
        self.assertEqual(page.limit.value(), DEFAULT_MAX_REVIEWS)
        self.assertFalse(page.limit.isEnabled())
        page.mode.setCurrentIndex(1)
        self.assertTrue(page.limit.isEnabled())
        self.assertFalse(page.url.isEnabled())
        self.assertTrue(page.snapshot.isEnabled())

    def test_secrets_are_never_echoed_in_logs(self):
        with patch.dict(os.environ, {'APIFY_TOKEN': 'hidden-token', 'MONGODB_URI': 'mongodb://user:password@server'}):
            masked = mask_secrets('hidden-token mongodb://user:password@server?secret=value')
        self.assertNotIn('password', masked)
        self.assertNotIn('hidden-token', masked)


@unittest.skipUnless(HAS_QT, 'Install .[gui] for Qt tests')
class ProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '資料 folder'; self.root.mkdir()
        self.fixture = Path(__file__).parent / 'fixtures' / 'gui_worker.py'
        self.controller = TaskController(worker_arguments=[str(self.fixture)])
        self.results = []
        self.controller.completed.connect(self.results.append)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        if self.controller.busy:
            self.controller.stop()
            wait_until(lambda: not self.controller.busy)

    def start(self, **extra):
        return self.controller.start({'mode': 'capture', 'workspace': str(self.root),
                                      'list_url': 'https://maps.app.goo.gl/test', **extra})

    def test_real_qprocess_single_slot_and_cooperative_stop(self):
        events = []
        self.controller.event.connect(events.append)
        self.start()
        with self.assertRaises(ValueError):
            self.start()
        wait_until(lambda: any(e.get('stage') == '測試' for e in events))
        self.controller.stop()
        self.assertTrue(self.controller.busy)
        wait_until(lambda: not self.controller.busy)
        self.assertEqual(self.results[0]['status'], 'stopped')

    def test_stop_requested_before_process_started_is_delivered(self):
        self.start(); self.controller.stop()
        wait_until(lambda: not self.controller.busy)
        self.assertEqual(self.results[0]['status'], 'stopped')

    def test_crash_and_invalid_protocol_never_claim_success(self):
        for language in ['crash', 'bad']:
            self.results.clear()
            self.start(language=language)
            wait_until(lambda: not self.controller.busy)
            self.assertEqual(self.results[0]['status'], 'failed')

    def test_fragmented_utf8_and_protocol_validation(self):
        event = json.dumps({'type': 'progress', 'stage': '中文'}, ensure_ascii=False).encode() + b'\n'
        received = []; self.controller.event.connect(received.append)
        for byte in event:
            self.controller.feed(bytes([byte]))
        self.assertEqual(received[0]['stage'], '中文')
        self.controller.feed(b'{"type":"result","status":"completed"}\n')
        self.controller.feed(b'{"type":"result","status":"completed"}\n')
        self.assertIsNotNone(self.controller._error)

    def real_sources(self):
        urls = ['https://maps.google.com/a', 'https://maps.google.com/b']
        write_json(self.root / 'places.json', {'places': {u: {'urls': [u], 'placeId': None,
            'details': {'title': u, 'scrapedAt': '2026-12-01T00:00:00Z',
                        'reviews': [{'reviewId': u, 'text': 'Saved review'}]}} for u in urls}})
        write_json(self.root / 'list.json', {'listId': 'worker-fixture', 'completed': True,
            'status': 'completed', 'capturedAt': '2026-12-01T00:00:00Z',
            'items': [{'position': 1, 'googleMapsUrl': urls[0]}]})
        self.controller.worker_arguments = ['-m', 'gui.worker']
        return {'workspace': str(self.root), 'snapshot': 'list.json'}

    def test_production_worker_cached_enrich_without_apify_credentials(self):
        job = self.real_sources()
        with patch.dict(os.environ, {'APIFY_TOKEN': '', 'PYTHONIOENCODING': 'ascii'}):
            self.controller.start({**job, 'mode': 'enrich'})
            wait_until(lambda: not self.controller.busy)
        self.assertEqual(self.results[0]['status'], 'completed', self.results)
        self.assertEqual(self.results[0]['report']['skipped'], 1)

    @unittest.skipUnless(os.environ.get('MONGODB_TEST_URI'), 'Opt-in real MongoDB worker integration')
    def test_production_worker_real_mongodb_single_and_full_export(self):
        from pymongo import MongoClient
        from uuid import uuid4
        job = self.real_sources()
        client = MongoClient(os.environ['MONGODB_TEST_URI'], serverSelectionTimeoutMS=5000)
        name = 'gmap_gui_test_' + uuid4().hex[:20]
        db = client[name]
        self.addCleanup(client.close)
        def clean():
            for collection in db.list_collection_names():
                db.drop_collection(collection)
        self.addCleanup(clean)
        with patch.dict(os.environ, {'MONGODB_URI': os.environ['MONGODB_TEST_URI']}):
            for mode, expected_places in [('export', 1), ('full_dump_place', 2)]:
                self.results.clear()
                self.controller.start({**job, 'mode': mode, 'database': name})
                wait_until(lambda: not self.controller.busy)
                self.assertEqual(self.results[0]['status'], 'completed', self.results)
                self.assertEqual(db.places.count_documents({'canonical': True}), expected_places)
                self.assertEqual(db.reviews.count_documents({}), expected_places)
                self.assertEqual(db.lists.count_documents({}), 1)
