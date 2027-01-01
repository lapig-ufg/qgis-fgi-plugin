import os
import sqlite3
import tempfile
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path

from src.campaign import Campaign


def sample(name, block="A", **fields):
    return {"id": name, "block": block, "wkb": name.encode(), **fields}


class CampaignTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "Avaliação #1.fgi"
        self.config = {
            "name": "Vegetação",
            "mode": "grid",
            "interpreter": "Maria",
            "crs": "EPSG:31982",
            "extra": {"year": 2023},
            "sources": [
                {"id": "local", "kind": "project", "uri": "", "required": False},
                {"id": "rgb", "required": True},
                {"id": "infra", "required": True},
            ],
            "classes": [{"code": "01"}, {"code": "02"}],
        }
        self.samples = [sample("a"), sample("b"), sample("c", "B")]

    def create(self):
        campaign = Campaign.create(self.path, self.config, iter(self.samples))
        self.addCleanup(campaign.close)
        return campaign

    def reopen(self, campaign):
        campaign.close()
        reopened = Campaign.open(self.path)
        self.addCleanup(reopened.close)
        return reopened

    @unittest.skipIf(os.name == "posix" and os.geteuid() == 0, "O usuário root ignora as permissões.")
    def test_read_only_campaign_preserves_work_and_can_be_reopened_for_writing(self):
        self.path = self.path.with_name(unicodedata.normalize("NFD", "João #1 & café 50%.fgi"))
        campaign = self.create()
        campaign.classify("01", {})
        campaign.close()
        original = self.path.read_bytes()
        mode = self.path.stat().st_mode
        try:
            self.path.chmod(0o400)
            with closing(Campaign.open(self.path)) as reader:
                self.assertEqual(reader.progress(), (1, 6))
                self.assertEqual(reader.current["id"], "b")
                with self.assertRaises(sqlite3.OperationalError):
                    reader.classify("02", {})
                self.assertEqual(reader.progress(), (1, 6))
                self.assertEqual(reader.current["id"], "b")
        finally:
            self.path.chmod(mode)
        self.assertEqual(self.path.read_bytes(), original)
        with closing(Campaign.open(self.path)) as writer:
            writer.classify("02", {})
            self.assertEqual(writer.progress(), (2, 6))

    def test_write_lock_does_not_advance_or_lose_history(self):
        campaign = self.create()
        campaign.classify("01", {})
        campaign._db.execute("PRAGMA busy_timeout = 0")
        with closing(sqlite3.connect(self.path)) as other:
            other.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                campaign.classify("02", {})
        self.assertEqual(campaign.progress(), (1, 6))
        self.assertEqual(campaign.current["id"], "b")
        self.assertTrue(campaign.undo())
        self.assertEqual(campaign.progress(), (0, 6))

    @unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "Requer permissões POSIX sem root.")
    def test_writable_campaign_in_read_only_directory_does_not_lose_data(self):
        campaign = self.create()
        campaign.close()
        directory = self.path.parent
        before = self.path.read_bytes()
        mode = directory.stat().st_mode
        try:
            directory.chmod(0o500)
            self.assertTrue(os.access(self.path, os.W_OK))
            with closing(Campaign.open(self.path)) as reader:
                with self.assertRaises(sqlite3.OperationalError):
                    reader.classify("01", {})
                self.assertEqual(reader.progress(), (0, 6))
        finally:
            directory.chmod(mode)
        self.assertEqual(list(directory.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), before)
        with closing(Campaign.open(self.path)) as writer:
            writer.classify("02", {})
            self.assertEqual(writer.progress(), (1, 6))

    def test_progress_tracks_required_pairs_and_pauses_on_source_change(self):
        c = self.create()
        self.assertEqual(c.current, dict(self.samples[0], source="rgb"))
        self.assertEqual(c.progress(), (0, 6))
        for item in self.samples:
            self.assertEqual(c.current["id"], item["id"])
            c.classify("01", {})
        self.assertEqual(c.current, dict(self.samples[0], source="infra"))
        self.assertEqual(c.progress(), (3, 6))
        self.assertTrue(c.paused)
        c.classify("02", {"date": "2024-02-29"})
        self.assertEqual(c.current["id"], "a")
        self.assertEqual(c.progress(), (4, 6))
        c.pause(False)
        self.assertTrue(c.next_pending())
        self.assertEqual(c.current["id"], "b")
        c.classify("01", {})
        c.classify("01", {})
        self.assertFalse(c.next_pending())
        self.assertEqual(c.progress(), (6, 6))
        self.assertEqual(c.current["id"], "c")
        self.assertTrue(c.select_source("local"))
        c.classify("02", {})
        self.assertEqual(c.progress(), (6, 6))
        self.assertTrue(c.undo())
        self.assertEqual(c.progress(), (6, 6))

    def test_skip_and_wrap_preserve_pending_pairs(self):
        c = self.create()
        self.assertTrue(c.skip_block())
        self.assertFalse(c.skip_block())
        c.classify("01", {})
        self.assertEqual(c.current["id"], "a")
        c.classify("01", {}, advance=False)
        self.assertEqual(c.current["id"], "a")
        self.assertTrue(c.next_pending())
        self.assertEqual(c.current["id"], "b")
        c.classify("02", {}, pause_on_change=False)
        self.assertFalse(c.paused)
        self.assertEqual(c.current, dict(self.samples[0], source="infra"))

    def test_order_groups_interleaved_blocks_by_first_appearance(self):
        self.samples = [sample("1", "9"), sample("2", "3"), sample("3", "9"), sample("4", "1")]
        c = self.create()
        self.assertFalse(c.move(-1))
        self.assertTrue(c.move(1))
        self.assertEqual(c.current["id"], "3")
        self.assertTrue(c.move(2))
        self.assertEqual(c.current["id"], "4")
        self.assertFalse(c.move(1))
        self.assertTrue(c.move_block(-2))
        self.assertEqual(c.current["id"], "1")
        self.assertFalse(c.move_block(-1))
        self.assertTrue(c.select_sample("2"))
        self.assertTrue(c.move(-1))
        self.assertEqual(c.current["id"], "3")
        self.assertFalse(c.select_sample("ausente"))
        self.assertFalse(c.select_source("ausente"))
        self.assertEqual(c.current["id"], "3")

    def test_bidirectional_navigation_across_interleaved_blocks(self):
        self.samples = [sample(str(i), str(i % 4)) for i in range(11)]
        c = self.create()
        for move, sequence in (
            (c.move, [0, 4, 8, 1, 5, 9, 2, 6, 10, 3, 7]),
            (c.move_block, [0, 1, 2, 3]),
        ):
            for index, origin in enumerate(sequence):
                for delta in range(-len(sequence), len(sequence) + 1):
                    c.select_sample(str(origin))
                    target = index + delta
                    valid = delta != 0 and 0 <= target < len(sequence)
                    self.assertEqual(move(delta), valid)
                    self.assertEqual(c.current["id"], str(sequence[target] if valid else origin))

    def test_review_filters_pagination_and_invalid_parameters(self):
        c = self.create()
        c.classify("01", {"review": True, "date": "2024-03-25"}, advance=False)
        c.select_sample("b")
        c.classify("02", {"unknown_date": True}, advance=False)
        for status, count in (("all", 9), ("pending", 7), ("flagged", 1), ("classified", 2), ("undated", 1)):
            rows = c.review(status)
            self.assertEqual(len(rows), count)
            self.assertEqual(rows, [c.review(status, offset, 1)[0] for offset in range(count)])
            self.assertEqual(c.review(status, count), [])
        self.assertEqual(c.review("flagged")[0]["date"], "2024-03-25")
        self.assertEqual(c.review("undated")[0]["id"], "b")
        for args in (("all' OR 1=1",), ("all", -1), ("all", 0, 0), ("all", 0, 102)):
            with self.assertRaises(ValueError):
                c.review(*args)
        self.assertEqual(c.progress(), (2, 6))

    def test_search_saves_original_position_across_repeated_search_and_restart(self):
        c = self.create()
        c.move(1)
        origin = c.current
        self.assertFalse(c.find_block("ausente"))
        self.assertFalse(c.searching)
        self.assertTrue(c.find_block("B"))
        self.assertTrue(c.paused)
        self.assertEqual(c.current["id"], "c")
        self.assertTrue(c.select_source("infra"))
        self.assertTrue(c.find_block("A"))
        c = self.reopen(c)
        self.assertTrue(c.searching)
        self.assertTrue(c.paused)
        self.assertEqual(c.current, dict(self.samples[0], source="infra"))
        self.assertTrue(c.return_from_search())
        self.assertFalse(c.paused)
        self.assertEqual(c.current, origin)
        self.assertFalse(c.return_from_search())
        c.pause(True)
        c.find_block("B")
        c.return_from_search()
        self.assertTrue(c.paused)

    def test_restart_reclassification_metadata_and_undo(self):
        c = self.create()
        preferences = {"zoom": 5.6, "layers": ["local", "infra"]}
        c.set_preferences(preferences)
        metadata = {"date": "2020-09-13", "note": "Água e vegetação"}
        c.classify("01", metadata, advance=False)
        c.classify("02", {"date": None})
        self.assertEqual(c.progress(), (1, 6))
        self.assertEqual(c.observation("a", "rgb"), {"code": "02", "metadata": {"date": None}})
        self.assertIsNone(c.observation("a", "infra"))
        c = self.reopen(c)
        self.assertEqual(c.path, str(self.path))
        self.assertEqual(c.preferences, preferences)
        self.assertEqual(c.config, self.config)
        self.assertEqual(c.current["id"], "b")
        self.assertTrue(c.undo())
        self.assertEqual(c.current["id"], "a")
        self.assertEqual(c.observation("a", "rgb"), {"code": "01", "metadata": metadata})
        self.assertEqual(c.progress(), (1, 6))
        self.assertTrue(c.undo())
        self.assertFalse(c.undo())
        self.assertIsNone(c.observation("a", "rgb"))
        self.assertEqual(c.progress(), (0, 6))

    def test_legacy_import_uses_first_pending_and_exports_all_pairs(self):
        self.samples[0]["observations"] = {
            "rgb": {"code": "02", "metadata": {"date": "2021-01-01"}},
            "local": {"code": "01"},
        }
        c = self.create()
        self.assertEqual(c.current, dict(self.samples[1], source="rgb"))
        self.assertEqual(c.progress(), (1, 6))
        self.assertFalse(c.undo())
        self.assertEqual([v["code"] for v in c.samples("A")], ["02", None])
        c.select_source("local")
        self.assertEqual([v["code"] for v in c.samples("A")], ["01", None])
        rows = list(c.rows())
        self.assertEqual(len(rows), 9)
        self.assertEqual([r["source"] for r in rows[:3]], ["local", "rgb", "infra"])
        self.assertEqual(rows[1]["metadata"], {"date": "2021-01-01"})
        self.assertEqual(rows[-1], dict(self.samples[2], source="infra", code=None, metadata={}))

    def test_import_is_atomic_when_a_source_or_class_is_invalid(self):
        for source, code in [("rgb", "00"), ("outra", "01")]:
            self.samples[-1]["observations"] = {source: {"code": code}}
            with self.assertRaises(ValueError):
                self.create()
            self.assertFalse(self.path.exists())

    def test_invalid_classifications_leave_no_history_or_progress(self):
        c = self.create()
        for code, metadata in [("00", {}), ("01", []), ("01", {"x": float("nan")})]:
            with self.assertRaises(ValueError):
                c.classify(code, metadata)
            self.assertEqual(c.progress(), (0, 6))
            self.assertFalse(c.undo())
            self.assertEqual(c.current["id"], "a")

    def test_identical_observation_advances_without_duplicating_history(self):
        c = self.create()
        c.classify("01", {"comment": "Campo", "same_image": True}, advance=False)
        c.classify("01", {"same_image": True, "comment": "Campo"})
        self.assertEqual(c.current["id"], "b")
        self.assertTrue(c.undo())
        self.assertEqual(c.progress(), (0, 6))
        self.assertFalse(c.undo())

    def test_empty_manual_campaign_restores_geometry_and_classification_history(self):
        self.config["mode"] = "areas"
        self.samples = []
        c = self.create()
        self.assertIsNone(c.current)
        self.assertEqual(c.progress(), (0, 0))
        self.assertFalse(c.next_pending())
        self.assertFalse(c.move(1))
        with self.assertRaises(ValueError):
            c.classify("01", {})
        c.replace_samples([], [sample("a")])
        c.replace_samples(["a"], [sample("b"), sample("c")])
        c.replace_samples(["b", "c"], [sample("d")])
        c.classify("01", {})
        c = self.reopen(c)
        self.assertEqual(c.progress(), (1, 2))
        self.assertTrue(c.undo())
        self.assertTrue(c.undo())
        self.assertEqual(c.progress(), (0, 4))
        self.assertEqual([r["id"] for r in c.samples("A")], ["b", "c"])
        self.assertTrue(c.undo())
        self.assertEqual(c.current, dict(sample("a"), source="rgb"))
        self.assertTrue(c.undo())
        self.assertIsNone(c.current)
        self.assertEqual(c.progress(), (0, 0))

    def test_empty_points_allow_insert_delete_and_undo(self):
        self.config["mode"] = "points"
        self.samples = []
        c = self.create()
        self.assertEqual(c.source_id, "rgb")
        self.assertTrue(c.select_source("infra"))
        c = self.reopen(c)
        self.assertEqual(c.source_id, "infra")
        c.replace_samples([], [sample("a"), sample("b", "B")])
        self.assertEqual(c.current["source"], "infra")
        c.replace_samples(["b"], [])
        self.assertFalse(c.skip_block())
        c.replace_samples(["a"], [])
        self.assertIsNone(c.current)
        c.undo()
        c.undo()
        self.assertTrue(c.skip_block())
        self.assertEqual(c.current["id"], "b")
        self.assertEqual(c.progress(), (0, 4))

    def test_geometry_edit_rolls_back_on_protected_or_duplicate_sample(self):
        c = self.create()
        c.select_source("local")
        c.classify("01", {}, advance=False)
        original = list(c.rows())
        for old, new in [
            (["b", "a"], [sample("x")]),
            (["b"], [sample("d"), sample("c")]),
            (["b", "b"], []),
            (["b", "ausente"], []),
        ]:
            with self.assertRaises(ValueError):
                c.replace_samples(old, new)
            self.assertEqual(list(c.rows()), original)
            self.assertEqual(c.progress(), (0, 6))
        self.assertTrue(c.undo())
        self.assertFalse(c.undo())

    def test_search_origin_cannot_be_silently_deleted(self):
        c = self.create()
        c.find_block("B")
        with self.assertRaises(ValueError):
            c.replace_samples(["a"], [])
        self.assertTrue(c.return_from_search())
        self.assertEqual(c.current["id"], "a")

    def test_sql_parameters_preserve_identifiers_and_metadata(self):
        text = "O'Connor ?; DROP TABLE samples"
        self.samples = [sample(text, text)]
        c = self.create()
        self.assertTrue(c.find_block(text))
        c.classify("01", {"label": text})
        self.assertEqual(c.observation(text, "rgb")["metadata"]["label"], text)
        self.assertEqual(next(c.samples(text))["id"], text)

    def test_cancellation_and_input_errors_do_not_leave_a_campaign(self):
        checks = iter([False, True])
        with self.assertRaises(InterruptedError):
            Campaign.create(self.path, self.config, self.samples, lambda: next(checks))
        self.assertFalse(self.path.exists())
        for invalid in [[], [sample("a"), sample("a")], [sample("x", wkb=b"")]]:
            with self.assertRaises(ValueError):
                Campaign.create(self.path, self.config, invalid)
            self.assertFalse(self.path.exists())

    def test_invalid_campaign_layout(self):
        for changes in [
            {"classes": []},
            {"classes": [{"code": "A"}] * 2},
            {"sources": []},
            {"sources": [{"id": "A", "required": False}]},
            {"sources": [{"id": "A"}] * 2},
            {"mode": "inválido"},
        ]:
            with self.assertRaises(ValueError):
                Campaign.create(self.path, dict(self.config, **changes), self.samples)
            self.assertFalse(self.path.exists())

    def test_unknown_files_are_preserved(self):
        with self.assertRaises(FileNotFoundError):
            Campaign.open(self.path)
        self.assertFalse(self.path.exists())
        sqlite3.connect(self.path).close()
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.create()
        with self.assertRaises(ValueError):
            Campaign.open(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_stale_session_cannot_classify_an_unseen_sample(self):
        first = self.create()
        second = Campaign.open(self.path)
        self.addCleanup(second.close)
        first.classify("01", {})
        with self.assertRaises(RuntimeError):
            second.classify("02", {})
        self.assertIsNone(first.observation("b", "rgb"))
        second = self.reopen(second)
        second.classify("02", {})
        self.assertEqual(second.progress(), (2, 6))
