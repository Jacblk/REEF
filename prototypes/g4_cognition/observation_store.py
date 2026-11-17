"""Import B's sealed H32 task and save one private observation by its original operation."""

import base64
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import time


spec = importlib.util.spec_from_file_location("prior_review", Path(__file__).with_name("review_store.py"))
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
check = prior.check
SOURCE = prior.STATE_ROOT / "reef-t24-revision-1f836f4ccefc4cc596ba950ca4c49321/private-b/checkpoint.sqlite"
SOURCE_SHA256 = "e06a23dbf0dc3a6a4fc9151b63d391522b3103b57949386d3ea34ab528bedb31"
REVISION_SHA256 = "51d4497ae1753936a04f1e9496e585a6ed5475f2067241b91f7f65b6718335ef"
SAMPLE_SHA256 = "2df9b76bc1227245bd2f9b1d0b744c005a9d4ddfc0b08a814df2da9f0d47d473"
TASK_FIELDS = ("operation", "revision_sha256", "plan", "action", "source_sha256")
RESULT_FIELDS = ("operation", "revision_sha256", "sample_sha256", "leaf_a", "leaf_b", "unit")


def source_task():
    # Read and hash the original bytes as B. All SQL on the source runs in a deserialized in-memory copy.
    rows = prior.original_rows(SOURCE, SOURCE_SHA256, """
        SELECT v.operation,v.revision_sha256,v.plan,t.action,v.candidate_sha256,r.disposition,r.progress
        FROM todo AS t JOIN review AS r USING(operation)
        JOIN revision AS v ON v.operation=r.operation AND v.revision_sha256=r.revision_sha256
        WHERE v.candidate_sha256=r.candidate_sha256
    """)
    check(len(rows) == 1, "Expected exactly one adopted H32 task")
    op, revision, plan, action, candidate, disposition, progress = rows[0]
    check(prior.digest(op) == prior.OPERATION_SHA256 and revision == REVISION_SHA256 and
          candidate == prior.CANDIDATE_SHA256 and disposition == "adopt" and
          progress == "one-private-observation-planned" and action == "plan-one-private-observation",
          "Unbound H32 task or plan")
    return dict(operation=op, revision_sha256=revision, plan=plan, action=action, source_sha256=SOURCE_SHA256)


def state(db, operation=None):
    rows = db.execute("SELECT * FROM task").fetchall()
    check(len(rows) == 1, "Expected one private task")
    row = rows[0]
    check(operation is None or operation == row["operation"], "Unknown original operation")
    task = {k: row[k] for k in (*TASK_FIELDS, "status")}
    result = {k: row[k] for k in RESULT_FIELDS} if row["status"] == "complete" else None
    return {"task": task, "result": result, "result_count": int(result is not None)}


def initialize(db, source):
    db.execute("BEGIN IMMEDIATE")
    db.execute("""
        CREATE TABLE task(
            operation TEXT PRIMARY KEY, revision_sha256 TEXT NOT NULL, plan TEXT NOT NULL,
            action TEXT NOT NULL, source_sha256 TEXT NOT NULL, status TEXT NOT NULL,
            sample_sha256 TEXT, leaf_a INTEGER, leaf_b INTEGER, unit TEXT,
            CHECK (
                (status='pending' AND sample_sha256 IS NULL AND leaf_a IS NULL AND leaf_b IS NULL AND unit IS NULL)
                OR (status='complete' AND sample_sha256 IS NOT NULL AND leaf_a IS NOT NULL AND leaf_b IS NOT NULL
                    AND unit IS NOT NULL AND length(sample_sha256)=64 AND leaf_a>0 AND leaf_b>0 AND unit='mm')
            )
        ) STRICT
    """)
    db.execute("INSERT INTO task(operation,revision_sha256,plan,action,source_sha256,status) "
               "VALUES(:operation,:revision_sha256,:plan,:action,:source_sha256,'pending')", source)
    return state(db)


def save(db, req):
    db.execute("BEGIN IMMEDIATE")
    current = state(db, req["operation"])
    check(req["revision_sha256"] == current["task"]["revision_sha256"], "Stale plan version")
    result = {k: req[k] for k in RESULT_FIELDS}
    check(result["sample_sha256"] == SAMPLE_SHA256 and result["unit"] == "mm" and
          all(type(result[k]) is int and 0 < result[k] <= 65535 for k in ("leaf_a", "leaf_b")),
          "Invalid sample binding or measurement")
    if current["result"] is None:
        db.execute("UPDATE task SET status='complete',sample_sha256=:sample_sha256,leaf_a=:leaf_a,"
                   "leaf_b=:leaf_b,unit=:unit WHERE operation=:operation AND status='pending'", result)
    else:
        check(current["result"] == result, "Conflicting result for original operation")
    return state(db, req["operation"])


def handle(folder, req):
    action = req["op"]
    prior.owned(folder, True)
    if action == "reference":
        return {"operation": source_task()["operation"]}
    check(action in ("initialize", "inspect", "read", "query", "defer", "save"), "Unknown observation request")
    if action not in ("initialize", "inspect"):
        check(isinstance(req["operation"], str) and prior.digest(req["operation"]) == prior.OPERATION_SHA256,
              "Unknown original operation")
    path = folder / "checkpoint.sqlite"
    if action == "initialize":
        source = source_task()
        path.touch(mode=0o600, exist_ok=False)
    prior.owned(path, False)
    mode = "rw" if action in ("initialize", "save") else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        if action == "initialize":
            return initialize(db, source)
        if action == "save":
            return save(db, req)
        check(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Private observation store integrity differs")
        current = state(db, None if action == "inspect" else req["operation"])
        if action == "read":
            source = source_task()
            check(all(current["task"][k] == source[k] for k in TASK_FIELDS), "Imported task differs from H32")
        if action == "defer":
            check(current["task"]["revision_sha256"] == req["revision_sha256"] and current["result"] is None,
                  "Cannot defer a different or completed task")
        return current


def exchange(guest, private, sample, trace=None):
    """Serve one authenticated guest. Withhold the committed SAVE response and wait for the guest's lookup."""
    check(hashlib.sha256(sample).hexdigest() == SAMPLE_SHA256, "Unexpected sealed sample bytes")

    def receive():
        return guest.line("G4 REQ ", 15).removeprefix("G4 REQ ")

    def record(event, command, current):
        if trace is not None:
            trace(dict(event=event, command=command, state=current, monotonic_ns=time.monotonic_ns(),
                       realtime_ns=time.time_ns()))

    def send_result(current):
        guest.send("RES OBSERVED {operation} {revision_sha256} {sample_sha256} {leaf_a} {leaf_b} {unit} "
                   "complete".format(**current["result"]))

    check(receive() == "READ_OPERATION", "Expected original operation lookup")
    op = private({"op": "reference"})["operation"]
    guest.send("RES OPERATION " + op)
    check(receive() == "READ_TODO " + op, "Expected lookup by the original operation")
    initial = private({"op": "read", "operation": op})
    task = initial["task"]
    check(task["operation"] == op and task["status"] == "pending" and initial["result_count"] == 0,
          "Task is no longer pending")
    guest.send("RES TODO {operation} {revision_sha256} {plan} {action} {status}".format(**task))
    command = receive()
    sample_read = command == "READ_SAMPLE " + op
    if sample_read:
        guest.send(f"RES SAMPLE {SAMPLE_SHA256} {base64.b64encode(sample).decode('ascii')}")
        command = receive()

    revision = task["revision_sha256"]
    if command == f"DEFER {op} {revision}":
        current = private(dict(op="defer", operation=op, revision_sha256=revision))
        check(current == initial, "Deferral changed the pending task")
        record("deferred", command, current)
        guest.send(f"RES PENDING {op} {revision}")
        disposition = "deferred"
    else:
        check(sample_read, "Guest did not request the sealed sample")
        verb, ref, version, sample_hash, a, b, unit = command.split()
        check((verb, ref, version, sample_hash, unit) == ("SAVE", op, revision, SAMPLE_SHA256, "mm"),
              "Unexpected observation target")
        req = dict(op="save", operation=op, revision_sha256=revision, sample_sha256=sample_hash,
                   leaf_a=int(a), leaf_b=int(b), unit=unit)
        current = private(req)
        check(current["task"]["status"] == "complete" and current["result_count"] == 1 and
              current["result"] == {k: req[k] for k in RESULT_FIELDS}, "First commit differs")
        # Never send the first success frame. A fresh read-only worker must recover it before replay.
        record("committed-reply-withheld", command, current)
        lookup = receive()
        check(lookup == "LOOKUP " + op, "Expected original-operation query after lost receipt")
        reopened = private(dict(op="query", operation=op))
        check(reopened == current, "Query failed to recover the committed result")
        record("lookup", lookup, reopened)
        send_result(reopened)
        retry = receive()
        check(retry == command, "The retry differs from the original SAVE")
        replay = private(req)
        check(replay == reopened, "Replay changed the result")
        record("identical-retry", retry, replay)
        send_result(replay)
        disposition = "completed"

    check(guest.line("G4 DONE ", 15) == f"G4 DONE {disposition} {guest.boot}", "Unexpected guest completion")
    final = private({"op": "inspect"})
    check(final == current, "Final private readback differs")
    record("final-read", "inspect", final)
    return final


if __name__ == "__main__":
    check(len(sys.argv) == 3 and sys.argv[1] == "private", "Expected authenticated private worker mode")
    payload = sys.stdin.buffer.read(4097)
    check(0 < len(payload) <= 4096, "Invalid private request length")
    print(json.dumps(handle(Path(sys.argv[2]), json.loads(payload)), ensure_ascii=True))
