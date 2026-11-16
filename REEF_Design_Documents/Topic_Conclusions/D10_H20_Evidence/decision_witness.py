"""H20 Windows checkpoint and durable decision for the synthetic accept-I1 operation."""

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
import subprocess
import sys
import time
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "D10_H14_Evidence"))
import host_witness as checkpoint

RECEIPT = {"issuer": "S", "invitation": "I1", "terms": "v1", "actor": "standing",
           "operation": "accept-I1", "action": "accept", "order": 1, "tick": 8, "commitment": "C1"}
SCOPED = {"decision_read", "decide_commit", "decide_abort"}
LEGACY = {"read", "begin", "finish", "register"}


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def hex_digest(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def validate(req):
    if not isinstance(req, dict) or not isinstance(req.get("op"), str):
        return False
    op = req["op"]
    if op in LEGACY:
        return checkpoint.validate(req)
    if op not in SCOPED | {"begin_accept"}:
        return False
    if not checkpoint.validate({"op": "begin", "branch": req.get("branch"),
                                "generation": req.get("generation"), "digest": req.get("digest")}):
        return False
    fields = {"target", "target_visibility", "receipt_sha"} if op == "begin_accept" else {"claim"}
    expected = {"op", "branch", "generation", "digest"} | fields
    if op == "decide_commit":
        expected.add("receipt")
        receipt = req.get("receipt")
        if not isinstance(receipt, dict) or set(receipt) != set(RECEIPT) | {"signature"}:
            return False
        if not all(type(receipt[k]) is type(v) and receipt[k] == v for k,v in RECEIPT.items()):
            return False
        if not hex_digest(receipt["signature"]):
            return False
    return set(req) == expected and all(hex_digest(req[k]) for k in fields)


def initialize(path, instance, port):
    identity = checkpoint.initialize(path, instance, port)
    with closing(checkpoint.connect(path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS anchor_modes (
                branch TEXT PRIMARY KEY, decision_required INTEGER NOT NULL CHECK(decision_required IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS decisions (
                branch TEXT PRIMARY KEY, operation TEXT NOT NULL, claim_sha256 TEXT NOT NULL UNIQUE,
                generation INTEGER NOT NULL, base TEXT NOT NULL, base_visibility TEXT NOT NULL,
                target TEXT NOT NULL, target_visibility TEXT NOT NULL, receipt_sha TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('undecided','committed','aborted')), receipt TEXT,
                CHECK((status='committed') = (receipt IS NOT NULL))
            );
            CREATE TABLE IF NOT EXISTS decision_events (
                seq INTEGER PRIMARY KEY, branch TEXT NOT NULL, operation TEXT NOT NULL,
                claim_sha256 TEXT NOT NULL, status TEXT NOT NULL, receipt_sha TEXT NOT NULL
            );
        """)
    return identity


def decision_row(conn, branch):
    return conn.execute("SELECT * FROM decisions WHERE branch=?", (branch,)).fetchone()


def project(row, *, public=False):
    if row is None:
        return None
    data = dict(row)
    receipt = json.loads(data["receipt"]) if data["receipt"] is not None else None
    data["stored_receipt_sha256"] = sha(encode(receipt)) if receipt is not None else None
    data["receipt"] = {k:v for k,v in receipt.items() if k != "signature"} if public and receipt else receipt
    return data


def refuse(message):
    return 409, {"error": message}


def begin_accept(conn, req, anchor):
    if req["target"] == req["digest"] or decision_row(conn, req["branch"]) is not None:
        return refuse("Invalid acceptance target or operation already reserved.")
    code, reply = checkpoint.transition(conn, dict(req, op="begin"), anchor)
    if code != 200:
        return code, reply
    branch = req["branch"]
    conn.execute("INSERT INTO decisions VALUES (?, 'accept-I1', ?, ?, ?, ?, ?, ?, ?, 'undecided', NULL)",
                 (branch, sha(reply["claim"].encode("ascii")), anchor["generation"], anchor["digest"],
                  anchor["visibility"], req["target"], req["target_visibility"], req["receipt_sha"]))
    conn.execute("UPDATE anchor_modes SET decision_required=1 WHERE branch=?", (branch,))
    reply["decision"] = project(decision_row(conn, branch))
    return code, reply


def decision_request(conn, req, anchor, required):
    branch, op = req["branch"], req["op"]
    original = decision_row(conn, branch)
    claim_hash = sha(req["claim"].encode("ascii"))
    if (original is None or not hmac.compare_digest(claim_hash, original["claim_sha256"])
            or (req["generation"], req["digest"]) != (original["generation"], original["base"])):
        return refuse("Original reservation binding differs.")
    if op == "decision_read":
        return 200, {"decision": project(original)}
    commit = op == "decide_commit"
    outcome = "committed" if commit else "aborted"
    receipt = encode(req["receipt"]) if commit else None
    if commit and not hmac.compare_digest(sha(receipt), original["receipt_sha"]):
        return refuse("Signed receipt differs from the original reservation.")
    if original["status"] == outcome:
        return 200, {"decision": project(original)}
    if original["status"] != "undecided":
        return refuse("The original decision is already final.")
    if (not required or anchor["claim_hash"] != claim_hash or
            (anchor["generation"],anchor["digest"],anchor["visibility"]) !=
            (original["generation"],original["base"],original["base_visibility"])):
        return refuse("Original reservation is no longer current.")
    conn.execute("UPDATE decisions SET status=?, receipt=? WHERE branch=? AND status='undecided'",
                 (outcome, receipt.decode() if commit else None, branch))
    return 200, {"decision": project(decision_row(conn, branch))}


def transition(conn, req, anchor):
    branch, op = req["branch"], req["op"]
    if op == "register":
        code, reply = checkpoint.transition(conn, req, anchor)
        if code == 200:
            conn.execute("INSERT INTO anchor_modes VALUES (?,0)", (branch,))
        return code, reply
    if anchor is None:
        return 404, {"error": "Unknown branch."}
    mode = conn.execute("SELECT decision_required FROM anchor_modes WHERE branch=?", (branch,)).fetchone()
    if mode is None:
        return refuse("Missing branch reservation mode.")
    required = bool(mode[0])
    if op == "begin_accept":
        return begin_accept(conn, req, anchor)
    if op in SCOPED:
        return decision_request(conn, req, anchor, required)
    if op == "finish":
        original = decision_row(conn, branch)
        active = original is not None and original["claim_sha256"] == anchor["claim_hash"]
        if required or active:
            if not (required and active):
                return refuse("Original decision is unavailable.")
            if original["status"] == "undecided":
                return refuse("Original acceptance has no final decision.")
            keys = ("target", "target_visibility") if original["status"] == "committed" else ("base", "base_visibility")
            if (req["new_digest"], req["new_visibility"]) != (original[keys[0]], original[keys[1]]):
                return refuse("Finish contradicts the original decision.")
            code, reply = checkpoint.transition(conn, req, anchor)
            if code == 200:
                conn.execute("UPDATE anchor_modes SET decision_required=0 WHERE branch=?", (branch,))
            return code, reply
    return checkpoint.transition(conn, req, anchor)


def apply_request(path, instance, req):
    # Registration, original claim, decision, checkpoint and audit share one transaction.
    with closing(checkpoint.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        select = "SELECT * FROM anchors WHERE branch=?"
        args = (req["branch"],)
        before = conn.execute(select, args).fetchone()
        code, reply = transition(conn, req, before)
        after = conn.execute(select, args).fetchone()
        anchor = checkpoint.state(after) if after else {}
        event = conn.execute("INSERT INTO events(utc,instance,branch,op,status,generation,pending,digest,visibility) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (checkpoint.utc(), instance, req["branch"], req["op"],
                             code, anchor.get("generation"), anchor.get("pending"), anchor.get("digest"),
                             anchor.get("visibility")))
        decision = decision_row(conn, req["branch"])
        if decision is not None and (req["op"] in SCOPED | {"begin_accept"} or
                                     (before is not None and before["claim_hash"] == decision["claim_sha256"])):
            conn.execute("INSERT INTO decision_events VALUES(?,?,?,?,?,?)", (event.lastrowid, req["branch"],
                         decision["operation"], decision["claim_sha256"], decision["status"],decision["receipt_sha"]))
        if code == 200:
            reply.update(anchor)
        return code, reply


class Handler(checkpoint.Handler):
    def do_POST(self):
        if self.path != "/v1/checkpoint":
            return self.reply(404, {"error": "Unknown endpoint."})
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.authorization):
            return self.reply(403, {"error": "Unauthorized."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Invalid request size")
            self.connection.settimeout(8)
            req = json.loads(self.rfile.read(size))
            if not validate(req):
                raise ValueError("Invalid request fields")
        except (ValueError, TimeoutError):
            return self.reply(400, {"error": "Invalid checkpoint request."})
        try:
            code, reply = apply_request(self.server.db, self.server.instance, req)
        except sqlite3.Error:
            return self.reply(503, {"error": "Checkpoint storage unavailable."})
        self.reply(code, reply)


def decision_snapshot(db, branch):
    with closing(checkpoint.connect(db, readonly=True)) as conn:
        return project(decision_row(conn, branch), public=True)


def export(db, target):
    with closing(checkpoint.connect(db, readonly=True)) as conn:
        conn.execute("BEGIN")
        package = {"exported_utc": checkpoint.utc(), "host": socket.gethostname(), "os": platform.platform(),
                   "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "db_path": str(db.resolve()),
                   "installation": dict(conn.execute("SELECT witness_id,created FROM installation").fetchone()),
                   "anchors": {r["branch"]:checkpoint.state(r) for r in conn.execute("SELECT * FROM anchors ORDER BY branch")},
                   "decisions": {r["branch"]:project(r, public=True) for r in conn.execute("SELECT * FROM decisions ORDER BY branch")},
                   "host_program_sha256": sha(Path(__file__).read_bytes())}
        for table, order in (("events","seq"), ("decision_events","seq"), ("starts","rowid")):
            package[table] = [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
    with target.open("x", encoding="utf-8") as handle:
        json.dump(package, handle, indent=2)
        handle.write("\n")


def start_daemon(db, ready, token, port=0):
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    ready.unlink(missing_ok=True)
    process = subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"--db",str(db),
                                "--ready",str(ready),"--port",str(port)], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Decision witness startup failed: " + process.stderr.read()[-800:])
            if ready.exists():
                metadata = json.loads(ready.read_bytes())
                if metadata["pid"] != process.pid:
                    raise RuntimeError("Unexpected witness process")
                return process, metadata
            time.sleep(0.05)
        raise TimeoutError("Decision witness did not publish its port")
    except BaseException:
        process.terminate()
        process.wait(timeout=8)
        process.stderr.close()
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--ready", type=Path)
    actions.add_argument("--export", type=Path)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.export:
        export(args.db, args.export)
    else:
        token = os.environ.get("H14_WITNESS_TOKEN","")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{24,}", token):
            parser.error("Set a random per-run checkpoint credential")
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.authorization = ("Bearer "+token).encode()
            server.db, server.instance = args.db, secrets.token_hex(8)
            port = server.server_address[1]
            identity = initialize(args.db, server.instance, port)
            result = {"host": socket.gethostname(), "os": platform.system(), "pid": os.getpid(), "port": port,
                      "db_path": str(args.db.resolve()), "instance": server.instance, "witness_id": identity,
                      "utc": checkpoint.utc()}
            temp = args.ready.with_suffix(".partial")
            temp.write_text(json.dumps(result), encoding="utf-8")
            os.replace(temp, args.ready)
            server.serve_forever()
