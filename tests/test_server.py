import sys
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_shared_procedure_refresh_across_live_agents(self):
        with TemporaryDirectory() as tmp:
            async with AsyncExitStack() as stack:

                async def connect(name, readonly=False):
                    args = ["-m", "kronos.server", "--db", str(Path(tmp) / name)]
                    if readonly:
                        args.append("--read-only")
                    cfg = StdioServerParameters(command=sys.executable, args=args)
                    pipes = await stack.enter_async_context(stdio_client(cfg))
                    client = await stack.enter_async_context(ClientSession(*pipes))
                    await client.initialize()
                    return client

                async def run(agent, command, project="support", error=False):
                    reply = await agent.call_tool(
                        "kronos_command", {"command": command, "project": project}
                    )
                    self.assertEqual(reply.isError, error)
                    return reply.content[0].text

                writer = await connect("shared.sqlite")
                reader = await connect("shared.sqlite", readonly=True)
                private = await connect("private.sqlite")
                saved = await run(writer, "teach Recovery | Restore the old snapshot.")
                before = await run(reader, "how Recovery")
                self.assertIn("old snapshot", before)
                self.assertEqual(await run(reader, "how Recovery"), before)
                key = saved.split()[-1]
                await run(
                    writer,
                    f"revise {key} | Updated workflow | Verify integrity before restoring.",
                )
                after = await run(reader, "how Recovery")
                self.assertIn("Verify integrity", after)
                self.assertNotIn("old snapshot", after)
                self.assertNotIn(
                    "Verify integrity", await run(reader, "how Recovery", "other")
                )
                self.assertNotIn("Verify integrity", await run(private, "how Recovery"))
                await run(
                    reader, "teach Recovery | An unauthorized change.", error=True
                )

    async def test_stdio(self):
        with TemporaryDirectory() as tmp:
            for readonly in (False, True):
                args = ["-m", "kronos.server", "--db", str(Path(tmp) / "shared.sqlite")]
                if readonly:
                    args.append("--read-only")
                cfg = StdioServerParameters(command=sys.executable, args=args)
                async with stdio_client(cfg) as pipes, ClientSession(*pipes) as c:
                    init = await c.initialize()
                    self.assertIn("recall QUERY", init.instructions)
                    self.assertEqual("read-only" in init.instructions, readonly)
                    status = await c.call_tool("kronos_command", {"command": "status"})
                    self.assertIn(
                        "1 current" if readonly else "0 current",
                        status.content[0].text,
                    )
                    tools = await c.list_tools()
                    self.assertIn("kronos_command", [t.name for t in tools.tools])
                    saved = await c.call_tool(
                        "kronos_command",
                        {
                            "project": "demo",
                            "command": "teach Weather | Review the local rain report.",
                        },
                    )
                    self.assertEqual(saved.isError, readonly)
                    got = await c.call_tool(
                        "kronos_command", {"project": "demo", "command": "how Weather"}
                    )
                    self.assertIn("rain report", got.content[0].text)
