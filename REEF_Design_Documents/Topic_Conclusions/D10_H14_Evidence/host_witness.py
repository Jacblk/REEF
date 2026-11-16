"""H14 checkpoint service. Run on the Windows host, outside the reef VM."""

import argparse
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import socket
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def utc():
    return datetime.now(UTC).isoformat()


def connect(path, readonly=False):
    mode = "ro" if readonly else "rwc"
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=8)
    conn.row_factory = sqlite3.Row
    if not readonly:
        conn.execute("PRAGMA synchronous=FULL")
    return conn


def initialize(path, instance, port):
    with closing(connect(path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS installation (
                id INTEGER PRIMARY KEY CHECK(id=1), witness_id TEXT, created TEXT
            );
            CREATE TABLE IF NOT EXISTS anchors (
                branch TEXT PRIMARY KEY, generation INTEGER NOT NULL,
                digest TEXT NOT NULL, visibility TEXT NOT NULL, claim_hash TEXT
            );
            CREATE TABLE IF NOT EXISTS starts (
                instance TEXT PRIMARY KEY, utc TEXT, pid INTEGER, host TEXT, port INTEGER, db_path TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, utc TEXT, instance TEXT, branch TEXT, op TEXT,
                status INTEGER, generation INTEGER, pending INTEGER, digest TEXT, visibility TEXT
            );
        """)
        conn.execute("INSERT OR IGNORE INTO installation VALUES (1,?,?)", (secrets.token_hex(16), utc()))
        conn.execute("INSERT INTO starts VALUES (?,?,?,?,?,?)",
                     (instance, utc(), os.getpid(), socket.gethostname(), port, str(path.resolve())))
        return conn.execute("SELECT witness_id FROM installation").fetchone()[0]


def state(row):
    return {"generation": row["generation"], "pending": row["claim_hash"] is not None,
            "digest": row["digest"], "visibility": row["visibility"]}


def validate(req):
    if not isinstance(req, dict) or not isinstance(req.get("branch"), str):
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", req["branch"]):
        return False
    ops = {"register": {"digest", "visibility"}, "read": set(),
           "begin": {"generation", "digest"},
           "finish": {"generation", "digest", "claim", "new_digest", "new_visibility"}}
    op = req.get("op")
    if not isinstance(op, str) or op not in ops or set(req) != {"op", "branch"} | ops[op]:
        return False
    for field in ops[op]:
        value = req[field]
        if field == "generation":
            if type(value) is not int or not 0 <= value < 2**63 - 1:
                return False
        elif not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            return False
    return True


def transition(conn, req, row):
    branch, op = req["branch"], req["op"]
    if op == "register":
        if row is not None:
            return 409, {"error": "Branch already registered."}
        conn.execute("INSERT INTO anchors VALUES (?,0,?,?,NULL)", (branch, req["digest"], req["visibility"]))
        return 200, {}
    if row is None:
        return 404, {"error": "Unknown branch."}
    if op == "read":
        return 200, {}
    if req["generation"] != row["generation"] or req["digest"] != row["digest"]:
        return 409, {"error": "Expected checkpoint differs."}
    if op == "begin":
        if row["claim_hash"] is not None:
            return 409, {"error": "A write is pending."}
        claim = secrets.token_hex(32)
        hashed = hashlib.sha256(claim.encode("ascii")).hexdigest()
        conn.execute("UPDATE anchors SET claim_hash=? WHERE branch=?", (hashed, branch))
        return 200, {"claim": claim}
    hashed = hashlib.sha256(req["claim"].encode("ascii")).hexdigest()
    if row["claim_hash"] is None or not hmac.compare_digest(row["claim_hash"], hashed):
        return 409, {"error": "Write claim is invalid."}
    if req["new_digest"] == row["digest"] and req["new_visibility"] != row["visibility"]:
        return 409, {"error": "Visibility changed for the same state digest."}
    increment = int(req["new_digest"] != row["digest"])
    conn.execute("UPDATE anchors SET generation=generation+?,digest=?,visibility=?,claim_hash=NULL WHERE branch=?",
                 (increment, req["new_digest"], req["new_visibility"], branch))
    return 200, {}


def apply_request(path, instance, req):
    with closing(connect(path)) as conn, conn:
        # The decision, claim and trace are serialized in this one durable transaction.
        conn.execute("BEGIN IMMEDIATE")
        select = "SELECT * FROM anchors WHERE branch=?"
        args = (req["branch"],)
        row = conn.execute(select, args).fetchone()
        code, body = transition(conn, req, row)
        current = conn.execute(select, args).fetchone()
        public = state(current) if current else {}
        conn.execute("INSERT INTO events(utc,instance,branch,op,status,generation,pending,digest,visibility) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (utc(), instance, req["branch"], req["op"], code,
                     public.get("generation"), public.get("pending"), public.get("digest"), public.get("visibility")))
        if code == 200:
            body.update(public)
        return code, body


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, body):
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != "/v1/checkpoint":
            self.reply(404, {"error": "Unknown endpoint."})
            return
        supplied = self.headers.get("Authorization", "").encode("utf-8")
        if not hmac.compare_digest(supplied, self.server.authorization):
            self.reply(403, {"error": "Unauthorized."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("invalid request length")
            self.connection.settimeout(8)
            req = json.loads(self.rfile.read(size))
            if not validate(req):
                raise ValueError("invalid request fields")
        except (ValueError, TimeoutError):
            self.reply(400, {"error": "Invalid checkpoint request."})
            return
        try:
            code, body = apply_request(self.server.db, self.server.instance, req)
        except sqlite3.Error:
            self.reply(503, {"error": "Checkpoint storage unavailable."})
            return
        self.reply(code, body)


def export(path, target):
    with closing(connect(path, readonly=True)) as conn:
        conn.execute("BEGIN")
        anchors = {r["branch"]: state(r) for r in conn.execute("SELECT * FROM anchors ORDER BY branch")}
        result = {
            "exported_utc": utc(), "host": socket.gethostname(), "os": platform.platform(),
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "db_path": str(path.resolve()),
            "installation": dict(conn.execute("SELECT witness_id,created FROM installation").fetchone()),
            "starts": [dict(r) for r in conn.execute("SELECT * FROM starts ORDER BY rowid")],
            "anchors": anchors, "events": [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY seq")],
            "host_program_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
    with target.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--ready", type=Path)
    action.add_argument("--export", type=Path)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.export:
        export(args.db, args.export)
        return
    token = os.environ.get("H14_WITNESS_TOKEN", "")
    if len(token) < 24:
        parser.error("Set H14_WITNESS_TOKEN to a random per-run credential of at least 24 characters.")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.authorization = ("Bearer " + token).encode("utf-8")
        server.db = args.db
        server.instance = secrets.token_hex(8)
        port = server.server_address[1]
        witness = initialize(args.db, server.instance, port)
        ready = {"host": socket.gethostname(), "os": platform.system(), "pid": os.getpid(),
                 "port": port, "db_path": str(args.db.resolve()), "instance": server.instance,
                 "witness_id": witness, "utc": utc()}
        temporary = args.ready.with_name(args.ready.name + "." + server.instance)
        temporary.write_text(json.dumps(ready), encoding="utf-8")
        os.replace(temporary, args.ready)
        server.serve_forever()


if __name__ == "__main__":
    main()
