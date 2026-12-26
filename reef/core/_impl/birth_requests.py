"""Birth request contract, three-way privacy split, global queue, and stage log.

Implements D01/H7 (B56-B60) and D01/H8 (B61) birth-request rules inside Core:
- Required fields, excluded parameters, and baseline finite-resource terms.
- Physical three-way privacy split: non-private management metadata + stage
  events in SQLite, private uncommitted initial-note drafts, and human-only
  restricted reviewer notes.
- Five-state machine (submitted, queued, committed, withdrawn, rejected) with
  global birth queuing, strictly serial final birth commits, immutability
  against in-place edits, and voluntary human withdrawal.
- Deterministic rule-based precheck and commit re-check fallback when the
  decision backend is absent, unavailable, invalid, or abstaining.
- 24-hour reminder readiness, paused-mailbox waiting, clock-stop handling,
  and append-only non-private stage event logging.
"""

from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import json
import os
import re
import sqlite3
import stat
import unicodedata

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout, status_lock
from reef.capabilities.contracts import json_copy
from reef.members import MemberRegistry

from .decision import consult
from . import domain_receipts, reminder_retry
from .reminder_mailbox import REMINDER_TIMEOUT_NS, ReminderDeliveryUncertain, awaiting_replies, deliver_reminder, scans_replies
from .control_storage import headroom
from .ownership import exclusive_file_lock


_ID = re.compile(r"[0-9a-f]{32}\Z")
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")

BIRTH_STATES = frozenset({"submitted", "queued", "committed", "withdrawn", "rejected"})
TERMINAL_BIRTH_STATES = frozenset({"committed", "withdrawn", "rejected"})
ACTOR_ROLES = frozenset({"named_human", "core", "laya", "member"})
CLOCK_STOP_CHANNELS = frozenset({"in_reef", "email_reply"})
_MEMBER_PIPELINE = ("registered", "bound", "allocated", "started")

BIRTH_REMINDER_WAIT_NS = 24 * 3600 * 1_000_000_000
BIRTH_TIMEOUT_WAIT_NS = REMINDER_TIMEOUT_NS
BIRTH_REMINDER_TEMPLATE_ID = "reef-birth-reminder-v1"

_CAPACITY_WAITS = {"capacity_unavailable", "retained_storage_pressure"}
BASELINE_STORAGE_BYTES = 1048576
BASELINE_RESOURCE_TERMS = {
    "envelope": "core_default_baseline_v1",
    "finite_resources": True,
    "unlimited_growth_promised": False,
    "permanent_free_storage_promised": False,
}

ALLOWED_REQUEST_FIELDS = frozenset({
    "request_id", "intent", "requester", "display_name", "initial_note", "reviewer_note",
})

_EXCLUDED_GOAL_FIELDS = frozenset({
    "personality", "fixed_personality", "persona", "lifelong_goal", "permanent_goal",
    "goal", "goals", "mandate", "system_prompt", "instructions", "directive",
})
_EXCLUDED_MODEL_FIELDS = frozenset({
    "model", "brain", "connection", "connection_id", "provider", "api_key",
    "credentials", "credential", "account", "account_id", "account_ref",
    "oauth", "oauth_profile", "endpoint", "reasoning_effort",
})
_EXCLUDED_COPY_FIELDS = frozenset({
    "copy_from", "fork_from", "clone_from", "source_member_id", "parent_member_id",
    "template_member_id", "seed", "private_seed", "private_state", "member_state",
    "inherit_from", "inheritance", "memories", "relationships", "commitments",
    "governance_role", "role",
})
_EXCLUDED_QUOTA_FIELDS = frozenset({
    "storage_bytes", "retention_seconds", "retention_until_ns", "quota", "quota_bytes",
    "disk_mb", "memory_mb", "vcpus", "max_tokens", "max_total_tokens",
    "max_model_steps", "timeout_seconds",
})


def _queue_view(order, key="queue"):
    """Keep decisions and their events bounded to one status page."""
    if len(order) <= 32:
        return {key: order}
    return {"queue_count": len(order), "queue_sha256": digest(order),
            "first_request_id": order[0], "queue_action": "birth_status"}


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_nlink != 1 and not directory
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid decision lifecycle storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Decision lifecycle storage must be owner-private")


def _sync_dir(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _display_name_valid(value):
    return (type(value) is str and 0 < len(value) <= 80 and value.isprintable()
            and bool(value.strip())
            and not any(unicodedata.category(char) in {"Cc", "Cs"} for char in value))


def _note_valid(value):
    return (type(value) is str and 0 < len(value) <= 4096 and "\x00" not in value
            and not any(unicodedata.category(char) == "Cs" for char in value))


def _creation_arguments(name, note):
    return {"name": name or "", "initial_note": note or "", "storage_bytes": BASELINE_STORAGE_BYTES}


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _excluded_reason(extra_fields):
    if extra_fields & _EXCLUDED_GOAL_FIELDS:
        return "birth_goal_or_personality_excluded"
    if extra_fields & _EXCLUDED_MODEL_FIELDS:
        return "birth_model_or_credential_excluded"
    if extra_fields & _EXCLUDED_COPY_FIELDS:
        return "birth_copy_or_inheritance_excluded"
    if extra_fields & _EXCLUDED_QUOTA_FIELDS:
        return "birth_manual_quota_excluded"
    return "birth_field_not_permitted"


def _write_note_file(directory, request_id, body, body_sha):
    _private(directory, directory=True)
    target = directory / (request_id + ".json")
    temporary = directory / (".tmp-" + request_id + "-" + os.urandom(6).hex())
    encoded = json.dumps(
        {"request_id": request_id, "sha256": body_sha, "text": body},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        _sync_dir(directory)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)
    return target


def _read_note_file(directory, request_id, expected_sha):
    path = directory / (request_id + ".json")
    if not os.path.lexists(path):
        return None
    _private(directory, directory=True)
    _private(path)
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (type(data) is not dict or data.get("request_id") != request_id
            or data.get("sha256") != expected_sha or type(data.get("text")) is not str
            or not _note_valid(data["text"]) or _sha256_text(data["text"]) != expected_sha):
        return None
    return data["text"]


def _wipe_file(path):
    if not os.path.lexists(path):
        return
    _private(path)
    size = path.stat().st_size
    if size > 0:
        with open(path, "r+b") as stream:
            remaining = size
            chunk = b"\x00" * min(remaining, 4096)
            stream.seek(0)
            while remaining > 0:
                to_write = chunk if remaining >= len(chunk) else b"\x00" * remaining
                stream.write(to_write)
                remaining -= len(to_write)
            stream.flush()
            os.fsync(stream.fileno())
    path.unlink()
    _sync_dir(path.parent)


class BirthRequestStore:
    """Durable Core birth-request queue, three-way privacy store, and stage log."""

    def __init__(self, root, model, *, clock, principal, commit_birth, check_capacity,
                 lock_for, actor_validator, reminder_sender=None, lookup_birth=None,
                 resource_revision=None, birth_admission=None, admin_id=None,
                 reminder_sender_for=None, require_mailbox_for=None, on_birth_committed=None):
        if (not callable(clock) or not callable(commit_birth) or not callable(check_capacity)
                or not callable(actor_validator)):
            raise ValueError("Birth request store requires clock, callbacks, and actor validator")
        if reminder_sender is not None and not callable(reminder_sender):
            raise ValueError("Birth reminder sender must be callable")
        if lookup_birth is not None and not callable(lookup_birth):
            raise ValueError("Birth lookup callback must be callable")
        if type(principal) is not str or not principal.strip():
            raise ValueError("The named human operator must be explicit")
        self.root = safe_directory(root) / "decisions"
        self.path = self.root / "lifecycle.sqlite3"
        self._commit_lock = self.root / "birth-commit.lock"
        self.initial_notes_dir = self.root / "initial_notes"
        self.reviewer_notes_dir = self.root / "reviewer_notes"
        self._model = model
        self._clock = clock
        self._principal = principal
        self._admin_id = admin_id or principal
        self._commit_birth = commit_birth
        self._check_capacity = check_capacity
        self._lookup_birth = lookup_birth
        self._lock_for = lock_for
        self._lock = lock_for("birth:global")
        self._actor = actor_validator
        self._reminder_sender = reminder_sender
        self._reminder_sender_for = reminder_sender_for
        self._require_mailbox_for = require_mailbox_for
        self._on_birth_committed = on_birth_committed
        self._resource_revision = resource_revision or (lambda: 0)
        self._birth_admission = birth_admission
        self._ready = False

    def _actor_requester_label(self, normalized_actor):
        human_id = normalized_actor.get("human_id")
        if human_id is None or human_id == self._admin_id:
            return self._principal
        return human_id

    def _actor_human_id(self, normalized_actor):
        return normalized_actor.get("human_id") or self._admin_id

    def _is_admin_actor(self, normalized_actor):
        return (normalized_actor.get("kind") == "human"
                and self._actor_human_id(normalized_actor) in (self._admin_id, self._principal))

    def _same_requester(self, normalized_actor, stored_requester):
        if normalized_actor.get("kind") != "human":
            return False
        if self._is_admin_actor(normalized_actor):
            return stored_requester in (self._principal, self._admin_id)
        return stored_requester == self._actor_human_id(normalized_actor)

    def _sender_for(self, stored_requester):
        is_admin_req = stored_requester in (self._principal, self._admin_id)
        if not is_admin_req and (not isinstance(stored_requester, str) or not _ID.fullmatch(stored_requester)):
            return None
        if is_admin_req and self._reminder_sender is not None:
            return self._reminder_sender
        if self._reminder_sender_for is not None:
            lookup_id = self._admin_id if is_admin_req else stored_requester
            return self._reminder_sender_for(lookup_id)
        return None

    def _mailbox_configured_for(self, normalized_actor=None):
        if normalized_actor is not None and not self._is_admin_actor(normalized_actor):
            return self._sender_for(self._actor_human_id(normalized_actor)) is not None
        if self._reminder_sender is not None:
            return True
        if self._reminder_sender_for is not None:
            return self._reminder_sender_for(self._admin_id) is not None
        return False

    def _identifier(self, value, label):
        if type(value) is not str or _ID.fullmatch(value) is None:
            raise ValueError("A stable " + label + " identifier is required")
        return value

    def _ensure(self):
        if self._ready:
            return
        self.root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(self.root)
        _private(self.root, directory=True)
        for directory in (self.initial_notes_dir, self.reviewer_notes_dir):
            directory.mkdir(mode=0o700, exist_ok=True)
            safe_directory(directory)
            _private(directory, directory=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._database(write=True) as db:
            reminder_retry.ensure(db)
            db.execute("""CREATE TABLE IF NOT EXISTS operations (
                operation_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS births (operation_id TEXT PRIMARY KEY, state TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_requests (
                request_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                requester TEXT NOT NULL,
                approver TEXT,
                state TEXT NOT NULL,
                display_name TEXT,
                initial_note_present INTEGER NOT NULL,
                initial_note_sha256 TEXT,
                reviewer_note_present INTEGER NOT NULL,
                reviewer_note_sha256 TEXT,
                initial_note_discarded INTEGER NOT NULL,
                reviewer_note_discarded INTEGER NOT NULL,
                reviewer_note_deleted_at_ns INTEGER,
                queue_order INTEGER,
                submitted_at_ns INTEGER NOT NULL,
                queued_at_ns INTEGER,
                ready_since_ns INTEGER,
                reminder_sent_at_ns INTEGER,
                reminder_template_id TEXT,
                clock_stopped_at_ns INTEGER,
                clock_stop_channel TEXT,
                approved_at_ns INTEGER,
                committed_at_ns INTEGER,
                member_id TEXT,
                creator_rights_ended INTEGER NOT NULL,
                terminal_at_ns INTEGER,
                terminal_reason TEXT)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(birth_requests)")}
            for name in ("scan_required", "delivery_uncertain"):
                if name not in columns:
                    db.execute(f"ALTER TABLE birth_requests ADD COLUMN {name} INTEGER")
            member_columns = {
                "origin": "TEXT",
                "requested_by_member_id": "TEXT",
                "creator_human_id": "TEXT",
                "vcpus": "INTEGER",
                "memory_mb": "INTEGER",
                "disk_mb": "INTEGER",
                "model": "TEXT",
                "reasoning_effort": "TEXT",
                "credential_ref": "TEXT",
                "source_connection_id": "TEXT",
                "account_id": "TEXT",
                "account_ref": "TEXT",
                "pipeline_step": "TEXT",
                "pending_wake_operation_id": "TEXT",
                "submit_operation_id": "TEXT",
            }
            for name, declaration in member_columns.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE birth_requests ADD COLUMN {name} {declaration}")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                timestamp_ns INTEGER NOT NULL,
                actor_role TEXT NOT NULL,
                payload TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS birth_request_events ON birth_events(request_id, sequence)")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_operations (
                operation_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                request_id TEXT,
                settled INTEGER NOT NULL,
                response TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS birth_revision (id INTEGER PRIMARY KEY, value INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO birth_revision VALUES (1,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_commit_owner (
                id INTEGER PRIMARY KEY CHECK(id=1), request_id TEXT NOT NULL)""")
            known = {}
            for row in db.execute(
                    "SELECT request_id, state, reviewer_note_discarded FROM birth_requests").fetchall():
                known[row["request_id"]] = (row["state"], row["reviewer_note_discarded"])
                if row["state"] in {"withdrawn", "rejected"}:
                    _wipe_file(self.initial_notes_dir / (row["request_id"] + ".json"))
                    _wipe_file(self.reviewer_notes_dir / (row["request_id"] + ".json"))
                    db.execute(
                        "UPDATE birth_requests SET initial_note_discarded=1, reviewer_note_discarded=1 "
                        "WHERE request_id=?", (row["request_id"],))
                elif row["state"] == "committed":
                    _wipe_file(self.initial_notes_dir / (row["request_id"] + ".json"))
                    db.execute("UPDATE birth_requests SET initial_note_discarded=1 WHERE request_id=?",
                               (row["request_id"],))
                    if row["reviewer_note_discarded"]:
                        _wipe_file(self.reviewer_notes_dir / (row["request_id"] + ".json"))
            for directory in (self.initial_notes_dir, self.reviewer_notes_dir):
                for entry in list(directory.iterdir()):
                    if entry.name.startswith(".tmp-"):
                        _wipe_file(entry)
                    elif entry.suffix == ".json" and entry.stem not in known:
                        _wipe_file(entry)
        self._ready = True

    @contextmanager
    def _database(self, *, write=False):
        _private(self.root, directory=True)
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path, timeout=sqlite_busy_timeout(10))
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _append_event(self, db, request_id, stage, timestamp_ns, actor_role, payload):
        if actor_role not in ACTOR_ROLES:
            raise ValueError("Invalid stage actor role")
        db.execute(
            "INSERT INTO birth_events (request_id, stage, timestamp_ns, actor_role, payload) VALUES (?,?,?,?,?)",
            (request_id, stage, timestamp_ns, actor_role, canonical(payload)),
        )
        db.execute("UPDATE birth_revision SET value=value+1 WHERE id=1")

    def _check_operation(self, db, operation_id, fingerprint, *, review=None):
        if db.execute("SELECT 1 FROM operations WHERE operation_id=?", (operation_id,)).fetchone() is not None:
            return _reply("rejected", reason="operation_conflict")
        row = db.execute("SELECT * FROM birth_operations WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint:
            return _reply("rejected", reason="operation_conflict")
        saved = json.loads(row["response"])
        if row["settled"] or saved.get("reason") == "decision_unresolved":
            return saved
        if review is not None:
            # Older approvals saved birth_commit_interrupted before asking
            # the reviewer. They cannot prove a later POST would be new.
            if "commit_review" not in saved:
                return saved
            review.update(saved["commit_review"])
        return None

    def _record_operation(self, db, operation_id, fingerprint, request_id, settled, response):
        encoded = canonical(response)
        if len(encoded) > 32768:
            raise ValueError("Birth decision receipt exceeds its budget")
        updated = db.execute(
            """INSERT INTO birth_operations (operation_id, fingerprint, request_id, settled, response)
               VALUES (?,?,?,?,?)
               ON CONFLICT(operation_id) DO UPDATE SET
                   request_id=excluded.request_id, settled=excluded.settled,
                   response=excluded.response
               WHERE birth_operations.fingerprint=excluded.fingerprint
                 AND (birth_operations.request_id IS NULL OR birth_operations.request_id=excluded.request_id)""",
            (operation_id, fingerprint, request_id, int(bool(settled)), encoded),
        )
        if updated.rowcount != 1:
            raise ValueError("Birth operation identity changed")
        domain_receipts.bind_decision(db, operation_id, fingerprint)

    def _queued_rows(self, db):
        return db.execute(
            "SELECT * FROM birth_requests WHERE state='queued' "
            "ORDER BY COALESCE(queue_order, 9223372036854775807) ASC, queued_at_ns ASC, request_id ASC"
        ).fetchall()

    def queued_ids(self):
        with status_lock(self._lock):
            if not self.path.exists():
                return []
            self._ensure()
            with self._database() as db:
                return [row["request_id"] for row in self._queued_rows(db)]

    def _state_view(self, row, *, now=None, mailboxes=None):
        now = self._clock() if now is None else now
        state = row["state"]
        ready_since = row["ready_since_ns"]
        reminder_sent = row["reminder_sent_at_ns"]
        if mailboxes is None:
            mailboxes = {}
        owner = row["requester"]
        if owner not in mailboxes:
            mailboxes[owner] = self._sender_for(owner) is not None
        mailbox_configured = mailboxes[owner]
        reminder_ready = (
            state == "queued"
            and reminder_sent is None
            and ready_since is not None
            and now - ready_since >= BIRTH_REMINDER_WAIT_NS
        )
        timeout_due = (
            reminder_sent + BIRTH_TIMEOUT_WAIT_NS
            if state == "queued" and reminder_sent is not None else None
        )
        return {
            "request_id": row["request_id"],
            "requester": row["requester"],
            "approver": row["approver"],
            "state": state,
            "display_name": row["display_name"],
            "initial_note_present": bool(row["initial_note_present"]),
            "initial_note_sha256": row["initial_note_sha256"],
            "initial_note_discarded": bool(row["initial_note_discarded"]),
            "reviewer_note_present": bool(row["reviewer_note_present"]),
            "reviewer_note_sha256": row["reviewer_note_sha256"],
            "reviewer_note_discarded": bool(row["reviewer_note_discarded"]),
            "reviewer_note_deleted_at_ns": row["reviewer_note_deleted_at_ns"],
            "queue_order": row["queue_order"],
            "submitted_at_ns": row["submitted_at_ns"],
            "queued_at_ns": row["queued_at_ns"],
            "ready_since_ns": ready_since,
            "reminder": {
                "mailbox_configured": mailbox_configured,
                "delivery_uncertain": bool(row["delivery_uncertain"]),
                "scan_required": bool(row["scan_required"]),
                "ready": reminder_ready,
                "sent_at_ns": reminder_sent,
                "template_id": row["reminder_template_id"],
                "timeout_due_at_ns": timeout_due,
                "clock_stopped_at_ns": row["clock_stopped_at_ns"],
                "clock_stop_channel": row["clock_stop_channel"],
                "clock_active": state == "queued" and reminder_sent is not None,
            },
            "approved_at_ns": row["approved_at_ns"],
            "committed_at_ns": row["committed_at_ns"],
            "member_id": row["member_id"],
            "creator_rights_ended": bool(row["creator_rights_ended"]),
            "terminal_at_ns": row["terminal_at_ns"],
            "terminal_reason": row["terminal_reason"],
            "resource_terms": dict(BASELINE_RESOURCE_TERMS),
            "origin": row["origin"] if "origin" in row.keys() and row["origin"] else "human",
            "requested_by_member_id": row["requested_by_member_id"] if "requested_by_member_id" in row.keys() else None,
            "creator_human_id": row["creator_human_id"] if "creator_human_id" in row.keys() else None,
            "hardware": {
                "vcpus": row["vcpus"] if "vcpus" in row.keys() else None,
                "memory_mb": row["memory_mb"] if "memory_mb" in row.keys() else None,
                "disk_mb": row["disk_mb"] if "disk_mb" in row.keys() else None,
            } if "origin" in row.keys() and row["origin"] == "member" else None,
            "model": row["model"] if "model" in row.keys() else None,
            "reasoning_effort": row["reasoning_effort"] if "reasoning_effort" in row.keys() else None,
            "pipeline_step": row["pipeline_step"] if "pipeline_step" in row.keys() else None,
        }

    def _events_view(self, db, request_id):
        rows = db.execute(
            "SELECT sequence, request_id, stage, timestamp_ns, actor_role, payload "
            "FROM birth_events WHERE request_id=? ORDER BY sequence ASC",
            (request_id,),
        ).fetchall()
        return [
            {
                **json.loads(item["payload"]),
                "sequence": item["sequence"],
                "request_id": item["request_id"],
                "stage": item["stage"],
                "timestamp_ns": item["timestamp_ns"],
                "actor_role": item["actor_role"],
            }
            for item in rows
        ]

    def _projection(self, db, row, *, action, approver=None):
        queued_count = db.execute("SELECT COUNT(*) FROM birth_requests WHERE state='queued'").fetchone()[0]
        capacity = self._check_capacity()
        projection = {
            "action": action,
            "request_id": row["request_id"],
            "requester": row["requester"],
            "state": row["state"],
            "display_name": row["display_name"],
            "initial_note_present": bool(row["initial_note_present"]),
            "initial_note_sha256": row["initial_note_sha256"],
            "reviewer_note_present": bool(row["reviewer_note_present"]),
            "reviewer_note_sha256": row["reviewer_note_sha256"],
            "queued_count": queued_count,
            "capacity": {
                "admissible": bool(capacity["admissible"]),
                "occupied_members": capacity.get("occupied_members"),
                "max_members": capacity.get("max_members"),
                "occupied_bytes": capacity.get("occupied_bytes"),
                "capacity_bytes": capacity.get("capacity_bytes"),
            },
        }
        if approver is not None:
            projection["approver"] = approver
        return projection, capacity

    def _current_snapshot(self):
        with self._database() as db:
            return self._snapshot(db)

    def _snapshot(self, db):
        revision = db.execute("SELECT value FROM birth_revision WHERE id=1").fetchone()[0]
        return "birth:" + str(revision) + ":ledger:" + str(self._resource_revision())

    @contextmanager
    def _outside_queue(self):
        """Drop the single queue acquisition only between transactions.

        The request or approval guard stays held. Reacquire for settlement
        even when the model or registry raises after durable admission.
        """
        self._lock.release()
        try:
            yield
        finally:
            self._lock.acquire()

    def _consult_model(self, purpose, projection, options):
        if self._model is None:
            return None, None
        candidates = [{"id": ident, "description": text} for ident, text in options]
        snapshot = self._current_snapshot()
        with self._outside_queue():
            judgment = consult(
                self._model, projection, candidates, purpose=purpose,
                snapshot_revision=snapshot, policy_revision="lifecycle-v1",
            )
        return judgment, snapshot

    def _submit_result(self, row, *, action="submit_birth", fallback_used=False):
        view = self._state_view(row)
        state = row["state"]
        outcome_state = {
            "queued": "executed",
            "committed": "executed",
            "submitted": "deferred",
            "withdrawn": "withdrawn",
            "rejected": "rejected",
        }[state]
        return {
            "state": outcome_state,
            "action": action,
            "request_id": row["request_id"],
            "birth_state": state,
            "queued": state == "queued",
            "fallback_used": fallback_used,
            "member_id": row["member_id"],
            "request": view,
        }

    def _record_rejected_submission(self, db, *, request_id, fingerprint, requester_label,
                                    display_name, initial_present, initial_sha,
                                    reviewer_present, reviewer_sha, now, reason):
        db.execute(
            """INSERT INTO birth_requests (
                request_id, fingerprint, requester, approver, state, display_name,
                initial_note_present, initial_note_sha256,
                reviewer_note_present, reviewer_note_sha256,
                initial_note_discarded, reviewer_note_discarded, reviewer_note_deleted_at_ns,
                queue_order, submitted_at_ns, queued_at_ns, ready_since_ns,
                reminder_sent_at_ns, reminder_template_id, clock_stopped_at_ns, clock_stop_channel,
                approved_at_ns, committed_at_ns, member_id, creator_rights_ended,
                terminal_at_ns, terminal_reason
            ) VALUES (?,?,?,NULL,'rejected',?,?,?,?,?,1,1,NULL,NULL,?,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,?,?)""",
            (request_id, fingerprint, requester_label, display_name,
             int(initial_present), initial_sha, int(reviewer_present), reviewer_sha,
             now, now, reason),
        )
        self._append_event(
            db, request_id, "rejected", now, "core",
            {
                "requester": requester_label,
                "category": "rejected",
                "reason": "rejected",
                "rejection_reason": reason,
                "effective_at_ns": now,
                "reminder_sent_at_ns": None,
                "left_queue_uncommitted": True,
                "initial_note_present": initial_present,
                "initial_note_sha256": initial_sha,
                "reviewer_note_present": reviewer_present,
                "reviewer_note_sha256": reviewer_sha,
                "initial_note_discarded": True,
                "reviewer_note_discarded": True,
            },
        )
        return db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()

    def submit(self, request, *, actor, operation_id=None, action_label="submit_birth"):
        """Validate, store under three-way privacy split, precheck, and queue."""
        normalized_actor = self._actor(actor)
        if type(request) is not dict:
            raise ValueError("A birth request mapping is required")
        try:
            copied = json_copy(request, 32768)
        except (TypeError, ValueError, RecursionError):
            return _reply("rejected", reason="invalid_command")
        request_id = self._identifier(copied.get("request_id"), "request")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        fingerprint = digest({"actor": normalized_actor, "request": copied})
        op_fingerprint = digest({
            "action": "submit_birth", "request_id": request_id, "request_fingerprint": fingerprint,
        })

        with status_lock(self._lock_for("birth:precheck:" + request_id)), status_lock(self._lock):
            self._ensure()
            written_notes = []
            try:
                with self._database(write=True) as db:
                    if operation_id is not None:
                        prior = self._check_operation(db, operation_id, op_fingerprint)
                        if prior is not None:
                            return prior
                    existing = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                          (request_id,)).fetchone()
                    if existing is not None:
                        if existing["fingerprint"] != fingerprint:
                            conflict_result = {
                                "state": "conflict",
                                "action": action_label,
                                "request_id": request_id,
                                "birth_state": existing["state"],
                                "request": self._state_view(existing),
                            }
                            return _reply("rejected", conflict_result, "request_conflict")
                        result = self._submit_result(existing, action=action_label)
                        reply = (_reply("rejected", result, existing["terminal_reason"])
                                 if existing["state"] == "rejected" else _reply("known", result))
                        if operation_id is not None and not headroom(self.path)["admission_closed"]:
                            self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply

                    if headroom(self.path)["admission_closed"]:
                        return _reply("rejected", reason="lifecycle_storage_pressure")
                    now = self._clock()
                    raw_display = copied.get("display_name")
                    safe_display = raw_display if _display_name_valid(raw_display) else None
                    raw_initial = copied.get("initial_note")
                    initial_present = _note_valid(raw_initial)
                    initial_sha = _sha256_text(raw_initial) if initial_present else None
                    raw_reviewer = copied.get("reviewer_note")
                    reviewer_present = _note_valid(raw_reviewer)
                    reviewer_sha = _sha256_text(raw_reviewer) if reviewer_present else None

                    rejection = None
                    requester_label = self._actor_requester_label(normalized_actor) if normalized_actor["kind"] == "human" else self._principal
                    if normalized_actor["kind"] != "human":
                        rejection = "human_creation_required"
                        if normalized_actor["kind"] == "member":
                            requester_label = "member:" + normalized_actor["member_id"]
                        elif normalized_actor["kind"] == "core":
                            requester_label = "core:" + normalized_actor["situation"]
                    elif ("requester" in copied
                          and not self._same_requester(normalized_actor, copied["requester"])):
                        rejection = "requester_mismatch"
                    elif (not self._is_admin_actor(normalized_actor)
                          and self._require_mailbox_for is not None
                          and not self._require_mailbox_for(self._actor_human_id(normalized_actor))):
                        rejection = "reminder_mailbox_required"
                    elif copied.get("intent") != "create_member":
                        rejection = "birth_intent_required"
                    else:
                        extra = set(copied) - ALLOWED_REQUEST_FIELDS
                        if extra:
                            rejection = _excluded_reason(extra)
                        elif raw_display not in (None, "") and not safe_display:
                            rejection = "invalid_display_name"
                        elif raw_initial not in (None, "") and not initial_present:
                            rejection = "invalid_initial_note"
                        elif raw_reviewer not in (None, "") and not reviewer_present:
                            rejection = "invalid_reviewer_note"
                        else:
                            rejection = MemberRegistry.creation_refusal(
                                _creation_arguments(safe_display, raw_initial), request_id)

                    if rejection is not None:
                        row = self._record_rejected_submission(
                            db, request_id=request_id, fingerprint=fingerprint,
                            requester_label=requester_label, display_name=safe_display,
                            initial_present=initial_present, initial_sha=initial_sha,
                            reviewer_present=reviewer_present, reviewer_sha=reviewer_sha,
                            now=now, reason=rejection,
                        )
                        reply = _reply("rejected", self._submit_result(row, action=action_label), rejection)
                        if operation_id is not None:
                            self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply

                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, False,
                                               _reply("unknown", reason="decision_unresolved"))
                    if initial_present:
                        written_notes.append(
                            _write_note_file(self.initial_notes_dir, request_id, raw_initial, initial_sha)
                        )
                    if reviewer_present:
                        written_notes.append(
                            _write_note_file(self.reviewer_notes_dir, request_id, raw_reviewer, reviewer_sha)
                        )

                    db.execute(
                        """INSERT INTO birth_requests (
                            request_id, fingerprint, requester, approver, state, display_name,
                            initial_note_present, initial_note_sha256,
                            reviewer_note_present, reviewer_note_sha256,
                            initial_note_discarded, reviewer_note_discarded, reviewer_note_deleted_at_ns,
                            queue_order, submitted_at_ns, queued_at_ns, ready_since_ns,
                            reminder_sent_at_ns, reminder_template_id, clock_stopped_at_ns, clock_stop_channel,
                            approved_at_ns, committed_at_ns, member_id, creator_rights_ended,
                            terminal_at_ns, terminal_reason
                        ) VALUES (?,?,?,NULL,'submitted',?,?,?,?,?,?,?,NULL,NULL,?,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,NULL,NULL)""",
                        (request_id, fingerprint, requester_label, safe_display,
                         int(initial_present), initial_sha, int(reviewer_present), reviewer_sha,
                         int(not initial_present), int(not reviewer_present), now),
                    )
                    self._append_event(
                        db, request_id, "submitted", now, "named_human",
                        {
                            "requester": requester_label,
                            "submitted_at_ns": now,
                            "display_name": safe_display,
                            "initial_note_present": initial_present,
                            "initial_note_sha256": initial_sha,
                            "reviewer_note_present": reviewer_present,
                            "reviewer_note_sha256": reviewer_sha,
                            "resource_terms": dict(BASELINE_RESOURCE_TERMS),
                        },
                    )
            except BaseException:
                for path in written_notes:
                    try:
                        _wipe_file(path)
                    except OSError:
                        pass
                raise

            domain_receipts.admitted(operation_id)
            reply = self._run_precheck(request_id, action_label=action_label)
            if operation_id is not None:
                with self._database(write=True) as db:
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
            return reply

    def _run_precheck(self, request_id, *, action_label="queue_birth"):
        with self._database() as db:
            row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                return _reply("rejected", reason="birth_request_not_found")
            if row["state"] != "submitted":
                return _reply("rejected", self._submit_result(row, action=action_label),
                              "birth_already_" + row["state"])
            projection, capacity = self._projection(db, row, action="birth_precheck")

        now = self._clock()
        if not capacity["admissible"]:
            reason = capacity["reason"] or "capacity_unavailable"
            fallback_used = self._model is None
            fallback_reason = "decision_model_not_configured" if self._model is None else None
            _wipe_file(self.initial_notes_dir / (request_id + ".json"))
            _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
            with self._database(write=True) as db:
                db.execute(
                    """UPDATE birth_requests SET state='rejected', queue_order=NULL,
                       initial_note_discarded=1, reviewer_note_discarded=1,
                       terminal_at_ns=?, terminal_reason=? WHERE request_id=?""",
                    (now, reason, request_id),
                )
                self._append_event(
                    db, request_id, "precheck", now, "core",
                    {
                        "precheck_outcome": "rejected",
                        "queued_at_ns": None,
                        "reason": reason,
                        "fallback_used": fallback_used,
                        "fallback_reason": fallback_reason,
                    },
                )
                self._append_event(
                    db, request_id, "rejected", now, "core",
                    {
                        "category": "rejected",
                        "reason": "rejected",
                        "rejection_reason": reason,
                        "effective_at_ns": now,
                        "reminder_sent_at_ns": None,
                        "left_queue_uncommitted": True,
                        "initial_note_discarded": True,
                        "reviewer_note_discarded": True,
                    },
                )
                updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
            return _reply("rejected", self._submit_result(updated, action=action_label,
                                                          fallback_used=fallback_used), reason)

        judgment, snapshot = self._consult_model(
            "birth_precheck", projection,
            (("queue", "Queue this human birth request without creating a member."),
             ("defer", "Leave the birth request unqueued.")),
        )
        now = self._clock()
        if not domain_receipts.authorized():
            return _reply("rejected", reason="human_not_authorized")
        with self._database() as db:
            current = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
            if current is None or current["fingerprint"] != row["fingerprint"]:
                return _reply("rejected", reason="birth_request_not_found")
            if current["state"] != "submitted":
                return _reply("rejected", self._submit_result(current, action=action_label),
                              "birth_already_" + current["state"])
            if ((snapshot is not None and self._snapshot(db) != snapshot)
                    or not self._check_capacity()["admissible"]):
                return _reply("known", self._submit_result(current, action=action_label),
                              "decision_snapshot_changed")
        if judgment is not None:
            if judgment["reason"] == "decision_excluded":
                _wipe_file(self.initial_notes_dir / (request_id + ".json"))
                _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
                with self._database(write=True) as db:
                    db.execute(
                        """UPDATE birth_requests SET state='rejected', queue_order=NULL,
                           initial_note_discarded=1, reviewer_note_discarded=1,
                           terminal_at_ns=?, terminal_reason='decision_excluded' WHERE request_id=?""",
                        (now, request_id),
                    )
                    self._append_event(
                        db, request_id, "precheck", now, "core",
                        {
                            "precheck_outcome": "rejected",
                            "queued_at_ns": None,
                            "reason": "decision_excluded",
                            "fallback_used": False,
                            "fallback_reason": None,
                        },
                    )
                    self._append_event(
                        db, request_id, "rejected", now, "core",
                        {
                            "category": "rejected",
                            "reason": "rejected",
                            "rejection_reason": "decision_excluded",
                            "effective_at_ns": now,
                            "reminder_sent_at_ns": None,
                            "left_queue_uncommitted": True,
                            "initial_note_discarded": True,
                            "reviewer_note_discarded": True,
                        },
                    )
                    updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                return _reply("rejected", self._submit_result(updated, action=action_label),
                              "decision_excluded")
            if judgment["status"] == "selected" and judgment["candidate_id"] == "defer":
                with self._database(write=True) as db:
                    self._append_event(
                        db, request_id, "precheck", now, "laya",
                        {
                            "precheck_outcome": "deferred",
                            "queued_at_ns": None,
                            "reason": judgment["reason"],
                            "fallback_used": False,
                            "fallback_reason": None,
                        },
                    )
                    current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                return _reply(
                    "known",
                    self._submit_result(current, action=action_label, fallback_used=False),
                    judgment["reason"],
                )
            if judgment["status"] == "selected" and judgment["candidate_id"] == "queue":
                fallback_used = False
                fallback_reason = None
                actor_role = "laya"
                reason = judgment["reason"]
            else:
                fallback_used = True
                fallback_reason = judgment["reason"]
                actor_role = "core"
                reason = "deterministic_precheck_passed"
        else:
            fallback_used = True
            fallback_reason = "decision_model_not_configured"
            actor_role = "core"
            reason = "deterministic_precheck_passed"

        with self._database(write=True) as db:
            next_order = db.execute(
                "SELECT COALESCE(MAX(queue_order), 0) + 1 FROM birth_requests WHERE state='queued'"
            ).fetchone()[0]
            db.execute(
                """UPDATE birth_requests SET state='queued', queue_order=?, queued_at_ns=?, ready_since_ns=?
                   WHERE request_id=?""",
                (next_order, now, now, request_id),
            )
            self._append_event(
                db, request_id, "queued", now, actor_role,
                {
                    "precheck_outcome": "queued",
                    "queued_at_ns": now,
                    "reason": reason,
                    "fallback_used": fallback_used,
                    "fallback_reason": fallback_reason,
                    "queue_order": next_order,
                },
            )
            updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
        return _reply("known", self._submit_result(updated, action=action_label, fallback_used=fallback_used))

    def precheck(self, request_id, *, actor, operation_id=None):
        """Run precheck and queue admission for a request still in ``submitted``."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        op_fingerprint = digest({
            "action": "precheck_birth", "request_id": request_id, "actor": normalized_actor,
        })
        with status_lock(self._lock_for("birth:precheck:" + request_id)), status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                if operation_id is not None:
                    prior = self._check_operation(db, operation_id, op_fingerprint)
                    if prior is not None:
                        return prior
                if headroom(self.path)["admission_closed"]:
                    return _reply("rejected", reason="lifecycle_storage_pressure")
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("rejected", reason="birth_request_not_found")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if self._row_origin(row) == "member":
                    reply = _reply("rejected", reason="member_birth_backend_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = self._expire_if_due(db, row, self._clock())
                if row is None:
                    return self._scan_pending(db, request_id, operation_id, op_fingerprint)
                if row["state"] != "submitted":
                    reply = _reply(
                        "known" if row["state"] == "queued" else "rejected",
                        self._submit_result(row, action="precheck_birth"),
                        None if row["state"] == "queued" else "birth_already_" + row["state"],
                    )
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                if operation_id is not None:
                    self._record_operation(db, operation_id, op_fingerprint, request_id, False,
                                           _reply("unknown", reason="decision_unresolved"))
            domain_receipts.admitted(operation_id)
            reply = self._run_precheck(request_id, action_label="precheck_birth")
            if operation_id is not None:
                with self._database(write=True) as db:
                    settled = reply["status"] in {"known", "rejected"}
                    self._record_operation(db, operation_id, op_fingerprint, request_id, settled, reply)
            return reply

    @staticmethod
    def _dispatched(db, request_id):
        # Only a passed final recheck could have sent this request to the registry.
        rows = db.execute("SELECT payload FROM birth_events WHERE request_id=? AND stage='commit_recheck' "
                          "ORDER BY sequence DESC", (request_id,))
        return any(json.loads(row[0]).get("recheck_outcome") == "pass" for row in rows)

    def _already_reserved(self, request_id, db=None):
        if self._lookup_birth is None or db is not None and not self._dispatched(db, request_id):
            return False
        prior = self._lookup_birth(request_id)
        status = prior.get("status") if isinstance(prior, dict) else getattr(prior, "status", None)
        result = prior.get("result") if isinstance(prior, dict) else getattr(prior, "result", None)
        member = (result or {}).get("member") or {}
        if status != "known":
            reason = prior.get("reason") if isinstance(prior, dict) else getattr(prior, "reason", None)
            if reason != "operation_not_found":
                raise PermissionError("Cannot verify original birth registration")
            return False
        return member.get("identity_state") in {"preparing", "registered"}

    @staticmethod
    def _timeout_due(row, now, *, email_reply=False):
        sent_at = row["reminder_sent_at_ns"]
        if row["state"] != "queued" or sent_at is None:
            return False
        # A reply polled at the exact boundary precedes that poll's timeout sweep.
        elapsed = now - sent_at
        return elapsed > BIRTH_TIMEOUT_WAIT_NS if email_reply else elapsed >= BIRTH_TIMEOUT_WAIT_NS

    def _discard_refusal(self, db, request_id):
        if self._commit_active(db, request_id):
            return "birth_commit_busy"
        if self._already_reserved(request_id, db):
            return "birth_registration_reserved"
        return None

    def _discard_draft(self, db, request_id, operation_id, fingerprint):
        """Share the reservation check and refusal receipt for withdrawal and rejection."""
        refusal = self._discard_refusal(db, request_id)
        if refusal:
            reply = _reply("rejected", reason=refusal)
            if operation_id is not None:
                self._record_operation(db, operation_id, fingerprint, request_id, True, reply)
            return reply
        _wipe_file(self.initial_notes_dir / (request_id + ".json"))
        _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
        return None

    @contextmanager
    def _claim_commit(self, db, request_id):
        # A recovery can resume an older approval after a different registration.
        # Bind the live lock to this attempt independently of approval order.
        with exclusive_file_lock(self._commit_lock):
            db.execute("INSERT OR REPLACE INTO birth_commit_owner VALUES (1,?)", (request_id,))
            yield

    @contextmanager
    def member_review(self, human_id):
        """Keep one queue acquisition around a member approval or its recovery."""
        with self.approval_guard(human_id), status_lock(self._lock):
            yield self._outside_queue

    @contextmanager
    def member_pipeline(self, request_id):
        """Release the queue during registration while retaining the original claim."""
        with ExitStack() as attempt:
            with self._database(write=True) as db:
                attempt.enter_context(self._claim_commit(db, request_id))
            with self._outside_queue():
                yield

    def _commit_active(self, db, request_id):
        """A stored claim alone survives a power loss. The writer's file lock does not."""
        if not self._commit_lock.exists():
            return False
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='birth_commit_owner'").fetchone():
            owner = db.execute("SELECT request_id FROM birth_commit_owner WHERE id=1").fetchone()
        else:
            owner = db.execute("SELECT request_id FROM birth_events WHERE stage='approved' "
                               "ORDER BY sequence DESC LIMIT 1").fetchone()
        if owner is None or owner[0] != request_id:
            return False
        try:
            with exclusive_file_lock(self._commit_lock):
                return False
        except PermissionError:
            return True

    def _checked_draft(self, row):
        request_id = row["request_id"]
        note = ""
        if row["initial_note_present"]:
            note = _read_note_file(self.initial_notes_dir, request_id, row["initial_note_sha256"])
            if note is None:
                return None, "initial_note_draft_unavailable"
        arguments = _creation_arguments(row["display_name"], note)
        return arguments, MemberRegistry.creation_refusal(arguments, request_id)

    def registration_pending(self, request_id):
        """Protect a dispatched birth until its original human and receipt are durable."""
        if not self.path.exists():
            return False
        with self._database() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='birth_requests'").fetchone():
                return False
            queued = db.execute("SELECT 1 FROM birth_requests WHERE request_id=? AND state='queued'",
                                (request_id,)).fetchone()
            return bool(queued) and self._dispatched(db, request_id)

    def _admission_view(self, db, row):
        """Derive priority from the last durable approval, including pre-upgrade events."""
        request_id = row["request_id"]
        state, reason = row["state"], row["terminal_reason"]
        if state == "queued":
            event = db.execute("""SELECT stage, payload FROM birth_events WHERE request_id=?
                AND stage IN ('approved','commit_recheck','commit_interrupted')
                ORDER BY sequence DESC LIMIT 1""", (request_id,)).fetchone()
            if event:
                payload = json.loads(event["payload"])
                reason = payload.get("reason")
                if event["stage"] == "approved":
                    state, reason = "rechecking", "approval_recheck"
                elif event["stage"] == "commit_recheck" and payload.get("recheck_outcome") == "pass":
                    state, reason = "committing", "registry_commit"
                elif payload.get("commit_outcome") == "unknown" and reason != "initial_note_draft_unavailable":
                    state = "unknown"
                elif payload.get("recheck_outcome") == "deferred":
                    state = "deferred"
                elif reason in _CAPACITY_WAITS:
                    # Older releases could wait at capacity before checking the draft.
                    _, refusal = self._checked_draft(row)
                    if refusal:
                        state, reason = "rejected", refusal
                    else:
                        state = "waiting_capacity"
                else:
                    state = "rejected"
                if state in {"committing", "rechecking"} and not self._commit_active(db, request_id):
                    if state == "committing":
                        state, reason = "unknown", "birth_commit_interrupted"
                    else:
                        state, reason = "deferred", "approval_recheck_interrupted"
            if (self._timeout_due(row, self._clock()) and not self._already_reserved(request_id, db)
                    and not self._commit_active(db, request_id)):
                if awaiting_replies(self._sender_for(row["requester"]), "birth", request_id,
                                    row["reminder_sent_at_ns"], required=row["scan_required"]):
                    # A pending scan cannot release a verified capacity claim,
                    # nor can an unapproved request acquire one by timing out.
                    if state == "queued":
                        state = "scan_pending"
                    reason = "reminder_scan_pending"
                else:
                    state, reason = "expired", "birth_timeout_due"
        return {"request_id": request_id, "state": state, "reason": reason,
                "priority": state in {"rechecking", "waiting_capacity", "committing", "unknown"}}

    def admission_info(self, request_id):
        """Read without the queue mutex while the resource writer holds the admission gate."""
        if self.path.exists():
            with self._database() as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row:
                    return self._admission_view(db, row)
        return {"request_id": request_id, "state": "missing", "reason": "birth_request_not_found",
                "priority": False}

    def admission_refusal(self, request_id):
        """Read only while the resource ledger holds its final admission lock."""
        with self._database() as db:
            row = db.execute("SELECT state, reminder_sent_at_ns FROM birth_requests WHERE request_id=?",
                             (request_id,)).fetchone()
            if row is None or row["state"] != "queued":
                return "birth_not_queued"
            if self._timeout_due(row, self._clock()):
                return "birth_timeout_due"
        return None

    def _scan_pending(self, db, request_id, operation_id, fingerprint):
        reply = _reply("rejected", reason="reminder_scan_pending")
        if operation_id is not None:
            self._record_operation(db, operation_id, fingerprint, request_id, True, reply)
        return reply

    def _expire_if_due(self, db, row, now, *, email_reply=False, approving=False, scans=None):
        """Apply B52 atomically. None blocks competing actions pending a scan."""
        if not self._timeout_due(row, now, email_reply=email_reply):
            return row
        sent_at = row["reminder_sent_at_ns"]
        request_id = row["request_id"]
        # A registry commit can outlive its reply. Preserve its original recovery
        # operation and notes even while the workflow still appears queued.
        if self._already_reserved(request_id, db) or not approving and self._commit_active(db, request_id):
            return row
        if awaiting_replies(self._sender_for(row["requester"]), "birth", request_id, sent_at,
                            cache=scans, required=row["scan_required"]):
            return None
        _wipe_file(self.initial_notes_dir / (request_id + ".json"))
        _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
        db.execute(
            """UPDATE birth_requests SET
                state='withdrawn', queue_order=NULL,
                initial_note_discarded=1, reviewer_note_discarded=1,
                terminal_at_ns=?, terminal_reason='timeout'
               WHERE request_id=?""",
            (now, request_id),
        )
        self._append_event(db, request_id, "withdrawn", now, "core", {
            "category": "withdrawn",
            "reason": "timeout",
            "effective_at_ns": now,
            "reminder_sent_at_ns": sent_at,
            "left_queue_uncommitted": True,
            "initial_note_discarded": True,
            "reviewer_note_discarded": True,
        })
        return db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()

    def _commit_refusal(self, db, row, now, operation_id, fingerprint):
        request_id = row["request_id"]
        row = self._expire_if_due(db, row, now, approving=True)
        if row is None:
            return self._scan_pending(db, request_id, operation_id, fingerprint)
        if row["state"] == "queued":
            return None
        reply = _reply("rejected", {"state": "blocked", "action": "commit_birth",
                                    "request_id": row["request_id"], "birth_state": row["state"]},
                       "birth_already_" + row["state"])
        if operation_id is not None:
            self._record_operation(db, operation_id, fingerprint, row["request_id"], True, reply)
        return reply

    def commit(self, request_id, *, actor, operation_id=None, intent="approve_birth", extra_fields=None):
        """Approve and atomically commit one queued birth request serially."""
        normalized_actor = self._actor(actor)
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        if request_id is not None:
            request_id = self._identifier(request_id, "request")
        extra_fields = dict(extra_fields or {})
        op_fingerprint = digest({
            "action": "commit_birth", "request_id": request_id, "actor": normalized_actor,
            "intent": intent, "extra": extra_fields,
        })

        # Only the original, fingerprint-matched approval can recover its
        # completed consultation. All local admission checks still run.
        review = {}

        def unauthorized(db):
            reply = _reply("rejected", reason="human_not_authorized")
            if operation_id is not None:
                self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
            return reply

        with self.approval_guard(self._actor_human_id(normalized_actor)), status_lock(self._lock), ExitStack() as attempt:
            self._ensure()
            with self._database(write=True) as db:
                if operation_id is not None:
                    prior = self._check_operation(db, operation_id, op_fingerprint, review=review)
                    if prior is not None:
                        return prior
                if headroom(self.path)["admission_closed"] and not (request_id and self._already_reserved(request_id)):
                    return _reply("rejected", reason="lifecycle_storage_pressure")
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if request_id is None:
                    reply = _reply("rejected", reason="birth_request_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply
                if extra_fields:
                    reply = _reply("rejected", reason="birth_edit_not_permitted")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if intent not in {"approve_birth", "commit_birth", "create_member"}:
                    reply = _reply("rejected", reason="birth_approval_intent_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("rejected", reason="birth_request_not_found")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if "origin" in row.keys() and row["origin"] == "member":
                    reply = _reply("rejected", reason="member_birth_backend_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                approver_label = self._actor_requester_label(normalized_actor)
                if row["state"] == "committed":
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "commit_birth",
                        "request_id": request_id,
                        "birth_state": "committed",
                        "member_id": row["member_id"],
                        "birth_timestamp_ns": row["committed_at_ns"],
                        "creator_rights_ended": True,
                        "fallback_used": False,
                        "request": self._state_view(row),
                    })
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["state"] == "submitted":
                    reply = _reply("rejected", {"state": "blocked", "action": "commit_birth",
                                               "request_id": request_id, "birth_state": "submitted"},
                                   "birth_not_queued")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                try:
                    attempt.enter_context(self._claim_commit(db, request_id))
                except PermissionError:
                    return _reply("rejected", reason="birth_commit_busy")

                approval_ns = self._clock()
                refusal = self._commit_refusal(db, row, approval_ns, operation_id, op_fingerprint)
                if refusal is not None:
                    return refusal

                # Recheck old queued drafts too. Nothing has reached the registry
                # or requested priority at this point.
                arguments, reason = self._checked_draft(row)
                if reason is None and self._lookup_birth is not None:
                    prior = self._lookup_birth(request_id, arguments)
                    if prior.status == "known" and not self._dispatched(db, request_id):
                        reason = "operation_conflict"
                    elif prior.status != "known" and prior.reason != "operation_not_found":
                        reason = prior.reason or "birth_lookup_unavailable"
                if reason:
                    self._append_event(db, request_id, "commit_recheck", approval_ns, "core", {
                        "recheck_outcome": "blocked", "reason": reason, "commit_outcome": "not_committed",
                    })
                    reply = _reply("rejected", {
                        "state": "blocked", "action": "commit_birth", "request_id": request_id,
                        "birth_state": "queued", "request": self._state_view(row),
                    }, reason)
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                if review:
                    approval_ns = review["approved_at_ns"]
                else:
                    self._append_event(db, request_id, "approved", approval_ns, "named_human", {
                        "requester": row["requester"], "approver": approver_label, "approved_at_ns": approval_ns,
                    })
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, False,
                                               _reply("unknown", reason="decision_unresolved"))
                    projection, _ = self._projection(db, row, action="birth_commit", approver=approver_label)

            domain_receipts.admitted(operation_id)
            if self._birth_admission is not None:
                self._birth_admission(request_id)
            judgment, snapshot = (review["judgment"], None) if review else self._consult_model(
                "birth_recheck", projection,
                (("pass", "Conditions for this human birth commit still hold."),
                 ("defer", "Defer the human birth commit without creating a member.")),
            )
            if not domain_receipts.authorized():
                with self._database(write=True) as db:
                    return unauthorized(db)
            if snapshot is not None and self._current_snapshot() != snapshot:
                now = self._clock()
                with self._database(write=True) as db:
                    self._append_event(db, request_id, "commit_recheck", now, "core", {
                        "recheck_outcome": "stale", "reason": "decision_snapshot_changed",
                        "commit_outcome": "not_committed", "fallback_used": False,
                    })
                    current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                    reply = _reply("rejected", {
                        "state": "stale", "action": "commit_birth", "request_id": request_id,
                        "birth_state": "queued", "fallback_used": False,
                        "request": self._state_view(current),
                    }, "decision_snapshot_changed")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id,
                                               reply["status"] != "unknown", reply)
                return reply
            if judgment is not None:
                if judgment["reason"] == "decision_excluded":
                    now = self._clock()
                    with self._database(write=True) as db:
                        self._append_event(
                            db, request_id, "commit_recheck", now, "core",
                            {
                                "requester": row["requester"],
                                "approver": self._principal,
                                "approved_at_ns": approval_ns,
                                "recheck_outcome": "blocked",
                                "reason": "decision_excluded",
                                "fallback_used": False,
                                "fallback_reason": None,
                                "commit_outcome": "not_committed",
                                "member_id": None,
                                "creator_rights_ended": False,
                            },
                        )
                        current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                             (request_id,)).fetchone()
                        reply = _reply(
                            "rejected",
                            {"state": "blocked", "action": "commit_birth", "request_id": request_id,
                             "birth_state": "queued", "fallback_used": False,
                             "request": self._state_view(current)},
                            "decision_excluded",
                        )
                        if operation_id is not None:
                            self._record_operation(db, operation_id, op_fingerprint, request_id,
                                               reply["status"] != "unknown", reply)
                    return reply
                if judgment["status"] == "selected" and judgment["candidate_id"] == "defer":
                    now = self._clock()
                    with self._database(write=True) as db:
                        self._append_event(
                            db, request_id, "commit_recheck", now, "laya",
                            {
                                "requester": row["requester"],
                                "approver": self._principal,
                                "approved_at_ns": approval_ns,
                                "recheck_outcome": "deferred",
                                "reason": judgment["reason"],
                                "fallback_used": False,
                                "fallback_reason": None,
                                "commit_outcome": "not_committed",
                                "member_id": None,
                                "creator_rights_ended": False,
                            },
                        )
                        current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                             (request_id,)).fetchone()
                        reply = _reply(
                            "known",
                            {"state": "deferred", "action": "commit_birth", "request_id": request_id,
                             "birth_state": "queued", "fallback_used": False,
                             "request": self._state_view(current)},
                            judgment["reason"],
                        )
                        if operation_id is not None:
                            self._record_operation(db, operation_id, op_fingerprint, request_id,
                                               reply["status"] != "unknown", reply)
                    return reply
                if judgment["status"] == "selected" and judgment["candidate_id"] == "pass":
                    fallback_used = False
                    fallback_reason = None
                    recheck_actor = "laya"
                    recheck_reason = judgment["reason"]
                else:
                    fallback_used = True
                    fallback_reason = judgment["reason"]
                    recheck_actor = "core"
                    recheck_reason = "deterministic_recheck_passed"
            else:
                fallback_used = True
                fallback_reason = "decision_model_not_configured"
                recheck_actor = "core"
                recheck_reason = "deterministic_recheck_passed"

            review = {"approved_at_ns": approval_ns, "judgment": judgment}

            def checkpoint(db, reply):
                if operation_id is not None:
                    settled = reply["status"] != "unknown" and reply["reason"] not in _CAPACITY_WAITS
                    record = reply if settled else {**reply, "commit_review": review}
                    self._record_operation(db, operation_id, op_fingerprint, request_id, settled, record)

            capacity = self._check_capacity()
            if not capacity["admissible"] and not self._already_reserved(request_id):
                now = self._clock()
                reason = capacity["reason"] or "capacity_unavailable"
                with self._database(write=True) as db:
                    self._append_event(
                        db, request_id, "commit_recheck", now, recheck_actor,
                        {
                            "requester": row["requester"],
                            "approver": self._principal,
                            "approved_at_ns": approval_ns,
                            "recheck_outcome": "blocked",
                            "reason": reason,
                            "fallback_used": fallback_used,
                            "fallback_reason": fallback_reason,
                            "commit_outcome": "not_committed",
                            "member_id": None,
                            "creator_rights_ended": False,
                        },
                    )
                    current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                    reply = _reply(
                        "rejected",
                        {"state": "waiting_capacity" if reason in _CAPACITY_WAITS else "blocked",
                         "action": "commit_birth", "request_id": request_id,
                         "birth_state": "queued", "fallback_used": fallback_used,
                         "request": self._state_view(current)},
                        reason,
                    )
                    checkpoint(db, reply)
                return reply

            with self._database(write=True) as db:
                current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                     (request_id,)).fetchone()
                if current is None:
                    return _reply("rejected", reason="birth_request_not_found")
                if not domain_receipts.authorized():
                    return unauthorized(db)
                recheck_ns = self._clock()
                refusal = self._commit_refusal(db, current, recheck_ns, operation_id, op_fingerprint)
                if refusal is not None:
                    return refusal
                self._append_event(
                    db, request_id, "commit_recheck", recheck_ns, recheck_actor,
                    {
                        "requester": row["requester"],
                        "approver": self._principal,
                        "approved_at_ns": approval_ns,
                        "recheck_outcome": "pass",
                        "reason": recheck_reason,
                        "fallback_used": fallback_used,
                        "fallback_reason": fallback_reason,
                    },
                )

                # A crash in the registry must leave a resumable original ID.
                checkpoint(db, _reply("unknown", reason="birth_commit_pending"))

            try:
                with self._outside_queue():
                    created = self._commit_birth(arguments["name"], arguments["initial_note"], request_id)
            except Exception:
                now = self._clock()
                with self._database(write=True) as db:
                    self._append_event(
                        db, request_id, "commit_interrupted", now, "core",
                        {
                            "requester": row["requester"],
                            "approver": self._principal,
                            "approved_at_ns": approval_ns,
                            "recheck_outcome": "pass",
                            "reason": "birth_commit_interrupted",
                            "fallback_used": fallback_used,
                            "fallback_reason": fallback_reason,
                            "commit_outcome": "unknown",
                            "member_id": None,
                            "birth_timestamp_ns": None,
                            "creator_rights_ended": False,
                        },
                    )
                    current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                    reply = _reply(
                        "unknown",
                        {"state": "unknown", "action": "commit_birth", "request_id": request_id,
                         "birth_state": "queued", "fallback_used": fallback_used,
                         "request": self._state_view(current)},
                        "birth_commit_interrupted",
                    )
                    checkpoint(db, reply)
                return reply

            member = (created.get("result") or {}).get("member") or {} if type(created) is dict else {}
            member_id = member.get("member_id")
            identity_state = member.get("identity_state")
            if (type(created) is not dict or created.get("status") != "known"
                    or type(member_id) is not str or identity_state != "registered"):
                now = self._clock()
                status = created.get("status") if type(created) is dict else "unknown"
                if status not in {"known", "rejected", "unknown"}:
                    status = "unknown"
                reason = (created.get("reason") if type(created) is dict else None) or (
                    "birth_commit_incomplete" if identity_state == "preparing" else "birth_commit_failed"
                )
                if status == "known":
                    status = "unknown" if identity_state == "preparing" else "rejected"
                commit_outcome = "unknown" if status == "unknown" else "failed"
                with self._database(write=True) as db:
                    # Admission has released the resource ledger. Apply any timeout
                    # here so neither writer waits on the other's transaction.
                    if reason == "birth_timeout_due":
                        current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                             (request_id,)).fetchone()
                        if current is not None:
                            refusal = self._commit_refusal(db, current, now, operation_id, op_fingerprint)
                            if refusal is not None:
                                return refusal
                    self._append_event(
                        db, request_id, "commit_interrupted", now, "core",
                        {
                            "requester": row["requester"],
                            "approver": self._principal,
                            "approved_at_ns": approval_ns,
                            "recheck_outcome": "pass",
                            "reason": reason,
                            "fallback_used": fallback_used,
                            "fallback_reason": fallback_reason,
                            "commit_outcome": commit_outcome,
                            "member_id": None,
                            "birth_timestamp_ns": None,
                            "creator_rights_ended": False,
                        },
                    )
                    current = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (request_id,)).fetchone()
                    reply = _reply(
                        status,
                        {"state": self._admission_view(db, current)["state"],
                         "action": "commit_birth", "request_id": request_id,
                         "birth_state": "queued", "fallback_used": fallback_used,
                         "request": self._state_view(current)},
                        reason,
                    )
                    checkpoint(db, reply)
                return reply

            return self._finish_registration(row, member, normalized_actor, approval_ns, fallback_used,
                                             fallback_reason, operation_id, op_fingerprint)

    def _finish_registration(self, row, member, normalized_actor, approval_ns, fallback_used,
                             fallback_reason, operation_id=None, op_fingerprint=None):
        member_id = member["member_id"]
        request_id = row["request_id"]
        approver_label = self._actor_requester_label(normalized_actor)
        birth_ns = member.get("created_at_ns")
        if type(birth_ns) is not int:
            birth_ns = self._clock()
        if self._on_birth_committed is not None:
            self._on_birth_committed(member_id, self._actor_human_id(normalized_actor))
        with self._database(write=True) as db:
            db.execute(
                """UPDATE birth_requests SET
                    state='committed', approver=?, approved_at_ns=?, committed_at_ns=?,
                    member_id=?, creator_rights_ended=1, queue_order=NULL,
                    terminal_at_ns=?, terminal_reason='committed', initial_note_discarded=1
                   WHERE request_id=?""",
                (approver_label, approval_ns, birth_ns, member_id, birth_ns, request_id),
            )
            self._append_event(
                db, request_id, "committed", birth_ns, "core",
                {
                    "requester": row["requester"],
                    "approver": approver_label,
                    "approved_at_ns": approval_ns,
                    "recheck_outcome": "pass",
                    "fallback_used": fallback_used,
                    "fallback_reason": fallback_reason,
                    "commit_outcome": "committed",
                    "member_id": member_id,
                    "birth_timestamp_ns": birth_ns,
                    "creator_rights_ended": True,
                },
            )
            committed_row = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                       (request_id,)).fetchone()
            reply = _reply("known", {
                "state": "executed",
                "action": "commit_birth",
                "request_id": request_id,
                "birth_state": "committed",
                "member_id": member_id,
                "birth_timestamp_ns": birth_ns,
                "creator_rights_ended": True,
                "fallback_used": fallback_used,
                "request": self._state_view(committed_row),
            })
            if operation_id is not None:
                self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
        _wipe_file(self.initial_notes_dir / (request_id + ".json"))
        return reply

    def registration_guard(self, human_id):
        """Keep a creator's departure and final registration mutually exclusive."""
        return status_lock(self._lock_for("birth:creator:" + human_id))

    @contextmanager
    def approval_guard(self, human_id):
        """Serialize final reviews and commits without occupying the draft queue."""
        with status_lock(self._lock_for("birth:approval")), self.registration_guard(human_id):
            yield

    def reconcile_creator(self, human_id):
        """Complete the bookkeeping of a proved registration, never approve a new one."""
        if not self.path.exists() or self._lookup_birth is None or human_id == self._admin_id:
            return []
        completed = []
        with status_lock(self._lock):
            self._ensure()
            with self._database() as db:
                candidates = db.execute("SELECT * FROM birth_requests WHERE state='queued' AND requester=?",
                                        (human_id,)).fetchall()
                pending = []
                for row in candidates:
                    key = row["request_id"]
                    if not self._already_reserved(key, db):
                        continue
                    if self._commit_active(db, key):
                        raise PermissionError("birth_commit_busy")
                    arguments, refusal = self._checked_draft(row)
                    if refusal:
                        raise PermissionError(refusal)
                    original = self._lookup_birth(key, arguments)
                    member = (original.result or {}).get("member") or {}
                    if original.status != "known" or member.get("identity_state") != "registered":
                        raise PermissionError("birth_registration_reserved")
                    events = db.execute("""SELECT payload FROM birth_events WHERE request_id=?
                        AND stage='commit_recheck' ORDER BY sequence DESC""", (key,))
                    passed = next(item for item in map(lambda e: json.loads(e[0]), events)
                                  if item.get("recheck_outcome") == "pass")
                    pending.append((row, member, passed))
            for row, member, passed in pending:
                self._finish_registration(row, member, {"kind": "human", "human_id": human_id},
                    passed["approved_at_ns"], passed.get("fallback_used", False), passed.get("fallback_reason"))
                completed.append(row["request_id"])
        return completed

    def withdraw(self, request_id, *, actor, operation_id=None):
        """Voluntarily withdraw an uncommitted birth request as the named human."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        op_fingerprint = digest({
            "action": "withdraw_birth", "request_id": request_id, "actor": normalized_actor,
        })

        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                if operation_id is not None:
                    prior = self._check_operation(db, operation_id, op_fingerprint)
                    if prior is not None:
                        return prior
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("rejected", reason="birth_request_not_found")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                now = self._clock()
                row = self._expire_if_due(db, row, now)
                if row is None:
                    return self._scan_pending(db, request_id, operation_id, op_fingerprint)
                if row["state"] == "withdrawn" and row["terminal_reason"] == "human_cancelled":
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "withdraw_birth",
                        "request_id": request_id,
                        "birth_state": "withdrawn",
                        "reason": "human_cancelled",
                        "left_queue_uncommitted": True,
                        "initial_note_discarded": True,
                        "reviewer_note_discarded": True,
                        "request": self._state_view(row),
                    })
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["state"] in TERMINAL_BIRTH_STATES:
                    reply = _reply("rejected", reason="birth_already_" + row["state"])
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                refusal = self._discard_draft(db, request_id, operation_id, op_fingerprint)
                if refusal is not None:
                    return refusal
                db.execute(
                    """UPDATE birth_requests SET
                        state='withdrawn', queue_order=NULL,
                        initial_note_discarded=1, reviewer_note_discarded=1,
                        terminal_at_ns=?, terminal_reason='human_cancelled'
                       WHERE request_id=?""",
                    (now, request_id),
                )
                self._append_event(
                    db, request_id, "withdrawn", now, "named_human",
                    {
                        "category": "withdrawn",
                        "reason": "human_cancelled",
                        "effective_at_ns": now,
                        "reminder_sent_at_ns": row["reminder_sent_at_ns"],
                        "left_queue_uncommitted": True,
                        "initial_note_discarded": True,
                        "reviewer_note_discarded": True,
                    },
                )
                updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                reply = _reply("known", {
                    "state": "executed",
                    "action": "withdraw_birth",
                    "request_id": request_id,
                    "birth_state": "withdrawn",
                    "reason": "human_cancelled",
                    "left_queue_uncommitted": True,
                    "initial_note_discarded": True,
                    "reviewer_note_discarded": True,
                    "request": self._state_view(updated),
                })
                if operation_id is not None:
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                return reply

    def reject(self, request_id, *, actor, operation_id=None, reason=None, extra_fields=None):
        """Explicitly reject a non-terminal birth request as the named human."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        extra_fields = dict(extra_fields or {})
        rejection_reason = "human_rejected" if reason is None else reason
        if type(rejection_reason) is not str or _REASON.fullmatch(rejection_reason) is None:
            raise ValueError("A normalized rejection reason is required")
        op_fingerprint = digest({
            "action": "reject_birth", "request_id": request_id, "actor": normalized_actor,
            "reason": rejection_reason, "extra": extra_fields,
        })

        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                if operation_id is not None:
                    prior = self._check_operation(db, operation_id, op_fingerprint)
                    if prior is not None:
                        return prior
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if extra_fields:
                    reply = _reply("rejected", reason="birth_edit_not_permitted")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("rejected", reason="birth_request_not_found")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                now = self._clock()
                row = self._expire_if_due(db, row, now)
                if row is None:
                    return self._scan_pending(db, request_id, operation_id, op_fingerprint)
                if row["state"] == "rejected" and row["terminal_reason"] == rejection_reason:
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "reject_birth",
                        "request_id": request_id,
                        "birth_state": "rejected",
                        "reason": rejection_reason,
                        "left_queue_uncommitted": True,
                        "initial_note_discarded": True,
                        "reviewer_note_discarded": True,
                        "request": self._state_view(row),
                    })
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["state"] in TERMINAL_BIRTH_STATES:
                    reply = _reply("rejected", reason="birth_already_" + row["state"])
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                refusal = self._discard_draft(db, request_id, operation_id, op_fingerprint)
                if refusal is not None:
                    return refusal
                db.execute(
                    """UPDATE birth_requests SET
                        state='rejected', queue_order=NULL,
                        initial_note_discarded=1, reviewer_note_discarded=1,
                        terminal_at_ns=?, terminal_reason=?
                       WHERE request_id=?""",
                    (now, rejection_reason, request_id),
                )
                self._append_event(
                    db, request_id, "rejected", now, "named_human",
                    {
                        "category": "rejected",
                        "reason": "rejected",
                        "rejection_reason": rejection_reason,
                        "effective_at_ns": now,
                        "reminder_sent_at_ns": row["reminder_sent_at_ns"],
                        "left_queue_uncommitted": True,
                        "initial_note_discarded": True,
                        "reviewer_note_discarded": True,
                    },
                )
                updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                reply = _reply("known", {
                    "state": "executed",
                    "action": "reject_birth",
                    "request_id": request_id,
                    "birth_state": "rejected",
                    "reason": rejection_reason,
                    "left_queue_uncommitted": True,
                    "initial_note_discarded": True,
                    "reviewer_note_discarded": True,
                    "request": self._state_view(updated),
                })
                if operation_id is not None:
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                return reply

    def stop_clock(self, request_id, *, actor, channel="in_reef", operation_id=None, scanned_sent_at=None):
        """Stop the 7-day timeout clock without committing the birth request."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        if operation_id is not None:
            operation_id = self._identifier(operation_id, "operation")
        if channel not in CLOCK_STOP_CHANNELS:
            raise ValueError("Unsupported clock-stop channel")
        op_fingerprint = digest({
            "action": "stop_birth_clock", "request_id": request_id, "actor": normalized_actor,
            "channel": channel,
        })

        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                if operation_id is not None:
                    prior = self._check_operation(db, operation_id, op_fingerprint)
                    if prior is not None:
                        return prior
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("rejected", reason="birth_request_not_found")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                now = self._clock()
                if scanned_sent_at is not None:
                    if channel != "email_reply" or row["reminder_sent_at_ns"] != scanned_sent_at:
                        reply = _reply("rejected", reason="reminder_clock_changed")
                        if operation_id is not None:
                            self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply
                else:
                    row = self._expire_if_due(db, row, now, email_reply=channel == "email_reply")
                    if row is None:
                        return self._scan_pending(db, request_id, operation_id, op_fingerprint)
                if row["state"] != "queued":
                    reason = "birth_not_queued" if row["state"] == "submitted" else "birth_already_" + row["state"]
                    reply = _reply("rejected", reason=reason)
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if channel == "email_reply" and row["reminder_sent_at_ns"] is None:
                    reply = _reply("rejected", reason="reminder_not_sent")
                    if operation_id is not None:
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                db.execute(
                    """UPDATE birth_requests SET
                        reminder_sent_at_ns=NULL, reminder_template_id=NULL,
                        clock_stopped_at_ns=?, clock_stop_channel=?, ready_since_ns=?
                       WHERE request_id=?""",
                    (now, channel, now, request_id),
                )
                self._append_event(
                    db, request_id, "clock_stopped", now, "named_human",
                    {
                        "clock_stopped_at_ns": now,
                        "channel": channel,
                        "committed": False,
                        "reminder_sent_at_ns": row["reminder_sent_at_ns"],
                    },
                )
                updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                reply = _reply("known", {
                    "state": "executed",
                    "action": "stop_birth_clock",
                    "request_id": request_id,
                    "birth_state": "queued",
                    "committed": False,
                    "clock_stopped_at_ns": now,
                    "channel": channel,
                    "request": self._state_view(updated, now=now),
                })
                if operation_id is not None:
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                return reply

    def evaluate_reminders(self):
        """Check 24h reminder readiness, paused-mailbox waiting, and 7-day timeouts."""
        with status_lock(self._lock):
            self._ensure()
            now = self._clock()
            ready_candidates = []
            retries = reminder_retry.RetrySummary()
            ready_ids = []
            sent_ids = []
            timed_out_ids = []
            scans = {}
            any_mailbox = self._mailbox_configured_for()
            with self._database(write=True) as db:
                for row in self._queued_rows(db):
                    if self._row_origin(row) == "member":
                        continue
                    request_id = row["request_id"]
                    sent_at = row["reminder_sent_at_ns"]
                    if sent_at is not None:
                        checked = self._expire_if_due(db, row, now, scans=scans)
                        if checked is not None and checked["state"] == "withdrawn":
                            timed_out_ids.append(request_id)
                        continue

                    ready_since = row["ready_since_ns"]
                    if ready_since is not None and now - ready_since >= BIRTH_REMINDER_WAIT_NS:
                        ready_ids.append(request_id)
                        if not retries.waiting(db, ("birth", request_id, ready_since), now):
                            ready_candidates.append((request_id, ready_since, row["requester"]))

            for request_id, ready_since, requester in ready_candidates:
                sender = self._sender_for(requester)
                if sender is None:
                    continue
                any_mailbox = True
                if headroom(self.path)["admission_closed"]:
                    break
                payload = {
                    "template_id": BIRTH_REMINDER_TEMPLATE_ID,
                    "request_id": request_id,
                    "state": "queued",
                    "ready_since_ns": ready_since,
                    "sent_at_ns": now,
                }
                try:
                    deliver_reminder(sender, payload)
                except ReminderDeliveryUncertain:
                    with self._database(write=True) as db:
                        db.execute("""UPDATE birth_requests SET delivery_uncertain=1
                            WHERE request_id=? AND state='queued' AND ready_since_ns=?
                            AND reminder_sent_at_ns IS NULL AND delivery_uncertain IS NOT 1""",
                            (request_id, ready_since))
                    retries.uncertain += 1
                    continue
                except Exception:
                    with self._database(write=True) as db:
                        if not db.execute("SELECT 1 FROM birth_requests WHERE request_id=? AND state='queued' "
                                          "AND ready_since_ns=? AND reminder_sent_at_ns IS NULL",
                                          (request_id, ready_since)).fetchone():
                            continue
                        if not retries.first_failure(db, ("birth", request_id, ready_since), self._clock()):
                            continue
                        self._append_event(
                            db, request_id, "reminder_failed", now, "core",
                            {
                                "attempted_at_ns": now,
                                "template_id": BIRTH_REMINDER_TEMPLATE_ID,
                                "reason": "reminder_delivery_failed",
                            },
                        )
                    continue
                sent_at = self._clock()
                payload["sent_at_ns"] = sent_at
                with self._database(write=True) as db:
                    updated = db.execute(
                        "UPDATE birth_requests SET reminder_sent_at_ns=?, reminder_template_id=?, "
                        "scan_required=?, delivery_uncertain=0 "
                        "WHERE request_id=? AND state='queued' AND ready_since_ns=? AND reminder_sent_at_ns IS NULL",
                        (sent_at, BIRTH_REMINDER_TEMPLATE_ID, int(scans_replies(sender)), request_id, ready_since),
                    ).rowcount
                    if not updated:
                        continue
                    self._append_event(
                        db, request_id, "reminder_sent", sent_at, "core",
                        {
                            "reminder_sent_at_ns": sent_at,
                            "template_id": BIRTH_REMINDER_TEMPLATE_ID,
                            "timeout_deadline_ns": sent_at + BIRTH_TIMEOUT_WAIT_NS,
                        },
                    )
                sent_ids.append(request_id)

            return _reply("known", {
                "mailbox_configured": any_mailbox,
                "ready_request_ids": ready_ids,
                "sent_request_ids": sent_ids,
                "timed_out_request_ids": timed_out_ids,
                **retries.view(),
            })

    def reorder_queue(self, operation_id, *, actor, request_id=None):
        """Reorder non-terminal queued items via human selection or Laya judgment."""
        normalized_actor = self._actor(actor)
        operation_id = self._identifier(operation_id, "operation")
        if request_id is not None:
            request_id = self._identifier(request_id, "request")
        op_fingerprint = digest({
            "action": "reorder_birth_queue", "actor": normalized_actor, "request_id": request_id,
        })

        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                prior = self._check_operation(db, operation_id, op_fingerprint)
                if prior is not None:
                    return prior
                if headroom(self.path)["admission_closed"]:
                    return _reply("rejected", reason="lifecycle_storage_pressure")
                if normalized_actor["kind"] == "member":
                    reply = _reply("rejected", reason="birth_queue_access_denied")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                queued = self._queued_rows(db)
                current_order = [row["request_id"] for row in queued]
                now = self._clock()

                if request_id is not None:
                    if normalized_actor["kind"] != "human":
                        reply = _reply("rejected", reason="human_creation_required")
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply
                    target = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                        (request_id,)).fetchone()
                    if target is None:
                        reply = _reply("rejected", reason="birth_request_not_found")
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply
                    is_admin = self._is_admin_actor(normalized_actor)
                    if not is_admin and not self._same_requester(normalized_actor, target["requester"]):
                        reply = _reply("rejected", reason="requester_mismatch")
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply
                    if target["state"] != "queued":
                        reason = ("birth_not_queued" if target["state"] == "submitted"
                                  else "birth_already_" + target["state"])
                        reply = _reply("rejected", reason=reason)
                        self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                        return reply
                    if is_admin:
                        new_order = [request_id] + [item for item in current_order if item != request_id]
                        visible_queue = new_order
                    else:
                        own_slots = [idx for idx, row in enumerate(queued)
                                     if self._same_requester(normalized_actor, row["requester"])]
                        own_ids = [queued[idx]["request_id"] for idx in own_slots]
                        new_own = [request_id] + [item for item in own_ids if item != request_id]
                        new_order = list(current_order)
                        for slot, item_id in zip(own_slots, new_own):
                            new_order[slot] = item_id
                        visible_queue = new_own
                    for idx, item_id in enumerate(new_order, 1):
                        db.execute("UPDATE birth_requests SET queue_order=? WHERE request_id=?",
                                   (idx, item_id))
                    self._append_event(
                        db, request_id, "queue_selected", now, "named_human",
                        {
                            "selected_request_id": request_id,
                            **_queue_view(visible_queue, "queue_order"),
                            "reordered": new_order != current_order,
                        },
                    )
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "reorder_birth_queue",
                        "request_id": request_id,
                        **_queue_view(visible_queue),
                        "reordered": new_order != current_order,
                        "fallback_used": False,
                    })
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                if normalized_actor["kind"] == "human" and not self._is_admin_actor(normalized_actor):
                    reply = _reply("rejected", reason="admin_required")
                    self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply

                if len(queued) < 2:
                    fallback_used = self._model is None
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "reorder_birth_queue",
                        **_queue_view(current_order),
                        "reordered": False,
                        "fallback_used": fallback_used,
                    })
                    self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply

                projection = {
                    "action": "birth_queue_order",
                    "queued_count": len(queued),
                    "queued_requests": [
                        {
                            "request_id": item["request_id"],
                            "requester": item["requester"],
                            "display_name": item["display_name"],
                            "queued_at_ns": item["queued_at_ns"],
                            "queue_order": item["queue_order"],
                            "initial_note_present": bool(item["initial_note_present"]),
                            "reviewer_note_present": bool(item["reviewer_note_present"]),
                        }
                        for item in queued[:16]
                    ],
                }
                options = [("keep_order", "Keep the current global birth queue FIFO order.")] + [
                    ("promote_" + item["request_id"],
                     "Move queued birth request " + item["request_id"] + " to the front.")
                    for item in queued[1:8]
                ]

                self._record_operation(db, operation_id, op_fingerprint, None, False,
                                       _reply("unknown", reason="decision_unresolved"))
                revision = db.execute("SELECT value FROM birth_revision WHERE id=1").fetchone()[0]
            domain_receipts.admitted(operation_id)
            judgment, snapshot = self._consult_model("birth_queue_order", projection, options)
            now = self._clock()
            with self._database(write=True) as db:
                current_revision = db.execute("SELECT value FROM birth_revision WHERE id=1").fetchone()[0]
                if not domain_receipts.authorized():
                    reply = _reply("rejected", reason="human_not_authorized")
                elif (current_revision != revision or (snapshot is not None and self._snapshot(db) != snapshot)
                      or current_order != [r["request_id"] for r in self._queued_rows(db)]):
                    reply = _reply("rejected", {"state": "stale"}, "decision_snapshot_changed")
                else:
                    reply = None
                if reply is not None:
                    self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply
                if judgment is None:
                    reply = _reply("known", {
                        "state": "executed",
                        "action": "reorder_birth_queue",
                        **_queue_view(current_order),
                        "reordered": False,
                        "fallback_used": True,
                    })
                    self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply
                if judgment["reason"] == "decision_excluded":
                    reply = _reply("rejected", {"state": "blocked", "action": "reorder_birth_queue"},
                                   "decision_excluded")
                    self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                    return reply
                if judgment["status"] == "selected" and judgment["candidate_id"].startswith("promote_"):
                    promoted_id = judgment["candidate_id"][len("promote_"):]
                    if promoted_id in current_order:
                        new_order = [promoted_id] + [item for item in current_order if item != promoted_id]
                        for idx, item_id in enumerate(new_order, 1):
                            db.execute("UPDATE birth_requests SET queue_order=? WHERE request_id=?",
                                       (idx, item_id))
                        self._append_event(
                            db, promoted_id, "queue_reordered", now, "laya",
                            {
                                "promoted_request_id": promoted_id,
                                **_queue_view(new_order, "queue_order"),
                                "fallback_used": False,
                            },
                        )
                        reply = _reply("known", {
                            "state": "executed",
                            "action": "reorder_birth_queue",
                            **_queue_view(new_order),
                            "reordered": new_order != current_order,
                            "fallback_used": False,
                        })
                        self._record_operation(db, operation_id, op_fingerprint, promoted_id, True, reply)
                        return reply
                fallback_used = judgment["status"] != "selected"
                reply = _reply("known", {
                    "state": "executed",
                    "action": "reorder_birth_queue",
                    **_queue_view(current_order),
                    "reordered": False,
                    "fallback_used": fallback_used,
                })
                self._record_operation(db, operation_id, op_fingerprint, None, True, reply)
                return reply

    def retained_records(self, request_ids=None):
        """Measure a queue or selected records from one read transaction."""
        with status_lock(self._lock):
            if not self.path.exists():
                return {}
            self._ensure()
            with self._database() as db:
                now, mailboxes, sizes = self._clock(), {}, {}
                rows = (self._queued_rows(db) if request_ids is None else
                        (db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                    (self._identifier(key, "request"),)).fetchone() for key in request_ids))
                for row in rows:
                    if row is None:
                        continue
                    request_id = row["request_id"]
                    value = {"request": self._state_view(row, now=now, mailboxes=mailboxes),
                             "events": self._events_view(db, request_id)}
                    sizes[request_id] = (len(canonical(value)), row["state"])
                return sizes

    def status(self, request_id=None, *, actor=None):
        """Read non-private birth-request state and stage events."""
        normalized = None
        if actor is not None:
            normalized = self._actor(actor)
            if normalized["kind"] != "human":
                return _reply("rejected", reason="birth_request_access_denied")
        if request_id is not None:
            request_id = self._identifier(request_id, "request")
        filter_non_admin = normalized is not None and not self._is_admin_actor(normalized)
        # Both the aggregate and single-request views use one read snapshot.
        # They only need the writer mutex during schema installation.
        with nullcontext() if self._ready else status_lock(self._lock):
            if not self.path.exists():
                if request_id is not None:
                    return _reply("unknown", reason="birth_request_not_found")
                return _reply("known", {
                    "mailbox_configured": self._mailbox_configured_for(normalized),
                    "queue": [],
                    "requests": [],
                })
            self._ensure()
            with self._database() as db:
                now = self._clock()
                if request_id is not None:
                    row = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                     (request_id,)).fetchone()
                    if row is None or (filter_non_admin and not self._same_requester(normalized, row["requester"])):
                        return _reply("unknown", reason="birth_request_not_found")
                    return _reply("known", {
                        "request": self._state_view(row, now=now),
                        "events": self._events_view(db, request_id),
                        "admission": self._admission_view(db, row),
                    })
                queued_rows = self._queued_rows(db)
                all_rows = db.execute(
                    "SELECT * FROM birth_requests ORDER BY submitted_at_ns ASC, request_id ASC"
                ).fetchall()
                if filter_non_admin:
                    queued_rows = [item for item in queued_rows if self._same_requester(normalized, item["requester"])]
                    all_rows = [item for item in all_rows if self._same_requester(normalized, item["requester"])]
                queued = [item["request_id"] for item in queued_rows]
                mailboxes = {}
                return _reply("known", {
                    "mailbox_configured": self._mailbox_configured_for(normalized),
                    "queue": queued,
                    "requests": [self._state_view(item, now=now, mailboxes=mailboxes) for item in all_rows],
                })

    def read_reviewer_note(self, request_id, *, actor):
        """Read the human-only restricted reviewer note for one birth request."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        if normalized_actor["kind"] != "human":
            return _reply("rejected", reason="reviewer_note_human_only")
        with status_lock(self._lock):
            if not self.path.exists():
                return _reply("unknown", reason="birth_request_not_found")
            self._ensure()
            with self._database() as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                 (request_id,)).fetchone()
                if row is None:
                    return _reply("unknown", reason="birth_request_not_found")
                if not self._same_requester(normalized_actor, row["requester"]):
                    return _reply("rejected", reason="reviewer_note_owner_required")
                body = None
                if row["reviewer_note_present"] and not row["reviewer_note_discarded"]:
                    body = _read_note_file(
                        self.reviewer_notes_dir, request_id, row["reviewer_note_sha256"]
                    )
                    if body is None:
                        return _reply("unknown", reason="reviewer_note_unavailable")
                return _reply("known", {
                    "request_id": request_id,
                    "state": row["state"],
                    "reviewer_note_present": bool(row["reviewer_note_present"]),
                    "reviewer_note_discarded": bool(row["reviewer_note_discarded"]),
                    "reviewer_note_deleted_at_ns": row["reviewer_note_deleted_at_ns"],
                    "reviewer_note": body,
                })

    def delete_reviewer_note(self, request_id, operation_id, *, actor):
        """Explicitly delete a retained human-only reviewer note after commit."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        operation_id = self._identifier(operation_id, "operation")
        op_fingerprint = digest({
            "action": "delete_reviewer_note", "request_id": request_id, "actor": normalized_actor,
        })
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                prior = self._check_operation(db, operation_id, op_fingerprint)
                if prior is not None:
                    return prior
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="reviewer_note_human_only")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("unknown", reason="birth_request_not_found")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="reviewer_note_owner_required")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["state"] in {"submitted", "queued"}:
                    reply = _reply("rejected", reason="birth_edit_not_permitted")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["reviewer_note_discarded"]:
                    _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
                    reply = _reply("known", {
                        "state": "executed",
                        "request_id": request_id,
                        "deleted": False,
                        "reviewer_note_discarded": True,
                        "reviewer_note_deleted_at_ns": row["reviewer_note_deleted_at_ns"],
                    })
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply

                now = self._clock()
                _wipe_file(self.reviewer_notes_dir / (request_id + ".json"))
                db.execute(
                    """UPDATE birth_requests SET reviewer_note_discarded=1, reviewer_note_deleted_at_ns=?
                       WHERE request_id=?""",
                    (now, request_id),
                )
                self._append_event(
                    db, request_id, "reviewer_note_deleted", now, "named_human",
                    {
                        "reviewer_note_discarded": True,
                        "deleted_at_ns": now,
                    },
                )
                reply = _reply("known", {
                    "state": "executed",
                    "request_id": request_id,
                    "deleted": True,
                    "reviewer_note_discarded": True,
                    "reviewer_note_deleted_at_ns": now,
                })
                self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                return reply

    def delete_record(self, request_id, operation_id, *, actor):
        """Explicitly delete a completed non-private birth record and stage log."""
        normalized_actor = self._actor(actor)
        request_id = self._identifier(request_id, "request")
        operation_id = self._identifier(operation_id, "operation")
        op_fingerprint = digest({
            "action": "delete_birth_record", "request_id": request_id, "actor": normalized_actor,
        })
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                prior = self._check_operation(db, operation_id, op_fingerprint)
                if prior is not None:
                    return prior
                if normalized_actor["kind"] != "human":
                    reply = _reply("rejected", reason="human_creation_required")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    reply = _reply("unknown", reason="birth_request_not_found")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if not self._same_requester(normalized_actor, row["requester"]):
                    reply = _reply("rejected", reason="birth_request_owner_required")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["state"] not in TERMINAL_BIRTH_STATES:
                    reply = _reply("rejected", reason="birth_request_in_progress")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                if row["reviewer_note_present"] and not row["reviewer_note_discarded"]:
                    reply = _reply("rejected", reason="delete_reviewer_note_first")
                    self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                    return reply
                _wipe_file(self.initial_notes_dir / (request_id + ".json"))
                db.execute("DELETE FROM birth_events WHERE request_id=?", (request_id,))
                db.execute("DELETE FROM reminder_retries WHERE kind='birth' AND original_id=?", (request_id,))
                db.execute("DELETE FROM birth_requests WHERE request_id=?", (request_id,))
                reply = _reply("known", {
                    "state": "executed",
                    "request_id": request_id,
                    "deleted": True,
                })
                self._record_operation(db, operation_id, op_fingerprint, request_id, True, reply)
                return reply

    def withdraw_all_for_requester(self, requester_human_id, *, reason="creator_departed"):
        """Withdraw uncommitted requests and wipe all private notes for a departing human."""
        if requester_human_id in (self._principal, self._admin_id):
            raise ValueError("Cannot purge permanent administrator birth requests")
        with status_lock(self._lock):
            if not self.path.exists():
                return {"withdrawn_request_ids": [], "wiped_reviewer_note_ids": []}
            self._ensure()
            # Member-initiated births store the root human as requester so the
            # existing departure sweep still finds uncommitted descendant requests.
            withdrawn_ids = []
            wiped_notes = []
            now = self._clock()
            with self._database(write=True) as db:
                rows = db.execute(
                    "SELECT * FROM birth_requests WHERE requester=?", (requester_human_id,)
                ).fetchall()
                # Check the complete set before destroying any draft. A lost
                # registration reply can leave a real identity behind.
                for row in rows:
                    if row["state"] not in TERMINAL_BIRTH_STATES:
                        refusal = self._discard_refusal(db, row["request_id"])
                        if refusal:
                            raise PermissionError(refusal)
                for row in rows:
                    req_id = row["request_id"]
                    _wipe_file(self.initial_notes_dir / (req_id + ".json"))
                    _wipe_file(self.reviewer_notes_dir / (req_id + ".json"))
                    if row["state"] not in TERMINAL_BIRTH_STATES:
                        db.execute(
                            """UPDATE birth_requests SET
                                state='withdrawn', queue_order=NULL,
                                initial_note_discarded=1, reviewer_note_discarded=1,
                                reviewer_note_deleted_at_ns=COALESCE(reviewer_note_deleted_at_ns, ?),
                                terminal_at_ns=?, terminal_reason=?
                               WHERE request_id=?""",
                            (now, now, reason, req_id),
                        )
                        self._append_event(
                            db, req_id, "withdrawn", now, "core",
                            {
                                "category": "withdrawn",
                                "reason": reason,
                                "effective_at_ns": now,
                                "left_queue_uncommitted": True,
                                "initial_note_discarded": True,
                                "reviewer_note_discarded": True,
                            },
                        )
                        withdrawn_ids.append(req_id)
                    elif row["reviewer_note_present"] and not row["reviewer_note_discarded"]:
                        db.execute(
                            """UPDATE birth_requests SET
                                reviewer_note_discarded=1, reviewer_note_deleted_at_ns=?
                               WHERE request_id=?""",
                            (now, req_id),
                        )
                        wiped_notes.append(req_id)
            return {"withdrawn_request_ids": withdrawn_ids, "wiped_reviewer_note_ids": wiped_notes}

    def _row_origin(self, row):
        if row is None:
            return "human"
        return row["origin"] if "origin" in row.keys() and row["origin"] else "human"

    def member_request_row(self, request_id):
        request_id = self._identifier(request_id, "request")
        with status_lock(self._lock):
            if not self.path.exists():
                return None
            self._ensure()
            with self._database() as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                return None if row is None else dict(row)

    def member_pending_count(self, member_id, *, exclude_request_id=None):
        with status_lock(self._lock):
            if not self.path.exists():
                return 0
            self._ensure()
            with self._database() as db:
                if exclude_request_id is None:
                    return db.execute(
                        """SELECT COUNT(*) FROM birth_requests
                           WHERE requested_by_member_id=? AND state IN ('submitted', 'queued')""",
                        (member_id,),
                    ).fetchone()[0]
                return db.execute(
                    """SELECT COUNT(*) FROM birth_requests
                       WHERE requested_by_member_id=? AND state IN ('submitted', 'queued')
                       AND request_id!=?""",
                    (member_id, exclude_request_id),
                ).fetchone()[0]

    def member_operation_fingerprint(self, operation_id):
        if type(operation_id) is not str or _ID.fullmatch(operation_id) is None:
            return None
        with status_lock(self._lock):
            if not self.path.exists():
                return None
            self._ensure()
            with self._database() as db:
                row = db.execute("SELECT fingerprint FROM birth_operations WHERE operation_id=?",
                                 (operation_id,)).fetchone()
                return None if row is None else row["fingerprint"]

    def member_cooldown_until(self, member_id, cooldown_ns):
        if type(cooldown_ns) is not int or cooldown_ns <= 0:
            return None
        with status_lock(self._lock):
            if not self.path.exists():
                return None
            self._ensure()
            with self._database() as db:
                row = db.execute(
                    """SELECT MAX(COALESCE(terminal_at_ns, committed_at_ns, submitted_at_ns))
                       FROM birth_requests WHERE requested_by_member_id=?
                       AND state IN ('committed', 'withdrawn', 'rejected')""",
                    (member_id,),
                ).fetchone()
                last = row[0] if row is not None else None
                return None if last is None else last + cooldown_ns

    def incomplete_member_births(self):
        with status_lock(self._lock):
            if not self.path.exists():
                return []
            self._ensure()
            with self._database() as db:
                rows = db.execute(
                    """SELECT * FROM birth_requests
                       WHERE origin='member' AND approved_at_ns IS NOT NULL
                       AND state IN ('submitted', 'queued')
                       ORDER BY submitted_at_ns ASC, request_id ASC"""
                ).fetchall()
                return [dict(row) for row in rows]

    def pending_initial_wakes(self):
        """Only new births record a pending offer. Never infer one for an older member."""
        with status_lock(self._lock):
            if not self.path.exists():
                return {}
            self._ensure()
            with self._database() as db:
                return dict(db.execute(
                    """SELECT member_id, pending_wake_operation_id FROM birth_requests
                       WHERE origin='member' AND state='committed' AND pending_wake_operation_id IS NOT NULL"""
                ))

    def accept_initial_wakes(self, offers):
        """Transfer custody to the scheduler before any of these offers can run."""
        if not offers:
            return
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                for member_id, operation_id in offers.items():
                    changed = db.execute(
                        """UPDATE birth_requests SET pending_wake_operation_id=NULL
                           WHERE member_id=? AND pending_wake_operation_id=? AND origin='member'""",
                        (member_id, operation_id),
                    ).rowcount
                    if changed != 1:
                        raise ValueError("Initial wake is no longer pending")

    def member_status_view(self, member_id, request_id=None):
        with status_lock(self._lock):
            if not self.path.exists():
                if request_id is not None:
                    return _reply("unknown", reason="birth_request_not_found")
                return _reply("known", {"requests": []})
            self._ensure()
            with self._database() as db:
                if request_id is not None:
                    request_id = self._identifier(request_id, "request")
                    row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                    if (row is None or self._row_origin(row) != "member"
                            or row["requested_by_member_id"] != member_id):
                        return _reply("unknown", reason="birth_request_not_found")
                    return _reply("known", {"request": self._member_public_view(row)})
                rows = db.execute(
                    """SELECT * FROM birth_requests WHERE origin='member' AND requested_by_member_id=?
                       ORDER BY submitted_at_ns ASC, request_id ASC""",
                    (member_id,),
                ).fetchall()
                return _reply("known", {"requests": [self._member_public_view(row) for row in rows]})

    def lookup_member_submit(self, member_id, operation_id):
        operation_id = self._identifier(operation_id, "operation")
        with status_lock(self._lock):
            if not self.path.exists():
                return _reply("unknown", reason="operation_not_found")
            self._ensure()
            with self._database() as db:
                row = db.execute("SELECT * FROM birth_operations WHERE operation_id=?", (operation_id,)).fetchone()
                if row is None:
                    return _reply("unknown", reason="operation_not_found")
                request = None
                if row["request_id"]:
                    request = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                         (row["request_id"],)).fetchone()
                if (request is None or self._row_origin(request) != "member"
                        or request["requested_by_member_id"] != member_id):
                    return _reply("unknown", reason="operation_not_found")
                return json.loads(row["response"])

    def record_member_submission(self, request, *, member_id, creator_human_id, hardware, snapshot,
                                 operation_id, fingerprint):
        request_id = self._identifier(request["request_id"], "request")
        operation_id = self._identifier(operation_id, "operation")
        with status_lock(self._lock):
            self._ensure()
            written_notes = []
            try:
                with self._database(write=True) as db:
                    prior = self._check_operation(db, operation_id, fingerprint)
                    if prior is not None:
                        return prior, None
                    existing = db.execute("SELECT * FROM birth_requests WHERE request_id=?",
                                          (request_id,)).fetchone()
                    if existing is not None:
                        if (existing["submit_operation_id"] == operation_id
                                and existing["fingerprint"] == fingerprint and self._row_origin(existing) == "member"):
                            if existing["approved_at_ns"] is None:
                                # A pre-upgrade intent cannot prove a review was never sent.
                                return _reply("unknown", reason="decision_unresolved"), None
                            return None, dict(existing)
                        return _reply("rejected", reason="request_conflict"), None
                    if headroom(self.path)["admission_closed"]:
                        return _reply("rejected", reason="lifecycle_storage_pressure"), None
                    now = self._clock()
                    raw_display = request.get("display_name")
                    safe_display = raw_display if _display_name_valid(raw_display) else None
                    raw_initial = request.get("initial_note")
                    initial_present = _note_valid(raw_initial)
                    initial_sha = _sha256_text(raw_initial) if initial_present else None
                    if initial_present:
                        written_notes.append(
                            _write_note_file(self.initial_notes_dir, request_id, raw_initial, initial_sha)
                        )
                    db.execute(
                        """INSERT INTO birth_requests (
                            request_id, fingerprint, requester, approver, state, display_name,
                            initial_note_present, initial_note_sha256,
                            reviewer_note_present, reviewer_note_sha256,
                            initial_note_discarded, reviewer_note_discarded, reviewer_note_deleted_at_ns,
                            queue_order, submitted_at_ns, queued_at_ns, ready_since_ns,
                            reminder_sent_at_ns, reminder_template_id, clock_stopped_at_ns, clock_stop_channel,
                            approved_at_ns, committed_at_ns, member_id, creator_rights_ended,
                            terminal_at_ns, terminal_reason, origin, requested_by_member_id, creator_human_id,
                            vcpus, memory_mb, disk_mb, model, reasoning_effort, credential_ref,
                            source_connection_id, account_id, account_ref, pipeline_step, submit_operation_id
                        ) VALUES (?,?,?,NULL,'submitted',?,?,?,?,?,?,?,NULL,NULL,?,NULL,NULL,NULL,NULL,NULL,NULL,
                                  NULL,NULL,NULL,0,NULL,NULL,'member',?,?,?,?,?,?,?,?,?,?,?,NULL,?)""",
                        (request_id, fingerprint, creator_human_id, safe_display,
                         int(initial_present), initial_sha, 0, None, int(not initial_present), 1,
                         now, member_id, creator_human_id, hardware["vcpus"], hardware["memory_mb"],
                         hardware["disk_mb"], snapshot["model"], snapshot["reasoning_effort"],
                         snapshot["credential_ref"], snapshot["source_connection_id"],
                         snapshot.get("account_id"), snapshot.get("account_ref"), operation_id),
                    )
                    self._append_event(
                        db, request_id, "submitted", now, "member",
                        {
                            "requester": creator_human_id,
                            "requested_by_member_id": member_id,
                            "submitted_at_ns": now,
                            "display_name": safe_display,
                            "initial_note_present": initial_present,
                            "initial_note_sha256": initial_sha,
                            "hardware": dict(hardware),
                            "model": snapshot["model"],
                            "reasoning_effort": snapshot["reasoning_effort"],
                            "resource_terms": dict(BASELINE_RESOURCE_TERMS),
                        },
                    )
                    self._record_operation(db, operation_id, fingerprint, request_id, False,
                                           _reply("unknown", reason="decision_unresolved"))
                    row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                    return None, dict(row)
            except BaseException:
                for path in written_notes:
                    try:
                        _wipe_file(path)
                    except OSError:
                        pass
                raise

    def reject_member_request(self, request_id, reason, *, operation_id=None, fingerprint=None, actor_role="core"):
        now = self._clock()
        with status_lock(self._lock):
            self._ensure()
            _wipe_file(self.initial_notes_dir / (request_id + ".json"))
            with self._database(write=True) as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    return _reply("unknown", reason="birth_request_not_found")
                if row["state"] in TERMINAL_BIRTH_STATES:
                    reply = _reply("rejected", {"request": self._member_public_view(row)}, row["terminal_reason"])
                else:
                    db.execute(
                        """UPDATE birth_requests SET state='rejected', queue_order=NULL,
                           initial_note_discarded=1, reviewer_note_discarded=1,
                           terminal_at_ns=?, terminal_reason=? WHERE request_id=?""",
                        (now, reason, request_id),
                    )
                    self._append_event(
                        db, request_id, "rejected", now, actor_role,
                        {
                            "category": "rejected",
                            "reason": "rejected",
                            "rejection_reason": reason,
                            "effective_at_ns": now,
                            "fallback_used": False,
                            "left_queue_uncommitted": True,
                            "initial_note_discarded": True,
                            "reviewer_note_discarded": True,
                        },
                    )
                    updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                    reply = _reply("rejected", {"request": self._member_public_view(updated)}, reason)
                if operation_id is not None and fingerprint is not None:
                    self._record_operation(db, operation_id, fingerprint, request_id, True, reply)
                return reply

    def approve_member_request(self, request_id, *, actor_role="laya"):
        now = self._clock()
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None or self._row_origin(row) != "member" or row["state"] != "submitted":
                    return None
                if row["approved_at_ns"] is None:
                    next_order = db.execute(
                        "SELECT COALESCE(MAX(queue_order), 0) + 1 FROM birth_requests WHERE state='queued'"
                    ).fetchone()[0]
                    db.execute(
                        """UPDATE birth_requests SET state='queued', approved_at_ns=?, approver=?,
                           queue_order=?, queued_at_ns=?, ready_since_ns=? WHERE request_id=?""",
                        (now, "laya", next_order, now, now, request_id),
                    )
                    self._append_event(
                        db, request_id, "approved", now, actor_role,
                        {
                            "requested_by_member_id": row["requested_by_member_id"],
                            "approved_at_ns": now,
                            "fallback_used": False,
                        },
                    )
                    self._record_operation(db, row["submit_operation_id"], row["fingerprint"], request_id, False,
                                           _reply("unknown", reason="member_birth_interrupted"))
                updated = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                return dict(updated)

    def mark_member_pipeline(self, request_id, step, *, member_id, initial_wake_operation_id=None):
        """Advance the original birth once, even when recovery rechecks earlier steps."""
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                row = db.execute("SELECT pipeline_step, member_id FROM birth_requests WHERE request_id=?",
                                 (request_id,)).fetchone()
                if row is None or row["member_id"] not in (None, member_id):
                    raise ValueError("Birth identity changed")
                previous = row["pipeline_step"]
                if previous is not None and _MEMBER_PIPELINE.index(previous) >= _MEMBER_PIPELINE.index(step):
                    return False
                db.execute(
                    """UPDATE birth_requests SET pipeline_step=?, member_id=?, pending_wake_operation_id=?
                       WHERE request_id=?""",
                    (step, member_id, initial_wake_operation_id, request_id),
                )
                payload = {"pipeline_step": step, "member_id": member_id, "fallback_used": False}
                if initial_wake_operation_id is not None:
                    payload["initial_wake_operation_id"] = initial_wake_operation_id
                self._append_event(db, request_id, "pipeline", self._clock(), "core", payload)
                return True

    def finish_member_commit(self, request_id, member_id, *, operation_id=None, fingerprint=None):
        now = self._clock()
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                row = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                if row is None:
                    return _reply("unknown", reason="birth_request_not_found")
                if row["state"] != "committed":
                    db.execute(
                        """UPDATE birth_requests SET
                            state='committed', committed_at_ns=?, member_id=?, creator_rights_ended=1,
                            pipeline_step='started', terminal_at_ns=?, terminal_reason='committed',
                            initial_note_discarded=1, queue_order=NULL
                           WHERE request_id=?""",
                        (now, member_id, now, request_id),
                    )
                    self._append_event(
                        db, request_id, "committed", now, "core",
                        {
                            "commit_outcome": "committed",
                            "member_id": member_id,
                            "requested_by_member_id": row["requested_by_member_id"],
                            "creator_human_id": row["creator_human_id"],
                            "pipeline_step": "started",
                            "fallback_used": False,
                            "creator_rights_ended": True,
                        },
                    )
                committed = db.execute("SELECT * FROM birth_requests WHERE request_id=?", (request_id,)).fetchone()
                reply = _reply("known", {
                    "state": "executed",
                    "action": "submit_member_birth",
                    "request_id": request_id,
                    "birth_state": "committed",
                    "member_id": member_id,
                    "fallback_used": False,
                    "request": self._member_public_view(committed),
                })
                if operation_id is not None and fingerprint is not None:
                    self._record_operation(db, operation_id, fingerprint, request_id, True, reply)
        _wipe_file(self.initial_notes_dir / (request_id + ".json"))
        return reply

    def settle_member_operation(self, operation_id, fingerprint, request_id, reply, *, settled=True):
        with status_lock(self._lock):
            self._ensure()
            with self._database(write=True) as db:
                self._record_operation(db, operation_id, fingerprint, request_id, settled, reply)
        return reply

    def _member_public_view(self, row):
        view = self._state_view(row)
        view.pop("reviewer_note_present", None)
        view.pop("reviewer_note_sha256", None)
        view.pop("reviewer_note_discarded", None)
        view.pop("reviewer_note_deleted_at_ns", None)
        return {
            "request_id": view["request_id"],
            "state": view["state"],
            "display_name": view["display_name"],
            "initial_note_present": view["initial_note_present"],
            "member_id": view["member_id"],
            "origin": "member",
            "hardware": view.get("hardware"),
            "model": view.get("model"),
            "reasoning_effort": view.get("reasoning_effort"),
            "pipeline_step": view.get("pipeline_step"),
            "submitted_at_ns": view["submitted_at_ns"],
            "approved_at_ns": view["approved_at_ns"],
            "committed_at_ns": view["committed_at_ns"],
            "terminal_reason": view["terminal_reason"],
        }
