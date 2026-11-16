"""Independent transport and process-kill witnesses for the two commit boundaries."""

import json
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

import access
import fixture


def run_child(db, pause_before_commit=False):
    if pause_before_commit:
        original_connect = fixture.connect

        def wait_at_commit(sql):
            if sql.strip().upper() == "COMMIT":
                print("Observer barrier: SQLite is about to execute COMMIT", flush=True)
                sys.stdin.buffer.read(1)

        def traced_connect(*args, **kwargs):
            conn = original_connect(*args, **kwargs)
            conn.set_trace_callback(wait_at_commit)
            return conn

        fixture.connect = traced_connect
    reply = fixture.decide(db, "standing", "accept", 8)
    print(json.dumps(reply), flush=True)


def child_command(db, mode):
    return [sys.executable, "-B", str(Path(__file__).resolve()), mode, str(db)]


def relay(listener, db, drop):
    with listener.accept()[0] as link:
        # The relay holds S's fully serialized reply on a separate process pipe.
        reply = subprocess.check_output(child_command(db, "normal"), timeout=10)
        relay_received = monotonic()
        if drop:
            # Keep the connection open until A's deadline expires and A closes it.
            link.settimeout(5)
            if link.recv(1) != b"":
                raise RuntimeError("Unexpected client data on reply channel")
        else:
            link.sendall(reply)
        return (relay_received, {"writer_bytes": len(reply), "receipt_at_relay": json.loads(reply),
                                 "bytes_forwarded_to_A": 0 if drop else len(reply)})


def transport_case(outdir, drop):
    db = fixture.new_fixture(outdir / ("dropped" if drop else "forwarded"))
    sessions = access.SessionStore()
    token = sessions.issue("A")
    queue_proof = access.query(db, sessions, token, kind="delivery", tick=2)
    before = fixture.snapshot(db)
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        server = pool.submit(relay, listener, db, drop)
        with socket.create_connection(listener.getsockname(), timeout=5) as client:
            # A preset deadline makes the suppressed reply observable at A.
            client.settimeout(0.6 if drop else 5)
            start = monotonic()
            try:
                chunks = []
                while data := client.recv(4096):
                    chunks.append(data)
                received = b"".join(chunks)
                delivery = "Reply received"
            except TimeoutError:
                received = b"".join(chunks)
                delivery = "Timed out"
            ended = monotonic()
            elapsed_ms = round((ended - start) * 1000, 1)
        relay_received, relay_trace = server.result(timeout=10)
        relay_trace["receipt_available_ms_after_client_start"] = round((relay_received - start) * 1000, 1)
    boundary = fixture.snapshot(db)
    reply = access.query(db, sessions, token, tick=10)
    after = fixture.snapshot(db)
    # A's first view uses only its own queue proof and the actual transport result.
    initial_view = ("Queued. Acceptance unknown." if not received and queue_proof["status"] == "Queued."
                    else json.loads(received)["status"])
    good_wire = ((delivery == "Timed out" and not received and initial_view == "Queued. Acceptance unknown.")
                 if drop else received and json.loads(received) == relay_trace["receipt_at_relay"])
    good = (good_wire and relay_received <= ended and before["commitments"] == 0 and boundary["effective_decisions"] == 1
            and boundary["commitments"] == boundary["receipts"] == 1 and boundary == after
            and relay_trace["receipt_at_relay"]["receipt"]["commitment"] == reply["commitment"] == "C1"
            and reply["status"] == "Accepted on v1.")
    return {"id": "wire-drop" if drop else "wire-forward-control", "before": before, "after": after,
            "actual": {"transport": delivery, "elapsed_ms": elapsed_ms, "client_bytes": len(received),
                       "A_before_lookup": initial_view, "A_after_lookup": reply, "queue_proof": queue_proof,
                       "post_commit_before_lookup": boundary, **relay_trace},
            "verdict": "PASS" if good else "FAIL"}


def kill_case(outdir):
    db = fixture.new_fixture(outdir / "precommit-kill")
    before = fixture.snapshot(db)
    with subprocess.Popen(child_command(db, "barrier"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        # The child signals on an observer pipe before COMMIT executes. It then
        # blocks without sending a service reply or releasing its transaction.
        with ThreadPoolExecutor(max_workers=1) as pool:
            signal = pool.submit(child.stdout.readline)
            try:
                barrier = signal.result(timeout=10).decode().strip()
                while_blocked = fixture.snapshot(db)
            finally:
                child.kill()
        wire, errors = child.communicate(timeout=5)
        exit_code = child.returncode
    boundary = fixture.snapshot(db)
    sessions = access.SessionStore()
    reply = access.query(db, sessions, sessions.issue("A"), tick=10)
    after = fixture.snapshot(db)
    good = (barrier == "Observer barrier: SQLite is about to execute COMMIT" and exit_code == -9
            and not wire and not errors and before == while_blocked == boundary == after
            and after["queue_entries"] == after["charges"] == 1
            and after["receipts"] == after["commitments"] == 0
            and reply["status"] == "Open as of this check.")
    return {"id": "writer-kill-at-commit", "before": before, "after": after,
            "actual": {"barrier": barrier, "writer_exit": exit_code, "reply_bytes": len(wire),
                       "stderr": errors.decode(), "visible_while_writer_blocked": while_blocked,
                       "settled_before_lookup": boundary, "A_after_lookup": reply},
            "verdict": "PASS" if good else "FAIL"}


def run(outdir):
    return [transport_case(outdir, True), kill_case(outdir), transport_case(outdir, False)]


if __name__ == "__main__":
    run_child(Path(sys.argv[2]), pause_before_commit=sys.argv[1] == "barrier")
