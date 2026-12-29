import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kronos.routing import Recent, concept
from kronos.store import Store


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "store.db"
        self.s = Store(self.db, persistent=True)
        self.addCleanup(self.s.close)
        self.s.vectors = Mock()
        self.s.vectors.search.side_effect = AssertionError("Unexpected embedding")
        self.key = self.s.run(
            "remember Black screen | Reset the graphics driver.", "alpha"
        )[0].split()[-1]

    def test_alias_hit_and_cache(self):
        self.assertIn("graphics", self.s.run("recall display went dark", "alpha")[0])
        log = []
        self.s.reader.set_trace_callback(log.append)
        self.assertIn(
            "graphics", self.s.run("recall Why did the screen go black?", "alpha")[0]
        )
        self.assertFalse(any("terms MATCH" in statement for statement in log))
        self.assertIsNone(concept("black screen on machine 27"))
        self.assertIsNone(concept("not a black screen"))

    def test_second_writer(self):
        self.s.run("recall blank display", "alpha")
        writer = Store(self.db)
        self.assertFalse(
            writer.run(
                f"revise {self.key} | issue traced | Replace the broken cable.", "alpha"
            )[1]
        )
        self.assertIn("broken cable", self.s.run("recall blank display", "alpha")[0])
        self.assertNotIn("graphics", self.s.run("recall black screen", "alpha")[0])

    def test_scope(self):
        self.s.run("remember Blank display | Another project note.", "beta")
        self.s.run("teach Black screen | Inspect display power.", "alpha")
        self.assertIn(
            "graphics", self.s.run("recall screen went black", "alpha", "facts")[0]
        )
        self.assertNotIn("graphics", self.s.run("how screen went black", "alpha")[0])
        self.assertNotIn("graphics", self.s.run("recall black screen", "beta")[0])

    def test_bound(self):
        cache = Recent(2)
        for i in range(4):
            cache.put(i, i)
        self.assertIsNone(cache.get(1))
        self.assertEqual(cache.get(3), 3)

    def test_fallback(self):
        self.s.vectors.search.side_effect = ImportError("missing dependency")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(
                self.s.run("recall submarine", "alpha"),
                ("No matching memories.", False),
            )

    @unittest.skipUnless(
        os.getenv("KRONOS_TEST_MODEL"), "Set KRONOS_TEST_MODEL to test local ONNX"
    )
    def test_real_vectors(self):
        store = Store(self.db, model=os.environ["KRONOS_TEST_MODEL"])
        key = store.run(
            "remember Transport | A mechanic repaired the automobile.", "alpha"
        )[0].split()[-1]
        self.assertIn("mechanic", store.run("recall who fixed my car", "alpha")[0])
        self.assertNotIn("mechanic", store.run("recall who fixed my car", "beta")[0])
        self.s.run(
            f"revise {key} | replaced note | Hikers returned to the mountain trail.",
            "alpha",
        )
        self.assertNotIn("mechanic", store.run("recall who fixed my car", "alpha")[0])
