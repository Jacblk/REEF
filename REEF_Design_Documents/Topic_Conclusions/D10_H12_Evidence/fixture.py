"""Synthetic decision service. Each public operation uses its own SQLite connection."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path


DENIED = {"status": "No result is available to this caller."}


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def connect(db, readonly=False):
    uri = Path(db).resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if readonly:
        conn.execute("PRAGMA query_only=ON")
    else:
        conn.execute("PRAGMA synchronous=FULL")
    return conn


def settings(conn):
    return dict(conn.execute("SELECT key,value FROM settings"))


def granted(conn, actor, invitation, scope, tick):
    return conn.execute(
        "SELECT 1 FROM grants WHERE actor=? AND id=? AND scope=? AND active=1 AND expires>?",
        (actor, invitation, scope, tick),
    ).fetchone() is not None


def new_fixture(directory):
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    db = directory / "service.sqlite"
    # Refuse to erase or reuse another run's evidence.
    db.touch(exist_ok=False)
    with closing(connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE issuer(key_hex TEXT NOT NULL);
            CREATE TABLE offers(id TEXT PRIMARY KEY, terms TEXT NOT NULL, state TEXT NOT NULL,
                inviter TEXT, invitee TEXT, valid_end INTEGER, lookup_end INTEGER, custody_end INTEGER);
            CREATE TABLE queue_entries(id TEXT PRIMARY KEY, terms TEXT, operation TEXT);
            CREATE TABLE payloads(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE decisions(id TEXT PRIMARY KEY REFERENCES offers, receipt TEXT NOT NULL);
            CREATE TABLE commitments(id TEXT PRIMARY KEY REFERENCES offers, ref TEXT UNIQUE NOT NULL);
            CREATE TABLE effects(id TEXT NOT NULL, kind TEXT NOT NULL);
            CREATE TABLE grants(actor TEXT, id TEXT, scope TEXT, expires INTEGER, active INTEGER,
                PRIMARY KEY(actor,id,scope));
        """)
        conn.execute("BEGIN")
        switches = dict(contact_open="1", pool_slots="2", coverage_complete="1",
                        writer_settled="1", verifier_available="1", decision_available="1",
                        rule_inviter="A", rule_invitee="B", rule_terms="v1",
                        rule_delegate="standing", rule_active="1", resources_ready="1",
                        prerequisite_permission="1", habitat_awake="0")
        conn.executemany("INSERT INTO settings VALUES (?,?)", switches.items())
        conn.execute("INSERT INTO issuer VALUES (?)", (secrets.token_hex(32),))
        conn.commit()
    # I9 consumes its own pool slot and has different parties.
    if queue(db, "X", "I9", "v9")["status"] != "Queued.":
        raise RuntimeError("Failed to seed unrelated invitation")
    if queue(db)["status"] != "Queued.":
        raise RuntimeError("Failed to admit I1")
    return db


def queue(db, actor="A", id="I1", terms="v1", tick=2):
    with closing(connect(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        policy = settings(conn)
        entry = conn.execute("SELECT * FROM queue_entries WHERE id=?", (id,)).fetchone()
        if entry:
            if not granted(conn, actor, id, "status", tick):
                return dict(DENIED)
            if terms != entry["terms"]:
                return {"status": "Conflicting terms."}
            return {"status": "Queued.", "invitation": id, "terms": terms, "operation": entry["operation"]}
        if policy["contact_open"] != "1" or actor not in ("A", "X"):
            return dict(DENIED)
        if policy["coverage_complete"] != "1" or policy["writer_settled"] != "1":
            return {"status": "Outcome unknown.", "gap": "Queue coverage or outstanding admissions require reconciliation."}
        if conn.execute("SELECT count(*) FROM queue_entries").fetchone()[0] >= int(policy["pool_slots"]):
            return {"status": "This attempt was not queued."}
        invitee = "B" if actor == "A" else "Y"
        operation = "queue-" + id
        conn.execute("INSERT INTO offers VALUES (?,?,?,?,?,20,40,40)", (id, terms, "open", actor, invitee))
        conn.execute("INSERT INTO queue_entries VALUES (?,?,?)", (id, terms, operation))
        conn.execute("INSERT INTO payloads VALUES (?,?)", (id, "Synthetic invitation payload " + id))
        conn.execute("INSERT INTO effects VALUES (?, 'charge')", (id,))
        party_grants = {actor: ("status", "details", "revoke"),
                        invitee: ("status", "details", "accept", "export", "payload")}
        if id == "I1":
            party_grants.update(standing=("accept",), delegate=("status",))
        for holder, scopes in party_grants.items():
            conn.executemany("INSERT INTO grants VALUES (?,?,?,40,1)",
                             [(holder, id, scope) for scope in scopes])
        conn.commit()
        return {"status": "Queued.", "invitation": id, "terms": terms, "operation": operation}


def verifier_key(db):
    with closing(connect(db, readonly=True)) as conn:
        return bytes.fromhex(conn.execute("SELECT key_hex FROM issuer").fetchone()[0])


def signed(key, body):
    result = dict(body)
    result.pop("signature", None)
    result["signature"] = hmac.digest(key, encode(result), "sha256").hex()
    return result


def sign_receipt(db, body):
    """Observer-only issuer operation for synthetic contradictory evidence."""
    return signed(verifier_key(db), body)


def offline_verify(key, receipt, invitation="I1", terms="v1"):
    if not isinstance(receipt, dict):
        return False
    required = {"issuer", "invitation", "terms", "actor", "operation", "action", "order",
                "tick", "commitment", "signature"}
    if not required.issubset(receipt):
        return False
    return (receipt["issuer"] == "S" and receipt["invitation"] == invitation
            and receipt["terms"] == terms and receipt["order"] == 1
            and isinstance(receipt["tick"], int) and 0 <= receipt["tick"] < 20
            and isinstance(receipt["signature"], str)
            and ((receipt["action"] == "accept" and receipt["actor"] in ("B", "standing")
                  and receipt["commitment"] and receipt["operation"] == "accept-" + invitation)
                 or (receipt["action"] == "revoke" and receipt["actor"] == "A"
                     and receipt["commitment"] is None and receipt["operation"] == "revoke-" + invitation))
            and hmac.compare_digest(receipt["signature"], signed(key, receipt)["signature"]))


def verify_receipt(db, receipt, invitation="I1", terms="v1"):
    with closing(connect(db, readonly=True)) as conn:
        if settings(conn)["verifier_available"] != "1":
            return False
    return bool(offline_verify(verifier_key(db), receipt, invitation, terms))


def read_receipt(db, id="I1"):
    with closing(connect(db, readonly=True)) as conn:
        row = conn.execute("SELECT receipt FROM decisions WHERE id=?", (id,)).fetchone()
        return json.loads(row[0]) if row else None


def decide(db, actor, action="accept", tick=8, fault=None, id="I1"):
    """Actor is supplied by a trusted synthetic session issuer. Clocks are fixture ticks."""
    if action not in ("accept", "revoke"):
        raise ValueError("unknown decision action")
    if fault not in (None, "precommit", "postcommit"):
        raise ValueError("unknown fault point")
    with closing(connect(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not granted(conn, actor, id, action, tick):
            return dict(DENIED)
        offer = conn.execute("SELECT * FROM offers WHERE id=?", (id,)).fetchone()
        policy = settings(conn)
        if not offer or not all(policy[key] == "1" for key in
                                ("coverage_complete", "writer_settled", "decision_available", "verifier_available")):
            return {"status": "Outcome unknown."}
        original = conn.execute("SELECT receipt FROM decisions WHERE id=?", (id,)).fetchone()
        if original:
            if not granted(conn, actor, id, "status", tick):
                return dict(DENIED)
            result = {"status": "Already decided."}
            if granted(conn, actor, id, "export", tick):
                result["receipt"] = json.loads(original[0])
            return result
        if not 0 <= tick < offer["valid_end"]:
            return {"status": "Validity window closed."}
        if offer["state"] != "open":
            return {"status": "Already decided."}
        if action == "accept":
            if policy["resources_ready"] != "1" or policy["prerequisite_permission"] != "1":
                return {"status": "Acceptance prerequisites unavailable."}
            if actor != offer["invitee"] and (
                actor != policy["rule_delegate"] or policy["rule_active"] != "1"
                or (offer["inviter"], offer["invitee"], offer["terms"]) !=
                (policy["rule_inviter"], policy["rule_invitee"], policy["rule_terms"])
            ):
                return dict(DENIED)
        elif actor != offer["inviter"]:
            return dict(DENIED)

        accepted = action == "accept"
        commitment = "C" + id.removeprefix("I") if accepted else None
        if accepted:
            conn.execute("INSERT INTO commitments VALUES (?,?)", (id, commitment))
        receipt = signed(bytes.fromhex(conn.execute("SELECT key_hex FROM issuer").fetchone()[0]),
                         dict(issuer="S", invitation=id, terms=offer["terms"], actor=actor,
                              operation=action + "-" + id, action=action, order=1, tick=tick,
                              commitment=commitment))
        conn.execute("INSERT INTO decisions VALUES (?,?)", (id, encode(receipt).decode()))
        conn.execute("UPDATE offers SET state=? WHERE id=?", ("accepted" if accepted else "revoked", id))
        if fault == "precommit":
            os.write(2, b"observer: inserts completed; COMMIT not called\n")
            os._exit(71)
        conn.commit()
        if fault == "postcommit":
            os.write(2, b"observer: COMMIT returned; reply not serialized\n")
            os._exit(72)
        return {"status": f"Accepted on {offer['terms']}." if accepted else "Revoked.", "receipt": receipt}


def snapshot(db, id="I1"):
    """Independent read transaction; counts refer to id, digest covers every table."""
    with closing(connect(db, readonly=True)) as conn:
        conn.execute("BEGIN")
        def count(table):
            return conn.execute(f'SELECT count(*) FROM "{table}" WHERE id=?', (id,)).fetchone()[0]
        offer = conn.execute("SELECT state,custody_end FROM offers WHERE id=?", (id,)).fetchone()
        receipt = conn.execute("SELECT receipt FROM decisions WHERE id=?", (id,)).fetchone()
        receipt = json.loads(receipt[0]) if receipt else {}
        commitment = conn.execute("SELECT ref FROM commitments WHERE id=?", (id,)).fetchone()
        effects = dict(conn.execute("SELECT kind,count(*) FROM effects WHERE id=? GROUP BY kind", (id,)))
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        content = {}
        for table, in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            content[table] = [tuple(row) for row in conn.execute("SELECT * FROM " + quoted + " ORDER BY rowid")]
        digest = hashlib.sha256(encode(content)).hexdigest()
        return dict(queue_entries=count("queue_entries"), charges=effects.get("charge", 0),
                    effective_decisions=int(bool(offer and offer["state"] in ("accepted", "revoked", "replaced"))),
                    commitments=count("commitments"), receipts=count("decisions"),
                    notifications=effects.get("notification", 0), wakes=effects.get("wake", 0),
                    work_starts=effects.get("work", 0), payments=effects.get("payment", 0),
                    data_grants=effects.get("data_grant", 0), retries=effects.get("retry", 0),
                    custody_end=offer["custody_end"] if offer else None, state=offer["state"] if offer else None,
                    order=receipt.get("order"), commitment_ref=commitment[0] if commitment else None,
                    store_digest=digest)
