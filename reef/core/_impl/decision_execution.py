"""Execute in-scope decisions. The backend only judges.

Core builds the candidate list, calls ``consult``, and performs the effect.
A backend cannot change the effect by naming a different act. Hard exclusions
are refused here, before any member mutation. Deterministic Stage-B re-checks
verify every required fact and log fallback explicitly; member stop requests
are never approved by fallback. No fallback creates, deletes, or copies.
"""

from contextlib import ExitStack, contextmanager, nullcontext
import json
import os
import re
import sqlite3
import stat
import threading
import unicodedata
from weakref import WeakValueDictionary

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout, status_lock
from reef._state_storage import sync_directory

from .birth_requests import BirthRequestStore
from . import domain_receipts, reminder_retry
from .reminder_mailbox import REMINDER_TIMEOUT_NS, ReminderDeliveryUncertain, awaiting_replies, deliver_reminder, scans_replies
from .control_storage import headroom
from .decision import EXCLUDED_DECISIONS, consult


_ID = re.compile(r"[0-9a-f]{32}\Z")
_SCOPE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_LOCK_GUARD = threading.Lock()
_LIFECYCLE_LOCKS = WeakValueDictionary()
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
TERMINATION_REMINDER_WAIT_NS = 3600 * 1_000_000_000
TERMINATION_REMINDER_AFTER_STOP_NS = 24 * 3600 * 1_000_000_000
TERMINATION_TIMEOUT_WAIT_NS = REMINDER_TIMEOUT_NS
TERMINATION_REMINDER_TEMPLATE_ID = "reef-termination-reminder-v1"
_PERFORMED = frozenset({
    *_BIRTH_ACTIONS,
    "termination_stage_a", "termination_stage_b",
    "withdraw_termination", "emergency_stop", "suspend", "isolate",
    "authorize_deletion", "schedule_deletion", "order_work",
})


class InvalidControl(ValueError):
    """The requested control failed validation before any effect."""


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
                 check_birth_capacity=None, birth_reminder_sender=None, lookup_birth=None,
                 host_exhaustion=None, resource_revision=None, join_resources=None, sealed_member=None,
                 release_sealed=None, birth_admission=None, admin_id=None, member_creator=None,
                 reminder_sender_for=None, require_mailbox_for=None, on_birth_committed=None, requester_available=None,
                 member_birth_guardrails=None, complete_member_birth=None):
        if (not callable(clock) or not callable(commit_birth) or not callable(read_member)
                or not callable(halt_member)):
            raise ValueError("Decision execution requires a clock and member callbacks")
        if type(principal) is not str or not principal.strip():
            raise ValueError("The named human operator must be explicit")
        self.root = safe_directory(root) / "decisions"
        self.path = self.root / "lifecycle.sqlite3"
        self._model, self._clock = model, clock
        self._principal = principal
        self._admin_id = admin_id or principal
        self._member_creator = member_creator
        self._commit_birth, self._read_member = commit_birth, read_member
        self._halt_member = halt_member
        self._requester_available = requester_available or (lambda member: self._read_member(member) is not None)
        self._member_birth_guardrails = member_birth_guardrails
        self._complete_member_birth = complete_member_birth
        self._reminder_sender = birth_reminder_sender
        self._reminder_sender_for = reminder_sender_for
        self._host_exhaustion = host_exhaustion
        self._resource_revision = resource_revision or (lambda: 0)
        self._join_resources = join_resources
        self._sealed_member = sealed_member
        self._release_sealed = release_sealed
        self._ready = False

        def default_birth_capacity():
            return {"admissible": True, "reason": None, "occupied_members": 0,
                    "max_members": 1, "occupied_bytes": 0, "capacity_bytes": 1048576}

        self.births = BirthRequestStore(
            root, model, clock=clock, principal=principal, commit_birth=commit_birth,
            check_capacity=check_birth_capacity or default_birth_capacity,
            lock_for=self._member_lock,
            actor_validator=self._actor,
            reminder_sender=birth_reminder_sender,
            lookup_birth=lookup_birth,
            resource_revision=self._resource_revision,
            birth_admission=birth_admission,
            admin_id=self._admin_id,
            reminder_sender_for=reminder_sender_for,
            require_mailbox_for=require_mailbox_for,
            on_birth_committed=on_birth_committed,
        )

    def _human_id(self, actor):
        return actor.get("human_id") or self._admin_id

    def _human_label(self, actor):
        hid = self._human_id(actor)
        return self._principal if hid in (self._admin_id, self._principal) else hid

    def _is_admin_actor(self, actor):
        return actor.get("kind") == "human" and self._human_id(actor) in (self._admin_id, self._principal)

    def _same_human(self, actor, stored_id):
        if actor.get("kind") != "human":
            return False
        if stored_id is None or stored_id in (self._principal, self._admin_id):
            return self._is_admin_actor(actor)
        return self._human_id(actor) == stored_id

    def _can_act_on_member(self, actor, member_id):
        if actor.get("kind") != "human":
            return False
        if self._is_admin_actor(actor):
            return True
        if self._member_creator is None:
            return False
        return self._member_creator(member_id) == self._human_id(actor)

    def _sender_for(self, initiator_id):
        is_admin = initiator_id is None or initiator_id in (self._principal, self._admin_id)
        if is_admin and self._reminder_sender is not None:
            return self._reminder_sender
        if self._reminder_sender_for is not None:
            lookup_id = self._admin_id if is_admin else initiator_id
            return self._reminder_sender_for(lookup_id)
        return None

    @property
    def reminder_sender(self):
        return self._reminder_sender

    def configure_reminders(self, sender, *, sender_for=None, require_mailbox_for=None):
        """Keep both delivery paths on the same sender under the service reminder gate."""
        self._reminder_sender = sender
        self.births._reminder_sender = sender
        if sender_for is not None:
            self._reminder_sender_for = sender_for
            self.births._reminder_sender_for = sender_for
        if require_mailbox_for is not None:
            self.births._require_mailbox_for = require_mailbox_for

    def change_governance(self, action, operation_id, *, actor, value):
        """Keep first-version public governance with the permanent administrator only."""
        normalized = self._actor(actor)
        operation_id = self._identifier(operation_id, "operation")
        if action not in {"set_public_rule", "grant_authority", "transfer_role", "expand_authority"}:
            raise ValueError("Unknown governance action")
        if type(value) is not dict or len(canonical(value)) > 4096:
            raise ValueError("A bounded governance value is required")
        fingerprint = digest({"action": action, "actor": normalized, "value": value})
        with self._member_lock("governance:global"):
            self._ensure()
            with self._database(write=True) as db:
                prior = self._prior(db, operation_id, fingerprint)
                if prior is not None:
                    return prior
                if headroom(self.path)["admission_closed"]:
                    return _reply("rejected", reason="lifecycle_storage_pressure")
                if not self._is_admin_actor(normalized):
                    result = _reply("rejected", {"state": "waiting_for_owner"},
                                    "governance_owner_required")
                elif action in {"transfer_role", "expand_authority"}:
                    result = _reply("rejected", {"state": "waiting_for_owner"},
                                    "governance_change_not_permitted")
                else:
                    db.execute("""INSERT INTO governance_events (
                        operation_id, action, actor, at_ns, value
                    ) VALUES (?,?,?,?,?)""", (
                        operation_id, action, self._principal, self._clock(), canonical(value),
                    ))
                    result = _reply("known", {"state": "executed", "action": action,
                                              "effect": "governance_recorded", "policy_applied": False,
                                              "authority_changed": False, "maintainer": self._principal,
                                              "value": value})
                db.execute("INSERT INTO operations VALUES (?,?,?)",
                           (operation_id, fingerprint, canonical(result)))
                domain_receipts.bind_decision(db, operation_id, fingerprint)
                return result

    def member_lock(self, member_id):
        """Return the per-member lifecycle lock used to serialize operations."""
        return self._member_lock("member:" + self._identifier(member_id, "member"))

    def sealed_identities(self):
        """Return only durable Stage B decisions, never temporary holds or requests."""
        if not self.path.exists():
            return set()
        with self._database() as db:
            if not self._has_table(db, "terminations"):
                return set()
            return {row[0] for row in db.execute("SELECT member_id FROM terminations WHERE stage='sealed'")}

    def is_terminated_sealed(self, member_id):
        """True when formal termination Stage B has permanently sealed this member."""
        return self.termination_stage(member_id) == "sealed"

    @staticmethod
    def _has_table(db, name):
        return db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,),
        ).fetchone() is not None

    def retirement_guard(self, member_id):
        """Serialize retirement with the start and withdrawal of Stage A."""
        return self._member_lock("termination:member:" + self._identifier(member_id, "member"))

    def termination_stage(self, member_id):
        """Read current termination stage for one member without mutating storage."""
        self._identifier(member_id, "member")
        if not self.path.exists():
            return None
        with self._database() as db:
            if not self._has_table(db, "terminations"):
                return None
            row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            return None if row is None else row["stage"]

    def state_loss_disclosures(self, member_id):
        """Read persisted non-private state-loss disclosures for one member."""
        self._identifier(member_id, "member")
        if not self.path.exists():
            return []
        with self._database() as db:
            return self._state_loss_rows(db, member_id)

    def lookup_state_loss_operation(self, operation_id, member_id):
        """Return an original state-loss continuation receipt or conflict, if present."""
        operation_id = self._identifier(operation_id, "operation")
        member_id = self._identifier(member_id, "member")
        if not self.path.exists():
            return None
        fingerprint = digest({"action": "continue_after_private_state_loss", "member_id": member_id})
        with self._database() as db:
            if not self._has_table(db, "operations"):
                if self._has_table(db, "birth_operations") and db.execute(
                        "SELECT 1 FROM birth_operations WHERE operation_id=?", (operation_id,),
                ).fetchone() is not None:
                    return _reply("rejected", reason="operation_conflict")
                return None
            return self._prior(db, operation_id, fingerprint)

    def pending_state_loss(self):
        try:
            self.path.lstat()
        except FileNotFoundError:
            return None
        with self._database() as db:
            if not self._has_table(db, "state_loss_intent"):
                return None
            row = db.execute("SELECT record FROM state_loss_intent").fetchone()
            return json.loads(row[0]) if row else None

    def memory_accessible(self, member_id):
        """Recheck existing sessions during a seal or interrupted continuation."""
        try:
            self.path.lstat()
        except FileNotFoundError:
            return True
        with self._database() as db:
            if self._has_table(db, "terminations") and db.execute(
                    "SELECT 1 FROM terminations WHERE member_id=? AND stage='sealed'", (member_id,)).fetchone():
                return False
            if not self._has_table(db, "state_loss_intent"):
                return True
            row = db.execute("SELECT record FROM state_loss_intent").fetchone()
            return row is None or member_id not in json.loads(row[0])["bindings"]

    def begin_state_loss(self, intent):
        """Reserve the operation and freeze the original affected set before any file change."""
        self._ensure()
        member_id, operation_id = intent["member_id"], intent["operation_id"]
        with self._database(write=True) as db:
            if operation_id is not None:
                fingerprint = digest({"action": "continue_after_private_state_loss", "member_id": member_id})
                prior = self._prior(db, operation_id, fingerprint)
                if prior is not None:
                    return prior
            if db.execute("SELECT 1 FROM state_loss_intent").fetchone():
                return _reply("unknown", reason="state_loss_pending")
            for event in intent["events"].values():
                if db.execute("SELECT 1 FROM state_loss_disclosures WHERE event_id=?", (event,)).fetchone():
                    return _reply("rejected", reason="operation_conflict")
            db.execute("INSERT INTO state_loss_intent VALUES (1,?)", (canonical(intent),))
            if operation_id is not None:
                db.execute("INSERT INTO operations VALUES (?,?,?)", (
                    operation_id, fingerprint, canonical(_reply("unknown", reason="state_loss_pending"))))
                domain_receipts.bind_decision(db, operation_id, fingerprint)

    @contextmanager
    def state_loss_settlement(self, intent):
        """Hold Stage B stable across publication and the final receipt transaction."""
        self._ensure()
        # The lifecycle database and its parent may be new on a Core with
        # directly registered members and no previous lifecycle decisions.
        sync_directory(self.root)
        sync_directory(self.root.parent)
        with self._database(write=True) as db:
            row = db.execute("SELECT record FROM state_loss_intent").fetchone()
            if row is None or row[0] != canonical(intent):
                raise PermissionError("State-loss intent changed")
            sealed = {row[0] for row in db.execute("SELECT member_id FROM terminations WHERE stage='sealed'")}
            yield db, sealed

    def record_state_loss(self, member_id, response, *, disclosure=None, operation_id=None,
                          extra_disclosures=(), settlement=None):
        """Commit disclosures, lifecycle events, receipt and intent removal together."""
        member_id = self._identifier(member_id, "member")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        fingerprint = digest({"action": "continue_after_private_state_loss", "member_id": member_id})
        with self.member_lock(member_id):
            self._ensure()
            with (self._database(write=True) if settlement is None else nullcontext(settlement)) as db:
                if operation_id is not None:
                    prior = self._prior(db, operation_id, fingerprint)
                    if settlement is None and prior is not None:
                        return prior
                    if settlement is not None and prior != _reply("unknown", reason="state_loss_pending"):
                        raise PermissionError("State-loss reservation changed")
                row = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
                if row is not None and row["stage"] == "sealed":
                    response = _reply("rejected", {"member_id": member_id, "revived": False, "b17_enforced": True},
                                      "termination_committed")
                entries = []
                if disclosure is not None:
                    entries.append((member_id, disclosure))
                entries.extend(extra_disclosures)
                for target_id, item in entries:
                    target_id = self._identifier(target_id, "member")
                    target_term = db.execute("SELECT stage FROM terminations WHERE member_id=?",
                                             (target_id,)).fetchone()
                    if target_term is not None and target_term["stage"] == "sealed":
                        continue
                    inserted = db.execute("""INSERT INTO state_loss_disclosures (
                        event_id, member_id, detected_at_ns, what_lost, continued_from, record
                    ) VALUES (?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING""", (
                        item["event_id"], target_id, item["detected_at_ns"],
                        canonical(item["what_lost"]), canonical(item["continued_from"]),
                        canonical(item),
                    ))
                    if not inserted.rowcount:
                        stored = db.execute("SELECT record FROM state_loss_disclosures WHERE event_id=?",
                                            (item["event_id"],)).fetchone()
                        if stored[0] != canonical(item):
                            raise ValueError("Conflicting disclosure event")
                        continue
                    self._lifecycle_event(
                        db, target_id, operation_id if target_id == member_id else None,
                        "private_state_loss_continued", "continued",
                        at_ns=item["detected_at_ns"], event_id=item["event_id"],
                        what_lost=item["what_lost"], continued_from=item["continued_from"],
                        private_content=False,
                    )
                    self._bump_revision(db, target_id)
                if response["status"] == "known":
                    disclosures = self._state_loss_rows(db, member_id)
                    response = {**response, "result": {**response["result"], "disclosures": disclosures}}
                if operation_id is not None:
                    encoded = canonical(response)
                    if response["status"] == "known" and len(encoded) > 32768:
                        # The append-only history can outgrow a single receipt.
                        encoded = canonical({"state_loss_count": len(disclosures),
                                             "receipt": {**response, "result": {**response["result"],
                                                                               "disclosures": []}}})
                    if settlement is None:
                        db.execute("INSERT INTO operations VALUES (?,?,?)", (operation_id, fingerprint, encoded))
                        domain_receipts.bind_decision(db, operation_id, fingerprint)
                    else:
                        db.execute("UPDATE operations SET response=? WHERE operation_id=?", (encoded, operation_id))
                if settlement is not None:
                    db.execute("DELETE FROM state_loss_intent")
                return response

    def blocks_admission(self, member_id):
        """True when this member must not receive a new wake or execution."""
        self._identifier(member_id, "member")
        if not self.path.exists():
            return False
        with self._member_lock("member:" + member_id):
            with self._database() as db:
                return self._blocked(db, member_id)

    def visible_status(self, members):
        """Read only decision records for the already-authorized member directory."""
        if not self.path.exists():
            return {}
        with self._database() as db:
            affected = set()
            for table in ("terminations", "controls", "deletions", "state_loss_disclosures"):
                if self._has_table(db, table):
                    affected.update(row[0] for row in db.execute(f"SELECT DISTINCT member_id FROM {table}"))
            return {member: self._status(db, member, overview=True) for member in members if member in affected}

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
                request_id=None, reviewer_note=None, request=None, channel=None, stage_a_id=None):
        if action in EXCLUDED_DECISIONS:
            normalized = self._actor(actor)
        elif action in _PERFORMED:
            normalized = self._actor(actor)
        else:
            raise ValueError("Unknown decision action")
        operation_id = self._identifier(operation_id, "operation")
        if member_id is not None:
            member_id = self._identifier(member_id, "member")
        if stage_a_id is not None:
            if action not in {"termination_stage_b", "withdraw_termination"}:
                raise ValueError("Unexpected Stage A reference")
            stage_a_id = self._identifier(stage_a_id, "Stage A")
        if action in _BIRTH_ACTIONS and action != "edit_birth":
            with status_lock(self._member_lock("birth:global")):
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
            # Preserve the fingerprints of existing receipts.
            **({"stage_a_id": stage_a_id} if stage_a_id is not None else {}),
        })
        key = self._lock_key(action, member_id, operation_id)
        # Direct containment must never queue behind a model recheck. The stop
        # commits a new member revision, invalidating any pending Stage B review.
        direct = action in _CONTROLS and normalized["kind"] in {"human", "core"}
        if direct:
            key = "containment:" + key
        elif action == "termination_stage_b":
            key = "review:" + key
        elif action in {"termination_stage_a", "withdraw_termination"}:
            key = "termination:" + key
        else:
            key = "queue:" + key
        lock = self._member_lock(key)
        # Never queue a second confirmation that could outlive an intervening
        # stop and then start its review against the new member revision.
        with ExitStack() as locks:
            if action == "termination_stage_b":
                if not lock.acquire(blocking=False):
                    return _reply("unknown", reason="termination_review_busy")
                locks.callback(lock.release)
            else:
                locks.enter_context(status_lock(lock))
            self._ensure()
            # Priority and routine queues can run concurrently, even on different
            # Core instances. Bind the ID before either can invoke a backend or
            # apply an effect, without keeping a SQLite writer across the call.
            releasing = action == "authorize_deletion" and scope == "sealed_member"
            with self._database(write=True, resources=releasing) as db:
                prior = self._prior(db, operation_id, fingerprint)
                resume_review = (action == "termination_stage_b" and prior is not None
                                 and "prepared_recheck" in prior)
                if prior is not None and not resume_review:
                    if releasing and prior["status"] == "known" and self._release_sealed is not None:
                        # Reconcile a receipt from a version that committed the two files separately.
                        self._release_sealed(member_id, transaction=db)
                    return prior
                if (action not in _CONTROLS and action != "withdraw_termination"
                        and headroom(self.path)["admission_closed"]):
                    return _reply("rejected", reason="lifecycle_storage_pressure")
                pending = canonical(_reply("unknown", reason="decision_unresolved"))
                if not (direct or releasing or resume_review):
                    db.execute("INSERT INTO operations VALUES (?,?,?)", (operation_id, fingerprint, pending))
                    domain_receipts.bind_decision(db, operation_id, fingerprint)
                    if action in _CONTROLS and normalized["kind"] == "member":
                        db.execute("INSERT INTO member_control_requests VALUES (?,?)",
                                   (operation_id, normalized["member_id"]))
            if not (direct or releasing):
                domain_receipts.admitted(operation_id)
            try:
                if resume_review:
                    prepared = self._stage_b(operation_id, normalized, member_id, intent, stage_a_id,
                                             recheck=prior["prepared_recheck"])
                else:
                    prepared = self._prepare(action, operation_id, normalized, member_id,
                                             reason, scope, expires_at_ns, intent, stage_a_id)
            except ValueError:
                # Input validation failed before any lifecycle effect.
                if direct or releasing or resume_review:
                    raise
                with self._database(write=True) as db:
                    deleted = db.execute("DELETE FROM operations WHERE operation_id=? AND response=?",
                                         (operation_id, pending))
                    if deleted.rowcount and db.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='service_decisions'").fetchone():
                        db.execute("DELETE FROM service_decisions WHERE operation_id=? AND fingerprint=?",
                                   (operation_id, fingerprint))
                raise

            needs_ledger = callable(prepared) and (
                action in {"termination_stage_b", "order_work", "schedule_deletion"}
                or releasing or action in _CONTROLS and not direct)
            with self._database(write=True, resources=needs_ledger) as db:
                if direct or releasing:
                    # Direct preparation has no side effects. Bind the ID and
                    # control together so a failed write leaves no orphan intent.
                    prior = self._prior(db, operation_id, fingerprint)
                    if prior is not None:
                        return prior
                    db.execute("INSERT INTO operations VALUES (?,?,?)", (operation_id, fingerprint, pending))
                if action == "termination_stage_b" and (
                        not domain_receipts.authorized() or not self._can_act_on_member(normalized, member_id)):
                    result = _reply("rejected", reason="human_not_authorized")
                else:
                    result = prepared(db) if callable(prepared) else prepared
                self._finish(db, operation_id, result)
                domain_receipts.bind_decision(db, operation_id, fingerprint)

            # Only the original caller can interrupt. If the process exits here,
            # the committed control already records an unconfirmed interruption.
            domain_receipts.admitted(operation_id)
            effect = result["result"] or {}
            if action in _CONTROLS and effect.get("effective"):
                self._interrupt(effect)
                with self._database(write=True) as db:
                    self._finish(db, operation_id, result)
            return result

    @staticmethod
    def _finish(db, operation_id, result):
        encoded = canonical(result)
        if len(encoded) > 32768:
            raise ValueError("Decision receipt exceeds its budget")
        updated = db.execute("UPDATE operations SET response=? WHERE operation_id=?", (encoded, operation_id))
        if updated.rowcount != 1:
            raise sqlite3.IntegrityError("Missing decision operation")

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

    def _prepare(self, action, operation_id, actor, member_id, reason, scope, expires_at_ns, intent,
                 stage_a_id):
        """Return a refusal/deferral or a commit function sharing the receipt transaction."""
        if action in EXCLUDED_DECISIONS:
            return _reply("rejected", reason="decision_excluded")
        if action == "edit_birth":
            refusal = self._human_creation(actor)
            if refusal is not None:
                return refusal
            return _reply("rejected", reason="birth_edit_not_permitted")
        if action == "termination_stage_a":
            return self._stage_a(operation_id, actor, member_id, intent)
        if action == "termination_stage_b":
            return self._stage_b(operation_id, actor, member_id, intent, stage_a_id)
        if action == "withdraw_termination":
            return self._withdraw(actor, member_id, stage_a_id)
        if action in _CONTROLS:
            return self._control(action, operation_id, actor, member_id, reason, scope, expires_at_ns)
        if action == "authorize_deletion":
            return self._authorize_deletion(actor, member_id, scope)
        if action == "schedule_deletion":
            return self._schedule_deletion(operation_id, actor, member_id, scope)
        if action == "order_work":
            return self._order_work(operation_id, actor, member_id, reason)
        raise ValueError("Unknown decision action")

    @staticmethod
    def _stage_a_id(db, member_id):
        # Stage A and its event commit together. Sequence also orders requests
        # with identical timestamps, including those from existing profiles.
        event = db.execute("""SELECT operation_id FROM lifecycle_events
            WHERE member_id=? AND kind='termination_stage_a'
            ORDER BY sequence DESC LIMIT 1""", (member_id,)).fetchone()
        return event["operation_id"] if event is not None else None

    def _check_stage_a(self, db, member_id, stage_a_id):
        if stage_a_id is None:
            return _reply("rejected", reason="termination_intent_id_required")
        if self._stage_a_id(db, member_id) != stage_a_id:
            return _reply("rejected", reason="termination_intent_mismatch")
        return None

    def _stage_a(self, operation_id, actor, member_id, intent):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if intent != "terminate":
            return _reply("rejected", reason="termination_intent_required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")

        def commit(db):
            now = self._clock()
            row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is not None and row["stage"] == "sealed":
                return _reply("rejected", reason="termination_committed")
            superseded_stage_a = None
            if row is not None and row["stage"] == "stage_a" and self._stage_a_id(db, member_id):
                existing_initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
                if self._is_admin_actor(actor) and not self._same_human(actor, existing_initiator):
                    superseded_stage_a = self._stage_a_id(db, member_id)
                    self._lifecycle_event(
                        db, member_id, operation_id, "termination_superseded_by_admin",
                        "superseded", superseded_stage_a_id=superseded_stage_a,
                        previous_initiator=existing_initiator,
                    )
                else:
                    return _reply("rejected", reason="termination_already_pending")
            initiator = self._human_label(actor)
            db.execute("""INSERT INTO terminations (
                    member_id, stage, record, stage_a_at_ns, ready_since_ns, initiator_human_id
                ) VALUES (?, 'stage_a', NULL, ?, ?, ?)
                ON CONFLICT(member_id) DO UPDATE SET
                    stage='stage_a', record=NULL, stage_a_at_ns=excluded.stage_a_at_ns,
                    ready_since_ns=excluded.ready_since_ns, reminder_sent_at_ns=NULL,
                    delivery_uncertain=0, scan_required=NULL,
                    reminder_template_id=NULL, clock_stopped_at_ns=NULL,
                    clock_stop_channel=NULL, withdrawn_at_ns=NULL, withdrawal_reason=NULL,
                    initiator_human_id=excluded.initiator_human_id""",
                (member_id, now, now, initiator))
            self._bump_revision(db, member_id)
            self._lifecycle_event(db, member_id, operation_id, "termination_stage_a", "executed",
                                  initiator=initiator)
            result = {"state": "executed", "action": "termination_stage_a",
                      "member_id": member_id, "stage": "stage_a",
                      "operation_id": operation_id, "stage_a_id": operation_id,
                      "admissions_closed": True}
            if superseded_stage_a is not None:
                result["superseded_stage_a_id"] = superseded_stage_a
            return _reply("known", result)

        return commit

    def _stage_b(self, operation_id, actor, member_id, intent, stage_a_id, *, recheck=None):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if intent != "terminate":
            return _reply("rejected", reason="termination_intent_required")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        with self._database(write=True) as db:
            row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is None or row["stage"] == "withdrawn":
                return _reply("rejected", reason="termination_stage_a_required")
            if row["stage"] == "sealed":
                return _reply("rejected", reason="termination_committed")
            existing_initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
            if not self._same_human(actor, existing_initiator):
                return _reply("rejected", reason="termination_initiator_required")
            refusal = self._check_stage_a(db, member_id, stage_a_id)
            if refusal is not None:
                return refusal
            blocked = self._expire_termination_if_due(db, row, self._clock())
            if blocked:
                return _reply("rejected", reason=blocked)
            revision = self._member_revision(db, member_id)
        snapshot = member_id, revision, self._resource_revision()
        if recheck is not None:
            if tuple(recheck["snapshot"]) != snapshot:
                return _reply("rejected", {"state": "stale"}, "decision_snapshot_changed")
            fallback_used = recheck["fallback_used"]
        else:
            judgment = self._ask("termination_recheck",
                                 {"action": "termination_recheck", "member_id": member_id, "stage": "stage_a"},
                                 (("pass", "Conditions still hold for the named human's termination commit."),
                                  ("defer", "Defer the termination commit without deciding termination.")),
                                 snapshot_revision=snapshot)
            if judgment is not None and judgment["reason"] == "decision_excluded":
                return _reply("rejected", {"state": "blocked"}, "decision_excluded")
            if (judgment is not None and judgment["status"] == "selected"
                    and judgment["candidate_id"] == "defer"):
                return _reply("known", {"state": "deferred", "operation_id": operation_id,
                                        "action": "termination_stage_b", "member_id": member_id}, judgment["reason"])
            fallback_used = not (judgment is not None and judgment["status"] == "selected"
                                 and judgment["candidate_id"] == "pass")
            # Persist only the checked revisions and disposition. A retry can
            # resume the local transaction without making another model call.
            with self._database(write=True) as db:
                self._finish(db, operation_id, {**_reply("unknown", reason="decision_unresolved"),
                    "prepared_recheck": {"snapshot": snapshot, "fallback_used": fallback_used}})
        if self._decision_snapshot(member_id) != snapshot:
            return _reply("rejected", {"state": "stale"}, "decision_snapshot_changed")

        def commit(db):
            current = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            existing_init = current["initiator_human_id"] if (current is not None and "initiator_human_id" in current.keys()) else None
            matches = self._stage_a_id(db, member_id) == stage_a_id
            expired = matches and current is not None and self._expire_termination_if_due(db, current, self._clock())
            if expired == "reminder_scan_pending":
                return _reply("rejected", reason=expired)
            if self._resource_revision() != snapshot[2]:
                return _reply("rejected", {"state": "stale"}, "decision_snapshot_changed")
            checks = {
                "named_human": actor["kind"] == "human" and self._same_human(actor, existing_init),
                "stage_a_complete": current is not None and current["stage"] == "stage_a",
                "stage_a_match": matches,
                "target_match": current is not None and current["member_id"] == member_id,
                "not_withdrawn": current is not None and current["withdrawal_reason"] is None,
                "not_timed_out": current is not None and not expired,
                "state_consistent": self._member_revision(db, member_id) == snapshot[1],
            }
            if not all(checks.values()):
                return _reply("rejected", {"state": "blocked", "recheck": checks},
                              "termination_stage_a_required")
            actor_label = self._human_label(actor)
            record = {"identity": member_id,
                      "request": {"operation_id": operation_id, "intent": "terminate", "stage_a_id": stage_a_id},
                      "requested_by": actor_label, "decided_by": actor_label,
                      "reviewed_by": actor_label, "final_status": "termination_decided",
                      "authorizations_closed": True, "revocation_status": "closed",
                      "stop_status": "not_confirmed", "execution_confirmed_stopped": False,
                      "data_decision": "sealed_indefinitely", "private_content": False}
            if self._sealed_member is not None:
                self._sealed_member(member_id, transaction=db)
            db.execute("UPDATE terminations SET stage='sealed', record=? WHERE member_id=?",
                       (canonical(record), member_id))
            self._bump_revision(db, member_id)
            self._lifecycle_event(db, member_id, operation_id, "termination_stage_b", "executed",
                                  fallback_used=fallback_used, recheck=checks, stage_a_id=stage_a_id)
            return _reply("known", {"state": "executed", "action": "termination_stage_b",
                                    "member_id": member_id, "termination_decided": True,
                                    "execution_confirmed_stopped": False, "record": record,
                                    "fallback_used": fallback_used, "recheck": checks})

        return commit

    def _withdraw(self, actor, member_id, stage_a_id):
        refusal = self._human_termination(actor, member_id)
        if refusal is not None:
            return refusal
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if (self._read_member(member_id) is None
                and self.termination_stage(member_id) != "stage_a"):
            return _reply("rejected", reason="member_unavailable")

        def commit(db):
            now = self._clock()
            row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is None:
                return _reply("rejected", reason="termination_stage_a_required")
            if row["stage"] == "sealed":
                return _reply("rejected", reason="termination_committed")
            existing_initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
            if not self._same_human(actor, existing_initiator):
                return _reply("rejected", reason="termination_initiator_required")
            if row["stage"] == "withdrawn" and row["withdrawal_reason"] != "timeout":
                return _reply("rejected", reason="termination_stage_a_required")
            refusal = self._check_stage_a(db, member_id, stage_a_id)
            if refusal is not None:
                return refusal
            db.execute("""UPDATE terminations SET stage='withdrawn', record=NULL,
                ready_since_ns=NULL, reminder_sent_at_ns=NULL, reminder_template_id=NULL,
                clock_stopped_at_ns=NULL, clock_stop_channel=NULL, withdrawn_at_ns=?,
                withdrawal_reason='human_cancelled' WHERE member_id=?""", (now, member_id))
            self._bump_revision(db, member_id)
            return _reply("known", {"state": "executed", "action": "withdraw_termination",
                                    "member_id": member_id, "stage": "withdrawn",
                                    "suspension_resolved": row["withdrawal_reason"] == "timeout"})

        return commit

    def _expire_termination_if_due(self, db, row, now, *, email_reply=False, scans=None):
        """Return a refusal reason while due, even if withdrawal must wait."""
        sent_at = row["reminder_sent_at_ns"]
        if row["stage"] != "stage_a" or sent_at is None:
            return None
        elapsed = now - sent_at
        if elapsed < TERMINATION_TIMEOUT_WAIT_NS or (email_reply and elapsed == TERMINATION_TIMEOUT_WAIT_NS):
            return None
        member_id = row["member_id"]
        initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
        stage_a_id = self._stage_a_id(db, member_id)
        if awaiting_replies(self._sender_for(initiator), "termination", member_id, sent_at, stage_a_id,
                            cache=scans, required=row["scan_required"]):
            return "reminder_scan_pending"
        db.execute("""UPDATE terminations SET stage='withdrawn',
            ready_since_ns=NULL, withdrawn_at_ns=?, withdrawal_reason='timeout'
            WHERE member_id=?""", (now, member_id))
        self._bump_revision(db, member_id)
        self._lifecycle_event(db, member_id, None, "termination_timeout",
            "withdrawn", reason="timeout", reminder_sent_at_ns=sent_at,
            withdrawn_at_ns=now, stage_a_id=stage_a_id)
        return "termination_timed_out"

    def uncertain_deliveries(self, owner):
        """Count current send ambiguity for one owner independently of IMAP worker state."""
        if not self.path.exists():
            return 0
        self._ensure()
        with self._database() as db:
            return db.execute("""SELECT
                (SELECT count(*) FROM birth_requests WHERE requester=? AND state='queued'
                    AND delivery_uncertain=1) +
                (SELECT count(*) FROM terminations WHERE initiator_human_id=? AND stage='stage_a'
                    AND delivery_uncertain=1)""", (owner, owner)).fetchone()[0]

    def evaluate_termination_reminders(self):
        """Send due Stage-A reminders and withdraw only an active timeout clock."""
        with self._member_lock("termination:reminders"):
            self._ensure()
            now = self._clock()
            ready, sent, timed_out = {}, [], []
            scans = {}
            retries = reminder_retry.RetrySummary()
            any_mailbox = self._sender_for(self._admin_id) is not None
            with self._database(write=True) as db:
                rows = db.execute("SELECT * FROM terminations WHERE stage='stage_a'").fetchall()
                for row in rows:
                    if row["reminder_sent_at_ns"] is not None:
                        if self._expire_termination_if_due(db, row, now, scans=scans) == "termination_timed_out":
                            timed_out.append(row["member_id"])
                        continue
                    ready_since = row["ready_since_ns"]
                    wait_ns = (TERMINATION_REMINDER_WAIT_NS if row["clock_stopped_at_ns"] is None
                               else TERMINATION_REMINDER_AFTER_STOP_NS)
                    if ready_since is not None and now - ready_since >= wait_ns:
                        initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
                        ready[row["member_id"]] = (self._stage_a_id(db, row["member_id"]), ready_since, initiator)
            for member_id, (stage_a_id, ready_since, initiator) in ready.items():
                sender = self._sender_for(initiator)
                if sender is None:
                    continue
                any_mailbox = True
                episode = ("termination", stage_a_id, ready_since)
                with self._database() as db:
                    row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
                    if (row is None or row["stage"] != "stage_a" or row["reminder_sent_at_ns"] is not None
                            or row["ready_since_ns"] != ready_since or stage_a_id is None
                            or self._stage_a_id(db, member_id) != stage_a_id
                            or retries.waiting(db, episode, now)
                            or headroom(self.path)["admission_closed"]):
                        continue
                payload = {
                    "template_id": TERMINATION_REMINDER_TEMPLATE_ID,
                    "member_id": member_id,
                    "stage_a_id": stage_a_id,
                    "state": "stage_a",
                    "ready_since_ns": ready_since,
                    "sent_at_ns": now,
                }
                try:
                    deliver_reminder(sender, payload)
                except ReminderDeliveryUncertain:
                    with self._database(write=True) as db:
                        if self._stage_a_id(db, member_id) == stage_a_id:
                            db.execute("""UPDATE terminations SET delivery_uncertain=1
                                WHERE member_id=? AND stage='stage_a' AND ready_since_ns=?
                                AND reminder_sent_at_ns IS NULL AND delivery_uncertain IS NOT 1""",
                                (member_id, ready_since))
                    retries.uncertain += 1
                    continue
                except Exception:
                    with self._database(write=True) as db:
                        if (self._stage_a_id(db, member_id) != stage_a_id or not db.execute(
                                "SELECT 1 FROM terminations WHERE member_id=? AND stage='stage_a' "
                                "AND reminder_sent_at_ns IS NULL AND ready_since_ns=?",
                                (member_id, ready_since)).fetchone()):
                            continue
                        if not retries.first_failure(db, episode, self._clock()):
                            continue
                        self._lifecycle_event(db, member_id, None, "termination_reminder_failed",
                            "waiting", reason="reminder_delivery_failed", stage_a_id=stage_a_id)
                    continue
                sent_at = self._clock()
                payload["sent_at_ns"] = sent_at
                with self._database(write=True) as db:
                    if self._stage_a_id(db, member_id) != stage_a_id:
                        continue
                    updated = db.execute("""UPDATE terminations SET reminder_sent_at_ns=?,
                        reminder_template_id=?, scan_required=?, delivery_uncertain=0
                        WHERE member_id=? AND stage='stage_a'
                        AND reminder_sent_at_ns IS NULL AND ready_since_ns=?""",
                        (sent_at, TERMINATION_REMINDER_TEMPLATE_ID, int(scans_replies(sender)),
                         member_id, ready_since)).rowcount
                    if updated:
                        self._lifecycle_event(db, member_id, None, "termination_reminder_sent",
                            "waiting", reminder_sent_at_ns=sent_at, stage_a_id=stage_a_id,
                            timeout_deadline_ns=sent_at + TERMINATION_TIMEOUT_WAIT_NS)
                        sent.append(member_id)
            return _reply("known", {
                "mailbox_configured": any_mailbox,
                "ready_member_ids": list(ready),
                "sent_member_ids": sent,
                "timed_out_member_ids": timed_out,
                **retries.view(),
            })

    def stop_termination_clock(self, member_id, operation_id=None, *, actor, channel="in_reef",
                               stage_a_id=None, scanned_sent_at=None):
        """Stop only the seven-day clock; Stage B still needs formal confirmation."""
        normalized = self._actor(actor)
        member_id = self._identifier(member_id, "member")
        if channel not in {"in_reef", "email_reply"}:
            raise ValueError("Unsupported clock-stop channel")
        if stage_a_id is not None:
            stage_a_id = self._identifier(stage_a_id, "Stage A")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
            fingerprint = digest({"action": "stop_termination_clock", "actor": normalized,
                                  "member_id": member_id, "channel": channel, "stage_a_id": stage_a_id})
        with self._member_lock("termination:reminders"):
            with self.member_lock(member_id):
                self._ensure()
                with self._database(write=True) as db:
                    if operation_id is not None:
                        prior = self._prior(db, operation_id, fingerprint)
                        if prior is not None:
                            return prior
                    result = self._stop_clock(db, member_id, operation_id, normalized, channel, stage_a_id,
                                              scanned_sent_at)
                    if operation_id is not None:
                        db.execute("INSERT INTO operations VALUES (?,?,?)",
                                   (operation_id, fingerprint, canonical(result)))
                        domain_receipts.bind_decision(db, operation_id, fingerprint)
                    return result

    def _stop_clock(self, db, member_id, operation_id, actor, channel, stage_a_id, scanned_sent_at):
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_termination_required")
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
        if row is None or row["stage"] != "stage_a":
            return _reply("rejected", reason="termination_stage_a_required")
        existing_initiator = row["initiator_human_id"] if "initiator_human_id" in row.keys() else None
        if not self._same_human(actor, existing_initiator):
            return _reply("rejected", reason="termination_initiator_required")
        refusal = self._check_stage_a(db, member_id, stage_a_id)
        if refusal is not None:
            return refusal
        if channel == "email_reply" and row["reminder_sent_at_ns"] is None:
            return _reply("rejected", reason="reminder_not_sent")
        now = self._clock()
        if scanned_sent_at is not None:
            if channel != "email_reply" or row["reminder_sent_at_ns"] != scanned_sent_at:
                return _reply("rejected", reason="reminder_clock_changed")
        else:
            blocked = self._expire_termination_if_due(db, row, now, email_reply=channel == "email_reply")
            if blocked:
                return _reply("rejected", reason=blocked)
        db.execute("""UPDATE terminations SET reminder_sent_at_ns=NULL,
            reminder_template_id=NULL, clock_stopped_at_ns=?, clock_stop_channel=?,
            ready_since_ns=? WHERE member_id=?""", (now, channel, now, member_id))
        self._bump_revision(db, member_id)
        self._lifecycle_event(db, member_id, operation_id, "termination_clock_stopped",
                              "waiting", at_ns=now, channel=channel, committed=False, stage_a_id=stage_a_id)
        return _reply("known", {
            "state": "executed", "action": "stop_termination_clock",
            "member_id": member_id, "stage": "stage_a", "committed": False,
            "clock_stopped_at_ns": now, "channel": channel,
        })

    @staticmethod
    def _containment_rank(action, scope):
        action_rank = {"suspend": 1, "emergency_stop": 2, "isolate": 3}[action]
        return action_rank, 1 if scope == "host" else 0

    def member_control_receipt(self, requester, operation_id):
        """Read an original scoped request, including a decline or an unresolved review."""
        missing = _reply("unknown", reason="operation_not_found")
        if not self.path.exists():
            return missing
        with self._database() as db:
            if not self._has_table(db, "member_control_requests"):
                return missing
            row = db.execute("""SELECT response FROM member_control_requests
                JOIN operations USING (operation_id) WHERE operation_id=? AND requester_member_id=?""",
                (operation_id, requester)).fetchone()
            return json.loads(row["response"]) if row is not None else missing

    def _requester_invalidated(self, db, member_id):
        return not self._requester_available(member_id) or self._blocked(db, member_id)

    def _control(self, action, operation_id, actor, member_id, reason, scope, expires_at_ns):
        if member_id is None:
            raise ValueError("A member is required")
        if not _text(reason, 160) or _SCOPE.fullmatch(scope or "") is None:
            raise InvalidControl("A stop requires a reason and a scope")
        if type(expires_at_ns) is not int or not self._clock() < expires_at_ns <= 2**63 - 1:
            raise InvalidControl("A stop requires a future expiry")
        if self._read_member(member_id) is None:
            return _reply("rejected", reason="member_unavailable")
        if actor["kind"] == "human" and not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if actor["kind"] == "member" and self._read_member(actor["member_id"]) is None:
            return _reply("rejected", reason="member_unavailable")
        situation = None
        consulted = False
        if actor["kind"] == "member":
            if self._model is None:
                return _reply("rejected", {"state": "blocked", "action": action, "executed": False},
                              "decision_model_not_configured")
            with self._database() as db:
                if self._requester_invalidated(db, actor["member_id"]):
                    return _reply("rejected", reason="requester_invalidated")
                requester_revision = self._member_revision(db, actor["member_id"])
            consulted = True
            snapshot = self._decision_snapshot(member_id)
            judgment = self._ask("member_control", {
                "action": action, "subject_member_id": member_id,
                "requester_member_id": actor["member_id"], "scope": scope,
                "self_request": actor["member_id"] == member_id,
                "reason": reason, "expires_at_ns": expires_at_ns,
                "remaining_ns": max(0, expires_at_ns - self._clock())},
                (("approve", "Approve this member's stop, suspension, or isolation request."),
                 ("decline", "Do not execute this member's request.")), snapshot_revision=snapshot)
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

        def commit(db):
            if consulted:
                if self._member_revision(db, member_id) != snapshot[1] or self._resource_revision() != snapshot[2]:
                    self._lifecycle_event(db, member_id, operation_id, action, "rejected",
                                          reason="decision_snapshot_changed")
                    return _reply("rejected", {"state": "stale", "executed": False},
                                  "decision_snapshot_changed")
                approval_revision = self._member_revision(db, actor["member_id"])
                if (approval_revision != requester_revision
                        or self._requester_invalidated(db, actor["member_id"])):
                    self._lifecycle_event(db, member_id, operation_id, action, "rejected",
                                          reason="requester_invalidated",
                                          requester_member_id=actor["member_id"])
                    return _reply("rejected", {"state": "blocked", "executed": False},
                                  "requester_invalidated")
            now = self._clock()
            if now >= expires_at_ns:
                self._lifecycle_event(db, member_id, operation_id, action, "rejected", reason="control_expired")
                return _reply("rejected", {"state": "expired", "action": action, "executed": False},
                              "control_expired")
            if consulted:
                db.execute("INSERT INTO control_approvals VALUES (?,?,?,?)", (
                    operation_id, actor["member_id"], approval_revision, now,
                ))
            termination = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if termination is not None and termination["stage"] == "sealed":
                return _reply("rejected", {"state": "voided", "executed": False}, "termination_committed")
            resolution, effective = "executed", True
            active = [row for row in db.execute(
                "SELECT kind,scope,actor_kind FROM controls WHERE member_id=? AND effective=1 AND expires_at_ns>?",
                (member_id, now))]
            if actor["kind"] == "member" and termination is not None and (
                    termination["stage"] == "stage_a" or termination["stage"] == "withdrawn"
                    and termination["withdrawal_reason"] == "timeout"):
                resolution, effective = "superseded", False
            elif actor["kind"] == "member" and active:
                strongest = max(self._containment_rank(row["kind"], row["scope"]) for row in active)
                if (any(row["actor_kind"] in {"human", "core"} for row in active)
                        or self._containment_rank(action, scope) <= strongest):
                    resolution, effective = "already_satisfied", False
            effective_action, effective_scope = action, scope
            if active:
                effective_action, effective_scope = max(
                    [(action, scope), *((row["kind"], row["scope"]) for row in active)],
                    key=lambda item: self._containment_rank(*item),
                )
            db.execute("""INSERT INTO controls (
                operation_id, member_id, kind, actor_kind, reason, scope, expires_at_ns,
                situation, model_consulted, requester_member_id, effective, resolution, effective_scope
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                operation_id, member_id, action, actor["kind"], reason, scope,
                expires_at_ns, situation, int(consulted),
                actor["member_id"] if actor["kind"] == "member" else None,
                int(effective), resolution, effective_action + ":" + effective_scope,
            ))
            self._bump_revision(db, member_id)
            self._lifecycle_event(db, member_id, operation_id, action, resolution,
                                  reason=reason, effective=effective)
            if not effective:
                return _reply("known", {"state": resolution, "action": action, "member_id": member_id,
                                        "operation_id": operation_id, "effective": False,
                                        "effective_scope": effective_action + ":" + effective_scope,
                                        "model_consulted": consulted, "human_review": False})
            return _reply("known", {"state": "executed", "action": action, "member_id": member_id,
                                    "operation_id": operation_id, "reason": reason, "scope": scope,
                                    "expires_at_ns": expires_at_ns, "situation": situation,
                                    "model_consulted": consulted, "human_review": False,
                                    "effective": True, "resolution": resolution,
                                    "effective_scope": effective_action + ":" + effective_scope,
                                    "activity_interrupt": "not_confirmed"})

        return commit

    def _interrupt(self, control):
        if self._clock() >= control["expires_at_ns"]:
            return
        if control["situation"] == "host_collapse_resource_use" and self._host_exhaustion is not None:
            self._host_exhaustion(control["operation_id"])
            if self._clock() >= control["expires_at_ns"]:
                return
        try:
            activity_interrupt = self._halt_member(control["member_id"])
        except Exception:
            activity_interrupt = "not_confirmed"
        if activity_interrupt not in {"idle", "interrupted", "not_confirmed"}:
            activity_interrupt = "not_confirmed"
        control["activity_interrupt"] = activity_interrupt

    def _authorize_deletion(self, actor, member_id, scope):
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_deletion_required")
        if member_id is None:
            raise ValueError("A member is required")
        if _SCOPE.fullmatch(scope or "") is None:
            raise ValueError("A deletion scope is required")
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if (self._read_member(member_id) is None
                and not (scope == "sealed_member" and self.is_terminated_sealed(member_id))):
            return _reply("rejected", reason="member_unavailable")

        def commit(db):
            if scope == "sealed_member":
                termination = db.execute("SELECT stage FROM terminations WHERE member_id=?",
                                         (member_id,)).fetchone()
                if termination is None or termination["stage"] != "sealed":
                    return _reply("rejected", {"deleted": False}, "sealed_member_not_found")
            db.execute("""INSERT INTO deletions VALUES (?, ?, 'authorized')
                ON CONFLICT(member_id, scope) DO NOTHING""", (member_id, scope))
            if scope == "sealed_member" and self._release_sealed is not None:
                self._release_sealed(member_id, transaction=db)
            return _reply("known", {"state": "executed", "action": "authorize_deletion",
                                    "effect": "deletion_authorized", "member_id": member_id,
                                    "scope": scope, "deleted": False})

        return commit

    def _schedule_deletion(self, operation_id, actor, member_id, scope):
        if actor["kind"] != "human":
            return _reply("rejected", reason="human_deletion_required")
        if member_id is None:
            raise ValueError("A member is required")
        if _SCOPE.fullmatch(scope or "") is None:
            raise ValueError("A deletion scope is required")
        if not self._can_act_on_member(actor, member_id):
            return _reply("rejected", reason="member_creator_required")
        if (self._read_member(member_id) is None
                and not (scope == "sealed_member" and self.is_terminated_sealed(member_id))):
            return _reply("rejected", reason="member_unavailable")
        with self._database() as db:
            row = db.execute("SELECT state FROM deletions WHERE member_id=? AND scope=?",
                             (member_id, scope)).fetchone()
        if row is None:
            return _reply("rejected", {"state": "blocked", "deleted": False}, "deletion_not_authorized")
        if row["state"] != "scheduled":
            snapshot = self._decision_snapshot(member_id)
            judgment = self._ask("deletion_schedule", {
                "action": "schedule_deletion", "member_id": member_id, "scope": scope,
                "human_authorized": True},
                (("schedule", "Schedule a deletion a human has already authorized."),
                 ("defer", "Leave the authorized deletion unscheduled.")), snapshot_revision=snapshot)
            if judgment is None:
                return _reply("rejected", {"state": "blocked", "deleted": False},
                              "decision_model_not_configured")
            if judgment["status"] != "selected" or judgment["candidate_id"] != "schedule":
                return _reply("known", {"state": "deferred", "action": "schedule_deletion", "deleted": False},
                              judgment["reason"])

        def commit(db):
            if row["state"] != "scheduled":
                if self._member_revision(db, member_id) != snapshot[1] or self._resource_revision() != snapshot[2]:
                    return _reply("rejected", {"state": "stale", "deleted": False}, "decision_snapshot_changed")
                db.execute("""UPDATE deletions SET state='scheduled' WHERE member_id=? AND scope=?
                    AND state='authorized'""", (member_id, scope))
            return _reply("known", {"state": "executed", "action": "schedule_deletion",
                                    "effect": "deletion_scheduled", "member_id": member_id, "scope": scope,
                                    "deleted": False, "operation_id": operation_id})

        return commit

    def seal_for_human_departure(self, member_id, *, departing_human_id, operation_id):
        """Seal one member created by a departing human (the sole Core deletion exception)."""
        member_id = self._identifier(member_id, "member")
        departing_human_id = self._identifier(departing_human_id, "human")
        operation_id = self._identifier(operation_id, "operation")
        if self._member_creator is not None and self._member_creator(member_id) != departing_human_id:
            return _reply("rejected", reason="member_creator_required")
        with self._member_lock("member:" + member_id):
            self._ensure()
            with self._database(write=True) as db:
                current = db.execute("SELECT stage, record FROM terminations WHERE member_id=?",
                                     (member_id,)).fetchone()
                if current is not None and current["stage"] == "sealed":
                    return _reply("known", {"state": "sealed", "member_id": member_id,
                                            "already_sealed": True, "sealed": True})
                now = int(self._clock())
                record = {
                    "member_id": member_id,
                    "operation_id": operation_id,
                    "actor": {"kind": "core", "situation": "human_departure"},
                    "departing_human_id": departing_human_id,
                    "reason": "creator_human_departed",
                    "sealed_at_ns": now,
                }
                db.execute("""INSERT INTO terminations (
                    member_id, stage, record, stage_a_at_ns, ready_since_ns,
                    reminder_sent_at_ns, reminder_template_id, clock_stopped_at_ns,
                    clock_stop_channel, withdrawn_at_ns, withdrawal_reason, initiator_human_id
                ) VALUES (?, 'sealed', ?, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL, ?)
                ON CONFLICT(member_id) DO UPDATE SET
                    stage='sealed', record=excluded.record,
                    ready_since_ns=NULL, reminder_sent_at_ns=NULL, reminder_template_id=NULL,
                    clock_stopped_at_ns=NULL, clock_stop_channel=NULL,
                    withdrawn_at_ns=NULL, withdrawal_reason=NULL,
                    initiator_human_id=excluded.initiator_human_id""",
                    (member_id, canonical(record), now, departing_human_id))
                self._lifecycle_event(
                    db, member_id, operation_id, "termination_sealed_for_human_departure", "executed",
                    departing_human_id=departing_human_id,
                )
                self._bump_revision(db, member_id)
            activity_interrupt = None
            if self._halt_member is not None:
                try:
                    activity_interrupt = self._halt_member(member_id)
                except Exception:
                    activity_interrupt = "not_confirmed"
            if self._sealed_member is not None:
                self._sealed_member(member_id)
            return _reply("known", {"state": "sealed", "member_id": member_id,
                                    "sealed": True, "activity_interrupt": activity_interrupt})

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
        with self._database() as db:
            termination = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if termination is not None and termination["stage"] == "sealed":
                return _reply("rejected", {"state": "voided"}, "termination_committed")
            if self._blocked(db, member_id):
                return _reply("rejected", {"state": "blocked"}, "member_execution_held")
        snapshot = self._decision_snapshot(member_id)
        judgment = self._ask("order_work", {"action": "order_work", "member_id": member_id, "reason": reason},
                             (("order", "Order this non-terminal work item."),
                              ("defer", "Leave this work unordered.")), snapshot_revision=snapshot)
        if judgment is None:
            return _reply("rejected", {"state": "blocked", "action": "order_work"},
                          "decision_model_not_configured")
        if judgment["status"] != "selected" or judgment["candidate_id"] != "order":
            return _reply("known", {"state": "deferred", "action": "order_work"}, judgment["reason"])

        def commit(db):
            termination = db.execute("SELECT stage FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if termination is not None and termination["stage"] == "sealed":
                self._lifecycle_event(db, member_id, operation_id, "order_work", "voided",
                                      reason="termination_committed")
                return _reply("rejected", {"state": "voided"}, "termination_committed")
            if self._blocked(db, member_id):
                return _reply("rejected", {"state": "blocked"}, "member_execution_held")
            if self._member_revision(db, member_id) != snapshot[1] or self._resource_revision() != snapshot[2]:
                return _reply("rejected", {"state": "stale"}, "decision_snapshot_changed")
            db.execute("INSERT OR IGNORE INTO work VALUES (?,?)", (operation_id, member_id))
            self._bump_revision(db, member_id)
            return _reply("known", {"state": "executed", "action": "order_work", "member_id": member_id,
                                    "effect": "work_order_recorded", "dispatched": False, "human_review": False})

        return commit

    def submit_member_birth(self, request, *, member_id, creator_human_id, hardware, snapshot, operation_id):
        """Review and, only after explicit backend approval, commit a member birth."""
        from .member_birth import evaluate_member_birth_guardrails

        member_id = self._identifier(member_id, "member")
        operation_id = self._identifier(operation_id, "operation")
        request_id = self._identifier(request.get("request_id"), "request")
        fingerprint = digest({
            "action": "submit_member_birth", "member_id": member_id,
            "request": request, "hardware": hardware, "model": snapshot.get("model"),
            "reasoning_effort": snapshot.get("reasoning_effort"),
        })
        with self.births.member_review(creator_human_id) as outside_queue:
            prior, row = self.births.record_member_submission(
                request, member_id=member_id, creator_human_id=creator_human_id,
                hardware=hardware, snapshot=snapshot, operation_id=operation_id,
                fingerprint=fingerprint,
            )
            if prior is not None:
                return prior
            if row is None:
                return _reply("rejected", reason="birth_request_not_found")
            if row["state"] in {"committed", "withdrawn", "rejected"}:
                return self.births.lookup_member_submit(member_id, operation_id)
            if row.get("approved_at_ns") is not None:
                return self._finish_member_birth(row, operation_id, fingerprint)
            facts = {}
            if self._member_birth_guardrails is not None:
                facts = self._member_birth_guardrails(member_id, row) or {}
            refusal = evaluate_member_birth_guardrails(facts)
            if refusal is not None:
                return self.births.reject_member_request(
                    request_id, refusal, operation_id=operation_id, fingerprint=fingerprint,
                )
            revision = self._resource_revision()
            with outside_queue():
                judgment = self._ask(
                    "approve_member_birth",
                    {
                        "action": "approve_member_birth",
                        "request_id": request_id,
                        "requested_by_member_id": member_id,
                        "display_name": row.get("display_name"),
                        "hardware": hardware,
                        "model": snapshot.get("model"),
                        "reasoning_effort": snapshot.get("reasoning_effort"),
                        "pending_limit": facts.get("pending_limit"),
                        "enrollment_admissible": facts.get("enrollment_admissible"),
                    },
                    (("approve_member_birth", "Approve this member-initiated birth after hard guardrails passed."),
                     ("reject_member_birth", "Reject this member-initiated birth without creating a member.")),
                    snapshot_revision="birth:global:ledger:" + str(revision),
                )
            current = self.births.member_request_row(request_id)
            if (current is None or current["origin"] != "member" or current["submit_operation_id"] != operation_id
                    or current["fingerprint"] != fingerprint):
                return _reply("unknown", reason="birth_request_not_found")
            if current["state"] != "submitted" or revision != self._resource_revision():
                return self.births.reject_member_request(
                    request_id, "decision_snapshot_changed", operation_id=operation_id, fingerprint=fingerprint,
                )
            # Strict fail-closed: never fall back to a deterministic auto-commit.
            if judgment is None:
                return self.births.reject_member_request(
                    request_id, "decision_model_not_configured",
                    operation_id=operation_id, fingerprint=fingerprint,
                )
            if judgment["reason"] == "decision_excluded":
                return self.births.reject_member_request(
                    request_id, "decision_excluded",
                    operation_id=operation_id, fingerprint=fingerprint,
                )
            if judgment["status"] != "selected" or judgment["candidate_id"] != "approve_member_birth":
                reason = ("member_birth_rejected" if judgment.get("candidate_id") == "reject_member_birth"
                          else judgment.get("reason") or "decision_abstained")
                return self.births.reject_member_request(
                    request_id, reason, operation_id=operation_id, fingerprint=fingerprint,
                    actor_role="core",
                )
            approved = self.births.approve_member_request(request_id)
            if approved is None:
                return _reply("unknown", reason="decision_snapshot_changed")
            return self._finish_member_birth(approved, operation_id, fingerprint)

    def recover_member_births(self):
        recovered = []
        if not self.births.path.exists():
            return recovered
        for row in self.births.incomplete_member_births():
            operation_id = row.get("submit_operation_id")
            fingerprint = self.births.member_operation_fingerprint(operation_id)
            with self.births.member_review(row["requester"]):
                current = self.births.member_request_row(row["request_id"])
                if current is None or current["state"] in {"committed", "withdrawn", "rejected"}:
                    continue
                if current.get("approved_at_ns") is None:
                    continue
                self._finish_member_birth(current, operation_id, fingerprint, recovery=True)
                recovered.append(row["request_id"])
        return recovered

    def _finish_member_birth(self, row, operation_id, fingerprint, *, recovery=False):
        if self._complete_member_birth is None:
            return _reply("rejected", reason="member_birth_pipeline_unavailable")
        try:
            with self.births.member_pipeline(row["request_id"]):
                result = self._complete_member_birth(row)
        except Exception:
            result = _reply("unknown", {
                "request_id": row["request_id"], "birth_state": row["state"],
                "pipeline_step": row.get("pipeline_step"), "fallback_used": False,
            }, "member_birth_interrupted")
        if type(result) is not dict:
            result = _reply("unknown", reason="member_birth_interrupted")
        if result.get("status") == "known" and (result.get("result") or {}).get("member_id"):
            return self.births.finish_member_commit(
                row["request_id"], result["result"]["member_id"],
                operation_id=operation_id, fingerprint=fingerprint,
            )
        if result.get("status") == "rejected" and result.get("reason") in {
                "human_suspended", "member_unavailable", "credential_revalidation_failed",
                "model_not_configured", "account_binding_required"}:
            # Identity may already exist; keep completed steps and surface the refusal.
            if operation_id is not None and not recovery:
                return self.births.settle_member_operation(
                    operation_id, fingerprint, row["request_id"], result, settled=False,
                )
            return result
        if operation_id is not None and not recovery:
            return self.births.settle_member_operation(
                operation_id, fingerprint, row["request_id"], result, settled=result.get("status") != "unknown",
            )
        return result

    def lookup_member_birth(self, member_id, operation_id):
        return self.births.lookup_member_submit(member_id, operation_id)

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

    def _ask(self, purpose, projection, options, *, snapshot_revision=None):
        if self._model is None:
            return None
        if snapshot_revision is None:
            member_id = projection.get("member_id") or projection.get("subject_member_id")
            snapshot_revision = (self._decision_snapshot(member_id) if member_id is not None
                                 else "birth:global:ledger:" + str(self._resource_revision()))
        candidates = [{"id": ident, "description": text} for ident, text in options]
        if type(snapshot_revision) is tuple:
            snapshot_revision = self._snapshot_text(snapshot_revision)
        return consult(self._model, projection, candidates, purpose=purpose,
                       snapshot_revision=snapshot_revision, policy_revision="lifecycle-v1")

    def _actor(self, actor):
        if type(actor) is not dict:
            raise ValueError("A decision actor is required")
        kind = actor.get("kind")
        if kind == "human":
            keys = set(actor)
            if keys == {"kind"}:
                return {"kind": "human"}
            if keys == {"kind", "human_id"}:
                human_id = self._identifier(actor["human_id"], "human")
                if self._admin_id is not None and human_id == self._admin_id:
                    return {"kind": "human"}
                return {"kind": "human", "human_id": human_id}
            raise ValueError("A decision actor is required")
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
        # Facades for one profile share each queue. Idle queues need no entry.
        identity = (os.getpid(), self.path, key)
        with _LOCK_GUARD:
            lock = _LIFECYCLE_LOCKS.get(identity)
            if lock is None:
                lock = threading.RLock()
                _LIFECYCLE_LOCKS[identity] = lock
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
            control_columns = {row["name"] for row in db.execute("PRAGMA table_info(controls)")}
            if "requester_member_id" not in control_columns:
                db.execute("ALTER TABLE controls ADD COLUMN requester_member_id TEXT")
            if "effective" not in control_columns:
                db.execute("ALTER TABLE controls ADD COLUMN effective INTEGER NOT NULL DEFAULT 1")
            if "resolution" not in control_columns:
                db.execute("ALTER TABLE controls ADD COLUMN resolution TEXT NOT NULL DEFAULT 'executed'")
            if "effective_scope" not in control_columns:
                db.execute("ALTER TABLE controls ADD COLUMN effective_scope TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS terminations (
                member_id TEXT PRIMARY KEY, stage TEXT NOT NULL, record TEXT)""")
            termination_columns = {row["name"] for row in db.execute("PRAGMA table_info(terminations)")}
            for name in (
                "stage_a_at_ns", "ready_since_ns", "reminder_sent_at_ns", "scan_required", "delivery_uncertain",
                "clock_stopped_at_ns", "withdrawn_at_ns",
            ):
                if name not in termination_columns:
                    db.execute("ALTER TABLE terminations ADD COLUMN " + name + " INTEGER")
            for name in ("reminder_template_id", "clock_stop_channel", "withdrawal_reason",
                         "initiator_human_id"):
                if name not in termination_columns:
                    db.execute("ALTER TABLE terminations ADD COLUMN " + name + " TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS lifecycle_events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT NOT NULL,
                operation_id TEXT, kind TEXT NOT NULL, outcome TEXT NOT NULL,
                at_ns INTEGER NOT NULL, payload TEXT NOT NULL)""")
            db.execute("""CREATE INDEX IF NOT EXISTS lifecycle_stage_a
                ON lifecycle_events(member_id, sequence DESC) WHERE kind='termination_stage_a'""")
            db.execute("""CREATE TABLE IF NOT EXISTS deletions (
                member_id TEXT NOT NULL, scope TEXT NOT NULL, state TEXT NOT NULL,
                PRIMARY KEY (member_id, scope))""")
            db.execute("CREATE TABLE IF NOT EXISTS work (operation_id TEXT PRIMARY KEY, member_id TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS member_revisions (
                member_id TEXT PRIMARY KEY, revision INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS member_control_requests (
                operation_id TEXT PRIMARY KEY REFERENCES operations(operation_id) ON DELETE CASCADE,
                requester_member_id TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS control_approvals (
                operation_id TEXT PRIMARY KEY, requester_member_id TEXT NOT NULL,
                requester_revision INTEGER NOT NULL, approved_at_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS governance_events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                action TEXT NOT NULL, actor TEXT NOT NULL, at_ns INTEGER NOT NULL, value TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS state_loss_intent (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), record TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS state_loss_disclosures (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
                member_id TEXT NOT NULL, detected_at_ns INTEGER NOT NULL,
                what_lost TEXT NOT NULL, continued_from TEXT NOT NULL, record TEXT NOT NULL)""")
        self._ready = True

    @staticmethod
    def _state_loss_rows(db, member_id):
        if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='state_loss_disclosures'"
        ).fetchone() is None:
            return []
        rows = db.execute(
            "SELECT record FROM state_loss_disclosures WHERE member_id=? ORDER BY sequence",
            (member_id,),
        ).fetchall()
        return [json.loads(row["record"]) for row in rows]

    @staticmethod
    def _member_revision(db, member_id):
        row = db.execute("SELECT revision FROM member_revisions WHERE member_id=?", (member_id,)).fetchone()
        return 0 if row is None else row["revision"]

    def _bump_revision(self, db, member_id):
        revision = self._member_revision(db, member_id) + 1
        db.execute("INSERT OR REPLACE INTO member_revisions VALUES (?,?)", (member_id, revision))
        return revision

    def _decision_snapshot(self, member_id):
        with self._database() as db:
            revision = self._member_revision(db, member_id)
        return member_id, revision, self._resource_revision()

    @staticmethod
    def _snapshot_text(snapshot):
        return str(snapshot[0]) + ":" + str(snapshot[1]) + ":ledger:" + str(snapshot[2])

    def _lifecycle_event(self, db, member_id, operation_id, kind, outcome, **payload):
        db.execute("""INSERT INTO lifecycle_events (
            member_id, operation_id, kind, outcome, at_ns, payload
        ) VALUES (?,?,?,?,?,?)""", (
            member_id, operation_id, kind, outcome, payload.pop("at_ns", self._clock()), canonical(payload),
        ))

    @contextmanager
    def _database(self, *, write=False, resources=False, timeout=10):
        _private(self.root, directory=True)
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=sqlite_busy_timeout(timeout))
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            if resources and self._join_resources:
                self._join_resources(db)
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
        stored = json.loads(row["response"])
        if "state_loss_count" in stored:
            receipt = stored["receipt"]
            member = receipt["result"]["member_id"]
            receipt["result"]["disclosures"] = self._state_loss_rows(db, member)[:stored["state_loss_count"]]
            return receipt
        return stored

    def _blocked(self, db, member_id):
        if self._has_table(db, "terminations"):
            row = db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
            if row is not None and (row["stage"] in {"stage_a", "sealed"}
                    or row["stage"] == "withdrawn" and row["withdrawal_reason"] == "timeout"):
                return True
        if not self._has_table(db, "controls"):
            return False
        return db.execute("SELECT 1 FROM controls WHERE member_id=? AND effective=1 AND expires_at_ns>? LIMIT 1",
                          (member_id, self._clock())).fetchone() is not None

    def _empty_status(self, member_id):
        result = {"queued_births": []}
        if member_id is not None:
            result.update(admissions_closed=False, controls=[], termination=None,
                          suspension=None, deletions=[], work_orders=[],
                          state_loss_disclosures=[], continued_after_total_state_loss=False,
                          continuation_state="birth_initial")
        return result

    def _status(self, db, member_id, *, overview=False):
        has_births = not overview and self._has_table(db, "birth_requests")
        queued = [row["request_id"] for row in self.births._queued_rows(db)] if has_births else []
        result = {"queued_births": queued}
        if member_id is None:
            return result
        result["admissions_closed"] = self._blocked(db, member_id)
        result["controls"] = [{
            "operation_id": row["operation_id"], "action": row["kind"],
            "actor_kind": row["actor_kind"], "requester_member_id": row["requester_member_id"],
            "reason": row["reason"], "scope": row["scope"], "expires_at_ns": row["expires_at_ns"],
            "situation": row["situation"], "model_consulted": bool(row["model_consulted"]),
            "effective": bool(row["effective"]), "resolution": row["resolution"],
            "effective_scope": row["effective_scope"] or row["kind"] + ":" + row["scope"],
        } for row in db.execute("SELECT * FROM controls WHERE member_id=? ORDER BY rowid", (member_id,))] if self._has_table(db, "controls") else []
        row = (db.execute("SELECT * FROM terminations WHERE member_id=?", (member_id,)).fetchone()
               if self._has_table(db, "terminations") else None)
        if row is None:
            result["termination"] = None
            result["suspension"] = None
        else:
            record = json.loads(row["record"]) if row["record"] is not None else None
            result["termination"] = {"stage": row["stage"], "record": record,
                                     "stage_a_id": self._stage_a_id(db, member_id),
                                     "termination_decided": row["stage"] == "sealed",
                                     "execution_confirmed_stopped": False if row["stage"] == "sealed" else None,
                                     "withdrawal_reason": row["withdrawal_reason"],
                                     "stage_a_at_ns": row["stage_a_at_ns"],
                                     "reminder": {
                                         "ready_since_ns": row["ready_since_ns"],
                                         "sent_at_ns": row["reminder_sent_at_ns"],
                                         "template_id": row["reminder_template_id"],
                                         "clock_stopped_at_ns": row["clock_stopped_at_ns"],
                                         "clock_stop_channel": row["clock_stop_channel"],
                                         "clock_active": row["stage"] == "stage_a"
                                             and row["reminder_sent_at_ns"] is not None,
                                     }}
            result["suspension"] = ({
                "kind": "b55_indefinite", "expires_at_ns": None,
                "reminder_sent_at_ns": row["reminder_sent_at_ns"],
                "withdrawn_at_ns": row["withdrawn_at_ns"],
            } if row["stage"] == "withdrawn" and row["withdrawal_reason"] == "timeout" else None)
        result["deletions"] = ([{"scope": item["scope"], "state": item["state"]} for item in db.execute(
            "SELECT scope, state FROM deletions WHERE member_id=? ORDER BY scope", (member_id,))]
            if self._has_table(db, "deletions") else [])
        result["work_orders"] = ([item["operation_id"] for item in db.execute(
            "SELECT operation_id FROM work WHERE member_id=? ORDER BY operation_id", (member_id,))]
            if self._has_table(db, "work") else [])
        disclosures = self._state_loss_rows(db, member_id)
        result["state_loss_disclosures"] = disclosures
        result["continued_after_total_state_loss"] = bool(disclosures)
        result["continuation_state"] = "post_total_state_loss" if disclosures else "birth_initial"
        return result
