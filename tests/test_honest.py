import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kronos.core import confidence, key_words
from kronos.store import Store


class HonestTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.db", persistent=True)
        self.addCleanup(self.store.close)

    def write(self, command):
        text, error = self.store.run(command, "demo")
        self.assertFalse(error, text)
        return text.split()[-1]

    def ask(self, query):
        text, error = self.store.run("recall " + query, "demo")
        self.assertFalse(error, text)
        return text

    def near(self, key, text, distance):
        self.store.vectors = Mock()
        self.store.vectors.search.return_value = [
            (key, "demo", "facts", text, distance)
        ]

    def test_unknown_says_so_and_withholds_the_text(self):
        key = self.write("remember Vet visit | The appointment room is painted green.")
        self.near(key, "Vet visit\nThe appointment room is painted green.", 0.85)
        text = self.ask("when is my dentist appointment on Tuesday")
        self.assertIn("no memory about this", text)
        self.assertIn("dentist, tuesday", text)
        self.assertNotIn("green", text)

    def test_nothing_within_distance_counts_as_absent(self):
        self.write("remember Policy | The office plant policy is generous.")
        self.store.vectors = Mock()
        self.store.vectors.search.return_value = []
        self.assertIn(
            "no memory about this", self.ask("refund policy for annual plans")
        )

    def test_near_miss_is_unsure_and_shown(self):
        self.write("remember Shop plans | Premium costs $20 a year.")
        text = self.ask("shop refund rules")
        self.assertTrue(text.startswith("Not sure"), text)
        self.assertIn("refund, rules", text)
        self.assertIn("$20", text)

    def test_known_answer_is_unchanged(self):
        key = self.write("remember Backups | Nightly snapshots run at midnight.")
        self.assertEqual(
            self.ask("nightly snapshots at midnight"),
            f"demo/facts {key}\nBackups\nNightly snapshots run at midnight.",
        )

    def test_text_search_alone_never_denies(self):
        self.assertEqual(confidence("orchid landlord lease", ["Orchid"], None)[0], "unsure")
        self.assertEqual(confidence("orchid landlord lease", ["Orchid"], 0.1)[0], "none")

    def test_long_question_sharing_two_words_is_not_denied(self):
        task = "which month did my cousin repaint the orchid greenhouse beside the river"
        two, one = ["Orchid greenhouse | Painted."], ["Orchid | Watered."]
        self.assertEqual(confidence(task, two, 0.36)[0], "unsure")
        self.assertEqual(confidence(task, one, 0.3)[0], "none")
        # Unrelated even in its closest sentence.
        self.assertEqual(confidence(task, two, 0.1)[0], "none")

    def test_answer_in_other_words_is_never_denied(self):
        note = ["Dawn service | The first departure leaves the station at 05:10."]
        self.assertEqual(confidence("morning train depot hours", note, 0.4)[0], "unsure")
        self.assertEqual(confidence("morning train depot hours", note, 0.2)[0], "none")

    def test_words_scattered_over_a_long_chat_prove_little(self):
        task = "refund rules for annual plans"
        near = "Refund rules for annual plans are strict."
        far = (" filler" * 100).join(["refund", "rules", "annual", "plans"])
        self.assertEqual(confidence(task, [near], 0.5)[0], "good")
        self.assertEqual(confidence(task, [far], 0.5)[0], "unsure")

    def test_meaning_can_carry_other_wording(self):
        self.assertEqual(
            confidence("who fixed the car", ["A mechanic repaired it."], 0.7)[0],
            "unsure",
        )

    def test_exact_identifier_is_trusted(self):
        self.assertEqual(confidence("host 10.0.0.7", ["Host 10.0.0.7 is up"], 0.1)[0], "good")

    def test_word_forms_match(self):
        self.assertEqual(key_words("policies").keys(), key_words("policy").keys())
        self.assertEqual(key_words("dropping").keys(), key_words("dropped").keys())

    def test_verdict_never_changes_ids_or_order(self):
        for i in range(6):
            self.write(f"remember Policy {i} | Office plant policy number {i} applies.")
        ids = lambda text: re.findall(r"^demo/facts (memory_[0-9a-f]{32})$", text, re.M)
        plain = ids(self.ask("policy"))
        self.store.vectors = Mock()
        self.store.vectors.search.return_value = []
        text = self.ask("zebra policy crossing licence")
        self.assertIn("no memory about this", text)
        self.assertEqual(len(ids(text)), 5)
        self.assertEqual(ids(text), plain)

    def test_older_note_with_the_same_title(self):
        old = self.write("remember Schedule | Planning starts at sunrise.")
        reply = self.store.run("remember Schedule | Planning starts at noon.", "demo")[0]
        new = reply.split()[-1]
        self.assertIn(f"correct {old} {new} REASON", reply)
        self.store.run("remember Schedule | Planning in another project.", "other")
        self.write("remember Schedules | Planning a different subject.")
        text = self.ask("planning schedule starts")
        self.assertEqual(text.count("OLDER NOTE"), 1)
        self.assertIn(f"{old}\nOLDER NOTE: {new} is newer", text)
        self.write(f"correct {old} {new} moved")
        self.assertNotIn("OLDER NOTE", self.ask("planning schedule starts"))

    def test_title_lookup_uses_the_index(self):
        plan = self.store.reader.execute(
            """EXPLAIN QUERY PLAN SELECT memory_id FROM memories WHERE project='a' AND
            topic='b' AND content>='t' AND content<'u' AND successor IS NULL AND rowid>0
            ORDER BY rowid DESC LIMIT 1"""
        ).fetchall()
        self.assertIn("no_duplicate", " ".join(r[3] for r in plan))


if __name__ == "__main__":
    unittest.main()
