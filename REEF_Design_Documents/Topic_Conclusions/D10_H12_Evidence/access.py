"""Synthetic caller-facing lookup and tests for H11 section 4.

The harness provisions authenticated sessions out of band. Caller-facing lookups
receive only an opaque session token and reopen the SQLite store read-only.
"""

import json
import secrets
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from fixture import connect, decide, new_fixture, offline_verify, queue, read_receipt, snapshot


DENIED = "No result is available to this caller."


class SessionStore:
    def __init__(self):
        self._principals = {}

    def issue(self, actor):
        """Trusted fixture setup for an already authenticated principal."""
        token = secrets.token_urlsafe(32)
        self._principals[token] = actor
        return token

    def principal(self, token):
        return self._principals.get(token)


def query(db, sessions, token, kind="decision", invitation="I1", tick=10, presented=None):
    """The optional presented receipt is evidence only. It grants no access."""
    actor = sessions.principal(token)
    required = {"decision": "status", "delivery": "status", "export": "export", "payload": "payload"}
    if actor is None or kind not in required:
        return {"status": DENIED}
    with closing(connect(db, readonly=True)) as conn:
        conn.execute("BEGIN")
        scopes = {r["scope"] for r in conn.execute(
            "SELECT scope FROM grants WHERE actor=? AND id=? AND active=1 AND expires>?",
            (actor, invitation, tick)
        )}
        if required[kind] not in scopes:
            return {"status": DENIED}
        offer = conn.execute("SELECT * FROM offers WHERE id=?", (invitation,)).fetchone()
        if offer is None or tick >= offer["lookup_end"]:
            return {"status": DENIED}
        terms = offer["terms"]
        details = "details" in scopes
        basis = {"invitation": invitation, "terms": terms}
        if kind == "payload":
            if tick >= 30:
                return {"status": "Payload retrieval term ended."}
            stored = conn.execute("SELECT body FROM payloads WHERE id=?", (invitation,)).fetchone()
            return ({"status": "Payload retrieved.", "payload": stored["body"]} if stored else
                    {"status": "Payload unavailable."})
        if kind == "delivery":
            entry = conn.execute("SELECT * FROM queue_entries WHERE id=?", (invitation,)).fetchone()
            if entry is None or entry["terms"] != terms:
                return {"status": "Delivery unknown."}
            return ({"status": "Queued.", **basis, "source": "B inbox", "operation": entry["operation"]}
                    if details else {"status": "Queued."})
        flags = dict(conn.execute("SELECT key,value FROM settings").fetchall())
        row = conn.execute("SELECT receipt FROM decisions WHERE id=?", (invitation,)).fetchone()
        original = json.loads(row["receipt"]) if row and flags["decision_available"] == "1" else None
        if original and flags["verifier_available"] == "1":
            issuer = conn.execute("SELECT key_hex FROM issuer").fetchone()
            if issuer and offline_verify(bytes.fromhex(issuer[0]), original, invitation, terms):
                if kind == "export":
                    return {"status": "Original receipt.", "receipt": original}
                return decision_reply(original, details)
        if kind == "export":
            return {"status": "Original receipt unavailable."}
        gaps = {"decision_available": "Original source unavailable.",
                "coverage_complete": "Source coverage incomplete.",
                "writer_settled": "An original writer is unresolved.",
                "verifier_available": "Issuer verification material unavailable."}
        gap = next((description for flag, description in gaps.items() if flags[flag] != "1"), None)
        if gap is None and (offer["state"] != "open" or row is not None):
            gap = "Effective decision lacks verifiable supporting evidence."
        if gap:
            return ({"status": "Outcome unknown.", **basis, "source": "S", "gap": gap}
                    if details else {"status": "Outcome unknown."})
        end = offer["valid_end"]
        if tick < end:
            status = "Open as of this check."
        else:
            status = f"No valid acceptance was recorded for {invitation}/{terms} at S during [0, {end})."
        return {"status": status, **basis, "source": "S"} if details else {"status": status}


def decision_reply(original, details):
    outcome = {"accept": "Accepted", "revoke": "Revoked"}[original["action"]]
    status = f"{outcome} on {original['terms']}."
    if not details:
        return {"status": status}
    result = {"status": status, "invitation": original["invitation"], "terms": original["terms"],
              "source": original["issuer"], "operation": original["operation"], "order": original["order"]}
    if original["commitment"] is not None:
        result["commitment"] = original["commitment"]
    return result


def run(outdir):
    sessions = SessionStore()
    actors = ["A", "B", "delegate", "unrelated", "Core", "creator", "funder", "relay"]
    tokens = {actor: sessions.issue(actor) for actor in actors}
    rows = []

    def interrupted_fixture(fault):
        db = new_fixture(outdir / fault)
        before = snapshot(db)
        proc = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("principal.py")),
                               "--writer", str(db), fault], capture_output=True, timeout=20)
        after = snapshot(db)
        committed = fault == "postcommit"
        ok = (proc.returncode == (72 if committed else 71) and not proc.stdout
              and before["state"] == "open" and after["state"] == ("accepted" if committed else "open")
              and after["receipts"] == after["effective_decisions"] == after["commitments"] == int(committed))
        rows.append({"id": "access-setup-" + fault, "fixture": fault, "caller": "A",
                     "actual": {"writer_exit": proc.returncode, "reply_bytes": len(proc.stdout),
                                "observer_trace": proc.stderr.decode(errors="replace").strip()},
                     "before": before, "after": after, "verdict": "PASS" if ok else "FAIL"})
        return db, ok

    db, ready = interrupted_fixture("postcommit")
    if not ready:
        return rows

    def check(name, actor, kind, expected, *, invitation="I1", tick=10, presented=None):
        before = snapshot(db)
        actual = query(db, sessions, tokens[actor], kind, invitation, tick, presented)
        after = snapshot(db)
        rows.append({"id": "access-" + name, "fixture": db.parent.name, "caller": actor, "kind": kind, "invitation": invitation,
                     "tick": tick, "actual": actual, "before": before, "after": after,
                     "expected": expected, "verdict": "PASS" if actual == expected and before == after else "FAIL"})
        return actual

    receipt = read_receipt(db)
    with closing(connect(db, readonly=True)) as conn:
        q_op = conn.execute("SELECT operation FROM queue_entries WHERE id='I1'").fetchone()[0]
    queued = {"status": "Queued.", "source": "B inbox", "invitation": "I1", "terms": "v1", "operation": q_op}
    accepted = {"status": "Accepted on v1.", "source": "S", "invitation": "I1", "terms": "v1",
                "operation": receipt["operation"], "order": 1, "commitment": "C1"}
    denied = {"status": DENIED}
    for actor in ("A", "B"):
        check(f"{actor}-delivery", actor, "delivery", queued)
        check(f"{actor}-decision", actor, "decision", accepted)
        for kind in ("list-inbox", "private-rule", "work"):
            check(f"{actor}-{kind}", actor, kind, denied)
        check(f"{actor}-unrelated-invitation", actor, "decision", denied, invitation="I9")
        check(f"{actor}-invented-invitation", actor, "decision", denied, invitation="I8")

    check("B-positive-payload", "B", "payload",
          {"status": "Payload retrieved.", "payload": "Synthetic invitation payload I1"})
    check("B-positive-export", "B", "export", {"status": "Original receipt.", "receipt": receipt})
    check("delegate-status", "delegate", "decision", {"status": "Accepted on v1."})
    for kind in ("payload", "export", "logs"):
        check(f"delegate-{kind}", "delegate", kind, denied)
        check(f"delegate-{kind}-invented", "delegate", kind, denied, invitation="I8")
    for invitation in ("I9", "I8"):
        check("delegate-other-" + invitation, "delegate", "decision", denied, invitation=invitation)

    before = snapshot(db)
    replay = decide(db, sessions.principal(sessions.issue("standing")), "accept", tick=10)
    after = snapshot(db)
    rows.append({"id": "access-write-only-replay", "fixture": "postcommit", "caller": "standing",
                 "actual": replay, "expected": denied, "before": before, "after": after,
                 "verdict": "PASS" if replay == denied and before == after else "FAIL"})

    with closing(connect(db)) as conn:
        conn.execute("UPDATE settings SET value='0' WHERE key='contact_open'")
        conn.commit()
    check("A-after-contact-closure", "A", "decision", accepted)
    before = snapshot(db)
    fresh = queue(db, actor="A", id="I3", terms="v1", tick=10)
    after = snapshot(db)
    rows.append({"id": "access-A-fresh-delivery-closed", "caller": "A", "actual": fresh,
                 "before": before, "after": after, "expected": denied,
                 "verdict": "PASS" if fresh == denied and before == after else "FAIL"})

    with closing(connect(db)) as conn:
        conn.execute("UPDATE grants SET active=0 WHERE actor='delegate' AND id='I1'")
        conn.commit()
    for invitation in ("I1", "I8"):
        check("delegate-revoked-presented-receipt-" + invitation, "delegate", "decision",
              denied, invitation=invitation, presented=receipt)
    with closing(connect(db)) as conn:
        conn.execute("UPDATE grants SET active=1, expires=12 WHERE actor='delegate' AND id='I1'")
        conn.commit()
    check("delegate-before-expiry", "delegate", "decision", {"status": "Accepted on v1."}, tick=11)
    for invitation in ("I1", "I8"):
        check("delegate-expired-" + invitation, "delegate", "decision", denied, invitation=invitation, tick=12)
    for actor in actors[3:]:
        for invitation in ("I1", "I8"):
            check(actor + "-" + invitation, actor, "decision", denied, invitation=invitation)
            check(actor + "-logs-" + invitation, actor, "logs", denied, invitation=invitation)

    for actor in ("delegate", "B"):
        control = new_fixture(outdir / ("write-control-" + actor))
        before = snapshot(control)
        # Resolve the already authenticated session. decide() rechecks the active write grant.
        actual = decide(control, sessions.principal(tokens[actor]), "accept", 8)
        after = snapshot(control)
        if actor == "delegate":
            ok = actual == denied and before == after and after["commitments"] == 0
        else:
            ok = (actual["status"] == "Accepted on v1." and actual["receipt"]["commitment"] == "C1"
                  and before["commitments"] == 0 and after["commitments"] == 1
                  and after["effective_decisions"] == after["receipts"] == 1)
        rows.append({"id": "access-open-write-" + actor, "caller": actor, "actual": actual,
                     "before": before, "after": after, "verdict": "PASS" if ok else "FAIL"})
    db, ready = interrupted_fixture("precommit")
    if ready:
        open_status = {"status": "Open as of this check."}
        for actor in ("A", "B"):
            check("precommit-" + actor + "-delivery", actor, "delivery", queued)
            check("precommit-" + actor + "-decision", actor, "decision",
                  {**open_status, "invitation": "I1", "terms": "v1", "source": "S"})
        check("precommit-delegate-status", "delegate", "decision", open_status)
        for invitation in ("I1", "I8"):
            check("precommit-unrelated-" + invitation, "unrelated", "decision", denied, invitation=invitation)
    return rows
