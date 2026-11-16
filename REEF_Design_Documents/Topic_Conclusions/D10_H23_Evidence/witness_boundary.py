"""Observe the Windows decision inside its open SQLite transaction or just before its HTTP reply."""

import argparse
import importlib.util
import json
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
H22 = HERE.parent / "D10_H22_Evidence"
spec = importlib.util.spec_from_file_location("h22_witness_hook", H22 / "witness_boundary.py")
h22 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h22)
witness, publish, require = h22.witness, h22.publish, h22.require
POINTS = {"undecided":"after-decision-update-before-transaction-commit", "decided":"after-commit-before-reply"}


def sql_view(conn, req):
    """Read the decision and each audit table directly on this connection."""
    domain = req["branch"]
    decision_row = witness.decision_row(conn, domain)
    decision = witness.project(decision_row, public=True)
    anchor_row = conn.execute("SELECT * FROM anchors WHERE branch=?", (domain,)).fetchone()
    anchor = witness.checkpoint.state(anchor_row)
    claim = witness.sha(req["claim"].encode("ascii"))
    require(decision["operation"] == "accept-I1" and decision["branch"] == domain
            and decision["claim_sha256"] == anchor_row["claim_hash"] == claim,
            "Original reservation does not bind the request")
    require(decision["generation"] == req["generation"] == anchor["generation"] == 0
            and decision["base"] == req["digest"] == anchor["digest"]
            and decision["base_visibility"] == anchor["visibility"] and anchor["pending"],
            "Original reservation no longer matches its base")
    encoded = witness.encode(req["receipt"])
    require(decision["receipt_sha"] == witness.sha(encoded), "Request receipt differs from reserved receipt")
    if decision_row["receipt"] is not None:
        require(decision_row["receipt"].encode() == encoded, "Stored signed bytes differ from the request")

    events = conn.execute("SELECT seq, utc, instance, branch, op, status FROM events "
                          "WHERE branch=? AND op='decide_commit' ORDER BY seq", (domain,))
    # Read decision_events independently. This also reveals an unpaired staged audit row.
    audit = conn.execute("SELECT d.*, e.instance FROM decision_events d LEFT JOIN events e ON e.seq=d.seq "
                         "WHERE d.branch=? AND d.status='committed' ORDER BY d.seq", (domain,))
    return {"decision":decision, "anchor":anchor, "commit_events":[dict(e) for e in events],
            "decision_audit":[dict(d) for d in audit]}


def require_committed(view, instance):
    decision = view["decision"]
    require(decision["status"] == "committed" and decision["receipt"]["commitment"] == "C1"
            and decision["stored_receipt_sha256"] == decision["receipt_sha"], "Signed commit decision missing")
    events, audit = view["commit_events"], view["decision_audit"]
    require(len(events) == len(audit) == 1, "Expected one commit in each audit table")
    event, entry = events[0], audit[0]
    require(event["instance"] == entry["instance"] == instance and event["status"] == 200
            and event["seq"] == entry["seq"] and event["branch"] == entry["branch"] == decision["branch"]
            and entry["operation"] == decision["operation"] and entry["claim_sha256"] == decision["claim_sha256"]
            and entry["receipt_sha"] == decision["receipt_sha"], "Commit audit does not match the decision")


class Handler(h22.Handler):
    # The inherited handler counts every response byte and traces only this request's H20 frame.
    def park(self, cut, req, local, line):
        db, domain, instance = self.server.db, req["branch"], self.server.instance
        require(self.wfile.written == 0 and local["code"] == 200
                and local["reply"]["decision"]["receipt"] == req["receipt"],
                "Expected successful decision preparation with zero response bytes")
        writer = None
        if cut == "undecided":
            conn = local["conn"]
            require(conn.in_transaction and local["instance"] == instance and local["path"] == db,
                    "Expected the original witness SQLite transaction to remain open")
            writer = sql_view(conn, req)
            require_committed(writer, instance)
            require(writer["commit_events"][0]["seq"] == local["event"].lastrowid,
                    "Staged request must be the current request")
            writer["in_transaction"] = conn.in_transaction
            writer["journal_mode"] = conn.execute("PRAGMA journal_mode").fetchone()[0]
            writer["synchronous"] = conn.execute("PRAGMA synchronous").fetchone()[0]
        else:
            require(local["self"] is self, "Unexpected witness handler")

        with closing(witness.checkpoint.connect(db, readonly=True)) as reader:
            reader.execute("BEGIN")
            visible = sql_view(reader, req)
        decision = visible["decision"]
        if writer is None:
            require_committed(visible, instance)
        else:
            require(local["conn"].in_transaction and decision["status"] == "undecided"
                    and decision["receipt"] is None and decision["stored_receipt_sha256"] is None
                    and not visible["commit_events"] and not visible["decision_audit"],
                    "Separate connection must see only the undecided reservation")
            durable_binding = {k:v for k,v in decision.items() if k not in ("status","receipt","stored_receipt_sha256")}
            require(all(writer["decision"][k] == v for k,v in durable_binding.items())
                    and writer["anchor"] == visible["anchor"], "Writer and reader reservation bindings differ")
        record = {"utc":witness.checkpoint.utc(), "domain":domain, "cut":cut, "point":POINTS[cut],
                  "pid":os.getpid(), "instance":instance, "request_op":req["op"], "operation":decision["operation"],
                  "claim_sha256":decision["claim_sha256"], "receipt_sha256":decision["receipt_sha"],
                  "source_sha256":h22.SOURCE_SHA256, "source_line":line, "response_bytes_written":self.wfile.written,
                  "db_path":str(db.resolve()), "writer_transaction":writer, **visible}
        publish(self.server.marker, record)
        threading.Event().wait()
        raise RuntimeError("H23 crash barrier unexpectedly released")


def start_daemon(db, ready, token, port=0, *, arm, marker):
    """Start the H20 HTTP witness with an external single-request crash barrier."""
    db, ready, arm, marker = map(Path, (db, ready, arm, marker))
    if ready.exists() or marker.exists():
        raise FileExistsError("Use fresh ready and marker paths for each witness instance")
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    args = [sys.executable, "-B", str(Path(__file__).resolve()), "--db", str(db), "--ready", str(ready),
            "--port", str(port), "--arm", str(arm), "--marker", str(marker)]
    process = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Witness startup failed: " + process.stderr.read()[-1200:])
            if ready.exists():
                metadata = json.loads(ready.read_bytes())
                require(metadata["pid"] == process.pid and metadata["db_path"] == str(db.resolve()),
                        "Witness ready record does not match its process and database")
                return process, metadata
            time.sleep(0.025)
        raise TimeoutError("Witness did not publish its ready record")
    except BaseException:
        process.kill()
        process.wait(timeout=8)
        process.stderr.close()
        raise


def serve(args):
    require(sys.implementation.name == "cpython" and witness.sha(h22.SOURCE.read_bytes()) == h22.SOURCE_SHA256,
            "H23 requires CPython and the archived H20 witness")
    token = os.environ["H14_WITNESS_TOKEN"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]{24,}", token), "Expected a per-run witness credential")
    applying, responding = witness.apply_request, witness.Handler.do_POST
    boundaries = {"undecided":(applying.__code__, h22.source_line(applying, "return code, reply")),
                  "decided":(responding.__code__, h22.source_line(responding, "self.reply(code, reply)"))}
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.arm, server.marker, server.boundaries = args.arm, args.marker, boundaries
        server.authorization = ("Bearer "+token).encode()
        server.db, server.instance = args.db, secrets.token_hex(8)
        port = server.server_address[1]
        identity = witness.initialize(args.db, server.instance, port)
        publish(args.ready, {"host":socket.gethostname(), "os":platform.system(), "pid":os.getpid(), "port":port,
                             "db_path":str(args.db.resolve()), "instance":server.instance, "witness_id":identity,
                             "utc":witness.checkpoint.utc()})
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("db", "ready", "arm", "marker"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    serve(parser.parse_args())
