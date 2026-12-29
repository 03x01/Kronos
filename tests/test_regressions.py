import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kronos.store import Store


class RegressionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path / "store.db", persistent=True)
        self.addCleanup(self.store.close)

    def test_literal_cache_preserves_distinct_spellings(self):
        self.store.run("remember Stra\u00dfe | First street marker.", "alpha")
        self.store.run("remember Strasse | Second street marker.", "alpha")
        self.assertIn("First", self.store.run("recall Stra\u00dfe", "alpha")[0])
        self.assertIn("Second", self.store.run("recall Strasse", "alpha")[0])

    def test_missing_model_keeps_text_results(self):
        store = Store(self.store.path, model=self.path / "missing")
        store.run("remember Backups | Snapshots happen nightly.", "alpha")
        with self.assertLogs(level="WARNING"):
            self.assertIn("Snapshots", store.run("recall backup", "alpha")[0])

    def test_no_unrelated_filler_matches(self):
        self.store.run("remember Saturn | The planet has rings.", "alpha")
        self.assertEqual(
            self.store.run("recall where is the submarine", "alpha"),
            ("No matching memories.", False),
        )

    def test_invalid_input(self):
        for command in (None, 4, "remember Bad | invisible\x00suffix"):
            with self.subTest(command=command):
                self.assertTrue(self.store.run(command, "alpha")[1])
        self.assertIn("0 current", self.store.run("status")[0])
