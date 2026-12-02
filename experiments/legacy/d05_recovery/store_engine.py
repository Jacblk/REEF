"""Private-domain SQLite decision points for the synthetic D05/H4 trial."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def opaque():
    return secrets.token_hex(16)


def read_material(directory):
    return json.loads((directory / "store-keys.private.json").read_bytes())


def connect(directory, readonly=False):
    uri = (directory / "store-state.private.sqlite").resolve().as_uri()
    db = sqlite3.connect(uri + ("?mode=ro" if readonly else "?mode=rw"), uri=True,
                         isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    return db


def seal(content, fmt, key):
    body = encode(content)
    return encode({"format": fmt, "content": base64.b64encode(body).decode(),
                   "mac": hmac.digest(bytes.fromhex(key), fmt.encode() + body, "sha256").hex()})


def open_image(blob, fmt, key):
    image = json.loads(blob)
    if image["format"] != fmt:
        raise ValueError("unsupported-format")
    body = base64.b64decode(image["content"], validate=True)
    if not hmac.compare_digest(image["mac"], hmac.digest(bytes.fromhex(key), fmt.encode() + body, "sha256").hex()):
        raise ValueError("integrity-error")
    return json.loads(body)


ROLES = ("convert", "switch", "query", "current", "advance")
SCHEMA = """
CREATE TABLE identity(domain TEXT, agent TEXT, object TEXT, incarnation TEXT);
CREATE TABLE grants(role TEXT PRIMARY KEY, token_hash TEXT, active INTEGER, revision INTEGER);
CREATE TABLE images(name TEXT PRIMARY KEY, parent TEXT, fmt TEXT, content BLOB, sha TEXT, valid INTEGER);
CREATE TABLE head(singleton INTEGER PRIMARY KEY CHECK(singleton=1), name TEXT REFERENCES images);
CREATE TABLE transitions(seq INTEGER PRIMARY KEY, old TEXT, new TEXT);
CREATE TRIGGER record_seed AFTER INSERT ON head BEGIN
  INSERT INTO transitions(old,new) VALUES(NULL,new.name);
END;
CREATE TRIGGER record_selection AFTER UPDATE ON head BEGIN
  INSERT INTO transitions(old,new) VALUES(old.name,new.name);
END;
CREATE TABLE operation(id TEXT PRIMARY KEY, domain TEXT, agent TEXT, object TEXT,
  expected TEXT, candidate TEXT, sealed_sha TEXT, window_open INTEGER);
CREATE TABLE successes(id TEXT PRIMARY KEY REFERENCES operation, receipt TEXT UNIQUE, candidate TEXT, sha TEXT);
CREATE TABLE charges(id TEXT PRIMARY KEY REFERENCES successes);
CREATE TABLE adoptions(id TEXT PRIMARY KEY REFERENCES successes, attachment_sha TEXT);
CREATE TABLE rejections(seq INTEGER PRIMARY KEY, id TEXT, reason TEXT);
CREATE TABLE availability(singleton INTEGER PRIMARY KEY CHECK(singleton=1), history_readable INTEGER);
CREATE TABLE staging(name TEXT PRIMARY KEY, bytes INTEGER);
CREATE TABLE advances(id TEXT PRIMARY KEY, parent TEXT, version TEXT);
"""


def insert_image(db, name, parent, fmt, blob, valid):
    if len(blob) > 65536:
        raise ValueError("image exceeds the 64 KiB private fixture limit")
    db.execute("INSERT INTO images VALUES(?,?,?,?,?,?)", (name, parent, fmt, blob, digest(blob), valid))


def prepare(directory, case):
    path = directory / "store-state.private.sqlite"
    with path.open("xb"):
        pass
    keys = {role: secrets.token_hex(32) for role in (*ROLES, "material")}
    with (directory / "store-keys.private.json").open("xb") as f:
        f.write(encode(keys))
    for file in (path, directory / "store-keys.private.json"):
        file.chmod(0o600)
    attachment = secrets.token_bytes(48)
    m7 = {"experiences": [opaque()], "attachment": base64.b64encode(attachment).decode(),
          "provenance": opaque(), "restriction": "private-owner-only"}
    m8 = {**m7, "experiences": [*m7["experiences"], opaque()]}
    with connect(directory) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        identity = [opaque() for _ in range(4)]
        db.execute("INSERT INTO identity VALUES(?,?,?,?)", identity)
        for role in ROLES:
            db.execute("INSERT INTO grants VALUES(?,?,?,1)",
                       (role, digest(keys[role].encode()), int(case != "no-switch" or role != "switch")))
        for name, parent, obj in (("M7", None, m7), ("M8", "M7", m8)):
            insert_image(db, name, parent, "v2", seal(obj, "v2", keys["material"]), 1)
        db.execute("INSERT INTO head VALUES(1,'M8')")
        db.execute("INSERT INTO operation VALUES(?,?,?,?, 'M8','C8',NULL,1)", (opaque(), *identity[:3]))
        db.execute("INSERT INTO availability VALUES(1,1)")
    db.close()


def granted(db, role, token):
    row = db.execute("SELECT token_hash,active FROM grants WHERE role=?", (role,)).fetchone()
    return bool(row and row["active"] and hmac.compare_digest(row["token_hash"], digest(token.encode())))


def snapshot(directory):
    """Read committed state in a new read-only transaction. Verify protected content locally."""
    key = read_material(directory)["material"]
    with connect(directory, readonly=True) as db:
        db.execute("BEGIN")
        images = {}
        contents = {}
        for row in db.execute("SELECT * FROM images"):
            content = open_image(row["content"], row["fmt"], key)
            contents[row["name"]] = content
            images[row["name"]] = {"sha": digest(row["content"]), "authentic": digest(row["content"]) == row["sha"],
                                   "parent": row["parent"], "validated": bool(row["valid"]), "fmt": row["fmt"],
                                   "experiences": [digest(x.encode()) for x in content["experiences"]],
                                   "attachment_sha": digest(base64.b64decode(content["attachment"])),
                                   "restriction_sha": digest(content["restriction"].encode()),
                                   "provenance_sha": digest(content["provenance"].encode())}
        snap = {"identity": dict(db.execute("SELECT * FROM identity").fetchone()),
                "operation": dict(db.execute("SELECT * FROM operation").fetchone()),
                "current": db.execute("SELECT name FROM head").fetchone()[0],
                "transitions": [dict(x) for x in db.execute("SELECT * FROM transitions ORDER BY seq")],
                "grants": [dict(x) for x in db.execute("SELECT role,active,revision FROM grants ORDER BY role")],
                "successes": [dict(x) for x in db.execute("SELECT * FROM successes")],
                "charges": [x[0] for x in db.execute("SELECT id FROM charges")],
                "adoptions": [dict(x) for x in db.execute("SELECT * FROM adoptions")],
                "rejections": [dict(x) for x in db.execute("SELECT * FROM rejections ORDER BY seq")],
                "staging": [dict(x) for x in db.execute("SELECT * FROM staging")], "images": images,
                "advances": [dict(x) for x in db.execute("SELECT * FROM advances")],
                "history_readable_to_query": bool(db.execute("SELECT history_readable FROM availability").fetchone()[0]),
                "reading_material_sha": digest(bytes.fromhex(key)),
                "integrity_check": db.execute("PRAGMA integrity_check").fetchone()[0]}
    db.close()
    return snap


def get_image(db, name):
    return db.execute("SELECT * FROM images WHERE name=?", (name,)).fetchone()


def receive(conn, seconds=45):
    if not conn.poll(seconds):
        raise TimeoutError("private worker barrier timed out")
    return conn.recv()


def notice(control, event, **data):
    control.send({"event": event, "owner_pid": os.getpid(), "owner_wall_ns": time.time_ns(),
                  "owner_monotonic_ns": time.monotonic_ns(), **data})


def await_command(control, command):
    if receive(control) != command:
        raise ValueError("out-of-order barrier release")


def conversion(db, req, control, key):
    if not granted(db, "convert", req["token"]):
        return {"state": "denied"}
    db.execute("BEGIN")
    source = get_image(db, "M8")
    copy = bytes(source["content"])
    content = open_image(copy, "v2", key)
    try:
        open_image(copy, "v1", key)
    except ValueError as error:
        incompatible = str(error)
    else:
        incompatible = "readable"
    db.commit()
    notice(control, "working-copy-bound", source="M8", sha=digest(copy), intended_reader=incompatible)
    await_command(control, "finish")
    candidate = dict(content)
    if req["omit_recent"]:
        candidate["experiences"] = candidate["experiences"][:-1]
    blob = seal(candidate, "v1", key)
    decoded = open_image(blob, "v1", key)
    checks = {field: decoded[field] == content[field] for field in content}
    db.execute("BEGIN IMMEDIATE")
    insert_image(db, "C8", "M8", "v1", blob, int(all(checks.values())))
    db.execute("INSERT INTO staging VALUES('C8',?)", (len(blob),))
    db.execute("UPDATE operation SET sealed_sha=? WHERE candidate='C8' AND sealed_sha IS NULL", (digest(blob),))
    db.commit()
    return {"state": "sealed", "source_sha": digest(copy), "candidate_sha": digest(blob),
            "intended_reader_opened": True, "semantic_checks": checks}


def advance(db, req, key):
    db.execute("BEGIN IMMEDIATE")
    if not granted(db, "advance", req["token"]):
        return {"state": "denied"}
    parent = db.execute("SELECT name FROM head").fetchone()[0]
    if parent != req["parent"]:
        return {"state": "stale"}
    row = get_image(db, parent)
    content = open_image(row["content"], row["fmt"], key)
    new = opaque()
    content["experiences"].append(new)
    insert_image(db, "M9", parent, "v2", seal(content, "v2", key), 1)
    db.execute("UPDATE head SET name='M9' WHERE singleton=1 AND name=?", (parent,))
    db.execute("INSERT INTO advances VALUES(?,?,'M9')", (req["id"], parent))
    db.commit()
    return {"state": "committed", "version": "M9", "parent": parent, "experience_sha": digest(new.encode()),
            "operation": req["id"]}


def guard_history(db):
    if db.execute("SELECT history_readable FROM availability").fetchone()[0]:
        return
    def authorize(action, table, column, database, cause):
        if action == sqlite3.SQLITE_READ and table in ("operation", "successes"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    db.set_authorizer(authorize)


def lookup(db, req):
    if not granted(db, "query", req["token"]):
        return {"state": "denied"}
    guard_history(db)
    try:
        op = db.execute("SELECT * FROM operation WHERE domain=? AND agent=? AND object=? AND id=?",
                        (*req["scope"], req["id"])).fetchone()
        receipt = db.execute("SELECT * FROM successes WHERE id=?", (req["id"],)).fetchone()
    except sqlite3.DatabaseError:
        return {"state": "unknown"}
    if op and receipt:
        return {"state": "committed", **dict(receipt)}
    if op and not op["window_open"]:
        return {"state": "noncommit", "id": req["id"]}
    return {"state": "unknown"}


def publish(db, req, control, key):
    db.execute("BEGIN IMMEDIATE")
    if not granted(db, "switch", req["token"]):
        return {"state": "denied"}
    guard_history(db)
    try:
        op = db.execute("SELECT * FROM operation WHERE id=? AND domain=? AND agent=? AND object=?",
                        (req["id"], *req["scope"])).fetchone()
    except sqlite3.DatabaseError:
        return {"state": "held", "reason": "history-unavailable"}
    if op is None or not op["window_open"]:
        return {"state": "closed"}
    if (req["expected"], req["candidate"], req["sealed_sha"]) != (op["expected"], op["candidate"], op["sealed_sha"]):
        return {"state": "conflict"}
    previous = db.execute("SELECT * FROM successes WHERE id=?", (req["id"],)).fetchone()
    if previous:
        return {"state": "committed", **dict(previous)}
    actual = db.execute("SELECT name FROM head").fetchone()[0]
    image = get_image(db, req["candidate"])
    if not image or image["sha"] != req["sealed_sha"] or not image["valid"]:
        reason = "invalid-candidate"
    elif actual != req["expected"]:
        reason = "stale-source"
    else:
        reason = None
    if reason:
        db.execute("INSERT INTO rejections(id,reason) VALUES(?,?)", (req["id"], reason))
        db.commit()
        return {"state": reason, "actual": actual, "expected": req["expected"]}
    count = db.execute("UPDATE head SET name=? WHERE singleton=1 AND name=?",
                       (image["name"], req["expected"])).rowcount
    if count != 1:
        raise RuntimeError("compare-and-swap lost inside a write transaction")
    original = {"id": req["id"], "receipt": opaque(), "candidate": image["name"], "sha": image["sha"]}
    db.execute("INSERT INTO successes VALUES(?,?,?,?)", tuple(original.values()))
    db.execute("INSERT INTO charges VALUES(?)", (req["id"],))
    data = open_image(image["content"], "v1", key)
    db.execute("INSERT INTO adoptions VALUES(?,?)", (req["id"], digest(base64.b64decode(data["attachment"]))))
    if req.get("interrupt"):
        notice(control, "before-commit", provisional_head=db.execute("SELECT name FROM head").fetchone()[0],
               provisional_successes=db.execute("SELECT count(*) FROM successes").fetchone()[0],
               in_transaction=db.in_transaction)
        await_command(control, "commit")
    db.commit()
    if req.get("drop"):
        notice(control, "committed-reply-held", in_transaction=db.in_transaction)
        await_command(control, "drop")
        notice(control, "first-reply-dropped", serialized_sha=digest(encode({"state": "committed", **original})))
        command = receive(control)
        if command == "close":
            return None
        if command != "deliver-delayed-copy":
            raise ValueError("unexpected delivery command")
    return {"state": "committed", **original}


def serve(directory, client, control):
    """One bounded authenticated request per fresh IPC connection."""
    db = None
    try:
        req = receive(client)
        action = req["action"]
        db = connect(Path(directory), readonly=action in ("query", "current"))
        if action == "query":
            db.execute("BEGIN")
            response = lookup(db, req)
        elif action == "current":
            response = ({"state": "current", "name": db.execute("SELECT name FROM head").fetchone()[0]}
                        if granted(db, "current", req["token"]) else {"state": "denied"})
        elif action in ("convert", "advance", "switch"):
            key = read_material(Path(directory))["material"]
            if action == "convert":
                response = conversion(db, req, control, key)
            elif action == "advance":
                response = advance(db, req, key)
            else:
                response = publish(db, req, control, key)
        else:
            raise ValueError("unsupported request")
        if response is not None:
            client.send_bytes(encode(response))
    except Exception as exc:
        notice(control, "worker-error", error=repr(exc))
        raise
    finally:
        if db is not None:
            db.close()
        client.close()
        control.close()
