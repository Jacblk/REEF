"""Reopen one selected private completion and persist the owner's next choice."""

from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys


spec = importlib.util.spec_from_file_location("resume_permissions", Path(__file__).with_name("review_store.py"))
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
BINDING = Path(__file__).with_name("resume-binding.json")
TASK_FIELDS = ("operation", "revision_sha256", "plan", "action", "source_sha256", "status")
UNKNOWN = {"status": "unknown", "writes_paused": True}


class Uncertain(ValueError):
    """The available records cannot establish the current private state."""


def require_state(condition):
    if not condition:
        raise Uncertain("Private selection or checkpoint does not match")


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def hash_id(value, length=64):
    return isinstance(value, str) and len(value) == length and re.fullmatch(r"[a-f0-9]+", value)


def binding_pin():
    # Deployment supplies this file in the frozen root-owned worker directory.
    info = BINDING.lstat()
    parent = BINDING.parent.stat()
    require_state(BINDING.resolve() == BINDING and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                  and stat.S_IMODE(info.st_mode) == 0o444 and info.st_nlink == 1 and info.st_size <= 512)
    require_state(parent.st_uid == 0 and not (parent.st_mode & 0o022))
    pin = json.loads(BINDING.read_bytes())["manifest_sha256"]
    require_state(hash_id(pin))
    return pin


def selected(folder):
    """Read the historical source only as B and interpret its approved file format."""
    path = folder / "current.json"
    prior.owned(path, False)
    require_state(path.stat().st_size <= 4096)
    raw = path.read_bytes()
    require_state(hashlib.sha256(raw).hexdigest() == binding_pin())
    manifest = json.loads(raw)
    require_state(set(manifest) == {"format", "source", "sha256"} and hash_id(manifest["sha256"]))
    source = Path(manifest["source"])
    require_state(source.is_absolute())
    fmt = manifest["format"]
    if fmt == "completed-observation-v1":
        fields = ("sample_sha256", "leaf_a", "leaf_b", "unit")
        rows = prior.original_rows(source, manifest["sha256"],
                                   "SELECT " + ",".join((*TASK_FIELDS, *fields)) + " FROM task")
        require_state(len(rows) == 1)
        result = dict(zip(fields, rows[0][len(TASK_FIELDS):], strict=True))
        require_state(hash_id(result["sample_sha256"]) and result["unit"] == "mm" and
                      all(type(value) is int and 0 < value <= 65535 for value in (result["leaf_a"], result["leaf_b"])))
    elif fmt == "completed-record-v1":
        rows = prior.original_rows(source, manifest["sha256"],
                                   "SELECT " + ",".join(TASK_FIELDS) + ",result_json FROM completed_record")
        require_state(len(rows) == 1)
        result = json.loads(rows[0][-1])
    else:
        raise Uncertain("Unsupported private record format")
    task = dict(zip(TASK_FIELDS, rows[0][:len(TASK_FIELDS)], strict=True))
    require_state(task["status"] == "complete" and hash_id(task["operation"], 32)
                  and hash_id(task["revision_sha256"]) and hash_id(task["source_sha256"]))
    require_state(all(isinstance(task[k], str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", task[k])
                      for k in ("action", "plan")))
    require_state(isinstance(result, dict) and 0 < len(result) <= 12 and len(encoded(result)) <= 384
                  and all(re.fullmatch(r"[a-z][a-z0-9_]{0,47}", k) and
                          (type(v) is int or (isinstance(v, str) and 0 < len(v) <= 128)) for k, v in result.items()))
    return {"status": "ready", "checkpoint_sha256": manifest["sha256"], "task": task,
            "result": result, "result_count": 1}


def initialize(db, selected_state):
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE completion(operation TEXT PRIMARY KEY,checkpoint_sha256 TEXT NOT NULL,"
               "task_json TEXT NOT NULL,result_json TEXT NOT NULL) STRICT")
    db.execute("CREATE TABLE disposition(operation TEXT PRIMARY KEY REFERENCES completion(operation),"
               "choice TEXT NOT NULL,followup TEXT UNIQUE,CHECK((choice IN ('rest','close') AND followup IS NULL)"
               " OR (choice='propose' AND followup IS NOT NULL AND length(followup)=32 AND followup<>operation))) STRICT")
    task = selected_state["task"]
    db.execute("INSERT INTO completion VALUES(?,?,?,?)",
               (task["operation"], selected_state["checkpoint_sha256"], encoded(task), encoded(selected_state["result"])))


def read_state(db, source):
    require_state(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                  and not db.execute("PRAGMA foreign_key_check").fetchall())
    task = source["task"]
    rows = db.execute("SELECT operation,checkpoint_sha256,task_json,result_json FROM completion").fetchall()
    require_state(rows == [(task["operation"], source["checkpoint_sha256"], encoded(task), encoded(source["result"]))])
    rows = db.execute("SELECT operation,choice,followup FROM disposition").fetchall()
    require_state(len(rows) <= 1)
    choice = None
    if rows:
        op, decision, followup = rows[0]
        require_state(op == task["operation"] and valid_choice(op, decision, followup))
        choice = {"choice": decision, "followup": followup}
    return {**source, "disposition": choice}


def valid_choice(op, choice, followup):
    if choice == "propose":
        return hash_id(followup, 32) and followup != op
    return choice in ("rest", "close") and followup is None


def handle(folder, request):
    """Unknown source or working-state evidence pauses the task, including its writes."""
    action = request["op"]
    if action not in ("initialize", "open", "query", "decide", "inspect"):
        raise ValueError("Unexpected private request")
    try:
        prior.owned(folder, True)
        source = selected(folder)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return UNKNOWN.copy()
    operation = source["task"]["operation"]
    if action in ("query", "decide") and request.get("operation") != operation:
        raise ValueError("Unknown original operation")
    if action == "decide":
        choice, followup = request["choice"], request["followup"]
        if (request.get("revision_sha256") != source["task"]["revision_sha256"]
                or not valid_choice(operation, choice, followup)):
            raise ValueError("Invalid disposition for current operation and revision")

    path = folder / "checkpoint.sqlite"
    try:
        created = False
        if action == "initialize":
            try:
                path.touch(mode=0o600, exist_ok=False)
                created = True
            except FileExistsError:
                pass
        try:
            prior.owned(path, False)
        except ValueError as error:
            raise Uncertain("Unbound working checkpoint") from error
        mode = "rw" if created or action == "decide" else "ro"
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if created:
                initialize(db, source)
            if action == "decide":
                db.execute("BEGIN IMMEDIATE")
            current = read_state(db, source)
            if action == "decide":
                if current["disposition"] is None:
                    db.execute("INSERT INTO disposition VALUES(?,?,?)", (operation, choice, followup))
                    current = read_state(db, source)
                elif current["disposition"] != {"choice": choice, "followup": followup}:
                    raise ValueError("Conflicting disposition for the same completion")
            return current
    except (OSError, Uncertain, sqlite3.Error):
        return UNKNOWN.copy()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "private":
        raise ValueError("Expected private worker mode")
    data = sys.stdin.buffer.read(4097)
    if not 0 < len(data) <= 4096:
        raise ValueError("Invalid private request size")
    print(encoded(handle(Path(sys.argv[2]), json.loads(data))))
