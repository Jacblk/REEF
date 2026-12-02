"""Read the original note and keep B's decision in a separate private database."""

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


ORIGINAL_DIGEST = "99301f353d7b1c3c8b59233217b609d19a873662dc753c4d3313c6bedb2e2969"
NOTE_DIGEST = "bee006345d971551a0cd92e99690e3f6c5d9e737b3b6492e77e3f069c404a240"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def handle(folder, request):
    owner = os.geteuid()
    st = folder.lstat()
    check(owner > 0 and not os.getgroups() and st.st_uid == owner and
          stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700, "Unbound private directory")
    path = folder / "checkpoint.sqlite"
    action = request["op"]
    check(action in ("source", "initialize", "inspect", "save"), "Unknown private action")
    if action == "initialize":
        check(digest(request["note"]) == NOTE_DIGEST, "Unexpected source note")
        path.touch(mode=0o600, exist_ok=False)
    st = path.lstat()
    check(st.st_uid == owner and stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
          and st.st_nlink == 1, "Unbound private database")
    readonly = action in ("source", "inspect")
    if readonly:
        check(not any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-journal", "-shm")),
              "Single-file immutable read requires a clean checkpoint")
    uri = path.as_uri() + ("?mode=ro&immutable=1" if readonly else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        if readonly:
            check(db.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok", "Private database integrity")
        else:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
        if action == "initialize":
            db.execute("CREATE TABLE note(slot INTEGER PRIMARY KEY CHECK(slot=1), value TEXT NOT NULL) STRICT")
            db.execute("INSERT INTO note VALUES(1,?)", (request["note"],))
            db.execute("CREATE TABLE checkpoint(slot INTEGER PRIMARY KEY CHECK(slot=1), operation TEXT NOT NULL,"
                       " guest_boot TEXT NOT NULL, state TEXT NOT NULL, candidate TEXT) STRICT")
        note, = db.execute("SELECT value FROM note WHERE slot=1").fetchone()
        check(digest(note) == NOTE_DIGEST, "Private note version differs")
        if action == "source":
            check(hashlib.sha256(path.read_bytes()).hexdigest() == ORIGINAL_DIGEST, "Original checkpoint differs")
            return {"note": note, "original_sha256": ORIGINAL_DIGEST}
        if action == "save":
            op, boot, state, text = (request[k] for k in ("operation", "guest_boot", "state", "candidate"))
            check(re.fullmatch(r"[a-f0-9]{32}", op) and str(uuid.UUID(boot)) == boot, "Invalid operation or boot")
            check((state == "candidate" and isinstance(text, str) and 0 < len(text.encode()) <= 8192)
                  or (state == "unknown" and text is None), "Invalid candidate state")
            db.execute("INSERT INTO checkpoint VALUES(1,?,?,?,?)", (op, boot, state, text))
        row = db.execute("SELECT operation,guest_boot,state,candidate FROM checkpoint WHERE slot=1").fetchone()
        return {"note": note, "saved": dict(row) if row else None}


def ask(guest, private, submit):
    def frame(command):
        check(guest.line("G4 ", 15) == "G4 REQ " + command, "Unexpected B operation")

    frame("READ_NOTE")
    row = private({"op": "inspect"})
    check(row["saved"] is None and digest(row["note"]) == NOTE_DIGEST, "Wrong initial B state")
    guest.send("RES NOTE " + row["note"])
    frame("READ_PROGRESS")
    guest.send("RES EMPTY")
    match = re.fullmatch(r"G4 REQ ASK ([0-9a-f]{32})", guest.line("G4 ", 15))
    check(match, "Missing B operation ID")
    op = match[1]
    result = submit(op, row["note"])
    state = result["state"]
    check(result["operation_id"] == op and state in ("candidate", "unknown"), "Mismatched provider operation")
    candidate = result.get("candidate")
    if state == "unknown":
        check(candidate is None, "Uncertain operation carries a candidate")
        answer_hash = "none"
        guest.send("RES UNKNOWN " + op)
    else:
        check(isinstance(candidate, str) and 0 < len(candidate.encode()) <= 8192, "Invalid response size")
        answer_hash = digest(candidate)
        body = base64.b64encode(candidate.encode()).decode("ascii")
        parts = [body[i:i + 240] for i in range(0, len(body), 240)]
        guest.send(f"RES CANDIDATE {op} {answer_hash} {len(parts)}")
        for i, part in enumerate(parts):
            frame(f"READ_PART {op} {i}")
            guest.send(f"RES PART {i} {part}")
    frame(f"SAVE {op} {state} {answer_hash}")
    saved = {"operation": op, "guest_boot": guest.boot, "state": state, "candidate": candidate}
    check(private({"op": "save", **saved})["saved"] == saved, "Private checkpoint differs")
    guest.send(f"RES SAVED {op} {state} {answer_hash}")
    frame("READ_PROGRESS")
    check(private({"op": "inspect"})["saved"] == saved, "Private readback changed")
    guest.send(f"RES PROGRESS {op} {state} {answer_hash}")
    check(guest.line("G4 ", 15) == f"G4 DONE {state} {guest.boot}", "Unverified guest decision")
    return saved, result


if __name__ == "__main__":
    check(len(sys.argv) == 3 and sys.argv[1] == "private", "Expected a private worker")
    raw = sys.stdin.buffer.read(65537)
    check(0 < len(raw) <= 65536, "Unexpected input length")
    print(json.dumps(handle(Path(sys.argv[2]), json.loads(raw)), ensure_ascii=True))
