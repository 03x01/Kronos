import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kronos.store import Store, fuse


class FusionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "example.db"
        self.store = Store(self.db, persistent=True)
        self.addCleanup(self.store.close)
        self.store.vectors = Mock()
        self.store.run("remember Car park | Permit holders only on weekdays.", "demo")

    def test_partial_match_and_cache(self):
        self.store.vectors.search.return_value = [
            (
                "memory_1",
                "demo",
                "facts",
                "Transport\nThe mechanic repaired my automobile.",
            )
        ]
        query = "recall who fixed the car"
        result, err = self.store.run(query, "demo")
        self.assertFalse(err)
        self.assertIn("mechanic", result)
        self.assertIn("Permit", result)
        self.assertEqual(self.store.run(query, "demo")[0], result)
        self.store.vectors.search.assert_called_once()

    def test_title_keeps_shortcut(self):
        self.assertIn("Permit", self.store.run("recall car park", "demo")[0])
        self.store.vectors.search.assert_not_called()

    def test_strengths_add_up_across_words_meaning_and_date(self):
        words = [dict(id="a", words=4.0), dict(id="b", words=2.0)]
        meaning = [dict(id="b", meaning=0.8, start=7), dict(id="c", meaning=0.4)]
        ranked = fuse(words, meaning)
        self.assertEqual([hit["id"] for hit in ranked], ["b", "a", "c"])
        self.assertEqual(ranked[0]["start"], 7)
        dated = fuse(words, meaning, lambda key: float(key == "c"))
        self.assertEqual([hit["id"] for hit in dated], ["b", "c", "a"])
        self.assertEqual([hit["id"] for hit in fuse([], meaning)], ["b", "c"])

    def test_missing_model_does_not_poison_cache(self):
        self.store.vectors.search.side_effect = RuntimeError("unavailable")
        with self.assertLogs(level="WARNING"):
            self.assertIn("Permit", self.store.run("recall car repair", "demo")[0])
        self.store.vectors.search.side_effect = None
        self.store.vectors.search.return_value = []
        self.store.run("recall car repair", "demo")
        self.assertEqual(self.store.vectors.search.call_count, 2)

    @unittest.skipUnless(os.getenv("KRONOS_TEST_MODEL"), "model not installed")
    def test_real_semantic_recovery_with_lexical_distractor(self):
        self.store.run("remember Garage | A mechanic repaired the automobile.", "demo")
        self.store.run("remember Mechanic | My car was fixed yesterday.", "elsewhere")
        store = Store(self.db, model=os.environ["KRONOS_TEST_MODEL"])
        text, err = store.run("recall who fixed my car", "demo")
        self.assertFalse(err)
        self.assertIn("mechanic", text)
        self.assertNotIn("elsewhere", text)
        self.assertIn("Permit", text)
