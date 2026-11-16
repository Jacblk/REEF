"""Capture database and rollback-journal bytes at SQLite's native deletion of the I1 journal."""

import argparse
import hashlib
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

import journal_vfs

HERE = Path(__file__).resolve().parent
H23 = HERE.parent / "D10_H23_Evidence"
spec = importlib.util.spec_from_file_location("h23_witness_hook", H23 / "witness_boundary.py")
h23 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h23)
witness, publish, require = h23.witness, h23.publish, h23.require
POINTS = {"undecided": "before-journal-delete", "decided": "after-journal-delete-before-reply"}


def capture_file(source, destination):
    # Native SQLite has closed its journal for xDelete. Both reads bypass SQLite recovery.
    data = source.read_bytes()
    with destination.open("xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    return {"path": destination.relative_to(destination.parent.parent).as_posix(),
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class Handler(h23.h22.Handler):
    def do_POST(self):
        try:
            return super().do_POST()
        finally:
            self.server.interceptor.disarm()

    def reply(self, status, body):
        require(not getattr(self, "commit_armed", False), "Armed transaction did not park at journal deletion")
        return super().reply(status, body)

    def park(self, cut, req, local, line):
        """Arm xDelete at H20's successful return expression, inside its SQLite transaction."""
        db, instance = self.server.db, self.server.instance
        conn = local["conn"]
        require(self.wfile.written == 0 and not getattr(self, "commit_armed", False)
                and local["code"] == 200 and local["reply"]["decision"]["receipt"] == req["receipt"]
                and conn.in_transaction and local["instance"] == instance and local["path"] == db,
                "Missing original accepted request inside the transaction")
        staged = h23.sql_view(conn, req)
        h23.require_committed(staged, instance)
        require(staged["commit_events"][0]["seq"] == local["event"].lastrowid,
                "Staged audit does not identify the original request")
        staged.update(in_transaction=conn.in_transaction, journal_mode=conn.execute("PRAGMA journal_mode").fetchone()[0],
                      synchronous=conn.execute("PRAGMA synchronous").fetchone()[0])
        require(staged["journal_mode"] == "delete" and staged["synchronous"] == 2, "Expected DELETE and FULL")
        with closing(witness.checkpoint.connect(db, readonly=True)) as reader:
            reader.execute("BEGIN")
            base = h23.sql_view(reader, req)
        require(base["decision"]["status"] == "undecided" and base["decision"]["stored_receipt_sha256"] is None
                and base["decision"]["receipt"] is None and not base["commit_events"] and not base["decision_audit"]
                and base["anchor"] == staged["anchor"], "Expected durable original reservation before commit")
        thread_id = threading.get_ident()

        def at_delete(vfs):
            # The original H20 apply_request remains on the stack while its SQLite context exits.
            frame = sys._getframe()
            bound_frame = False
            while frame is not None:
                if frame.f_code is witness.apply_request.__code__:
                    bound_frame = frame.f_locals["req"] is req and frame.f_locals["instance"] == instance
                    break
                frame = frame.f_back
            require(bound_frame and threading.get_ident() == thread_id and self.wfile.written == 0,
                    "VFS callback is outside the original request or a response has already been issued")
            before_delete = cut == "undecided"
            require(vfs["point"] == ("before-journal-delete" if before_delete else "after-journal-delete")
                    and vfs["native_delete_return"] == (None if before_delete else 0),
                    "Unexpected native journal-deletion result")
            marker = self.server.marker
            images = marker.parent / ("images-" + cut)
            images.mkdir()
            journal = Path(str(db) + "-journal")
            main_file = capture_file(db, images / "main.sqlite")
            require(main_file["size"] > 0, "Empty database image")
            if before_delete:
                journal_file = capture_file(journal, images / "main.sqlite-journal")
                require(journal_file["size"] > 512, "Rollback journal is too short")
            else:
                try:
                    journal.stat()
                except FileNotFoundError:
                    journal_file = None
                else:
                    raise RuntimeError("Journal remains after successful native deletion")
            decision = staged["decision"]
            record = {"utc": witness.checkpoint.utc(), "domain": req["branch"], "cut": cut, "point": POINTS[cut],
                      "pid": os.getpid(), "instance": instance, "request_op": req["op"],
                      "operation": decision["operation"], "claim_sha256": decision["claim_sha256"],
                      "receipt_sha256": decision["receipt_sha"], "source_sha256": h23.h22.SOURCE_SHA256,
                      "source_line": line, "source_line_purpose": "arm VFS in original apply_request before context exit",
                      "response_bytes_written": self.wfile.written, "db_path": str(db.resolve()),
                      "writer_transaction": staged, "separate_read_before_pager_commit": base,
                      "vfs": vfs, "original_request_on_callback_stack": bound_frame,
                      "files": {"main": main_file, "journal": journal_file}}
            publish(marker, record)
            threading.Event().wait()
            raise RuntimeError("H24 journal deletion barrier unexpectedly released")

        self.commit_armed = True
        self.server.interceptor.arm(cut, at_delete)


def start_daemon(db, ready, token, port=0, *, arm, marker):
    db, ready, arm, marker = map(Path, (db, ready, arm, marker))
    if ready.exists() or marker.exists():
        raise FileExistsError("Use fresh ready and marker paths")
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    args = [sys.executable, "-B", str(Path(__file__).resolve()), "--db", str(db), "--ready", str(ready),
            "--port", str(port), "--arm", str(arm), "--marker", str(marker)]
    process = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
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
    require(os.name == "nt" and sys.implementation.name == "cpython", "H24 requires Windows CPython")
    require(witness.sha(h23.h22.SOURCE.read_bytes()) == h23.h22.SOURCE_SHA256, "Expected the archived H20 witness")
    token = os.environ["H14_WITNESS_TOKEN"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]{24,}", token), "Expected a per-run witness credential")
    interceptor = journal_vfs.install(args.db)
    original = witness.apply_request
    arm_at = (original.__code__, h23.h22.source_line(original, "return code, reply"))
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.arm, server.marker, server.interceptor = args.arm, args.marker, interceptor
        server.boundaries = {cut: arm_at for cut in POINTS}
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
