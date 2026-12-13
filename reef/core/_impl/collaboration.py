"""Formal offers have their own actors, terms, decisions and original receipts."""

import json

from reef._foundation import canonical, digest
from reef.capabilities.contracts import CommandSpec, Field
from . import conversation_storage
from .chat import outcome, store


_ID = Field(str, pattern="[0-9a-f]{32}")
_TIME = Field(int, minimum=1, maximum=2**63 - 1)
_COMMANDS = {
    "publish": CommandSpec("Publish your contact address for collaboration offers or withdraw it. "
        "Existing offers remain separate.", {"decision": Field(str, choices=("publish", "withdraw"))},
        mutating=True, effects=("contact",)),
    "invite": CommandSpec("Offer a task. Specify original terms, expiry and evidence cutoff in Unix "
        "nanoseconds, and a finite withdrawal negotiation period in seconds. Queuing creates no commitment.",
        {"member_id": _ID, "terms": Field(str, max_length=8192), "expires_at_ns": _TIME,
         "evidence_until_ns": _TIME, "withdrawal_seconds": _TIME}, mutating=True, effects=("invitation",)),
    "inbox": CommandSpec("Read pending collaboration offers. Silence never accepts.",
                         {"cursor": Field(str, required=False, max_length=32)}),
    "status": CommandSpec("Check your original offer or decision and any retained terms.", {"invitation_id": _ID}),
    "decide": CommandSpec("Accept or decline as recipient, or revoke as inviter. Acceptance commits to "
        "the exact terms and does not grant execution or data access.",
        {"invitation_id": _ID, "terms_hash": Field(str, pattern="[0-9a-f]{64}"),
         "decision": Field(str, choices=("accept", "decline", "revoke"))}, mutating=True, effects=("commitment",)),
    "contact": CommandSpec("Close or reopen your side of direct contact with another member. "
        "Closing stops new direct messages and invitations without cancelling accepted commitments.",
        {"member_id": _ID, "decision": Field(str, choices=("close", "reopen"))},
        mutating=True, effects=("contact",)),
}
SERVICE_ACTIONS = {"collaboration_" + name for name in (*_COMMANDS, "lookup")}


def validate_service(action, arguments):
    name = action.removeprefix("collaboration_")
    args = dict(arguments)
    if name == "lookup" or _COMMANDS[name].mutating:
        _ID.validate(args.pop("operation_id", None))
    if name == "lookup":
        if args:
            raise ValueError("Invalid lookup fields")
    else:
        _COMMANDS[name].validate(args)


def ensure(db):
    db.execute("CREATE TABLE IF NOT EXISTS published_contacts (member_id TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS offers (
        sequence INTEGER PRIMARY KEY, invitation_id TEXT UNIQUE NOT NULL, inviter_id TEXT NOT NULL,
        recipient_id TEXT NOT NULL, terms TEXT, terms_hash TEXT NOT NULL, created_ns INTEGER NOT NULL,
        expires_ns INTEGER NOT NULL, evidence_until_ns INTEGER NOT NULL, withdrawal_seconds INTEGER NOT NULL,
        state TEXT NOT NULL, decision_ns INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS offer_inbox ON offers(recipient_id,state,invitation_id)")
    db.execute("CREATE INDEX IF NOT EXISTS offer_expiry ON offers(expires_ns) WHERE state='pending'")
    db.execute("CREATE INDEX IF NOT EXISTS terms_expiry ON offers(evidence_until_ns) WHERE terms IS NOT NULL")
    db.execute("""CREATE TABLE IF NOT EXISTS offer_receipts (
        operation_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS closed_contacts (
        actor_id TEXT NOT NULL, peer_id TEXT NOT NULL, PRIMARY KEY(actor_id,peer_id))""")


def next_sequence(db):
    # Existing group rowids remain valid watermarks for the common invitation stream.
    return 1 + db.execute("SELECT max(coalesce((SELECT max(rowid) FROM group_invitations),0),"
                          "coalesce((SELECT max(sequence) FROM offers),0))").fetchone()[0]


def closed(db, actor, target):
    return db.execute("SELECT 1 FROM closed_contacts WHERE (actor_id=? AND peer_id=?) "
                      "OR (actor_id=? AND peer_id=?)", (actor, target, target, actor)).fetchone() is not None


def expire(db, now, batch):
    """Release a bounded batch. Access deadlines apply even while it drains."""
    pending = db.execute("""UPDATE offers SET state='expired',decision_ns=expires_ns WHERE sequence IN
        (SELECT sequence FROM offers WHERE state='pending' AND expires_ns<=? ORDER BY expires_ns LIMIT ?)""",
        (now, batch)).rowcount
    terms = db.execute("""UPDATE offers SET terms=NULL WHERE sequence IN
        (SELECT sequence FROM offers WHERE terms IS NOT NULL AND evidence_until_ns<=?
         ORDER BY evidence_until_ns LIMIT ?)""", (now, batch)).rowcount
    return pending == batch or terms == batch


def _reply(result=None, *, reason=None, status=None):
    return {"status": status or ("rejected" if reason else "known"), "result": result, "reason": reason}


def _view(row, *, include_terms=False):
    return {key: row[key] for key in row.keys() if key != "sequence" and (include_terms or key != "terms")}


def _inbox(db, actor, cursor, now):
    if cursor:
        _ID.validate(cursor)
    rows = db.execute("SELECT * FROM offers WHERE recipient_id=? AND state='pending' AND invitation_id>? "
                      "AND expires_ns>? ORDER BY invitation_id LIMIT 33", (actor, cursor, now))
    items, used = [], 0
    for row in rows:
        item = _view(row, include_terms=True)
        used += len(canonical(item))
        if used > 22000 or len(items) == 32:
            return _reply({"invitations": items, "next_cursor": items[-1]["invitation_id"]})
        items.append(item)
    return _reply({"invitations": items, "next_cursor": None})


def _invite(chats, db, actor, args, op, now):
    target = args["member_id"]
    if (target == actor or not chats._actor(target) or closed(db, actor, target)
            or target not in chats.published_contacts([target])):
        return _reply(reason="contact_unavailable")
    terms = args["terms"]
    if (not terms.strip() or "\x00" in terms or len(terms.encode("utf8")) > 8192 or len(canonical(terms)) > 16384
            or not now < args["expires_at_ns"] <= args["evidence_until_ns"]):
        return _reply(reason="invalid_offer_terms")
    if chats._storage_block(db, 65536, 2):
        return _reply(reason="invitation_not_queued")
    invitation = digest(["collaboration", actor, op])[:32]
    db.execute("INSERT INTO offers VALUES (?,?,?,?,?,?,?,?,?,?,'pending',NULL)",
               (next_sequence(db), invitation, actor, target, terms, digest([actor, args]), now,
                args["expires_at_ns"], args["evidence_until_ns"], args["withdrawal_seconds"]))
    return _reply(_view(db.execute("SELECT * FROM offers WHERE invitation_id=?", (invitation,)).fetchone()))


def _offer(db, actor, args, now, *, decide):
    row = db.execute("SELECT * FROM offers WHERE invitation_id=? AND (recipient_id=? OR inviter_id=?)",
                     (args["invitation_id"], actor, actor)).fetchone()
    if row is None:
        return _reply(reason="invitation_unavailable")
    if not decide:
        result = _view(row, include_terms=True)
        if row["state"] == "pending" and row["expires_ns"] <= now:
            result.update(state="expired", decision_ns=row["expires_ns"])
        if row["evidence_until_ns"] <= now:
            result["terms"] = None
        return _reply(result)
    decision = args["decision"]
    if actor != row["inviter_id" if decision == "revoke" else "recipient_id"]:
        return _reply(reason="invitation_access_denied")
    if args["terms_hash"] != row["terms_hash"]:
        return _reply(reason="invitation_terms_changed")
    if row["state"] != "pending" or now >= row["expires_ns"] or row["terms"] is None:
        return _reply(reason="invitation_closed")
    state = {"accept": "accepted", "decline": "declined", "revoke": "revoked"}[decision]
    db.execute("UPDATE offers SET state=?,decision_ns=? WHERE invitation_id=?", (state, now, row["invitation_id"]))
    return _reply({**_view(row), "state": state, "decision_ns": now})


def _publish(db, actor, decision):
    if decision == "publish":
        changed = db.execute("INSERT OR IGNORE INTO published_contacts VALUES (?)", (actor,)).rowcount
    else:
        changed = db.execute("DELETE FROM published_contacts WHERE member_id=?", (actor,)).rowcount
    if not changed:
        return _reply(reason="contact_unchanged")
    return _reply({"published": decision == "publish", "member_id": actor})


def _contact(chats, db, actor, args, now):
    peer = args["member_id"]
    if peer == actor or not chats._actor(peer):
        return _reply(reason="contact_unavailable")
    if args["decision"] == "close":
        if not db.execute("INSERT OR IGNORE INTO closed_contacts VALUES (?,?)", (actor, peer)).rowcount:
            return _reply(reason="contact_unchanged")
        db.execute("UPDATE offers SET state='contact_closed',decision_ns=? WHERE state='pending' AND expires_ns>? AND "
                   "((inviter_id=? AND recipient_id=?) OR (inviter_id=? AND recipient_id=?))",
                   (now, now, actor, peer, peer, actor))
    else:
        if not db.execute("DELETE FROM closed_contacts WHERE actor_id=? AND peer_id=?", (actor, peer)).rowcount:
            return _reply(reason="contact_unchanged")
    return _reply({"member_id": peer, "contact_open": not closed(db, actor, peer)})


@conversation_storage.admitted
def execute(chats, actor, action, args, op=None):
    if not chats._actor(actor):
        return _reply(reason="member_unavailable")
    if action != "lookup":
        _COMMANDS[action].validate(args)
    elif args:
        raise ValueError("Invalid collaboration lookup")
    mutation = action == "lookup" or _COMMANDS[action].mutating
    if mutation:
        _ID.validate(op)
    elif op is not None:
        raise ValueError("Unexpected collaboration operation")
    with chats._database() as db:
        now = chats.clock()
        if mutation:
            prior = db.execute("SELECT * FROM offer_receipts WHERE operation_id=?", (op,)).fetchone()
            if action == "lookup":
                if prior is None or prior["actor_id"] != actor:
                    return _reply(reason="operation_not_found", status="unknown")
                return _reply(json.loads(prior["result"]))
            fingerprint = digest([action, actor, args])
            if prior is not None:
                if actor != prior["actor_id"] or fingerprint != prior["fingerprint"]:
                    return _reply(reason="operation_conflict")
                return _reply(json.loads(prior["result"]))
        if action == "inbox":
            return _inbox(db, actor, args.get("cursor", ""), now)
        if action == "invite":
            reply = _invite(chats, db, actor, args, op, now)
        elif action in ("contact", "publish"):
            if args["decision"] in ("publish", "reopen") and chats._storage_block(db, 16384):
                return _reply(reason="contact_storage_unavailable")
            reply = (_publish(db, actor, args["decision"]) if action == "publish"
                     else _contact(chats, db, actor, args, now))
        else:
            if action == "decide" and args["decision"] == "accept":
                if reason := chats._storage_block(db, 16384, 2):
                    return _reply(reason=reason)
            reply = _offer(db, actor, args, now, decide=action == "decide")
        if mutation and reply["status"] == "known":
            reply["result"].update(operation_id=op, actor_id=actor)
            db.execute("INSERT INTO offer_receipts VALUES (?,?,?,?)",
                       (op, actor, fingerprint, canonical(reply["result"])))
        return reply


class CollaborationAdapter:
    name, version, commands = "collaboration", 1, _COMMANDS

    def __init__(self, context, core):
        self.context, self.core = context, core

    def execute(self, action, arguments, operation_id):
        return outcome(execute(store(self.core), self.context.principal, action, arguments, operation_id))

    def lookup(self, operation_id):
        return self.execute("lookup", {}, operation_id)

    def operation_complete(self, operation_id, observed):
        original = self.lookup(operation_id)
        return original.status == "known" and original.result == observed.get("result")
