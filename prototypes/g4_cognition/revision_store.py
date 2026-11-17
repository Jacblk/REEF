"""Persist B's private plan revision and intent before crossing into the window ledger."""

from contextlib import closing
import base64
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys
import uuid


spec = importlib.util.spec_from_file_location("prior_review", Path(__file__).with_name("review_store.py"))
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
check = prior.check
PREVIOUS = prior.STATE_ROOT / "reef-t24-review-37ba9120382e4f248488e66e5435fcf5/private-b/checkpoint.sqlite"
PREVIOUS_SHA256 = "ab8dc1c6a9ea1e1a347c5d0c2e1c1c2be91f36bf153679b2ecc0bc70007b6e7c"
PROGRESS = {"adopt": "one-private-observation-planned", "defer": "await-next-private-review",
            "reject": "candidate-review-closed"}


def sources():
    [(op, candidate, parent, choice, progress, tasks)] = prior.original_rows(
        PREVIOUS, PREVIOUS_SHA256,
        "SELECT operation,candidate_sha256,plan_sha256,decision,progress,(SELECT COUNT(*) FROM todo) FROM decision")
    check(prior.digest(op) == prior.OPERATION_SHA256 and candidate == prior.CANDIDATE_SHA256
          and parent == prior.PLAN_SHA256 and (choice, progress, tasks) == ("defer", prior.PROGRESS["defer"][1], 0),
          "Historical decision or references differ")
    plan = dict(prior.original_rows(prior.PLAN, parent, "SELECT slot,value FROM private"))
    check(set(plan) == {"plan", "decision"} and all(token(v) for v in plan.values()), "Invalid prior plan")
    return dict(operation=op, candidate_sha256=candidate, parent_sha256=parent, history_sha256=PREVIOUS_SHA256,
                prior_plan=plan["plan"], prior_rest=plan["decision"], prior_disposition=choice, prior_progress=progress)


def token(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", value)


def revision_row(req):
    source = sources()
    check(all(req[k] == source[k] for k in ("operation", "candidate_sha256", "parent_sha256", "history_sha256")),
          "Stale plan or decision binding")
    plan, reason = req["plan"], req["reason"]
    window, boot = req["window_operation"], req["guest_boot"]
    delay, width = req["delay_seconds"], req["width_seconds"]
    check(token(plan) and plan != source["prior_plan"] and token(reason), "Missing revision or reason")
    check(re.fullmatch(r"[0-9a-f]{32}", window) and window != source["operation"]
          and str(uuid.UUID(boot)) == boot, "Invalid window operation or guest boot")
    check(type(delay) is int and 2 <= delay <= 180 and type(width) is int and 4 <= width <= 180,
          "Invalid single-use window terms")
    fields = (source["parent_sha256"], source["history_sha256"], source["operation"], source["candidate_sha256"],
              source["prior_plan"], plan, reason, window, str(delay), str(width), boot)
    sha = prior.digest("\n".join(fields) + "\n")
    check(req["revision_sha256"] == sha, "Guest revision digest differs")
    return dict(revision_sha256=sha, parent_sha256=source["parent_sha256"], history_sha256=source["history_sha256"],
                operation=source["operation"], candidate_sha256=source["candidate_sha256"],
                prior_plan=source["prior_plan"], plan=plan, reason=reason, window_operation=window,
                delay_seconds=delay, width_seconds=width, guest_boot=boot)


def inspect(db):
    def one(table):
        rows = db.execute("SELECT * FROM " + table).fetchall()
        check(len(rows) <= 1, "Multiple rows in single-use fixture")
        return dict(rows[0]) if rows else None
    revision, receipt, review, task = (one(t) for t in ("revision", "receipt", "review", "todo"))
    check(bool(task) == bool(review and review["disposition"] == "adopt")
          and (not task or task["operation"] == review["operation"]), "Private task count differs")
    return {"revision": revision, "receipt": receipt, "review": review, "todo_count": int(task is not None)}


def handle(folder, req):
    action = req["op"]
    prior.owned(folder, True)
    if action == "sources":
        return sources()
    if action == "candidate":
        return prior.sources(req["operation"])["candidate"]
    check(action in ("initialize", "inspect", "prepare", "confirm", "review"), "Unknown revision request")
    path = folder / "checkpoint.sqlite"
    if action == "initialize":
        path.touch(mode=0o600, exist_ok=False)
    prior.owned(path, False)
    mode = "ro" if action == "inspect" else "rw"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if action == "initialize":
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE revision(
                    revision_sha256 TEXT PRIMARY KEY, parent_sha256 TEXT NOT NULL, history_sha256 TEXT NOT NULL,
                    operation TEXT NOT NULL UNIQUE, candidate_sha256 TEXT NOT NULL, prior_plan TEXT NOT NULL,
                    plan TEXT NOT NULL, reason TEXT NOT NULL, window_operation TEXT NOT NULL UNIQUE,
                    delay_seconds INTEGER NOT NULL, width_seconds INTEGER NOT NULL, guest_boot TEXT NOT NULL
                ) STRICT;
                CREATE TABLE receipt(
                    window_operation TEXT PRIMARY KEY REFERENCES revision(window_operation),
                    revision_sha256 TEXT NOT NULL REFERENCES revision(revision_sha256), state TEXT NOT NULL,
                    issued_ns INTEGER NOT NULL, due_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL
                ) STRICT;
                CREATE TABLE review(
                    operation TEXT PRIMARY KEY REFERENCES revision(operation),
                    revision_sha256 TEXT NOT NULL REFERENCES revision(revision_sha256),
                    candidate_sha256 TEXT NOT NULL, guest_boot TEXT NOT NULL, disposition TEXT NOT NULL,
                    progress TEXT NOT NULL
                ) STRICT;
                CREATE TABLE todo(operation TEXT PRIMARY KEY REFERENCES review(operation), action TEXT NOT NULL) STRICT;
            """)
        if action in ("initialize", "inspect"):
            check(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Revision integrity differs")
            return inspect(db)
        db.execute("BEGIN IMMEDIATE")
        current = inspect(db)
        if action == "prepare":
            row = revision_row(req)
            if current["revision"] is None:
                db.execute("INSERT INTO revision VALUES(:revision_sha256,:parent_sha256,:history_sha256,:operation,"
                           ":candidate_sha256,:prior_plan,:plan,:reason,:window_operation,:delay_seconds,"
                           ":width_seconds,:guest_boot)", row)
            else:
                check(current["revision"] == row, "Conflicting plan revision")
        elif action == "confirm":
            revision = current["revision"]
            row = {k: req[k] for k in ("window_operation", "revision_sha256", "state", "issued_ns", "due_ns",
                                       "expires_ns")}
            check(revision is not None and all(revision[k] == row[k] for k in ("window_operation", "revision_sha256"))
                  and row["state"] == "pending" and all(type(row[k]) is int for k in ("issued_ns", "due_ns", "expires_ns"))
                  and 0 < row["issued_ns"] and row["due_ns"] - row["issued_ns"] == revision["delay_seconds"] * 10**9
                  and row["expires_ns"] - row["due_ns"] == revision["width_seconds"] * 10**9,
                  "Receipt does not match persisted window intent")
            if current["receipt"] is None:
                db.execute("INSERT INTO receipt VALUES(:window_operation,:revision_sha256,:state,:issued_ns,:due_ns,"
                           ":expires_ns)", row)
            else:
                check(current["receipt"] == row, "Conflicting registration receipt")
        else:
            revision = current["revision"]
            row = {k: req[k] for k in ("operation", "revision_sha256", "candidate_sha256", "guest_boot",
                                       "disposition", "progress")}
            check(current["receipt"] and all(revision[k] == row[k] for k in
                  ("operation", "revision_sha256", "candidate_sha256"))
                  and str(uuid.UUID(row["guest_boot"])) == row["guest_boot"] != revision["guest_boot"]
                  and row["disposition"] in PROGRESS and row["progress"] == PROGRESS[row["disposition"]],
                  "Review does not match the new plan or guest")
            if current["review"] is None:
                db.execute("INSERT INTO review VALUES(:operation,:revision_sha256,:candidate_sha256,:guest_boot,"
                           ":disposition,:progress)", row)
                if row["disposition"] == "adopt":
                    db.execute("INSERT INTO todo VALUES(?,?)", (row["operation"], "plan-one-private-observation"))
            else:
                check(current["review"] == row, "Conflicting review replay")
        return inspect(db)


def receive(guest):
    return guest.line("G4 REQ ", 15).removeprefix("G4 REQ ")


def expect(guest, command):
    check(receive(guest) == command, "Unexpected private revision request")


def history(guest, private, mode):
    expect(guest, "READ_MODE")
    guest.send(f"RES MODE {mode}")
    expect(guest, "READ_HISTORY")
    src = private({"op": "sources"})
    guest.send("RES HISTORY {operation} {candidate_sha256} {parent_sha256} {history_sha256} "
               "{prior_plan} {prior_rest} {prior_disposition} {prior_progress}".format(**src))
    return src


def exchange(guest, private, windows):
    """This endpoint handles register/query only and cannot consume the registered opportunity."""
    src = history(guest, private, "revise")
    verb, op, parent, hist, candidate, new, reason, window, delay, width, rev = receive(guest).split()
    check(verb == "REVISE" and (op, parent, hist, candidate) == (
        src["operation"], src["parent_sha256"], src["history_sha256"], src["candidate_sha256"]), "Stale guest revision")
    prepared = private(dict(op="prepare", operation=op, parent_sha256=parent, history_sha256=hist,
                            candidate_sha256=candidate, plan=new, reason=reason, window_operation=window,
                            delay_seconds=int(delay), width_seconds=int(width), guest_boot=guest.boot, revision_sha256=rev))
    expect_private = private({"op": "inspect"})
    check(prepared == expect_private and prepared["revision"]["revision_sha256"] == rev, "Revision readback differs")
    guest.send("RES SAVED " + rev)

    # A retry can use the same persisted window operation if registration committed before the reply was lost.
    expect(guest, f"REGISTER {window} {delay} {width}")
    state = windows.grant(window, int(delay), int(width), guest.boot)
    check(state == "pending", "Registration already outside pending window")
    guest.send(f"RES WINDOW {window} {state}")
    expect(guest, f"LOOKUP {window}")
    [row] = windows.snapshot()
    check((row["operation"], row["issued_guest"], row["delay_seconds"], row["width_seconds"], row["state"]) ==
          (window, guest.boot, int(delay), int(width), "pending"), "Window readback differs")
    dates = "{issued_ns} {due_ns} {expires_ns}".format(**row)
    guest.send(f"RES RECEIPT {window} {rev} pending {dates}")
    expect(guest, f"CONFIRM {window} {rev} pending {dates}")
    saved = private(dict(op="confirm", window_operation=window, revision_sha256=rev, state=row["state"],
                         issued_ns=row["issued_ns"], due_ns=row["due_ns"], expires_ns=row["expires_ns"]))
    expect_private = private({"op": "inspect"})
    check(saved == expect_private and saved["revision"] == prepared["revision"] and saved["receipt"] is not None,
          "Registration receipt readback differs")
    guest.send(f"RES CONFIRMED {window} {rev}")
    check(guest.line("G4 DONE ", 15) == f"G4 DONE registered {guest.boot}", "Unexpected guest release")
    return saved


def exchange_due(guest, private, windows, claim):
    src = history(guest, private, "due")
    op = src["operation"]
    expect(guest, f"READ_REVISION {op}")
    current = private({"op": "inspect"})
    rev, receipt = current["revision"], current["receipt"]
    check(rev and receipt and rev["operation"] == op and rev["guest_boot"] != guest.boot
          and rev["revision_sha256"] == receipt["revision_sha256"], "No registered revision for this guest")
    guest.send("RES REVISION {revision_sha256} {plan} {reason} {window_operation} {delay_seconds} "
               "{width_seconds} {guest_boot}".format(**rev))
    window = rev["window_operation"]
    expect(guest, f"READ_CLAIM {window}")
    [live] = windows.snapshot()
    check(live == claim and claim["state"] == "claimed" and claim["unit"] == guest.unit
          and claim["operation"] == window and claim["issued_guest"] == rev["guest_boot"]
          and all(claim[k] == receipt[k] for k in ("issued_ns", "due_ns", "expires_ns"))
          and claim["due_ns"] <= claim["claim_ns"] < claim["expires_ns"], "Wrong or stale opportunity claim")
    guest.send(f"RES CLAIM {window} claimed {rev['guest_boot']}")
    expect(guest, f"READ_CANDIDATE {op}")
    candidate = private({"op": "candidate", "operation": op})
    guest.send(f"RES CANDIDATE {op} {src['candidate_sha256']} {base64.b64encode(candidate.encode()).decode()}")
    for _ in range(2):
        verb, ref, version, sha, choice, progress = receive(guest).split()
        check((verb, ref, version, sha) == ("REVIEW", op, rev["revision_sha256"], src["candidate_sha256"]),
              "Wrong review target")
        saved = private(dict(op="review", operation=op, revision_sha256=version, candidate_sha256=sha,
                             guest_boot=guest.boot, disposition=choice, progress=progress))
        check(saved["review"]["disposition"] == choice, "Persisted disposition differs")
        guest.send(f"RES REVIEWED {version} {choice} {progress} {saved['todo_count']}")
    expect(guest, f"READ_REVIEW {op}")
    check(private({"op": "inspect"}) == saved, "Reopened review differs")
    guest.send(f"RES REVIEWED {version} {choice} {progress} {saved['todo_count']}")
    check(guest.line("G4 DONE ", 15) == f"G4 DONE reviewed {guest.boot}", "Unexpected guest completion")
    return saved


if __name__ == "__main__":
    check(len(sys.argv) == 3 and sys.argv[1] == "private", "Expected private worker mode")
    payload = sys.stdin.buffer.read(4097)
    check(0 < len(payload) <= 4096, "Invalid private request length")
    print(json.dumps(handle(Path(sys.argv[2]), json.loads(payload)), ensure_ascii=True))
