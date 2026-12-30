"""Same-origin WSGI panel for a harness with an existing session middleware."""

import json
import re
import secrets
import sqlite3
from contextlib import closing
from importlib.resources import files

from .core import KronosError
from .store import Request


class Conflict(Exception):
    pass


def _revision(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS panel_identity (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL)"
    )
    db.execute(
        "INSERT OR IGNORE INTO panel_identity VALUES(1,?)", (secrets.token_hex(16),)
    )
    return db.execute(
        "SELECT token || '.' || version FROM panel_identity CROSS JOIN generation"
    ).fetchone()[0]


def _change(store, data):
    with closing(sqlite3.connect(store.path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        rev = _revision(db)
        if data is not None:
            if not isinstance(data, dict) or not all(
                isinstance(v, str) and "\0" not in v for v in data.values()
            ):
                raise ValueError
            op = data.get("action")
            required = {
                "delete": {"confirm"},
                "rename": {"name"},
                "revise": {"id", "reason", "body"},
            }.get(op)
            if not required or set(data) != required | {
                "action",
                "revision",
                "project",
            }:
                raise ValueError
            if data["revision"] != rev:
                raise Conflict
            project = data["project"]
            if not db.execute(
                "SELECT 1 FROM memories WHERE project=?", (project,)
            ).fetchone():
                raise ValueError
            if op == "delete":
                if data["confirm"] != project:
                    raise ValueError
                db.execute(
                    "DELETE FROM terms WHERE rowid IN (SELECT rowid FROM memories WHERE project=?)",
                    (project,),
                )
                db.execute("DELETE FROM memories WHERE project=?", (project,))
            elif op == "rename":
                new = data["name"]
                if not re.fullmatch(r"[\w-]{1,60}", new):
                    raise ValueError
                if db.execute("SELECT 1 FROM memories WHERE project=?", (new,)).fetchone():
                    raise Conflict
                db.execute("UPDATE memories SET project=? WHERE project=?", (new, project))
            else:
                if "|" in data["reason"] or "|" in data["id"]:
                    raise ValueError
                cmd = "revise {id} | {reason} | {body}".format(**data)
                _, failed = Request(db, store).kronos_command(
                    {"command": cmd, "project": project}
                )
                if failed:
                    raise ValueError
            rev = _revision(db)
        rows = [
            dict(row)
            for row in db.execute(
                """SELECT memory_id AS id,project,topic,content,created,successor,reason,changed
               FROM memories ORDER BY project, rowid DESC"""
            )
        ]
        return dict(revision=rev, records=rows)


def account_panel(hub, current_account, *, origin):
    """Mount at /memory/ behind authentication. Use a fixed public origin."""
    if not re.fullmatch(r"https?://[a-zA-Z0-9._-]+(:[0-9]{1,5})?", origin):
        raise ValueError("Configure the exact origin, without a path.")
    page = files("kronos").joinpath("panel.html").read_bytes()

    def app(env, respond):
        def send(status, payload, html=False):
            body = payload if html else json.dumps(payload).encode()
            respond(
                status,
                [
                    (
                        "Content-Type",
                        ("text/html" if html else "application/json")
                        + "; charset=utf-8",
                    ),
                    ("Cache-Control", "private, no-store"),
                    ("X-Content-Type-Options", "nosniff"),
                    (
                        "Content-Security-Policy",
                        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
                    ),
                ],
            )
            return [body]

        who = current_account(env)
        if not isinstance(who, str) or not who.strip():
            return send("401 Unauthorized", {"error": "Sign in first."})
        method = env.get("REQUEST_METHOD")
        path = env.get("PATH_INFO", "")
        if path in ("", "/") and method == "GET":
            return send("200 OK", page, True)
        if path != "/data" or env.get("QUERY_STRING"):
            return send("404 Not Found", {})
        if method not in ("GET", "POST"):
            return send("405 Method Not Allowed", {})
        try:
            data = None
            if method == "POST":
                if (
                    env.get("HTTP_ORIGIN") != origin
                    or env.get("CONTENT_TYPE", "").split(";")[0] != "application/json"
                    or env.get("HTTP_X_KRONOS_PANEL") != "1"
                ):
                    return send("403 Forbidden", {})
                size = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < size <= 32768:
                    raise ValueError
                data = json.loads(env["wsgi.input"].read(size).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
            with closing(hub.account(who)) as store:
                result = _change(store, data)
            return send("200 OK", result)
        except Conflict:
            return send(
                "409 Conflict",
                {
                    "error": "The account or data changed, or the name is taken. Refresh before trying again."
                },
            )
        except (ValueError, KronosError, RecursionError):
            return send(
                "400 Bad Request",
                {"error": "Check the project name, confirmation or revision fields."},
            )
        except sqlite3.Error:
            return send(
                "503 Service Unavailable",
                {"error": "Storage unavailable. Refresh before retrying."},
            )

    return app
