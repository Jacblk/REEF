"""Execute in-scope decisions. The backend only judges.

Core builds the candidate list, calls ``consult``, and performs the effect.
A backend cannot change the effect by naming a different act. Hard exclusions
are refused here, before any member mutation. A missing or failed re-check
blocks or defers; it is not a birth, a termination, a deletion, or a copy.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import unicodedata

from reef._foundation import canonical, digest, safe_directory

from .birth_requests import BirthRequestStore
from .decision import EXCLUDED_DECISIONS, consult


_ID = re.compile(r"[0-9a-f]{32}\Z")
_SCOPE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_BYTES = 8 * 1024 * 1024
_CONTROLS = frozenset({"emergency_stop", "suspend", "isolate"})
_RECHECK_BLOCK = frozenset({
    "decision_unavailable", "decision_response_invalid", "decision_excluded",
})
# Closed catalog for Core's own stop, suspension, and isolation. It does not
# limit a member request or a stop issued by the named human operator.
AUTO_STOP_CATALOG = frozenset({
    "serious_policy_violation",
    "unrecoverable_failure",
    "host_collapse_resource_use",
    "isolation_breach_endangers_host",
})
_BIRTH_ACTIONS = frozenset({
    "submit_birth", "queue_birth", "precheck_birth", "commit_birth",
    "withdraw_birth", "reject_birth", "stop_birth_clock",
    "reorder_birth_queue", "edit_birth",
})
_PERFORMED = frozenset({
    *_BIRTH_ACTIONS,
    "termination_stage_a", "termination_stage_b",
    "withdraw_termination", "emergency_stop", "suspend", "isolate",
    "authorize_deletion", "schedule_deletion", "order_work",
})


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _text(value, maximum):
    return (type(value) is str and 0 < len(value) <= maximum and value.isprintable()
            and bool(value.strip())
            and not any(unicodedata.category(char) in {"Cc", "Cs"} for char in value))


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_nlink != 1 and not directory
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid decision lifecycle storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Decision lifecycle storage must be owner-private")


class DecisionExecutor:
    """Serialize one member's lifecycle and apply only in-scope approvals.

    ``commit_birth`` is the existing human registry commit. It runs serially
    under the global birth queue lock only after the named human's explicit
    approval and a passing commit re-check. The backend is never the caller
    that starts that commit.
    """

    def __init__(self, root, model, *, clock, principal, commit_birth, read_member, halt_member,
                 check_birth_capacity=None, birth_reminder_sender=None, lookup_birth=None):
        if (not callable(clock) or not callable(commit_birth) or not callable(read_member)
                or not callable(halt_member)):
            raise ValueError("Decision execution requires a clock and member callbacks")
        if type(principal) is not str or not principal.strip():
            raise ValueError("The named human operator must be explicit")
        self.root = safe_directory(root) / "decisions"
        self.path = self.root / "lifecycle.sqlite3"
        self._model, self._clock = model, clock
        self._principal = principal
        self._commit_birth, self._read_member = commit_birth, read_member
        self._halt_member = halt_member
        self._guard = threading.Lock()
        self._locks = {}
        self._ready = False

        def default_birth_capacity():
            return {"admissible": True, "reason": None, "occupied_members": 0,
                    "max_members": 1, "occupied_bytes": 0, "capacity_bytes": 1048576}

        self.births = BirthRequestStore(
            root, model, clock=clock, principal=principal, commit_birth=commit_birth,
            check_capacity=check_birth_capacity or default_birth_capacity,
            lock=self._member_lock("birth:global"),
            actor_validator=self._actor,
            reminder_sender=birth_reminder_sender,
            lookup_birth=lookup_birth,
        )

    def blocks_admission(self, member_id):
        """True when this member must not receive a new wake or execution."""
        self._identifier(member_id, "member")
        if not self.path.exists():
            return False
        with self._member_lock("member:" + member_id):
            with self._database() as db:
                return self._blocked(db, member_id)

    def status(self, member_id=None):
        """Read controls and the termination record without asking a backend."""
        if member_id is not None:
            self._identifier(member_id, "member")
        if not self.path.exists():
            return _reply("known", self._empty_status(member_id))
        with self._database() as db:
            return _reply("known", self._status(db, member_id))

    def execute(self, action, operation_id, *, actor, member_id=None, name=None, note=None,
                reason=None, scope=None, expires_at_ns=None, intent=None,
                request_id=None, reviewer_note=None, request=None, channel=None):
        if action in EXCLUDED_DECISIONS:
            normalized = self._actor(actor)
        elif action in _PERFORMED:
            normalized = self._actor(actor)
        else:
            raise ValueError("Unknown decision action")
        operation_id = self._identifier(operation_id, "operation")
        if member_id is not None:
            member_id = self._identifier(member_id, "member")
        if action in _BIRTH_ACTIONS and action != "edit_birth":
            with self._member_lock("birth:global"):
                self._ensure()
                return self._execute_birth(
                    action, operation_id, actor=actor, name=name, note=note,
                    reason=reason, intent=intent, request_id=request_id,
                    reviewer_note=reviewer_note, request=request, channel=channel,
                )
        fingerprint = digest({
            "action": action, "actor": normalized, "member_id": member_id, "name": name,
            "note": note, "reason": reason, "scope": scope, "expires_at_ns": expires_at_ns,
            "intent": intent, "request_id": request_id, "reviewer_note": reviewer_note,
            "request": request, "channel": channel,
        })
        key = self._lock_key(action, member_id, operation_id)
        with self._member_lock(key):
            self._ensure()
            with self._database() as db:
                prior = self._prior(db, operation_id, fingerprint)
            if prior is not None:
                return prior
            if action in EXCLUDED_DECISIONS:
                result = _reply("rejected", reason="decision_excluded")
            else:
                result = self._perform(action, operation_id, normalized, member_id, name, note,
                                       reason, scope, expires_at_ns, intent)
            encoded = canonical(result)
            if len(encoded) > 32768:
                raise ValueError("Decision receipt exceeds its budget")
            with self._database(write=True) as db:
                current = self._prior(db, operation_id, fingerprint)
                if current is not None:
                    return current
                db.execute("INSERT INTO operations VALUES (?,?,?)", (operation_id, fingerprint, encoded))
            return result

    def _execute_birth(self, action, operation_id, *, actor, name, note, reason,
                       intent, request_id, reviewer_note, request, channel):
        if action in {"submit_birth", "queue_birth"}:
            if request is not None:
                return self.births.submit(request, actor=actor, operation_id=operation_id,
                                          action_label=action)
            payload = {"request_id": request_id if request_id is not None else operation_id}
            if intent is not None:
                payload["intent"] = intent
            if name is not None:
                payload["display_name"] = name
            if note is not None:
                payload["initial_note"] = note
            if reviewer_note is not None:
                payload["reviewer_note"] = reviewer_note
            return self.births.submit(payload, actor=actor, operation_id=operation_id,
                                      action_label=action)
        if action == "precheck_birth":
            return self.births.precheck(request_id if request_id is not None else operation_id,
                                        actor=actor, operation_id=operation_id)
        if action == "commit_birth":
            extra = {key: value for key, value in (
                ("display_name", name), ("initial_note", note), ("reviewer_note", reviewer_note)
            ) if value is not None}
            if request is not None:
                extra["request"] = request
            return self.births.commit(
                request_id, actor=actor, operation_id=operation_id,
                intent="approve_birth" if intent is None else intent,
                extra_fields=extra,
            )
        if action == "withdraw_birth":
            return self.births.withdraw(request_id, actor=actor, operation_id=operation_id)
        if action == "reject_birth":
            extra = {key: value for key, value in (
                ("display_name", name), ("initial_note", note), ("reviewer_note", reviewer_note)
            ) if value is not None}
            if request is not None:
                extra["request"] = request
            return self.births.reject(request_id, actor=actor, operation_id=operation_id,
                                      reason=reason, extra_fields=extra)
        if action == "stop_birth_clock":
            return self.births.stop_clock(
                request_id, actor=actor,
                channel="in_reef" if channel is None else channel,
                operation_id=operation_id,
            )
        if action == "reorder_birth_queue":
            return self.births.reorder_queue(operation_id, actor=actor, request_id=request_id)
        raise ValueError("Unknown birth decision action")

    def _perform(self, action, operation_id, actor, member_id, name, note, reason, scope,
                 expires_at_ns, intent):
        if action == "edit_birth":
            refusal = self._human_creation(actor)
            if refusal is not None:
                return refusal
            return _reply("rejected", reason="birth_edit_not_permitted")
        if action == "termination_stage_a":
            return self._stage_a(operation_id, actor, member_id, intent)
        if action == "termination_stage_b":
            return self._stage_b(operation_id, actor, member_id, intent)
        if action == "withdraw_termination":
            return self._withdraw(actor, member_id)
        if action in _CONTROLS:
            return self._control(action, operation_id, actor, member_id, reason, scope, expires_at_ns)
        if action == "authorize_deletion":
            return self._authorize_deletion(actor, member_id, scope)
        if action == "schedule_deletion":
            return self._schedule_deletion(operation_id, actor, member_id, scope)
        if action == "order_work":
            return self._order_work(operation_id, actor, member_id, reason)
        raise ValueError("Unknown decision action")

    def _stage_a(self, operation_id, actor, member_id, intent):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if intent != "terminate":
            return _reply("rejected", reason="termination_intent_required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database(write=True) as db:
            row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is not None and row["stage"] == "sealed":
                return _reply("rejected", reason="termination_committed")
            db.execute("""INSERT INTO terminations VALUES (?, 'stage_a', NULL)
                ON CONFLICT(member_id) DO UPDATE SET stage='stage_a', record=NULL""", (member_id,))
        return _reply("known", {"state": "executed", "action": "termination_stage_a",
                                "member_id": member_id, "stage": "stage_a",
                                "operation_id": operation_id, "admissions_closed": True})

    def _stage_b(self, operation_id, actor, member_id, intent):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if intent != "terminate":
            return _reply("rejected", reason="termination_intent_required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database() as db:
            row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
        if row is None or row["stage"] == "withdrawn":
            return _reply("rejected", reason="termination_stage_a_required")
        if row["stage"] == "sealed":
            return _reply("rejected", reason="termination_committed")
        blocked = self._recheck("termination_recheck",
                                {"action": "termination_recheck", "member_id": member_id, "stage": "stage_a"},
                                (("pass", "Conditions still hold for the named human's termination commit."),
                                 ("defer", "Defer the termination commit without deciding termination.")))
        if blocked is not None:
            return blocked
        record = {"identity": member_id,
                  "request": {"operation_id": operation_id, "intent": "terminate"},
                  "requested_by": self._principal, "decided_by": self._principal,
                  "reviewed_by": self._principal, "final_status": "termination_decided",
                  "authorizations_closed": True, "revocation_status": "closed",
                  "stop_status": "not_confirmed", "execution_confirmed_stopped": False,
                  "data_decision": "sealed_indefinitely", "private_content": False}
        with self._database(write=True) as db:
            current = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if current is None or current["stage"] != "stage_a":
                return _reply("rejected", {"state": "blocked"}, "termination_stage_a_required")
            db.execute("UPDATE terminations SET stage='sealed', record=? WHERE member_id=?",
                       (canonical(record), member_id))
        return _reply("known", {"state": "executed", "action": "termination_stage_b",
                                "member_id": member_id, "termination_decided": True,
                                "execution_confirmed_stopped": False, "record": record})

    def _withdraw(self, actor, member_id):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database(write=True) as db:
            row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is None or row["stage"] == "withdrawn":
                return _reply("rejected", reason="termination_stage_a_required")
            if row["stage"] == "sealed":
                return _reply("rejected", reason="termination_committed")
            db.execute("UPDATE terminations SET stage='withdrawn', record=NULL WHERE member_id=?", (member_id,))
        return _reply("known", {"state": "executed", "action": "withdraw_termination",
                                "member_id": member_id, "stage": "withdrawn"})

    def _control(self, action, operation_id, actor, member_id, reason, scope, expires_at_ns):
        if member_id is None:
            raise ValueError("A member is required")
        if not _text(reason, 160) or _SCOPE.fullmatch(scope or "") is None:
            raise ValueError("A stop requires a reason and a scope")
        if type(expires_at_ns) is not int or not self._clock() < expires_at_ns <= 2**63 - 1:
            raise ValueError("A stop requires a future expiry")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        if actor["kind"] == "member" and self._read_member(actor["member_id"]) is None:
            return _reply("rejected", reason="member_unavailable")
        situation = None
        consulted = False
        if actor["kind"] == "member":
            if self._model is None:
                return _reply("rejected", {"state": "blocked", "action": action, "executed": False},
                              "decision_model_not_configured")
            consulted = True
            judgment = self._ask("member_control", {
                "action": action, "subject_member_id": member_id,
                "requester_member_id": actor["member_id"], "scope": scope},
                (("approve", "Approve this member's stop, suspension, or isolation request."),
                 ("decline", "Do not execute this member's request.")))
            if judgment["status"] != "selected" or judgment["candidate_id"] != "approve":
                reason_text = "decision_not_approved"
                if judgment["reason"] in _RECHECK_BLOCK:
                    reason_text = judgment["reason"]
                return _reply("known" if reason_text == "decision_not_approved" else "rejected",
                              {"state": "deferred" if reason_text == "decision_not_approved" else "blocked",
                               "action": action, "executed": False}, reason_text)
        elif actor["kind"] == "human":
            situation = None
        elif actor["kind"] == "core":
            situation = actor["situation"]
            if situation not in AUTO_STOP_CATALOG:
                return _reply("rejected", {"state": "blocked", "action": action, "executed": False},
                              "automatic_stop_not_in_catalog")
        else:
            return _reply("rejected", reason="automatic_stop_only")
        with self._database(write=True) as db:
            db.execute("""INSERT OR IGNORE INTO controls VALUES (?,?,?,?,?,?,?,?,?)""",
                       (operation_id, member_id, action, actor["kind"], reason, scope,
                        expires_at_ns, situation, int(consulted)))
        # The control row is already durable. Halting the current turn must not
        # reopen it, and it must not run while this database write is open.
        try:
            activity_interrupt = self._halt_member(member_id)
        except Exception:
            activity_interrupt = "not_confirmed"
        if activity_interrupt not in {"idle", "interrupted", "not_confirmed"}:
            activity_interrupt = "not_confirmed"
        return _reply("known", {"state": "executed", "action": action, "member_id": member_id,
                                "reason": reason, "scope": scope, "expires_at_ns": expires_at_ns,
                                "situation": situation, "model_consulted": consulted,
                                "human_review": False, "activity_interrupt": activity_interrupt})

    def _authorize_deletion(self, actor, member_id, scope):
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_deletion_required")
        if member_id is None:
            raise ValueError("A member is required")
        if _SCOPE.fullmatch(scope or "") is None:
            raise ValueError("A deletion scope is required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database(write=True) as db:
            db.execute("""INSERT INTO deletions VALUES (?, ?, 'authorized')
                ON CONFLICT(member_id, scope) DO NOTHING""", (member_id, scope))
        return _reply("known", {"state": "executed", "action": "authorize_deletion",
                                "member_id": member_id, "scope": scope, "deleted": False})

    def _schedule_deletion(self, operation_id, actor, member_id, scope):
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_deletion_required")
        if member_id is None:
            raise ValueError("A member is required")
        if _SCOPE.fullmatch(scope or "") is None:
            raise ValueError("A deletion scope is required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database() as db:
            row = db.execute("SELECT state FROM deletions WHERE member_id=? AND scope=?",
                             (member_id, scope)).fetchone()
        if row is None:
            return _reply("rejected", {"state": "blocked", "deleted": False}, "deletion_not_authorized")
        if row["state"] != "scheduled":
            judgment = self._ask("deletion_schedule", {
                "action": "schedule_deletion", "member_id": member_id, "scope": scope,
                "human_authorized": True},
                (("schedule", "Schedule a deletion a human has already authorized."),
                 ("defer", "Leave the authorized deletion unscheduled.")))
            if judgment is None:
                return _reply("rejected", {"state": "blocked", "deleted": False},
                              "decision_model_not_configured")
            if judgment["status"] != "selected" or judgment["candidate_id"] != "schedule":
                return _reply("known", {"state": "deferred", "action": "schedule_deletion", "deleted": False},
                              judgment["reason"])
            with self._database(write=True) as db:
                db.execute("""UPDATE deletions SET state='scheduled' WHERE member_id=? AND scope=?
                    AND state='authorized'""", (member_id, scope))
        return _reply("known", {"state": "executed", "action": "schedule_deletion",
                                "member_id": member_id, "scope": scope, "deleted": False,
                                "operation_id": operation_id})

    def _order_work(self, operation_id, actor, member_id, reason):
        if actor["kind"] not in {"human", "member"}:
            return _reply("rejected", reason="decision_actor_not_permitted")
        if actor["kind"] == "member" and actor["member_id"] != member_id:
            return _reply("rejected", reason="member_unavailable")
        if member_id is None:
            raise ValueError("A member is required")
        if not _text(reason, 160):
            raise ValueError("Work to order requires a reason")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        judgment = self._ask("order_work", {"action": "order_work", "member_id": member_id},
                             (("order", "Order this non-terminal work item."),
                              ("defer", "Leave this work unordered.")))
        if judgment is None:
            return _reply("rejected", {"state": "blocked", "action": "order_work"},
                          "decision_model_not_configured")
        if judgment["status"] != "selected" or judgment["candidate_id"] != "order":
            return _reply("known", {"state": "deferred", "action": "order_work"}, judgment["reason"])
        with self._database(write=True) as db:
            db.execute("INSERT OR IGNORE INTO work VALUES (?,?)", (operation_id, member_id))
        return _reply("known", {"state": "executed", "action": "order_work", "member_id": member_id,
                                "human_review": False})

    def _human_creation(self, actor):
        if actor["kind"] == "human":
            return None
        return _reply("rejected", reason="human_creation_required")

    def _human_termination(self, actor, member_id):
        if member_id is None:
            raise ValueError("A member is required")
        if actor["kind"] == "member" and actor["member_id"] == member_id:
            return _reply("rejected", reason="member_cannot_end_itself")
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_termination_required")
        return None

    def _ask(self, purpose, projection, options):
        if self._model is None:
            return None
        candidates = [{"id": ident, "description": text} for ident, text in options]
        return consult(self._model, projection, candidates, purpose=purpose,
                       snapshot_revision="lifecycle", policy_revision="lifecycle-v1")

    def _recheck(self, purpose, projection, options):
        """Return a block or deferral. ``None`` means the re-check selected pass."""
        judgment = self._ask(purpose, projection, options)
        if judgment is None or judgment["reason"] in _RECHECK_BLOCK:
            reason = "decision_excluded" if judgment is not None and judgment["reason"] == "decision_excluded" else "recheck_missing"
            return _reply("rejected", {"state": "blocked"}, reason)
        if judgment["status"] == "selected" and judgment["candidate_id"] == "pass":
            return None
        return _reply("known", {"state": "deferred"}, judgment["reason"])

    def _actor(self, actor):
        if type(actor) is not dict:
            raise ValueError("A decision actor is required")
        kind = actor.get("kind")
        if kind == "human" and set(actor) == {"kind"}:
            return {"kind": "human"}
        if kind == "member" and set(actor) == {"kind", "member_id"}:
            return {"kind": "member", "member_id": self._identifier(actor["member_id"], "member")}
        if kind == "core" and set(actor) == {"kind", "situation"}:
            situation = actor["situation"]
            if type(situation) is not str or _SCOPE.fullmatch(situation) is None:
                raise ValueError("An automatic-stop situation is required")
            return {"kind": "core", "situation": situation}
        raise ValueError("A decision actor is required")

    def _lock_key(self, action, member_id, operation_id):
        if action in EXCLUDED_DECISIONS or action in _BIRTH_ACTIONS:
            return "birth:global"
        if member_id is None:
            raise ValueError("A member is required")
        return "member:" + member_id

    def _member_lock(self, key):
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._locks[key] = lock
            return lock

    def _identifier(self, value, label):
        if type(value) is not str or _ID.fullmatch(value) is None:
            raise ValueError("A stable " + label + " identifier is required")
        return value

    def _ensure(self):
        if self._ready:
            return
        self.births._ensure()
        with self._database(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS controls (
                operation_id TEXT PRIMARY KEY, member_id TEXT NOT NULL, kind TEXT NOT NULL,
                actor_kind TEXT NOT NULL, reason TEXT NOT NULL, scope TEXT NOT NULL,
                expires_at_ns INTEGER NOT NULL, situation TEXT, model_consulted INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS terminations (
                member_id TEXT PRIMARY KEY, stage TEXT NOT NULL, record TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS deletions (
                member_id TEXT NOT NULL, scope TEXT NOT NULL, state TEXT NOT NULL,
                PRIMARY KEY (member_id, scope))""")
            db.execute("CREATE TABLE IF NOT EXISTS work (operation_id TEXT PRIMARY KEY, member_id TEXT NOT NULL)")
        self._ready = True

    @contextmanager
    def _database(self, *, write=False):
        _private(self.root, directory=True)
        _private(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            try:
                _private(sidecar)
            except FileNotFoundError:
                pass
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute("PRAGMA max_page_count=" + str(_BYTES // page_size))
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _prior(self, db, operation_id, fingerprint):
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='birth_operations'").fetchone()
                is not None):
            if db.execute("SELECT 1 FROM birth_operations WHERE operation_id=?",
                          (operation_id,)).fetchone() is not None:
                return _reply("rejected", reason="operation_conflict")
        row = db.execute("SELECT fingerprint, response FROM operations WHERE operation_id=?",
                         (operation_id,)).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint:
            return _reply("rejected", reason="operation_conflict")
        return json.loads(row["response"])

    def _blocked(self, db, member_id):
        row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
        if row is not None and row["stage"] in {"stage_a", "sealed"}:
            return True
        return db.execute("SELECT 1 FROM controls WHERE member_id=? AND expires_at_ns>? LIMIT 1",
                          (member_id, self._clock())).fetchone() is not None

    def _empty_status(self, member_id):
        result = {"queued_births": []}
        if member_id is not None:
            result.update(admissions_closed=False, controls=[], termination=None,
                          deletions=[], work_orders=[])
        return result

    def _status(self, db, member_id):
        has_births = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='birth_requests'"
        ).fetchone() is not None
        queued = [row["request_id"] for row in self.births._queued_rows(db)] if has_births else []
        result = {"queued_births": queued}
        if member_id is None:
            return result
        result["admissions_closed"] = self._blocked(db, member_id)
        result["controls"] = [{
            "action": row["kind"], "actor_kind": row["actor_kind"], "reason": row["reason"],
            "scope": row["scope"], "expires_at_ns": row["expires_at_ns"],
            "situation": row["situation"], "model_consulted": bool(row["model_consulted"]),
        } for row in db.execute("SELECT * FROM controls WHERE member_id=? ORDER BY operation_id", (member_id,))]
        row = db.execute("SELECT stage, record FROM terminations WHERE member_id=?", (member_id,)).fetchone()
        if row is None:
            result["termination"] = None
        else:
            record = json.loads(row["record"]) if row["record"] is not None else None
            result["termination"] = {"stage": row["stage"], "record": record,
                                     "termination_decided": row["stage"] == "sealed",
                                     "execution_confirmed_stopped": False if row["stage"] == "sealed" else None}
        result["deletions"] = [{"scope": item["scope"], "state": item["state"]} for item in db.execute(
            "SELECT scope, state FROM deletions WHERE member_id=? ORDER BY scope", (member_id,))]
        result["work_orders"] = [item["operation_id"] for item in db.execute(
            "SELECT operation_id FROM work WHERE member_id=? ORDER BY operation_id", (member_id,))]
        return result
