"""Pause one original H20 decision request for forced Windows witness termination."""

import argparse
import inspect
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
H20 = HERE.parent / "D10_H20_Evidence"
sys.path.insert(0, str(H20))
import decision_witness as witness

SOURCE = H20 / "decision_witness.py"
SOURCE_SHA256 = "cb62599194633690dfd90787f2e17310eb4c9521015bd1c03fc4363874ad9a39"
POINTS = {"decided": "after-commit-before-reply", "undecided": "before-decision-write"}


def require(value, message):
    if not value:
        raise RuntimeError(message)


def publish(path, record):
    partial = path.with_name(path.name + ".partial")
    with partial.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, path)


def source_line(function, statement):
    lines, start = inspect.getsourcelines(function)
    matches = [start + i for i, text in enumerate(lines) if text.strip() == statement]
    require(len(matches) == 1, "Expected a unique H20 boundary statement")
    return matches[0]


class CountResponse:
    """Count bytes across headers and body on this one HTTP connection."""

    def __init__(self, stream):
        self.stream = stream
        self.written = 0

    def write(self, data):
        count = self.stream.write(data)
        self.written += count
        return count

    def __getattr__(self, key):
        return getattr(self.stream, key)


class Handler(witness.Handler):
    def setup(self):
        super().setup()
        self.wfile = CountResponse(self.wfile)

    def do_POST(self):
        arm_path = self.server.arm
        if not arm_path.exists():
            return super().do_POST()
        arm = json.loads(arm_path.read_bytes())
        cut, domain = arm["cut"], arm["domain"]
        require(cut in POINTS and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", domain), "Invalid witness arm")
        code, line = self.server.boundaries[cut]

        def boundary(frame, event, arg):
            if event == "line" and frame.f_lineno == line:
                local = frame.f_locals
                req = local["req"]
                if req["op"] == "decide_commit" and req["branch"] == domain:
                    self.park(cut, req, local, line)
            return boundary

        def dispatch(frame, event, arg):
            return boundary if event == "call" and frame.f_code is code else None

        require(sys.gettrace() is None, "An existing trace would interfere with H22")
        sys.settrace(dispatch)
        try:
            return super().do_POST()
        finally:
            sys.settrace(None)

    def park(self, cut, req, local, line):
        domain = req["branch"]
        db = self.server.db
        with closing(witness.checkpoint.connect(db, readonly=True)) as reader:
            reader.execute("BEGIN")
            original = witness.project(witness.decision_row(reader, domain), public=True)
            anchor_row = reader.execute("SELECT * FROM anchors WHERE branch=?", (domain,)).fetchone()
            anchor = witness.checkpoint.state(anchor_row)
            events = [dict(row) for row in reader.execute(
                "SELECT seq,instance,op,status FROM events WHERE branch=? AND op='decide_commit' ORDER BY seq", (domain,))]
        claim = witness.sha(req["claim"].encode("ascii"))
        receipt_sha = witness.sha(witness.encode(req["receipt"]))
        require(original["operation"] == "accept-I1" and original["branch"] == domain
                and original["claim_sha256"] == anchor_row["claim_hash"] == claim
                and original["receipt_sha"] == receipt_sha, "Commit request does not bind the original claim and receipt")
        require(anchor["pending"] and req["generation"] == original["generation"] == anchor["generation"] == 0
                and req["digest"] == original["base"] == anchor["digest"]
                and original["base_visibility"] == anchor["visibility"], "Reservation is not at its original base")
        require(self.wfile.written == 0, "This HTTP connection already sent a response")
        if cut == "decided":
            decision = local["reply"]["decision"]
            require(local["self"] is self and local["code"] == 200 and decision["status"] == "committed"
                    and decision["receipt"] == req["receipt"] and original["status"] == "committed"
                    and original["stored_receipt_sha256"] == receipt_sha and len(events) == 1
                    and events[0]["instance"] == self.server.instance and events[0]["status"] == 200,
                    "Windows decision or request audit is not committed before its reply")
        else:
            require(local["conn"].in_transaction and local["required"] and local["commit"]
                    and local["original"]["status"] == original["status"] == "undecided"
                    and original["stored_receipt_sha256"] is None and not events,
                    "Witness must be in its original transaction before the first decision write")

        record = {"utc": witness.checkpoint.utc(), "domain": domain, "cut": cut, "point": POINTS[cut],
                  "pid": os.getpid(), "instance": self.server.instance, "request_op": req["op"],
                  "operation": original["operation"], "claim_sha256": claim, "receipt_sha256": receipt_sha,
                  "source_sha256": SOURCE_SHA256, "source_line": line, "response_bytes_written": self.wfile.written,
                  "db_path": str(db.resolve()), "decision": original, "anchor": anchor, "commit_events": events}
        publish(self.server.marker, record)
        threading.Event().wait()
        raise RuntimeError("H22 witness boundary unexpectedly released")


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
    require(sys.implementation.name == "cpython" and witness.sha(SOURCE.read_bytes()) == SOURCE_SHA256,
            "H22 requires CPython and the archived H20 witness source")
    token = os.environ["H14_WITNESS_TOKEN"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]{24,}", token), "Expected a per-run checkpoint credential")
    before = witness.decision_request
    after = witness.Handler.do_POST
    update = '''conn.execute("UPDATE decisions SET status=?, receipt=? WHERE branch=? AND status='undecided'",'''
    boundaries = {"decided": (after.__code__, source_line(after, "self.reply(code, reply)")),
                  "undecided": (before.__code__, source_line(before, update))}
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.arm, server.marker, server.boundaries = args.arm, args.marker, boundaries
        server.authorization = ("Bearer " + token).encode()
        server.db, server.instance = args.db, secrets.token_hex(8)
        port = server.server_address[1]
        identity = witness.initialize(args.db, server.instance, port)
        publish(args.ready, {"host": socket.gethostname(), "os": platform.system(), "pid": os.getpid(),
                             "port": port, "db_path": str(args.db.resolve()), "instance": server.instance,
                             "witness_id": identity, "utc": witness.checkpoint.utc()})
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("db", "ready", "arm", "marker"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    serve(parser.parse_args())
