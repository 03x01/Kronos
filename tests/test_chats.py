"""Long chats: single remarks, AI replies, relative dates and older databases."""

import os
import re
import sqlite3
import unittest
from contextlib import closing
from datetime import date, datetime
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kronos.store import Store
from kronos.vectors import LocalVectors, sentences
from kronos.when import closeness, window, without_date

OLD_SCHEMA = """
CREATE TABLE memories (
 drawer_id TEXT PRIMARY KEY, wing TEXT NOT NULL, room TEXT NOT NULL,
 content TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 successor TEXT REFERENCES memories(drawer_id), reason TEXT, changed TEXT
);
CREATE VIRTUAL TABLE terms USING fts5(content, tokenize='porter unicode61');
CREATE TRIGGER index_memory AFTER INSERT ON memories BEGIN
 INSERT INTO terms(rowid,content) VALUES (new.rowid,new.content);
END;
INSERT INTO memories(drawer_id,wing,room,content) VALUES
 ('drawer_00000000000000000000000000000001','a','facts','Garage' || char(10) || 'The spare key hangs behind the door.');
"""
semantic = unittest.skipUnless(find_spec("numpy"), "semantic dependencies missing")
modelled = unittest.skipUnless(os.environ.get("KRONOS_TEST_MODEL"), "model not set")


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "fixture.sqlite"

    def open(self):
        store = Store(self.db, persistent=True)
        self.addCleanup(store.close)
        return store

    def test_sentences_keep_their_place(self):
        text = "By the way.  I just got a smoker today!\n\nThanks!\n" + "z" * 900
        parts = list(sentences(text))
        self.assertEqual(parts[0], (0, "By the way. I just got a smoker today!"))
        # A blank line ends the message, so its last short remark stands alone.
        self.assertNotIn("Thanks", parts[0][1])
        for start, part in parts:
            self.assertTrue(text[start:].startswith(part[:6]))
            self.assertLessEqual(len(part), 400)
        self.assertEqual("".join(p for _, p in parts).count("z"), 900)
        self.assertEqual(list(sentences("  \n ")), [])

    def test_relative_dates(self):
        today = date(2026, 12, 30)  # a Wednesday
        for text, day in {
            "what did I buy ten days ago": date(2026, 12, 20),
            "what happened a couple of weeks ago": date(2026, 12, 16),
            "who called yesterday": date(2026, 12, 29),
            "what did I cook last Friday": date(2026, 12, 25),
            "the Tuesday two weeks ago": date(2026, 12, 15),
        }.items():
            self.assertEqual(window(text, today)[0], day, text)
        self.assertIsNone(window("how long does a day last", today))
        self.assertIsNone(window("what happened 9999 years ago", today))
        span = window("ten days ago", today)
        self.assertEqual(closeness("2026-12-20 09:00:00", span), 1)
        self.assertLess(closeness("2026-12-01 09:00:00", span), 0.01)
        self.assertEqual(closeness("unknown", span), 0)
        self.assertEqual(
            without_date("What appliance did I buy 10 days ago?"),
            "What appliance did I buy?",
        )
        self.assertEqual(without_date("yesterday"), "yesterday")

    def test_reply_is_searched_shown_and_weaker_than_your_words(self):
        store = self.open()
        reply, err = store.run(
            "chat Names | Suggest names for my puppy | Try Biscuit or Marigold.", "a"
        )
        self.assertFalse(err, reply)
        store.run("remember Marigold | Marigold seeds are in the shed.", "a")
        text, _ = store.run("recall marigold", "a")
        self.assertIn("AI reply: Try Biscuit or Marigold.", text)
        self.assertLess(text.index("seeds"), text.index("Biscuit"))
        self.assertTrue(store.run("chat Names | only one part here", "a")[1])

    def test_long_chat_is_saved_and_history_keeps_the_reply(self):
        store = self.open()
        mine = "We talked about sailing. " * 400 + "My boat is called Petrel."
        saved, err = store.run(f"chat Boats | {mine} | Petrel is a lovely name.", "a")
        self.assertFalse(err, saved)
        old = saved.split()[-1]
        self.assertIn("called Petrel", store.run("recall boat called", "a")[0])
        self.assertTrue(store.run("remember Boats | " + mine, "a")[1])
        self.assertTrue(store.run("chat Boats | hi | " + "z" * 200_000, "a")[1])
        text, err = store.run(f"revise {old} | renamed | My boat is called Tern.", "a")
        self.assertFalse(err)
        self.assertIn("history " + old, text)
        self.assertRegex(text.split()[-1], r"^memory_[0-9a-f]{32}$")
        self.assertNotIn("Petrel", store.run("recall boat called", "a")[0])
        history, _ = store.run("history " + old, "a")
        self.assertIn("AI reply: Petrel is a lovely name.", history)
        self.assertIn("more characters)", history)
        self.assertIn("Tern", history)

    def test_older_database_is_upgraded_once(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(OLD_SCHEMA)
        for _ in range(2):
            store = self.open()
            self.assertIn("spare key", store.run("recall spare key", "a")[0])
            self.assertIn("1 current", store.run("status")[0])
        store.run("remember Shed | The ladder is in the shed.", "a")
        self.assertIn("ladder", store.run("recall ladder", "a")[0])

    def test_late_match_is_shown(self):
        store = self.open()
        note = "Boats drifted. " * 136 + "The alpine beacon blinks twice."
        store.run("remember Journal | " + note, "a")
        text, _ = store.run("recall alpine beacon", "a")
        self.assertIn("blinks twice", text)
        self.assertLess(len(text), 1400)

    @semantic
    def test_failed_batch_is_retried_and_revisions_replace_vectors(self):
        import numpy as np

        store, calls = self.open(), []

        def encode(texts):
            calls.append(len(texts))
            if len(calls) == 2:
                raise RuntimeError("interrupted")
            return np.array(
                [[1.0, 0.9 * ("meadow" in t)] + [0.0] * 382 for t in texts],
                dtype=np.float32,
            )

        for i in range(6):
            body = "The meadow is full of grasses this year.\n" * (45 if i == 0 else 1)
            store.run(f"remember Journal {i} | {body}Entry {i}.", "a")
        store.vectors = LocalVectors("unused")
        with patch.object(store.vectors, "encode", side_effect=encode):
            with self.assertLogs(level="WARNING"):
                store.run("recall blindquery", "a")
            text, _ = store.run("recall blindquery", "a")
            found = re.findall(r"a/facts (memory_\w+)", text)
            self.assertEqual((len(found), len(set(found))), (5, 5))
            old = found[0]
            store.run(f"revise {old} | wrong year | Nothing grows here now.", "a")
            text, _ = store.run("recall blindquery", "a")
            self.assertNotIn(old, text)
            self.assertNotIn(
                "a/facts", store.run("recall blindquery", "elsewhere")[0]
            )

    @modelled
    def test_buried_remark_and_date_are_found(self):
        store = self.open()
        store.vectors = LocalVectors(os.environ["KRONOS_TEST_MODEL"])
        store.clock = lambda: datetime(2026, 12, 30)
        rows = [
            ("BBQ sauces\nI want new sauce recipes. By the way, I just got a smoker today.", "2026-12-20"),
            ("Kitchen tour\nWhich kitchen appliance brands last the longest?", "2026-11-02"),
            ("Toaster\nMy toaster keeps burning the bread.", "2026-10-11"),
        ]
        with store.reader as db:
            db.executemany(
                "INSERT INTO memories(memory_id,project,topic,content,created) VALUES (?,'a','facts',?,?)",
                [(f"memory_{i:032x}", *row) for i, row in enumerate(rows)],
            )

        def order(question):
            text, _ = store.run("recall " + question, "a")
            self.assertNotIn("ago", text)
            return [int(n) for n in re.findall(r"a/facts memory_0+(\d)\n", text)]

        # The remark never says "kitchen", "appliance" or "buy". Its date lifts it
        # over a loose match, but not over one that fits in both words and meaning.
        question = "what kitchen appliance did I buy"
        self.assertEqual(order(question)[-1], 0)
        self.assertLess(order(question + " 10 days ago").index(0), 2)

    @modelled
    def test_paraphrase_late_in_a_long_note_stays_in_its_project(self):
        store = self.open()
        note = "The ship departed port. " * 95 + "\nA mechanic repaired my automobile."
        store.run("remember Logbook | " + note, "a")
        store.run("remember Car park | Permit holders only.", "a")
        store.run("remember Secret | My car was fixed by Max.", "private")
        store.vectors = LocalVectors(os.environ["KRONOS_TEST_MODEL"])
        text, err = store.run("recall who fixed my car", "a")
        self.assertFalse(err)
        self.assertIn("mechanic", text)
        self.assertNotIn("Max", text)


if __name__ == "__main__":
    unittest.main()
