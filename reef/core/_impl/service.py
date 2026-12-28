"""Private local control with durable receipts and detached execution.

The transport authenticates the OS peer. Explicit commands and member-authorized
opportunities share admission, without storing prompts or model output in service
receipts. Interrupted work is never replayed by the background scheduler.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack, nullcontext
import json
import math
import os
from pathlib import Path
import re
import select
import socket
import sqlite3
import stat
import struct
import sys
import threading
import time
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from reef import build_identity
from reef._foundation import (StatusReadDeadline, canonical, check_sqlite_sidecars, control_waits, digest,
                            safe_directory, sqlite_busy_timeout, status_deadline, status_lock, status_reads,
                            unix_socket_address)
from reef._state_storage import failure_state
from reef.brains import AuthRequired, RefreshUnknown
from reef.brains.contracts import provider_diagnostic
from reef.habitats import HabitatsAdapter
from reef.members import retention_allows_activity
from .habitat_console import defaults as hardware_defaults
from .activity import api_key_ready, failed_open, habitat_ready, release_unused, validate_submit
from .human_recovery import recover as recover_human
from .api_providers import ApiKeyRegistrationError, ConnectionConflict
from .conversations import ConversationStoreMalformed
from .host_pressure import HostPressure
from . import local_rpc
from .mailbox_settings import MailboxSettings
from .subscription_evidence import SubscriptionEvidence
from .control_storage import headroom, receipt_data, receipt_outcome
from . import activity_recovery, collaboration, domain_receipts, ledger_archive, model_recovery, model_settings, status_pages
from .page_cursor import parse_cursor
from .routes import (CODING_PROVIDERS, COPILOT, KIMI_CODE, SUBSCRIPTION_PROVIDERS, api_key_route,
                     direct_route, subscription_route)
from .guest_observations import GuestObservations
from .runtime import ModelNotConfigured, WAKE_STANCE, WAKE_WAIT_REASONS


FRAME_BYTES = 131072
_CONTROL_WAIT_SECONDS = 3
_MIN_CLIENT_WAIT_SECONDS = .1
# Optional guest observations run to completion in the background. This
# bounds only the time one status response waits for the whole inventory.
_GUEST_VIEW_SECONDS = .25
_MAX_STAGE_B_REVIEWS = 4
_ID = re.compile(r"[0-9a-f]{32}\Z")
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")
_SCOPE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_HUMAN_ACTOR = {"kind": "human"}
_RETENTION_NS = 30 * 86400 * 1_000_000_000
_MEMBER_WARNING_NS = 7 * 86400 * 1_000_000_000
_TERMINAL = """state IN ('refused','settled')
    AND action NOT IN ('member_create','member_rename','member_remove','model_recovery_fence')
    AND CASE WHEN json_valid(outcome) THEN
      (state='refused' AND (json_type(outcome,'$.refused')='text' OR
        (json_extract(outcome,'$.status')='rejected' AND json_type(outcome,'$.reason')='text')))
      OR (state='settled' AND json_extract(outcome,'$.status') IN ('known','rejected')
        AND coalesce(json_extract(outcome,'$.operation_state'),'') IN ('','completed','failed','cancelled','ended','not_started')
        AND (action NOT IN ('run','resume') OR json_extract(outcome,'$.status')='rejected'
             OR coalesce(json_extract(outcome,'$.operation_state'),'')!='')
        AND coalesce(json_extract(outcome,'$.activity.state'),'ended')='ended'
        AND json_type(outcome,'$.fenced_by') IS NULL
        AND json_type(outcome,'$.pending_assignment') IS NULL
        AND (action!='run' OR json_extract(outcome,'$.reason') IS NOT 'worker_unavailable'
             OR json_extract(outcome,'$.operation_state')='not_started')
        AND json_extract(outcome,'$.reason') IS NOT 'account_action_unavailable')
    END"""
# A damaged receipt can neither identify a resumed turn nor prevent the
# service database from opening. Keep its bytes for recovery inspection.
_RESUMED_TURN = """CAST(CASE WHEN json_valid(outcome) THEN
    CASE WHEN json_extract(outcome,'$.status') IS NOT 'rejected'
    THEN json_extract(outcome,'$.target_operation_id') END END AS TEXT)"""
_HABITAT_ACTIONS = {"allocate": "allocate", "start": "start", "stop": "stop",
                    "habitat_resume": "resume",
                    "habitat_configure": "configure", "migrate_ports": "migrate_ports",
                    "release_ports": "release_ports", "migrate_deployment": "migrate_deployment",
                    "rollback_deployment": "rollback_deployment",
                    "habitat_snapshot": "snapshot", "habitat_restore": "restore"}
_MUTATIONS = {"run", "resume", "interrupt", "activity_stop", "habitat_apply_suggestion", *_HABITAT_ACTIONS}
_CONTROLS = {"interrupt", "activity_stop"}
_LOCAL_ACCOUNT_ACTIONS = {"account_register": "register_account", "account_bind": "bind_account",
                          "connection_assign": "assign_connection"}
_ACCOUNT_MUTATIONS = {*_LOCAL_ACCOUNT_ACTIONS, "account_logout", "account_verify", "account_refresh", "login_start", "login_cancel"}
_CONVERSATIONS = {"conversation_open", "conversations", "conversation_history",
                  "conversation_send", "conversation_lookup", "group_create", "group_read",
                  "conversation_stage", "conversation_publish", "conversation_part",
                  "group_manage", "invitations", "invitation_respond", *collaboration.SERVICE_ACTIONS}
_CONVERSATION_READS = {"conversations", "conversation_history", "conversation_lookup", "conversation_part",
                       "group_read", "invitations", "collaboration_inbox", "collaboration_status",
                       "collaboration_lookup"}
_LIFECYCLE_READS = {
    "birth_status", "birth_reviewer_note_read", "lifecycle_status",
    "private_state_inspect", "state_loss_disclosures",
}
_LIFECYCLE_MUTATIONS = {
    "birth_submit", "birth_precheck", "birth_approve", "birth_withdraw",
    "birth_reject", "birth_clock_stop", "birth_reorder",
    "birth_reviewer_note_delete", "birth_record_delete",
    "lifecycle_control", "termination_stage_a", "termination_stage_b",
    "termination_withdraw", "termination_clock_stop",
    "deletion_authorize", "deletion_schedule",
    "retained_storage_configure", "retained_storage_release",
    "resource_admissions_restore", "governance_change", "state_loss_continue",
}
_LIFECYCLE_ACTIONS = _LIFECYCLE_READS | _LIFECYCLE_MUTATIONS
_LIFECYCLE_CONTROL_ACTIONS = frozenset({"emergency_stop", "suspend", "isolate"})
_GOVERNANCE_ACTIONS = frozenset({"set_public_rule", "grant_authority", "transfer_role", "expand_authority"})
_HUMAN_ACTIONS = frozenset({
    "humans", "human_add", "human_remove", "human_suspend", "human_resume",
    "human_leave_request", "human_leave_confirm", "human_departure_status",
    "human_provision", "human_reset_password", "human_remove_preview",
})
_HUMAN_MUTATIONS = _HUMAN_ACTIONS - {
    "humans", "human_leave_request", "human_remove_preview", "human_departure_status"}
_LIMITED_MUTATIONS = _HUMAN_MUTATIONS | {
    "connection_configure", "account_logout", "subscription_check", "termination_stage_b"}
_ADMIN_ONLY_ACTIONS = frozenset({
    "retained_storage_configure", "retained_storage_release", "resource_admissions_restore",
    "recovery_export_metadata", "recovery_status", "recovery_lookup",
    "preview_deployment", "migrate_deployment", "rollback_deployment",
    "migrate_ports", "release_ports",
    "model_recovery_check", "model_recovery_fence", "member_create",
})
_CREATOR_ONLY_MEMBER_ACTIONS = frozenset({
    "run", "resume", "allocate", "start", "habitat_configure",
    "habitat_apply_suggestion", "habitat_snapshot", "habitat_restore",
    "resume_allocation", "connection_bind_member", "account_bind",
    "connection_assign", "state_loss_continue", "member_rename", "member_remove",
})
_CREATOR_OR_ADMIN_MEMBER_ACTIONS = frozenset({
    "stop", "habitat_resume", "interrupt", "activity_stop", "read", "habitat",
    "habitat_suggest",
})

_STARTUP_INVITATION = (
    "Core has started. This is your one-time wake notice, with no assigned task. "
    + WAKE_STANCE + " "
    "You may simply return to rest. Decide for yourself whether to do anything. "
    "Your existing wake rules are unchanged. You can inspect your own habitat with "
    "habitat.read and request habitat.start only if you choose to power it on. "
    "This notice does not resume earlier work. Do not replay an interrupted operation."
)


def _text(value, maximum):
    return (type(value) is str and 0 < len(value) <= maximum and value.isprintable()
            and bool(value.strip())
            and not any(unicodedata.category(char) in {"Cc", "Cs"} for char in value))


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_nlink != 1 and not directory
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid service storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Service storage must be owner-private")


def _receipt_data(row):
    """Project aged receipts for display without losing internal recovery evidence."""
    data = receipt_data(row)
    if data is None:
        return None
    if ("archived" in row.keys() and row["archived"] and row["updated_ns"] < time.time_ns() - _RETENTION_NS):
        data = receipt_outcome(data)
        data = {key: data[key] for key in ("status", "reason", "operation_state", "target_operation_id",
                                           "turn_id", "fenced_by", "generation", "automatic") if key in data}
        data["details_expired"] = True
    return data


def _summary(outcome):
    """Do not place member prompts, tool data, credentials or outputs in UI receipts."""
    result = outcome.get("result") or {}
    brain = result.get("brain") or {}
    member = result.get("member") or {}
    habitat = result.get("habitat") or {}
    state = result.get("operation_state", result.get("state"))
    reason = outcome.get("reason") or brain.get("reason")
    if not reason and state == "failed" and habitat:
        reason = result.get("reason")
    if not isinstance(reason, str) or re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
        reason = None
    diagnostic = provider_diagnostic(result.get("provider_observation"))
    return {"status": outcome.get("status", "unknown"), "reason": reason,
            **({"provider_observation": diagnostic} if diagnostic is not None else {}),
            "operation_state": state if isinstance(state, str) else None,
            "brain_state": brain.get("state"), "generation": brain.get("generation"),
            "turn_id": brain.get("turn_id"), "identity_state": member.get("identity_state"),
            "habitat_state": habitat.get("state")}


def _member_availability(item, now, stage):
    """Describe the registry's effective term without changing or granting authority."""
    identity = item["identity_state"]
    deadline = item.get("retention_until_ns")
    if identity == "removed":
        return "removed", "member_removed", "review_exit_record"
    if stage == "sealed":
        return "sealed", "termination_sealed", "review_termination_record"
    if identity == "preparing":
        return "preparing", "registration_pending", "check_original_registration"
    if identity != "registered" or "retention_until_ns" not in item or (
            deadline is not None and type(deadline) is not int):
        return "unavailable", "member_metadata_unavailable", "check_member_status"
    if not retention_allows_activity(item, now):
        return "expired", "retention_expired", "review_authorized_exit"
    if deadline is not None and deadline - now <= _MEMBER_WARNING_NS:
        return "expiring", "retention_expiring", "review_authorized_renewal_or_exit"
    return "available", None, None


class CoreService:
    """One execution owner; clients observe receipts without owning worker lifetime.

    Enter this context before using request() or serve_forever(). Shutdown stops
    admission and waits for accepted workers; a forced process death leaves an
    unresolved receipt. It never means a remote operation was cancelled.
    """

    def __init__(self, core, *, reminder_reply_poller=None, subscription_evidence_dir=None, startup_group=None,
                 pressure_memory_mb=256, pressure_storage_mb=256, pressure_stop_members=(),
                 pressure_sample=None, auto_isolate_models=True, account_host=None):
        self.core = core
        self.core.access.host = account_host
        self._human_lock = threading.RLock()
        self._account_maintenance = "not_checked"
        self._policy_change = threading.Lock()
        if type(auto_isolate_models) is not bool:
            raise ValueError("Invalid model recovery setting")
        self._auto_isolate_models = auto_isolate_models
        if startup_group is not None and (type(startup_group) is not str or not _ID.fullmatch(startup_group)):
            raise ValueError("Invalid managed startup group")
        self._startup_group = startup_group
        self._pressure = HostPressure(core, pressure_memory_mb, pressure_storage_mb,
                                      pressure_stop_members, pressure_sample)
        self._reminder_reply_poller = reminder_reply_poller
        self._subscriptions = SubscriptionEvidence(core, subscription_evidence_dir)
        self.root = core.root
        self._lock = threading.RLock()
        self._inflight_condition = threading.Condition()
        self._inflight = 0
        self._workers = {}
        self._recovery_worker = None
        self._restart_recovery = {}
        self._active = {}
        self._controls = set()
        self._opened = False
        self._closing = False
        self._retention = {"state": "not_checked"}
        self._autonomy_gate = threading.Lock()
        self._autonomy_stop = threading.Event()
        self._autonomy_worker = None
        self._autonomy_status = {"state": "not_checked", "reason": None}
        self._reminder_gate = threading.Lock()
        self._mailbox_settings = None
        self._reminder_status = {"state": "not_checked", "reason": None}
        self._human_reminder_status = {}
        self._human_reminder_next_at = {}
        self._human_reminder_backoff = {}
        self._human_reminder_workers = {}
        self._next_reminder_at = 0.0
        self._reminder_stop = threading.Event()
        self._reminder_worker = None
        self._conversations_fault_reported = False

    def _report_conversations_fault(self, error):
        """Name the preserved store once. Later refusals stay on the snapshot."""
        with self.core._conversation_lock:
            self.core._conversations_fault = error.report()
        if self._conversations_fault_reported:
            return
        self._conversations_fault_reported = True
        print(json.dumps(error.report(), ensure_ascii=True, sort_keys=True), file=sys.stderr, flush=True)

    @contextmanager
    def _database(self, *, timeout=10):
        _private(self._path)
        check_sqlite_sidecars(self._path)
        database = sqlite3.connect(self._path, timeout=sqlite_busy_timeout(timeout))
        database.row_factory = sqlite3.Row
        try:
            database.execute("PRAGMA trusted_schema=OFF")
            database.execute("PRAGMA synchronous=FULL")
            with database:
                yield database
        finally:
            database.close()

    def __enter__(self):
        if self._opened:
            raise RuntimeError("Service is already open")
        self._epoch = uuid4().hex
        self._started_ns = time.time_ns()
        self._owner = self.core.execution_owner()
        self._owner.__enter__()
        try:
            folder = self.root / "service"
            folder.mkdir(mode=0o700, exist_ok=True)
            safe_directory(folder)
            _private(folder, directory=True)
            self._path = folder / "receipts.sqlite3"
            try:
                descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            with self._database() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                    operation_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
                    action TEXT NOT NULL, member_id TEXT NOT NULL, state TEXT NOT NULL,
                    created_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL,
                    outcome TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                    member_id TEXT NOT NULL, state TEXT NOT NULL, at_ns INTEGER NOT NULL)""")
                ledger_archive.install(db, service=True)
                now = time.time_ns()
                for row in db.execute("SELECT * FROM receipts WHERE state IN ('accepted','running')").fetchall():
                    prior = _receipt_data(row)
                    if prior is None:
                        continue
                    if row["action"] in {"run", "resume"}:
                        expected = {"account_binding"} if "account_binding" in prior else set()
                        if row["action"] == "resume":
                            expected.add("target_operation_id")
                            if not isinstance(prior.get("target_operation_id"), str) or not _ID.fullmatch(prior["target_operation_id"]):
                                continue
                        if "execution_id" in prior:
                            expected.update({"generation", "execution_id"})
                            if row["action"] == "run":
                                expected.add("demand_hash")
                            if (not isinstance(prior["execution_id"], str) or not _ID.fullmatch(prior["execution_id"])
                                    or type(prior.get("generation")) is not int or prior["generation"] < 1
                                    or row["action"] == "run" and not re.fullmatch(
                                        "[0-9a-f]{64}", str(prior.get("demand_hash")))):
                                continue
                        if set(prior) != expected or not isinstance(prior.get("account_binding", {}), dict):
                            continue
                    outcome = {"status": "unknown", "reason": "service_execution_interrupted"}
                    if row["action"] in _HABITAT_ACTIONS or row["action"] == "habitat_apply_suggestion":
                        if row["state"] == "accepted" and not prior:
                            # Dispatch is fenced by the committed running receipt.
                            self._update(db, row["operation_id"], row["member_id"], "settled",
                                         {"status": "rejected", "operation_state": "not_started",
                                          "reason": "service_interrupted_before_dispatch"}, now)
                            continue
                        if "delegation" in prior:
                            outcome["delegation"] = prior["delegation"]
                    if row["action"] == "connection_assign" and "pending_assignment" in prior:
                        outcome["pending_assignment"] = prior["pending_assignment"]
                    if isinstance(prior.get("account_binding"), dict):
                        outcome["account_binding"] = prior["account_binding"]
                    if isinstance(prior.get("target_operation_id"), str):
                        outcome["target_operation_id"] = prior["target_operation_id"]
                    if row["action"] in {"run", "resume"}:
                        outcome.update({k: prior[k] for k in ("generation", "execution_id", "demand_hash") if k in prior})
                    self._update(db, row["operation_id"], row["member_id"], "unknown",
                                 outcome, now)
                self._reconcile_assignments(db)
                self._reconcile_identities(db)
                storage = self._receipt_storage(db)
                ledger_archive.latch(db, storage)
                if not storage["admission_closed"]:
                    db.execute("DROP INDEX IF EXISTS detailed_receipts")
                    db.execute("CREATE INDEX IF NOT EXISTS terminal_receipts ON receipts(updated_ns) WHERE " + _TERMINAL)
                    db.execute("CREATE INDEX IF NOT EXISTS open_receipts ON receipts(member_id) "
                               "WHERE state IN ('unknown','accepted','running')")
                    db.execute(f"CREATE INDEX IF NOT EXISTS resumed_turns ON receipts({_RESUMED_TURN},member_id) "
                               "WHERE action='resume' AND state!='refused'")
                    db.execute(f"CREATE INDEX IF NOT EXISTS archived_turns ON receipt_archive({_RESUMED_TURN},member_id) "
                               "WHERE action='resume' AND state!='refused'")
                    db.execute("CREATE INDEX IF NOT EXISTS event_age ON events(at_ns)")
                    self._compact_history(db)
            self._closing = False
            from .sign_in import CoreSignIn
            self._sign_in = CoreSignIn(folder / "sign_in", access_for_account=self.core.account_access,
                                       on_success=self.core.verify_account,
                                       default_owner_id=self.core.humans.admin_id)
            try:
                if (self.root / "conversations").exists():
                    from .chat import store
                    cached = getattr(self.core, "_conversations", None)
                    conversations = store(self.core)
                    if conversations is cached:
                        conversations.check_readable()
                    conversations.recover_wakes()
                self._retention = self.core.maintain_conversations()
            except ConversationStoreMalformed as error:
                # Do not reconcile wakes or prune transcripts after a failed check.
                self._report_conversations_fault(error)
                self._retention = {"state": "unavailable", "reason": error.reason}
            self._pressure.start()
            pending = self._recover_habitat_operations()
            self._maintain_accounts()
            self.core._decisions.recover_member_births()
            self.core._startup_wakes, initial = self._startup_invitations()
            self._recovery = model_recovery.AutomaticRecovery(self)
            self._pauses = activity_recovery.PausedActivities(self)
            model_recovery.reconcile(self)
            self._recover_activity_workers()
            if (self.root / "conversations").exists() and not getattr(self.core, "_conversations_fault", None):
                from .chat import recover_wakes
                try:
                    recover_wakes(self)
                except ConversationStoreMalformed as error:
                    self._report_conversations_fault(error)
            self.core.recover_autonomy()
            self._guest_observations = GuestObservations(self.core)
            if self.core._decisions.reminder_sender is None and self._reminder_reply_poller is None:
                self._mailbox_settings = self.core._mailboxes.settings_for(self.core.humans.admin_id)
                self._apply_mailbox(self._mailbox_settings.mailbox)
            self._subscriptions.start()
            self._start_workers(pending, initial)
            return self
        except BaseException:
            failure = sys.exc_info()
            self.core._chat_service = None
            self._opened = False
            if self._recovery_worker is not None and self._recovery_worker.ident is not None:
                self._recovery_worker.join()
            self._recovery_worker = None
            self.core._startup_wakes = {}
            self._pressure.close()
            self._subscriptions.close()
            self._autonomy_stop.set()
            autonomy_worker = self._autonomy_worker
            if autonomy_worker is not None and autonomy_worker.ident is not None:
                autonomy_worker.join()
            self._autonomy_worker = None
            self._reminder_stop.set()
            reminder_worker = self._reminder_worker
            if reminder_worker is not None and reminder_worker.ident is not None:
                reminder_worker.join()
            self._reminder_worker = None
            with self._lock:
                human_workers = list(self._human_reminder_workers.values())
                self._human_reminder_workers.clear()
            for worker in human_workers:
                if worker.ident is not None:
                    worker.join()
            sign_in = getattr(self, "_sign_in", None)
            try:
                if sign_in is not None:
                    sign_in.close()
            finally:
                self._detach_mailbox()
                self._owner.__exit__(*failure)
            raise

    def _start_workers(self, pending, initial):
        """Keep the original birth offers recoverable until every worker has started."""
        ready = threading.Event()

        def after_startup(target, *args):
            ready.wait()
            if self._opened:
                target(*args)

        try:
            self._reminder_stop.clear()
            self._reminder_worker = threading.Thread(target=after_startup, args=(self._reminder_loop,),
                                                     name="reef-reminders", daemon=False)
            self._reminder_worker.start()
            self._autonomy_stop.clear()
            self._autonomy_worker = threading.Thread(target=after_startup, args=(self._autonomy_loop,),
                                                     name="reef-autonomy", daemon=False)
            self._autonomy_worker.start()
            if pending:
                self._recovery_worker = threading.Thread(target=after_startup, args=(self._recover_allocations, pending),
                                                         name="reef-installations", daemon=False)
                self._recovery_worker.start()
            # This is the last fallible startup step. Recovery may already have
            # blocked a notice, but no worker can have submitted one yet.
            self.core._decisions.births.accept_initial_wakes(initial)
            self.core._chat_service = self
            self._opened = True
        finally:
            ready.set()

    def __exit__(self, *error):
        with self._lock:
            self._closing = True
            self._autonomy_stop.set()
            self._reminder_stop.set()
        self._pressure.close()
        self._subscriptions.close()
        if self._recovery_worker is not None:
            self._recovery_worker.join()
            self._recovery_worker = None
        self._restart_recovery = {}
        if self._reminder_worker is not None:
            self._reminder_worker.join()
        with self._lock:
            human_workers = list(self._human_reminder_workers.values())
            self._human_reminder_workers.clear()
        for worker in human_workers:
            if worker.ident is not None:
                worker.join()
        if self._autonomy_worker is not None:
            self._autonomy_worker.join()
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.join()
        with self._inflight_condition:
            while self._inflight > 0:
                self._inflight_condition.wait()
        self._guest_observations.close()
        self._sign_in.close()
        with self._lock:
            self._sync_sign_ins()
        self._opened = False
        self.core._startup_wakes = {}
        self.core._chat_service = None
        self._detach_mailbox()
        return self._owner.__exit__(*error)

    @contextmanager
    def _track_lifecycle(self, *, mutating):
        with status_lock(self._lock):
            admitted = not (mutating and self._closing)
            if admitted:
                with self._inflight_condition:
                    self._inflight += 1
        if not admitted:
            yield False
            return
        try:
            yield True
        finally:
            # Settlement must release its own slot even after the caller's
            # deadline, without waiting for an unrelated control writer.
            with self._inflight_condition:
                self._inflight -= 1
                if self._inflight == 0:
                    self._inflight_condition.notify_all()

    def _receipt_storage(self, db=None):
        if db is None:
            with self._database() as connection:
                connection.execute("BEGIN")
                return ledger_archive.storage(connection, headroom(self._path), detailed=True)
        return ledger_archive.storage(db, headroom(self._path))

    def _receipts_closed(self, db):
        storage = self._receipt_storage(db)
        ledger_archive.latch(db, storage)
        return storage["admission_closed"]

    def _capacity_refusal(self, db, op, fingerprint, action, member, owner):
        """Do not charge a stream of denied IDs against the completion reserve."""
        reason = "service_receipt_capacity_unavailable"
        if ledger_archive.manifest(db)["dirty"]:
            return _reply("unknown", reason="service_archive_invalid")
        now = time.time_ns()
        before = db.execute("PRAGMA page_count").fetchone()[0]
        db.execute("SAVEPOINT capacity_refusal")
        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                   (op, fingerprint, action, member, "refused", now, now,
                    canonical({"status": "rejected", "reason": reason})))
        row = db.execute("SELECT *,? AS owner_human_id,rowid FROM receipts WHERE operation_id=?",
                         (owner, op)).fetchone()
        ledger_archive.move(db, [row], service=True)
        if db.execute("PRAGMA page_count").fetchone()[0] > before and headroom(self._path)["admission_closed"]:
            db.execute("ROLLBACK TO capacity_refusal")
            db.execute("RELEASE capacity_refusal")
            return _reply("unknown", reason=reason)
        db.execute("RELEASE capacity_refusal")
        return _reply("rejected", self._view(row) if action in _MUTATIONS else None, reason)

    @staticmethod
    def _compact_history(db, *, recovery=False):
        """Archive eligible receipts together with their visibility binding."""
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        cutoff = 2**63 - 1 if recovery else time.time_ns() - _RETENTION_NS
        count = 0
        while True:
            rows = db.execute("""SELECT r.*,o.owner_human_id,r.rowid FROM receipts r
                LEFT JOIN receipt_owners o USING(operation_id) WHERE """ + _TERMINAL +
                " AND updated_ns<? ORDER BY updated_ns LIMIT 128", (cutoff,)).fetchall()
            ledger_archive.move(db, rows, service=True)
            count += len(rows)
            if not recovery or len(rows) < 128:
                break
        # Transport cursors must see a contiguous tail. Only the event stream
        # expires here. Original receipt evidence remains in the same database.
        if recovery:
            db.execute("DELETE FROM events WHERE sequence<=?", (CoreService._event_end(db) - 2048,))
        else:
            db.execute("DELETE FROM events WHERE sequence IN "
                       "(SELECT sequence FROM events WHERE at_ns<? ORDER BY sequence LIMIT 512)", (cutoff,))
        return count

    @staticmethod
    def _recover_receipt_capacity(root):
        """Offline maintenance under the Core execution owner, without worker startup."""
        folder = safe_directory(root / "service")
        _private(folder, directory=True)
        path = folder / "receipts.sqlite3"
        _private(path)
        check_sqlite_sidecars(path)
        db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=sqlite_busy_timeout(10))
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            ledger_archive.install(db, service=True)
            before = ledger_archive.storage(db, headroom(path), detailed=True)
            if not before["archive_valid"]:
                db.commit()
                return _reply("rejected", reason="service_archive_invalid")
            if not ledger_archive.maintenance_fits(before):
                return _reply("rejected", reason="service_receipt_capacity_unavailable")
            count = CoreService._compact_history(db, recovery=True)
            if not ledger_archive.verify(db):
                raise ledger_archive.ArchiveError("Service archive verification failed")
            db.execute("UPDATE archive_manifest SET closed=0")
            after = ledger_archive.storage(db, headroom(path), detailed=True)
            if after["admission_closed"]:
                return _reply("rejected", reason="service_receipt_capacity_unavailable")
            db.commit()
            return _reply("known", {"archived": count, "before": before, "after": after})
        finally:
            db.close()

    @staticmethod
    def _view(row):
        data = _receipt_data(row)
        if data is None:
            data = {"status": "unknown", "reason": "receipt_unavailable"}
        return {"operation_id": row["operation_id"], "member_id": row["member_id"],
                "action": row["action"], "state": row["state"],
                "created_at_ns": row["created_ns"], "updated_at_ns": row["updated_ns"],
                "outcome": receipt_outcome(data)}

    @staticmethod
    def _update(db, op, member, state, outcome, now=None):
        now = time.time_ns() if now is None else now
        db.execute("UPDATE receipts SET state=?,outcome=?,updated_ns=? WHERE operation_id=?",
                   (state, canonical(outcome), now, op))
        db.execute("INSERT INTO events(operation_id,member_id,state,at_ns) VALUES (?,?,?,?)",
                   (op, member, state, now))

    def _activity_receipts(self, originals):
        """Project the most recent accepted resume, keeping the original run immutable."""
        ids = ",".join("?" for _ in originals)
        with self._database() as db:
            # Insertion order survives clock corrections. Rejected controls
            # cannot replace the last observation of the actual turn.
            rows = db.execute(f"""
                SELECT origin.operation_id AS original, latest.* FROM receipt_history origin
                JOIN receipt_history latest ON latest.operation_id=coalesce((
                    SELECT operation_id FROM receipt_history WHERE action='resume' AND state!='refused'
                      AND {_RESUMED_TURN}=origin.operation_id AND member_id=origin.member_id
                    ORDER BY receipt_order DESC LIMIT 1), origin.operation_id)
                WHERE origin.action='run' AND origin.operation_id IN ({ids})""", tuple(originals))
            return {row["original"]: self._view(row) for row in rows}

    def _validate(self, action, arguments):
        if action in collaboration.SERVICE_ACTIONS:
            collaboration.validate_service(action, arguments)
            return
        if action == "birth_submit":
            if ("actor" in arguments or "request_id" not in arguments or "intent" not in arguments
                    or type(arguments["request_id"]) is not str
                    or not _ID.fullmatch(arguments["request_id"])
                    or type(arguments["intent"]) is not str):
                raise ValueError("Invalid birth submission")
            if len(canonical(arguments).encode("ascii")) > FRAME_BYTES // 2:
                raise ValueError("Command is too large")
            return
        fields = {
            "recovery_status": set(), "recovery_lookup": {"operation_id"},
            "recovery_export_metadata": {"destination", "operation_id"},
            "snapshot": set(), "events": {"cursor"}, "lookup": {"operation_id"},
            "read": {"member_id"}, "habitat": {"member_id"}, "habitat_capacity": set(),
            "resume_allocation": {"member_id", "operation_id"}, "preview_deployment": set(),
            "run": {"member_id", "operation_id", "objective"},
            "resume": {"member_id", "operation_id"},
            "interrupt": {"member_id", "operation_id", "target_operation_id"},
            "activity_stop": {"member_id", "operation_id", "target_operation_id"},
            "model_recovery_check": {"member_id", "target_operation_id"},
            "model_recovery_fence": {"member_id", "target_operation_id", "operation_id", "confirmation"},
            **{name: {"member_id", "operation_id"} for name in _HABITAT_ACTIONS},
            "habitat_suggest": {"member_id"},
            "habitat_apply_suggestion": {"member_id", "operation_id"},
            "conversation_open": {"member_id", "operation_id"},
            "conversations": {"cursor"},
            "conversation_history": {"conversation_id", "before", "limit"},
            "conversation_send": {"conversation_id", "body", "operation_id"},
            "conversation_lookup": {"operation_id"},
            "conversation_part": {"message_id", "part"},
            "conversation_stage": {"conversation_id", "body", "operation_id"},
            "conversation_publish": {"last_part_id", "operation_id"},
            "group_create": {"title", "operation_id"},
            "group_read": {"conversation_id"},
            "group_manage": {"conversation_id", "command", "operation_id"},
            "invitations": {"cursor"},
            "invitation_respond": {"invitation_id", "decision", "operation_id"},
            "accounts": set(), "account_register": {"alias", "operation_id"},
            "account_bind": {"member_id", "account_id", "expected_version", "operation_id"},
            "account_verify": {"account_id", "operation_id"},
            "account_refresh": {"account_id", "operation_id"},
            "subscription_check": {"account_id"},
            "account_logout": {"account_id", "operation_id"},
            "account_status": {"account_id"},
            "mailbox_status": set(),
            "mailbox_configure": {"expected_revision", "configuration"},
            "mailbox_disable": {"expected_revision"},
            **model_settings.ACTIONS,
            "member_create": {"connection_id", "display_name", "initial_note", "operation_id"},
            "member_remove": {"member_id", "confirm_member_id", "operation_id"},
            "member_rename": {"member_id", "display_name", "operation_id"},
            "connections": set(),
            "connection_set_default": {"expected_default"},
            "connection_register": {"connection_id", "provider"},
            "connection_origin": {"connection_id"},
            "connection_set_key": {"connection_id", "api_key"},
            "connection_remove_key": {"connection_id"},
            "connection_bind_member": {"member_id", "connection_id"},
            "connection_assign": {"member_id", "connection_id", "expected_generation", "expected_version", "operation_id"},
            "login_start": {"account_id", "operation_id"}, "login_status": {"operation_id"},
            "login_cancel": {"operation_id", "target_operation_id"},
            "birth_precheck": {"request_id", "operation_id"},
            "birth_approve": {"request_id", "operation_id"},
            "birth_withdraw": {"request_id", "operation_id"},
            "birth_reject": {"request_id", "operation_id"},
            "birth_clock_stop": {"request_id", "operation_id"},
            "birth_reorder": {"operation_id"},
            "birth_status": set(),
            "birth_reviewer_note_read": {"request_id"},
            "birth_reviewer_note_delete": {"request_id", "operation_id"},
            "birth_record_delete": {"request_id", "operation_id"},
            "lifecycle_status": set(),
            "lifecycle_control": {"action", "member_id", "operation_id", "reason", "scope", "expires_at_ns"},
            "termination_stage_a": {"member_id", "operation_id", "intent"},
            "termination_stage_b": {"member_id", "operation_id", "stage_a_id", "intent"},
            "termination_withdraw": {"member_id", "operation_id", "stage_a_id"},
            "termination_clock_stop": {"member_id", "operation_id", "stage_a_id"},
            "deletion_authorize": {"member_id", "scope", "operation_id"},
            "deletion_schedule": {"member_id", "scope", "operation_id"},
            "retained_storage_configure": {"capacity_bytes", "alert_remaining_bytes", "operation_id"},
            "retained_storage_release": {"kind", "reference", "released_bytes", "operation_id"},
            "resource_admissions_restore": {"measurement", "operation_id"},
            "governance_change": {"action", "operation_id", "value"},
            "private_state_inspect": {"member_id"},
            "state_loss_disclosures": {"member_id"},
            "state_loss_continue": {"member_id", "operation_id"},
            "humans": set(),
            "human_provision": {"display_name", "login_name", "operation_id"},
            "human_reset_password": {"human_id", "operation_id"},
            "human_remove_preview": {"human_id"},
            "human_add": {"display_name", "linux_uid", "operation_id"},
            "human_remove": {"human_id", "operation_id"},
            "human_suspend": {"human_id", "operation_id"},
            "human_resume": {"human_id", "operation_id"},
            "human_leave_request": set(),
            "human_leave_confirm": {"confirmation", "operation_id"},
            "human_departure_status": set()}
        optional_fields = {
            "snapshot": {"health_only"},
            "resume": {"target_operation_id"},
            "conversation_lookup": {"cursor"}, "group_read": {"cursor"},
            "conversation_stage": {"mentions", "membership_id", "previous_id"},
            "habitat_capacity": {"member_id", "exhaustive"},
            "account_register": {"provider"},
            "connection_models": {"offset"},
            "login_start": {"allow_plaintext"},
            "connection_set_default": {"connection_id", "clear"},
            "connection_assign": {"account_id"},
            "connection_register": {"model", "reasoning_effort", "endpoint", "protocol", "auth_method", "allow_env", "create_only"},
            "connection_set_key": {"create_only"},
            "birth_approve": {"intent"},
            "birth_reject": {"reason"},
            "birth_reorder": {"request_id"},
            "birth_status": {"request_id"},
            "lifecycle_status": {"member_id"},
            "human_departure_status": {"human_id"},
            "human_remove": {"confirmation"},
        }
        if action in status_pages.DETAILS:
            optional_fields.setdefault(action, set()).update(("cursor", "limit"))
            status_pages.validate_detail(arguments)
        if action in {"resources", "resource_events"}:
            allowed = {"member_id"} | ({"cursor"} if action == "resource_events" else set())
            if set(arguments) - allowed or action == "resource_events" and (
                    type(arguments.get("cursor")) is not int or arguments["cursor"] < 0):
                raise ValueError("Invalid resource read")
        elif action in {"allocate", "habitat_configure", "migrate_ports", "release_ports",
                        "migrate_deployment", "rollback_deployment", "stop"}:
            settings = {key: value for key, value in arguments.items() if key != "operation_id"}
            if "operation_id" not in arguments or action == "habitat_configure" and len(settings) < 2:
                raise ValueError("Hardware settings and an operation ID are required")
            HabitatsAdapter.commands[_HABITAT_ACTIONS[action]].validate(settings)
        elif action == "snapshot_page":
            status_pages.validate(arguments)
        elif action in {"accounts", "humans"}:
            cursor = arguments.get("cursor", "")
            if set(arguments) - {"cursor"} or type(cursor) is not str:
                raise ValueError("Invalid account cursor")
            if action == "humans" or not _ID.fullmatch(cursor):
                parse_cursor(cursor)
        elif action == "group_manage":
            optional = {"member_id", "title", "invitation_id", "expected_version"}
            if not fields[action] <= set(arguments) or set(arguments) - fields[action] - optional:
                raise ValueError("Invalid group command fields")
            command = arguments["command"]
            target_fields = {"invite": "member_id", "revoke": "invitation_id", "remove": "member_id",
                "promote": "member_id", "demote": "member_id", "transfer": "member_id", "rename": "title",
                "leave": None, "close": None}
            if type(command) is not str or command not in target_fields:
                raise ValueError("Invalid group command")
            required = {target_fields[command]} if target_fields[command] else set()
            supplied = set(arguments) & (optional - {"expected_version"})
            if supplied != required:
                raise ValueError("Invalid group command target")
        elif action == "conversation_send":
            if not fields[action] <= set(arguments) or set(arguments) - fields[action] - {"mentions", "membership_id"}:
                raise ValueError("Invalid send fields")
        elif action in optional_fields:
            if not fields[action] <= set(arguments) or set(arguments) - fields[action] - optional_fields[action]:
                raise ValueError("Invalid command fields")
        elif action not in fields or set(arguments) != fields[action]:
            raise ValueError("Invalid command fields")
        if action == "snapshot" and type(arguments.get("health_only", False)) is not bool:
            raise ValueError("Invalid readiness probe")
        if len(canonical(arguments).encode("ascii")) > FRAME_BYTES // 2:
            raise ValueError("Command is too large")
        if "connection_id" in arguments and (type(arguments["connection_id"]) is not str
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", arguments["connection_id"])):
            raise ValueError("Invalid connection identifier")
        if action == "connection_assign" and (type(arguments["expected_generation"]) is not int
                or not 0 <= arguments["expected_generation"] < 2**63 - 1):
            raise ValueError("Invalid model generation")
        if action == "account_register" and arguments.get("provider", "OpenAI") not in SUBSCRIPTION_PROVIDERS:
            raise ValueError("Unsupported subscription provider")
        if "confirmation" in arguments and (type(arguments["confirmation"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", arguments["confirmation"]) is None):
            raise ValueError("Invalid recovery confirmation")
        if action == "human_provision" and (not _text(arguments["display_name"], 64)
                or type(arguments["login_name"]) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", arguments["login_name"])):
            raise ValueError("Invalid managed login")
        if action == "human_add":
            if not _text(arguments["display_name"], 64):
                raise ValueError("Invalid human display name")
            if type(arguments["linux_uid"]) is not int or not 1 <= arguments["linux_uid"] <= 2**31 - 1:
                raise ValueError("Invalid Linux UID")
        if "allow_plaintext" in arguments and arguments["allow_plaintext"] is not True:
            raise ValueError("Explicit consent required")
        if action == "connection_set_default":
            expected = arguments["expected_default"]
            if (("connection_id" in arguments) == ("clear" in arguments)
                    or ("clear" in arguments and arguments["clear"] is not True)
                    or (expected is not None and (type(expected) is not str
                        or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", expected)))):
                raise ValueError("Choose a connection or explicitly clear the default")
        if action in {"mailbox_configure", "mailbox_disable"}:
            revision = arguments["expected_revision"]
            if revision is not None and (type(revision) is not str or not _ID.fullmatch(revision)):
                raise ValueError("Invalid mailbox revision")
            if action == "mailbox_configure" and type(arguments["configuration"]) is not dict:
                raise ValueError("Mailbox settings required")
        if "create_only" in arguments and arguments["create_only"] is not True:
            raise ValueError("Invalid create-only flag")
        if "api_key" in arguments and (type(arguments["api_key"]) is not str
                or re.fullmatch(r"[\x21-\x7e]{1,16384}", arguments["api_key"]) is None):
            raise ValueError("Invalid API key")
        if "destination" in arguments and (type(arguments["destination"]) is not str
                or not arguments["destination"] or len(arguments["destination"]) > 4096):
            raise ValueError("Invalid recovery destination")
        for name in ("member_id", "account_id", "operation_id", "target_operation_id", "stage_a_id",
                     "conversation_id", "invitation_id", "membership_id", "request_id", "reference",
                     "message_id", "previous_id", "last_part_id", "human_id"):
            if name in arguments and (type(arguments[name]) is not str or not _ID.fullmatch(arguments[name])):
                raise ValueError("Invalid identifier")
        if action in {"conversations", "invitations"} and (type(arguments["cursor"]) is not str
                or arguments["cursor"] and not _ID.fullmatch(arguments["cursor"])):
            raise ValueError("Invalid conversation cursor")
        if action == "conversation_history" and (type(arguments["before"]) is not int
                or arguments["before"] < 0 or type(arguments["limit"]) is not int
                or not 1 <= arguments["limit"] <= 32):
            raise ValueError("Invalid history page")
        if action in {"conversation_send", "conversation_stage"} and (type(arguments["body"]) is not str
                or action == "conversation_send" and not arguments["body"].strip() or "\x00" in arguments["body"]):
            raise ValueError("Invalid message body")
        if action in {"conversation_lookup", "group_read"} and type(arguments.get("cursor", "")) is not str:
            raise ValueError("Invalid chat page")
        if "mentions" in arguments and (type(arguments["mentions"]) is not list
                or any(type(value) is not str or not _ID.fullmatch(value) for value in arguments["mentions"])
                or len(set(arguments["mentions"])) != len(arguments["mentions"])):
            raise ValueError("Invalid structured mentions")
        if "title" in arguments and (type(arguments["title"]) is not str
                or not arguments["title"].strip() or not arguments["title"].isprintable()
                or len(arguments["title"].encode("utf-8")) > 128):
            raise ValueError("Invalid group title")
        if action == "invitation_respond" and arguments["decision"] not in ("accept", "decline"):
            raise ValueError("Invalid invitation decision")
        if "alias" in arguments and (type(arguments["alias"]) is not str
                or not 1 <= len(arguments["alias"]) <= 80 or not arguments["alias"].strip()
                or not arguments["alias"].isprintable()):
            raise ValueError("Invalid account alias")
        if (action not in {"migrate_deployment", "rollback_deployment"} and "expected_version" in arguments
                and (type(arguments["expected_version"]) is not int or arguments["expected_version"] < 0)):
            raise ValueError("Invalid binding version")
        if action == "run":
            validate_submit(arguments["member_id"], arguments["operation_id"], arguments["objective"])
        if action == "events":
            cursor = arguments["cursor"]
            if (type(cursor) is not dict or set(cursor) != {"epoch", "after"}
                    or type(cursor["epoch"]) is not str or type(cursor["after"]) is not int
                    or cursor["after"] < 0):
                raise ValueError("Invalid event cursor")
        if action == "birth_approve" and "intent" in arguments and (
                type(arguments["intent"]) is not str or len(arguments["intent"]) > 160):
            raise ValueError("Invalid birth approval intent")
        if action == "birth_reject" and "reason" in arguments and (
                type(arguments["reason"]) is not str or _REASON.fullmatch(arguments["reason"]) is None):
            raise ValueError("Invalid birth rejection reason")
        if action in {"termination_stage_a", "termination_stage_b"} and (
                type(arguments["intent"]) is not str or len(arguments["intent"]) > 160):
            raise ValueError("Invalid termination intent")
        if action == "lifecycle_control":
            if (type(arguments["action"]) is not str or arguments["action"] not in _LIFECYCLE_CONTROL_ACTIONS
                    or not _text(arguments["reason"], 160)
                    or type(arguments["scope"]) is not str or _SCOPE.fullmatch(arguments["scope"]) is None
                    or type(arguments["expires_at_ns"]) is not int
                    or not 0 < arguments["expires_at_ns"] <= 2**63 - 1):
                raise ValueError("Invalid lifecycle control")
        if action in {"deletion_authorize", "deletion_schedule"} and (
                type(arguments["scope"]) is not str or _SCOPE.fullmatch(arguments["scope"]) is None):
            raise ValueError("Invalid deletion scope")
        if action == "retained_storage_configure":
            cap, alert = arguments["capacity_bytes"], arguments["alert_remaining_bytes"]
            if type(cap) is not int or cap < 1 or type(alert) is not int or not 0 <= alert <= cap:
                raise ValueError("Invalid retained storage envelope")
        if action == "retained_storage_release":
            if (type(arguments["kind"]) is not str or _SCOPE.fullmatch(arguments["kind"]) is None
                    or type(arguments["released_bytes"]) is not int or arguments["released_bytes"] < 1):
                raise ValueError("Invalid retained storage release")
        if action == "resource_admissions_restore":
            measurement = arguments["measurement"]
            if (type(measurement) is not dict
                    or set(measurement) != {"source", "observed_at_ns", "safe_headroom"}
                    or type(measurement["source"]) is not str or not measurement["source"].strip()
                    or len(measurement["source"]) > 128
                    or type(measurement["observed_at_ns"]) is not int or measurement["observed_at_ns"] < 1
                    or type(measurement["safe_headroom"]) is not bool):
                raise ValueError("Invalid admission restore measurement")
        if action == "governance_change":
            if (type(arguments["action"]) is not str or arguments["action"] not in _GOVERNANCE_ACTIONS
                    or type(arguments["value"]) is not dict or len(canonical(arguments["value"])) > 4096):
                raise ValueError("Invalid governance change")

    def request(self, action, /, **arguments):
        return self.request_as(self.core.humans.admin_id, action, **arguments)

    def _human_actor(self, actor_human_id):
        if self.core.humans.is_admin(actor_human_id):
            return dict(_HUMAN_ACTOR)
        return {"kind": "human", "human_id": actor_human_id}

    def _receipt_visible(self, db, row, actor_human_id):
        if self.core.humans.is_admin(actor_human_id):
            return True
        owner_row = db.execute(
            "SELECT owner_human_id FROM receipt_history WHERE operation_id=?", (row["operation_id"],)
        ).fetchone()
        if owner_row is not None and owner_row[0] is not None:
            return owner_row["owner_human_id"] == actor_human_id
        member_id = row["member_id"]
        if member_id and _ID.fullmatch(member_id):
            return self.core.humans.member_creator(member_id) == actor_human_id
        return False

    @contextmanager
    def _status_index(self, deadline, operation=None):
        with domain_receipts.read_snapshot(self._database, deadline, control_lock=self._lock) as db:
            self._sync_sign_ins(operation, database=db)
            yield db

    def _lookup(self, actor, operation, deadline):
        """Serialize index reconciliation, then release the control lock before reading the journals."""
        with self._status_index(deadline, operation) as db:
            with db:
                self._reconcile_assignments(db, operation)
                self._reconcile_identities(db, op=operation)
                row = self._visible_receipt(db, operation, actor)
            if row and row["action"] == "model_recovery_fence" and row["state"] == "unknown":
                model_recovery.reconcile(self, row)
                row = self._visible_receipt(db, operation, actor)
            actions = _HUMAN_ACTIONS | _LIFECYCLE_MUTATIONS
            indexed = self._view(row) if row else None
            if row and row["owner_human_id"] and row["action"] in actions:
                indexed["actor_id"] = row["owner_human_id"]
        recovered = domain_receipts.lookup(self.core, actor, operation, actions, deadline=deadline, indexed=indexed)
        if not self.core.humans.is_active(actor):
            return _reply("rejected", reason="human_not_authorized")
        if recovered and recovered.get("reason") == "operation_pending" and recovered["state"] == "unknown":
            return _reply("unknown", recovered, "operation_pending")
        return _reply("known", recovered) if recovered else _reply("unknown", reason="operation_not_found")

    def _visible_receipt(self, db, operation, actor):
        row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (operation,)).fetchone()
        return row if row is not None and self._receipt_visible(db, row, actor) else None

    def _domain_reply(self, owner, action, arguments, reply):
        """Index terminal acknowledgements for ID-only lookup after a lost socket reply.

        Replay and authorization stay in the owning journal. The service index
        contains only identifiers, action names, a request digest and public
        outcome flags. Never copy private fields, notes or passwords.
        """
        op = arguments.get("operation_id")
        acknowledged = domain_receipts.acknowledgement(op, reply)
        if acknowledged is None:
            return reply
        now = time.time_ns()
        try:
            with self._database(timeout=0) as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM receipt_history WHERE operation_id=?", (op,)).fetchone():
                    return reply
                if self._receipts_closed(db):
                    return reply
                member = arguments.get("member_id", "")
                db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                           (op, digest([action, arguments]), action, member, "settled", now, now, canonical(acknowledged)))
                db.execute("INSERT INTO receipt_owners VALUES (?,?)", (op, owner))
                db.execute("INSERT INTO events(operation_id,member_id,state,at_ns) VALUES (?,?,?,?)",
                           (op, member, "settled", now))
        except (OSError, sqlite3.Error, ValueError):
            # An index failure cannot invalidate a committed decision or
            # swallow the only response containing an initial credential.
            return reply
        return reply

    def _human_request(self, action, arguments, *, actor_human_id):
        mutating = action in _HUMAN_MUTATIONS
        with (status_lock(self._human_lock) if mutating else nullcontext()), self._track_lifecycle(mutating=mutating) as active:
            if not active:
                return _reply("rejected", reason="service_stopping")
            if action == "humans":
                reply = self.core.list_humans(actor_human_id=actor_human_id)
                if reply["status"] != "known":
                    return reply
                humans = reply["result"]["humans"]
                version = digest([self._epoch, actor_human_id, humans])
                prior, start = parse_cursor(arguments.get("cursor", ""))
                if prior and (prior != version or start >= len(humans)):
                    return _reply("unknown", reason="snapshot_changed")
                end = start + 32
                return _reply("known", {"humans": humans[start:end],
                    "next_cursor": f"{version}:{end}" if len(humans) > end else ""})
            if action == "human_add":
                return self.core.add_human(
                    arguments["display_name"], arguments["linux_uid"], arguments["operation_id"],
                    actor_human_id=actor_human_id,
                )
            if action in {"human_suspend", "human_resume", "human_provision", "human_reset_password"}:
                return self.core.access.manage(actor_human_id, action, **arguments)
            if action == "human_remove_preview":
                return self.core.preview_human_removal(arguments["human_id"], actor_human_id=actor_human_id)
            if action == "human_remove":
                return self.core.remove_human(
                    arguments["human_id"], arguments["operation_id"], confirmation=arguments.get("confirmation"),
                    actor_human_id=actor_human_id,
                )
            if action == "human_leave_request":
                return self.core.request_human_leave(actor_human_id=actor_human_id)
            if action == "human_leave_confirm":
                return self.core.confirm_human_leave(
                    arguments["confirmation"], arguments["operation_id"],
                    actor_human_id=actor_human_id,
                )
            return self.core.departure_status(arguments.get("human_id"), actor_human_id=actor_human_id)

    def request_as(self, actor_human_id, action, /, **arguments):
        deadline = time.monotonic() + _CONTROL_WAIT_SECONDS
        return self._dispatch(actor_human_id, action, arguments, deadline)

    def _dispatch(self, actor_human_id, action, arguments, control_deadline):
        if not self._opened:
            raise RuntimeError("Service is not open")
        try:
            deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
            with status_reads(deadline):
                active = self._retry_status_read(deadline, lambda: self.core.humans.is_active(actor_human_id))
                if not active and (action != "human_leave_confirm" or self.core.humans.get(actor_human_id) is None):
                    return _reply("rejected", reason="human_not_authorized")
                is_admin = self.core.humans.is_admin(actor_human_id)
                self._validate(action, arguments)
                if not is_admin and (action in _ADMIN_ONLY_ACTIONS or
                                     action == "habitat_configure" and "nested_virtualization" in arguments):
                    return _reply("rejected", reason="admin_required")
                if "member_id" in arguments and (
                        action in _CREATOR_ONLY_MEMBER_ACTIONS
                        or action in _CREATOR_OR_ADMIN_MEMBER_ACTIONS and not is_admin):
                    if not (action == "habitat_configure" and is_admin
                            and set(arguments) - {"member_id", "operation_id"} == {"nested_virtualization"}):
                        creator = self._retry_status_read(
                            deadline, lambda: self.core.humans.member_creator(arguments["member_id"]))
                        if creator != actor_human_id:
                            return _reply("rejected", reason="member_creator_required")
            if action in _HUMAN_ACTIONS:
                deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
                mutating = action in _HUMAN_MUTATIONS
                with domain_receipts.request(actor_human_id, action, arguments, deadline=deadline,
                                             authorize=lambda: self.core.humans.is_active(actor_human_id)):
                    reply = self._retry_control_write(
                        deadline, lambda: self._human_request(action, arguments, actor_human_id=actor_human_id)
                    ) if mutating or action == "humans" else self._human_request(
                        action, arguments, actor_human_id=actor_human_id)
                return self._domain_reply(actor_human_id, action, arguments, reply)
            if action in model_settings.ACTIONS:
                with self._track_lifecycle(mutating=action == "connection_configure") as active:
                    if not active:
                        return _reply("rejected", reason="service_stopping")
                    return model_settings.handle(self, actor_human_id, action, arguments)
            if action in {"member_create", "member_remove", "member_rename"}:
                deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
                with (domain_receipts.request(actor_human_id, action, arguments, deadline=deadline,
                                              authorize=lambda: self.core.humans.is_active(actor_human_id)),
                      self.core.humans.identity_guard(), self._track_lifecycle(mutating=True) as admitted):
                    if not admitted or not domain_receipts.authorized():
                        return _reply("rejected", reason="service_access_unavailable")
                    return self._retry_control_write(
                        deadline, lambda: self._identity_command(action, arguments, actor_human_id))
            if action in _MUTATIONS:
                with control_waits(deadline):
                    return self._submit(action, arguments, owner_human_id=actor_human_id)
            if action in _LIFECYCLE_ACTIONS:
                deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
                with domain_receipts.request(actor_human_id, action, arguments, deadline=deadline,
                                             authorize=lambda: self.core.humans.is_active(actor_human_id)):
                    reply = self._retry_control_write(
                        deadline, lambda: self._lifecycle_request(action, arguments, actor_human_id=actor_human_id))
                if action in status_pages.DETAILS:
                    return status_pages.detail(self._epoch, actor_human_id, action, arguments, reply, FRAME_BYTES)
                if action == "state_loss_continue" and reply["status"] == "known":
                    result = reply["result"]
                    item = result.get("disclosure")
                    reply = {**reply, "result": {
                        **result, "disclosure_count": len(result["disclosures"]),
                        "disclosures": [item] if item else [], "history_action": "state_loss_disclosures"}}
                return self._domain_reply(actor_human_id, action, arguments, reply)
            if action in {"mailbox_status", "mailbox_configure", "mailbox_disable"}:
                with self._track_lifecycle(mutating=action != "mailbox_status") as active:
                    if not active:
                        return _reply("rejected", reason="service_stopping")
                    return self._mailbox_request(action, arguments, actor_human_id=actor_human_id)
            if action == "account_status":
                # Only this explicit check opens the credential store. Never project
                # a provider's raw status (which may include email and client ID).
                with self._track_lifecycle(mutating=False):
                    account_id = arguments["account_id"]
                    try:
                        store = self.core._accounts
                        account = store.account(store.read(), account_id)
                        if self.core._account_owner(account) != actor_human_id:
                            return _reply("rejected", reason="account_unavailable")
                        if self.core._codex.applies(account):
                            check = self.core._codex.summary(account)
                            return _reply("known", {"account_id": account_id, "state": (
                                "ready" if check["eligible"] else "auth_required" if not account.get("codex_linked")
                                else "unknown"), "reason": check["reason"]})
                        access = self.core.account_access(account_id, actor_human_id=actor_human_id)
                        result = None if self._sign_in.busy(account_id) else access.status()
                        state = result.get("state") if type(result) is dict else "unknown"
                    except (AuthRequired, RefreshUnknown):
                        state = "unknown"
                    return _reply("known", {"account_id": account_id,
                        "state": state if state in ("ready", "auth_required") else "unknown"})
            if action == "subscription_check":
                with self._track_lifecycle(mutating=True) as active:
                    if not active:
                        return _reply("rejected", reason="service_stopping")
                    account = self.core._accounts.account(self.core._accounts.read(), arguments["account_id"])
                    if self.core._account_owner(account) != actor_human_id:
                        return _reply("rejected", reason="account_unavailable")
                    return self._subscriptions.check(arguments["account_id"])
            if action == "resume_allocation":
                with self._track_lifecycle(mutating=True) as active:
                    if not active:
                        return _reply("rejected", reason="service_stopping")
                    return self._resume_allocation(arguments["member_id"], arguments["operation_id"])
            if action in {"preview_deployment", "habitat_capacity"}:
                if action == "habitat_capacity" and "member_id" in arguments and not is_admin:
                    if self.core.humans.member_creator(arguments["member_id"]) != actor_human_id:
                        return _reply("rejected", reason="member_creator_required")
                with self._track_lifecycle(mutating=False):
                    read = self.core.preview_deployment if action == "preview_deployment" else self.core.habitat_capacity
                    return _reply("known", read(**arguments))
            if action == "habitat_suggest":
                with self._track_lifecycle(mutating=False):
                    return self.core.habitat_suggestion(arguments["member_id"])
            if action == "recovery_export_metadata":
                with self._track_lifecycle(mutating=True) as active:
                    if not active:
                        return _reply("rejected", reason="service_stopping")
                    return self.core.export_recovery(arguments["destination"], arguments["operation_id"],
                                                     members=[], authorize=lambda member: False)
            if action == "snapshot" and arguments.get("health_only"):
                return _reply("known", {"service": self._health()})
            if action in {"snapshot", "snapshot_page", "accounts", "resources"}:
                deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
                with status_reads(deadline), self._track_lifecycle(mutating=False):
                    return self._retry_status_read(deadline, lambda: self._status_snapshot(
                        action, arguments, actor_human_id=actor_human_id, is_admin=is_admin))
            if action in {"events", "lookup"}:
                # Leave the minimum client wait for serialization and return.
                deadline = control_deadline - _MIN_CLIENT_WAIT_SECONDS
                with status_reads(deadline), self._track_lifecycle(mutating=False):
                    if action == "events":
                        return self._events(arguments["cursor"], deadline, actor_human_id=actor_human_id)
                    return self._lookup(actor_human_id, arguments["operation_id"], deadline)
            if action == "habitat" or action in _CONVERSATION_READS:
                with status_reads(deadline), self._track_lifecycle(mutating=False):
                    if action == "habitat":
                        return self._retry_status_read(deadline, lambda: self._habitat_read(arguments))
                    from .chat import handle
                    return self._retry_status_read(deadline, lambda: handle(
                        self, action, arguments, actor_human_id=actor_human_id))
            if action in _CONVERSATIONS:
                from .chat import handle
                with self._track_lifecycle(mutating=True) as admitted:
                    if not admitted:
                        return _reply("rejected", reason="service_stopping")
                    return handle(self, action, arguments, actor_human_id=actor_human_id)
            with self._lock:
                if action in {"login_start", "login_cancel"}:
                    self._sync_sign_ins()
                if action == "model_recovery_fence":
                    return model_recovery.fence(self, arguments)
                if action == "model_recovery_check":
                    return model_recovery.check(self, **arguments)
                if action == "recovery_status":
                    return _reply("known", self.core.recovery_status())
                if action == "recovery_lookup":
                    return self.core.lookup_recovery(arguments["operation_id"])
                if action in _ACCOUNT_MUTATIONS:
                    return self._account_command(action, arguments, actor_human_id=actor_human_id)
                if action == "connections":
                    return _reply("known", self.core.connections_snapshot(actor_human_id=actor_human_id))
                if action == "connection_set_default":
                    if self.core.default_connection(actor_human_id=actor_human_id) != arguments["expected_default"]:
                        return _reply("rejected", reason="stale_default_connection")
                    return _reply("known", self.core.set_default_connection(
                        arguments.get("connection_id"), clear=arguments.get("clear", False),
                        actor_human_id=actor_human_id))
                if action == "connection_origin":
                    route = self.core.connection(arguments["connection_id"], actor_human_id=actor_human_id)
                    if route["provider"] != "Custom":
                        return _reply("rejected", reason="invalid_service_request")
                    endpoint = urlsplit(route["endpoint"])
                    return _reply("known", {"connection_id": route["connection_id"],
                                            "origin": endpoint.scheme + "://" + endpoint.netloc})
                if action == "connection_register":
                    if (arguments.pop("create_only", False)
                            and arguments["connection_id"] in self.core.registered_connection_ids()):
                        return _reply("rejected", reason="connection_already_registered")
                    try:
                        provider = arguments["provider"]
                        if subscription_route(arguments) and provider != "OpenAI":
                            if set(arguments) != {"provider", "auth_method", "connection_id", "model"}:
                                raise ValueError("Invalid client subscription route")
                            if provider == COPILOT:
                                if not self.core._copilot_python:
                                    return _reply("rejected", reason="copilot_adapter_unavailable")
                                registered = self.core.register_copilot(
                                    arguments["connection_id"], model=arguments["model"],
                                    actor_human_id=actor_human_id)
                            else:
                                if provider not in self.core._coding_clients:
                                    return _reply("rejected", reason="coding_cli_unavailable")
                                registered = self.core.register_coding_cli(
                                    arguments["connection_id"], provider=provider, model=arguments["model"],
                                    actor_human_id=actor_human_id)
                        elif subscription_route(arguments):
                            if not is_admin:
                                return _reply("rejected", reason="codex_admin_only")
                            if set(arguments) - {"provider", "auth_method", "connection_id", "model", "reasoning_effort"}:
                                raise ValueError("Invalid Codex subscription route")
                            registered = self.core.register_openai(
                                arguments["connection_id"],
                                model=arguments.get("model"),
                                reasoning_effort=arguments.get("reasoning_effort", "max"),
                                actor_human_id=actor_human_id,
                            )
                        else:
                            registered = self.core.register_api_key(
                                arguments["connection_id"],
                                arguments["provider"],
                                model=arguments.get("model"),
                                reasoning_effort=arguments.get("reasoning_effort"),
                                endpoint=arguments.get("endpoint"),
                                protocol=arguments.get("protocol"),
                                auth_method=arguments.get("auth_method"),
                                allow_env=arguments.get("allow_env", False),
                                actor_human_id=actor_human_id,
                            )
                    except ConnectionConflict as error:
                        saved = {key: error.saved[key] for key in (
                            "connection_id", "provider", "model", "protocol", "auth_method",
                            "reasoning_effort", "allow_env") if key in error.saved}
                        saved["resolution"] = "Use the saved settings or choose a new connection ID."
                        return _reply("rejected", saved, error.reason)
                    except ApiKeyRegistrationError as error:
                        return _reply("rejected", reason=error.reason)
                    return _reply("known", {key: registered[key] for key in (
                        "connection_id", "provider", "model", "protocol", "auth_method",
                        "reasoning_effort", "allow_env") if key in registered})
                if action == "connection_set_key":
                    # Never persist or echo the raw key in receipts, events, or replies.
                    try:
                        outcome = self.core.set_api_key(arguments["connection_id"], arguments["api_key"],
                                                        create_only=arguments.get("create_only", False),
                                                        actor_human_id=actor_human_id)
                    except FileExistsError:
                        return _reply("rejected", reason="connection_key_changed")
                    return _reply("known", {
                        "connection_id": outcome["connection_id"],
                        "provider": outcome["provider"],
                        "state": outcome["state"],
                    })
                if action == "connection_remove_key":
                    outcome = self.core.remove_api_key(arguments["connection_id"], actor_human_id=actor_human_id)
                    return _reply("known", {
                        "connection_id": outcome["connection_id"],
                        "provider": outcome["provider"],
                        "state": outcome["state"],
                        "removed": outcome["removed"],
                    })
                if action == "connection_bind_member":
                    return _reply("known", self.core.bind_model(
                        arguments["member_id"], arguments["connection_id"], actor_human_id=actor_human_id))
                if action == "resource_events":
                    if "member_id" in arguments and not is_admin:
                        if self.core.humans.member_creator(arguments["member_id"]) != actor_human_id:
                            return _reply("rejected", reason="member_creator_required")
                    if "member_id" not in arguments and not is_admin:
                        return _reply("rejected", reason="admin_required")
                    return self.core.resource_events(arguments["cursor"], arguments.get("member_id"))
                if action == "login_status":
                    return self._sign_in.lookup(
                        arguments["operation_id"], include_url=True,
                        owner_human_id=actor_human_id,
                    )
                if action == "read":
                    outcome = self.core.brain(arguments["member_id"], "read")
                    return _reply(outcome["status"], _summary(outcome), outcome.get("reason"))
                raise ValueError("Unsupported service request")
        except ModelNotConfigured:
            return _reply("rejected", reason="model_not_configured")
        except (ValueError, TypeError, KeyError, RecursionError):
            return _reply("rejected", reason="invalid_service_request")
        except PermissionError:
            return _reply("rejected", reason="service_access_unavailable")
        except ConversationStoreMalformed as error:
            report = error.report()
            result = {"preserved": True, "store": report["store"]}
            if "detail" in report:
                result["detail"] = report["detail"]
            return _reply("rejected", result, error.reason)
        except (OSError, sqlite3.Error) as error:
            busy = (isinstance(error, (domain_receipts.ReadDeadline, StatusReadDeadline))
                    or isinstance(error, sqlite3.Error) and failure_state(error) == "busy")
            if busy and (action in _CONVERSATION_READS or action in {
                    "lookup", "events", "snapshot", "snapshot_page", "accounts", "resources",
                    "lifecycle_status", "birth_status", "humans", "habitat"}):
                return _reply("unknown", reason="status_read_busy")
            return _reply("unknown", reason="service_storage_unavailable")

    def _habitat_read(self, arguments):
        outcome = self.core.execute("habitats", "read", arguments)
        habitat = (outcome.get("result") or {}).get("habitat") or {}
        view = _summary(outcome)
        view["defaults"] = hardware_defaults(self.core)
        view["decision_model_configured"] = self.core._decision_model is not None
        view.update({key: habitat[key] for key in (
            "memory_mb", "vcpus", "disk_bytes", "data_disk_bytes", "host_port_start", "host_port_end",
            "external_network", "host_filesystem_shared", "nested_virtualization", "io_error") if key in habitat})
        if outcome["status"] == "known":
            view["cgroup"] = self.core.habitat_telemetry(arguments["member_id"])
        return _reply(outcome["status"], view, outcome.get("reason"))

    def _lifecycle_request(self, action, arguments, *, actor_human_id=None):
        """Dispatch named-human lifecycle, storage, governance, and state-loss RPCs.

        Requests always run as the authenticated human (never caller-supplied
        actors). Private birth notes never enter service receipts, events, or
        snapshots; Core's own durable stores own three-way privacy and idempotency.
        """
        mutating = action in _LIFECYCLE_MUTATIONS
        with self._track_lifecycle(mutating=mutating) as admitted:
            if not admitted:
                return _reply("rejected", reason="service_stopping")
            resolved_id = self.core.humans.admin_id if actor_human_id is None else actor_human_id
            actor = self._human_actor(resolved_id)
            if action == "birth_submit":
                return self.core.submit_birth_request(dict(arguments), actor=actor)
            if action == "birth_precheck":
                return self.core.precheck_birth_request(
                    arguments["request_id"], arguments["operation_id"], actor=actor)
            if action == "birth_approve":
                extra = {"intent": arguments["intent"]} if "intent" in arguments else {}
                return self.core.approve_birth_request(
                    arguments["request_id"], arguments["operation_id"], actor=actor, **extra)
            if action == "birth_withdraw":
                return self.core.withdraw_birth_request(
                    arguments["request_id"], arguments["operation_id"], actor=actor)
            if action == "birth_reject":
                return self.core.reject_birth_request(
                    arguments["request_id"], arguments["operation_id"], actor=actor,
                    reason=arguments.get("reason"))
            if action == "birth_clock_stop":
                return self.core.stop_birth_clock(
                    arguments["request_id"], arguments["operation_id"], actor=actor, channel="in_reef")
            if action == "birth_reorder":
                return self.core.reorder_birth_queue(
                    arguments["operation_id"], actor=actor, request_id=arguments.get("request_id"))
            if action == "birth_status":
                return self.core.birth_request_status(arguments.get("request_id"), actor=actor)
            if action == "birth_reviewer_note_read":
                return self.core.read_birth_reviewer_note(arguments["request_id"], actor=actor)
            if action == "birth_reviewer_note_delete":
                return self.core.delete_birth_reviewer_note(
                    arguments["request_id"], arguments["operation_id"], actor=actor)
            if action == "birth_record_delete":
                return self.core.delete_birth_record(
                    arguments["request_id"], arguments["operation_id"], actor=actor)
            if action == "lifecycle_status":
                target = arguments.get("member_id")
                if not self.core.humans.is_admin(resolved_id):
                    if target is not None and self.core.humans.member_creator(target) != resolved_id:
                        return _reply("rejected", reason="member_creator_required")
                status = self.core.decision_status(target)
                if not self.core.humans.is_admin(resolved_id) and status.get("status") == "known":
                    births = self.core.birth_request_status(actor=actor)
                    result = dict(status["result"])
                    result["queued_births"] = (births.get("result") or {}).get("queue", [])
                    return _reply("known", result)
                return status
            if action == "lifecycle_control":
                return self.core.execute_decision(
                    arguments["action"], arguments["operation_id"], actor=actor,
                    member_id=arguments["member_id"], reason=arguments["reason"],
                    scope=arguments["scope"], expires_at_ns=arguments["expires_at_ns"])
            if action in {"termination_stage_a", "termination_stage_b"}:
                return self.core.execute_decision(
                    action, arguments["operation_id"], actor=actor,
                    member_id=arguments["member_id"], intent=arguments["intent"],
                    stage_a_id=arguments.get("stage_a_id"))
            if action == "termination_withdraw":
                return self.core.execute_decision(
                    "withdraw_termination", arguments["operation_id"], actor=actor,
                    member_id=arguments["member_id"], stage_a_id=arguments["stage_a_id"])
            if action == "termination_clock_stop":
                return self.core.stop_termination_clock(
                    arguments["member_id"], arguments["operation_id"], actor=actor, channel="in_reef",
                    stage_a_id=arguments["stage_a_id"])
            if action == "deletion_authorize":
                return self.core.execute_decision(
                    "authorize_deletion", arguments["operation_id"], actor=actor,
                    member_id=arguments["member_id"], scope=arguments["scope"])
            if action == "deletion_schedule":
                return self.core.execute_decision(
                    "schedule_deletion", arguments["operation_id"], actor=actor,
                    member_id=arguments["member_id"], scope=arguments["scope"])
            if action == "retained_storage_configure":
                return self.core.configure_retained_storage(
                    arguments["capacity_bytes"], arguments["alert_remaining_bytes"],
                    arguments["operation_id"])
            if action == "retained_storage_release":
                return self.core.observe_retained_release(
                    arguments["kind"], arguments["reference"], arguments["released_bytes"],
                    arguments["operation_id"])
            if action == "resource_admissions_restore":
                return self.core.restore_resource_admissions(
                    arguments["measurement"], arguments["operation_id"])
            if action == "governance_change":
                return self.core.change_governance(
                    arguments["action"], arguments["operation_id"], actor=actor,
                    value=arguments["value"])
            if action == "private_state_inspect":
                return self.core.inspect_private_state(arguments["member_id"], actor=actor)
            if action == "state_loss_disclosures":
                return self.core.state_loss_disclosures(arguments["member_id"], actor=actor)
            return self.core.continue_after_private_state_loss(
                arguments["member_id"], operation_id=arguments["operation_id"])

    def _accounts_page(self, cursor, *, actor_human_id=None):
        snapshot = status_pages.registrations(self.core.accounts_snapshot(actor_human_id=actor_human_id))
        accounts = sorted(snapshot["accounts"], key=lambda item: item["account_id"])
        bindings = sorted(snapshot["bindings"], key=lambda item: item["member_id"])
        version = digest([self._epoch, accounts, bindings])
        if _ID.fullmatch(cursor):
            # An old account-only cursor cannot safely position the binding list.
            return _reply("unknown", reason="snapshot_changed")
        prior, start = parse_cursor(cursor)
        if prior and prior != version:
            return _reply("unknown", reason="snapshot_changed")
        if start and start >= max(len(accounts), len(bindings)):
            raise ValueError("Invalid account offset")
        # A CLI catalog can make a single registration much larger than a label.
        end = start + 32
        while len(canonical([accounts[start:end], bindings[start:end]])) > 120 * 1024:
            end -= 1
            if end == start:
                return _reply("unknown", reason="status_item_too_large")
        more = max(len(accounts), len(bindings)) > end
        return _reply("known", {"accounts": accounts[start:end], "bindings": bindings[start:end],
            "available": {"accounts": len(accounts), "bindings": len(bindings)}, "version": version,
            "next_cursor": f"{version}:{end}" if more else ""})

    @staticmethod
    def _resource_projection(snapshot):
        """Keep global status transportable; member reads give narrower detail."""
        snapshot = dict(snapshot, activities=list(snapshot.get("activities", [])),
                        observations=list(snapshot.get("observations", [])))
        retained = dict(snapshot.get("retained_storage") or {})
        snapshot["retained_storage"] = retained
        retained["obligations"] = list(retained.get("obligations", []))
        fields = {"activities": snapshot["activities"], "observations": snapshot["observations"],
                  "obligations": retained["obligations"]}
        upstream = snapshot.get("snapshot_truncated", {})
        totals = {name: upstream.get(name, {}).get("available", len(rows)) for name, rows in fields.items()}
        window = snapshot.get("member_window") or {}
        totals["activities"] = max(totals["activities"], window.get("available_in_window", 0))
        counts = {name: upstream.get(name, {}).get("available_in_window", len(rows))
                  for name, rows in fields.items()}
        for rows in fields.values():
            del rows[128:]
        while True:
            snapshot["snapshot_truncated"] = {**upstream, **{name: {"available": totals[name],
                "available_in_window": counts[name], "returned": len(rows)}
                for name, rows in fields.items() if totals[name] > len(rows)}}
            if len(canonical({"request_id": "0" * 32, **_reply("known", snapshot)})) + 1 <= FRAME_BYTES:
                return snapshot
            if snapshot["activities"] and snapshot["activities"][-1]["state"] == "ended":
                snapshot["activities"].pop()
            else:
                largest = max(fields.values(), key=len)
                if not largest:
                    raise ValueError("Resource metadata exceeds its transport budget")
                largest.pop()

    def _sync_sign_ins(self, operation=None, *, database=None):
        """Project safe login state into the existing durable event cursor.

        Polling the attempt owner never opens a browser or repeats an exchange.
        Snapshot/event reads materialize changes before handing out a cursor.
        """
        with (self._database() if database is None else nullcontext(database)) as db:
            clause, args = (" AND operation_id=?", (operation,)) if operation else ("", ())
            rows = db.execute("SELECT * FROM receipts WHERE action IN ('login_start','login_cancel') "
                              "AND state IN ('unknown','accepted','running')" + clause, args).fetchall()
            for row in rows:
                if row["action"] == "login_cancel":
                    original = self._sign_in.cancellation(row["operation_id"])
                    if original:
                        target, outcome = original
                        request = {"operation_id": row["operation_id"], "target_operation_id": target}
                        if outcome["status"] == "known" and digest(["login_cancel", request]) == row["request_hash"]:
                            self._update(db, row["operation_id"], "", "settled", outcome)
                    continue
                attempt = self._sign_in.lookup(row["operation_id"]).get("result")
                if attempt is None:
                    continue
                outcome = _reply("known", attempt)
                state = ("running" if attempt["state"] in {"starting", "waiting"} else
                         "unknown" if attempt["state"] == "unknown" else "settled")
                if row["state"] != state or json.loads(row["outcome"]) != outcome:
                    self._update(db, row["operation_id"], "", state, outcome)

    def _recorded_account(self, action, arguments, *, actor_human_id=None):
        request = {"action": _LOCAL_ACCOUNT_ACTIONS[action],
                   **{key: value for key, value in arguments.items() if key != "operation_id"}}
        if (action == "account_register" and actor_human_id is not None
                and not self.core.humans.is_admin(actor_human_id)):
            request["owner_human_id"] = actor_human_id
        accounts = self.core._accounts
        return accounts.receipt(accounts.read(), arguments["operation_id"], request)

    def _reconcile_assignments(self, db, op=None):
        """Repair service receipts from the authoritative registry without dispatching a bind."""
        suffix, args = (" AND operation_id=?", (op,)) if op else ("", ())
        rows = db.execute("SELECT * FROM receipts WHERE action='connection_assign' "
                          "AND state IN ('accepted','unknown')" + suffix, args).fetchall()
        for row in rows:
            member = row["member_id"]
            try:
                arguments = json.loads(row["outcome"]).get("pending_assignment")
                if type(arguments) is not dict:
                    continue
                self._validate("connection_assign", arguments)
                if (arguments["operation_id"] != row["operation_id"] or arguments["member_id"] != member
                        or digest(["connection_assign", arguments]) != row["request_hash"]):
                    continue
                outcome = self._recorded_account("connection_assign", arguments)
                if outcome is None:
                    # The registry must durably record intent before the brain
                    # journal can change. Confirm both original counters as well.
                    binding = self.core.member_account(member)
                    if binding["state"] == "pending" or binding["version"] != arguments["expected_version"]:
                        continue
                    observed = self.core._read_brain(member)
                    if (observed["status"] != "known" or
                            observed["result"]["brain"]["generation"] != arguments["expected_generation"]):
                        continue
                    outcome = _reply("rejected", reason="assignment_not_applied")
                if outcome["status"] == "unknown" or outcome.get("reason") == "operation_conflict":
                    continue
            except (KeyError, ValueError, OSError, sqlite3.Error, TypeError, RecursionError):
                continue
            self._update(db, row["operation_id"], member, "settled", outcome)

    def _local_account(self, action, arguments, *, recovering=False, actor_human_id=None):
        """Only a confirmed local binding intent permits continuation after an interruption."""
        op = arguments["operation_id"]
        uncertain = _reply("unknown", {"operation_id": op}, "account_action_unconfirmed")

        def recorded():
            return (self._recorded_account(action, arguments, actor_human_id=actor_human_id)
                    or _reply("unknown", reason="operation_not_found"))

        try:
            if recovering:
                original = recorded()
                if original["status"] != "unknown":
                    return original
                if action not in {"account_bind", "connection_assign"} or original["reason"] != "account_binding_unresolved":
                    return uncertain
            if action == "account_register":
                return self.core.register_account(**arguments, actor_human_id=actor_human_id)
            if action == "connection_assign":
                outcome = self.core.assign_connection(**arguments, actor_human_id=actor_human_id)
            else:
                outcome = self.core.bind_account(**arguments, actor_human_id=actor_human_id)
            if recovering and outcome["status"] == "rejected":
                # A transient refusal before the binding transaction cannot
                # resolve an earlier durable intent. Only the registry can.
                durable = recorded()
                return uncertain if durable["status"] == "unknown" else durable
            return outcome
        except (ValueError, PermissionError, OSError, sqlite3.Error) as error:
            try:
                durable = recorded()
            except (ValueError, OSError, sqlite3.Error):
                return uncertain
            if durable["status"] != "unknown":
                return durable
            if (not recovering and durable["reason"] == "operation_not_found"
                    and isinstance(error, (ValueError, PermissionError))):
                return _reply("rejected", reason="account_action_unavailable")
            return uncertain

    def _reconcile_identities(self, db, *, op=None, member=None, requested=None):
        """Match both service and registry fingerprints without storing a display name."""
        query = """SELECT r.*, o.owner_human_id FROM receipts r JOIN receipt_owners o USING(operation_id)
                   WHERE r.state='unknown' AND r.action IN ('member_rename','member_remove')"""
        where, values = (" AND r.operation_id=?", (op,)) if op else (
            (" AND r.member_id=?", (member,)) if member else ("", ()))
        for row in db.execute(query + where, values).fetchall():
            target, original = row["member_id"], row["operation_id"]
            action, owner = row["action"], row["owner_human_id"]
            try:
                proof = self.core.members.inspect_identity_change(
                    self.core.context, original, action.removeprefix("member_"), target)
                if proof.status != "known" or self.core.humans.member_creator(target) != owner:
                    continue
                identity = proof.result["member"]
                fields = {"member_id": target, "operation_id": original}
                registry = {"member_id": target}
                if action == "member_rename":
                    name = (requested["display_name"] if requested and requested["operation_id"] == original
                            else identity["name"])
                    fields["display_name"] = registry["name"] = name
                else:
                    fields["confirm_member_id"] = target
                if (digest([owner, action, fields]) != row["request_hash"]
                        or digest(registry) != proof.result["arguments_hash"]):
                    continue
                reply = _reply("known", {"operation_id": original, "member_id": target,
                                        "identity_state": identity["identity_state"]})
                self._update(db, original, target, "settled", reply)
            except (ValueError, KeyError, OSError, sqlite3.Error, TypeError):
                continue

    def _identity_command(self, action, arguments, actor):
        """Record only the identity transition. Keep names and initial notes in the registry."""
        op = arguments["operation_id"]
        member = arguments.get("member_id", "")
        fingerprint = digest([actor, action, arguments])
        if member and self.core.humans.member_creator(member) != actor:
            return _reply("rejected", reason="member_creator_required")
        if action == "member_remove" and arguments["confirm_member_id"] != member:
            return _reply("rejected", reason="confirmation_required")
        if action in {"member_create", "member_rename"} and not _text(arguments["display_name"], 80):
            return _reply("rejected", reason="invalid_member_name")
        if action == "member_create":
            note = arguments["initial_note"]
            if type(note) is not str or not note.strip() or len(note) > 4096 or "\x00" in note:
                return _reply("rejected", reason="invalid_initial_note")
            self.core.connection(arguments["connection_id"], actor_human_id=actor)
        with status_lock(self._lock), self._database(timeout=0) as db:
            if member:
                self._reconcile_identities(db, member=member, requested=arguments)
            row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
            if row:
                if row["request_hash"] != fingerprint or not self._receipt_visible(db, row, actor):
                    return _reply("rejected", reason="operation_conflict")
                return _receipt_data(row) if row["state"] == "settled" else _reply(
                    "unknown", {"operation_id": op}, "original_operation_unresolved")
            if member and (member in self._active or member in self._controls or db.execute(
                    "SELECT 1 FROM receipts WHERE member_id=? AND state IN ('accepted','running','unknown') LIMIT 1",
                    (member,)).fetchone()):
                return _reply("rejected", reason="member_busy")
            if self._receipts_closed(db):
                return _reply("rejected", reason="service_receipt_capacity_unavailable")
            now = time.time_ns()
            db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                       (op, fingerprint, action, member, "accepted", now, now, canonical({})))
            db.execute("INSERT INTO receipt_owners VALUES (?,?)", (op, actor))
            self._update(db, op, member, "accepted", {}, now)
        domain_receipts.admitted(op)
        try:
            if action == "member_create":
                result = self.core.create_member(arguments["display_name"], arguments["initial_note"], op,
                    connection_id=arguments["connection_id"], actor_human_id=actor)
            elif action == "member_rename":
                result = self.core.rename_member(member, arguments["display_name"], op)
            else:
                result = self.core.remove_member(member, op)
            identity = (result.get("result") or {}).get("member") or {}
            member = identity.get("member_id", member)
            reply = _reply(result["status"], {"operation_id": op, "member_id": member,
                "identity_state": identity.get("identity_state")}, result.get("reason"))
        except (PermissionError, ValueError, TypeError, KeyError, OSError, sqlite3.Error):
            # Registration may have crossed its durable boundary before a binding failed.
            reply = _reply("unknown", {"operation_id": op}, "original_operation_unresolved")
        def settle(db):
            db.execute("UPDATE receipts SET member_id=? WHERE operation_id=?", (member, op))
            self._update(db, op, member, "unknown" if reply["status"] == "unknown" else "settled", reply)

        self._locked_receipts(settle)
        return reply

    def _account_command(self, action, arguments, *, actor_human_id=None):
        """Reserve a global operation identity before local account effects."""
        owner = self.core.humans.admin_id if actor_human_id is None else actor_human_id
        is_admin = self.core.humans.is_admin(owner)
        op, member = arguments["operation_id"], arguments.get("member_id", "")
        fingerprint = digest([action, arguments])
        # Only the strict, non-secret connection_assign schema may be retained.
        pending = {"pending_assignment": arguments} if action == "connection_assign" else {}
        if action == "account_register" and not is_admin and arguments.get("provider", "OpenAI") == "OpenAI":
            return _reply("rejected", reason="codex_admin_only")
        if action in {"account_refresh", "account_verify", "account_logout", "login_start"}:
            try:
                account = self.core._accounts.account(self.core._accounts.read(), arguments["account_id"])
            except ValueError:
                return _reply("rejected", reason="account_unavailable")
            if self.core._account_owner(account) != owner:
                return _reply("rejected", reason="account_unavailable")
        with self._database() as db:
            if pending:
                self._reconcile_assignments(db, op)
            row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
            if row:
                if not self._receipt_visible(db, row, owner):
                    return _reply("rejected", reason="operation_conflict")
                if row["request_hash"] != fingerprint:
                    return _reply("rejected", reason="operation_conflict")
                prior = _receipt_data(row)
                if prior is None:
                    return _reply("unknown", reason="receipt_unavailable")
                if row["state"] == "refused":
                    return _reply("rejected", reason=receipt_outcome(prior)["reason"])
                if action in _LOCAL_ACCOUNT_ACTIONS and (
                        row["state"] in {"unknown", "accepted"} or prior.get("reason") == "account_action_unavailable"
                        and self.core.account_lookup(op)["reason"] == "account_binding_unresolved"):
                    outcome = self._local_account(action, arguments, recovering=True, actor_human_id=owner)
                    if outcome["status"] == "unknown":
                        self._update(db, op, member, "unknown", {**outcome, **pending})
                    else:
                        self._update(db, op, member, "settled", outcome)
                    return outcome
                if prior.get("details_expired"):
                    return _reply(prior["status"], {"operation_id": op, "details_expired": True},
                                  prior.get("reason"))
                if row["state"] == "settled" and prior.get("status") == "rejected":
                    return prior
                if action == "login_start":
                    return self._sign_in.lookup(op, include_url=True, owner_human_id=owner)
                if row["state"] == "settled":
                    return json.loads(row["outcome"])
                return _reply("unknown", {"operation_id": op}, "original_operation_unresolved")
            if self._closing:
                return _reply("rejected", reason="service_stopping")
            if action in {"account_bind", "connection_assign"}:
                if member in self._active or member in self._controls:
                    return _reply("rejected", reason="member_busy")
                if db.execute("SELECT 1 FROM receipts WHERE member_id=? AND state IN ('unknown','accepted','running') LIMIT 1",
                              (member,)).fetchone():
                    return _reply("rejected", reason="original_operation_unresolved")
            if action != "login_cancel" and self._receipts_closed(db):
                return self._capacity_refusal(db, op, fingerprint, action, member, owner)
            now = time.time_ns()
            db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                       (op, fingerprint, action, member, "accepted", now, now, canonical({})))
            db.execute("INSERT OR IGNORE INTO receipt_owners VALUES (?,?)", (op, owner))
            self._update(db, op, member, "accepted", pending, now)
        if action in {"account_refresh", "account_verify", "account_logout"}:
            worker = threading.Thread(target=self._maintain_account, args=(action, op, arguments["account_id"], owner),
                                      name="reef-account-maintenance-" + op, daemon=False)
            self._workers[op] = worker
            try:
                worker.start()
            except RuntimeError:
                self._workers.pop(op, None)
                with self._database() as db:
                    self._update(db, op, "", "settled", _reply("rejected", reason="worker_unavailable"))
            with self._database() as db:
                return _reply("known", self._view(db.execute(
                    "SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()))
        try:
            if action in _LOCAL_ACCOUNT_ACTIONS:
                outcome = self._local_account(action, arguments, actor_human_id=owner)
            elif action == "login_start":
                store = self.core._accounts
                account = store.account(store.read(), arguments["account_id"])
                provider = account.get("provider", "OpenAI")
                if provider in CODING_PROVIDERS and provider not in self.core._coding_clients:
                    outcome = _reply("rejected", reason="coding_cli_unavailable")
                elif provider == "OpenAI":
                    outcome = _reply("rejected", reason="codex_cli_login_required")
                elif not arguments.get("allow_plaintext"):
                    reason = "copilot_storage_consent_required" if provider == COPILOT else "coding_cli_storage_consent_required"
                    outcome = _reply("rejected", reason=reason)
                else:
                    outcome = self._sign_in.begin(op, arguments["account_id"], allow_plaintext=True,
                                                  owner_human_id=owner)
            else:
                outcome = self._sign_in.cancel(op, arguments["target_operation_id"],
                                               owner_human_id=owner)
        except (ValueError, PermissionError):
            outcome = _reply("rejected", reason="account_action_unavailable")
        except Exception:
            outcome = _reply("unknown", {"operation_id": op}, "account_action_unconfirmed")
        safe = json.loads(canonical(outcome))
        if isinstance(safe.get("result"), dict):
            for field in ("device_code", "verification_uri"):
                safe["result"].pop(field, None)
        state = "unknown" if outcome["status"] == "unknown" else "settled"
        if state == "unknown":
            safe.update(pending)
        if action == "login_start" and (safe.get("result") or {}).get("state") in {"starting", "waiting"}:
            state = "running"
        with self._database() as db:
            self._update(db, op, member, state, safe)
        return outcome

    def _maintain_account(self, action, operation_id, account_id, actor_human_id=None):
        owner = self.core.humans.admin_id if actor_human_id is None else actor_human_id
        try:
            self._locked_receipts(lambda db: self._update(db, operation_id, "", "running", {}))
            store = self.core._accounts
            account = store.account(store.read(), account_id)
            if self.core._account_owner(account) != owner:
                raise PermissionError("Account belongs to another human")
            if action != "account_logout" and self.core._codex.applies(account):
                outcome = self.core.check_codex(account_id, link=action == "account_verify", actor_human_id=owner)
                if action == "account_refresh" and outcome["status"] == "known":
                    check = outcome["result"]
                    outcome = _reply("known", {"account_id": account_id, "authorization": {
                        "state": "ready" if check["eligible"] else "unknown", "reason": check["reason"]}})
            elif action == "account_verify":
                outcome = _reply("known", {"account": self.core.verify_account(account_id, actor_human_id=owner)})
            elif action == "account_logout":
                result = self.core.logout_account(account_id, actor_human_id=owner)
                if type(result) is not dict or result.get("state") != "auth_required":
                    raise RefreshUnknown("logout_unconfirmed")
                outcome = _reply("known", {"account_id": account_id, "revoked": result.get("revoked") is True})
            else:
                result = self.core.account_access(account_id, actor_human_id=owner).refresh()
                state = result.get("state")
                if state not in {"ready", "auth_required", "unknown"}:
                    raise ValueError("Invalid authorization observation")
                reason = result.get("reason")
                if type(reason) is not str or re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
                    reason = None
                authorization = {"state": state, "reason": reason}
                if state == "ready" and "eligible_models" in result and self.core._accounts.account(
                        self.core._accounts.read(), account_id).get("provider") == KIMI_CODE:
                    authorization["eligible_models"] = result["eligible_models"]
                outcome = _reply("known", {"account_id": account_id, "authorization": authorization})
        except (AuthRequired, ValueError, PermissionError):
            outcome = _reply("rejected", {"account_id": account_id}, "account_authorization_unavailable")
        except Exception:
            outcome = _reply("unknown", {"account_id": account_id}, "account_maintenance_unconfirmed")
        try:
            self._locked_receipts(lambda db: self._update(
                db, operation_id, "", "unknown" if outcome["status"] == "unknown" else "settled", outcome))
        except (OSError, sqlite3.Error):
            pass
        finally:
            with self._lock:
                self._workers.pop(operation_id, None)

    @staticmethod
    def _birth_snapshot_item(item):
        """Allowlist strictly non-private birth metadata; never include note bodies."""
        reminder = item.get("reminder") or {}
        return {
            "request_id": item["request_id"],
            "state": item["state"],
            "display_name": item.get("display_name"),
            "requester": item.get("requester"),
            "approver": item.get("approver"),
            "queue_order": item.get("queue_order"),
            "submitted_at_ns": item.get("submitted_at_ns"),
            "queued_at_ns": item.get("queued_at_ns"),
            "ready_since_ns": item.get("ready_since_ns"),
            "approved_at_ns": item.get("approved_at_ns"),
            "committed_at_ns": item.get("committed_at_ns"),
            "member_id": item.get("member_id"),
            "creator_rights_ended": bool(item.get("creator_rights_ended")),
            "terminal_at_ns": item.get("terminal_at_ns"),
            "terminal_reason": item.get("terminal_reason"),
            "initial_note_present": bool(item.get("initial_note_present")),
            "initial_note_sha256": item.get("initial_note_sha256"),
            "initial_note_discarded": bool(item.get("initial_note_discarded")),
            "reviewer_note_present": bool(item.get("reviewer_note_present")),
            "reviewer_note_sha256": item.get("reviewer_note_sha256"),
            "reviewer_note_discarded": bool(item.get("reviewer_note_discarded")),
            "reviewer_note_deleted_at_ns": item.get("reviewer_note_deleted_at_ns"),
            "reminder": {
                "mailbox_configured": bool(reminder.get("mailbox_configured")),
                "delivery_uncertain": bool(reminder.get("delivery_uncertain")),
                "scan_required": bool(reminder.get("scan_required")),
                "ready": bool(reminder.get("ready")),
                "sent_at_ns": reminder.get("sent_at_ns"),
                "timeout_due_at_ns": reminder.get("timeout_due_at_ns"),
                "clock_stopped_at_ns": reminder.get("clock_stopped_at_ns"),
                "clock_stop_channel": reminder.get("clock_stop_channel"),
                "clock_active": bool(reminder.get("clock_active")),
            },
        }

    def _member_status(self, item, bindings, evidence, keys, subscriptions, guest_deadline):
        """One failed detail read cannot hide another member or an emergency command."""
        member = item["member_id"]
        row = dict(item, brain_state="unavailable", habitat_state="unavailable", autonomy={"state": "unavailable"})
        unavailable = list(item.get("unavailable", ()))
        if item["availability"] not in {"available", "expiring"}:
            return row
        try:
            observed = self.core.brain(member, "read")
            brain = _summary(observed)
            if observed["status"] == "known":
                row["brain_state"] = brain["brain_state"] or "unavailable"
                row["brain_generation"] = brain["generation"]
                route = self.core._route(member, (observed.get("result") or {}).get("brain") or {})
                if isinstance(route, dict):
                    row["connection"] = {key: route[key] for key in
                                         ("connection_id", "provider", "auth_method", "model")}
                    if row["identity_state"] == "registered" and (row["lifecycle"] or {}).get("termination_stage") != "sealed":
                        if brain["brain_state"] in {"held", "auth_required"} and brain["reason"]:
                            row["model_hold_reason"] = brain["reason"]
                        if api_key_route(route) and not keys.get(route["connection_id"]):
                            row["model_hold_reason"] = "auth_required"
                        elif subscription_route(route):
                            binding = bindings.get(member, {})
                            if binding.get("state") == "bound":
                                proof = evidence.get((binding["account_ref"], binding["account_id"]))
                                reason = self.core._resources.provider_reason(proof)
                                if route["provider"] == "OpenAI" and self.core._codex.enabled:
                                    reason = self.core._codex.issue(subscriptions.get(binding["account_id"]), route)
                                if reason:
                                    row["model_hold_reason"] = reason
            else:
                unavailable.append("brain")
        except StatusReadDeadline:
            raise
        except sqlite3.Error as error:
            if failure_state(error) == "busy":
                raise
            unavailable.append("brain")
        except (OSError, ValueError, TypeError, KeyError):
            unavailable.append("brain")
        state, observation = self._guest_observations.read(member, guest_deadline)
        row.update(habitat_state=state, habitat_observation=observation)
        if observation == "unavailable":
            unavailable.append("habitat")
        try:
            row["autonomy"] = self.core.autonomous_snapshot(member, habitat_state=row["habitat_state"])
        except StatusReadDeadline:
            raise
        except sqlite3.Error as error:
            if failure_state(error) == "busy":
                raise
            unavailable.append("autonomy")
        except (OSError, ValueError, TypeError, KeyError):
            unavailable.append("autonomy")
        if unavailable:
            row["unavailable"] = unavailable
            if set(unavailable).intersection({"brain", "habitat", "autonomy", "activity_recovery", "lifecycle"}):
                row.update(availability="unavailable", availability_reason="member_status_unavailable",
                           next_step="check_member_status")
        return row

    def _operation_window(self, *, start, limit, target, actor_human_id=None):
        clauses, args = [], []
        if target:
            clauses.append("operation_id=?")
            args.append(target)
        if actor_human_id is not None and not self.core.humans.is_admin(actor_human_id):
            # Match _receipt_visible. An explicit owner takes precedence over
            # the creator fallback used for pre-login receipts. Filter before
            # paging so opening a snapshot need not load every archived row.
            owned = self.core.humans.members_for_creator(actor_human_id)
            clauses.append("(owner_human_id=? OR (owner_human_id IS NULL "
                           "AND member_id IN (SELECT value FROM json_each(?))))")
            args.extend((actor_human_id, canonical(owned)))
        scope = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._database() as db:
            db.execute("BEGIN")
            total = db.execute("SELECT count(*) FROM receipt_history" + scope, args).fetchone()[0]
            rows = db.execute("SELECT operation_id,member_id,action,state,created_ns AS created_at_ns,"
                              "updated_ns AS updated_at_ns FROM receipt_history" + scope +
                              " ORDER BY state='unknown' DESC,state IN ('accepted','running') DESC,"
                              "updated_ns DESC,operation_id LIMIT ? OFFSET ?", (*args, limit, start))
            return [dict(row) for row in rows], total, self._event_end(db)

    def _operation_status(self, *, actor_human_id=None):
        rows, total, sequence = self._operation_window(start=0, limit=50, target=None, actor_human_id=actor_human_id)
        with self._database() as db:
            if actor_human_id is None or self.core.humans.is_admin(actor_human_id):
                unresolved = {row[0] for row in db.execute("SELECT DISTINCT member_id FROM receipts "
                              "WHERE state IN ('unknown','accepted','running')")}
            else:
                unresolved = {
                    row["member_id"] for row in db.execute(
                        "SELECT operation_id, member_id FROM receipts WHERE state IN ('unknown','accepted','running')"
                    ).fetchall() if self._receipt_visible(db, row, actor_human_id)
                }
        return rows, total, sequence, unresolved

    def _health(self):
        """Report this authenticated listener without opening any guest or account."""
        return {"state": "stopping" if self._closing else "ready", "build": build_identity(),
                "started_at_ns": self._started_ns,
                "epoch": self._epoch, "instance_id": self._epoch, "pid": os.getpid()}

    def _retry_status_read(self, deadline, load):
        """Retry a busy status read until the shared reply deadline."""
        return self._retry_control_write(deadline, load)

    def _retry_control_write(self, deadline, load):
        """Retry a busy control call only with the original operation identity."""
        while True:
            try:
                return load()
            except (StatusReadDeadline, sqlite3.Error) as error:
                remaining = deadline - time.monotonic()
                if (domain_receipts.settling() or remaining <= 0
                        or not isinstance(error, StatusReadDeadline) and failure_state(error) != "busy"):
                    raise
                time.sleep(min(.05, remaining))

    def _status_snapshot(self, action, arguments, *, actor_human_id, is_admin):
        if action == "accounts":
            return self._accounts_page(arguments.get("cursor", ""), actor_human_id=actor_human_id)
        if action == "resources":
            if "member_id" in arguments and not is_admin:
                if self.core.humans.member_creator(arguments["member_id"]) != actor_human_id:
                    return _reply("rejected", reason="member_creator_required")
            data = self.core.resource_snapshot(arguments.get("member_id"), actor_human_id=actor_human_id,
                status_stopped=self._guest_observations.stopped(time.monotonic() + _GUEST_VIEW_SECONDS))
            if "member_id" not in arguments:
                data["section_versions"] = {"observations": status_pages.section_version(
                    self._epoch, "observations", data["observations"])}
            return _reply("known", self._resource_projection(data))
        return self._snapshot(arguments if action == "snapshot_page" else None,
                              actor_human_id=actor_human_id)

    def _locked_receipts(self, writer, after=None):
        """Update a receipt without holding the control lock across a SQLite busy wait.

        A successful write keeps the lock until `after` returns. Lookup then
        cannot observe an unknown worker receipt before automatic isolation.
        """
        deadline = time.monotonic() + 10
        while True:
            with self._lock:
                try:
                    with self._database(timeout=0) as db:
                        result = writer(db)
                except sqlite3.Error as error:
                    if failure_state(error) != "busy":
                        raise
                else:
                    if after is not None:
                        after()
                    return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise sqlite3.OperationalError("database is locked")
            time.sleep(min(.05, remaining))

    def _snapshot(self, page_request=None, *, actor_human_id=None):
        self.core._current()
        owner = self.core.humans.admin_id if actor_human_id is None else actor_human_id
        is_admin = self.core.humans.is_admin(owner)
        actor = self._human_actor(owner)
        sections = status_pages.Sections()
        if not page_request or page_request["section"] in {"login_attempts", "operations"}:
            sections.read("login_attempts", self._sync_sign_ins, None)
        if page_request:
            section = page_request["section"]
            if section == "connections":
                return status_pages.page(
                    self._epoch, page_request,
                    self.core.connections_snapshot(actor_human_id=owner)["connections"],
                )
            if section in {"accounts", "account_bindings"}:
                snapshot = (self.core._registrations((), owner_human_id=owner) if section == "accounts"
                            else self.core.accounts_snapshot(actor_human_id=owner))
                data = status_pages.registrations(snapshot)
                return status_pages.page(self._epoch, page_request,
                                         data["bindings" if section == "account_bindings" else "accounts"])
            if section == "operations":
                rows, total, revision = self._operation_window(
                    **status_pages.window(page_request), actor_human_id=owner)
                return status_pages.page(self._epoch, page_request, rows, total=total, revision=revision)
            if section == "login_attempts":
                rows, total, revision = self._sign_in.status_window(
                    **status_pages.window(page_request), owner_human_id=owner)
                return status_pages.page(self._epoch, page_request, rows, total=total, revision=revision)
            if section == "activities":
                owned = None if is_admin else self.core.humans.members_for_creator(owner)
                rows, total, revision = self.core._resources.activity_window(
                    **status_pages.window(page_request), visible_members=owned)
                return status_pages.page(self._epoch, page_request, rows, total=total, revision=revision)
            if section == "observations":
                observations = self.core.resource_snapshot(actor_human_id=owner,
                    status_stopped=self._guest_observations.stopped(time.monotonic() + _GUEST_VIEW_SECONDS))["observations"]
                return status_pages.page(self._epoch, page_request, observations)
        members = []
        now_decision = self.core._decision_clock()
        stage_a_members, sealed_members, b55_members = [], [], []
        active_controls = []
        termination_clock_active_count = 0
        state_loss_members = []
        total_state_loss_disclosures = 0
        directory = sections.read("members", lambda: self.core._visible_members(actor_human_id=owner), [])
        if "members" in sections.unavailable:
            sections.unavailable.update(("lifecycle", "account_bindings"))
            if page_request and page_request["section"] == "members":
                return _reply("unknown", reason="status_section_unavailable")
        visible_lifecycle_ids = [item["member_id"] for item in directory]
        decisions = sections.read("lifecycle", lambda: self.core._decisions.visible_status(
            visible_lifecycle_ids), {})
        # Retention uses the registry wall clock, independent of the decision clock.
        now = time.time_ns()
        for item in directory:
            member = item["member_id"]
            decision = decisions.get(member, {})
            termination = decision.get("termination") or {}
            term_stage = termination.get("stage")
            term_clock_active = bool((termination.get("reminder") or {}).get("clock_active"))
            if term_stage == "stage_a":
                stage_a_members.append(member)
                if term_clock_active:
                    termination_clock_active_count += 1
            elif term_stage == "sealed":
                sealed_members.append(member)
            b55_suspended = decision.get("suspension") is not None
            if b55_suspended:
                b55_members.append(member)
            member_active_controls = [
                ctrl for ctrl in decision.get("controls", [])
                if ctrl.get("effective") and type(ctrl.get("expires_at_ns")) is int
                and ctrl["expires_at_ns"] > now_decision
            ]
            for ctrl in member_active_controls:
                active_controls.append({
                    "member_id": member,
                    "operation_id": ctrl.get("operation_id"),
                    "action": ctrl.get("action"),
                    "actor_kind": ctrl.get("actor_kind"),
                    "scope": ctrl.get("scope"),
                    "effective_scope": ctrl.get("effective_scope"),
                    "expires_at_ns": ctrl.get("expires_at_ns"),
                    "situation": ctrl.get("situation"),
                })
            disclosures = decision.get("state_loss_disclosures") or []
            disclosure_count = len(disclosures)
            if disclosure_count:
                state_loss_members.append(member)
                total_state_loss_disclosures += disclosure_count
            local = status_pages.Sections()
            availability, reason, next_step = _member_availability(item, now, term_stage)
            identity = item["identity_state"]
            deadline = item.get("retention_until_ns")
            row = {"member_id": member, "display_name": item["name"],
                "identity_state": identity if identity in ("registered", "preparing", "removed") else "unknown",
                "availability": availability, "availability_reason": reason, "next_step": next_step,
                "retention_until_ns": deadline if type(deadline) is int else None,
                "creator_human_id": item.get("creator_human_id"),
                "creator_label": item.get("creator_label"),
                "restart_recovery": dict(self._restart_recovery.get(member, {})) or None,
                "activity_recovery": local.read("activity_recovery", lambda: self._pauses.status(member), None)
                    if is_admin or item.get("creator_human_id") == owner else None,
                "lifecycle": {
                    "admissions_closed": bool(decision.get("admissions_closed")),
                    "active_control_count": len(member_active_controls),
                    "termination_stage": term_stage,
                    "stage_a_id": termination.get("stage_a_id"),
                    "termination_clock_active": term_clock_active,
                    "b55_suspended": b55_suspended,
                    "deletions": list(decision.get("deletions") or []),
                    "state_loss": {
                        "disclosure_count": disclosure_count,
                        "continued_after_total_state_loss": bool(decision.get("continued_after_total_state_loss")),
                        "continuation_state": decision.get("continuation_state", "birth_initial"),
                        "latest_detected_at_ns": disclosures[-1].get("detected_at_ns") if disclosures else None,
                    },
                }}
            if "lifecycle" in sections.unavailable:
                row["lifecycle"] = None
                local.unavailable.add("lifecycle")
            if local.unavailable:
                row["unavailable"] = sorted(local.unavailable)
            members.append(row)
        rows, operation_total, sequence, unresolved = sections.read(
            "operations", lambda: self._operation_status(actor_human_id=owner), ([], 0, None, set()))

        accounts = sections.read(
            "accounts",
            lambda: status_pages.registrations(self.core._registrations(directory, owner_human_id=owner)),
            {"accounts": [], "bindings": []},
        )
        if "accounts" in sections.unavailable:
            sections.unavailable.add("account_bindings")
        guest_deadline = time.monotonic() + _GUEST_VIEW_SECONDS
        resources = sections.read("resources", lambda: self.core.resource_snapshot(
            actor_human_id=owner, status_stopped=self._guest_observations.stopped(guest_deadline)), {
            "observations": [], "activities": [], "revision": None, "occupancy": {},
            "operation_prefix": "", "limits": {}})
        retained = resources.get("retained_storage") or {
            "capacity_bytes": None, "alert_remaining_bytes": 0,
            "occupied_bytes": 0, "pressure": False, "alert": False, "obligations": [],
        }
        birth_reply = sections.read("births", lambda: self.core.birth_request_status(actor=actor), {})
        if birth_reply.get("status") != "known":
            sections.unavailable.add("births")
        birth_data = (birth_reply.get("result") or {}) if birth_reply.get("status") == "known" else {}
        birth_items = [self._birth_snapshot_item(item) for item in birth_data.get("requests", [])]
        mailbox_configured = (bool(birth_data.get("mailbox_configured")) if is_admin
                              else self.core._mailboxes.has_configured_mailbox(owner))
        with self._lock:
            reminder_eval = (
                dict(self._reminder_status) if is_admin
                else dict(self._human_reminder_status.get(owner, {"state": "not_checked", "reason": None}))
            )
        if not is_admin:
            reminder_eval["delivery_uncertain_count"] = sections.read(
                "reminders", lambda: self.core._decisions.uncertain_deliveries(owner), None)
        birth_clock_active_count = sum(1 for item in birth_items if item["reminder"]["clock_active"])
        births_summary = {
            "mailbox_configured": mailbox_configured,
            "reminder_timer_active": birth_clock_active_count > 0,
            "queue": list(birth_data.get("queue", [])),
            "counts": {
                "total": len(birth_items),
                "submitted": sum(1 for item in birth_items if item["state"] == "submitted"),
                "queued": sum(1 for item in birth_items if item["state"] == "queued"),
                "in_progress": sum(1 for item in birth_items if item["state"] in {"submitted", "queued"}),
                "ready_for_reminder": sum(1 for item in birth_items if item["reminder"]["ready"]),
                "clock_active": birth_clock_active_count,
                "committed": sum(1 for item in birth_items if item["state"] == "committed"),
                "withdrawn": sum(1 for item in birth_items if item["state"] == "withdrawn"),
                "rejected": sum(1 for item in birth_items if item["state"] == "rejected"),
            },
            "requests": birth_items,
        }
        lifecycle_summary = {
            "terminations": {
                "stage_a_member_ids": stage_a_members,
                "sealed_member_ids": sealed_members,
                "b55_suspended_member_ids": b55_members,
                "counts": {
                    "stage_a": len(stage_a_members),
                    "sealed": len(sealed_members),
                    "b55_suspended": len(b55_members),
                },
            },
            "active_controls": active_controls,
            "retained_storage": {
                "capacity_bytes": retained.get("capacity_bytes"),
                "alert_remaining_bytes": retained.get("alert_remaining_bytes", 0),
                "occupied_bytes": retained.get("occupied_bytes", 0),
                "pressure": bool(retained.get("pressure")),
                "alert": bool(retained.get("alert")),
                "obligation_count": len(retained.get("obligations") or []),
                "admission_frozen": bool(resources.get("admission_frozen", False)),
                "admission_freeze_reason": resources.get("admission_freeze_reason"),
            },
            "reminders": {
                "mailbox_configured": mailbox_configured,
                "state": "configured" if mailbox_configured else "paused_unconfigured",
                "timeout_clock_started": (birth_clock_active_count + termination_clock_active_count) > 0,
                "birth_clock_active_count": birth_clock_active_count,
                "termination_clock_active_count": termination_clock_active_count,
                "last_evaluation": dict(reminder_eval),
            },
            "state_loss": {
                "affected_member_count": len(state_loss_members),
                "total_disclosure_count": total_state_loss_disclosures,
                "affected_member_ids": state_loss_members,
            },
        }
        fault = getattr(self.core, "_conversations_fault", None)
        connections_overview = sections.read(
            "connections", lambda: self.core.connections_snapshot(actor_human_id=owner),
            {"connections": [], "default_connection": None},
        )
        # Only project existing evidence. A model pause never changes lifecycle
        # state and does not authorize a provider probe, login or new turn.
        bindings = {item["member_id"]: item for item in accounts["bindings"]}
        evidence = {(item["account_ref"], item.get("route_id")): item for item in resources["observations"]}
        keys = {item["connection_id"]: item["credential"]["ready"] for item in connections_overview["connections"]}
        visible_member_set = set(visible_lifecycle_ids)
        priority = unresolved | set(state_loss_members) | set(b55_members) | set(stage_a_members)
        expiring = {row["member_id"] for row in members if row["availability"] == "expiring"}
        priority.update(expiring)
        priority.update(row["member_id"] for row in active_controls)
        priority.update(row["member_id"] for row in resources["activities"]
                        if row["state"] != "ended" and (is_admin or row.get("member_id") in visible_member_set))
        for member, binding in bindings.items():
            if binding["state"] == "pending" or (binding["state"] == "bound"
                    and self.core._resources.provider_reason(evidence.get((binding["account_ref"], binding["account_id"])))):
                priority.add(member)
        missing = sections.unavailable.intersection({"accounts", "account_bindings", "operations",
                                                     "resources", "connections"})
        if missing:
            for row in members:
                row["unavailable"] = sorted(missing.union(row.get("unavailable", ())))
        members.sort(key=lambda row: (not (row["member_id"] in priority or row["restart_recovery"]),
                                      row["identity_state"] != "registered", row["member_id"]))

        subscriptions = {a["account_id"]: a["subscription"] for a in accounts["accounts"] if "subscription" in a}

        def enrich(item):
            if not is_admin and item.get("creator_human_id") != owner:
                return item
            return self._member_status(item, bindings, evidence, keys, subscriptions, guest_deadline)

        if page_request:
            section = page_request["section"]
            if section == "members":
                return status_pages.page(self._epoch, page_request, members, project=enrich)
            obligations = retained["obligations"]
            collections = {"births": ("births", birth_items), "active_controls": ("lifecycle", active_controls),
                           "obligations": ("resources", obligations)}
            if section in collections:
                source, items = collections[section]
                if source in sections.unavailable:
                    return _reply("unknown", reason="status_section_unavailable")
                return status_pages.page(self._epoch, page_request, items)
            return _reply("rejected", reason="invalid_service_request")
        login_attempts, login_total, _ = sections.read(
            "login_attempts",
            lambda: self._sign_in.status_window(owner_human_id=owner),
            ([], 0, None),
        )
        member_total = len(members)
        registered = sum(item["identity_state"] == "registered" for item in members)
        member_version = status_pages.section_version(self._epoch, "members", members)
        if "members" in sections.unavailable:
            registered = member_version = None
        versions = {name: status_pages.section_version(self._epoch, name, values)
                    for name, values in (("accounts", accounts["accounts"]),
                                         ("account_bindings", accounts["bindings"]),
                                         ("connections", connections_overview["connections"]))
                    if name not in sections.unavailable}
        members = [enrich(item) for item in members[:32]]
        snapshot = {"service": {**self._health(), "retention": self._retention,
                      "autonomy": dict(self._autonomy_status),
                      "subscription_routes": self._subscriptions.routes(),
                      "subscription_evidence": ({"state": "unavailable"}
                          if {"accounts", "resources"} & sections.unavailable
                          else self._subscriptions.status(accounts["accounts"], evidence)),
                      "control_storage": sections.read("control_storage", self._receipt_storage,
                          {"alert": True, "admission_closed": True, "reason": "receipt_storage_unavailable"}),
                      "chat_storage": {key: flag for key, flag in resources.get("history", {}).get("physical", {}).items()
                                       if key in {"alert", "admission_closed"}},
                      "reminders": dict(reminder_eval)},
                      "current_human": self.core.humans.get(owner),
                      "members": members, "conversations": [], "conversations_available": fault is None,
                      "registered_members": registered, "status_pages": 1, "member_version": member_version,
                      "expiring_members": len(expiring) if registered is not None else None,
                      "section_versions": versions,
                      "totals": {"members": member_total, "operations": operation_total,
                                 "login_attempts": login_total},
                      "accounts": accounts["accounts"], "account_bindings": accounts["bindings"],
                      "connections": connections_overview["connections"],
                      "default_connection": connections_overview["default_connection"],
                      "resources": {"revision": resources["revision"], "occupancy": resources["occupancy"],
                                    "operation_prefix": resources["operation_prefix"],
                                    "limits": resources["limits"],
                                    "capacity": resources.get("capacity"),
                                    "admission_frozen": bool(resources.get("admission_frozen", False)),
                                    "retained_storage": dict(lifecycle_summary["retained_storage"])},
                      "births": births_summary,
                      "host_pressure": dict(self._pressure.status) if is_admin else {
                          key: value for key, value in self._pressure.status.items()
                          if key in {"state", "reason", "observed_at_ns", "memory_available_bytes",
                                     "storage_available_bytes", "memory_minimum_bytes", "storage_minimum_bytes"}},
                      "lifecycle": lifecycle_summary,
                      "recovery": sections.read("recovery", self.core.recovery_status, {}) if is_admin else {},
                      "snapshot_unavailable": sorted(sections.unavailable),
                      "login_attempts": login_attempts,
                      "operations": rows,
                      "cursor": {"epoch": self._epoch, "after": sequence} if sequence is not None else None}
        if is_admin:
            snapshot["service"]["account_maintenance"] = self._account_maintenance
        if fault is not None:
            snapshot["conversations_store"] = fault
        return _reply("known", self._snapshot_projection(snapshot))

    @staticmethod
    def _snapshot_projection(snapshot):
        """Keep status available within the exact wire budget, with explicit gaps.

        Operation details remain available through original-operation lookup.
        Active sign-ins precede the latest 32 terminal observations. Collection
        counts describe this snapshot's candidate window, not all retained history.
        """
        collections = ("members", "accounts", "account_bindings", "login_attempts", "operations")
        if "connections" in snapshot:
            collections = (*collections, "connections")
        result = {**snapshot, **{name: list(snapshot[name]) for name in collections}}
        counts = {name: len(result[name]) for name in collections}
        result["operations"] = [{key: value for key, value in operation.items() if key != "outcome"}
                                for operation in result["operations"]]
        active = [item for item in result["login_attempts"] if item["state"] in {"starting", "waiting"}]
        terminal = [item for item in result["login_attempts"] if item["state"] not in {"starting", "waiting"}]
        result["login_attempts"] = active + terminal[:32]
        windows = {name: result[name] for name in collections}
        if "births" in result:
            births = result["births"] = dict(result["births"])
            births["requests"] = sorted(births.get("requests", []),
                                        key=lambda item: item.get("state") not in {"submitted", "queued"})
            births["queue"] = list(births.get("queue", []))
            windows.update(births=births["requests"], birth_queue=births["queue"])
        if "lifecycle" in result:
            lifecycle = result["lifecycle"] = dict(result["lifecycle"])
            lifecycle["active_controls"] = list(lifecycle.get("active_controls", []))
            windows["active_controls"] = lifecycle["active_controls"]
            for group in ("terminations", "state_loss"):
                if group in lifecycle:
                    lifecycle[group] = dict(lifecycle[group])
                    for key, values in lifecycle[group].items():
                        if isinstance(values, list):
                            windows[key] = lifecycle[group][key] = list(values)
        for key, values in windows.items():
            counts.setdefault(key, len(values))
            del values[128:]
        totals = {**counts, **result.get("totals", {})}
        result["totals"] = totals
        while True:
            result["snapshot_truncated"] = {name: {"available": totals[name],
                "available_in_window": counts[name], "returned": len(rows)}
                for name, rows in windows.items() if len(rows) < totals[name]}
            size = len(canonical({"request_id": "0" * 32, **_reply("known", result)})) + 1
            if size <= FRAME_BYTES:
                return result
            # Drop enough tail records to fit, then remeasure including gap metadata.
            order = ["operations", "login_attempts", "births", "active_controls", "birth_queue",
                     "stage_a_member_ids", "sealed_member_ids", "b55_suspended_member_ids",
                     "affected_member_ids", "connections", "accounts", "account_bindings",
                     "members", "login_attempts"]
            for index, name in enumerate(order):
                rows = windows.get(name, [])
                minimum = min(len(active), 128) if index == 1 else 0
                while len(rows) > minimum and size > FRAME_BYTES:
                    size -= len(canonical(rows.pop())) + 1
                if size <= FRAME_BYTES:
                    break
            else:
                raise ValueError("Service snapshot metadata exceeds its frame")

    def _events(self, cursor, deadline, *, actor_human_id=None):
        if cursor["epoch"] != self._epoch:
            return _reply("unknown", reason="snapshot_required")
        owner = self.core.humans.admin_id if actor_human_id is None else actor_human_id
        is_admin = self.core.humans.is_admin(owner)
        with self._status_index(deadline) as db:
            oldest = db.execute("SELECT MIN(sequence) FROM events").fetchone()[0]
            newest = self._event_end(db)
            if (cursor["after"] > newest or (oldest and cursor["after"] < oldest - 1)
                    or (oldest is None and cursor["after"] < newest)):
                return _reply("unknown", reason="snapshot_required")
            rows = db.execute("SELECT * FROM events WHERE sequence>? ORDER BY sequence LIMIT 100",
                              (cursor["after"],)).fetchall()
            if is_admin:
                events = [dict(row) for row in rows]
            else:
                events = [dict(row) for row in rows if self._receipt_visible(db, row, owner)]
        return _reply("known", {"events": events,
            "cursor": {"epoch": self._epoch, "after": rows[-1]["sequence"] if rows else cursor["after"]}})

    @staticmethod
    def _event_end(db):
        row = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
        return row[0] if row else 0

    def _owns_activity(self, member, operation):
        with self._lock:
            return self._active.get(member) == operation

    def _recovery_pending(self, member):
        # Callers sharing this Core can enter through Core.brain as well as the socket.
        with self._lock:
            return self._recovery.pending(member)

    def _submit(self, action, arguments, *, expected_target=None, startup=False, owner_human_id=None,
                recovery_attempt=None, pending_wake=None):
        # A busy service database must not hold the control lock for the
        # SQLite default wait. Retry the original admission until the control
        # reply reserve; never invent a replacement operation.
        deadline = status_deadline(_CONTROL_WAIT_SECONDS - _MIN_CLIENT_WAIT_SECONDS)
        # Background runs have no client context. Their nested stores must
        # also use zero SQLite waits while the receipt connection is locked.
        with control_waits(deadline) if action == "run" and not startup else nullcontext():
            return self._retry_control_write(deadline, lambda: self._admit_submit(
                action, arguments, deadline=deadline, expected_target=expected_target, startup=startup,
                owner_human_id=owner_human_id, recovery_attempt=recovery_attempt, pending_wake=pending_wake))

    def _admit_submit(self, action, arguments, *, deadline, expected_target=None, startup=False, owner_human_id=None,
                      recovery_attempt=None, pending_wake=None):
        op, member = arguments["operation_id"], arguments["member_id"]
        receipt_owner = owner_human_id or self.core.humans.member_creator(member)
        fingerprint = digest([action, arguments])
        account = None
        target = arguments.get("target_operation_id")
        with status_lock(self._lock):
            if pending_wake is not None and self.core._startup_wakes.get(member) is pending_wake:
                self._reserve_invitation(member, {**pending_wake, "operation_id": op,
                                                  "state": "accepted", "reason": None})
            if action in {"run", "resume", "interrupt", "activity_stop"}:
                recorded = self.core._resources.lookup(op)
                retired = recorded.get("reason") == "operation_retired"
            else:
                retired = False
            with self._database(timeout=0) as db:
                row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
                if row:
                    if not self._receipt_visible(db, row, receipt_owner):
                        return _reply("rejected", reason="operation_conflict")
                    if row["request_hash"] == fingerprint and row["state"] == "refused":
                        view = self._view(row)
                        return _reply("rejected", view, view["outcome"]["reason"])
                    if retired and row["state"] != "refused":
                        return recorded
                    return (_reply("known", self._view(row)) if row["request_hash"] == fingerprint else
                            _reply("rejected", reason="operation_conflict"))

                if retired:
                    return recorded
                closed = self._receipts_closed(db)
                if closed and action not in _CONTROLS and action != "stop":
                    return self._capacity_refusal(db, op, fingerprint, action, member, receipt_owner)

                def refuse(reason):
                    if closed:
                        if headroom(self._path)["admission_closed"]:
                            return _reply("unknown", reason="service_receipt_capacity_unavailable")
                        return self._capacity_refusal(db, op, fingerprint, action, member, receipt_owner)
                    now = time.time_ns()
                    db.execute("INSERT OR IGNORE INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                        (op, fingerprint, action, member, "refused", now, now, canonical({})))
                    db.execute("INSERT OR IGNORE INTO receipt_owners VALUES (?,?)", (op, receipt_owner))
                    outcome = {"status": "rejected", "reason": reason}
                    if reason == "running_habitat_required":
                        outcome["next_action"] = "allocate_or_start_habitat"
                    elif reason in {"original_operation_unresolved", "original_activity_unresolved"}:
                        blocker = db.execute("SELECT * FROM receipts WHERE member_id=? "
                            "AND state IN ('unknown','accepted','running') ORDER BY created_ns LIMIT 1",
                            (member,)).fetchone()
                        if blocker is None or self._receipt_visible(db, blocker, receipt_owner):
                            original = ((_receipt_data(blocker) or {}).get("target_operation_id")
                                        or blocker["operation_id"]) if blocker else op
                            outcome.update(original_operation_id=original, next_action="lookup_original_operation")
                    self._update(db, op, member, "refused", outcome, now)
                    row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
                    return _reply("rejected", self._view(row), reason)

                if self._closing:
                    return refuse("service_stopping")
                if action in {"run", "resume", "start", "habitat_resume"} and self.core.humans.activity_paused(member):
                    return refuse("human_suspended")
                if action == "habitat_apply_suggestion" and self.core._decision_model is None:
                    return refuse("decision_model_not_configured")
                if action not in _CONTROLS and action != "stop" and self.core._resources.host_frozen():
                    return refuse("host_exhaustion_admission_frozen")
                if action in _CONTROLS:
                    if closed and action == "activity_stop" and self._active.get(member) != target:
                        owner = self.core._resources.owner(member)
                        if not owner or owner["operation_id"] != target:
                            return refuse("target_activity_not_active")
                    if action == "interrupt" and self._active.get(member) != arguments["target_operation_id"]:
                        return refuse("target_activity_not_active")
                    if member in self._controls:
                        return refuse("member_busy")
                elif member in self._active or member in self._controls:
                    return refuse("member_busy")
                elif self._pending_blocks(db, member, action):
                    return refuse("original_operation_unresolved")
                if action in {"run", "resume"}:
                    if self.core._decisions.blocks_admission(member):
                        return refuse("member_execution_held")
                    observed = self.core.brain(member, "read")
                    if observed["status"] != "known":
                        return _reply(observed["status"], reason=observed.get("reason"))
                    brain = (observed.get("result") or {}).get("brain") or {}
                    if not self.core._member_available(member):
                        return refuse("member_unavailable")
                    if action == "run":
                        validate_submit(member, op, arguments["objective"], brain["generation"])
                    connection = self.core._route(member, brain)
                    if connection is None:
                        return refuse("model_not_configured")
                    if subscription_route(connection):
                        account = self.core.member_account(member)
                    elif direct_route(connection):
                        if not api_key_ready(self.core, connection):
                            return refuse("auth_required")
                    else:
                        return refuse("subscription_route_required")
                    if (action == "run" and not startup and self._auto_isolate_models
                            and recorded.get("reason") == "operation_unknown"
                            and (brain.get("state") in model_recovery.RECOVERABLE_STATES or member in self._restart_recovery)):
                        if owner_human_id is not None and not habitat_ready(self.core, member):
                            return refuse("running_habitat_required")
                        owner = self.core._resources.owner(member)
                        if model_recovery.prepare_foreground(self.core, member, op, brain, owner):
                            self._restart_recovery.pop(member, None)
                            refreshed = self.core.brain(member, "read")
                            if refreshed["status"] != "known":
                                return refuse("original_operation_unresolved")
                            brain = refreshed["result"]["brain"]
                        elif brain.get("state") == "unknown" and not (
                                owner is None and owner_human_id is not None
                                and failed_open(self.core, member, brain["generation"])):
                            return refuse("original_operation_unresolved")
                    if action == "resume":
                        expected_target = arguments.get("target_operation_id", expected_target)
                        owner = self.core._resources.owner(member)
                        target = owner["operation_id"] if owner else (observed.get("result") or {}).get("brain", {}).get("turn_id")
                        if expected_target is not None and (not owner or target != expected_target
                                or observed["result"]["brain"].get("turn_id") != expected_target):
                            return refuse("target_activity_changed")
                        if expected_target is not None and owner.get("turn_id") is None:
                            # The journal can predate the first transport guard.
                            # Both original lookup and the live brain proved this ID.
                            attached = self.core._resources.attach_turn(expected_target, expected_target)
                            if attached["status"] != "known":
                                return refuse("original_turn_unavailable")
                        if not isinstance(target, str) or not _ID.fullmatch(target):
                            return refuse("original_activity_unavailable")
                now = time.time_ns()
                accepted = {"account_binding": account} if account else {}
                if target is not None:
                    accepted["target_operation_id"] = target
                if action in {"run", "resume"}:
                    accepted.update(generation=max(1, brain["generation"]), execution_id=self.core._activity_instance)
                if action == "run":
                    from .activity import reserve, reserve_new_run
                    accepted["demand_hash"] = digest(arguments["objective"])
                if action == "run" and not startup:
                    existing = recorded.get("result") or {}
                    if recorded["status"] == "known" and existing.get("request_kind") != "autonomous":
                        if existing.get("member_id") != member or existing.get("demand_hash") != digest(arguments["objective"]):
                            return refuse("operation_conflict")
                        return refuse("original_activity_unresolved")
                    if existing.get("request_kind") != "autonomous":
                        previous = self.core.brain(member, "lookup", operation_id=op)
                        if previous.get("reason") != "operation_not_found":
                            return refuse("original_activity_unresolved")
                    # Bind the request and its human owner together before crossing
                    # databases. A crash here leaves an intent, never a runnable job.
                    intent = {**accepted, "status": "unknown", "reason": "service_admission_interrupted",
                              "next_action": "lookup_original_operation"}
                    # Keep this connection's write lock across both commits.
                    # A snapshot can delay the intent, but cannot slip between
                    # the intent and acceptance. Closing releases the lock.
                    db.execute("PRAGMA main.locking_mode=EXCLUSIVE")
                    db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                               (op, fingerprint, action, member, "unknown", now, now, canonical(intent)))
                    db.execute("INSERT INTO receipt_owners VALUES (?,?)", (op, receipt_owner))
                    db.commit()
                    try:
                        admitted, account = reserve_new_run(self.core, member, op, arguments["objective"],
                            require_habitat=owner_human_id is not None, deadline=deadline)
                        if admitted["status"] == "rejected":
                            return refuse(admitted.get("reason") or "activity_admission_unavailable")
                        if admitted["status"] != "known":
                            return _reply("unknown", reason=admitted.get("reason"))
                        if account:
                            accepted["account_binding"] = account
                        self._update(db, op, member, "accepted", accepted)
                        db.commit()
                    except (OSError, sqlite3.Error, ValueError):
                        db.rollback()
                        self._handoff_failed(db, action, arguments, accepted, "service_receipt_unavailable")
                        db.commit()
                        raise
                else:
                    if action == "run":
                        # Autonomous startup already has a durable invitation and
                        # reconciles unclaimed grants independently during startup.
                        admitted, account = reserve(self.core, member, op, arguments["objective"],
                                                    request_kind="autonomous")
                        if admitted["status"] != "known":
                            return refuse(admitted.get("reason") or "activity_admission_unavailable")
                        if account:
                            accepted["account_binding"] = account
                    db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                        (op, fingerprint, action, member, "accepted", now, now, canonical({})))
                    db.execute("INSERT INTO receipt_owners VALUES (?,?)", (op, receipt_owner))
                    self._update(db, op, member, "accepted", accepted, now)
                row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
            if action not in _CONTROLS:
                self._active[member] = op
            else:
                self._controls.add(member)
                pending = self._restart_recovery.get(member)
                if pending and pending["state"] == "pending" and pending["operation_id"] == target:
                    # Invalidate an in-flight snapshot at acceptance, even if
                    # the stop worker finishes before the next observation.
                    self._restart_recovery[member] = {"operation_id": target,
                        "state": "blocked", "reason": "activity_stopped"}
            execution_arguments = {**arguments, "target_operation_id": target} if target is not None else arguments
            try:
                worker = threading.Thread(target=self._run_worker,
                                          args=(self._perform, action, execution_arguments, account),
                                          kwargs={"recovery_attempt": recovery_attempt} if recovery_attempt else {},
                                          name="reef-operation-" + op, daemon=False)
                self._workers[op] = worker
                worker.start()
                if action in _CONTROLS or action == "resume":
                    self._pauses.forget(member, target)
            except (RuntimeError, OSError):
                self._forget_worker(op, member, action)
                with self._database(timeout=0) as db:
                    self._handoff_failed(db, action, arguments, accepted, "worker_unavailable")
                    row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
            return _reply("known", self._view(row))

    def _run_worker(self, perform, action, arguments, account, **options):
        # start() can raise after launching the thread. Revocation under
        # the submit lock must win before this worker acquires its permit.
        with self._lock:
            if self._workers.get(arguments["operation_id"]) is not threading.current_thread():
                return
        perform(action, arguments, account, **options)

    def _forget_worker(self, op, member, action):
        if self._active.get(member) == op:
            self._active.pop(member, None)
        if action in _CONTROLS:
            self._controls.discard(member)
        self._workers.pop(op, None)

    def _handoff_failed(self, db, action, arguments, accepted, reason):
        op, member = arguments["operation_id"], arguments["member_id"]
        if action == "run" and not self._release_unused_run(member, op, accepted["demand_hash"], reason):
            self._update(db, op, member, "unknown", {**accepted, "status": "unknown",
                "reason": "service_admission_interrupted", "original_operation_id": op,
                "next_action": "lookup_original_operation"})
            return
        self._update(db, op, member, "settled", {**accepted, "status": "rejected", "reason": reason,
                                                "operation_state": "not_started"})

    def _release_unused_run(self, member, op, demand_hash, reason):
        try:
            if self.core.brain(member, "lookup", operation_id=op).get("reason") != "operation_not_found":
                return False
            return release_unused(self.core, member, op, demand_hash, reason)
        except (OSError, ValueError, sqlite3.Error):
            return False

    def _observe_chat_activity(self, member, original, phase, reason=None):
        # A separate chat write cannot invalidate a durable service receipt
        # or prevent a pause, resource reconciliation or model isolation.
        if not self.core.conversations_enabled or getattr(self.core, "_conversations_fault", None):
            return
        from .chat import store
        try:
            store(self.core).observe_activity(member, original, phase, reason=reason)
        except ConversationStoreMalformed as error:
            self._report_conversations_fault(error)
        except (OSError, sqlite3.Error):
            # The wake remains pending for evidence-only recovery at startup.
            pass

    def _perform(self, action, arguments, account=None, *, recovery_attempt=None):
        op, member = arguments["operation_id"], arguments["member_id"]
        running, started = {}, False
        try:
            def mark_running(db):
                row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
                data = _receipt_data(row)
                if data is None:
                    raise ValueError("Receipt evidence unavailable")
                self._update(db, op, member, "running", data)
                return data

            running = self._locked_receipts(mark_running)
            started = True
            if action in {"run", "resume", "interrupt", "activity_stop"}:
                outcome = self.core.brain(member, "interrupt" if action == "activity_stop" else action,
                    operation_id=op, objective=arguments.get("objective"), wait_seconds=None,
                    target_operation_id=arguments.get("target_operation_id"))
                while action not in _CONTROLS and (outcome.get("result") or {}).get("operation_state") in {"running", "queued"}:
                    time.sleep(.03)
                    outcome = self.core.brain(member, "lookup", operation_id=op)
            elif action == "habitat_apply_suggestion":
                def record_choice(selected, settings):
                    # The selected hardware subcommand is immutable before
                    # dispatch. Do not include prompts or model output.
                    evidence = {"action": selected, "request_hash": digest([selected, {**settings, **arguments}])}
                    with self._database() as db:
                        running["delegation"] = evidence
                        self._update(db, op, member, "running", running)

                outcome = self.core._apply_habitat_suggestion(member, op, record_choice=record_choice)
            else:
                settings = {key: value for key, value in arguments.items() if key != "operation_id"}
                outcome = self.core.execute("habitats", _HABITAT_ACTIONS[action], settings, op)
            summary = _summary(outcome)
            if action in _CONTROLS:
                target = arguments["target_operation_id"]
                if outcome["status"] == "known":
                    self.core._resources.stopping(target)
                activity = self.core._resources.lookup(target)
                summary["target_operation_id"] = target
                summary["activity"] = activity.get("result")
                if (activity.get("result") or {}).get("state") == "ended":
                    self.core._autonomy.reconcile(member, target, "ended",
                                                  reason=(activity.get("result") or {}).get("reason"))
            uncertain = summary["status"] == "unknown" or summary["operation_state"] in {"unknown", "running", "queued"}
            if action in _CONTROLS and summary["status"] == "known":
                uncertain = False
            state = "unknown" if uncertain else "settled"
        except ModelNotConfigured:
            summary, state = {"status": "rejected", "reason": "model_not_configured"}, "settled"
        except BaseException:
            summary, state = {"status": "unknown", "reason": "service_execution_interrupted"}, "unknown"
        finally:
            if action in _HABITAT_ACTIONS or action == "habitat_apply_suggestion":
                self._guest_observations.forget(member)
            if not started:
                summary = {"status": "rejected", "reason": "service_receipt_unavailable",
                           "operation_state": "not_started"}
                state = "settled"
            if action == "run" and not summary.get("turn_id") and (state == "unknown" or summary["status"] == "rejected"):
                reason = "model_request_not_started" if state == "unknown" else summary.get("reason")
                if self._release_unused_run(member, op, digest(arguments["objective"]), reason):
                    if state == "unknown":
                        summary = {"status": "known", "reason": reason, "operation_state": "failed"}
                    else:
                        summary["operation_state"] = "not_started"
                    state = "settled"
                elif not started:
                    summary.update(status="unknown", operation_state="unknown")
                    state = "unknown"
            if action in {"run", "resume"}:
                for key in ("generation", "execution_id", "demand_hash"):
                    if key in (running or {}) and summary.get(key) is None:
                        summary[key] = running[key]
                if state == "unknown":
                    summary.update(original_operation_id=arguments.get("target_operation_id") or op,
                                   next_action="reconcile_original_operation")
            if state == "unknown" and action == "habitat_apply_suggestion" and "delegation" in running:
                summary["delegation"] = running["delegation"]
            if recovery_attempt:
                summary.update(automatic=True, recovery_attempt=recovery_attempt)
            if account is not None:
                summary["account_binding"] = account
            if arguments.get("target_operation_id") is not None:
                summary["target_operation_id"] = arguments["target_operation_id"]
            with self._lock:
                self._observe_startup_wake(member, arguments.get("target_operation_id") or op,
                                           summary.get("operation_state") or summary["status"],
                                           summary.get("reason"))
            finished = False

            def finish_worker():
                nonlocal finished
                if action in _CONTROLS and (summary.get("activity") or {}).get("state") == "ended":
                    target = arguments["target_operation_id"]
                    self._settle_activity_receipts(member, target)
                    if summary.get("operation_state") == "cancelled":
                        self._observe_chat_activity(member, target, "cancelled")
                if (action in {"run", "resume"}
                        and not (action == "resume" and summary["status"] == "rejected")):
                    phase = summary.get("operation_state")
                    observed_state = phase if phase in {"completed", "failed", "cancelled", "held",
                        "auth_required", "waiting_permission", "not_started"} else "unknown"
                    original = arguments.get("target_operation_id") or op
                    self._observe_chat_activity(member, original, observed_state, summary.get("reason"))
                if action in {"run", "resume"}:
                    original = arguments.get("target_operation_id") or summary.get("turn_id") or op
                    grant = (self.core._resources.lookup(original).get("result") or {})
                    if grant.get("state") in {"held", "unknown"}:
                        self._pauses.watch(grant)
                    autonomous_state = {"ended": "ended", "held": "held"}.get(grant.get("state"), "unknown")
                    self.core._autonomy.reconcile(member, original,
                        autonomous_state, reason=summary.get("reason"))
                    self._settle_activity_receipts(member, original)
                self._forget_worker(op, member, action)
                if (action in {"run", "resume"} and state == "unknown") or action in _CONTROLS:
                    self._recovery.isolate_if_safe(member, arguments.get("target_operation_id") or op)
                finished = True

            try:
                self._locked_receipts(lambda db: self._update(db, op, member, state, summary), after=finish_worker)
            except (OSError, sqlite3.Error):
                if action in {"run", "resume"} and state == "unknown":
                    self._recovery.lost_receipt(member, arguments.get("target_operation_id") or op, op, summary)
            finally:
                if not finished:
                    with self._lock:
                        self._forget_worker(op, member, action)
                        if (action in {"run", "resume"} and state == "unknown") or action in _CONTROLS:
                            self._recovery.isolate_if_safe(member, arguments.get("target_operation_id") or op)

    def poll_host_pressure(self):
        """Run one trusted observation, without accepting metrics over the socket."""
        if not self._opened:
            raise RuntimeError("Service is not open")
        with self._track_lifecycle(mutating=True) as active:
            if not active:
                return {"state": "stopping", "reason": "service_stopping"}
            return self._pressure.poll()

    def _startup_invitations(self):
        members = self.core._startup_members()
        wakes = self._load_startup_notices(members)
        initial = {member: operation for member, operation in members.items()
                   if operation and wakes[member]["operation_id"] == operation}
        return wakes, initial

    def _insert_startup_notice(self, db, member, wake):
        db.execute("INSERT INTO startup_notices VALUES (?,?,?)",
                   (member, self._startup_group, canonical(wake)))

    @staticmethod
    def _startup_handoff(db, member, operation_id):
        """Only a final receipt for this run resolves the recorded handoff."""
        receipt = db.execute(
            "SELECT state,outcome FROM receipt_history WHERE operation_id=? AND member_id=? AND action='run'",
            (operation_id, member),
        ).fetchone()
        data = receipt_data(receipt) if receipt else None
        if data:
            outcome = receipt_outcome(data)
            if receipt["state"] == "refused" and outcome.get("status") == "rejected":
                return "blocked", outcome.get("reason") or "wake_not_admitted"
            if receipt["state"] == "settled":
                return outcome.get("operation_state") or outcome.get("status") or "unknown", outcome.get("reason")
        # Never retry a missing, interrupted or otherwise unconfirmed receipt.
        return "unknown", "startup_handoff_unconfirmed"

    def _load_startup_notices(self, members):
        def invitation(member):
            return {"state": "pending", "reason": None, "at_ns": self._started_ns,
                    "operation_id": members[member] or self.core._resources.fresh_id()}

        if self._startup_group is None:
            return {member: invitation(member) for member in members}
        wakes = {}
        owners = dict(self.core._resources.unfinished_activities())
        with self._database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS startup_notices (
                member_id TEXT PRIMARY KEY, cohort TEXT NOT NULL, notice TEXT NOT NULL)""")
            db.execute("DELETE FROM startup_notices WHERE cohort!=?", (self._startup_group,))
            for member in members:
                owner = owners.get(member)
                row = db.execute("SELECT notice FROM startup_notices WHERE member_id=?", (member,)).fetchone()
                if row is None:
                    wake = invitation(member)
                    # A crash before activity recovery must not attach an
                    # earlier group's grant to this new invitation.
                    saved = {**wake, "prior_activity": owner} if owner else wake
                    self._insert_startup_notice(db, member, saved)
                else:
                    wake = json.loads(row[0])
                    prior = wake.pop("prior_activity", None)
                    if wake["state"] == "accepted":
                        wake["state"], wake["reason"] = self._startup_handoff(db, member, wake["operation_id"])
                    elif wake["state"] == "pending" and owner and owner != prior:
                        # A timer selected while the notice was pending carries
                        # it. Fence it before recovery releases the unused grant.
                        attempt = self.core._autonomy.lookup(member, owner).get("result") or {}
                        if attempt.get("source") and attempt["state"] != "pending":
                            wake.update(state="blocked", reason="original_operation_unresolved")
                            self._write_invitation(db, member, wake)
                wakes[member] = wake
        return wakes

    def offer_birth_wake(self, member, wake):
        """Publish a live birth through the same handoff fence as startup recovery."""
        if self._startup_group is not None:
            with self._database() as db:
                self._insert_startup_notice(db, member, wake)
        self.core._decisions.births.accept_initial_wakes({member: wake["operation_id"]})
        with self._lock:
            self.core._startup_wakes[member] = wake
        self.poll_startup_wakes()

    def _write_invitation(self, db, member, wake):
        changed = db.execute("UPDATE startup_notices SET notice=? WHERE member_id=? AND cohort=?",
                             (canonical(wake), member, self._startup_group)).rowcount
        if not changed:
            raise ValueError("Original startup notice unavailable")

    def _reserve_invitation(self, member, wake):
        """Fence a combined timer or standalone invitation before it can reach a worker."""
        if self._startup_group is not None:
            with self._database() as db:
                self._write_invitation(db, member, wake)
        self.core._startup_wakes[member] = wake

    def _block_startup_invitation(self, member, reason):
        # A fast recovery must not free a slot for a second startup inference.
        wake = self.core._startup_wakes.get(member)
        if wake and wake["state"] == "pending":
            self._reserve_invitation(member, {**wake, "state": "blocked", "reason": reason})

    def _observe_startup_wake(self, member, op, state, reason):
        """Only the original submission can resolve a service invitation."""
        with self._lock:
            wakes = self.core._startup_wakes
            wake = wakes.get(member)
            if wake and wake["operation_id"] == op and wake["state"] == "accepted":
                wakes[member] = {**wake, "state": state, "reason": reason}

    def poll_startup_wakes(self):
        """Serialize the service's one-time invitations with ordinary selection."""
        if not self._opened:
            raise RuntimeError("Service is not open")
        if self._autonomy_gate.acquire(blocking=False):
            try:
                self._offer_startup_wakes()
            finally:
                self._autonomy_gate.release()

    def _offer_startup_wakes(self):
        """Offer one decision per member, independently of ordinary wake rules.

        A shared account or full worker pool can delay an unsubmitted notice.
        Nothing after handoff, including a lost acknowledgement, can requeue it.
        """
        wakes = self.core._startup_wakes
        with self._lock:
            members = tuple(wakes)
        for member in members:
            with self._lock:
                if self._closing or self._autonomy_stop.is_set():
                    return
                wake = wakes.get(member)
                if not wake or wake["state"] != "pending":
                    continue
                op = wake["operation_id"]
                try:
                    if not self.core._member_available(member):
                        reason = "member_unavailable"
                    elif self.core._decisions.blocks_admission(member):
                        reason = "member_execution_held"
                    elif self.core._resources.owner(member):
                        reason = "original_operation_unresolved"
                    else:
                        reason = self.core._wake_block(member, op, require_guest=False)
                    if reason:
                        if reason in WAKE_WAIT_REASONS:
                            wakes[member] = {**wake, "reason": reason}
                        else:
                            self._reserve_invitation(member, {**wake, "state": "blocked", "reason": reason})
                        continue
                    self._reserve_invitation(member, {**wake, "state": "accepted", "reason": None})
                    result = self._submit("run", {"member_id": member, "operation_id": op,
                                                  "objective": _STARTUP_INVITATION}, startup=True)
                    receipt = result.get("result") or {}
                    if receipt.get("state") == "accepted" and result["status"] == "known":
                        continue
                    reason = result.get("reason") or (receipt.get("outcome") or {}).get("reason")
                    if reason == "worker_unavailable":
                        self.core._resources.finish(op, "ended", reason=reason, worker_quiescent=True)
                    state = "unknown" if result["status"] == "unknown" else "blocked"
                    self._observe_startup_wake(member, op, state, reason or "wake_not_admitted")
                except Exception:
                    wakes[member] = {**wake, "state": "unknown", "reason": "startup_wake_unavailable"}

    def _autonomy_loop(self):
        try:
            self._resume_interrupted_activities()
        except Exception:
            # Do not loop on an uncertain recovery decision.
            with self._lock:
                self._autonomy_status = {"state": "unavailable", "reason": "restart_recovery_unavailable"}
        while True:
            self.core._next_autonomy_poll_ns = time.time_ns() + 1_000_000_000
            if self._autonomy_stop.wait(1.0):
                self.core._next_autonomy_poll_ns = None
                break
            try:
                self._resume_interrupted_activities(deferred=True)
                self._pauses.poll()
                with self._lock:
                    self._recovery.repair_next()
                if not headroom(self._path)["admission_closed"]:
                    # Maintenance can use the next tick. Waiting for a writer
                    # here would keep completed queries from releasing their
                    # in-flight registration and returning the busy response.
                    with self._lock, self._database(timeout=0) as db:
                        if not self._receipts_closed(db):
                            self._compact_history(db)
                    self.core._autonomy.compact()
                    self._sign_in.compact()
            except (OSError, sqlite3.Error, ValueError):
                # A maintenance fault must not consume a pending opportunity.
                pass
            try:
                self.poll_autonomy()
            except Exception:
                # Never disclose source data or turn an uncertain selection into
                # a replacement attempt. The original ledger controls recovery.
                with self._lock:
                    self._autonomy_status = {"state": "unavailable",
                                             "reason": "autonomy_observation_unavailable"}
            self.poll_startup_wakes()

    def _apply_mailbox(self, mailbox):
        self.core._decisions.configure_reminders(mailbox)
        self._reminder_reply_poller = mailbox
        self._reminder_status = {"state": "not_checked", "reason": None}
        self._next_reminder_at = 0.0

    def _detach_mailbox(self):
        if self._mailbox_settings is not None:
            self._apply_mailbox(None)
            self._mailbox_settings = None

    def _mailbox_request(self, action, arguments, *, actor_human_id=None):
        owner = self.core.humans.admin_id if actor_human_id is None else actor_human_id
        is_admin = self.core.humans.is_admin(owner)
        if is_admin:
            settings = self._mailbox_settings
            if settings is None:
                if action != "mailbox_status":
                    return _reply("rejected", reason="mailbox_managed_externally")
                poller = self._reminder_reply_poller
                return _reply("known", {"source": "external", "revision": None,
                    "configured": self.core._decisions.reminder_sender is not None,
                    "imap": bool(poller and getattr(poller, "has_imap", True)), "cleanup_pending": False})
        else:
            settings = self.core._mailboxes.settings_for(owner)
        if settings.unavailable:
            return _reply("rejected", reason="mailbox_storage_unavailable")
        if action == "mailbox_status":
            with self._lock:
                return _reply("known", settings.status())
        if not self._reminder_gate.acquire(blocking=False):
            return _reply("rejected", reason="mailbox_busy")
        try:
            with self._lock:
                # A personal IMAP worker can outlive the global evaluation.
                if owner in self._human_reminder_workers:
                    return _reply("rejected", reason="mailbox_busy")
                reason = settings.replace(**arguments)
                if reason:
                    return _reply("rejected", reason=reason)
                if is_admin:
                    self._apply_mailbox(settings.mailbox)
                else:
                    self._human_reminder_next_at.pop(owner, None)
                    self._human_reminder_backoff.pop(owner, None)
                    self._human_reminder_status.pop(owner, None)
                    self._next_reminder_at = 0.0
                return _reply("known", settings.status())
        finally:
            self._reminder_gate.release()

    def _reminder_loop(self):
        while not self._reminder_stop.wait(1.0):
            if time.monotonic() < self._next_reminder_at:
                continue
            try:
                self.poll_reminders()
            except Exception:
                with self._lock:
                    self._reminder_status = {"state": "unavailable",
                                             "reason": "reminder_evaluation_unavailable"}

    @staticmethod
    def _reply_poll_summary(result):
        state = result.get("state") if isinstance(result, dict) else None
        if type(state) is not str or _REASON.fullmatch(state) is None:
            state = "unavailable"
        summary = {"reply_poll_state": state}
        summary["reply_scan_complete"] = state == "polled" and result.get("scan_complete", True) is True
        for name in ("birth_clock_stopped_count", "termination_clock_stopped_count",
                     "no_reply_count", "unconfirmed_reply_count"):
            value = result.get(name) if isinstance(result, dict) else 0
            summary[name] = value if type(value) is int and value >= 0 else 0
        return summary

    def _poll_human_imap(self, human_id, poller):
        try:
            summary = self._reply_poll_summary(poller.poll_replies(self.core))
            ok = summary["reply_poll_state"] != "unavailable"
        except Exception:
            summary = self._reply_poll_summary(None)
            ok = False
        now_mono = time.monotonic()
        with self._lock:
            self._human_reminder_workers.pop(human_id, None)
            if ok:
                self._human_reminder_backoff[human_id] = 60.0
                self._human_reminder_next_at[human_id] = now_mono + 60.0
                self._human_reminder_status[human_id] = {
                    "state": "evaluated",
                    "reason": None,
                    "observed_at_ns": time.time_ns(),
                    **summary,
                }
            else:
                delay = self._human_reminder_backoff.get(human_id, 60.0)
                self._human_reminder_next_at[human_id] = now_mono + delay
                self._human_reminder_backoff[human_id] = min(delay * 2.0, 900.0)
                self._human_reminder_status[human_id] = {
                    "state": "unavailable",
                    "reason": "imap_poll_unavailable",
                    "observed_at_ns": time.time_ns(),
                    **summary,
                }

    def _dispatch_human_imap_polls(self):
        now_mono = time.monotonic()
        active_ids = set()
        for human in self.core.humans.active_humans():
            hid = human["human_id"]
            if hid == self.core.humans.admin_id:
                continue
            active_ids.add(hid)
            poller = self.core._mailboxes.sender_for(hid)
            if poller is None or not getattr(poller, "has_imap", False):
                continue
            with self._lock:
                if self._closing:
                    return
                if now_mono < self._human_reminder_next_at.get(hid, 0.0):
                    continue
                existing = self._human_reminder_workers.get(hid)
                if existing is not None and existing.is_alive():
                    continue
                worker = threading.Thread(
                    target=self._poll_human_imap,
                    args=(hid, poller),
                    name="reef-human-imap-" + hid[:8],
                    daemon=False,
                )
                self._human_reminder_workers[hid] = worker
            try:
                worker.start()
            except RuntimeError:
                with self._lock:
                    self._human_reminder_workers.pop(hid, None)
        with self._lock:
            for stale in [hid for hid in self._human_reminder_status if hid not in active_ids]:
                self._human_reminder_status.pop(stale, None)
                self._human_reminder_next_at.pop(stale, None)
                self._human_reminder_backoff.pop(stale, None)

    def poll_reminders(self):
        """Evaluate birth and termination reminders without breaking execution ownership.

        When the reminder mailbox is paused/unconfigured (B54), Core performs a safe
        no-op: no email is sent, no 7-day timeout clock starts, and nothing is
        silently withdrawn. Failures never break the service loop or execution lock.
        """
        if not self._opened:
            raise RuntimeError("Service is not open")
        if not self._reminder_gate.acquire(blocking=False):
            return _reply("known", {"state": "evaluation_in_progress"})
        try:
            with self._lock:
                if self._closing:
                    return _reply("rejected", reason="service_stopping")
            birth_result = None
            termination_result = None
            failed = False
            reply_summary = self._reply_poll_summary({"state": "not_configured"})
            if self._reminder_reply_poller is not None:
                try:
                    reply_summary = self._reply_poll_summary(
                        self._reminder_reply_poller.poll_replies(self.core))
                except Exception:
                    reply_summary["reply_poll_state"] = "unavailable"
            self._dispatch_human_imap_polls()
            try:
                birth_outcome = self.core.evaluate_birth_reminders()
                if isinstance(birth_outcome, dict) and birth_outcome.get("status") == "known":
                    birth_result = birth_outcome.get("result") or {}
                else:
                    failed = True
            except Exception:
                failed = True
            try:
                termination_outcome = self.core.evaluate_termination_reminders()
                if isinstance(termination_outcome, dict) and termination_outcome.get("status") == "known":
                    termination_result = termination_outcome.get("result") or {}
                else:
                    failed = True
            except Exception:
                failed = True
            self._next_reminder_at = time.monotonic() + 60.0
            if failed:
                status = {"state": "unavailable", "reason": "reminder_evaluation_unavailable",
                          **reply_summary}
                with self._lock:
                    self._reminder_status = status
                return _reply("unknown", {"birth": birth_result, "termination": termination_result,
                                          "status": status}, "reminder_evaluation_unavailable")
            mailbox_configured = bool(
                (birth_result or {}).get("mailbox_configured")
                or (termination_result or {}).get("mailbox_configured")
            )
            status = {
                "state": "evaluated",
                "reason": None,
                "mailbox_configured": mailbox_configured,
                "observed_at_ns": time.time_ns(),
                "birth_ready_count": len((birth_result or {}).get("ready_request_ids", [])),
                "birth_sent_count": len((birth_result or {}).get("sent_request_ids", [])),
                "birth_timed_out_count": len((birth_result or {}).get("timed_out_request_ids", [])),
                "termination_ready_count": len((termination_result or {}).get("ready_member_ids", [])),
                "termination_sent_count": len((termination_result or {}).get("sent_member_ids", [])),
                "termination_timed_out_count": len((termination_result or {}).get("timed_out_member_ids", [])),
                **{key: birth_result.get(key, 0) + termination_result.get(key, 0)
                   for key in ("retry_pending_count", "delivery_failure_count", "delivery_uncertain_count")},
                **reply_summary,
            }
            with self._lock:
                self._reminder_status = status
            return _reply("known", {"birth": birth_result, "termination": termination_result,
                                    "status": status})
        finally:
            self._reminder_gate.release()

    def _recover_habitat_operations(self):
        """Match atomic commits now. Leave any long disk copies to a worker."""
        pending = set(self.core.habitats.pending_allocations(self.core.context))
        with self._database() as db:
            receipts = db.execute("SELECT * FROM receipts WHERE state='unknown'").fetchall()
        for receipt in receipts:
            member, operation, action = receipt["member_id"], receipt["operation_id"], receipt["action"]
            if action not in _HABITAT_ACTIONS and action != "habitat_apply_suggestion":
                continue
            prior = receipt_data(receipt)
            if prior is None:
                continue
            request = {"member_id": member, "operation_id": operation}
            expected = receipt["request_hash"]
            selected = _HABITAT_ACTIONS.get(action)
            try:
                if action == "habitat_apply_suggestion":
                    if expected != digest([action, request]):
                        continue
                    choice = prior.get("delegation")
                    if "delegation" in prior:
                        selected, expected = choice["action"], choice["request_hash"]
                        if selected not in {"allocate", "configure", "unchanged"}:
                            continue
                    else:
                        # Older service receipts carried only the delegation.
                        # The unique domain ID binds it to one hardware change.
                        selected, expected = "configure", None
                if selected == "allocate":
                    pending.add((member, operation))
                    continue
                if selected == "unchanged":
                    if expected != digest([selected, request]):
                        continue
                    outcome = _summary(_reply("known", {"operation_state": "unchanged"}))
                elif selected == "start":
                    if expected != digest(["start", request]):
                        continue
                    result = self.core.habitats.reconcile_start(self.core.context, member, operation)
                    saved = result.result or {}
                    habitat = saved.get("habitat") or {}
                    if (result.status != "known" or habitat.get("member_id") != member
                            or saved.get("operation_state") not in {"completed", "failed"}
                            or saved["operation_state"] == "failed" and saved.get("dispatched") is not False
                            and not (saved.get("dispatched") is True and habitat.get("state") == "stopped"
                                     and saved.get("reason") == "original_runtime_stopped")):
                        continue
                    outcome = _summary(_reply("known", saved))
                elif selected in {"configure", "stop", "resume", "snapshot", "restore"}:
                    result = self.core.habitats.reconcile_change(self.core.context, member, operation, selected)
                    if result.status != "known":
                        if action == "habitat_apply_suggestion" and "delegation" not in prior:
                            pending.add((member, operation))
                        continue
                    args = {**result.result["request"], "operation_id": operation}
                    kind = selected if action == "habitat_apply_suggestion" else action
                    if expected is not None and expected != digest([kind, args]):
                        continue
                    outcome = _summary(_reply("known", result.result["outcome"]))
                else:
                    result = self.core.habitats.lookup(self.core.context, operation)
                    if (result.status != "known" or result.result.get("action") != action
                            or result.result.get("request_digest") != expected):
                        continue
                    outcome = _summary(_reply("known", result.result))
            except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError, KeyError):
                # Preserve an unverifiable request without blocking other guests.
                continue
            with self._database() as db:
                self._update(db, operation, member, "settled", outcome)
        return pending

    def _recover_allocations(self, pending):
        for member, operation in sorted(pending):
            if self._closing:
                return
            try:
                self._resume_allocation(member, operation)
            except (ValueError, OSError, sqlite3.Error):
                # A later authorized recovery must prove the same original
                # request. A failure here cannot strand other installations.
                continue

    def _pending_blocks(self, db, member, action):
        if self._recovery.pending(member):
            return True
        rows = db.execute("SELECT action,state,operation_id FROM receipts WHERE member_id=? "
                          "AND state IN ('unknown','accepted','running') LIMIT 2", (member,)).fetchall()
        if not rows:
            return False
        if action == "resume":
            return db.execute("SELECT 1 FROM receipts WHERE member_id=? AND action='model_recovery_fence' "
                              "AND state='unknown' LIMIT 1", (member,)).fetchone() is not None
        # A port conflict can itself be holding up this exact installation.
        if (action in {"migrate_ports", "release_ports"} and len(rows) == 1 and rows[0]["state"] == "unknown"
                and rows[0]["action"] in {"allocate", "habitat_apply_suggestion"}):
            return (member, rows[0]["operation_id"]) not in self.core.habitats.pending_allocations(self.core.context)
        return True

    def _resume_allocation(self, member, operation):
        with self._lock:
            if member in self._active or member in self._controls:
                return _reply("rejected", reason="member_busy")
            with self._database() as db:
                receipt = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (operation,)).fetchone()
            service_hash = None
            if receipt:
                if receipt["member_id"] != member or receipt["state"] not in {"unknown", "settled"}:
                    return _reply("rejected", reason="operation_conflict")
                if receipt["action"] == "allocate":
                    service_hash = receipt["request_hash"]
                elif (receipt["action"] != "habitat_apply_suggestion"
                      or receipt["request_hash"] != digest(["habitat_apply_suggestion",
                                                           {"member_id": member, "operation_id": operation}])):
                    return _reply("rejected", reason="operation_conflict")
                # A delegation authorizes a single decision. Its selected
                # settings are bound to the original Habitat allocation.
                if receipt["action"] == "habitat_apply_suggestion":
                    prior = receipt_data(receipt)
                    if prior is None:
                        return _reply("unknown", reason="receipt_unavailable")
                    if "delegation" in prior:
                        choice = prior["delegation"]
                        if (not isinstance(choice, dict) or choice.get("action") != "allocate"
                                or not isinstance(choice.get("request_hash"), str)):
                            return _reply("rejected", reason="operation_conflict")
                        service_hash = choice["request_hash"]
            self._active[member] = operation
        try:
            result = self.core.resume_allocation(member, operation, service_hash=service_hash)
            if receipt and receipt["state"] == "unknown" and result["status"] == "known":
                self._locked_receipts(lambda db: self._update(db, operation, member, "settled", _summary(result)))
            return result
        finally:
            with self._lock:
                self._active.pop(member, None)

    def _recover_activity_workers(self):
        """Use exclusive startup ownership, never a quiet UI, as quiescence proof.

        This runs before any new worker exists. Only a verified model isolation
        can release an owner with an uncertain remote effect.
        """
        self._restart_recovery = {}
        recover_human(self)
        pending_stops = set()
        unfinished_controls = {}
        originals = self.core._resources.unfinished_activities()
        originals.update((member, self.core._autonomy.read(member)["result"]["operation_id"])
                         for member in self.core._autonomy.configured_members())
        with self._database() as db:
            for row in db.execute("SELECT * FROM receipts WHERE action IN ('run','resume','activity_stop','interrupt') "
                                  "AND state IN ('unknown','accepted','running')"):
                data = _receipt_data(row)
                if data is None:
                    continue
                target = row["operation_id"] if row["action"] == "run" else data.get("target_operation_id")
                if isinstance(target, str) and _ID.fullmatch(target):
                    originals.add((row["member_id"], target))
                    if row["action"] in _CONTROLS:
                        pending_stops.add(target)
                    if (row["action"] != "run" and data.get("status") == "unknown"
                            and data.get("reason") == "service_execution_interrupted"):
                        unfinished_controls.setdefault((row["member_id"], target), []).append(row)
        for member, original in sorted(pair for pair in originals if pair[1] is not None):
            observed = self.core._resources.lookup(original)
            grant = observed.get("result") or {}
            if (observed["status"] != "known" or grant.get("member_id") != member
                    or grant.get("request_kind") not in {"autonomous", "human"}):
                continue
            if grant.get("state") == "ended":
                self._settle_activity_receipts(member, original)
                continue
            controls = unfinished_controls.get((member, original), ())
            if grant.get("state") in {"active", "held"}:
                for command in controls:
                    if command["action"] == "resume":
                        grant = self._recover_held_control(grant, command) or grant
            if grant.get("state") == "held" and not grant["worker"]:
                self._block_startup_invitation(member, "original_operation_unresolved")
                for command in controls:
                    if command["action"] in _CONTROLS:
                        self._recover_held_control(grant, command)
                if original not in pending_stops:
                    self._pauses.watch(grant)
                continue
            try:
                brain = self.core.brain(member, "lookup", operation_id=original)
            except (PermissionError, OSError, ValueError):
                brain = {"status": "unknown", "result": None}
            dispatches = self.core._resources.dispatch_counts(original)
            unused = (brain["status"] == "unknown" and brain.get("reason") == "operation_not_found"
                and grant.get("execution_id") is None and grant.get("turn_id") is None and not dispatches)
            terminal = (brain["status"] == "known"
                and (brain.get("result") or {}).get("brain", {}).get("turn_id") == original
                and (brain.get("result") or {}).get("operation_state") in {"completed", "failed", "cancelled"}
                and all(item["state"] == "settled" for item in dispatches))
            # A human service receipt is reconstructed only from the exact
            # command, binding and dispatches by recover_human above.
            if (unused or terminal) and (grant["request_kind"] == "autonomous" or grant.get("foreground")):
                self.core._resources.finish(original, "ended", worker_quiescent=True,
                    reason="unused_grant_reconciled" if unused else "original_completion_reconciled")
                self._settle_activity_receipts(member, original)
                continue
            if grant["state"] != "unknown" or grant["worker"]:
                self.core._resources.finish(original, "unknown",
                    reason="service_execution_interrupted", worker_quiescent=True)
            stopped = original in pending_stops or grant["stop_state"] != "none"
            if not stopped and self._recovery.isolate_if_safe(member, original):
                continue
            self._block_startup_invitation(member, "original_operation_unresolved")
            self._restart_recovery[member] = {"operation_id": original,
                "state": "blocked" if stopped else "pending", "reason": "activity_stopped" if stopped else None}

    def _recover_held_control(self, grant, command):
        """A service receipt can precede the resource ledger's claim of a control."""
        original, member = grant["operation_id"], grant["member_id"]
        op, action = command["operation_id"], command["action"]
        if grant["turn_id"] != original:
            return
        args = {"member_id": member, "operation_id": op, "target_operation_id": original}
        hashes = {digest([action, args])}
        if action == "resume":
            hashes.add(digest([action, {"operation_id": op, "member_id": member}]))
        if command["request_hash"] not in hashes:
            return
        if action == "resume":
            recorded = self.core._resources.prior_resume(original, op)
            reason = "resume_not_started"
            if recorded and recorded["status"] == "known":
                grant = self._pauses.restore_pause(grant, op)
                if grant is None:
                    return
            elif grant["state"] != "held" or grant["worker"] or grant.get("service_resume") == op:
                return
            elif recorded:
                if recorded["status"] != "rejected" or recorded["reason"] in {"operation_conflict", "operation_retired"}:
                    return
                reason = recorded["reason"]
            # The brain never began this resume. Keep the prior pause authoritative.
            with self._database() as db:
                self._update(db, op, member, "settled", {"status": "rejected",
                    "reason": reason, "target_operation_id": original})
            return grant
        recorded = self.core._resources.lookup(op)
        if action in _CONTROLS and (recorded.get("reason") == "operation_unknown"
                                    or grant.get("stop_operation_id") == op):
            # Honor the accepted stop with its exact idempotency key. No new turn
            # or replacement command is allowed to run before this control.
            self._perform(action, args)

    def _restart_evidence(self, member, original):
        from .restart_recovery import evidence

        snapshot = evidence(self, member, original)
        with self._lock:
            if (self._closing or self._autonomy_stop.is_set() or member in self._controls
                    or self._restart_recovery.get(member, {}).get("state") != "pending"):
                return None, "activity_stopped"
            if member in self._active:
                return None, "member_busy"
        return snapshot

    def _resume_interrupted_activities(self, *, deferred=False):
        """Consult outside the service lock. A stale choice never follows a new owner."""
        from .restart_recovery import StartupReview

        with self._lock:
            waiting = [(member, item) for member, item in self._restart_recovery.items()
                       if item["state"] == "pending" and (not deferred or
                           0 < item.get("next_check_ns", 0) <= time.time_ns())]
        review = StartupReview(self.core._decision_model, self._autonomy_stop, self._restart_evidence)
        for member, pending in waiting:
            if self._autonomy_stop.is_set():
                return
            original = pending["operation_id"]
            try:
                # Only defer before asking for a decision. Never retry a judgment.
                if self._auto_isolate_models and (reason := activity_recovery.admission_delay(self, member)):
                    delay = min(300, 2 * pending.get("delay_seconds", 1))
                    with self._lock:
                        if self._restart_recovery.get(member) is pending:
                            self._restart_recovery[member] = {**pending, "reason": reason,
                                "delay_seconds": delay, "next_check_ns": time.time_ns() + delay * 1_000_000_000}
                    continue
                result, revision = review.decide(member, original)
                if revision is not None:
                    current, reason = self._restart_evidence(member, original)
                    with self._lock:
                        if self._closing or self._autonomy_stop.is_set():
                            return
                        if self._restart_recovery.get(member) is not pending:
                            continue
                        if current is None or current[1] != revision:
                            result = {"state": "blocked", "reason": reason or "recovery_evidence_changed"}
                        else:
                            command_id = self.core._resources.fresh_id()
                            response = self._submit("resume", {"member_id": member,
                                "operation_id": command_id}, expected_target=original, recovery_attempt=1)
                            result = {"resume_operation_id": command_id, "reason": response.get("reason"),
                                      "state": "submitted" if response["status"] == "known" else "blocked"}
            except Exception:
                # Preserve custody and continue reviewing unrelated activities.
                result = {"state": "blocked", "reason": "restart_recovery_unavailable"}
            with self._lock:
                if self._restart_recovery.get(member) is pending:
                    self._restart_recovery[member] = {"operation_id": original, **result}

    def _finish_model_isolation(self, member, original):
        # Close only the spent local opportunity. Uncertainty about the remote
        # effect and the original model generation survives this reconciliation.
        self.core._autonomy.reconcile(member, original, "ended", reason="model_request_isolated")
        self._block_startup_invitation(member, "model_request_isolated")
        self._settle_activity_receipts(member, original)
        self._restart_recovery.pop(member, None)

    def _settle_activity_receipts(self, member, original):
        """Repair a lost service acknowledgement from the exact ended grant.

        Ended means custody is reconciled, not that a task produced a successful
        answer. Never infer this from a timeout or from another activity's grant.
        """
        observed = self.core._resources.lookup(original)
        grant = observed.get("result") or {}
        if (observed["status"] != "known" or grant.get("request_kind") not in {"autonomous", "human"}
                or grant.get("member_id") != member or grant.get("state") != "ended"):
            return
        if grant["request_kind"] == "human" and not grant.get("fenced_by"):
            recover_human(self, target=(member, original))
            return
        with self._database() as db:
            rows = db.execute("SELECT * FROM receipts WHERE member_id=? "
                "AND action IN ('run','resume','activity_stop','interrupt') "
                "AND state IN ('unknown','accepted','running')", (member,)).fetchall()
            for row in rows:
                prior = _receipt_data(row)
                if prior is None:
                    continue
                target = row["operation_id"] if row["action"] == "run" else prior.get("target_operation_id")
                if target != original:
                    continue
                # A live worker still owns its final receipt, including cancellation.
                if row["state"] in {"running", "accepted"} and row["operation_id"] in self._workers:
                    continue
                if grant.get("fenced_by"):
                    prior.update(status="unknown", operation_state="unknown", fenced_by=grant["fenced_by"])
                    if grant.get("automatic"):
                        prior["automatic"] = True
                    self._update(db, row["operation_id"], member, "settled", prior)
                    continue
                outcome = {"status": "known", "operation_state": "ended", "turn_id": grant.get("turn_id"),
                           "reason": grant.get("reason") or "original_activity_ended"}
                for key in ("account_binding", "target_operation_id"):
                    if key in prior:
                        outcome[key] = prior[key]
                self._update(db, row["operation_id"], member, "settled", outcome)

    def poll_autonomy(self):
        """Consider member-authorized work; UI reads never call this method."""
        if not self._opened:
            raise RuntimeError("Service is not open")
        if not self._autonomy_gate.acquire(blocking=False):
            return _reply("known", {"state": "selection_in_progress"})
        try:
            with self._lock:
                if self._closing:
                    return _reply("rejected", reason="service_stopping")
            observed = self.core.autonomous_candidates()
            if observed["status"] != "known":
                return observed
            candidates = (observed.get("result") or {}).get("candidates", [])
            if not candidates:
                with self._lock:
                    self._autonomy_status = {"state": "observing", "reason": None}
                return _reply("known", {"selected": None})

            @contextmanager
            def commit_guard(chosen):
                with self._lock:
                    member = chosen["member_id"]
                    allowed = (not self._closing and member not in self._active
                               and member not in self._controls)
                    with self._database() as db:
                        unresolved = db.execute("SELECT 1 FROM receipts WHERE member_id=? "
                            "AND state IN ('unknown','accepted','running') LIMIT 1", (member,)).fetchone()
                        closed = self._receipts_closed(db)
                    yield allowed and unresolved is None and not closed

            # Laya can take time; neither the UI nor a stop command waits on the
            # service mutex while it ranks the already feasible arrangements.
            # If a member's own opportunity is already due, deliver the
            # startup notice in that same consultation without a second turn.
            wakes = self.core._startup_wakes
            pending = {}
            for candidate in candidates:
                wake = wakes.get(candidate["member_id"])
                if wake and wake["state"] == "pending":
                    pending[candidate["member_id"]] = wake
                    candidate["startup"] = True
            decision = self.core.select_autonomous(candidates, self.core._resources.fresh_id(),
                                                    commit_guard=commit_guard)
            selected = (decision.get("result") or {}).get("selected")
            if selected is None:
                with self._lock:
                    self._autonomy_status = {"state": "observing", "reason": decision.get("reason")}
                return decision
            member, op = selected["member_id"], selected["operation_id"]
            wake = pending.get(member)
            try:
                result = self._submit("run", selected, pending_wake=wake)
            except Exception:
                with self._lock:
                    if wake is not None and wakes.get(member) is wake:
                        # The combined handoff could not be recorded. Do not
                        # offer its notice as an independent turn on this tick.
                        wakes[member] = {**wake, "state": "unknown", "reason": "startup_handoff_unconfirmed"}
                    else:
                        self._observe_startup_wake(member, op, "unknown", "autonomous_dispatch_unknown")
                self.core._autonomy.reconcile(member, op, "unknown", reason="autonomous_dispatch_unknown")
                raise
            receipt = result.get("result") or {}
            if result["status"] == "rejected" or receipt.get("state") in {"refused", "settled"}:
                reason = result.get("reason") or (receipt.get("outcome") or {}).get("reason")
                self._observe_startup_wake(member, op, "blocked", reason)
                # No worker was accepted. Only this exact unused grant may be
                # released; any already admitted effects remain unresolved.
                self.core._resources.finish(op, "ended", reason=reason, worker_quiescent=True)
                self.core._autonomy.reconcile(member, op, "refused", reason=reason or "autonomous_dispatch_refused")
            elif result["status"] == "unknown":
                self._observe_startup_wake(member, op, "unknown", "autonomous_dispatch_unknown")
                self.core._autonomy.reconcile(member, op, "unknown", reason="autonomous_dispatch_unknown")
            with self._lock:
                self._autonomy_status = {"state": "observing", "reason": result.get("reason")}
            return result
        finally:
            self._autonomy_gate.release()

    def _serve_peer(self, peer, uid, limits, replying, deadline):
        """Authenticate and finish one exchange without blocking unrelated control connections."""
        with peer:
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                peer.settimeout(remaining)
                auth_deadline = deadline - _MIN_CLIENT_WAIT_SECONDS
                with status_reads(auth_deadline):
                    actor = self._retry_status_read(auth_deadline, lambda: self._resolve_peer_human(uid))
                if actor is None:
                    return
                request = _receive(peer, deadline)
                local_rpc.limit_wait(peer, deadline)
                if (type(request) is not dict or set(request) != {"version", "request_id", "action", "arguments"}
                        or type(request["version"]) is not int or request["version"] != 1
                        or type(request["request_id"]) is not str or not _ID.fullmatch(request["request_id"])
                        or type(request["action"]) is not str or type(request["arguments"]) is not dict):
                    raise ValueError("Invalid service envelope")
                action = request["action"]
                health = action == "snapshot" and request["arguments"] == {"health_only": True}
                limit = None if health else limits.get(action)
                if limit is not None:
                    # Keep read and review workers observable by their allowlisted
                    # action after moving peer authentication off the listener.
                    threading.current_thread().name = "reef-" + action
                if limit is not None and not limit.acquire(blocking=False):
                    reason = {"termination_stage_b": "termination_review_busy",
                              "habitat_suggest": "habitat_suggestion_busy"}.get(action, "status_read_busy")
                    if action in _LIMITED_MUTATIONS:
                        # Decline only this submission. This says nothing about
                        # an earlier attempt with the same operation ID.
                        op = request["arguments"].get("operation_id")
                        admission = {"dispatched": False}
                        if type(op) is str and _ID.fullmatch(op):
                            admission["operation_id"] = op
                        result = _reply("rejected", admission, reason)
                    else:
                        result = _reply("unknown", reason=reason)
                else:
                    try:
                        result = self._dispatch(actor, action, request["arguments"], deadline)
                    finally:
                        if limit is not None:
                            limit.release()
                peer.settimeout(_CONTROL_WAIT_SECONDS)
                replying.set()
                _send(peer, {"request_id": request["request_id"], **result})
            except (OSError, ValueError, TypeError, KeyError, RecursionError, sqlite3.Error):
                return

    def _maintain_accounts(self):
        """A failed cleanup stays pending. It must not block the next control connection."""
        try:
            with self._human_lock:
                self.core.access.recover()
                results = self.core.process_pending_departures()
                self._account_maintenance = ("pending" if any(job["phase"] != "completed" for job in results)
                                             else "ready")
        except (OSError, ValueError, sqlite3.Error):
            self._account_maintenance = "unavailable"

    def _maintain_chat(self, *, transcripts):
        # Fast backlog ticks drain the conversation store only. The separate
        # transcript sweep traverses the model journals and runs once per minute.
        try:
            if transcripts:
                self._retention = self.core.maintain_conversations(background=True)
            else:
                self._retention = self.core._maintain_chat_records(background=True)
        except ConversationStoreMalformed as error:
            self._report_conversations_fault(error)
            self._retention = {"state": "unavailable", "reason": error.reason}
        except (OSError, ValueError, sqlite3.Error) as error:
            if failure_state(error) == "busy":
                self._retention = {"state": "pending", "reason": "retention_storage_busy"}
            else:
                self._retention = {"state": "unavailable", "reason": "retention_storage_unavailable"}

    def _chat_maintenance_loop(self, stop):
        """Coalesce backlog ticks and keep database waits outside socket acceptance."""
        next_transcripts = time.monotonic() + 60
        while not stop.is_set():
            transcripts = time.monotonic() >= next_transcripts
            self._maintain_chat(transcripts=transcripts)
            if self._retention.get("reason") == "retention_storage_busy":
                # Keep a due transcript sweep due. Never spin on the writer.
                stop.wait(1)
                continue
            if transcripts:
                next_transcripts = time.monotonic() + 60
            backlog = ((self._retention.get("history") or {}).get("result") or {}).get("more")
            retry = self._retention.get("reason") == "retention_storage_unavailable"
            delay = max(0, next_transcripts - time.monotonic())
            stop.wait(min(delay, .2 if backlog else 1 if retry else 60))

    def _resolve_peer_human(self, uid):
        """Map SO_PEERCRED Linux UID to an active REEF human_id (installer UID is permanent admin)."""
        if uid == os.geteuid():
            return self.core.humans.admin_id
        record = self.core.humans.resolve_uid(uid)
        if record is None or record["state"] != "active" or not self.core.access.login_ready(record):
            return None
        return record["human_id"]

    def serve_forever(self, *, stop_event=None, on_stable=None, socket_path=None, socket_mode=0o600):
        """Serve SO_PEERCRED-authenticated Linux peers; one bounded JSON exchange per connection."""
        if not self._opened:
            raise RuntimeError("Service is not open")
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise OSError("The protected service transport requires Linux")
        if os.geteuid() == 0:
            raise PermissionError("The service requires a non-root owner")
        if socket_mode not in (0o600, 0o660):
            raise ValueError("Socket mode must be 0o600 or 0o660")
        stop_event = stop_event or threading.Event()
        paths = {self.root / "control.sock": 0o600}
        if socket_path is not None:
            path = Path(socket_path).absolute()
            safe_directory(path.parent)
            if path not in paths:
                paths[path] = socket_mode
        listeners = []
        bindings = ExitStack()
        # Independent limits keep slow provider, account and model reviews from
        # consuming another action's capacity. Reserve space for the local owner.
        limits = {action: threading.BoundedSemaphore(2) for action in (
            "snapshot", "snapshot_page", "resources", "accounts", "account_status", "account_logout",
            "subscription_check", "connection_models", "connection_configure", *_HUMAN_ACTIONS)}
        limits["termination_stage_b"] = threading.BoundedSemaphore(_MAX_STAGE_B_REVIEWS)
        limits["habitat_suggest"] = threading.BoundedSemaphore(1)
        workers = _ControlPeers(os.geteuid(), self._serve_peer, limits)
        maintenance = None
        chat_stop = threading.Event()
        chat_worker = threading.Thread(target=self._chat_maintenance_loop, args=(chat_stop,),
                                       name="reef-chat-maintenance")
        try:
            for path, mode in paths.items():
                listener = bindings.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
                listeners.append(listener)
                with _control_directory_lock(path):
                    try:
                        prior = path.lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        if not stat.S_ISSOCK(prior.st_mode) or prior.st_uid != os.geteuid():
                            raise PermissionError("Invalid previous control socket")
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                            probe.settimeout(.25)
                            try:
                                with unix_socket_address(path) as address:
                                    probe.connect(address)
                            except ConnectionRefusedError:
                                if not os.path.samestat(prior, path.lstat()):
                                    raise PermissionError("Control socket changed")
                                path.unlink()
                            else:
                                raise FileExistsError("Control socket already active")
                    # Keep the startup lock through listen so another Core or
                    # Laya instance cannot reclaim the new listener as stale.
                    with unix_socket_address(path) as address:
                        listener.bind(address)
                    # Retire the name before closing its listener. A successor
                    # can reuse even the same inode while old peers drain.
                    bindings.callback(_retire_control_socket, path, path.lstat())
                    path.chmod(mode)
                    listener.listen(16)
                listener.settimeout(.2)
            stable_at = time.monotonic() + 600
            next_accounts = time.monotonic() + 60
            chat_worker.start()
            while not stop_event.is_set():
                if on_stable is not None and time.monotonic() >= stable_at:
                    on_stable()
                    on_stable = None
                if time.monotonic() >= next_accounts:
                    if maintenance is None or not maintenance.is_alive():
                        maintenance = threading.Thread(target=self._maintain_accounts,
                                                       name="reef-account-maintenance")
                        maintenance.start()
                    next_accounts = time.monotonic() + 60
                try:
                    readable, _, _ = select.select(listeners, [], [], .2)
                    if not readable:
                        continue
                    peer, _ = readable[0].accept()
                except TimeoutError:
                    continue
                try:
                    _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if not workers.accept(peer, uid):
                        peer.close()
                except (OSError, RuntimeError):
                    peer.close()
        finally:
            try:
                bindings.close()
            finally:
                chat_stop.set()
                if chat_worker.ident is not None:
                    chat_worker.join()
                workers.close()
                if maintenance is not None and maintenance.ident is not None:
                    maintenance.join()


@contextmanager
def _control_directory_lock(path):
    import fcntl
    directory_fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(directory_fd)


def _retire_control_socket(path, bound):
    try:
        with _control_directory_lock(path):
            if os.path.samestat(bound, path.lstat()):
                path.unlink()
    except (FileNotFoundError, BlockingIOError):
        # A concurrent startup owns the directory or the name is already
        # gone. Leave any stale socket to the next startup's liveness probe.
        pass


class _ControlPeers:
    """Bound work by UID and let a finishing reply hand its slot to the next peer."""

    _PER_USER = 16
    _SHARED = 64

    def __init__(self, owner, serve, limits):
        self._owner, self._serve, self._limits = owner, serve, limits
        self._pool = ThreadPoolExecutor(self._PER_USER + self._SHARED, thread_name_prefix="reef-control")
        self._lock = threading.Lock()
        self._slots = {}
        self._pending = {}

    def accept(self, peer, uid):
        request = peer, time.monotonic() + _CONTROL_WAIT_SECONDS
        with self._lock:
            slots = self._slots.get(uid, ())
            shared = sum(len(group) for user, group in self._slots.items() if user != self._owner)
            if len(slots) >= self._PER_USER or uid != self._owner and shared >= self._SHARED:
                # sendall can wake the client before the sending thread gets
                # scheduled again. Permit one successor per finishing reply,
                # never a backlog behind stalled readers or active commands.
                if len(self._pending.get(uid, ())) >= sum(slot.is_set() for slot in slots):
                    return False
                self._pending.setdefault(uid, deque()).append(request)
                return True
            replying = threading.Event()
            self._pool.submit(self._run, uid, replying, request)
            self._slots.setdefault(uid, set()).add(replying)
            return True

    def _run(self, uid, replying, request):
        while request is not None:
            peer, deadline = request
            completed = False
            try:
                threading.current_thread().name = "reef-control"
                self._serve(peer, uid, self._limits, replying, deadline)
                completed = True
            finally:
                # Retire or transfer the slot under the same lock as accept.
                with self._lock:
                    pending = self._pending.get(uid)
                    if completed and pending:
                        replying.clear()
                        request = pending.popleft()
                    else:
                        request = None
                        slots = self._slots[uid]
                        slots.remove(replying)
                        if not slots:
                            del self._slots[uid]
                            for waiting, _ in self._pending.pop(uid, ()):
                                waiting.close()

    def close(self):
        self._pool.shutdown(wait=True)


def _receive(peer, deadline=None):
    return local_rpc.receive(peer, FRAME_BYTES, deadline)


class _FrameTooLarge(ValueError):
    """No bytes have been handed to the local transport."""


def _frame(value):
    frame = (canonical(value) + "\n").encode("ascii")
    if len(frame) > FRAME_BYTES:
        raise _FrameTooLarge("Service frame exceeds limit")
    return frame


def _send(peer, value):
    peer.sendall(_frame(value))


class CoreServiceClient:
    """A local GUI/CLI client. A failed reply never implies a cancelled command."""

    def __init__(self, root=None, *, socket_path=None, expected_core_uid=None, timeout_seconds=_CONTROL_WAIT_SECONDS):
        if root is None and socket_path is None:
            raise ValueError("Either root or socket_path is required")
        self.root = Path(root).absolute() if root is not None else None
        self.socket_path = Path(socket_path).absolute() if socket_path is not None else None
        if expected_core_uid is not None and (type(expected_core_uid) is not int or expected_core_uid < 1):
            raise ValueError("Invalid expected core UID")
        self.expected_core_uid = expected_core_uid
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not _MIN_CLIENT_WAIT_SECONDS <= timeout_seconds <= 30):
            raise ValueError("Invalid client wait")
        self.timeout_seconds = timeout_seconds

    def request(self, action, /, **arguments):
        if action in {"conversation_send", "conversation_history", "conversation_lookup", "group_read"}:
            from . import conversation_client
            with control_waits(status_deadline(self.timeout_seconds)):
                return conversation_client.request(self._exchange, action, arguments, FRAME_BYTES // 2)
        return self._exchange(action, **arguments)

    def _endpoint(self):
        if self.socket_path is None:
            safe_directory(self.root)
            _private(self.root, directory=True)
            path = self.root / "control.sock"
            info = path.lstat()
            if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise PermissionError("Untrusted local service socket")
            expected_uid = os.geteuid()
        else:
            path = self.socket_path
            safe_directory(path.parent)
            parent_info = path.parent.lstat()
            if parent_info.st_mode & 0o002:
                raise PermissionError("Untrusted shared service socket directory")
            info = path.lstat()
            if (path.is_symlink() or not stat.S_ISSOCK(info.st_mode)
                    or info.st_uid == 0 or info.st_mode & 0o007):
                raise PermissionError("Untrusted shared service socket")
            expected_uid = info.st_uid if self.expected_core_uid is None else self.expected_core_uid
            if info.st_uid != expected_uid:
                raise PermissionError("Untrusted service owner")
        return path, expected_uid

    def _exchange(self, action, /, **arguments):
        deadline = status_deadline(self.timeout_seconds)
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise OSError("The protected service transport requires Linux")
        operation = {"operation_id": arguments.get("operation_id")}
        request_id = uuid4().hex
        try:
            frame = _frame({"version": 1, "request_id": request_id, "action": action, "arguments": arguments})
        except _FrameTooLarge:
            return _reply("rejected", operation, "service_frame_too_large")
        except (TypeError, ValueError, RecursionError):
            return _reply("rejected", operation, "invalid_service_frame")
        try:
            path, expected_uid = self._endpoint()
        except PermissionError:
            raise
        except (OSError, ValueError):
            return _reply("rejected", operation, "service_unavailable")
        sent = False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                with unix_socket_address(path) as address:
                    local_rpc.limit_wait(peer, deadline)
                    peer.connect(address)
                _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != expected_uid:
                    raise PermissionError("Untrusted service owner")
                local_rpc.limit_wait(peer, deadline)
                sent = True
                peer.sendall(frame)
                result = _receive(peer, deadline)
            if (type(result) is not dict or result.get("request_id") != request_id
                    or result.get("status") not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid service reply")
        except (OSError, ValueError, RecursionError):
            return _reply("unknown" if sent else "rejected", operation,
                          "service_reply_unknown" if sent else "service_unavailable")
        return {name: result.get(name) for name in ("status", "result", "reason")}
