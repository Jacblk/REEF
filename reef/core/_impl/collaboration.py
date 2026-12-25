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
        "nanoseconds, and a finite withdrawal negotiation period in seconds. To replace an open offer, "
        "amend a commitment or propose a named handoff of remaining work, supply parent_id, parent_terms_hash "
        "and change_kind. Only handoff requires successor_id. Queuing creates no commitment.",
        {"member_id": _ID, "terms": Field(str, max_length=8192), "expires_at_ns": _TIME,
         "evidence_until_ns": _TIME, "withdrawal_seconds": _TIME,
         "parent_id": Field(str, required=False, pattern=_ID.pattern),
         "parent_terms_hash": Field(str, required=False, pattern="[0-9a-f]{64}"),
         "change_kind": Field(str, required=False, choices=("replace", "amend", "handoff")),
         "successor_id": Field(str, required=False, pattern=_ID.pattern)}, mutating=True, effects=("invitation",)),
    "inbox": CommandSpec("Read your pending offers, outgoing proposals, active commitments or history.",
        {"cursor": Field(str, required=False, max_length=32),
         "view": Field(str, required=False, choices=("pending", "outgoing", "commitments", "history"))}),
    "status": CommandSpec("Check your original offer or decision and any retained terms.", {"invitation_id": _ID}),
    "decide": CommandSpec("Accept or decline as recipient, or revoke as inviter. Acceptance commits to "
        "the exact terms. A handoff proposal requires forward before a successor can choose to accept. "
        "The responsible party can negotiate then withdraw after the deadline, or declare withdraw_at_deadline. "
        "No decision grants execution or data access.",
        {"invitation_id": _ID, "terms_hash": Field(str, pattern="[0-9a-f]{64}"),
         "decision": Field(str, choices=("accept", "decline", "revoke", "forward", "negotiate",
                                         "withdraw_at_deadline", "withdraw"))},
        mutating=True, effects=("commitment", "invitation")),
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


def ensure(db, *, invitation_floor=0):
    db.execute("CREATE TABLE IF NOT EXISTS published_contacts (member_id TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS offers (
        sequence INTEGER PRIMARY KEY, invitation_id TEXT UNIQUE NOT NULL, inviter_id TEXT NOT NULL,
        recipient_id TEXT NOT NULL, terms TEXT, terms_hash TEXT NOT NULL, created_ns INTEGER NOT NULL,
        expires_ns INTEGER NOT NULL, evidence_until_ns INTEGER NOT NULL, withdrawal_seconds INTEGER NOT NULL,
        state TEXT NOT NULL, decision_ns INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS offer_inbox ON offers(recipient_id,state,invitation_id)")
    db.execute("CREATE INDEX IF NOT EXISTS offer_expiry ON offers(expires_ns) WHERE state='pending'")
    db.execute("CREATE INDEX IF NOT EXISTS offer_sent ON offers(inviter_id,state,invitation_id)")
    db.execute("CREATE INDEX IF NOT EXISTS proposal_expiry ON offers(expires_ns) WHERE state='proposed'")
    # Older stores have twelve positional offer columns. Keep these intact and
    # give linked proposals their own state so older code cannot accept one.
    db.execute("""CREATE TABLE IF NOT EXISTS offer_details (
        invitation_id TEXT PRIMARY KEY, change_kind TEXT, parent_id TEXT, responsible_id TEXT,
        successor_id TEXT, notice TEXT, notice_ns INTEGER, deadline_ns INTEGER, ended_ns INTEGER,
        replacement_id TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS offer_parent ON offer_details(parent_id)")
    db.execute("CREATE INDEX IF NOT EXISTS withdrawal_due ON offer_details(deadline_ns) "
               "WHERE ended_ns IS NULL AND notice='withdraw_at_deadline'")
    db.execute("CREATE INDEX IF NOT EXISTS terms_expiry ON offers(evidence_until_ns) WHERE terms IS NOT NULL")
    db.execute("""CREATE TABLE IF NOT EXISTS offer_receipts (
        operation_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS closed_contacts (
        actor_id TEXT NOT NULL, peer_id TEXT NOT NULL, PRIMARY KEY(actor_id,peer_id))""")

    # Both invitation types feed one monotonic stream. A separate high-water
    # mark survives deletion, an empty inbox and SQLite rowid renumbering.
    if "source_sequence" not in {row[1] for row in db.execute("PRAGMA table_info(group_invitations)")}:
        db.execute("ALTER TABLE group_invitations ADD COLUMN source_sequence INTEGER")
        db.execute("UPDATE group_invitations SET source_sequence=rowid")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS invitation_number ON group_invitations(source_sequence)")
    db.execute("""CREATE TABLE IF NOT EXISTS invitation_clock (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), last INTEGER NOT NULL)""")
    db.execute("""INSERT INTO invitation_clock VALUES (1, max(?,
        coalesce((SELECT max(source_sequence) FROM group_invitations),0),
        coalesce((SELECT max(sequence) FROM offers),0)))
        ON CONFLICT(singleton) DO UPDATE SET last=max(last,excluded.last)""", (invitation_floor,))


def next_sequence(db):
    changed = db.execute("""UPDATE invitation_clock SET last=last+1
        WHERE singleton=1 AND last<9223372036854775807""")
    if changed.rowcount != 1:
        raise ValueError("Invitation sequence exhausted")
    row = db.execute("SELECT last FROM invitation_clock WHERE singleton=1").fetchone()
    return row[0]


def closed(db, actor, target):
    return db.execute("SELECT 1 FROM closed_contacts WHERE (actor_id=? AND peer_id=?) "
                      "OR (actor_id=? AND peer_id=?)", (actor, target, target, actor)).fetchone() is not None


def expire(db, now, batch):
    """Release a bounded batch. Access deadlines apply even while it drains."""
    pending = db.execute("""UPDATE offers SET state='expired',decision_ns=expires_ns WHERE sequence IN
        (SELECT sequence FROM offers WHERE state IN ('pending','proposed') AND expires_ns<=? ORDER BY expires_ns LIMIT ?)""",
        (now, batch)).rowcount
    terms = db.execute("""UPDATE offers SET terms=NULL WHERE sequence IN
        (SELECT sequence FROM offers WHERE terms IS NOT NULL AND evidence_until_ns<=?
         ORDER BY evidence_until_ns LIMIT ?)""", (now, batch)).rowcount
    due = db.execute("""SELECT invitation_id,deadline_ns FROM offer_details
        WHERE ended_ns IS NULL AND notice='withdraw_at_deadline' AND deadline_ns<=?
        ORDER BY deadline_ns LIMIT ?""", (now, batch)).fetchall()
    for invitation, deadline in due:
        _end(db, invitation, "withdrawn", deadline)
    return pending == batch or terms == batch or len(due) == batch


def _reply(result=None, *, reason=None, status=None):
    return {"status": status or ("rejected" if reason else "known"), "result": result, "reason": reason}


# The original terms and both parties are immutable. Changes have their own
# invitation, cutoff, decision, and receipt. Never expose an earlier party's
# invitation ID, notice or terms to a potential successor.
_SELECT = """SELECT o.*,d.change_kind,d.parent_id,coalesce(d.responsible_id,o.recipient_id) AS responsible_id,
    d.successor_id,d.notice,d.notice_ns,d.deadline_ns,d.ended_ns,d.replacement_id
    FROM offers o LEFT JOIN offer_details d USING(invitation_id) """
_OPEN = ("pending", "proposed")
_SECOND = 10**9
_MAX_NS = 2**63 - 1


def _get(db, invitation):
    return db.execute(_SELECT + "WHERE o.invitation_id=?", (invitation,)).fetchone()


def _current(row, now):
    if row["state"] in _OPEN and now >= row["expires_ns"]:
        return "expired"
    if (row["state"] == "accepted" and row["notice"] == "withdraw_at_deadline"
            and now >= row["deadline_ns"]):
        return "withdrawn"
    return row["state"]


def _view(row, now, *, include_terms=False):
    result = {key: row[key] for key in row.keys() if key not in ("sequence", "terms")}
    if row["change_kind"] == "transfer":
        result.pop("parent_id")
    if include_terms:
        result["terms"] = row["terms"] if now < row["evidence_until_ns"] else None
    result["state"] = _current(row, now)
    if result["state"] == "expired":
        result["decision_ns"] = row["expires_ns"]
    elif result["state"] == "withdrawn" and row["ended_ns"] is None:
        result["ended_ns"] = row["deadline_ns"]
    return result


def _inbox(db, actor, args, now):
    cursor, view = args.get("cursor", ""), args.get("view", "pending")
    if cursor:
        _ID.validate(cursor)
    pending = "o.state IN ('pending','proposed') AND o.expires_ns>:now"
    active = "o.state='accepted' AND (d.notice IS NOT 'withdraw_at_deadline' OR d.deadline_ns>:now)"
    where = {
        "pending": "o.recipient_id=:actor AND " + pending,
        "outgoing": "o.inviter_id=:actor AND " + pending,
        "commitments": "(o.recipient_id=:actor OR o.inviter_id=:actor) AND " + active,
        "history": "(o.recipient_id=:actor OR o.inviter_id=:actor) AND NOT ((" + pending + ") OR (" + active + "))",
    }[view]
    rows = db.execute(_SELECT + "WHERE o.invitation_id>:cursor AND " + where +
                      " ORDER BY o.invitation_id LIMIT 33", {"actor": actor, "cursor": cursor, "now": now})
    items, used = [], 0
    for row in rows:
        item = _view(row, now, include_terms=True)
        used += len(canonical(item))
        if used > 22000 or len(items) == 32:
            return _reply({"invitations": items, "next_cursor": items[-1]["invitation_id"]})
        items.append(item)
    return _reply({"invitations": items, "next_cursor": None})


def _end(db, invitation, state, now, replacement=None):
    # Keep the earlier decision timestamp for attribution of completed work.
    db.execute("UPDATE offers SET state=?,decision_ns=coalesce(decision_ns,?) WHERE invitation_id=?",
               (state, now, invitation))
    db.execute("""INSERT INTO offer_details(invitation_id,ended_ns,replacement_id) VALUES(?,?,?)
        ON CONFLICT(invitation_id) DO UPDATE SET ended_ns=excluded.ended_ns,replacement_id=excluded.replacement_id""",
        (invitation, now, replacement))


def _contactable(chats, db, actor, target):
    return (target != actor and chats._actor(target) and not closed(db, actor, target)
            and target in chats.published_contacts([target]))


def _other(row, actor):
    return row["recipient_id"] if row["inviter_id"] == actor else row["inviter_id"]


def _parent(chats, db, actor, args, now):
    kind, target = args["change_kind"], args["member_id"]
    parent = _get(db, args["parent_id"])
    if (not parent or {actor, target} != {parent["inviter_id"], parent["recipient_id"]}
            or args["parent_terms_hash"] != parent["terms_hash"]):
        return None
    if kind == "replace":
        return parent if _current(parent, now) == "pending" and actor == parent["inviter_id"] else None
    if (_current(parent, now) != "accepted" or (parent["notice"] == "withdraw_at_deadline"
            and args["expires_at_ns"] > parent["deadline_ns"])):
        return None
    if kind == "handoff":
        successor = args["successor_id"]
        if (not _contactable(chats, db, actor, successor) or target == successor
                or closed(db, target, successor)):
            return None
    # One fixed outstanding package per commitment. An expiry backlog cannot
    # block another proposal or allow a second acceptance.
    open_change = db.execute("""SELECT 1 FROM offer_details d JOIN offers o USING(invitation_id)
        WHERE d.parent_id=? AND o.state='proposed' AND o.expires_ns>? LIMIT 1""",
        (parent["invitation_id"], now)).fetchone()
    return None if open_change else parent


def _queue(db, actor, args, op, now, *, kind=None, parent=None):
    invitation = digest(["collaboration", actor, op])[:32]
    state = "proposed" if kind in ("amend", "handoff", "transfer") else "pending"
    db.execute("INSERT INTO offers VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
               (next_sequence(db), invitation, actor, args["member_id"], args["terms"], digest([actor, args]),
                now, args["expires_at_ns"], args["evidence_until_ns"], args["withdrawal_seconds"], state))
    if kind:
        responsible = parent["responsible_id"] if kind in ("handoff", "amend") else args["member_id"]
        db.execute("""INSERT INTO offer_details(invitation_id,change_kind,parent_id,responsible_id,successor_id)
                      VALUES(?,?,?,?,?)""", (invitation, kind, parent["invitation_id"], responsible,
                                            args.get("successor_id")))
        if kind == "replace":
            _end(db, parent["invitation_id"], "superseded", now, invitation)
    return invitation


def _invite(chats, db, actor, args, op, now):
    if not _contactable(chats, db, actor, args["member_id"]):
        return _reply(reason="contact_unavailable")
    terms = args["terms"]
    if (not terms.strip() or "\x00" in terms or len(terms.encode("utf8")) > 8192 or len(canonical(terms)) > 16384
            or not now < args["expires_at_ns"] <= args["evidence_until_ns"]
            or args["expires_at_ns"] + args["withdrawal_seconds"] * _SECOND > _MAX_NS):
        return _reply(reason="invalid_offer_terms")
    kind, parent = args.get("change_kind"), None
    if (("parent_id" in args) != bool(kind) or ("parent_terms_hash" in args) != bool(kind)
            or ("successor_id" in args) != (kind == "handoff")):
        return _reply(reason="invalid_offer_change")
    if kind:
        parent = _parent(chats, db, actor, args, now)
        if parent is None:
            return _reply(reason="offer_change_unavailable")
    if chats._storage_block(db, 65536, 4 if kind else 2):
        return _reply(reason="invitation_not_queued")
    invitation = _queue(db, actor, args, op, now, kind=kind, parent=parent)
    return _reply(_view(_get(db, invitation), now))


def _notice(db, row, actor, decision, now):
    if actor != row["responsible_id"] or _current(row, now) != "accepted":
        return _reply(reason="invitation_access_denied")
    invitation = row["invitation_id"]
    if decision == "withdraw":
        if row["notice"] != "negotiate" or now < row["deadline_ns"]:
            return _reply(reason="withdrawal_not_due")
        _end(db, invitation, "withdrawn", now)
        cutoff = now
    else:
        if row["notice"]:
            return _reply(reason="notice_already_recorded")
        deadline = now + row["withdrawal_seconds"] * _SECOND
        if deadline > _MAX_NS:
            return _reply(reason="withdrawal_deadline_out_of_range")
        db.execute("""INSERT INTO offer_details(invitation_id,notice,notice_ns,deadline_ns)
            VALUES(?,?,?,?) ON CONFLICT(invitation_id) DO UPDATE SET notice=excluded.notice,
            notice_ns=excluded.notice_ns,deadline_ns=excluded.deadline_ns""",
            (invitation, decision, now, deadline))
        cutoff = deadline if decision == "withdraw_at_deadline" else None
    if cutoff:
        # Preserve the exact terms. A longer offer needs fresh agreement.
        db.execute("""UPDATE offers SET state='notice_changed',decision_ns=? WHERE state='proposed'
            AND expires_ns>? AND invitation_id IN (SELECT invitation_id FROM offer_details WHERE parent_id=?)""",
            (now, cutoff, invitation))
    return _reply(_view(_get(db, invitation), now))


def _agree(chats, db, row, actor, decision, op, now):
    kind = row["change_kind"]
    if (decision == "forward") != (kind == "handoff"):
        return _reply(reason="invalid_offer_change")
    if not chats._actor(row["inviter_id"]) or closed(db, row["inviter_id"], actor):
        return _reply(reason="contact_unavailable")
    if row["state"] == "pending":
        return None
    parent = _get(db, row["parent_id"])
    if not parent or _current(parent, now) != "accepted":
        return _reply(reason="offer_change_unavailable")
    responsible = parent["responsible_id"]
    requester = _other(parent, responsible)
    if kind == "handoff":
        successor = row["successor_id"]
        if (not _contactable(chats, db, requester, successor) or closed(db, responsible, successor)):
            return _reply(reason="contact_unavailable")
        # Both original parties approved the same named successor, package and
        # evidence lifetime. Forward only that package, never any original data.
        args = {"member_id": successor, "terms": row["terms"], "expires_at_ns": row["expires_ns"],
                "evidence_until_ns": row["evidence_until_ns"], "withdrawal_seconds": row["withdrawal_seconds"],
                "authorization_id": row["invitation_id"]}
        replacement = _queue(db, requester, args, op, now, kind="transfer", parent=parent)
        _end(db, row["invitation_id"], "forwarded", now, replacement)
        return _reply(_view(_get(db, row["invitation_id"]), now))
    if kind not in ("transfer", "amend"):
        return _reply(reason="invalid_offer_change")
    _end(db, row["parent_id"], "handed_off" if kind == "transfer" else "superseded", now, row["invitation_id"])
    return None


def _offer(chats, db, actor, args, op, now):
    row = _get(db, args["invitation_id"])
    if row is None or actor not in (row["recipient_id"], row["inviter_id"]):
        return _reply(reason="invitation_unavailable")
    if op is None:
        return _reply(_view(row, now, include_terms=True))
    decision = args["decision"]
    if args["terms_hash"] != row["terms_hash"]:
        return _reply(reason="invitation_terms_changed")
    if decision in ("withdraw_at_deadline", "negotiate", "withdraw"):
        return _notice(db, row, actor, decision, now)
    if actor != row["inviter_id" if decision == "revoke" else "recipient_id"]:
        return _reply(reason="invitation_access_denied")
    if _current(row, now) not in _OPEN or row["terms"] is None:
        return _reply(reason="invitation_closed")
    if decision in ("accept", "forward"):
        if reply := _agree(chats, db, row, actor, decision, op, now):
            return reply
    state = {"accept": "accepted", "decline": "declined", "revoke": "revoked"}[decision]
    db.execute("UPDATE offers SET state=?,decision_ns=? WHERE invitation_id=?", (state, now, row["invitation_id"]))
    return _reply(_view(_get(db, row["invitation_id"]), now))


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
        db.execute("UPDATE offers SET state='contact_closed',decision_ns=? WHERE state IN ('pending','proposed') AND expires_ns>? AND "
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
    mutating = action != "lookup" and _COMMANDS[action].mutating
    requires_operation_id = mutating or action == "lookup"
    if requires_operation_id:
        _ID.validate(op)
    elif op is not None:
        raise ValueError("Unexpected collaboration operation")
    with chats._database(snapshot=not mutating) as db:
        now = chats.clock()
        if requires_operation_id:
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
            return _inbox(db, actor, args, now)
        if action == "invite":
            reply = _invite(chats, db, actor, args, op, now)
        elif action in ("contact", "publish"):
            if args["decision"] in ("publish", "reopen") and chats._storage_block(db, 16384):
                return _reply(reason="contact_storage_unavailable")
            reply = (_publish(db, actor, args["decision"]) if action == "publish"
                     else _contact(chats, db, actor, args, now))
        else:
            if action == "decide" and args["decision"] in ("accept", "forward"):
                if reason := chats._storage_block(db, 65536, 4):
                    return _reply(reason=reason)
            reply = _offer(chats, db, actor, args, op, now)
        if mutating and reply["status"] == "known":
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
