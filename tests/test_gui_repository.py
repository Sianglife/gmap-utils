"""Local data scope and navigation contracts independent of Qt."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gmap_utils.place_store import write_json
from gui.repository import load_repository

A, B, C = ['https://maps.google.com/' + c for c in 'abc']
T1, T2 = '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.place = {'urls': [A, B], 'placeId': 'known', 'details': {'title': 'Place'}}
        self.save()

    def save(self):
        write_json(self.root / 'places.json', {'listIds': ['missing-file'], 'places': {A: self.place}})

    def snapshot(self, name='one.json', list_id='list', when=T1, urls=(A, B), complete=True):
        value = {'listId': list_id, 'capturedAt': when, 'name': 'Favorites',
                 'status': 'completed' if complete else 'partial', 'completed': complete,
                 'items': [{'position': i, 'googleMapsUrl': u, 'placeId': None} for i, u in enumerate(urls, 1)]}
        write_json(self.root / name, value)
        return self.root / name

    def test_aliases_null_snapshot_ids_and_repeated_positions_link_both_ways(self):
        self.snapshot(urls=(B, A, B))
        repo = load_repository(self.root)
        self.assertEqual([p for s, p in repo.memberships(A)], [1, 2, 3])
        self.assertEqual(repo.resolve({'placeId': 'known'}), A)
        self.assertIsNone(repo.resolve({'googleMapsUrl': A, 'placeId': 'contradiction'}))
        self.assertIn('missing-file', repo.all_list_ids())

    def test_latest_complete_only_in_reverse_membership_but_all_versions_browseable(self):
        self.snapshot()
        self.snapshot('new.json', when=T2, urls=(C,))
        self.snapshot('partial.json', when='2026-12-03T00:00:00Z', complete=False)
        repo = load_repository(self.root)
        self.assertEqual(repo.latest['list'].path.name, 'new.json')
        self.assertEqual(repo.memberships(A), [])
        self.assertEqual(len(repo.versions('list')), 3)
        self.assertIsNone(repo.resolve({'googleMapsUrl': C}))

    def test_same_time_different_content_is_not_silently_selected(self):
        self.snapshot()
        self.snapshot('conflicting.json', urls=(C,))
        repo = load_repository(self.root)
        self.assertNotIn('list', repo.latest)
        self.assertTrue(any('衝突' in e for e in repo.errors))

    def test_no_mtime_guess_for_unknown_dates(self):
        self.snapshot(when='unknown')
        repo = load_repository(self.root)
        self.assertNotIn('list', repo.latest)
        self.assertEqual(len(repo.versions('list')), 1)

    def test_unknown_jsons_and_journals_are_not_lists(self):
        write_json(self.root / 'journal.apify.json', {'runId': 'id', 'urls': [A]})
        write_json(self.root / 'config.json', {'key': 'value'})
        self.assertEqual(load_repository(self.root).snapshots, {})

    def test_recursion_extra_paths_and_corrupt_files_have_explicit_scope(self):
        child = self.root / 'child'; child.mkdir()
        self.snapshot('child/deep.json')
        (self.root / 'broken.json').write_text('{bad')
        self.assertEqual(load_repository(self.root).snapshots, {})
        self.assertEqual(len(load_repository(self.root, recursive=True).snapshots), 1)
        self.assertEqual(len(load_repository(self.root, extra_paths=[child / 'deep.json']).snapshots), 1)
        self.assertTrue(load_repository(self.root).errors)

    def test_list_source_accepts_a_single_json_file(self):
        selected = self.snapshot('selected.json')
        self.snapshot('other.json', list_id='other')
        repo = load_repository(self.root, lists_dir=selected)
        self.assertEqual(set(repo.snapshots), {str(selected)})
        self.assertEqual(repo.errors, [])

    def test_bad_refresh_preserves_last_good_data_as_stale_without_mutation(self):
        self.snapshot()
        before = load_repository(self.root)
        (self.root / 'places.json').write_text('{bad')
        (self.root / 'one.json').write_text('{bad')
        after = load_repository(self.root, previous=before)
        self.assertTrue(after.stale)
        self.assertEqual(after.places, before.places)
        self.assertEqual(len(after.snapshots), 1)
        self.assertEqual(before.errors, [])

    def test_accumulated_and_legacy_reviews_dedupe_and_keep_dates(self):
        raw = {'reviewId': 'r', 'text': 'hi', 'publishedAtDate': T1}
        self.place['details']['reviews'] = [raw]
        self.place['details']['scrapedAt'] = T1
        self.place['reviews'] = [{'data': raw, 'fetchedAt': T2}, {'data': {'text': 'no ID'}, 'fetchedAt': T2}]
        self.save()
        entries = load_repository(self.root).reviews(A)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]['data']['publishedAtDate'], T1)
        self.assertEqual(entries[0]['fetchedAt'], T2)

    def test_invalid_legacy_review_shape_does_not_crash_browser(self):
        self.place['details']['reviews'] = 3
        self.save()
        repo = load_repository(self.root)
        self.assertEqual(repo.reviews(A), [])
        self.assertTrue(repo.errors)

    def test_empty_workspace_is_browseable(self):
        other = self.root / 'empty'; other.mkdir()
        repo = load_repository(other)
        self.assertEqual(repo.places, {})
        self.assertEqual(repo.all_list_ids(), [])
