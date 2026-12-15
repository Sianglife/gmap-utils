"""Offline contract tests, including CLI interaction and the pre-mutation record."""

from contextlib import nullcontext, redirect_stdout, redirect_stderr
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import mongomock

import main
from gmap_utils.list_import import Online, Outcome, Place, compare
from gmap_utils.place_store import write_json


URL = "https://maps.app.goo.gl/list"
A, B, C, D = (Place("https://maps.google.com/" + x, x, x) for x in "ABCD")


def online(*places):
    return Online("original", "Favorites", True, len(places), True, places)


class Browser:
    def __init__(self, directory):
        self.directory = directory
        self.places = [B, C]
        self.calls = []
        self.reads = 0
        self.results = {}
        self.closed = False
        self.snapshots = {}

    def open(self, source_url):
        self.url = source_url

    def read_current(self):
        self.reads += 1
        return self.snapshots.get(self.reads, online(*self.places))

    def set_membership(self, target_key, place, present):
        if not self.calls:
            self.initial = json.loads(next(self.directory.glob("*.json")).read_text())
        self.calls.append((target_key, place.place_id, present))
        status = self.results.get(place.place_id)
        if status == "interrupt":
            raise KeyboardInterrupt
        if status:
            return Outcome(status, "test error")
        member = next((p for p in self.places if p.place_id == place.place_id), None)
        if (member is not None) == present:
            return Outcome("already")
        if present:
            self.places.append(place)
        else:
            self.places.remove(member)
        return Outcome("changed")

    def close(self):
        self.closed = True


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.browser = Browser(self.directory)
        self.db = mongomock.MongoClient().test
        self.db.lists.insert_one(dict(_id="favorites", version=2, publishedVersion="v2",
                                      exportStatus="completed", sourceUrl=URL, status="completed",
                                      completed=True, expected_count=2))
        for i, p in enumerate((A, B), 1):
            self.db.places.insert_one(dict(_id=i, urls=[p.url], placeId=p.place_id,
                                           details={"title": p.name}))
            self.db.favorites.insert_one(dict(position=i, listVersion="v2", placeRef=i,
                                              googleMapsUrl=p.url))

    def execute(self, *flags, answers=("", "apply"), code=0):
        output = StringIO()
        with (patch("gmap_utils.import_cli.create_adapter", return_value=self.browser),
              patch("gmap_utils.import_cli._connection", return_value=nullcontext(self.db)),
              patch("builtins.input", side_effect=answers),
              redirect_stdout(output), redirect_stderr(output)):
            result = main.main(["import-list", "favorites", "--record-dir", str(self.directory), *flags])
        self.output = output.getvalue()
        self.assertEqual(result, code, self.output)
        self.assertTrue(self.browser.closed)
        self.assertEqual(self.browser.url, URL)

    def report(self):
        path, = self.directory.glob("*.json")
        return json.loads(path.read_text())

    def test_backup_and_verification(self):
        self.execute()
        self.assertIn("Keep 1, remove 1, add 1", self.output)
        self.assertEqual(self.browser.reads, 2)
        self.assertEqual(self.browser.calls, [("original", "C", False), ("original", "A", True)])
        initial = self.browser.initial
        self.assertEqual(initial["onlineOnly"], [C.record()])
        self.assertEqual(initial["publishedVersion"], "v2")
        self.assertEqual([a["status"] for a in initial["actions"]], ["pending"] * 2)
        self.assertEqual(self.report()["onlineOnly"], initial["onlineOnly"])
        self.assertEqual(self.report()["verification"], "verified")

    def test_cancel_and_eof(self):
        for answers in (["no"], [EOFError()], ["", "yes"], ["", EOFError()]):
            self.execute(answers=answers)
            self.assertIn("Cancelled", self.output)
        self.assertFalse(self.browser.calls)
        self.assertFalse(list(self.directory.iterdir()))

    def test_no_changes(self):
        self.browser.places = [B, A, A]
        self.execute(answers=[""])
        self.assertIn("No changes", self.output)
        self.assertEqual(self.browser.reads, 1)
        self.assertFalse(list(self.directory.iterdir()))

    def test_no_empty_source_clear(self):
        self.db.favorites.delete_many({})
        self.db.lists.update_one({}, {"$set": {"expected_count": 0}})
        self.execute(code=1)
        self.assertIn("Empty source", self.output)
        self.assertFalse(self.browser.calls)
        self.browser.places = []
        self.execute(answers=[""])
        self.assertIn("No changes", self.output)

    def test_invalid_publication(self):
        for field, value in (("exportStatus", "writing"), ("exportStatus", "failed"),
                             ("expected_count", None), ("expected_count", 3), ("publishedVersion", None)):
            old = self.db.lists.find_one_and_update({}, {"$set": {field: value}})
            self.execute(code=1)
            self.db.lists.replace_one({}, old)
        self.assertEqual(self.browser.reads, 0)

    def test_changed_url_during_login(self):
        def answer(prompt):
            self.db.lists.update_one({}, {"$set": {"sourceUrl": "other"}})
            return ""
        self.execute(answers=answer, code=1)
        self.assertIn("sourceUrl changed", self.output)
        self.assertEqual(self.browser.reads, 0)

    def test_redirect_and_alias(self):
        self.db.places.update_one({"_id": 1}, {"$set": {"canonical": False, "mergedInto": 3}})
        self.db.places.insert_one(dict(_id=3, urls=[A.url, "alias"], placeId="A"))
        self.browser.places = [B, Place("alias")]
        self.execute()
        self.assertIn("No changes", self.output)

    def test_invalid_read_and_conflicts(self):
        for bad in (replace(online(), total=None), replace(online(A), total=2),
                    replace(online(), editable=False), replace(online(), reached_end=False),
                    replace(online(), errors=("missing",)), online(Place(A.url, "B")),
                    online(B, Place("other")), online(Place(A.url, "X"), A)):
            self.browser.snapshots[self.browser.reads + 1] = bad
            self.execute(code=1)
        self.assertFalse(self.browser.calls)
        self.assertFalse(list(self.directory.iterdir()))

    def test_one_id_cannot_bridge_unconfirmed_roots(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            compare((Place(A.url), Place(B.url)), online(A, Place(B.url, "A")))

    def test_raw_counts_before_deduplication(self):
        self.db.favorites.insert_one(dict(position=3, listVersion="v2", placeRef=1,
                                          googleMapsUrl=A.url))
        self.db.lists.update_one({}, {"$set": {"expected_count": 3}})
        self.browser.places = [Place(A.url), Place(B.url), Place(B.url)]
        self.execute(answers=[""])
        self.assertIn("Keep 2, remove 0, add 0", self.output)

    def test_overlap_between_source_aliases(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            compare((replace(A, aliases=(B.url,)), B), online(A))

    def test_complete_replacement_failed_adds(self):
        self.browser.places = [C, D]
        self.browser.results = {"A": "failed", "B": "unknown"}
        self.execute(code=1)
        self.assertIn("Complete replacement", self.output)
        self.assertEqual([c[1:] for c in self.browser.calls],
                         [("C", False), ("D", False), ("A", True), ("B", True)])
        self.assertEqual(self.browser.places, [])
        self.assertEqual(self.report()["onlineOnly"], [C.record(), D.record()])
        self.assertEqual(self.report()["verification"], "mismatch")

    def test_frozen_preview(self):
        def answer(prompt):
            if "apply" in prompt:
                self.db.favorites.delete_many({})
                self.browser.places = [A, B, D]
                return "apply"
            return ""
        self.execute(answers=answer, code=1)
        self.assertEqual(self.browser.reads, 2)
        self.assertEqual(self.report()["counts"], {"already": 2})
        self.assertEqual(self.report()["extra"], [D.record()])
        self.assertEqual(self.report()["missing"], [])

    def test_skip_verify(self):
        self.execute("--skip-verify")
        self.assertEqual(self.browser.reads, 1)
        self.assertEqual(self.report()["verification"], "skipped")
        self.assertEqual(self.report()["counts"], {"changed": 2})

    def test_skip_requires_confirmation_per_place(self):
        self.browser.results["C"] = "unknown"
        self.execute("--skip-verify", code=1)
        self.assertEqual(self.report()["counts"], {"unknown": 1, "changed": 1})

    def test_session_loss(self):
        self.browser.results["C"] = "session_lost"
        self.execute(code=1)
        self.assertEqual(self.browser.reads, 1)
        self.assertEqual(self.report()["counts"], {"session_lost": 1, "not_run": 1})
        self.assertEqual(self.report()["verification"], "unverified")

    def test_wrong_target_readback(self):
        self.browser.snapshots[2] = replace(online(A, B), target_key="other")
        self.execute(code=1)
        self.assertEqual(self.report()["verification"], "unverified")

    def test_interrupt(self):
        self.browser.results["A"] = "interrupt"
        self.execute(code=130)
        self.assertEqual(self.report()["counts"], {"changed": 1, "unknown": 1})
        self.assertTrue(self.report()["interrupted"])

    def test_backup_failure(self):
        with patch("gmap_utils.list_import.write_json", side_effect=OSError("disk full")):
            self.execute(code=1)
        self.assertFalse(self.browser.calls)

    def test_result_write_failure(self):
        def save(path, data):
            if path.exists():
                raise OSError("disk full")
            write_json(path, data)
        with patch("gmap_utils.list_import.write_json", side_effect=save):
            self.execute(code=1)
        self.assertEqual(self.report(), self.browser.initial)

    def test_different_run_records(self):
        self.execute()
        self.browser = Browser(self.directory)
        self.execute()
        records = [json.loads(p.read_text()) for p in self.directory.glob("*.json")]
        self.assertEqual(len({r["runId"] for r in records}), 2)

    def test_incomplete_readback(self):
        self.browser.snapshots[2] = replace(online(A, B), reached_end=False)
        self.execute(code=1)
        self.assertEqual(self.report()["verification"], "unverified")

    def test_verified_set_does_not_erase_place_failure(self):
        self.browser.results["C"] = "unknown"
        self.browser.snapshots[2] = online(A, B)
        self.execute(code=1)
        self.assertEqual(self.report()["verification"], "verified")
        self.assertEqual(self.report()["counts"], {"unknown": 1, "changed": 1})

    def test_publication_race(self):
        original = self.db.lists.find_one

        def changing(query, *args, **kwargs):
            if "version" in query:
                self.db.lists.update_one({}, {"$inc": {"version": 1}})
            return original(query, *args, **kwargs)

        with patch.object(self.db.lists, "find_one", side_effect=changing):
            self.execute(code=1)
        self.assertIn("List changed during query", self.output)
        self.assertFalse(self.browser.calls)

    @patch("gmap_utils.import_cli.create_adapter", side_effect=NotImplementedError("create_adapter"))
    def test_factory_and_syntax(self, factory):
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(main.main(["import-list", "favorites"]), 1)
            self.assertIn("create_adapter", output.getvalue())
            with self.assertRaises(SystemExit) as caught:
                main.main(["import-list"])
            self.assertEqual(caught.exception.code, 2)
