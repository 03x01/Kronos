import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        with TemporaryDirectory() as tmp:
            for readonly in (False, True):
                args = ["-m", "kronos.server", "--db", str(Path(tmp) / "shared.sqlite")]
                if readonly:
                    args.append("--read-only")
                cfg = StdioServerParameters(command=sys.executable, args=args)
                async with stdio_client(cfg) as pipes:
                    async with ClientSession(*pipes) as c:
                        init = await c.initialize()
                        self.assertIn("recall QUERY", init.instructions)
                        self.assertEqual("read-only" in init.instructions, readonly)
                        status = await c.call_tool(
                            "kronos_command", {"command": "status"}
                        )
                        self.assertIn(
                            "1 current" if readonly else "0 current",
                            status.content[0].text,
                        )
                        tools = await c.list_tools()
                        self.assertIn("kronos_command", [t.name for t in tools.tools])
                        saved = await c.call_tool(
                            "kronos_command",
                            dict(
                                wing="demo",
                                command="teach Weather | Review the local rain report.",
                            ),
                        )
                        self.assertEqual(saved.isError, readonly)
                        got = await c.call_tool(
                            "kronos_command", dict(wing="demo", command="how Weather")
                        )
                        self.assertIn("rain report", got.content[0].text)
