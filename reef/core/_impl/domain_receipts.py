"""Recover a lost service acknowledgement from the original local transaction.

The service index can be full, or the process can exit before updating it.
Link the authenticated RPC to the primary journal without persisting any
additional request body. A link is provenance only. Settlement still requires
the matching original receipt and does not send another command.
"""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import json
import re
import sqlite3
import time
from typing import NamedTuple

from reef._foundation import StatusReadDeadline, control_waits, digest
from reef._state_storage import failure_state


class _Origin(NamedTuple):
    operation: str
    actor: str
    action: str
    member: str
    at_ns: int


_origin = ContextVar("lifecycle_origin", default=None)
_admission = ContextVar("lifecycle_admission", default=None)
_RESOURCE_ACTIONS = {"configure_retained": "retained_storage_configure",
                     "observe_retained_release": "retained_storage_release",
                     "restore_admissions": "resource_admissions_restore"}
_HOST_CHANGES = {"human_provision", "human_suspend", "human_resume", "human_reset_password"}


class _Admission:
    def __init__(self, waits, authorize):
        self.waits = waits
        self.authorize = authorize
        self.accepted = False


@contextmanager
def request(actor, action, arguments, *, deadline, authorize):
    # The caller's admission wait covers authorization and the first durable
    # reservation. After that commit, use the owning store's bounded busy wait.
    with ExitStack() as waits:
        waits.enter_context(control_waits(deadline))
        state = _admission.set(_Admission(waits, authorize))
        token = _origin.set(_Origin(arguments.get("operation_id", ""), actor, action,
                                    arguments.get("member_id", ""), time.time_ns()))
        try:
            yield
        finally:
            _origin.reset(token)
            _admission.reset(state)


def admitted(operation):
    """A committed reservation ends admission, including retry of the entire request."""
    origin = _origin.get()
    if origin is None or (operation != origin.operation and not (
            operation is None and origin.action == "birth_submit" and not origin.operation)):
        return
    admission = _admission.get()
    if not admission.accepted:
        admission.accepted = True
        admission.waits.close()


def settling():
    admission = _admission.get()
    return admission is not None and admission.accepted


def authorized():
    admission = _admission.get()
    return admission is None or admission.authorize() is True


def bind_decision(db, operation, fingerprint):
    origin = _origin.get()
    if not origin or not operation or origin.operation != operation or origin.action in _RESOURCE_ACTIONS.values():
        return
    db.execute("""CREATE TABLE IF NOT EXISTS service_decisions (
        operation_id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
        member_id TEXT NOT NULL, at_ns INTEGER NOT NULL, fingerprint TEXT NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO service_decisions VALUES (?,?,?,?,?,?)", (*origin, fingerprint))


def resource_response(operation, action, fingerprint, response):
    origin = _origin.get()
    if origin and origin.operation == operation and _RESOURCE_ACTIONS.get(action) == origin.action:
        return {**response, "service_origin": [*origin, fingerprint]}
    return response


def acknowledgement(operation, reply):
    result = reply.get("result")
    if (not operation or reply.get("status") != "known" or not isinstance(result, dict)
            or result.get("operation_id", operation) != operation
            or result.get("state") in {"running", "unknown", "pending"}):
        return None
    outcome = {"status": "known", "operation_state": "completed"}
    if result.get("action") in {"emergency_stop", "suspend", "isolate"}:
        outcome["control_action"] = result["action"]
    if type(result.get("request_id")) is str and re.fullmatch(r"[0-9a-f]{32}", result["request_id"]):
        outcome["request_id"] = result["request_id"]
    if result.get("effect") in {"governance_recorded", "deletion_authorized", "deletion_scheduled"}:
        outcome.update({key: result[key] for key in ("effect", "deleted", "policy_applied", "authority_changed")
                        if key in result})
    if result.get("state") in {"deferred", "blocked", "executed", "departing", "departed"}:
        outcome["domain_state"] = result["state"]
        if result["state"] == "deferred" and _reason(reply):
            outcome["reason"] = reply["reason"]
    return outcome


def _reason(reply):
    code = reply.get("reason")
    return code if type(code) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code) else None


def _settled(origin, reply):
    # A direct rejection can reflect a replay conflict. Only the original
    # transaction can prove that this particular request was refused.
    if reply.get("status") == "rejected":
        reason = _reason(reply)
        if not reason:
            return
        outcome = {"status": "rejected", "reason": reason}
        request = (reply.get("result") or {}).get("request_id")
        if type(request) is str and re.fullmatch(r"[0-9a-f]{32}", request):
            outcome["request_id"] = request
    else:
        outcome = acknowledgement(origin.operation, reply)
        if not outcome:
            return
    result = {"operation_id": origin.operation, "actor_id": origin.actor, "member_id": origin.member,
              "action": origin.action, "state": "settled", "created_at_ns": origin.at_ns,
              "updated_at_ns": origin.at_ns, "outcome": outcome}
    if outcome["status"] == "rejected":
        result.update(state="refused", reason=outcome["reason"])
    return result


class ReadDeadline(StatusReadDeadline):
    """The status read must leave time for the caller's reply."""


@contextmanager
def read_snapshot(database, deadline, *, control_lock=None):
    """Bound writer contention by elapsed time, including oversleep on virtual hosts."""
    # SQLite's busy timeout counts requested sleeps. A coarse host timer can
    # stretch their sum past the client deadline. Retry only snapshot acquisition.
    while time.monotonic() < deadline:
        with ExitStack() as stack:
            try:
                db = stack.enter_context(database(timeout=0))
                if control_lock is not None:
                    # The service index owns its transaction under the control lock.
                    # Domain stores already open a transaction on entry.
                    if not control_lock.acquire(timeout=max(0, deadline - time.monotonic())):
                        raise ReadDeadline
                    stack.callback(control_lock.release)
                    stack.enter_context(db)
                    db.execute("BEGIN")
                db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            except sqlite3.Error as error:
                remaining = deadline - time.monotonic()
                if failure_state(error) != "busy" or remaining <= 0:
                    raise
            else:
                if time.monotonic() >= deadline:
                    raise ReadDeadline
                yield db
                return
        # Release the connection and control lock before waiting for a writer.
        time.sleep(min(.05, remaining))
    raise ReadDeadline


def _decision(store, operation, deadline):
    if not store.path.exists():
        return
    with read_snapshot(store._database, deadline) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_decisions'").fetchone():
            return
        origin = db.execute("SELECT operation_id,actor,action,member_id,at_ns,fingerprint "
                            "FROM service_decisions WHERE operation_id=?", (operation,)).fetchone()
        if not origin:
            return
        if origin["action"].startswith("birth_"):
            row = db.execute("SELECT response,settled FROM birth_operations WHERE operation_id=? "
                             "AND fingerprint=?", (operation, origin["fingerprint"])).fetchone()
        else:
            row = db.execute("SELECT response FROM operations WHERE operation_id=? AND fingerprint=?",
                             (operation, origin["fingerprint"])).fetchone()
        if not row:
            raise ValueError("Unconfirmed original decision")
        saved = json.loads(row["response"])
        if "settled" in row.keys() and not row["settled"]:
            saved = {"status": "unknown"}
        yield _Origin(operation, origin["actor"], origin["action"], origin["member_id"], origin["at_ns"]), (
            saved["receipt"] if "state_loss_count" in saved else saved)


def _resource(store, operation, deadline):
    with read_snapshot(store._database, deadline) as db:
        row = db.execute("SELECT fingerprint,response FROM receipt_history WHERE operation_id=?",
                         (operation,)).fetchone()
        if not row:
            return
        reply = json.loads(row["response"])
        link = reply.get("service_origin")
        if link is None:
            return
        if type(link) is not list or len(link) != 6 or link[-1] != row["fingerprint"]:
            raise ValueError("Unconfirmed resource operation")
        origin = _Origin(*link[:-1])
        if origin.operation != operation or origin.action not in _RESOURCE_ACTIONS.values():
            raise ValueError("Unconfirmed resource operation")
        yield origin, reply


def _human(store, operation, deadline):
    if not store.path.exists():
        return
    with read_snapshot(store._database, deadline) as db:
        row = db.execute("SELECT * FROM human_operations WHERE operation_id=?", (operation,)).fetchone()
        if not row:
            return
        action = row["action"]
        reply = json.loads(row["response"])
        if action == "human_reset_password":
            if reply.get("status") == "known":
                reply = {"status": "known", "result": {}}
        elif action in _HOST_CHANGES and reply.get("host_confirmed") != digest([operation, action, row["fingerprint"]]):
            # A reservation proves an ID is occupied, even if it does not
            # establish that the host completed this change.
            reply = {"status": "unknown"}
        yield _Origin(operation, row["actor_human_id"], action, "", row["created_at_ns"]), reply


def lookup(core, actor, operation, actions, *, deadline, indexed=None):
    """Share one monotonic wait across the primary journals, including SQLite contention."""
    try:
        return _confirmed(core, actor, operation, actions, indexed, deadline)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # A damaged source cannot establish an unambiguous answer.
        return None


def _confirmed(core, actor, operation, actions, indexed, deadline):
    confirmed = None
    for reader, store in ((_human, core.humans), (_decision, core._decisions), (_resource, core._resources)):
        for origin, reply in reader(store, operation, deadline):
            if actor != origin.actor or origin.action not in actions:
                continue
            if confirmed or (indexed and (
                    indexed.get("actor_id", actor) != origin.actor or indexed["action"] != origin.action
                    or indexed["member_id"] != origin.member)):
                return None
            confirmed = _settled(origin, reply)
            if not confirmed:
                # The host can confirm a change even if the registry update
                # failed. Its one-time result exists only on the live reply.
                if indexed and origin.action in _HOST_CHANGES:
                    confirmed = indexed
                elif not indexed and reply.get("status") == "unknown":
                    # Reservation is positive evidence of admission only. Never
                    # expose a prepared decision, private request or host data.
                    confirmed = {"operation_id": operation, "actor_id": actor, "action": origin.action,
                                 "member_id": origin.member, "state": "unknown",
                                 "created_at_ns": origin.at_ns, "updated_at_ns": origin.at_ns,
                                 "reason": "operation_pending"}
                else:
                    return None
            if indexed and indexed["state"] != confirmed["state"]:
                return None
    return indexed or confirmed
