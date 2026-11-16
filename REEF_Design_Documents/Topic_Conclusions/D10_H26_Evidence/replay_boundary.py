"""Restart from H24's hot-journal image and park at an H26 recovery boundary."""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import replay_vfs

HERE = Path(__file__).resolve().parent
H22 = HERE.parent / "D10_H22_Evidence"
spec = importlib.util.spec_from_file_location("h22_witness_for_h26", H22 / "witness_boundary.py")
h22 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h22)
witness, publish, require = h22.witness, h22.publish, h22.require


def capture_file(source, destination):
    data = source.read_bytes()
    with destination.open("xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    return {"path": destination.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def start_daemon(db, token, port, *, cut, domain, expected_sha, marker):
    db, marker = Path(db), Path(marker)
    if marker.exists():
        raise FileExistsError("Use a fresh H26 replay marker")
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    args = [sys.executable, "-B", str(Path(__file__).resolve()), "--db", str(db),
            "--port", str(port), "--cut", cut, "--domain", domain,
            "--expected-sha", expected_sha, "--marker", str(marker)]
    process = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Replay witness exited before its barrier: " + process.stderr.read()[-2000:])
            if marker.exists():
                record = json.loads(marker.read_bytes())
                require(record["pid"] == process.pid and record["db_path"] == str(db.resolve())
                        and record["cut"] == cut and record["domain"] == domain
                        and record["expected_rollback_sha256"] == expected_sha,
                        "Replay marker does not match its process and original reservation")
                return process, record
            time.sleep(0.01)
        raise TimeoutError("Replay witness did not reach its recovery barrier")
    except BaseException:
        process.kill()
        process.wait(timeout=8)
        process.stderr.close()
        raise


def serve(args):
    require(os.name == "nt" and sys.implementation.name == "cpython", "H26 requires Windows CPython")
    require(witness.sha(h22.SOURCE.read_bytes()) == h22.SOURCE_SHA256, "Expected the archived H20 witness")
    token = os.environ["H14_WITNESS_TOKEN"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]{24,}", token), "Expected a per-run witness credential")
    require(re.fullmatch(r"[a-f0-9]{64}", args.expected_sha), "Expected the H24 rollback SHA-256")
    require(args.cut in ("unsynced", "synced"), "Unknown H26 recovery cut")
    with ThreadingHTTPServer(("127.0.0.1", args.port), witness.Handler) as server:
        server.authorization = ("Bearer " + token).encode()
        server.db, server.instance = args.db, secrets.token_hex(8)
        port = server.server_address[1]
        state = {"initialization_completed": False, "serving": False}

        def at_boundary(details):
            require(not state["initialization_completed"] and not state["serving"] and not args.marker.exists(),
                    "Replay barrier is outside the first startup recovery")
            require(details["main_writes"] and details["native_target_delete_count"] == 0
                    and not details["native_journal_delete_called"], "Invalid replay I/O sequence")
            journal = Path(str(args.db) + "-journal")
            require(journal.exists(), "Hot journal disappeared before the H26 barrier")
            images = args.marker.parent / ("replay-images-" + args.cut)
            images.mkdir()
            main_file = capture_file(args.db, images / "main.sqlite")
            journal_file = capture_file(journal, images / "main.sqlite-journal")
            require(main_file["sha256"] == args.expected_sha and journal_file["size"] > 512,
                    "Replayed main database does not equal the H24 journal preimage")
            record = {
                "utc": witness.checkpoint.utc(), "domain": args.domain, "pid": os.getpid(),
                "instance": server.instance, "port": port, "db_path": str(args.db.resolve()),
                "expected_rollback_sha256": args.expected_sha, "source_sha256": h22.SOURCE_SHA256,
                "response_bytes_written": 0, "startup_initialization_completed": False,
                "http_server_serving": False, "ready_published": False,
                "files": {"main": main_file, "journal": journal_file}, **details,
            }
            publish(args.marker, record)
            threading.Event().wait()
            raise RuntimeError("H26 replay barrier unexpectedly released")

        interceptor = replay_vfs.install(args.db, args.cut, at_boundary)
        witness.initialize(args.db, server.instance, port)
        state["initialization_completed"] = True
        raise RuntimeError(f"Replay initialization returned without its armed barrier: {interceptor.cut}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cut", choices=("unsynced", "synced"), required=True)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--marker", type=Path, required=True)
    serve(parser.parse_args())
