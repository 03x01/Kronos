"""Local SQLite backend. All operations run in a single request transaction."""

import logging
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from threading import RLock

from .core import Commands, KronosError, confidence
from .routing import CONCEPTS, FILLER, Recent, canonical, concept

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
 drawer_id TEXT PRIMARY KEY, wing TEXT NOT NULL, room TEXT NOT NULL,
 content TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 successor TEXT REFERENCES memories(drawer_id), reason TEXT, changed TEXT
);
CREATE TABLE IF NOT EXISTS generation (id INTEGER PRIMARY KEY CHECK (id=1), version INTEGER NOT NULL);
INSERT OR IGNORE INTO generation VALUES(1,0);
CREATE TRIGGER IF NOT EXISTS bump_insert AFTER INSERT ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER IF NOT EXISTS bump_change AFTER UPDATE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER IF NOT EXISTS bump_delete AFTER DELETE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE UNIQUE INDEX IF NOT EXISTS no_duplicate ON memories(wing,room,content) WHERE successor IS NULL;
CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(content, tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS index_memory AFTER INSERT ON memories BEGIN
 INSERT INTO terms(rowid,content) VALUES (new.rowid,new.content);
END;
"""


def fuse_rankings(lexical, semantic):
    """Reciprocal rank fusion over distinct drawers, with stable lexical ties."""
    totals = {}
    items = {}
    for ranking, weight in ((lexical, 1.0), (semantic, 0.75)):
        for rank, item in enumerate(ranking[:5], start=1):
            key = item["id"]
            items.setdefault(key, item)
            totals[key] = totals.get(key, 0.0) + weight / (rank + 2)
    return [items[key] for key in sorted(items, key=totals.get, reverse=True)]


class Store:
    def __init__(self, path, model=None, persistent=False):
        self.cache = Recent()
        self.reader = None
        self.gate = RLock()
        self.vectors = None
        if model:
            from .vectors import LocalVectors

            self.vectors = LocalVectors(model)
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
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

    def run(self, command, wing="", room=""):
        if not isinstance(command, str) or "\x00" in command:
            return "Expected a text command without null characters.", True
        if command.strip().lower().lstrip("/").split()[:1] in (["recall"], ["how"]):
            with self.gate:
                if self.reader:
                    with self.reader as db:
                        db.execute("BEGIN")
                        return Request(db, self).kronos_command(
                            dict(command=command, wing=wing, room=room)
                        )
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "BEGIN IMMEDIATE"
                if command.strip().lower().lstrip("/").split()[:1]
                in (["remember"], ["teach"], ["correct"], ["revise"])
                else "BEGIN"
            )
            try:
                text, error = Request(db, self).kronos_command(
                    dict(command=command, wing=wing, room=room)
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
    def drawer_arg(value):
        return value if re.fullmatch("drawer_[a-f0-9]{32}", value) else None

    def kronos_save(self, args):
        key = "drawer_" + uuid.uuid4().hex
        earlier = self.same_title(args["wing"], args["room"], args["content"])
        values = (key, args["wing"], args["room"], args["content"])
        try:
            self.db.execute(
                "INSERT INTO memories(drawer_id,wing,room,content) VALUES (?,?,?,?)",
                values,
            )
        except sqlite3.IntegrityError:
            return "Not saved: identical active memory in this room.", False
        # The new ID stays the last word of the reply for callers that read it there.
        note = (
            f"{earlier} is current under the same title. If this replaces it, use "
            f"correct {earlier} {key} REASON.\n"
            if earlier
            else ""
        )
        return note + "Saved as " + key, False

    def same_title(self, wing, room, content, after=0):
        """Newest current memory with this title in the room, saved after a given row."""
        title = content.partition("\n")[0]
        # The bounds hold exactly the texts that start with title and a line break,
        # so SQLite can answer from the (wing, room, content) index.
        row = self.db.execute(
            """SELECT drawer_id FROM memories WHERE wing=? AND room=? AND content>=?
            AND content<? AND successor IS NULL AND rowid>? ORDER BY rowid DESC LIMIT 1""",
            (wing, room, title + "\n", title + "\x0b", after),
        ).fetchone()
        return row[0] if row else None

    def newer_note(self, hit):
        row = self.db.execute(
            "SELECT rowid FROM memories WHERE drawer_id=?", (hit["id"],)
        ).fetchone()
        newer = row and self.same_title(hit["wing"], hit["room"], hit["text"], row[0])
        return (
            f"OLDER NOTE: {newer} is newer under the same title. Where they differ, "
            "trust the newer one.\n"
            if newer
            else ""
        )

    def revise(self, old, row, content, reason):
        # The write transaction already holds SQLite's reserved lock. Do not
        # insert a replacement until we have checked the caller's expected ID.
        key = "drawer_" + uuid.uuid4().hex
        try:
            self.db.execute(
                "INSERT INTO memories(drawer_id,wing,room,content) VALUES (?,?,?,?)",
                (key, row["wing"], row["room"], content),
            )
        except sqlite3.IntegrityError:
            return (
                "An identical current record exists. Check history before linking.",
                True,
            )
        self.kronos_supersede(dict(old_id=old, new_id=key, reason=reason))
        return "Revised as " + key, False

    def kronos_supersede(self, args):
        self.db.execute(
            """UPDATE memories SET successor=?, reason=?, changed=CURRENT_TIMESTAMP
                           WHERE drawer_id=? AND successor IS NULL""",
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
            " AND (:wing='' OR wing=:wing) AND (:room='' OR room=:room)",
            dict(wing=args.get("wing", ""), room=args.get("room", "")),
        )

    def get_memory(self, key):
        row = self.db.execute(
            "SELECT * FROM memories WHERE drawer_id=?", (key,)
        ).fetchone()
        if not row:
            return {}
        return dict(row)

    def kronos_context(self, args):
        terms = re.findall(r"\w+", args["task"])[:32]
        if not terms:
            return "Enter searchable words.", True
        scope, params = self.scope(args)
        sql = (
            """SELECT drawer_id,wing,room,memories.content FROM terms JOIN memories
            ON terms.rowid=memories.rowid WHERE terms MATCH :q AND successor IS NULL"""
            + scope
        )
        generation = self.db.execute("SELECT version FROM generation").fetchone()[0]
        code = concept(args["task"])
        key = (
            generation,
            params["wing"],
            params["room"],
            code or args["task"],
        )
        cached = self.store.cache.get(key)
        if cached is not None:
            return cached, False

        def lookup(phrases):
            expr = " OR ".join('"' + p + '"' for p in phrases)
            return self.db.execute(
                sql + " ORDER BY bm25(terms),memories.rowid DESC LIMIT 20",
                dict(params, q=expr),
            ).fetchall()

        rows = lookup(CONCEPTS[code]) if code else []
        concept_hit = bool(rows)
        informative = (
            set(canonical(args["task"]).split())
            - FILLER
            - set(
                "at in by of from with as into under over through about and or a an the".split()
            )
        )
        if not rows:
            # Do not let a shared article crowd real matches out of the FTS limit.
            meaningful = [term for term in terms if term.casefold() in informative]
            rows = lookup(meaningful or terms)

        def hits(records):
            return [
                dict(
                    id=r[0],
                    wing=r[1],
                    room=r[2],
                    text=r[3],
                    score=1 / (1 + i * 0.1),
                    old=False,
                )
                for i, r in enumerate(records)
            ]

        ranked = hits(rows)
        top = None  # best cosine similarity, when a semantic search ran
        if not concept_hit:
            ranked = self.hybrid_hits(args["task"], ranked)
        if self.store.vectors and not concept_hit:
            # A complete title match is a precise lookup. A single word in
            # a long conversation is not enough to suppress semantic retrieval.
            precise = bool(
                informative
                and ranked
                and informative.issubset(
                    canonical(ranked[0]["text"].partition("\n")[0]).split()
                )
            )
            if not precise:
                try:
                    nearby = self.store.vectors.search(
                        args["task"],
                        self.db,
                        scope,
                        params,
                        generation,
                        max_distance=0.90
                        if len(ranked) >= 5 and len(informative) > 1
                        else 0.68,
                    )
                    # Nothing within the distance limit is evidence of absence too.
                    top = 0.0
                    if nearby:
                        ranked = fuse_rankings(ranked, hits(nearby))
                        near = [r[4] for r in nearby if len(r) > 4]
                        top = 1 - min(near) if near else None
                except (ImportError, OSError, RuntimeError, ValueError) as exc:
                    logging.warning(
                        "Kronos semantic lookup unavailable (%s), using text search",
                        type(exc).__name__,
                    )
                    key = None
        shown = [h for h in ranked[:5] if not h["old"]]
        verdict, missing = (
            ("good", [])
            if concept_hit
            else confidence(args["task"], [h["text"] for h in shown], top)
        )
        # IDs and their order never depend on the verdict. Only the wording does.
        lines = [
            f"{h['wing']}/{h['room']} {h['id']}\n"
            + (
                "(unrelated text left out)"
                if verdict == "none"
                else self.newer_note(h) + h["text"][:1200]
            )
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
