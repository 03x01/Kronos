"""One command interface for a local store or a configured MCP connection."""

import argparse
import json
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

from .accounts import add_storage, open_storage
from .core import EARLIER_NAMES


def remote(config, args):
    entry = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"][
        args.server
    ]
    with subprocess.Popen(
        [entry["command"], *entry.get("args", [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as proc:
        timer = threading.Timer(120, proc.kill)
        timer.start()

        def rpc(method, params, request_id=None):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if request_id:
                msg["id"] = request_id
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            if request_id:
                for line in proc.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == request_id:
                        if "error" in reply:
                            raise RuntimeError("Server rejected " + method)
                        return reply["result"]
                raise RuntimeError(
                    "Server disconnected. Check status before retrying a write."
                )

        try:
            rpc(
                "initialize",
                dict(
                    protocolVersion="2025-06-18",
                    capabilities={},
                    clientInfo=dict(name="Kronos CLI", version="0.5.0rc1"),
                ),
                1,
            )
            rpc("notifications/initialized", {})
            tools = {t["name"]: t for t in rpc("tools/list", {}, 2)["tools"]}
            if "kronos_command" not in tools:
                raise RuntimeError("Server does not advertise Kronos commands.")
            # A server from before 0.5 would ignore the current names, so use its own.
            known = tools["kronos_command"].get("inputSchema", {}).get("properties", {})
            scope = {"project": args.project, "topic": args.topic}
            for old, new in EARLIER_NAMES.items():
                if old in known and new not in known:
                    scope[old] = scope.pop(new)
            result = rpc(
                "tools/call",
                dict(
                    name="kronos_command",
                    arguments=dict(command=args.command, **scope),
                ),
                3,
            )
            return "\n".join(
                p["text"] for p in result["content"] if p["type"] == "text"
            ), result.get("isError")
        finally:
            timer.cancel()
            proc.stdin.close()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    p = argparse.ArgumentParser(description="Kronos agent memory")
    p.add_argument("--project", default="")
    p.add_argument("--topic", default="")
    for old, new in EARLIER_NAMES.items():
        p.add_argument("--" + old, dest=new, default="", help=argparse.SUPPRESS)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    add_storage(p, source)
    source.add_argument(
        "--config", type=Path, help="Trusted TOML with a configured stdio MCP server"
    )
    p.add_argument("--server", default="kronos")
    p.add_argument("command", nargs="?", default="help")
    p.add_argument("--model", type=Path)
    args = p.parse_args()
    bound = open_storage(p, args)
    if args.config:
        text, error = remote(args.config, args)
    else:
        from .store import Store

        store = bound or Store(args.db, model=args.model)
        try:
            text, error = store.run(args.command, args.project, args.topic)
        finally:
            store.close()
    print(text)
    return int(bool(error))


if __name__ == "__main__":
    sys.exit(main())
