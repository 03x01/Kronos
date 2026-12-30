"""Databases, agents and servers from before 0.5 used other names for the same things."""

import json
import sqlite3
import subprocess
import sys
import unittest
from argparse import Namespace
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from kronos.cli import remote
from kronos.core import current_names
from kronos.store import Store

OLD = "drawer_" + "1" * 32
NEWER = "drawer_" + "2" * 32
SCHEMA_0_4 = f"""
CREATE TABLE memories (
 drawer_id TEXT PRIMARY KEY, wing TEXT NOT NULL, room TEXT NOT NULL,
 content TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 successor TEXT REFERENCES memories(drawer_id), reason TEXT, changed TEXT,
 reply TEXT NOT NULL DEFAULT ''
);
CREATE TABLE generation (id INTEGER PRIMARY KEY CHECK (id=1), version INTEGER NOT NULL);
INSERT INTO generation VALUES(1,0);
CREATE TRIGGER bump_insert AFTER INSERT ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER bump_change AFTER UPDATE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE TRIGGER bump_delete AFTER DELETE ON memories BEGIN UPDATE generation SET version=version+1; END;
CREATE UNIQUE INDEX no_duplicate ON memories(wing,room,content) WHERE successor IS NULL;
CREATE VIRTUAL TABLE terms USING fts5(content, reply, tokenize='porter unicode61');
CREATE TRIGGER index_memory AFTER INSERT ON memories BEGIN
 INSERT INTO terms(rowid,content,reply) VALUES (new.rowid,new.content,new.reply);
END;
INSERT INTO memories VALUES
 ('{NEWER}','lab','facts','Backups' || char(10) || 'Snapshots run at noon.','2026-12-02 08:00:00',NULL,NULL,NULL,'Noon it is.'),
 ('{OLD}','lab','facts','Backups' || char(10) || 'Snapshots run at dawn.','2026-12-01 08:00:00','{NEWER}','moved','2026-12-02 08:00:00','');
"""
# Answers like a server from before 0.5, and repeats the arguments it was sent.
OLD_SERVER = """
import json, sys
for line in sys.stdin:
    ask = json.loads(line)
    if "id" not in ask:
        continue
    names = dict.fromkeys(["command", "wing", "room"], {"type": "string"})
    print(json.dumps({"jsonrpc": "2.0", "id": ask["id"], "result": {
        "initialize": {},
        "tools/list": {"tools": [{"name": "kronos_command", "inputSchema": {"properties": names}}]},
        "tools/call": {"content": [{"type": "text", "text": json.dumps(ask["params"].get("arguments"))}]},
    }[ask["method"]]}), flush=True)
"""


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "old.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(SCHEMA_0_4)

    def rows(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute("SELECT rowid,* FROM memories ORDER BY rowid").fetchall()

    def test_every_row_survives_and_the_names_change_once(self):
        before = self.rows()
        for _ in range(2):
            Store(self.db)
            self.assertEqual(self.rows(), before)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(
                [r[1] for r in db.execute("PRAGMA table_info(memories)")][:3],
                ["memory_id", "project", "topic"],
            )
            # The link between versions follows the renamed column.
            self.assertEqual(
                db.execute("PRAGMA foreign_key_list(memories)").fetchone()[2:5],
                ("memories", "successor", "memory_id"),
            )
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_old_ids_keep_working(self):
        store = Store(self.db)
        found = store.run("recall snapshots", "lab")[0]
        self.assertIn(f"lab/facts {NEWER}", found)
        self.assertIn("AI reply: Noon it is.", found)
        self.assertNotIn("dawn", found)
        history = store.run("history " + OLD, "lab")[0]
        self.assertLess(history.index("dawn"), history.index("noon"))
        self.assertIn(
            "Not saved", store.run("remember Backups | Snapshots run at noon.", "lab")[0]
        )
        text, error = store.run(
            f"revise {NEWER} | moved again | Snapshots run at dusk.", "lab"
        )
        self.assertFalse(error, text)
        self.assertRegex(text.split()[-1], "^memory_[0-9a-f]{32}$")
        self.assertIn("dusk", store.run("history " + OLD, "lab")[0])
        self.assertTrue(store.run("history " + OLD, "elsewhere")[1])

    def test_argument_names(self):
        self.assertEqual(
            current_names({"command": "status", "wing": "lab", "room": ""}),
            {"command": "status", "project": "lab"},
        )
        self.assertEqual(
            current_names({"project": "new", "wing": "old"}), {"project": "new"}
        )

    def test_command_line_takes_both(self):
        for flag in ("--project", "--wing"):
            for name, expected in (("lab", True), ("other", False)):
                out = subprocess.run(
                    [sys.executable, "-m", "kronos.cli", "--db", str(self.db)]
                    + [flag, name, "recall snapshots"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
                self.assertEqual("noon" in out.stdout, expected, out)

    def test_command_line_speaks_to_an_older_server(self):
        script = self.folder / "server.py"
        script.write_text(OLD_SERVER, encoding="utf-8")
        config = self.folder / "config.toml"
        config.write_text(
            f"[mcp_servers.kronos]\ncommand = {json.dumps(sys.executable)}\n"
            f"args = [{json.dumps(str(script))}]\n",
            encoding="utf-8",
        )
        text, error = remote(
            config,
            Namespace(server="kronos", command="status", project="lab", topic="facts"),
        )
        self.assertFalse(error)
        self.assertEqual(
            json.loads(text), {"command": "status", "wing": "lab", "room": "facts"}
        )


class OlderAgent(unittest.IsolatedAsyncioTestCase):
    async def test_an_older_agent_stays_inside_its_project(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "shared.sqlite"
            Store(db).run("remember Paint | The hallway will be green.", "house")
            Store(db).run("remember Paint | The boat will be blue.", "marina")
            cfg = StdioServerParameters(
                command=sys.executable, args=["-m", "kronos.server", "--db", str(db)]
            )
            async with stdio_client(cfg) as pipes, ClientSession(*pipes) as agent:
                await agent.initialize()
                for name in ("project", "wing"):
                    reply = await agent.call_tool(
                        "kronos_command", {"command": "recall paint", name: "house"}
                    )
                    self.assertIn("green", reply.content[0].text)
                    self.assertNotIn("blue", reply.content[0].text)


if __name__ == "__main__":
    unittest.main()
