"""Per-submission and overall delivery results when another admission is in flight."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from access import SessionStore
from fixture import DENIED, connect, granted, new_fixture, queue, snapshot


def submit(db, operation, ready=None, release=None):
    # Recording a pending operation before admission preserves uncertainty if the worker stops.
    with closing(connect(db)) as conn:
        conn.execute("INSERT INTO submissions VALUES (?, 'I3', 'v1', 'Pending.')", (operation,))
    if ready is not None:
        ready.set()
        if not release.wait(10):
            raise TimeoutError("Admission gate was not released")
    reply = queue(db, "A", id="I3", terms="v1")
    with closing(connect(db)) as conn:
        conn.execute("UPDATE submissions SET status=? WHERE operation=?", (reply["status"], operation))
    return reply


def delivery_result(db, sessions, token, invitation, terms, operation, tick):
    actor = sessions.principal(token)
    with closing(connect(db, readonly=True)) as conn:
        conn.execute("BEGIN")
        if not granted(conn, actor, invitation, "delivery_result", tick):
            return dict(DENIED)
        attempts = dict(conn.execute(
            "SELECT operation,status FROM submissions WHERE invitation=? AND terms=?", (invitation, terms)))
        if operation not in attempts:
            return dict(DENIED)
        admitted = conn.execute("SELECT operation FROM queue_entries WHERE id=? AND terms=?",
                                (invitation, terms)).fetchone()
        if admitted:
            overall = "Queued."
        elif "Pending." in attempts.values():
            overall = "Delivery unknown."
        else:
            overall = "No queue entry is recorded for these submissions."
        result = {"invitation": invitation, "terms": terms, "submission": operation,
                  "attempt": attempts[operation], "delivery": overall}
        if admitted:
            result["queue_operation"] = admitted[0]
        return result


def run(outdir):
    db = new_fixture(outdir / "admission")
    with closing(connect(db)) as conn:
        conn.execute("CREATE TABLE submissions(operation TEXT PRIMARY KEY, invitation TEXT, terms TEXT, status TEXT)")
        conn.execute("INSERT INTO grants VALUES ('A','I3','delivery_result',40,1)")
        slots = conn.execute("SELECT count(*) FROM queue_entries").fetchone()[0]
        conn.execute("UPDATE settings SET value=? WHERE key='pool_slots'", (str(slots),))
    sessions = SessionStore()
    a, outsider = sessions.issue("A"), sessions.issue("unrelated")
    rows = []

    def check(case, actor, token, invitation, expected, *, pending=None, writer_result=None):
        before = snapshot(db, "I3")
        reply = delivery_result(db, sessions, token, invitation, "v1", "submission-1", 10)
        after = snapshot(db, "I3")
        ok = reply == expected and before == after
        actual = {"caller_reply": reply}
        if pending is not None:
            active = pending.running() and not pending.done()
            actual["worker_running"] = active
            ok = ok and active and after["queue_entries"] == after["charges"] == 0
        if writer_result is not None:
            actual["settled_worker_reply"] = writer_result
            ok = ok and writer_result["status"] == "Queued." and after["queue_entries"] == after["charges"] == 1
        rows.append({"id": case, "caller": actor, "actual": actual, "before": before, "after": after,
                     "expected_caller_reply": expected, "verdict": "PASS" if ok else "FAIL"})

    ready, release = Event(), Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(submit, db, "submission-2", ready, release)
        try:
            if not ready.wait(5):
                raise TimeoutError("Second submission did not reach its registered admission barrier")
            refused = submit(db, "submission-1")
            if refused["status"] != "This attempt was not queued.":
                raise RuntimeError(f"First attempt was not refused: {refused!r}")
            bound = {"invitation": "I3", "terms": "v1", "submission": "submission-1",
                     "attempt": "This attempt was not queued."}
            check("V07-query-pending", "A", a, "I3", {**bound, "delivery": "Delivery unknown."}, pending=worker)
            for invitation in ("I3", "I8"):
                check("V07-query-outsider-" + invitation, "unrelated", outsider, invitation, DENIED, pending=worker)
            with closing(connect(db)) as conn:
                conn.execute("UPDATE settings SET value=? WHERE key='pool_slots'", (str(slots + 1),))
        finally:
            release.set()
        settled = worker.result(timeout=5)
    check("V07-query-settled", "A", a, "I3", {**bound, "delivery": "Queued.", "queue_operation": "queue-I3"},
          writer_result=settled)
    return rows
