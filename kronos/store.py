"""Local SQLite backend. All operations run in a single request transaction."""

import logging
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from .core import Commands, KronosError, confidence
from .routing import CONCEPTS, FILLER, SMALL_TALK, Recent, canonical, concept
from .when import closeness, window, without_date

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
 memory_id TEXT PRIMARY KEY, project TEXT NOT NULL, topic TEXT NOT NULL,
 content TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 successor TEXT REFERENCES memories(memory_id), reason TEXT, changed TEXT,
 reply TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS generation (id INTEGER PRIMARY KEY CHECK (id=1), version INTEGER NOT NULL);
INSERT OR IGNORE INTO generation VALUES(1,0);
CREATE TRIGGER IF NOT EXISTS bump_insert AFTER INSERT ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER IF NOT EXISTS bump_change AFTER UPDATE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER IF NOT EXISTS bump_delete AFTER DELETE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE UNIQUE INDEX IF NOT EXISTS no_duplicate ON memories(project,topic,content) WHERE successor IS NULL;
"""
TERMS = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(content, reply, tokenize='porter unicode61')",
    """CREATE TRIGGER IF NOT EXISTS index_memory AFTER INSERT ON memories BEGIN
 INSERT INTO terms(rowid,content,reply) VALUES (new.rowid,new.content,new.reply);
END""",
)
# Column names in a database from before 0.5. Renaming them keeps every row and ID.
BEFORE_0_5 = {"drawer_id": "memory_id", "wing": "project", "room": "topic"}
# How much each signal counts, relative to the strongest word match.
REPLY = 0.3  # words found only in an AI reply
MEANING = 1.5
DATE = 1.0


def prepare(db):
    """Create the tables, or bring a database from an earlier version up to date."""
    db.execute("BEGIN IMMEDIATE")
    columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
    for old, new in BEFORE_0_5.items():
        if old in columns:  # SQLite updates indexes and references as well
            db.execute(f"ALTER TABLE memories RENAME COLUMN {old} TO {new}")
    if columns and "reply" not in columns:
        db.execute("ALTER TABLE memories ADD COLUMN reply TEXT NOT NULL DEFAULT ''")
        db.execute("DROP TRIGGER IF EXISTS index_memory")
        db.execute("DROP TABLE IF EXISTS terms")
        db.execute(TERMS[0])
        db.execute("INSERT INTO terms(rowid,content,reply) SELECT rowid,content,reply FROM memories")
        db.execute(TERMS[1])
    db.commit()
    # One transaction, so opening a store costs one disk write instead of several.
    db.executescript(
        "BEGIN IMMEDIATE;" + SCHEMA + ";".join(TERMS) + ";COMMIT;"
    )


def fuse(lexical, semantic, closeness=None):
    """Add up how strongly each memory matches on words, meaning and date.

    Strengths are relative to the best match of their kind. Ranks alone would treat a
    near tie and a runaway winner the same. Ties keep the order of the word search.
    """
    items, totals = {}, {}
    for ranking, field, weight in (
        (lexical, "words", 1.0),
        (semantic, "meaning", MEANING),
    ):
        best = max((hit[field] for hit in ranking), default=0)
        for hit in ranking:
            key = hit["id"]
            if key in items:
                items[key] = dict(items[key], start=hit.get("start", 0))
            else:
                items[key] = hit
            totals.setdefault(key, 0.0)
            if best > 0:
                totals[key] += weight * max(0.0, hit[field]) / best
    if closeness:
        for key in totals:
            totals[key] += DATE * closeness(key)
    return [items[key] for key in sorted(items, key=totals.get, reverse=True)]


def excerpt(text, terms, position=0, limit=1200):
    """Select a readable section without mutating what was stored."""
    if len(text) <= limit:
        return text
    if not position and terms:
        # Pick a window rich in distinct query terms, including late matches.
        matches = [
            (m.start(), m.group().casefold())
            for m in re.finditer(r"\w+", text)
            if m.group().casefold() in terms
        ]
        counts, left, best = {}, 0, 0
        for offset, token in matches:
            counts[token] = counts.get(token, 0) + 1
            while offset - matches[left][0] > limit * 3 // 4:
                word = matches[left][1]
                counts[word] -= 1
                if not counts[word]:
                    del counts[word]
                left += 1
            if len(counts) > best:
                position, best = matches[left][0], len(counts)
    size = limit - 2
    start = max(0, min(position - 140, len(text) - size))
    return (
        ("…" if start else "")
        + text[start : start + size]
        + ("…" if start + size < len(text) else "")
    )


class Store:
    def __init__(self, path, model=None, persistent=False):
        self.cache = Recent()
        self.reader = None
        self.gate = RLock()
        self.vectors = None
        self.clock = lambda: datetime.now(timezone.utc)
        if model:
            from .vectors import LocalVectors

            self.vectors = LocalVectors(model)
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            prepare(db)
        if persistent:
            self.reader = sqlite3.connect(
                self.path, timeout=10, check_same_thread=False
            )
            self.reader.row_factory = sqlite3.Row

    def close(self):
        with self.gate:
            if self.reader:
                self.reader.close()
                self.reader = None

    def run(self, command, project="", topic=""):
        if not isinstance(command, str) or "\x00" in command:
            return "Expected a text command without null characters.", True
        if command.strip().lower().lstrip("/").split()[:1] in (["recall"], ["how"]):
            with self.gate:
                if self.reader:
                    with self.reader as db:
                        db.execute("BEGIN")
                        return Request(db, self).kronos_command(
                            {"command": command, "project": project, "topic": topic}
                        )
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "BEGIN IMMEDIATE"
                if command.strip().lower().lstrip("/").split()[:1]
                in (["remember"], ["chat"], ["teach"], ["correct"], ["revise"])
                else "BEGIN"
            )
            try:
                text, error = Request(db, self).kronos_command(
                    {"command": command, "project": project, "topic": topic}
                )
                if not error:
                    db.commit()
                return text, error
            except KronosError as exc:
                return str(exc), True


class Request(Commands):
    def __init__(self, db, store):
        self.store = store
        self.db = db

    @staticmethod
    def exact_id(value):
        # A memory saved before 0.5 keeps the ID it was given, whatever its prefix.
        return value if re.fullmatch("[a-z]+_[a-f0-9]{32}", value) else None

    def kronos_save(self, args):
        key = "memory_" + uuid.uuid4().hex
        earlier = self.same_title(args["project"], args["topic"], args["content"])
        values = (
            key,
            args["project"],
            args["topic"],
            args["content"],
            args.get("reply", ""),
        )
        try:
            self.db.execute(
                "INSERT INTO memories(memory_id,project,topic,content,reply) VALUES (?,?,?,?,?)",
                values,
            )
        except sqlite3.IntegrityError:
            return "Not saved: identical active memory in this topic.", False
        # The new ID stays the last word of the reply for callers that read it there.
        note = (
            f"{earlier} is current under the same title. If this replaces it, use "
            f"correct {earlier} {key} REASON.\n"
            if earlier
            else ""
        )
        return note + "Saved as " + key, False

    def same_title(self, project, topic, content, after=0):
        """Newest current memory with this title in the topic, saved after a given row."""
        title = content.partition("\n")[0]
        # The bounds hold exactly the texts that start with title and a line break,
        # so SQLite can answer from the (project, topic, content) index.
        row = self.db.execute(
            """SELECT memory_id FROM memories WHERE project=? AND topic=? AND content>=?
            AND content<? AND successor IS NULL AND rowid>? ORDER BY rowid DESC LIMIT 1""",
            (project, topic, title + "\n", title + "\x0b", after),
        ).fetchone()
        return row[0] if row else None

    def newer_note(self, hit):
        row = self.db.execute(
            "SELECT rowid FROM memories WHERE memory_id=?", (hit["id"],)
        ).fetchone()
        newer = row and self.same_title(hit["project"], hit["topic"], hit["text"], row[0])
        return (
            f"OLDER NOTE: {newer} is newer under the same title. Where they differ, "
            "trust the newer one.\n"
            if newer
            else ""
        )

    def revise(self, old, row, content, reason):
        # The write transaction already holds SQLite's reserved lock. Do not
        # insert a replacement until we have checked the caller's expected ID.
        key = "memory_" + uuid.uuid4().hex
        try:
            self.db.execute(
                "INSERT INTO memories(memory_id,project,topic,content) VALUES (?,?,?,?)",
                (key, row["project"], row["topic"], content),
            )
        except sqlite3.IntegrityError:
            return (
                "An identical current record exists. Check history before linking.",
                True,
            )
        self.kronos_supersede({"old_id": old, "new_id": key, "reason": reason})
        # The AI answered the old wording, so its reply stays with that version.
        note = (
            f"The AI reply stays with the earlier version. See history {old}.\n"
            if row.get("reply")
            else ""
        )
        return note + "Revised as " + key, False

    def kronos_supersede(self, args):
        self.db.execute(
            """UPDATE memories SET successor=?, reason=?, changed=CURRENT_TIMESTAMP
                           WHERE memory_id=? AND successor IS NULL""",
            (args["new_id"], args["reason"], args["old_id"]),
        )
        return "Correction recorded. Earlier content retained.", False

    def kronos_status(self, args):
        total, active = self.db.execute(
            "SELECT count(*),count(*) FILTER(WHERE successor IS NULL) FROM memories"
        ).fetchone()
        return (
            f"Kronos · developed by sigh · {active} current memories, {total - active} replaced.",
            False,
        )

    @staticmethod
    def scope(args):
        return (
            " AND (:project='' OR project=:project) AND (:topic='' OR topic=:topic)",
            {"project": args.get("project", ""), "topic": args.get("topic", "")},
        )

    def get_memory(self, key):
        row = self.db.execute(
            "SELECT * FROM memories WHERE memory_id=?", (key,)
        ).fetchone()
        if not row:
            return {}
        return dict(row)

    def kronos_context(self, args):
        task = args["task"]
        terms = re.findall(r"\w+", task)[:32]
        if not terms:
            return "Enter searchable words.", True
        scope, params = self.scope(args)
        generation = self.db.execute("SELECT version FROM generation").fetchone()[0]
        code = concept(task)
        today = self.store.clock().date()
        span = window(task, today)
        key = (
            generation,
            params["project"],
            params["topic"],
            code or task,
            today if span else None,
        )
        cached = self.store.cache.get(key)
        if cached is not None:
            return cached, False

        def lookup(phrases):
            expr = " OR ".join('"' + p + '"' for p in phrases)
            records = self.db.execute(
                f"""SELECT memory_id,project,topic,memories.content,
                -bm25(terms,1.0,{REPLY}) AS strength FROM terms JOIN memories
                ON terms.rowid=memories.rowid WHERE terms MATCH :q
                AND successor IS NULL{scope}
                ORDER BY strength DESC,memories.rowid DESC LIMIT 60""",
                dict(params, q=expr),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "project": r[1],
                    "topic": r[2],
                    "text": r[3],
                    "words": r[4],
                    "score": 1 / (1 + i * 0.1),
                }
                for i, r in enumerate(records)
            ]

        ranked = lookup(CONCEPTS[code]) if code else []
        concept_hit = bool(ranked)
        informative = (
            set(canonical(task).split())
            - FILLER
            - set(
                "at in by of from with as into under over through about and or a an the".split()
            )
        )
        if not ranked:
            # Do not let small talk or the date crowd real matches out of the limit.
            meaningful = [t for t in terms if t.casefold() not in SMALL_TALK]
            ranked = lookup(meaningful or terms)
        top = None  # best cosine similarity, when a semantic search ran
        by_words = ranked if concept_hit else self.hybrid_hits(task, ranked)
        # A complete title match is a precise lookup. A first line longer than any
        # title is ordinary text, and must not suppress semantic retrieval.
        title = by_words[0]["text"].partition("\n")[0] if by_words else ""
        precise = (
            bool(informative)
            and len(title) <= 60
            and informative.issubset(canonical(title).split())
        )
        if self.store.vectors and not concept_hit and not precise:
            try:
                nearby = self.store.vectors.search(
                    without_date(task),
                    self.db,
                    scope,
                    params,
                    generation,
                    keep=[hit["id"] for hit in ranked],
                )
                # Nothing within the distance limit is evidence of absence too.
                top = 0.0
                if nearby:
                    near = [r[4] for r in nearby if len(r) > 4]
                    top = max(0.0, 1 - min(near)) if near else None
                    by_words = fuse(
                        ranked,
                        [
                            {
                                "id": r[0],
                                "project": r[1],
                                "topic": r[2],
                                "text": r[3],
                                "start": r[5] if len(r) > 5 else 0,
                                "meaning": r[6] if len(r) > 6 else 1 / (i + 1),
                            }
                            for i, r in enumerate(nearby)
                        ],
                        self.dated(span),
                    )
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                logging.getLogger(__name__).warning(
                    "Kronos semantic lookup unavailable (%s), using text search",
                    type(exc).__name__,
                )
                key = None
        shown = by_words[:5]
        replies = {
            hit["id"]: row[0]
            for hit in shown
            if (
                row := self.db.execute(
                    "SELECT reply FROM memories WHERE memory_id=? AND reply<>''",
                    (hit["id"],),
                ).fetchone()
            )
        }
        verdict, missing = (
            ("good", [])
            if concept_hit
            else confidence(
                without_date(task) if span else task,
                [h["text"] + "\n" + replies.get(h["id"], "") for h in shown],
                top,
            )
        )

        def readable(hit):
            reply = replies.get(hit["id"])
            text = excerpt(
                hit["text"], informative, hit.get("start", 0), 700 if reply else 1200
            )
            if reply:
                text += "\nAI reply: " + excerpt(reply, informative, 0, 480)
            return self.newer_note(hit) + text

        # IDs and their order never depend on the verdict. Only the wording does.
        lines = [
            f"{h['project']}/{h['topic']} {h['id']}\n"
            + ("(unrelated text left out)" if verdict == "none" else readable(h))
            for h in shown
        ]
        head = {
            "none": "Kronos has no memory about this. Say you don't know. "
            "Do not answer from the nearest memories, listed by ID only.",
            "unsure": "Not sure. These are only loosely related. "
            "If the text does not state the answer, say you don't know.",
        }.get(verdict)
        if lines and missing:
            head = (head + "\n" if head else "") + (
                "Not mentioned in these memories: " + ", ".join(missing[:8]) + "."
            )
        if lines and head:
            lines.insert(0, head)
        result = "\n\n".join(lines) or "No matching memories."
        if key and lines and (not code or concept_hit):
            self.store.cache.put(key, result)
        return result, False

    def dated(self, span):
        """How close each memory was saved to the date the question points at."""
        if not span:
            return None

        def score(key):
            row = self.db.execute(
                "SELECT created FROM memories WHERE memory_id=?", (key,)
            ).fetchone()
            return closeness(row[0], span) if row else 0.0

        return score
