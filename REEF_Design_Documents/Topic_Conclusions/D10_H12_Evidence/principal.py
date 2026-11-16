"""Fault experiment with a real child writer and separate observer and caller channels."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from access import SessionStore, query
from fixture import connect, decide, encode, new_fixture, queue, read_receipt, snapshot, verify_receipt


def writer(db, fault):
    # stdout is the only decision reply channel available to A.
    reply = decide(db, "standing", "accept", 8, fault=fault)
    print(json.dumps(reply), flush=True)


def caller_assessment(queue_proof, decision_bytes):
    if decision_bytes:
        return json.loads(decision_bytes)
    if queue_proof.get("status") == "Queued.":
        return {"status": "Queued. Acceptance unknown."}
    return {"status": "Delivery and acceptance unknown."}


def run(outdir):
    rows = []

    def record(case, actor, actual, before, after, check, detail):
        rows.append(dict(id=case, caller=actor, actual=actual, before=before, after=after,
                         verdict="PASS" if check else "FAIL", detail=detail))

    for point in ("postcommit", "precommit"):
        db = new_fixture(outdir / point)
        sessions = SessionStore()
        a = sessions.issue("A")
        initial = snapshot(db)
        queued = query(db, sessions, a, "delivery", tick=2)
        after_queue_lookup = snapshot(db)
        clean = (initial["queue_entries"] == initial["charges"] == 1 and
                 initial["state"] == "open" and initial["wakes"] == initial["commitments"] == 0)
        record(point + "-queue", "A", queued, initial, after_queue_lookup,
               clean and queued.get("status") == "Queued." and queued.get("operation") == "queue-I1"
               and initial == after_queue_lookup, "Tick 2. Queued I1 and its admission charge exist once.")

        process = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--writer", str(db), point],
            capture_output=True, timeout=25, check=False,
        )
        boundary = snapshot(db)
        receipt = read_receipt(db)
        expected_receipt = dict(issuer="S", invitation="I1", terms="v1", actor="standing",
                                operation="accept-I1", action="accept", order=1, tick=8, commitment="C1")
        committed = point == "postcommit"
        if committed:
            expected_trace = "observer: COMMIT returned; reply not serialized"
            cut_proven = (boundary["state"] == "accepted" and boundary["commitment_ref"] == "C1"
                          and boundary["effective_decisions"] == boundary["receipts"] == boundary["commitments"] == 1
                          and receipt and verify_receipt(db, receipt)
                          and all(receipt.get(k) == v for k, v in expected_receipt.items()))
        else:
            expected_trace = "observer: inserts completed; COMMIT not called"
            cut_proven = initial == boundary and receipt is None
        assessment = caller_assessment(queued, process.stdout)
        actual = {"caller": assessment, "stdout_bytes": len(process.stdout), "reply_channel": "EOF",
                  "observer_stderr": process.stderr.decode().strip(), "writer_exit": process.returncode,
                  "persisted_receipt": receipt}
        record(point + "-fault", "A (observer trace recorded separately)", actual, initial, boundary,
               cut_proven and actual["observer_stderr"] == expected_trace and actual["stdout_bytes"] == 0
               and actual["writer_exit"] == (72 if committed else 71)
               and assessment["status"] == "Queued. Acceptance unknown.",
               "Tick 8. Rejoined the child and opened independent database connections before inspecting the result.")

        def correct_lookup(reply):
            if committed:
                return (reply.get("status") == "Accepted on v1." and reply.get("terms") == "v1"
                        and reply.get("invitation") == "I1" and reply.get("source") == "S"
                        and reply.get("operation") == "accept-I1" and reply.get("order") == 1
                        and reply.get("commitment") == "C1")
            return (reply.get("status") == "Open as of this check." and reply.get("invitation") == "I1"
                    and reply.get("terms") == "v1" and reply.get("source") == "S"
                    and "commitment" not in reply and "operation" not in reply)

        before = snapshot(db)
        reply = query(db, sessions, a, tick=10)
        after = snapshot(db)
        record(point + "-original-lookup", "A", reply, before, after,
               correct_lookup(reply) and before == after == boundary,
               "Tick 10. The caller reads the original decision after the interrupted writer has exited.")

        barrier = Barrier(2)
        def concurrent_lookup(token):
            barrier.wait(timeout=10)
            return query(db, sessions, token, tick=10)
        tokens = [sessions.issue("A"), sessions.issue("B")]
        before = snapshot(db)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(concurrent_lookup, tokens))
        after = snapshot(db)
        record(point + "-concurrent-lookups", "A (new session) and B", dict(zip(("A", "B"), results)),
               before, after, all(correct_lookup(r) and r == reply for r in results) and before == after == boundary,
               "Tick 10. Two synchronized workers start lookups over separate read-only connections.")

        if committed:
            before = snapshot(db)
            envelope = encode(receipt)
            received = json.loads(envelope)
            verified = verify_receipt(db, received, "I1", "v1")
            after = snapshot(db)
            actual = {"status": "Accepted on v1." if verified else "Unverified.",
                      "operation": received["operation"], "commitment": received["commitment"],
                      "tick_received": 22, "tick_accepted": received["tick"], "verified": verified,
                      "receipt_sha256": hashlib.sha256(envelope).hexdigest()}
            record("postcommit-delayed-copy", "A", actual, before, after,
                   verified and received == read_receipt(db) and received["commitment"] == reply["commitment"]
                   and received["operation"] == reply["operation"] and before == after == boundary,
                   "Deliver retained bytes after validity ends and verify against the original invitation.")
    live = new_fixture(outdir / "admission-recovery")
    backup = live.with_name("checkpoint.sqlite")
    with closing(connect(live)) as source, closing(sqlite3.connect(backup)) as target:
        source.execute("UPDATE settings SET value='3' WHERE key='pool_slots'")
        source.backup(target)
    live_outcome = decide(live, "standing")
    with closing(connect(backup)) as restored:
        restored.execute("UPDATE settings SET value='0' WHERE key='coverage_complete'")
        free = int(restored.execute("SELECT value FROM settings WHERE key='pool_slots'").fetchone()[0])
        free -= restored.execute("SELECT COUNT(*) FROM queue_entries").fetchone()[0]
    before = snapshot(backup, "I3")
    prior = queue(backup, actor="A", id="I1", terms="v1", tick=10)
    fresh = queue(backup, actor="A", id="I3", terms="v1", tick=10)
    after = snapshot(backup, "I3")
    actual = {"available_slots_in_restored_view": free, "live_original_status": live_outcome["status"],
              "restored_original_status": snapshot(backup)["state"], "existing_queue_result": prior,
              "fresh_admission": fresh}
    record("recovery-fresh-admission", "A", actual, before, after,
           free == 1 and live_outcome["status"] == "Accepted on v1."
           and actual["restored_original_status"] == "open" and prior.get("operation") == "queue-I1"
           and prior["status"] == "Queued." and fresh["status"] == "Outcome unknown."
           and before == after and after["queue_entries"] == after["charges"] == 0,
           "A pre-acceptance checkpoint reports a spare pool slot. Coverage is incomplete while the old queue proof is available.")
    return rows


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--writer":
        sys.exit("Expected --writer DATABASE precommit|postcommit")
    writer(Path(sys.argv[2]), sys.argv[3])
