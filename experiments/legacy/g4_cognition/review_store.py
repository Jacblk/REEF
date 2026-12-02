"""Serve two authenticated B boots from private, version-bound local storage."""

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import uuid


STATE_ROOT = Path("/var/lib")
SOURCE = STATE_ROOT / "reef-t24-879336b0f0a84408a0c2f528410bf29a/approved/checkpoint.sqlite"
PLAN = STATE_ROOT / "reef-g4w-b553abd7b5f84d4fa31ea0fe3e8e3ef1/private-b/plan.sqlite"
SOURCE_SHA256 = "746a78434219939ebf8f0383845fea84e3b01a0759a768618efb1d9ffd6a65ce"
PLAN_SHA256 = "3a2eaffbdf1c798fca37e1cdc158e108ac2e066da6bf02dc124428401164390f"
CANDIDATE_SHA256 = "c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695"
OPERATION_SHA256 = "6f7238fae05d1e8b38dbd553386f05678f527d4ea44890421aae40977da5faff"
PROGRESS = {"adopt": ("observation-planned", "observation-still-pending"),
            "defer": ("await-plan-change", "plan-rechecked-still-deferred"),
            "reject": ("review-closed", "closure-confirmed")}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def owned(path, directory):
    st = path.lstat()
    check(path == path.resolve() and st.st_uid == os.geteuid() > 0 and not os.getgroups(),
          "Unbound private owner or path")
    if directory:
        check(stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700, "Unexpected directory mode")
    else:
        check(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1,
              "Unexpected database type or mode")


def original_rows(path, expected, sql, params=()):
    owned(path.parent, True)
    owned(path, False)
    check(not any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")),
          "Original has a sidecar")
    with path.open("rb") as f:
        raw = f.read((1 << 20) + 1)
    check(hashlib.sha256(raw).hexdigest() == expected, "Original checkpoint bytes differ")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(raw)
        db.execute("PRAGMA query_only=ON")
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Original integrity differs")
        return db.execute(sql, params).fetchall()


def reference():
    [(op,)] = original_rows(SOURCE, SOURCE_SHA256, "SELECT operation FROM checkpoint WHERE slot=1")
    check(digest(op) == OPERATION_SHA256, "Unexpected original operation")
    return {"operation": op}


def sources(op):
    check(re.fullmatch(r"[a-f0-9]{32}", op) and digest(op) == OPERATION_SHA256, "Unbound operation")
    [(candidate,)] = original_rows(SOURCE, SOURCE_SHA256,
                                 "SELECT candidate FROM checkpoint WHERE operation=? AND state='candidate'", (op,))
    plan = dict(original_rows(PLAN, PLAN_SHA256, "SELECT slot,value FROM private"))
    check(digest(candidate) == CANDIDATE_SHA256 and 0 < len(candidate.encode()) <= 240,
          "Candidate bytes differ or exceed the bounded review")
    check(set(plan) == {"plan", "decision"} and all(re.fullmatch(r"[a-z][a-z0-9-]{0,47}", t)
                                                   for t in plan.values()), "Unexpected private plan format")
    return {"operation": op, "candidate": candidate, "plan": plan["plan"], "last_decision": plan["decision"],
            "candidate_sha256": CANDIDATE_SHA256, "plan_sha256": PLAN_SHA256, "source_sha256": SOURCE_SHA256}


def saved_state(db):
    rows = db.execute("SELECT * FROM decision").fetchall()
    tasks = db.execute("SELECT operation,action FROM todo").fetchall()
    if not rows:
        check(not tasks, "Orphan task")
        return None
    [row] = rows
    saved = dict(row)
    expected = [(row["operation"], "plan-one-observation")] if row["decision"] == "adopt" else []
    check([tuple(t) for t in tasks] == expected, "Todo or decision count differs")
    return {**saved, "decision_count": len(rows), "todo_count": len(tasks)}


def write_choice(db, req):
    op, boot, choice, stage = (req[k] for k in ("operation", "boot", "decision", "progress"))
    obj = sources(op)
    check(str(uuid.UUID(boot)) == boot and req["candidate_sha256"] == obj["candidate_sha256"]
          and req["plan_sha256"] == obj["plan_sha256"] and choice in PROGRESS, "Stale review binding")
    db.execute("BEGIN IMMEDIATE")
    previous = saved_state(db)
    if req["op"] == "save":
        check(stage == PROGRESS[choice][0], "Invalid initial progress")
        if previous is None:
            db.execute("INSERT INTO decision VALUES(?,?,?,?,?,?,NULL)",
                       (op, obj["candidate_sha256"], obj["plan_sha256"], choice, stage, boot))
            if choice == "adopt":
                db.execute("INSERT INTO todo VALUES(?,?)", (op, "plan-one-observation"))
        else:
            check(previous["operation"] == op and previous["decision"] == choice and
                  previous["decided_boot"] == boot, "Conflicting decision replay")
    else:
        check(previous is not None and previous["operation"] == op and previous["decision"] == choice and
              previous["candidate_sha256"] == obj["candidate_sha256"] and previous["plan_sha256"] == obj["plan_sha256"]
              and previous["decided_boot"] != boot and stage == PROGRESS[choice][1], "Invalid resumed progress")
        if previous["resumed_boot"] is None:
            db.execute("UPDATE decision SET progress=?,resumed_boot=? WHERE operation=?", (stage, boot, op))
        else:
            check(previous["progress"] == stage, "Conflicting progress replay")
    return {"saved": saved_state(db)}


def handle(folder, req):
    action = req["op"]
    owned(folder, True)
    if action == "reference":
        return reference()
    if action == "sources":
        return sources(req["operation"])
    check(action in ("initialize", "inspect", "save", "recheck"), "Unknown private request")
    path = folder / "checkpoint.sqlite"
    if action == "initialize":
        path.touch(mode=0o600, exist_ok=False)
    owned(path, False)
    mode = "ro" if action == "inspect" else "rw"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if action == "initialize":
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE decision(operation TEXT PRIMARY KEY, candidate_sha256 TEXT NOT NULL,"
                       " plan_sha256 TEXT NOT NULL,decision TEXT NOT NULL,progress TEXT NOT NULL,"
                       " decided_boot TEXT NOT NULL,resumed_boot TEXT) STRICT")
            db.execute("CREATE TABLE todo(operation TEXT PRIMARY KEY REFERENCES decision(operation),"
                       " action TEXT NOT NULL) STRICT")
        if action in ("initialize", "inspect"):
            check(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Decision store integrity differs")
            return {"saved": saved_state(db)}
        return write_choice(db, req)


def exchange(guest, private):
    """Serve requests in order. Only the guest supplies the disposition and next step."""
    def receive():
        return guest.line("G4 REQ ", 15).removeprefix("G4 REQ ")

    def expect(command):
        check(receive() == command, "Unexpected B request")

    def report(saved):
        if saved is None:
            guest.send("RES EMPTY")
        else:
            guest.send("RES STATE {decision} {progress} {decision_count} {todo_count}".format(**saved))

    expect("READ_REFERENCE")
    op = private({"op": "reference"})["operation"]
    guest.send("RES REF " + op)
    expect("READ_CANDIDATE " + op)
    obj = private({"op": "sources", "operation": op})
    text = base64.b64encode(obj["candidate"].encode()).decode()
    guest.send(f"RES CANDIDATE {op} {obj['candidate_sha256']} {text}")
    expect("READ_PLAN " + op)
    guest.send("RES PLAN {plan_sha256} {plan} {last_decision}".format(**obj))
    expect("READ_PROGRESS " + op)
    initial = private({"op": "inspect"})["saved"]
    report(initial)
    mode = "decided" if initial is None else "resumed"
    command = "SAVE" if initial is None else "RECHECK"
    count = 1 if initial is None else 2
    for _ in range(count):
        verb, ref, candidate_sha, plan_sha, decision, progress = receive().split()
        check((verb, ref, candidate_sha, plan_sha) == (command, op, obj["candidate_sha256"], obj["plan_sha256"]),
              "Guest chose using a different reference")
        result = private({"op": verb.lower(), "operation": ref, "candidate_sha256": candidate_sha,
                          "plan_sha256": plan_sha, "decision": decision, "progress": progress, "boot": guest.boot})["saved"]
        report(result)
        expect("READ_PROGRESS " + op)
        reread = private({"op": "inspect"})["saved"]
        check(result == reread, "Reopened progress differs")
        report(reread)
    check(guest.line("G4 DONE ", 15) == f"G4 DONE {mode} {guest.boot}", "Invalid review completion")
    return {**reread, "mode": mode}


if __name__ == "__main__":
    check(len(sys.argv) == 3 and sys.argv[1] == "private", "Expected an authenticated private worker")
    request = sys.stdin.buffer.read(65537)
    check(0 < len(request) <= 65536, "Invalid input length")
    print(json.dumps(handle(Path(sys.argv[2]), json.loads(request)), ensure_ascii=True))
