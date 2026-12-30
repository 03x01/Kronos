import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from kronos.accounts import MemoryHub
from kronos.panel import account_panel


class Accounts(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.hub = MemoryHub(self.root, "app")
        self.alice = self.hub.account("alice")
        self.bob = self.hub.account("bob")
        self.addCleanup(self.alice.close)
        self.addCleanup(self.bob.close)
        self.uid = "alice"
        self.panel = account_panel(
            self.hub, lambda env: self.uid, origin="https://example.org"
        )
        self.key = self.alice.run("remember Project | Alice private data.", "shared")[
            0
        ].split()[-1]
        self.bob.run("remember Project | Bob private data.", "shared")

    def request(self, data=None, status=200, **env):
        buf = json.dumps(data).encode()
        req = dict(
            REQUEST_METHOD="GET" if data is None else "POST",
            PATH_INFO="/data",
            HTTP_ORIGIN="https://example.org",
            HTTP_X_KRONOS_PANEL="1",
            CONTENT_TYPE="application/json",
            CONTENT_LENGTH=str(len(buf)),
        )
        req["wsgi.input"] = io.BytesIO(buf)
        req.update(env)
        codes = []
        body = b"".join(self.panel(req, lambda s, h: codes.append(int(s.split()[0]))))
        self.assertEqual(codes, [status], body)
        return json.loads(body)

    def change(self, action, **kw):
        return dict(
            action=action, project="shared", revision=self.request()["revision"], **kw
        )

    def test_scopes(self):
        stores = [
            self.hub.owner(),
            self.hub.harness(),
            self.hub.account("owner"),
            self.hub.account("harness"),
            MemoryHub(self.root, "other").account("alice"),
            self.hub.account("../../alice"),
        ]
        for s in stores:
            self.addCleanup(s.close)
        self.assertEqual(len({s.path for s in stores + [self.alice, self.bob]}), 8)
        for s in stores:
            self.assertTrue(s.path.is_relative_to(self.root))
            self.assertIn("0 current", s.run("status")[0])
            s.run("remember Project | Hidden service note.", "shared")
        self.assertNotIn("Hidden", str(self.request()))
        self.assertNotIn("Bob", str(self.request()))
        self.assertNotIn("Alice", self.bob.run("recall Project")[0])
        for command in [
            "history " + self.key,
            "revise " + self.key + " | change | overwrite old note",
        ]:
            self.assertTrue(self.bob.run(command, "shared")[1])
        for bad in [None, False, "", " alice", "   ", "a\x00b"]:
            with self.assertRaises(ValueError):
                self.hub.account(bad)

    def test_stale_and_account_switch(self):
        payload = self.change("delete", confirm="shared")
        self.uid = "bob"
        self.request(payload, 409)
        self.assertIn("Bob", str(self.request()))
        self.uid = "alice"
        self.alice.run("remember New | concurrent writer", "shared")
        self.request(payload, 409)
        self.assertEqual(len(self.request()["records"]), 2)

    def test_panel_authority(self):
        delete = self.change("delete", confirm="shared")
        self.request(dict(delete, account="bob"), 400)
        self.request(delete, 403, HTTP_ORIGIN="https://other.example.org")
        self.request(delete, 403, HTTP_X_KRONOS_PANEL="")
        self.request(status=404, QUERY_STRING="account=bob")
        self.request(dict(delete, confirm="wrong"), 400)
        self.request(self.change("rename", name="../other"), 400)
        self.uid = None
        self.request(status=401)
        self.request(delete, 401)
        self.assertIn("Alice", self.alice.run("recall Project")[0])

    def test_revision_rename_delete(self):
        self.alice.run("remember Project | Independent notes.", "keep")
        self.alice.run("teach Setup | Read the project steps.", "shared")
        self.assertIn("Alice", self.alice.run("recall Project", "shared")[0])
        self.request(self.change("rename", name="keep"), 409)
        self.request(
            self.change(
                "revise", id=self.key, body="New private data.", reason="correction"
            )
        )
        self.assertIn("New private", self.alice.run("recall Project", "shared")[0])
        renamed = self.request(self.change("rename", name="moved"))
        self.assertIn("Alice", self.alice.run("history " + self.key, "moved")[0])
        self.assertIn("No matching", self.alice.run("recall Project", "shared")[0])
        after = self.request(
            dict(
                action="delete",
                project="moved",
                confirm="moved",
                revision=renamed["revision"],
            )
        )
        self.assertEqual([r["project"] for r in after["records"]], ["keep"])
        self.assertTrue(self.alice.run("history " + self.key, "moved")[1])
        self.assertIn("No matching", self.alice.run("how Setup")[0])
        self.assertIn("Bob", self.bob.run("recall Project")[0])
        # Ensure deleted FTS entries cannot survive a rowid reuse.
        self.assertFalse(
            self.alice.run("remember Extra | Additional record.", "keep")[1]
        )
        self.assertEqual(
            self.alice.reader.execute("SELECT count(*) FROM terms").fetchone()[0], 2
        )

    def test_incomplete_cli_bindings_fail_closed(self):
        for args in (
            ["--root", str(self.root), "--app", "app"],
            ["--db", str(self.alice.path), "--account", "bob"],
            ["--root", str(self.root), "--app", "app", "--account", "bob", "--owner"],
        ):
            result = subprocess.run(
                [sys.executable, "-m", "kronos.cli", *args, "status"],
                capture_output=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)

    def test_panel_asset(self):
        codes = []
        page = b"".join(
            self.panel(
                {"REQUEST_METHOD": "GET", "PATH_INFO": "/"},
                lambda s, h: codes.append(s),
            )
        )
        self.assertEqual(codes, ["200 OK"])
        self.assertIn(b"My memories", page)
        self.assertNotIn(b"Alice private", page)

    def test_foreign_memory(self):
        self.uid = "bob"
        self.request(
            self.change(
                "revise", id=self.key, body="Unwanted edit.", reason="incorrect"
            ),
            400,
        )
        self.assertIn("Alice", self.alice.run("recall Project")[0])


class MCPAccounts(unittest.IsolatedAsyncioTestCase):
    async def test_server_binding(self):
        with TemporaryDirectory() as root:
            for user in ["one", "two", "one"]:
                cfg = StdioServerParameters(
                    command=sys.executable,
                    args=[
                        "-m",
                        "kronos.server",
                        "--root",
                        root,
                        "--app",
                        "demo",
                        "--account",
                        user,
                    ],
                )
                async with (
                    stdio_client(cfg) as streams,
                    ClientSession(*streams) as client,
                ):
                    await client.initialize()
                    tool = (await client.list_tools()).tools[0]
                    self.assertEqual(
                        set(tool.inputSchema["properties"]), {"project", "topic", "command"}
                    )

                    async def call(cmd):
                        return (
                            (
                                await client.call_tool(
                                    "kronos_command", {"command": cmd, "project": "lab"}
                                )
                            )
                            .content[0]
                            .text
                        )

                    result = await call("recall weather")
                    if user == "two":
                        self.assertNotIn("sunny", result)
                        await call("remember Weather | Overcast with rain.")
                    elif not hasattr(self, "wrote"):
                        await call("remember Weather | It is sunny today.")
                        self.wrote = True
                    else:
                        self.assertIn("sunny", result)
                        self.assertNotIn("Overcast", result)
