"""Read-only Core recovery projections under non-waiting capture barriers.

The caller holds Core's configuration lock and the public package capture
barriers. These records are evidence for restricted recovery, not permission to
resume an executor or restore the old account authorization.
"""

from contextlib import contextmanager, ExitStack
import json
import re

from reef._foundation import recovery_read, recovery_rows

from .accounts import identifier
from . import recovery_lifecycle


_LIMIT = 64 * 1024**2
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")
_ACCOUNT = ("owner_human_id", "account_id", "canonical_account_id", "account_ref", "state")
_BINDING = ("member_id", "account_id", "version", "state", "pending_operation_id", "account_ref")
_GRANT = ("operation_id", "member_id", "account_ref", "binding_version", "turn_id", "state", "worker",
    "execution_id", "demand_hash", "request_kind", "route_id", "stop_state", "stop_operation_id",
    "reason", "created_at_ns", "updated_at_ns", "recovering")


def _pick(value, fields):
    if not isinstance(value, dict):
        raise ValueError("Invalid recovery metadata")
    result = {}
    for field in fields:
        if field not in value:
            continue
        item = value[field]
        if field == "reason" and item is not None and (
                type(item) is not str or _REASON.fullmatch(item) is None):
            item = None
        if item is not None and type(item) not in (str, int, bool):
            raise ValueError("Non-scalar recovery metadata")
        result[field] = item
    return result


def _json(value):
    if type(value) is not str or len(value) > _LIMIT:
        raise ValueError("Invalid recovery record")
    result = json.loads(value)
    if type(result) is not dict:
        raise ValueError("Invalid recovery object")
    return result


def _response(value, project):
    result = _pick(value, ("status", "reason"))
    payload = value.get("result")
    result["result"] = None if payload is None else project(payload)
    return result


class _Projection:
    def __init__(self, domain, emit):
        self.emit = None if emit is None else lambda key, row: emit(domain + "." + key, row)

    def rows(self, section, db, query, project=None):
        return recovery_rows(section, _projected(db, query, project), self.emit)


def _projected(db, query, project):
    for row in db.execute(query):
        item = dict(row)
        yield _pick(item, tuple(item)) if project is None else project(item)


def _account_operations(receipts):
    for operation_id, receipt in receipts:
        def result(payload):
            projected = _pick(payload, ("member_id", "operation_id", "state", "reason",
                                        "generation", "previous_generation"))
            for field, names in (("account", _ACCOUNT), ("binding", _BINDING), ("previous_binding", _BINDING)):
                if field in payload:
                    projected[field] = _pick(payload[field], names)
            if "intent" in payload:
                intent = payload["intent"]
                projected["intent"] = {**_pick(intent, ("generation", "connection_id", "brain_operation_id")),
                                       "previous": _pick(intent["previous"], _BINDING)}
            return projected
        response = _response(receipt["response"], result)
        projected = response["result"] or {}
        identities = [projected[key]["member_id"] for key in ("binding", "previous_binding")
                      if key in projected]
        if "intent" in projected:
            identities.append(projected["intent"]["previous"]["member_id"])
        owners = {identifier(member) for member in identities}
        if len(owners) > 1 or owners and projected.get("member_id", next(iter(owners))) not in owners:
            raise ValueError("Conflicting account receipt attribution")
        operation = {"operation_id": operation_id, "fingerprint": receipt["hash"], "response": response}
        if owners:
            operation["member_id"] = owners.pop()
        yield operation


def _accounts(core, projection):
    value = core._accounts.read()
    def collect(key, fields):
        rows = (_pick(item, fields) for _, item in sorted(value[key].items()))
        return recovery_rows(key, rows, projection.emit)

    return {"state": "captured", "accounts": collect("accounts", _ACCOUNT),
            "bindings": collect("bindings", _BINDING),
            "operations": recovery_rows("operations", _account_operations(core._accounts.operations(value)), projection.emit)}


def _wake(value):
    return _pick(value, ("operation_id", "member_id", "state", "reason"))


def _chat_result(value):
    result = _pick(value, ("operation_id", "actor_id", "author_id", "conversation_id", "message_id",
        "invitation_id", "member_id", "owner_id", "recipient_id", "inviter_id", "kind", "state",
        "reason", "version", "membership_id", "membership_generation", "generation", "role",
        "created_ns", "joined_ns", "accepted_ns", "expires_ns", "decision_ns", "logical_bytes",
        "created", "expired", "recipient_count", "wake_count", "author_retained",
        "payload_retention_seconds", "receipt_minimum_seconds"))
    for field, project in (("recipients", lambda item: _pick(item, ("member_id", "retention", "reason"))),
                           ("wakes", _wake)):
        if field in value:
            if type(value[field]) is not list:
                raise ValueError("Invalid conversation receipt")
            result[field] = [project(item) for item in value[field]]
    if "wake" in value:
        result["wake"] = _wake(value["wake"])
    return result


def _conversations(db, projection):
    def collect(section, query, project=None):
        return projection.rows(section, db, query, project)

    settings = db.execute("SELECT value FROM settings WHERE singleton=1").fetchone()
    if settings is None:
        raise ValueError("Conversation recovery settings unavailable")
    def operation(row):
        return {**_pick(row, ("operation_id", "actor", "kind", "fingerprint", "created_ns")),
                "member_id": identifier(row["actor"]),
                "response": _response(_json(row["response"]), _chat_result)}
    def wake(row):
        result = _pick(row, ("message_id", "send_operation_id", "target_id", "operation_id",
                            "state", "reason", "updated_ns"))
        if row["target_id"] is not None:
            result["member_id"] = identifier(row["target_id"])
        return result
    social = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_delivery'").fetchone():
        social["group_delivery"] = collect("group_delivery", "SELECT send_operation_id,member_id,retention,reason "
            "FROM group_delivery WHERE retention IS NOT NULL ORDER BY send_operation_id,member_id")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='offers'").fetchone():
        social["peer_chats"] = collect("peer_chats", "SELECT conversation_id,first_id,second_id,created_ns,"
            "first_allows,second_allows FROM peer_chats ORDER BY conversation_id")
        columns = ("sequence,invitation_id,inviter_id,recipient_id,terms_hash,created_ns,expires_ns,"
                   "evidence_until_ns,withdrawal_seconds,state,decision_ns")
        source = "offers"
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='offer_details'").fetchone():
            columns += (",change_kind,parent_id,responsible_id,successor_id,notice,notice_ns,"
                        "deadline_ns,ended_ns,replacement_id")
            source += " LEFT JOIN offer_details USING(invitation_id)"
        social["offers"] = collect("offers", f"SELECT {columns} FROM {source} ORDER BY sequence")
        social["offer_receipts"] = collect("offer_receipts", "SELECT operation_id,actor_id,fingerprint FROM offer_receipts "
            "ORDER BY operation_id")
        social["closed_contacts"] = collect("closed_contacts", "SELECT actor_id,peer_id FROM closed_contacts ORDER BY actor_id,peer_id")
        social["published_contacts"] = collect("published_contacts", "SELECT member_id FROM published_contacts ORDER BY member_id")
    custody = _pick(_json(settings[0]), ("version", "human_id", "history_bytes",
        "physical_bytes", "headroom_bytes", "control_bytes", "max_receipts"))
    sections = {**social,
        "private": collect("private", "SELECT conversation_id,human_id,member_id,created_ns "
                               "FROM conversations ORDER BY conversation_id"),
        "groups": collect("groups", "SELECT conversation_id,owner_id,created_ns,state,version "
                              "FROM groups ORDER BY conversation_id"),
        "memberships": collect("memberships", "SELECT conversation_id,member_id,generation,membership_id,role,"
            "joined_ns,joined_sequence,left_ns FROM group_members ORDER BY conversation_id,member_id,generation"),
        "invitations": collect("invitations", "SELECT invitation_id,conversation_id,inviter_id,recipient_id,"
            "created_ns,expires_ns,state,decision_ns FROM group_invitations ORDER BY invitation_id"),
        "operations": collect("operations", "SELECT operation_id,actor,kind,fingerprint,response,created_ns "
                                  "FROM receipts ORDER BY operation_id", operation),
        "wakes": collect("wakes", "SELECT message_id,send_operation_id,target_id,operation_id,state,reason,"
                             "updated_ns FROM wakes ORDER BY message_id,target_id", wake)}
    return {"state": "captured", "settings": custody, **sections}


def _policy(value):
    result = _pick(value, ("not_before_ns", "wake_at_ns"))
    kinds = value.get("wake_on")
    if (type(kinds) is not list or len(kinds) > 3
            or any(type(kind) is not str or kind not in {"message", "invitation", "resource"} for kind in kinds)):
        raise ValueError("Invalid recovery wake policy")
    result["wake_on"] = list(kinds)
    return result


def _source(value):
    return _pick(value, ("kind", "source_id", "version", "sequence", "expires_ns",
                         "conversation_id", "membership_id"))


def _autonomy(db, projection):
    from .autonomy import attempt_source, configuration_response

    def policy(row):
        return {**_pick(row, ("member_id", "version", "adopted_ns", "updated_ns", "reason")),
                "policy": _policy(_json(row["policy"]))}
    def response(payload):
        result = _pick(payload, ("member_id", "operation_id", "version", "adopted_at_ns", "state", "reason"))
        if "policy" in payload:
            result["policy"] = _policy(payload["policy"])
        return result
    def operation(row):
        result = _pick(row, ("operation_id", "member_id", "kind", "fingerprint", "policy_version",
                            "state", "reason", "created_ns", "updated_ns"))
        result["source"] = None if row["source"] is None else _source(attempt_source(row))
        result["response"] = None if row["response"] is None else _response(configuration_response(row), response)
        return result
    def stream(row):
        return {**_pick(row, ("member_id", "kind", "watermark", "last_version", "ready_ns")),
                "source": None if row["source"] is None else _source(_json(row["source"]))}
    settings = db.execute("SELECT value FROM settings").fetchone()
    if settings is None:
        raise ValueError("Autonomy recovery settings unavailable")
    return {"state": "captured", "settings": _pick(_json(settings[0]),
                ("version", "max_members", "max_receipts", "physical_bytes", "headroom_bytes")),
        "policies": projection.rows("policies", db, "SELECT member_id,version,policy,adopted_ns,updated_ns,reason "
                                "FROM policies ORDER BY member_id", policy),
        "streams": projection.rows("streams", db, "SELECT * FROM streams ORDER BY member_id,kind", stream),
        "operations": projection.rows("operations", db, "SELECT operation_id,member_id,kind,fingerprint,policy_version,"
            "source,response,state,reason,created_ns,updated_ns FROM operations ORDER BY operation_id", operation)}


def _resource_result(value):
    result = _pick(value, _GRANT + ("dispatch_id", "admitted", "revision", "request_hash"))
    if "grant" in value:
        result["grant"] = None if value["grant"] is None else _pick(value["grant"], _GRANT)
    if "supply" in value:
        result["supply"] = _pick(value["supply"], ("worker_slots", "reserve_slots", "observed_at_ns"))
    if "decision" in value:
        result["decision"] = _pick(value["decision"], ("state", "reason", "observed_at_ns"))
    return result


def _receipt_source(db):
    # Old service stores may not have been opened by the upgraded owner yet.
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        return "receipts"
    from . import ledger_archive
    if not ledger_archive.verify(db):
        raise ValueError("Unverified receipt archive")
    return "receipt_history"


def _resources(db, projection):
    settings = {}
    for row in db.execute("SELECT key,value FROM settings WHERE key IN "
                          "('revision','supply','supply_revision','admission_closed') ORDER BY key"):
        if row["key"] == "supply":
            settings["supply"] = _pick(_json(row["value"]), ("worker_slots", "reserve_slots", "observed_at_ns"))
        else:
            settings.update(_pick({row["key"]: json.loads(row["value"])}, (row["key"],)))
    def operation(row):
        return {**_pick(row, ("operation_id", "fingerprint")),
                "response": _response(_json(row["response"]), _resource_result)}
    def dispatch(row):
        # The grant is the durable owner, including after unknown/termination.
        # A LEFT JOIN makes missing attribution fail instead of omitting work.
        return {**_pick(row, ("operation_id", "dispatch_id", "kind", "state")),
                "member_id": identifier(row["member_id"])}
    return {"state": "captured", "settings": settings,
        "retained_obligations": projection.rows("retained_obligations", db,
            "SELECT kind,reference,occupied_bytes,state,updated_at_ns FROM retained_obligations ORDER BY kind,reference"),
        "grants": projection.rows("grants", db, "SELECT data FROM grants ORDER BY operation_id",
                              lambda row: _pick(_json(row["data"]), _GRANT)),
        "dispatches": projection.rows("dispatches", db, "SELECT d.operation_id,d.dispatch_id,d.kind,d.state,g.member_id "
            "FROM dispatches d LEFT JOIN grants g ON g.operation_id=d.operation_id "
            "ORDER BY d.operation_id,d.dispatch_id", dispatch),
        "operations": projection.rows("operations", db, f"SELECT operation_id,fingerprint,response FROM {_receipt_source(db)} "
                                  "ORDER BY operation_id", operation),
        "rotation": projection.rows("rotation", db, "SELECT * FROM rotation ORDER BY member_id",
            lambda row: _pick(row, ("member_id", "last_granted", "bypasses", "waiting_since",
                                    "last_review", "deferrals", "policy_version", "retry_ns", "recheck")))}


def _service(db, projection):
    from .control_storage import receipt_outcome

    def operation(row):
        value = receipt_outcome(_json(row["outcome"]))
        outcome = _pick(value, ("status", "reason", "operation_state", "brain_state", "generation",
            "turn_id", "identity_state", "habitat_state", "target_operation_id", "details_expired"))
        if "account_binding" in value:
            outcome["account_binding"] = _pick(value["account_binding"], _BINDING)
        return {**_pick(row, ("operation_id", "request_hash", "action", "member_id", "state",
                             "created_ns", "updated_ns")), "outcome": outcome}
    return {"state": "captured", "operations": projection.rows("operations", db,
        "SELECT operation_id,request_hash,action,member_id,state,created_ns,updated_ns,outcome "
        f"FROM {_receipt_source(db)} ORDER BY operation_id", operation)}


@contextmanager
def capture_sources(core, *, emit=None, defer=False):
    """Hold every enabled Core store until the caller finishes its whole cut.

    No lazy store constructor, pruning read, provider operation or scheduler is
    invoked. A busy source raises immediately and releases earlier barriers.
    Missing optional directories are reported; missing files inside an existing
    store are errors, never silently treated as an unconfigured store.
    """
    paths = {"conversations": "conversations/messages.sqlite3",
             "autonomy": "autonomy/opportunities.sqlite3",
             "resources": "resources/ledger.sqlite3", "service": "service/receipts.sqlite3"}
    with ExitStack() as locks:
        databases = {}
        for name, relative in paths.items():
            path = core.root / relative
            enabled = getattr(core, "_" + name, None) is not None
            if not enabled and not path.parent.exists() and not path.parent.is_symlink():
                continue
            databases[name] = locks.enter_context(recovery_read(path))

        # A missing lazy registry stays absent. Once opened, losing that
        # registry is a capture failure rather than a new empty profile.
        for name, store in (("humans", core.humans), ("lifecycle", core._decisions)):
            opened = store._ready or (name == "lifecycle" and store.births._ready)
            if opened or store.path.exists() or store.path.is_symlink() or (
                    name == "lifecycle" and store.path.parent.exists()):
                databases[name] = locks.enter_context(recovery_read(store.path))

        def collect():
            result = {"version": 1, "accounts": _accounts(core, _Projection("accounts", emit))}
            project = {"conversations": _conversations, "autonomy": _autonomy,
                       "resources": _resources, "service": _service}
            for name in paths:
                db = databases.get(name)
                result[name] = ({"state": "not_enabled"} if db is None else
                                project[name](db, _Projection(name, emit)))
            for name, tables in (("humans", recovery_lifecycle.HUMANS), ("lifecycle", recovery_lifecycle.LIFECYCLE)):
                db = databases.get(name)
                result[name] = ({"state": "not_enabled"} if db is None else
                                recovery_lifecycle.collect(db, tables, _Projection(name, emit).emit))
            return result

        yield collect if defer else collect()
