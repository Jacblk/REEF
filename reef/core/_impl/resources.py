"""Finite local accounting and durable whole-turn account ownership.

Core supplies authorized observations. The ledger does not probe a provider,
estimate a subscription balance, or reserve operating-system memory. A decision
backend may select a feasible grant; this ledger commits that selection only
after its own current-state checks. SQLite transactions are the final admission
ordering point.
"""

from contextlib import contextmanager, ExitStack, nullcontext
import json
import os
import re
import secrets
import sqlite3
import stat
import threading
import time

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout

from . import domain_receipts, ledger_archive, resource_history
from .control_storage import headroom
from .decision import consult
from .routes import SUBSCRIPTION_PROVIDERS


_CONTROL_HEADROOM = 4 * 1024 * 1024
_EVENTS = 2048
_ID = re.compile(r"[0-9a-f]{32}\Z")
_ACCOUNT = re.compile("(?:openai|" + "|".join(map(re.escape, SUBSCRIPTION_PROVIDERS.values())) + r"):[0-9a-f]{64}\Z")
_STATES = {"active", "held", "unknown", "ended"}


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _identifier(value):
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("An original operation or member identifier is required")
    return value


def _account(value):
    if type(value) is not str or not _ACCOUNT.fullmatch(value):
        raise ValueError("A verified canonical account reference is required")
    return value


def _integer(value, minimum=0, maximum=2**63 - 1):
    return type(value) is int and minimum <= value <= maximum


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_nlink != 1 and not directory
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid resource ledger storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Resource ledger storage must be owner-private")


class _AdmissionGate:
    """Serialize commits in arrival order. Only contending registrations give way."""

    def __init__(self):
        self._condition = threading.Condition()
        self._active = False
        self._waiting = []

    @contextmanager
    def hold(self):
        with self._condition:
            ticket = object()
            self._waiting.append(ticket)
            while self._active or self._waiting[0] is not ticket:
                self._condition.wait()
            self._waiting.remove(ticket)
            self._active = True
        try:
            yield
        finally:
            with self._condition:
                self._active = False
                self._condition.notify_all()


class CoreResources:
    """Private Core accounting; caller authorization remains Core's responsibility."""

    def __init__(self, root, *, decision_model=None, clock=time.time_ns, capacity=None, retained_members=None,
                 birth_status=None):
        self.root = safe_directory(root) / "resources"
        self.root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(self.root)
        _private(self.root, directory=True)
        self.path = self.root / "ledger.sqlite3"
        self._clock, self._decision_model = clock, decision_model
        self._birth_status = birth_status
        self._capacity = capacity
        self._retained_members = retained_members
        self._admission_gate = _AdmissionGate()
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._database(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('revision','0')")
            db.execute("""CREATE TABLE IF NOT EXISTS observations
                (account_ref TEXT NOT NULL,route_id TEXT NOT NULL,data TEXT NOT NULL,
                 PRIMARY KEY(account_ref,route_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS grants (operation_id TEXT PRIMARY KEY,
                member_id TEXT NOT NULL,account_ref TEXT NOT NULL,state TEXT NOT NULL,
                worker INTEGER NOT NULL,data TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (operation_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,response TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS dispatches (operation_id TEXT NOT NULL,
                dispatch_id TEXT NOT NULL,kind TEXT NOT NULL,state TEXT NOT NULL,
                PRIMARY KEY(operation_id,dispatch_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY,
                member_id TEXT,account_ref TEXT,data TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS rotation
                (member_id TEXT PRIMARY KEY,last_granted INTEGER NOT NULL,bypasses INTEGER NOT NULL DEFAULT 0)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(rotation)")}
            for column in ("waiting_since", "last_review", "deferrals", "policy_version", "retry_ns", "recheck"):
                if column not in columns:
                    db.execute(f"ALTER TABLE rotation ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_commits
                (request_id TEXT PRIMARY KEY,data TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS birth_intents (
                request_id TEXT PRIMARY KEY,state TEXT NOT NULL,updated_at_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS retained_obligations (
                kind TEXT NOT NULL,reference TEXT NOT NULL,occupied_bytes INTEGER NOT NULL,
                state TEXT NOT NULL,updated_at_ns INTEGER NOT NULL,
                PRIMARY KEY(kind,reference))""")
            db.execute("""CREATE TABLE IF NOT EXISTS joint_plans (
                operation_id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,response TEXT NOT NULL)""")
            resource_history.install(db)
            ledger_archive.install(db)
            ledger_archive.latch(db, self._storage_headroom(db))
            # Legacy departures could charge the same objects under two kinds.
            # Keep the larger balance until the operator observes the release.
            db.execute("""UPDATE retained_obligations AS sealed SET occupied_bytes=removed.occupied_bytes,
                           state=CASE WHEN sealed.state='released' THEN 'releasing' ELSE sealed.state END
                           FROM retained_obligations AS removed
                           WHERE sealed.kind='sealed_member' AND removed.kind='removed_member'
                           AND sealed.reference=removed.reference AND removed.occupied_bytes>sealed.occupied_bytes""")
            db.execute("""DELETE FROM retained_obligations WHERE kind='removed_member'
                AND reference IN (SELECT reference FROM retained_obligations WHERE kind='sealed_member')""")

    def join_lifecycle(self, db):
        """Enlist the ledger in the lifecycle writer before BEGIN IMMEDIATE.

        SQLite coordinates rollback journals with a super-journal for an
        on-disk main database. WAL cannot provide this cross-file guarantee.
        """
        _private(self.root, directory=True)
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db.execute("ATTACH DATABASE ? AS ledger", (self.path.as_uri() + "?mode=rw",))
        for schema in ("main", "ledger"):
            mode = db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0]
            if mode not in {"delete", "persist", "truncate"}:
                raise ValueError("Lifecycle and resource commits require rollback journals")
        db.execute("PRAGMA ledger.synchronous=FULL")
        db.execute("PRAGMA ledger.secure_delete=ON")
        # The existing ledger statements use unqualified table names.
        if db.execute("""SELECT 1 FROM main.sqlite_master m JOIN ledger.sqlite_master r
                         ON m.name=r.name WHERE m.type='table' AND m.name NOT LIKE 'sqlite_%'""").fetchone():
            raise ValueError("Lifecycle and ledger table names overlap")

    @contextmanager
    def _database(self, *, write=False, timeout=10):
        _private(self.root, directory=True)
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path, timeout=sqlite_busy_timeout(timeout))
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _setting(db, key, default=None):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    @staticmethod
    def _set(db, key, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, canonical(value)))

    def _advance_prefix(self, db):
        """Fence unseen IDs before removing the last evidence of an admission."""
        prefix = self._setting(db, "operation_prefix")
        if prefix is None:
            # Choose a range that contains no legacy IDs, including the ones
            # about to be deleted. Only the current epoch and range end survive.
            prefix, limit = resource_history.unused_range(db)
            self._set(db, "prefix_limit", limit)
        else:
            prefix = format(int(prefix, 16) + 1, "012x")
            if prefix > self._setting(db, "prefix_limit") or len(prefix) != 12:
                raise OverflowError("No unused activity namespace available")
        self._set(db, "operation_prefix", prefix)

    def fresh_id(self, seed=None):
        """Issue a new activity ID. Never call this to retry a saved ID."""
        value = secrets.token_hex(16) if seed is None else _identifier(seed)
        with self._database() as db:
            prefix = self._setting(db, "operation_prefix", "")
            return prefix + value[len(prefix):]

    def _retired(self, db, operation_id):
        return not operation_id.startswith(self._setting(db, "operation_prefix", ""))

    @staticmethod
    def _control_reserve(db):
        # Keep the former gap between admission and exhaustion for SQLite
        # journals and indexes, plus one page per outstanding grant and effect.
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        owners = db.execute("SELECT COUNT(*) FROM grants WHERE state!='ended'").fetchone()[0]
        pending = db.execute("SELECT COUNT(*) FROM dispatches WHERE state!='settled'").fetchone()[0]
        return _CONTROL_HEADROOM + (owners + pending) * page_size

    def conversation_reserve(self):
        """Share the ledger's outstanding obligations without measuring disk twice."""
        with self._database() as db:
            return self._control_reserve(db), self._setting(db, "host_admission_frozen", False)

    def _storage_headroom(self, db, *, detailed=False):
        space = headroom(self.root, reserve=self._control_reserve(db))
        return ledger_archive.storage(db, space, detailed=detailed,
                                      legacy_closed=self._setting(db, "admission_closed", False))

    def _admission_block(self, db):
        """Worker and ledger writes consume no registration slots or retained bytes."""
        if self._setting(db, "host_admission_frozen", False):
            return "host_exhaustion_admission_frozen"
        if self._storage_headroom(db)["admission_closed"]:
            return "resource_ledger_capacity"
        return None

    def _reject_capacity(self, db, operation_id, request, reason="resource_ledger_capacity"):
        # Use existing SQLite pages for a compact denial. If this would grow
        # the file, retire the namespace instead. A flood of new IDs must not
        # consume the space set aside for stopping existing activities.
        response = _reply("rejected", reason=reason)
        storage = self._storage_headroom(db)
        ledger_archive.latch(db, storage)
        if not storage["archive_valid"]:
            return _reply("rejected", reason="resource_archive_invalid")
        if not storage["admission_closed"]:
            return self._record(db, operation_id, request, response)
        if storage["recovery_required"] and not headroom(
                self.root, reserve=storage["reserve_bytes"])["admission_closed"]:
            self._record(db, operation_id, request, response)
            row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
            ledger_archive.move(db, [row])
            return response
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        db.execute("SAVEPOINT refusal")
        self._record(db, operation_id, request, response)
        if db.execute("PRAGMA page_count").fetchone()[0] > pages:
            db.execute("ROLLBACK TO refusal")
            self._advance_prefix(db)
            # Never promise a replayable denial without its original fingerprint.
            response = _reply("unknown", reason="resource_refusal_unrecorded")
        db.execute("RELEASE refusal")
        return response

    def _admission_refusal(self, db, operation_id, request, *, continuing=False):
        blocked = self._admission_block(db)
        if blocked and not continuing:
            return self._reject_capacity(db, operation_id, request, blocked)
        return _reply("rejected", reason=blocked) if blocked is not None else None

    def _check_grant_request(self, db, operation_id, request, *, continuing, binding_issue=None):
        prior = self._prior(db, operation_id, request, continuing=continuing)
        if prior is not None:
            return prior
        refused = self._admission_refusal(db, operation_id, request, continuing=continuing)
        if refused is not None:
            return refused
        member = request["member_id"]
        if binding_issue:
            # The connection check is an observation, never part of the request
            # fingerprint. A later positive check cannot revive this original ID.
            reason = binding_issue
        elif request["action"] == "admit_api_key":
            reason = self._local_capacity_reason(db, member, worker_reason=self._worker_reason(db))
        else:
            reason = self._admission_reason(db, member, request["account_ref"], request["route_id"],
                                            worker_reason=self._worker_reason(db))
        if reason is None:
            return None
        # An unsuccessful reacquisition must not replace the original ID
        # already in durable custody outside this ledger.
        denied = _reply("rejected", reason=reason)
        return denied if continuing else self._record(db, operation_id, request, denied)

    def _event(self, db, kind, *, member_id=None, account_ref=None, operation_id=None, route_id=None):
        revision = self._setting(db, "revision", 0) + 1
        self._set(db, "revision", revision)
        data = {"revision": revision, "kind": kind, "at_ns": self._clock(),
                "member_id": member_id, "account_ref": account_ref, "operation_id": operation_id,
                "route_id": route_id}
        db.execute("INSERT INTO events VALUES (?,?,?,?)",
                   (revision, member_id, account_ref, canonical(data)))
        expired = db.execute("SELECT data FROM events WHERE sequence=?", (revision - _EVENTS,)).fetchone()
        if expired is not None:
            old = json.loads(expired[0])
            if old["kind"] == "activity_ended" and not self._storage_headroom(db)["admission_closed"]:
                resource_history.compact_one(db, old["operation_id"], resource_history.pending_dispatches(db))
        db.execute("DELETE FROM events WHERE sequence<=?", (revision - _EVENTS,))
        return revision

    def _prior(self, db, operation_id, request, *, continuing=False):
        row = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            if db.execute("SELECT 1 FROM joint_plans WHERE operation_id=?", (operation_id,)).fetchone():
                return _reply("rejected", reason="operation_conflict")
            if not continuing and self._retired(db, operation_id):
                return _reply("rejected", reason="operation_retired")
            return None
        if row["fingerprint"] != digest(request):
            return _reply("rejected", reason="operation_conflict")
        response = json.loads(row["response"])
        response.pop("recovery", None)
        response.pop("service_origin", None)
        if request["action"] in {"admit", "admit_api_key", "resume"} and response["status"] == "known":
            # The original admission records the initial grant. It ceases to
            # be a permit at settlement, even before rotation updates the proof.
            original = row["activity_id"] or operation_id
            if ((response.get("result") or {}).get("state") == "ended"
                    or db.execute("SELECT 1 FROM grants WHERE operation_id=? AND state='ended'",
                                  (original,)).fetchone()):
                return _reply("rejected", reason="original_activity_ended")
        return response

    @staticmethod
    def _record(db, operation_id, request, response):
        fingerprint = digest(request)
        stored = domain_receipts.resource_response(operation_id, request.get("action"), fingerprint, response)
        db.execute("INSERT INTO receipts VALUES (?,?,?,?)",
                   (operation_id, fingerprint, canonical(stored),
                    resource_history.target(response, operation_id)))
        return response

    @staticmethod
    def _grant(db, operation_id):
        row = db.execute("SELECT data FROM grants WHERE operation_id=?", (operation_id,)).fetchone()
        return None if row is None else json.loads(row[0])

    @staticmethod
    def _save_grant(db, grant):
        db.execute("INSERT OR REPLACE INTO grants VALUES (?,?,?,?,?,?)",
            (grant["operation_id"], grant["member_id"], grant["account_ref"],
             grant["state"], int(grant["worker"]), canonical(grant)))

    @contextmanager
    def launch_budget(self):
        """Serialize a VM start intent with final activity admission on this profile."""
        with self._admission_gate.hold(), self._database(write=True) as db:
            blocked = self._admission_block(db)
            if blocked:
                raise ValueError(blocked)
            workers = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
            yield (self._setting(db, "supply") or {}).get("peaks", {}), workers

    def measure(self, peaks, operation_id=None):
        from .worker_capacity import validate_peaks
        peaks = validate_peaks(peaks)
        request = {"action": "measure", "peaks": peaks}
        with self._database(write=operation_id is not None) as db:
            if operation_id is not None:
                prior = self._prior(db, operation_id, request)
                if prior is not None:
                    return prior
            occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
            # Preview a new deployment separately from calibrating the live
            # worker supply on the currently occupied host.
            report, measured = self._capacity(None, occupied, peaks=peaks, deployment=operation_id is None,
                                              blocked=self._admission_block(db))
            if operation_id is None:
                return {**_reply("known", report), "measurement": measured}
            refused = self._admission_refusal(db, operation_id, request)
            if refused is not None:
                return {**refused, "capacity": report, "measurement": measured}
            if not report["measurement_complete"]:
                response = _reply("rejected", reason="host_capacity_unknown")
            else:
                reserve = report["reserve_slots"]
                supply = {"worker_slots": report["usable_slots"] + reserve, "reserve_slots": reserve,
                          "source": measured["cpu_source"], "observed_at_ns": measured["observed_at_ns"],
                          "peaks": {name: value for name, value in peaks.items() if not name.endswith("_slots")}}
                response = self._save_supply(db, supply, operation_id)
            response.update(capacity=report, measurement=measured)
            return self._record(db, operation_id, request, response)

    def _save_supply(self, db, supply, operation_id):
        occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
        if supply["worker_slots"] - supply["reserve_slots"] < occupied:
            return _reply("rejected", reason="capacity_committed")
        self._set(db, "supply", supply)
        revision = self._event(db, "supply_changed", operation_id=operation_id)
        self._set(db, "supply_revision", revision)
        return _reply("known", {"supply": supply, "revision": revision})

    def configure(self, supply, operation_id):
        """Save measured/trusted worker capacity, not a provider request limit."""
        _identifier(operation_id)
        if (type(supply) is not dict or set(supply) - {"peaks"} != {
                "worker_slots", "reserve_slots", "source", "observed_at_ns"}
                or not _integer(supply["worker_slots"], 1, 128)
                or not _integer(supply["reserve_slots"], 0, supply["worker_slots"])
                or type(supply["source"]) is not str or not 1 <= len(supply["source"]) <= 80
                or not supply["source"].isprintable()
                or not _integer(supply["observed_at_ns"], 1, self._clock())):
            raise ValueError("A finite, dated authorized worker supply is required")
        if "peaks" in supply:
            from .worker_capacity import validate_peaks
            validated = validate_peaks(supply["peaks"])
            if {"reserve_slots", "worker_slots"} & validated.keys():
                raise ValueError("Worker permits must be set in the supply")
            supply = {**supply, "peaks": validated}
        request = {"action": "configure", "supply": supply}
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            refused = self._admission_refusal(db, operation_id, request)
            if refused is not None:
                return refused
            return self._record(db, operation_id, request, self._save_supply(db, supply, operation_id))

    def observe(self, account_ref, observation, operation_id, *, route_id=None, codex=None):
        """Ingest trusted route evidence; ordinary clients cannot certify eligibility."""
        _account(account_ref)
        _identifier(operation_id)
        if route_id is not None:
            _identifier(route_id)
        fields = {"source", "observed_at_ns", "valid_for_seconds", "authorization",
                  "availability", "included_only"}
        if (type(observation) is not dict or set(observation) - {"experiment"} != fields
                or type(observation["source"]) is not str or not 1 <= len(observation["source"]) <= 80
                or not observation["source"].isprintable()
                or not _integer(observation["observed_at_ns"], 1, self._clock())
                or type(observation["valid_for_seconds"]) not in (int, float)
                or not 1e-9 <= observation["valid_for_seconds"] <= (2**63 - 1) // 10**9
                or self._expires(observation) > 2**63 - 1
                or observation["authorization"] not in {"authorized", "required", "unknown"}
                or observation["availability"] not in {"available", "limited", "unknown", "restricted"}
                or observation["included_only"] not in {"verified", "unverified"}):
            raise ValueError("Invalid dated provider observation")
        request = {"action": "observe", "account_ref": account_ref, "route_id": route_id, "observation": observation}
        if codex is not None:
            request["codex"] = codex
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            if "experiment" in observation:
                raise ValueError("Invalid dated provider observation")
            refused = self._admission_refusal(db, operation_id, request)
            if refused is not None:
                return refused
            row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                             (account_ref, route_id or "")).fetchone()
            previous = None if row is None else json.loads(row[0])
            if previous is not None and self._stale(previous, observation):
                response = _reply("rejected", reason="observation_stale")
            else:
                revision = self._event(db, "provider_observation_changed", account_ref=account_ref,
                                       operation_id=operation_id, route_id=route_id)
                saved = dict(observation, revision=revision)
                if codex is not None:
                    saved["codex"] = codex
                if (previous and previous["observed_at_ns"] == saved["observed_at_ns"]
                        and previous["availability"] == "restricted"):
                    saved["availability"] = previous["availability"]
                db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?)",
                           (account_ref, route_id or "", canonical(saved)))
                # Keep the current model catalog once, outside the recurring receipt history.
                saved.pop("codex", None)
                response = _reply("known", {"account_ref": account_ref, "route_id": route_id, "observation": saved})
            return self._record(db, operation_id, request, response)

    @staticmethod
    def _expires(value):
        return value["observed_at_ns"] + int(value["valid_for_seconds"] * 1_000_000_000)

    @staticmethod
    def _stale(previous, incoming):
        watermark = max(previous["observed_at_ns"], previous.get("feedback", {}).get("observed_at_ns", 0))
        if watermark != incoming["observed_at_ns"]:
            return watermark > incoming["observed_at_ns"]
        # A concurrent sample cannot clear an explicit restriction or a later
        # provider refusal. A new operation ID alone carries no freshness.
        # A recorded balance limit is not a restriction.
        return ("feedback" in previous or previous["authorization"] == "required"
                or (previous["availability"] == "restricted"
                    and incoming["authorization"] != "required"))

    def _dated(self, value, *, include_catalog=False):
        expiry = self._expires(value)
        notice = min(300_000_000_000, (expiry - value["observed_at_ns"]) // 10)
        dated = dict(value, expires_at_ns=expiry, renewal_due=self._clock() >= expiry - notice)
        dated.pop("experiment", None)
        if not include_catalog:
            dated.pop("codex", None)
        return dated

    def observation(self, account_ref, route_id, *, include_catalog=False):
        with self._database() as db:
            row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                             (account_ref, route_id)).fetchone()
            if row is None:
                return None
            value = dict(json.loads(row[0]), account_ref=account_ref, route_id=route_id)
            return self._dated(value, include_catalog=include_catalog)

    def _provider_reason(self, db, account_ref, route_id=None, *, for_tool=False):
        row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                         (account_ref, route_id or "")).fetchone()
        return self.provider_reason(None if row is None else json.loads(row[0]), for_tool=for_tool)

    def provider_reason(self, value, *, for_tool=False):
        """Use the same dated evidence for admission and the operator's snapshot."""
        if value is None:
            return "provider_availability_unknown"
        # Local tools need no fresh route proof, but a confirmed authorization
        # denial cannot lift itself just because the observation grew old.
        if not for_tool and self._clock() >= self._expires(value):
            return "provider_observation_expired"
        if value["authorization"] != "authorized":
            return "auth_required" if value["authorization"] == "required" else "authorization_unknown"
        if value["availability"] == "restricted":
            return "provider_restricted"
        if value["availability"] not in {"available", "limited"}:
            return "provider_availability_unknown"
        return None

    def standalone_reason(self):
        """Check headroom for a foreground direct run without claiming a service worker."""
        with self._database() as db:
            if self._setting(db, "supply") is not None:
                return self._worker_reason(db)
            report, _ = self._capacity(None, 0, peaks={})
            return None if report["available_slots"] else report["limiting_reasons"][0]

    def _worker_reason(self, db):
        """Check live headroom at both selection and the final grant transaction."""
        supply = self._setting(db, "supply")
        if supply is None:
            return "resource_supply_unconfigured"
        occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
        if occupied >= supply["worker_slots"] - supply["reserve_slots"]:
            return "local_capacity_busy"
        if self._capacity is not None:
            report, _ = self._capacity(supply, occupied)
            if not report["available_slots"]:
                return report["limiting_reasons"][0]
        return None

    def _local_capacity_reason(self, db, member_id, *, worker_reason):
        """Host worker capacity only. No account, quota, or provider observation."""
        if db.execute("SELECT 1 FROM grants WHERE member_id=? AND state!='ended'", (member_id,)).fetchone():
            return "member_busy"
        return worker_reason

    def _admission_reason(self, db, member_id, account_ref, route_id=None, *, worker_reason):
        if type(account_ref) is not str or not _ACCOUNT.fullmatch(account_ref):
            return "account_identity_unverified"
        if db.execute("SELECT 1 FROM grants WHERE member_id=? AND state!='ended'", (member_id,)).fetchone():
            return "member_busy"
        if db.execute("SELECT 1 FROM grants WHERE account_ref=? AND state!='ended'", (account_ref,)).fetchone():
            return "account_busy"
        return self._provider_reason(db, account_ref, route_id) or worker_reason

    def _admit(self, db, member_id, account_ref, operation_id, binding_version, request_kind,
               demand_hash=None, route_id=None, *, continuing=False, binding_issue=None):
        request = {"action": "admit", "member_id": member_id, "account_ref": account_ref,
                   "binding_version": binding_version, "request_kind": request_kind, "demand_hash": demand_hash,
                   "route_id": route_id}
        response = self._check_grant_request(db, operation_id, request, continuing=continuing,
                                             binding_issue=binding_issue)
        if response is not None:
            return response
        now = self._clock()
        grant = {"operation_id": operation_id, "member_id": member_id, "account_ref": account_ref,
            "binding_version": binding_version, "turn_id": None, "state": "active", "worker": True,
            "execution_id": None, "demand_hash": demand_hash, "request_kind": request_kind, "route_id": route_id,
            "stop_state": "none", "reason": None, "created_at_ns": now, "updated_at_ns": now}
        self._save_grant(db, grant)
        revision = self._event(db, "activity_admitted", member_id=member_id,
                               account_ref=account_ref, operation_id=operation_id)
        db.execute("INSERT OR REPLACE INTO rotation(member_id,last_granted) VALUES (?,?)", (member_id, revision))
        return self._record(db, operation_id, request, _reply("known", grant))

    def request_birth_admission(self, request_id, *, retained_bytes=None):
        """Publish final human approval before model re-check or queue waiting."""
        _identifier(request_id)
        if retained_bytes is not None and not _integer(retained_bytes):
            raise ValueError("Invalid birth storage occupancy")
        with self._database(write=True) as db:
            if retained_bytes is not None:
                self._charge(db, "birth_record", request_id, retained_bytes)
            pending = db.execute("SELECT state FROM birth_intents WHERE request_id=?", (request_id,)).fetchone()
            if pending is None or pending[0] == "released":
                db.execute("INSERT OR REPLACE INTO birth_intents VALUES (?,?,?)", (request_id, "pending", self._clock()))
                self._event(db, "birth_admission_requested", operation_id=request_id)

    def _birth_priorities(self, db, *, reconcile=False, request_id=None):
        # A crash may separate a lifecycle decision from its ledger cleanup.
        # Never take the queue lock here. The approving thread may be waiting
        # for this transaction, and a new approval publishes under this same gate.
        query = "SELECT request_id FROM birth_intents WHERE state='pending'"
        rows = (db.execute(query) if request_id is None else
                db.execute(query + " AND request_id=?", (request_id,)))
        priorities = []
        for (key,) in rows.fetchall():
            item = self._birth_status(key) if self._birth_status else None
            if item is None or item["state"] == "queued":
                # An explicit ledger request can precede the recheck event.
                item = {"request_id": key, "state": "rechecking", "reason": "approval_recheck", "priority": True}
            if item["priority"]:
                priorities.append(item)
            elif reconcile:
                db.execute("UPDATE birth_intents SET state='released',updated_at_ns=? WHERE request_id=?",
                           (self._clock(), key))
                self._event(db, "birth_admission_released", operation_id=key)
        return priorities

    def reconcile_birth_records(self, records):
        """Charge each changed record and evaluate pressure once for the batch."""
        if not records:
            return
        with self._admission_gate.hold(), self._database(write=True) as db:
            before = self._retained_capacity(db)
            for request_id, (occupied, state) in records.items():
                _identifier(request_id)
                if not _integer(occupied):
                    raise ValueError("Invalid birth storage occupancy")
                self._put_charge(db, "birth_record", request_id, occupied)
                if state in {"withdrawn", "rejected"}:
                    self._cancel_birth(db, request_id)
                elif state == "queued":
                    self._birth_priorities(db, reconcile=True, request_id=request_id)
            self._retained_alert(db, self._retained_capacity(db), before)

    @contextmanager
    def enrollment_change(self):
        """Share the final admission gate with births and ordinary registration."""
        with self._admission_gate.hold(), self._database(write=True) as db:
            # Once removal commits, the live inventory already includes the
            # guest. Compare pressure with the view before that transition.
            before = self._retained_capacity(db) if self._setting(db, "retained_capacity") else None

            def record_exit(member, occupied):
                self._charge(db, "removed_member", member, occupied, previous=before)

            yield record_exit

    @contextmanager
    def direct_registration(self, operation_id, storage_bytes, *, identity_state, competing):
        """Hold the ledger gate through the direct registry reservation and commit."""
        with self._admission_gate.hold(), self._database(write=True) as db:
            before = identity_state(operation_id)
            if before in {"registered", "removed"}:
                # The registry validates the original arguments even during a freeze.
                yield None
                return
            reason = self._growth_reason(db, 0 if before == "preparing" else storage_bytes)
            if reason is None:
                pending = [item["request_id"] for item in self._birth_priorities(db, reconcile=True)]
                if operation_id in pending:
                    reason = "birth_admission_priority"
                elif pending and before is None:
                    reason = competing(pending, storage_bytes)
            yield reason
            if reason is None:
                after = identity_state(operation_id)
                if after == "registered":
                    self._event(db, "member_registered", operation_id=operation_id)
                elif before is None and after == "preparing":
                    self._event(db, "member_registration_reserved", operation_id=operation_id)

    def commit_birth(self, request_id, *, inspect_capacity, commit):
        """Serialize final approved birth admission with routine resource grants."""
        _identifier(request_id)
        if not callable(inspect_capacity) or not callable(commit):
            raise ValueError("Birth capacity and commit callbacks are required")
        self.request_birth_admission(request_id)
        with self._admission_gate.hold(), self._database(write=True) as db:
            if self._setting(db, "host_admission_frozen", False):
                return _reply("rejected", reason="host_exhaustion_admission_frozen")
            capacity = inspect_capacity()
            if type(capacity) is not dict or capacity.get("admissible") is not True:
                reason = capacity.get("reason") if type(capacity) is dict else None
                return _reply("rejected", reason=reason or "capacity_unavailable")
            if capacity.get("reserved") is not True:
                blocked = self._admission_block(db)
                if blocked is not None:
                    return _reply("rejected", reason=blocked)
            created = commit()
            member = (created.get("result") or {}).get("member") or {} if type(created) is dict else {}
            if (type(created) is dict and created.get("status") == "known"
                    and member.get("identity_state") == "registered"
                    and type(member.get("member_id")) is str):
                db.execute("INSERT OR REPLACE INTO birth_commits VALUES (?,?)", (
                    request_id, canonical({"request_id": request_id,
                                           "member_id": member["member_id"]}),
                ))
                db.execute("UPDATE birth_intents SET state='committed',updated_at_ns=? WHERE request_id=?",
                           (self._clock(), request_id))
                self._event(db, "birth_committed", member_id=member["member_id"],
                            operation_id=request_id)
            return created

    def cancel_birth_intent(self, request_id):
        """Release the priority of a withdrawn or rejected birth."""
        _identifier(request_id)
        with self._admission_gate.hold(), self._database(write=True) as db:
            self._cancel_birth(db, request_id)

    def _cancel_birth(self, db, request_id):
        changed = db.execute("""UPDATE birth_intents SET state='withdrawn',updated_at_ns=?
            WHERE request_id=? AND state='pending'""", (self._clock(), request_id)).rowcount
        if changed:
            self._event(db, "birth_admission_withdrawn", operation_id=request_id)

    def host_frozen(self):
        with self._database() as db:
            return self._setting(db, "host_admission_frozen", False)

    def host_pressure(self):
        """Only the service owner uses this record, including after a restart."""
        with self._database() as db:
            return self._setting(db, "host_pressure")

    def reserve_pressure_stop(self, pressure_id, member_id, target):
        """Persist intent before either interruption or QMP dispatch."""
        with self._database(write=True) as db:
            episode = self._setting(db, "host_pressure")
            if (episode is None or episode["operation_id"] != pressure_id
                    or member_id in episode["stops"]):
                raise ValueError("Host pressure stop already attempted or superseded")
            episode["stops"][member_id] = target
            self._set(db, "host_pressure", episode)
            self._event(db, "host_pressure_stop_requested", member_id=member_id,
                        operation_id=target["control_id"])

    def freeze_admissions(self, reason, operation_id, *, pressure=None):
        """Bypass routine queues and freeze new shared-capacity commitments."""
        _identifier(operation_id)
        if reason != "host_collapse_resource_use":
            raise ValueError("Only host-exhaustion protection freezes admissions")
        with self._database(write=True) as db:
            episode = self._setting(db, "host_pressure")
            if pressure is not None:
                if episode is not None:
                    raise ValueError("Host pressure observation already active")
                self._set(db, "host_pressure", {**pressure, "operation_id": operation_id, "stops": {},
                    "independent_freeze": self._setting(db, "host_admission_frozen", False)})
            elif episode is not None:
                # A B49 stop in this episode reasserts the original freeze.
                # Independent containment must still survive automatic recovery.
                if any(item["control_id"] == operation_id for item in episode["stops"].values()):
                    return _reply("known", {"admission_frozen": True, "reason": reason})
                self._set(db, "host_pressure", {**episode, "independent_freeze": True})
            self._set(db, "host_admission_frozen", True)
            self._set(db, "host_admission_freeze_reason", reason)
            # Keep the generation after release, so an original receipt is
            # replayable until a different freeze takes ownership.
            if pressure is None:
                self._set(db, "independent_freeze", {"operation_id": operation_id,
                          "at_ns": self._clock(), "revision": self._setting(db, "revision", 0) + 1})
            self._event(db, "host_admission_frozen", operation_id=operation_id)
            return _reply("known", {"admission_frozen": True, "reason": reason})

    def restore_admissions(self, measurement, operation_id, *, pressure_id=None):
        """Reopen only from a dated trusted observation of safe headroom."""
        _identifier(operation_id)
        if (type(measurement) is not dict or set(measurement) != {
                "source", "observed_at_ns", "safe_headroom"}
                or type(measurement["source"]) is not str or not measurement["source"]
                or not _integer(measurement["observed_at_ns"], 1, self._clock())
                or self._clock() - measurement["observed_at_ns"] > 3600 * 1_000_000_000
                or type(measurement["safe_headroom"]) is not bool):
            raise ValueError("A dated safe-headroom observation is required")
        with self._database(write=True) as db:
            generation = self._setting(db, "independent_freeze")
            request = {"action": "restore_admissions", "measurement": measurement,
                       "freeze": generation, "pressure_id": pressure_id}
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            if not measurement["safe_headroom"]:
                return _reply("rejected", {"admission_frozen": True}, "safe_headroom_not_observed")
            episode = self._setting(db, "host_pressure")
            if episode is not None:
                if pressure_id != episode["operation_id"] or measurement["observed_at_ns"] <= episode["observed_at_ns"]:
                    return _reply("rejected", {"admission_frozen": True}, "host_pressure_release_unconfirmed")
                self._set(db, "host_pressure", None)
                self._event(db, "host_pressure_cleared", operation_id=operation_id)
                if episode["independent_freeze"]:
                    return self._record(db, operation_id, request, _reply("known", {"admission_frozen": True}))
            elif pressure_id is not None:
                return _reply("rejected", reason="host_pressure_changed")
            elif self._setting(db, "host_admission_frozen", False):
                observed = measurement["observed_at_ns"]
                if generation is None:
                    # An older profile may predate durable generations. Establish
                    # a lower bound now and require a new operator observation.
                    self._set(db, "independent_freeze", {"operation_id": None, "at_ns": self._clock(),
                                                        "revision": self._setting(db, "revision", 0)})
                    return _reply("rejected", {"admission_frozen": True}, "freeze_observation_required")
                if observed < generation["at_ns"] or observed <= self._setting(db, "last_restore_ns", 0):
                    return _reply("rejected", {"admission_frozen": True}, "freeze_observation_stale")
                self._set(db, "last_restore_ns", observed)
            self._set(db, "host_admission_frozen", False)
            self._set(db, "host_admission_freeze_reason", None)
            self._event(db, "host_admission_restored", operation_id=operation_id)
            return self._record(db, operation_id, request, _reply("known", {"admission_frozen": False}))

    def _retained_inventory(self, db):
        """Fold current physical custody into the durable charge exactly once.

        An exit on an older profile, or a crash between journals, may have
        left no charge. A live sealed guest may also have grown since sealing.
        Honor reductions only through the separate release protocol.
        """
        rows = {(row["kind"], row["reference"]): dict(row) for row in db.execute(
            "SELECT kind,reference,occupied_bytes,state,updated_at_ns FROM retained_obligations")}
        complete = True
        if self._retained_members is not None:
            try:
                for kind, identity, used in self._retained_members():
                    item = rows.setdefault((kind, identity), {"kind": kind, "reference": identity,
                        "state": "charged", "occupied_bytes": 0, "updated_at_ns": None})
                    if used is None and item["state"] != "released":
                        complete = False
                    elif item["state"] == "charged":
                        item["occupied_bytes"] = max(item["occupied_bytes"], used)
            except (OSError, ValueError, sqlite3.Error):
                complete = False
        return [rows[key] for key in sorted(rows) if rows[key]["state"] != "released"], complete

    def _retained_capacity(self, db, inventory=None):
        capacity = self._setting(db, "retained_capacity")
        margin = self._setting(db, "retained_alert_remaining", 0)
        obligations, complete = self._retained_inventory(db) if inventory is None else inventory
        occupied = sum(item["occupied_bytes"] for item in obligations)
        return {"capacity_bytes": capacity, "alert_remaining_bytes": margin,
                "occupied_bytes": occupied, "inventory_complete": complete,
                "pressure": capacity is not None and (not complete or occupied >= capacity),
                "alert": capacity is not None and (not complete or occupied + margin >= capacity)}

    def _retained_view(self, db):
        inventory = self._retained_inventory(db)
        return {**self._retained_capacity(db, inventory), "obligations": inventory[0]}

    def _retained_alert(self, db, view, previous):
        if view["pressure"] and not previous["pressure"]:
            self._event(db, "retained_storage_pressure")
        elif view["alert"] and not previous["alert"]:
            self._event(db, "retained_storage_alert")

    def retained_admission_reason(self, *, new_storage=0):
        if not _integer(new_storage):
            raise ValueError("Invalid storage growth")
        with self._database() as db:
            return self._growth_reason(db, new_storage)

    def _growth_reason(self, db, new_storage):
        if not new_storage:
            return ("host_exhaustion_admission_frozen"
                    if self._setting(db, "host_admission_frozen", False) else None)
        blocked = self._admission_block(db)
        if blocked is not None:
            return blocked
        capacity = self._setting(db, "retained_capacity")
        if capacity is None:
            return None
        view = self._retained_capacity(db)
        if not view["inventory_complete"]:
            return "retained_storage_unknown"
        if view["occupied_bytes"] + new_storage > capacity:
            return "retained_storage_pressure"
        return None

    def configure_retained(self, capacity_bytes, alert_remaining_bytes, operation_id):
        _identifier(operation_id)
        if (not _integer(capacity_bytes, 1) or not _integer(alert_remaining_bytes)
                or alert_remaining_bytes > capacity_bytes):
            raise ValueError("A finite retained-storage envelope is required")
        request = {"action": "configure_retained", "capacity_bytes": capacity_bytes,
                   "alert_remaining_bytes": alert_remaining_bytes}
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            previous = self._retained_capacity(db)
            self._set(db, "retained_capacity", capacity_bytes)
            self._set(db, "retained_alert_remaining", alert_remaining_bytes)
            view = self._retained_view(db)
            self._event(db, "retained_storage_configured", operation_id=operation_id)
            self._retained_alert(db, view, previous)
            return self._record(db, operation_id, request, _reply("known", view))

    def track_retained(self, kind, reference, occupied_bytes, *, transaction=None):
        """Charge retained bytes; deletion scheduling never calls this a release."""
        if type(kind) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", kind) is None:
            raise ValueError("Invalid retained-storage kind")
        _identifier(reference)
        if not _integer(occupied_bytes):
            raise ValueError("Invalid retained-storage occupancy")
        with (self._database(write=True) if transaction is None else nullcontext(transaction)) as db:
            self._charge(db, kind, reference, occupied_bytes)
            return self._retained_view(db)

    def _charge(self, db, kind, reference, occupied, *, previous=None):
        if previous is None:
            previous = self._retained_capacity(db)
        if self._put_charge(db, kind, reference, occupied):
            self._retained_alert(db, self._retained_capacity(db), previous)

    def _put_charge(self, db, kind, reference, occupied):
        if kind == "sealed_member":
            db.execute("""UPDATE retained_obligations SET kind='sealed_member'
                          WHERE kind='removed_member' AND reference=?""", (reference,))
        row = db.execute("SELECT * FROM retained_obligations WHERE kind=? AND reference=?",
                         (kind, reference)).fetchone()
        if row is not None and row["occupied_bytes"] >= occupied:
            return False
        state = "releasing" if row is not None and row["state"] == "releasing" else "charged"
        db.execute("INSERT OR REPLACE INTO retained_obligations VALUES (?,?,?,?,?)",
                   (kind, reference, occupied, state, self._clock()))
        self._event(db, "retained_storage_charged", operation_id=reference)
        return True

    def release_retained(self, kind, reference, *, transaction=None):
        """Keep all bytes charged until an independent observed release arrives."""
        _identifier(reference)
        with (self._database(write=True) if transaction is None else nullcontext(transaction)) as db:
            # Capture any growth since sealing at this transition. Once
            # releasing, a repeat must respect earlier partial observations.
            view = self._retained_view(db)
            for item in view["obligations"]:
                if (item["kind"], item["reference"], item["state"]) == (kind, reference, "charged"):
                    item.update(state="releasing", updated_at_ns=self._clock())
                    db.execute("INSERT OR REPLACE INTO retained_obligations VALUES (?,?,?,?,?)",
                               (kind, reference, item["occupied_bytes"], item["state"], item["updated_at_ns"]))
                    self._event(db, "retained_storage_release_authorized", operation_id=reference)
                    break
            return view

    def observe_retained_release(self, kind, reference, released_bytes, operation_id):
        _identifier(reference)
        _identifier(operation_id)
        if not _integer(released_bytes, 1):
            raise ValueError("Observed released bytes must be positive")
        request = {"action": "observe_retained_release", "kind": kind, "reference": reference,
                   "released_bytes": released_bytes}
        with self._admission_gate.hold(), self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            row = db.execute("SELECT * FROM retained_obligations WHERE kind=? AND reference=?",
                             (kind, reference)).fetchone()
            if row is None:
                response = _reply("unknown", reason="retained_obligation_unknown")
            elif row["state"] == "charged":
                response = _reply("rejected", reason="retained_release_not_authorized")
            else:
                remaining = max(0, row["occupied_bytes"] - released_bytes)
                state = "released" if remaining == 0 else "releasing"
                db.execute("UPDATE retained_obligations SET occupied_bytes=?,state=?,updated_at_ns=? "
                           "WHERE kind=? AND reference=?", (remaining, state, self._clock(), kind, reference))
                self._event(db, "retained_storage_release_observed", operation_id=operation_id)
                response = _reply("known", self._retained_view(db))
            return self._record(db, operation_id, request, response)

    def provider_feedback(self, account_ref, safe_metadata, *, route_id=None):
        """Tighten state from a real provider failure without extending assurance."""
        _account(account_ref)
        if route_id is not None:
            _identifier(route_id)
        if type(safe_metadata) is not dict:
            raise ValueError("Invalid provider feedback")
        code, phase = safe_metadata.get("code"), safe_metadata.get("phase")
        if type(code) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", code):
            code = "unspecified_provider_error"
        if type(phase) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", phase):
            phase = "unknown"
        feedback = {"source": "provider_response", "code": code, "phase": phase,
                    "observed_at_ns": self._clock()}
        http_status = safe_metadata.get("http_status")
        if _integer(http_status, 100, 599):
            feedback["http_status"] = http_status
        request_id = safe_metadata.get("request_id")
        if type(request_id) is str and 1 <= len(request_id) <= 128 and request_id.isprintable():
            feedback["request_id"] = request_id
        with self._database(write=True) as db:
            row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                             (account_ref, route_id or "")).fetchone()
            value = json.loads(row[0]) if row is not None else {
                "source": "provider_response", "observed_at_ns": self._clock(), "valid_for_seconds": 60,
                "authorization": "unknown", "availability": "unknown", "included_only": "unverified"}
            value.pop("experiment", None)
            if code in {"usage_limit", "usage_limit_reached", "usage_limit_exceeded", "model_quota_exhausted",
                        "subscription_sharing_usage_limit_exceeded"}:
                # The current request already failed. Do not store a balance lock.
                pass
            elif code in {"invalid_token", "token_expired", "invalid_grant", "authentication_error",
                          "unauthorized", "model_credential_rejected", "subscription_sharing_invalid_user",
                          "chatpass_v2_invalid_authorization_context"} or http_status == 401:
                value["authorization"] = "required"
            elif code in {"model_not_found", "model_not_allowed", "permission_denied", "subscription_expired",
                          "subscription_sharing_user_not_eligible", "chatpass_v2_scope_not_authorized"} or http_status == 403:
                value["availability"] = "restricted"
            elif value["availability"] in {"available", "limited"}:
                value["availability"] = "unknown"
            value["feedback"] = feedback
            value["revision"] = self._event(db, "provider_feedback", account_ref=account_ref, route_id=route_id)
            db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?)", (account_ref, route_id or "", canonical(value)))
            return _reply("known", {"account_ref": account_ref, "route_id": route_id, "observation": value})

    def admit(self, member_id, account_ref, operation_id, *, binding_version, request_kind="human",
              demand_hash=None, route_id=None, recovering_turn=False, binding_issue=None):
        """Atomically reserve one worker and account for an original member turn."""
        _identifier(member_id)
        _identifier(operation_id)
        if route_id is not None:
            _identifier(route_id)
        if (not _integer(binding_version) or request_kind not in {"human", "autonomous"}
                or demand_hash is not None and (type(demand_hash) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", demand_hash) is None)):
            raise ValueError("Invalid activity admission")
        with self._admission_gate.hold(), self._database(write=True) as db:
            return self._admit(db, member_id, account_ref, operation_id, binding_version, request_kind,
                demand_hash, route_id, binding_issue=binding_issue,
                continuing=(recovering_turn is True and request_kind == "human" and demand_hash is None))

    def _admit_api_key(self, db, member_id, operation_id, demand_hash, connection_id, request_kind,
                       *, continuing=False):
        request = {"action": "admit_api_key", "member_id": member_id, "connection_id": connection_id,
                   "request_kind": request_kind, "demand_hash": demand_hash}
        response = self._check_grant_request(db, operation_id, request, continuing=continuing)
        if response is not None:
            return response
        now = self._clock()
        grant = {"operation_id": operation_id, "member_id": member_id, "account_ref": "",
            "binding_version": 0, "turn_id": None, "state": "active", "worker": True,
            "execution_id": None, "demand_hash": demand_hash, "request_kind": request_kind,
            "route_id": None, "admission": "api_key", "connection_id": connection_id,
            "stop_state": "none", "reason": None, "created_at_ns": now, "updated_at_ns": now}
        self._save_grant(db, grant)
        revision = self._event(db, "activity_admitted", member_id=member_id, operation_id=operation_id)
        db.execute("INSERT OR REPLACE INTO rotation(member_id,last_granted) VALUES (?,?)", (member_id, revision))
        return self._record(db, operation_id, request, _reply("known", grant))

    def admit_api_key(self, member_id, operation_id, *, connection_id, demand_hash=None, request_kind="human",
                      recovering_turn=False):
        """Reserve one local worker for an API-key turn, without a subscription account."""
        _identifier(member_id)
        _identifier(operation_id)
        if (type(connection_id) is not str or not 1 <= len(connection_id) <= 64
                or connection_id != connection_id.strip() or not connection_id.isprintable()
                or request_kind not in {"human", "autonomous"}
                or demand_hash is not None and (type(demand_hash) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", demand_hash) is None)):
            raise ValueError("Invalid API-key activity admission")
        with self._admission_gate.hold(), self._database(write=True) as db:
            return self._admit_api_key(db, member_id, operation_id, demand_hash, connection_id, request_kind,
                continuing=(recovering_turn is True and request_kind == "human" and demand_hash is None))

    def begin(self, operation_id, execution_id, *, foreground=False, service_resume=None,
              generation=None, command_id=None):
        """Pin the executing entry point. Only a known pause can transfer ownership."""
        _identifier(operation_id)
        _identifier(execution_id)
        if command_id is not None:
            _identifier(command_id)
        if service_resume is not None:
            _identifier(service_resume)
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            reason = None if grant is not None and grant.get("recovering") and grant["worker"] else self._check(db, grant)
            if reason is not None:
                return _reply("rejected", reason=reason)
            if generation is not None and grant.get("generation", generation) != generation:
                return _reply("rejected", reason="stale_generation")
            if command_id is not None and grant.get("execution_operation_id", command_id) != command_id:
                return _reply("rejected", reason="execution_operation_mismatch")
            if grant.get("execution_id") not in {None, execution_id}:
                grant.update(state="unknown", reason="original_execution_unconfirmed", updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "execution_unconfirmed", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
                return _reply("unknown", grant, "original_execution_unconfirmed")
            if grant.get("execution_id") is None:
                if service_resume is not None:
                    grant["service_resume"] = service_resume
                    if foreground:
                        grant["foreground"] = True
                elif foreground and not grant.get("recovering"):
                    grant["foreground"] = True
                    grant.pop("service_resume", None)
                if generation is not None:
                    grant["generation"] = generation
                grant.update(execution_id=execution_id, execution_operation_id=command_id or operation_id,
                             updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "execution_claimed", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", grant)

    def attach_turn(self, operation_id, turn_id):
        _identifier(operation_id)
        _identifier(turn_id)
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            if grant is None:
                return _reply("unknown", reason="activity_unknown")
            if grant["turn_id"] not in {None, turn_id}:
                return _reply("rejected", reason="turn_conflict")
            if grant["turn_id"] is None:
                grant["turn_id"] = turn_id
                grant["updated_at_ns"] = self._clock()
                self._save_grant(db, grant)
                self._event(db, "turn_attached", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", grant)

    def _lookup(self, db, operation_id):
        grant = self._grant(db, operation_id)
        if grant is not None:
            return _reply("known", grant)
        row = db.execute("""SELECT response FROM receipt_history WHERE operation_id=?
            UNION ALL SELECT response FROM joint_plans WHERE operation_id=?""",
            (operation_id, operation_id)).fetchone()
        if row is None and ledger_archive.manifest(db)["dirty"]:
            return _reply("unknown", reason="resource_archive_invalid")
        if row is None and self._retired(db, operation_id):
            return _reply("rejected", reason="operation_retired")
        return _reply("unknown", reason="operation_unknown") if row is None else json.loads(row[0])

    def lookup(self, operation_id):
        _identifier(operation_id)
        with self._database() as db:
            reply = self._lookup(db, operation_id)
            reply.pop("recovery", None)
            return reply

    def recovery_evidence(self, operation_id):
        """Read a consistent grant and dispatch set even if event rotation races recovery."""
        _identifier(operation_id)
        with self._database() as db:
            reply = self._lookup(db, operation_id)
            grant = reply.get("result") or {}
            if grant.get("request_kind") == "human" and grant.get("state") == "ended" and "execution_id" not in grant:
                evidence = resource_history.recovery_evidence(grant, reply.pop("recovery", None))
                if evidence is None:
                    # Older compact proofs cannot establish whether a worker ran.
                    return _reply("unknown", reason="original_evidence_unavailable"), []
                grant, effects = evidence
                return _reply("known", grant), effects
            return reply, self._dispatches(db, operation_id)

    def ended_activities(self, originals):
        """Look up historical end states for one bounded conversation page."""
        if not originals:
            return {}
        with self._database() as db:
            rows = db.execute("""SELECT r.operation_id,r.response,g.data FROM receipt_history r
                LEFT JOIN grants g ON g.operation_id=r.operation_id
                WHERE r.operation_id IN (SELECT value FROM json_each(?))""", (canonical(originals),))
            result = {}
            for operation, response, data in rows:
                grant = json.loads(data) if data else json.loads(response).get("result") or {}
                if grant.get("operation_id") == operation and grant.get("state") == "ended":
                    result[operation] = grant
            return result

    def output_settled(self, member_id, operation_id):
        """Exclude active, unreconciled and shared handoffs from output cleanup."""
        with self._database() as db:
            pending = resource_history.pending_dispatches(db)
            if pending is None or operation_id in pending or ledger_archive.manifest(db)["dirty"]:
                return False
            grant = self._grant(db, operation_id)
            if grant is not None:
                return (grant["member_id"] == member_id
                        and resource_history.settled(db, operation_id) is not None)
            row = db.execute("SELECT response FROM receipt_history WHERE operation_id=?", (operation_id,)).fetchone()
            if row is None:
                # Direct Core runs need no worker grant. Retired IDs alone
                # cannot establish the outcome of a missing grant.
                return not self._retired(db, operation_id)
            proof = json.loads(row[0]).get("result") or {}
            return (proof.get("member_id") == member_id and proof.get("operation_id") == operation_id
                    and proof.get("state") == "ended" and proof.get("worker") is False)

    def owner(self, member_id):
        _identifier(member_id)
        with self._database() as db:
            row = db.execute("SELECT data FROM grants WHERE member_id=? AND state!='ended'",
                             (member_id,)).fetchone()
            return None if row is None else json.loads(row[0])

    def unfinished_activities(self):
        """Include grants committed before their service receipts were written.

        The startup owner still needs separate proof before releasing a grant.
        """
        with self._database() as db:
            return {(member, original) for member, original in db.execute(
                "SELECT member_id,operation_id FROM grants WHERE state IN ('unknown','active','held')")}

    def _check(self, db, grant, *, kind="model"):
        if grant is None:
            return "activity_unknown"
        if grant["stop_state"] != "none":
            return "activity_stopped"
        if grant["state"] != "active" or not grant["worker"]:
            return "activity_not_active"
        if grant.get("recovering") and db.execute(
                "SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                (grant["operation_id"],)).fetchone():
            return "effects_unresolved"
        if grant.get("admission") != "api_key":
            reason = self._provider_reason(db, grant["account_ref"], grant.get("route_id"), for_tool=kind == "tool")
            # Confirmed authorization loss pauses new actions. Original tool
            # lookup and settlement stay available independently of route expiry.
            if kind != "tool" or reason in {"auth_required", "provider_restricted"}:
                return reason
        return None

    def check(self, member_id, operation_id, turn_id=None, *, kind="model"):
        _identifier(member_id)
        _identifier(operation_id)
        if turn_id is not None:
            _identifier(turn_id)
        if kind not in {"model", "compaction", "tool"}:
            raise ValueError("Invalid dispatch kind")
        with self._database() as db:
            grant = self._grant(db, operation_id)
            if grant is not None and (grant["member_id"] != member_id or
                    turn_id is not None and grant["turn_id"] != turn_id):
                return _reply("rejected", reason="activity_owner_mismatch")
            reason = self._check(db, grant, kind=kind)
            return _reply("known", grant) if reason is None else _reply("rejected", reason=reason)

    def dispatch(self, operation_id, dispatch_id, *, kind):
        """Authorize one journaled effect, with stop and admission in one transaction.

        An unresolved permission may be checked again by the same harness before
        its transport starts. The harness owns no-replay of the original effect;
        a completed or uncertain dispatch never grants replacement execution.
        """
        _identifier(operation_id)
        _identifier(dispatch_id)
        if kind not in {"model", "compaction", "tool"}:
            raise ValueError("Invalid dispatch kind")
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            reason = self._check(db, grant, kind=kind)
            if reason is not None:
                return _reply("rejected", {"admitted": False}, reason)
            if grant.get("recovering"):
                grant.update(recovering=False, updated_at_ns=self._clock())
                self._save_grant(db, grant)
            row = db.execute("SELECT * FROM dispatches WHERE operation_id=? AND dispatch_id=?",
                             (operation_id, dispatch_id)).fetchone()
            if row is not None:
                if row["kind"] != kind:
                    return _reply("rejected", {"admitted": False}, "dispatch_conflict")
                if row["state"] != "active":
                    return _reply("rejected", {"admitted": False}, "original_dispatch_no_replay")
                return _reply("known", {"admitted": True, "dispatch_id": dispatch_id, "state": "active"})
            blocked = self._admission_block(db)
            if blocked is not None:
                ledger_archive.latch(db, self._storage_headroom(db))
                return _reply("rejected", {"admitted": False}, blocked)
            db.execute("INSERT INTO dispatches VALUES (?,?,?,'active')", (operation_id, dispatch_id, kind))
            self._event(db, "dispatch_admitted", member_id=grant["member_id"],
                        account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", {"admitted": True, "dispatch_id": dispatch_id, "state": "active"})

    def settle_dispatch(self, operation_id, dispatch_id, state):
        """Record original effect evidence; no result here starts or repeats work."""
        _identifier(operation_id)
        _identifier(dispatch_id)
        if state not in {"settled", "unknown"}:
            raise ValueError("Invalid dispatch evidence")
        with self._database(write=True) as db:
            row = db.execute("SELECT * FROM dispatches WHERE operation_id=? AND dispatch_id=?",
                             (operation_id, dispatch_id)).fetchone()
            if row is None:
                return _reply("unknown", reason="dispatch_unknown")
            if row["state"] != "settled" and row["state"] != state:
                db.execute("UPDATE dispatches SET state=? WHERE operation_id=? AND dispatch_id=?",
                           (state, operation_id, dispatch_id))
                grant = self._grant(db, operation_id)
                self._event(db, "dispatch_" + state, member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", {"dispatch_id": dispatch_id,
                                   "state": "settled" if row["state"] == "settled" else state})

    @staticmethod
    def _dispatches(db, operation_id):
        return [dict(row) for row in db.execute(
            "SELECT dispatch_id,kind,state FROM dispatches WHERE operation_id=? ORDER BY rowid",
            (operation_id,))]

    def dispatches(self, operation_id):
        _identifier(operation_id)
        with self._database() as db:
            return self._dispatches(db, operation_id)

    def dispatch_counts(self, operation_id):
        """Bound restart evidence even for a turn with a long dispatch history."""
        _identifier(operation_id)
        with self._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT kind,state,COUNT(*) AS total FROM dispatches WHERE operation_id=? "
                "GROUP BY kind,state ORDER BY kind,state", (operation_id,))]

    @staticmethod
    def _uncertain_inference(db, original, *, allow_active=False):
        # An unknown inference can be isolated only after every other effect settled.
        rows = db.execute("SELECT dispatch_id,kind,state FROM dispatches "
                          "WHERE operation_id=? AND state!='settled' LIMIT 2", (original,)).fetchall()
        states = {"unknown", "active"} if allow_active else {"unknown"}
        if len(rows) != 1 or rows[0]["state"] not in states or rows[0]["kind"] not in {"model", "compaction"}:
            return None
        return dict(rows[0])

    def uncertain_inference(self, original, *, allow_active=False):
        with self._database() as db:
            return self._uncertain_inference(db, original, allow_active=allow_active)

    @staticmethod
    def subscription_owner(grant):
        """Pin one registration, subscriber and binding version without exporting their values."""
        return digest([grant["route_id"], grant["account_ref"], grant["binding_version"]])

    def close_fenced_inference(self, review, fence_id):
        """Release this local owner after verified rotation. Keep provider evidence unchanged."""
        original = review["target_operation_id"]
        with self._admission_gate.hold(), self._database(write=True) as db:
            grant = self._grant(db, original)
            if (not grant or grant["worker"] or grant["member_id"] != review["member_id"]
                    or grant["turn_id"] != original):
                return False
            if "subscription" in review:
                if (grant.get("admission") is not None or not grant["account_ref"]
                        or self.subscription_owner(grant) != review["subscription"]):
                    return False
            elif (grant.get("admission") != "api_key" or grant["account_ref"]
                  or grant.get("connection_id") != review["connection_id"]):
                return False
            if grant["state"] == "ended":
                return grant.get("fenced_by") == fence_id
            if (grant["state"] != "unknown" or self._uncertain_inference(db, original) != {
                    "dispatch_id": review["dispatch_id"], "kind": review["kind"], "state": "unknown"}):
                return False
            # The dispatch and brain still report unknown. They cannot be compacted or replayed.
            grant.update(state="ended", fenced_by=fence_id, updated_at_ns=self._clock())
            if review.get("automatic"):
                grant["automatic"] = True
            if grant["stop_state"] != "none":
                grant["stop_state"] = "ended"
            self._save_grant(db, grant)
            self._event(db, "model_isolated", member_id=grant["member_id"], operation_id=original)
            return True

    def stop_evidence(self, operation_id, target_operation_id, member_id):
        """Verify the exact control request without ever issuing a stop."""
        _identifier(operation_id)
        _identifier(target_operation_id)
        _identifier(member_id)
        request = {"action": "stop", "target_operation_id": target_operation_id, "member_id": member_id}
        with self._database() as db:
            prior = self._prior(db, operation_id, request)
            return prior if prior is not None else _reply("unknown", reason="operation_unknown")

    def stop(self, operation_id, target_operation_id, member_id):
        _identifier(operation_id)
        _identifier(target_operation_id)
        _identifier(member_id)
        request = {"action": "stop", "target_operation_id": target_operation_id, "member_id": member_id}
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            grant = self._grant(db, target_operation_id)
            if grant is None:
                # A late control can acknowledge this exact terminal activity.
                # Never use a missing receipt, another control or the member's
                # current grant as evidence about the requested original.
                proof = self._lookup(db, target_operation_id)
                ended = proof.get("result") or {}
                if (proof["status"] == "known" and ended.get("operation_id") == target_operation_id
                        and ended.get("request_kind") in {"human", "autonomous"}
                        and ended.get("state") == "ended" and ended.get("worker") is False):
                    grant = ended
            if grant is None:
                response = _reply("unknown", reason="activity_unknown")
            elif grant["member_id"] != member_id:
                response = _reply("rejected", reason="activity_owner_mismatch")
            else:
                if grant["state"] != "ended" and grant["stop_state"] == "none":
                    grant.update(stop_state="requested", stop_operation_id=operation_id,
                                 updated_at_ns=self._clock())
                    self._save_grant(db, grant)
                    self._event(db, "stop_requested", member_id=member_id,
                                account_ref=grant["account_ref"], operation_id=target_operation_id)
                response = _reply("known", grant)
            return self._record(db, operation_id, request, response)

    def stopping(self, operation_id):
        _identifier(operation_id)
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            if grant is None:
                return _reply("unknown", reason="activity_unknown")
            if grant["stop_state"] == "none":
                return _reply("rejected", reason="stop_not_requested")
            if grant["stop_state"] == "requested":
                grant.update(stop_state="stopping", updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "activity_stopping", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", grant)

    def resume(self, operation_id, command_id, *, generation=None, turn_id=None):
        """Reacquire a worker for an original turn, restricting uncertainty to lookup."""
        _identifier(operation_id)
        _identifier(command_id)
        request = {"action": "resume", "target_operation_id": operation_id}
        with self._admission_gate.hold(), self._database(write=True) as db:
            prior = self._prior(db, command_id, request)
            if prior is not None:
                return prior
            grant = self._grant(db, operation_id)
            reason = ("host_exhaustion_admission_frozen"
                      if self._setting(db, "host_admission_frozen", False) else None)
            unresolved = db.execute("SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                                    (operation_id,)).fetchone() is not None
            recovering = grant is not None and (grant["state"] == "unknown" or unresolved)
            if grant is None:
                reason = "activity_unknown"
            elif grant["stop_state"] != "none" and not unresolved:
                reason = "activity_stopped"
            elif grant["state"] not in {"held", "unknown"}:
                reason = "activity_recovery_required"
            elif grant["state"] == "unknown" and grant["turn_id"] is None:
                reason = "original_turn_unknown"
            elif generation is not None and (turn_id != operation_id or grant["turn_id"] not in {None, turn_id}
                    or grant.get("generation", generation) != generation):
                reason = "original_turn_unknown"
            if reason is None and not recovering and grant.get("admission") != "api_key":
                reason = self._provider_reason(db, grant["account_ref"], grant.get("route_id"))
            if reason is None:
                blocked = None if grant["worker"] else self._admission_block(db)
                if blocked == "resource_ledger_capacity":
                    return self._reject_capacity(db, command_id, request)
                elif blocked is not None:
                    reason = blocked
                elif not grant["worker"]:
                    reason = self._worker_reason(db)
                elif self._setting(db, "supply") is None:
                    reason = "resource_supply_unconfigured"
            if reason is not None:
                response = _reply("rejected", reason=reason)
            else:
                if not recovering:
                    # If this control never reaches the brain, the previous
                    # pause must retain its exact executor, including a prior resume.
                    grant["paused_execution"] = {key: grant[key] for key in
                                                 ("execution_id", "execution_operation_id") if key in grant}
                grant.update(state="active", worker=True, reason=None, recovering=recovering,
                             execution_id=None, execution_operation_id=command_id, updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "activity_resumed", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
                response = _reply("known", grant)
            return self._record(db, command_id, request, response)

    def prior_resume(self, operation_id, command_id):
        """Look up the exact control, including a refusal before its service reply."""
        request = {"action": "resume", "target_operation_id": operation_id}
        with self._database() as db:
            return self._prior(db, command_id, request)

    def restore_unused_resume(self, operation_id, command_id, reason):
        """Return capacity claimed for a resume that never reached the brain."""
        request = {"action": "resume", "target_operation_id": operation_id}
        with self._admission_gate.hold(), self._database(write=True) as db:
            prior = self._prior(db, command_id, request)
            admitted = (prior or {}).get("result")
            if (not admitted or admitted["state"] != "active" or admitted["recovering"]
                    or admitted["stop_state"] != "none" or admitted["turn_id"] != operation_id):
                return None
            grant = self._grant(db, operation_id)
            if not grant or db.execute("SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                                       (operation_id,)).fetchone():
                return None
            # Admission retains the prior resume ID. Only begin() can have
            # replaced it. Never undo a later command, stop or changed grant.
            claimed = dict(admitted, service_resume=command_id, execution_id=grant["execution_id"],
                           updated_at_ns=grant["updated_at_ns"])
            paused = dict(admitted, state="held", worker=False, reason=reason, updated_at_ns=grant["updated_at_ns"])
            previous = paused.pop("paused_execution", None)
            if previous is not None:
                for key in ("execution_id", "execution_operation_id"):
                    paused.pop(key, None)
                    if key in previous:
                        paused[key] = previous[key]
            if grant == paused:
                return grant
            if grant != admitted and (grant != claimed or not grant["execution_id"]):
                return None
            paused["updated_at_ns"] = self._clock()
            self._save_grant(db, paused)
            self._event(db, "activity_held", member_id=paused["member_id"],
                        account_ref=paused["account_ref"], operation_id=operation_id)
            return paused

    def finish(self, operation_id, state, reason=None, *, worker_quiescent=False,
               unused_for=None, expected=None):
        """End only with reconciled effect evidence; held/unknown retain the account."""
        _identifier(operation_id)
        if type(worker_quiescent) is not bool or state not in _STATES - {"active"} or reason is not None and (
                type(reason) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", reason)):
            raise ValueError("Invalid activity outcome")
        with self._admission_gate.hold(), self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            if grant is None:
                return _reply("unknown", reason="activity_unknown")
            # A cleanup based on earlier evidence must not consume a later
            # claim, resume, turn attachment or stop transition.
            if expected is not None and grant != expected:
                return _reply("unknown", reason="activity_changed")
            if unused_for is not None and (state != "ended" or grant["member_id"] != unused_for
                    or grant.get("execution_id", False) is not None or "execution_operation_id" in grant
                    or grant.get("turn_id", False) is not None or "recovering" in grant or db.execute(
                        "SELECT 1 FROM dispatches WHERE operation_id=?", (operation_id,)).fetchone()):
                return _reply("unknown", reason="original_execution_unconfirmed")
            if grant["state"] == "ended":
                return _reply("known", grant)
            unresolved = db.execute("SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                                    (operation_id,)).fetchone() is not None
            if state in {"held", "ended"} and unresolved:
                state, reason = "unknown", "effects_unresolved"
            worker = grant["worker"] and not worker_quiescent and state != "ended"
            if (grant["state"], grant["worker"], grant["reason"]) == (state, worker, reason) and (
                    grant["stop_state"] in {"none", "recovery_needed"}):
                return _reply("known", grant)
            grant.pop("paused_execution", None)
            grant.update(state=state, worker=worker, reason=reason, updated_at_ns=self._clock())
            if grant["stop_state"] != "none":
                grant["stop_state"] = "ended" if state == "ended" else "recovery_needed"
            self._save_grant(db, grant)
            self._event(db, "activity_" + state, member_id=grant["member_id"],
                        account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", grant)

    def history(self, after=None):
        """List terminal activity IDs even after their detail leaves the event window."""
        if after is not None:
            _identifier(after)
        with self._database() as db:
            rows = db.execute("""SELECT r.operation_id, r.response, g.data
                FROM receipt_history r LEFT JOIN grants g ON g.operation_id=r.operation_id
                WHERE r.operation_id>? AND r.activity_id IS NULL
                ORDER BY r.operation_id""", (after or "",))
            activities = []
            for row in rows:
                value = (json.loads(row["data"]) if row["data"] is not None else
                         json.loads(row["response"]).get("result") or {})
                if value.get("state") == "ended" and "request_kind" in value:
                    if len(activities) == 128:
                        return _reply("known", {"activities": activities, "next": activities[-1]["operation_id"]})
                    activities.append({key: value[key] for key in
                                       ("operation_id", "member_id", "state", "reason", "request_kind")})
            return _reply("known", {"activities": activities, "next": None})

    def _compact(self, db):
        before = ledger_archive.manifest(db)["entries"]
        rows = db.execute("SELECT operation_id FROM grants WHERE state='ended' AND worker=0").fetchall()
        pending = resource_history.pending_dispatches(db)
        count = sum(resource_history.compact_one(db, row[0], pending) for row in rows)
        resource_history.archive_terminal(db, pending)
        archived = ledger_archive.manifest(db)["entries"] - before
        if archived:
            self._event(db, "resource_history_compacted")
        return {"compacted": count, "archived": archived}

    def compact(self):
        """Archive verified terminal receipts without granting permission to reopen."""
        return self._maintain_history(recover=False)

    def recover_capacity(self):
        """Caller holds exclusive operator authority. No host or retention gate changes."""
        return self._maintain_history(recover=True)

    def _maintain_history(self, *, recover):
        with self._admission_gate.hold(), self._database(write=True) as db:
            if not ledger_archive.check_integrity(db):
                return _reply("rejected", reason="resource_archive_invalid")
            before = self._storage_headroom(db, detailed=True)
            ledger_archive.latch(db, before)
            if not ledger_archive.maintenance_fits(before):
                return _reply("rejected", reason="resource_ledger_capacity")
            result = self._compact(db)
            if not ledger_archive.verify(db):
                raise ledger_archive.ArchiveError("Resource archive verification failed")
            if not recover:
                return _reply("known", result)
            if before["recovery_required"]:
                # A legacy latch omitted some refusals. Retire unrecorded IDs
                # only after verifying all the evidence that did survive.
                if self._setting(db, "admission_closed", False):
                    self._advance_prefix(db)
                    self._set(db, "admission_closed", False)
                self._event(db, "resource_ledger_recovered")
                db.execute("UPDATE archive_manifest SET closed=0")
            after = self._storage_headroom(db, detailed=True)
            if after["admission_closed"]:
                db.rollback()
                return _reply("rejected", reason="resource_ledger_capacity")
            return _reply("known", {**result, "before": before, "after": after,
                                    "operation_prefix": self._setting(db, "operation_prefix", "")})

    def purge(self, operation_ids, *, profile, confirmation=None):
        """Preview or apply an explicitly authorized, exact set of terminal activities."""
        if type(operation_ids) is not list or not operation_ids:
            raise ValueError("Select one or more original activity IDs")
        activities = {_identifier(op) for op in operation_ids}
        if len(activities) != len(operation_ids):
            raise ValueError("Duplicate activity IDs")
        with self._admission_gate.hold(), self._database(write=confirmation is not None) as db:
            if not ledger_archive.verify(db):
                return _reply("rejected", reason="resource_archive_invalid")
            scope = resource_history.deletion_scope(db, activities)
            if scope is None:
                return _reply("rejected", reason="resource_history_not_settled")
            commands, plans = scope
            revision = self._setting(db, "revision", 0)
            selected = sorted(activities)
            token = digest(["delete_resource_history", profile, revision, selected, commands, plans])
            if confirmation is None:
                return _reply("known", {"activity_ids": selected, "receipts": len(commands),
                    "joint_plans": len(plans), "revision": revision, "confirmation": token,
                    "retire_unsubmitted_ids": True})
            if type(confirmation) is not str or confirmation != token:
                return _reply("rejected", reason="resource_history_confirmation_required")
            self._advance_prefix(db)
            resource_history.delete(db, activities, commands, plans)
            self._set(db, "event_floor", revision)
            self._event(db, "resource_history_deleted")
            return _reply("known", {"deleted": len(activities), "receipts": len(commands),
                                    "operation_prefix": self._setting(db, "operation_prefix")})

    def revision(self):
        """Read the monotonic ledger binding used by lifecycle commit re-checks."""
        with self._database() as db:
            return self._setting(db, "revision", 0)

    @staticmethod
    def _grant_scope(visible_members):
        if visible_members is None:
            return "", ()
        return " WHERE member_id IN (SELECT value FROM json_each(?))", (canonical(sorted(visible_members)),)

    def activity_window(self, *, start, limit, target, visible_members=None):
        """Read original grants in recovery order without loading all settled history."""
        with self._database() as db:
            scope, args = self._grant_scope(visible_members)
            if target:
                scope += (" AND " if scope else " WHERE ") + "operation_id=?"
                args += (target,)
            total = db.execute("SELECT count(*) FROM grants" + scope, args).fetchone()[0]
            rows = db.execute("SELECT data FROM grants" + scope +
                              " ORDER BY state IN ('held','unknown') DESC,state='ended',rowid DESC LIMIT ? OFFSET ?",
                              (*args, limit, start))
            return [json.loads(row[0]) for row in rows], total, self._setting(db, "revision", 0)

    def snapshot(self, member_id=None, *, visible_members=None):
        """Read authoritative local observations without inference or provider I/O."""
        if member_id is not None:
            _identifier(member_id)
        with self._database() as db:
            scope, arguments = self._grant_scope(visible_members)
            query = "SELECT data FROM grants" + scope
            if member_id is not None:
                query += (" AND " if scope else " WHERE ") + "member_id=?"
                arguments += (member_id,)
            activities = [json.loads(row[0]) for row in db.execute(
                query + " ORDER BY state IN ('held','unknown') DESC,state='ended',rowid DESC LIMIT 128", arguments)]
            total = db.execute(query.replace("SELECT data", "SELECT COUNT(*)"), arguments).fetchone()[0]
            references = {(item["account_ref"], item.get("route_id")) for item in activities if item["state"] != "ended"}
            observations = [{"account_ref": row[0], "route_id": row[1] or None, **json.loads(row[2])}
                for row in db.execute("SELECT account_ref,route_id,data FROM observations ORDER BY account_ref,route_id")
                if member_id is None or (row[0], row[1] or None) in references]
            observations = [dict(self._dated(item), admission_reason=self.provider_reason(item))
                            for item in observations]
            return {"revision": self._setting(db, "revision", 0), "supply": self._setting(db, "supply"),
                "operation_prefix": self._setting(db, "operation_prefix", ""),
                "occupancy": {"workers": db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0],
                    "account_owners": db.execute("SELECT COUNT(*) FROM grants WHERE state!='ended' "
                                                 "AND account_ref!=''").fetchone()[0],
                    "unresolved": db.execute("SELECT COUNT(*) FROM grants WHERE state IN ('held','unknown')").fetchone()[0]},
                "activities": activities, "observations": observations,
                "snapshot_truncated": {"activities": {"available": total, "returned": len(activities)}} if total > len(activities) else {},
                "limits": {"turn_elapsed_seconds": None, "model_request_count": None},
                "decision": self._setting(db, "decision", {"state": "not_connected",
                    "reason": "no_allocation_observation", "observed_at_ns": None}),
                "ledger_storage": {"limit_bytes": None, "admission_bytes": None,
                    **self._storage_headroom(db, detailed=True)},
                "hardware_reservation": "not_enforced_by_ledger",
                "birth_commits": db.execute("SELECT COUNT(*) FROM birth_commits").fetchone()[0],
                "birth_admission_priority": (self._birth_priorities(db)
                    if member_id is None and visible_members is None else []),
                "admission_frozen": self._setting(db, "host_admission_frozen", False),
                "admission_freeze_reason": self._setting(db, "host_admission_freeze_reason"),
                "retained_storage": self._retained_view(db)}

    @staticmethod
    def _requests(requests):
        if type(requests) is not list or not 1 <= len(requests) <= 128:
            raise ValueError("One to 128 authorized opportunities are required")
        result, members, operations = [], set(), set()
        for request in requests:
            if type(request) is not dict or request.get("demand_hash") is not None and (
                    type(request["demand_hash"]) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", request["demand_hash"]) is None):
                raise ValueError("Invalid authorized opportunity")
            if request.get("admission") == "api_key":
                if (set(request) - {"member_id", "operation_id", "demand_hash", "connection_id", "admission"}
                        or not {"member_id", "operation_id", "connection_id", "admission"} <= set(request)
                        or type(request["connection_id"]) is not str
                        or not 1 <= len(request["connection_id"]) <= 64):
                    raise ValueError("Invalid authorized opportunity")
            elif (not {"member_id", "account_ref", "operation_id", "binding_version"} <= set(request)
                    or set(request) - {"member_id", "account_ref", "operation_id", "binding_version", "demand_hash", "route_id"}
                    or not _integer(request["binding_version"])):
                raise ValueError("Invalid authorized opportunity")
            else:
                _account(request["account_ref"])
                if request.get("route_id") is not None:
                    _identifier(request["route_id"])
            _identifier(request["member_id"])
            _identifier(request["operation_id"])
            if request["member_id"] in members or request["operation_id"] in operations:
                raise ValueError("Duplicate authorized opportunity")
            members.add(request["member_id"])
            operations.add(request["operation_id"])
            result.append(dict(request))
        return result

    @staticmethod
    def _rotation(db, eligible):
        return {item["member_id"]: row for item in eligible
                if (row := db.execute("SELECT * FROM rotation WHERE member_id=?",
                                      (item["member_id"],)).fetchone()) is not None}

    @staticmethod
    def _protected(row):
        return row is not None and row["bypasses"] + row["deferrals"] >= 3

    @classmethod
    def _priority(cls, row, item):
        # Age breaks ties between protected members. Else rotate the small
        # presentation window even when nobody was admitted last round.
        protected = cls._protected(row)
        rank = 0 if row is None else (row["waiting_since"] if protected
                                      else max(row["last_review"], row["last_granted"]))
        return (not protected, rank, row["last_granted"] if row else 0,
                row["waiting_since"] if row and row["waiting_since"] else item.get("created_at_ns", 0),
                item["member_id"])

    def autonomy_batch(self, candidates, *, waiting=()):
        """Retain queue position while a shared worker or account is in use.

        Waiting members neither enter this round nor receive a bypass for it.
        A changed rule or actual loss of eligibility still ends the old wait.
        """
        pool = {c["member_id"]: c for c in (*candidates, *waiting)}
        with self._database(write=True) as db:
            rotation = {}
            for row in db.execute("SELECT * FROM rotation WHERE policy_version>0").fetchall():
                member = row["member_id"]
                candidate = pool.get(member)
                if candidate and candidate["policy_version"] == row["policy_version"]:
                    rotation[member] = row
                else:
                    # A later opportunity cannot inherit a lapsed entitlement.
                    db.execute("UPDATE rotation SET policy_version=0,waiting_since=0,deferrals=0,"
                               "bypasses=0,retry_ns=0,recheck=0 WHERE member_id=?", (member,))
            # Give the *full* pool a persistent arrival order, including members
            # outside this transport batch. Later projections omit source times.
            arriving = sorted((c for member, c in pool.items() if member not in rotation),
                              key=lambda c: (c.get("created_at_ns", 0), c["member_id"]))
            if arriving:
                tail = db.execute("SELECT coalesce(max(waiting_since),0) FROM rotation").fetchone()[0]
                for place, candidate in enumerate(arriving, tail + 1):
                    member = candidate["member_id"]
                    db.execute("""INSERT INTO rotation(member_id,last_granted,policy_version,waiting_since)
                        VALUES (?,0,?,?) ON CONFLICT(member_id) DO UPDATE SET
                        policy_version=excluded.policy_version,waiting_since=excluded.waiting_since,
                        bypasses=0,deferrals=0,retry_ns=0,recheck=0""",
                        (member, candidate["policy_version"], place))
                    rotation[member] = db.execute("SELECT * FROM rotation WHERE member_id=?", (member,)).fetchone()
            now = self._clock()
            ready = [item for item in candidates if rotation[item["member_id"]]["retry_ns"] <= now]
            ready.sort(key=lambda item: self._priority(rotation.get(item["member_id"]), item))
            return ready[:128]

    def next_review(self, member, version):
        with self._database() as db:
            row = db.execute("SELECT retry_ns,recheck FROM rotation WHERE member_id=? AND policy_version=?",
                             (member, version)).fetchone()
            if row and row[0] > self._clock():
                return row[0], "allocation_authority_changed" if row[1] else "selection_deferred"
            return None

    def _record_round(self, db, preview, chosen, policy_versions):
        revision = preview["snapshot_revision"] + 1
        reviewed = {item["member_id"] for item in preview["eligible"]}
        for item in preview["opportunities"]:
            member = item["member_id"]
            if chosen and member == chosen["member_id"]:
                continue  # The grant itself already cleared the waiting record.
            offered = member in reviewed
            version = policy_versions.get(member, 0)
            retry = self._clock() + 30_000_000_000 if offered and chosen is None and version else 0
            db.execute("""INSERT INTO rotation(member_id,last_granted,bypasses,waiting_since,last_review,
                deferrals,policy_version,retry_ns) VALUES (?,0,?,?,?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET
                policy_version=excluded.policy_version,retry_ns=excluded.retry_ns,recheck=0,
                waiting_since=CASE WHEN waiting_since=0 THEN excluded.waiting_since ELSE waiting_since END,
                bypasses=bypasses+excluded.bypasses, last_review=max(last_review,excluded.last_review),
                deferrals=deferrals+excluded.deferrals""",
                (member, int(chosen is not None), revision, revision if offered else 0,
                 int(offered and chosen is None), version, retry))

    def _preview(self, db, requests, *, continuing=False):
        eligible, excluded = [], []
        blocked = self._admission_block(db)
        capacity = None if blocked else self._worker_reason(db)
        for request in requests:
            if blocked is not None:
                reason = blocked
            elif not continuing and self._retired(db, request["operation_id"]):
                reason = "operation_retired"
            elif request.get("admission") == "api_key":
                reason = self._local_capacity_reason(db, request["member_id"], worker_reason=capacity)
            else:
                reason = self._admission_reason(db, request["member_id"], request["account_ref"],
                                                request.get("route_id"), worker_reason=capacity)
            if reason is None and db.execute("""SELECT 1 FROM receipt_history WHERE operation_id=?
                    UNION ALL SELECT 1 FROM joint_plans WHERE operation_id=?""",
                    (request["operation_id"], request["operation_id"])).fetchone():
                reason = "original_operation_has_receipt"
            if reason is None:
                eligible.append(request)
            else:
                excluded.append({"member_id": request["member_id"], "reason": reason})
        rotation = self._rotation(db, eligible)
        eligible.sort(key=lambda item: self._priority(rotation.get(item["member_id"]), item))
        forced = bool(eligible and self._protected(rotation.get(eligible[0]["member_id"])))
        covered = eligible[:1 if forced else 7]
        candidates = [{"id": "admit_" + str(index),
                       "description": "Allocate one local worker to eligible opportunity " + str(index) + "."}
                      for index in range(len(covered))]
        if candidates:
            candidates.append({"id": "wait", "description": "Leave these opportunities unallocated."})
        return {"snapshot_revision": self._setting(db, "revision", 0), "policy_revision": "allocation-v2",
                "candidates": candidates, "baseline_candidate": "admit_0" if covered else None,
                "eligible": covered, "eligible_count": len(eligible), "excluded": excluded,
                "fairness_forced": forced, "opportunities": eligible}

    def preview(self, requests, *, pending=False):
        """Generate feasible candidates without model calls, grants, or queue custody."""
        requests = self._requests(requests)
        with self._database() as db:
            return self._preview(db, requests, continuing=pending)

    def supply_opportunity(self, connection_id):
        """Direct routes observe configured worker supply without an account."""
        with self._database() as db:
            supply = self._setting(db, "supply")
            revision = self._setting(db, "supply_revision", 0)
            if supply is None or not revision:
                return None
            facts = {key: supply[key] for key in ("worker_slots", "reserve_slots")}
            # Local supply has no provider TTL. A new configuration or a
            # route change invalidates it at the next source check.
            return {"kind": "resource", "source_id": digest(["direct", connection_id])[:32],
                    "version": digest(facts), "sequence": revision, "expires_ns": 2**63 - 1}

    def opportunity(self, account_ref, route_id):
        """Project authorization, route restriction and supply facts for autonomy.

        Allocation, dispatch and release events deliberately do not change this
        source. Refreshing an unchanged observation changes its dated validity,
        but not the version of the facts a member may choose to react to.
        """
        if account_ref is None:
            return None
        _account(account_ref)
        _identifier(route_id)
        with self._database() as db:
            row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                             (account_ref, route_id)).fetchone()
            supply = self._setting(db, "supply")
            if row is None or supply is None:
                return None
            observation = json.loads(row[0])
            availability = observation["availability"]
            if availability == "limited":
                availability = "available"
            facts = {"authorization": observation["authorization"], "availability": availability}
            facts["supply"] = {key: supply[key] for key in ("worker_slots", "reserve_slots")}
            return {"kind": "resource", "source_id": digest([account_ref, route_id])[:32],
                "version": digest(facts), "sequence": max(observation["revision"],
                    self._setting(db, "supply_revision", 0)),
                "expires_ns": self._expires(observation)}

    @staticmethod
    def _allocation_request(requests, request_hash):
        if request_hash is None:
            return {"action": "allocate", "requests": requests}
        if type(request_hash) is not str or re.fullmatch(r"[0-9a-f]{64}", request_hash) is None:
            raise ValueError("An original allocation request digest is required")
        return {"action": "allocate", "request_hash": request_hash}

    def allocation_lookup(self, operation_id, request_hash):
        """Read an original caller request before recomputing current feasibility."""
        _identifier(operation_id)
        if request_hash is None:
            raise ValueError("An original allocation request digest is required")
        request = self._allocation_request(None, request_hash)
        with self._database() as db:
            prior = self._prior(db, operation_id, request)
            return _reply("unknown", reason="operation_unknown") if prior is None else prior

    def allocate(self, requests, operation_id, *, commit_guard=None, request_hash=None, commit_claim=None,
                 policy_versions=None):
        """Select a future worker grant, then recheck current state before committing.

        The caller provides independently authorized autonomous opportunities;
        this method creates no queue and cannot revive failed human wakes.
        A trusted commit guard rechecks external authority and keeps its lock
        until the ledger transaction has committed. It is entered before the
        ledger writer, so callers can order their authority locks consistently.
        An optional claim callback runs only after current admission succeeds,
        inside the resource transaction and the caller's already held custody
        transaction. Failure rolls back both; it never consumes a waiting source.
        The optional digest identifies the original caller request independently
        of the derived account, binding and Habitat observations in candidates.
        """
        _identifier(operation_id)
        if commit_guard is not None and not callable(commit_guard):
            raise ValueError("An allocation commit guard must be callable")
        if commit_claim is not None and not callable(commit_claim):
            raise ValueError("An allocation claim callback must be callable")
        requests = self._requests(requests)
        if operation_id in {request["operation_id"] for request in requests}:
            raise ValueError("Allocation and activity operations must be distinct")
        request = self._allocation_request(requests, request_hash)
        with self._database() as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            # A persisted opportunity can survive a namespace change. Only
            # the original source lock plus a transactional claim authorizes it.
            continuing = commit_guard is not None and commit_claim is not None
            preview = self._preview(db, requests, continuing=continuing)
            consult_scheduler = len(preview["eligible"]) > 1 and self._decision_model is not None
            if consult_scheduler:
                retained = self._retained_capacity(db)
        selected = preview["baseline_candidate"]
        decision = {"state": "deterministic_fallback", "reason": "decision_model_not_configured",
                    "observed_at_ns": self._clock()}
        if len(preview["eligible"]) == 1:
            decision["reason"] = "single_feasible_candidate"
        if consult_scheduler:
            space = headroom(self.root)
            projection = {"worker_package": 1, "eligible_count": preview["eligible_count"],
                          "control_storage": {key: space[key] for key in ("alert", "admission_closed")},
                          "retained_storage": {key: retained[key] for key in ("alert", "pressure")},
                          "fairness_forced": preview["fairness_forced"],
                          "candidate_order": "persistent_member_rotation"}
            judgment = consult(self._decision_model, projection, preview["candidates"],
                purpose="resource_admission", snapshot_revision=str(preview["snapshot_revision"]),
                policy_revision=preview["policy_revision"])
            decision["reason"] = judgment["reason"]
            if judgment["status"] == "selected":
                selected = judgment["candidate_id"]
                decision["state"] = "model"
        with ExitStack() as guards:
            guards.enter_context(self._admission_gate.hold())
            chosen = (preview["eligible"][int(selected.removeprefix("admit_"))]
                      if selected is not None and selected != "wait" else None)
            authorized = (True if chosen is None or commit_guard is None else
                          guards.enter_context(commit_guard(dict(chosen))))
            # Authority locks precede the resource writer. They remain held
            # through commit, including when a concurrent admission changed the
            # snapshot while the decision model was running.
            db = guards.enter_context(self._database(write=True))
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            refused = self._admission_refusal(db, operation_id, request)
            if refused is not None:
                return refused
            if self._setting(db, "revision", 0) != preview["snapshot_revision"]:
                decision.update(state="blocked", reason="allocation_snapshot_changed")
                response = _reply("rejected", reason="allocation_snapshot_changed")
            elif selected is None:
                decision.update(state="blocked", reason="no_feasible_candidate")
                response = _reply("rejected", {"excluded": preview["excluded"]}, "no_feasible_candidate")
            elif selected == "wait":
                self._record_round(db, preview, None, policy_versions or {})
                response = _reply("known", {"grant": None, "state": "deferred", "decision": decision})
            else:
                if authorized is True and chosen.get("admission") == "api_key":
                    result = self._admit_api_key(db, chosen["member_id"], chosen["operation_id"],
                        chosen.get("demand_hash"), chosen["connection_id"], "autonomous", continuing=continuing)
                elif authorized is True:
                    result = self._admit(db, chosen["member_id"], chosen["account_ref"],
                        chosen["operation_id"], chosen["binding_version"], "autonomous", chosen.get("demand_hash"),
                        chosen.get("route_id"), continuing=continuing)
                else:
                    # An invalid final authority must not monopolize the next
                    # review or earn protection for an ineligible choice.
                    if policy_versions and chosen["member_id"] in policy_versions:
                        db.execute("""UPDATE rotation SET retry_ns=?,recheck=1,bypasses=0,deferrals=0,
                            last_review=?,waiting_since=(SELECT max(waiting_since)+1 FROM rotation)
                            WHERE member_id=? AND policy_version=?""",
                            (self._clock() + 30_000_000_000, preview["snapshot_revision"] + 1,
                             chosen["member_id"], policy_versions[chosen["member_id"]]))
                    result = _reply("rejected", reason="allocation_authority_changed")
                if result["status"] == "known":
                    if commit_claim is not None and commit_claim(dict(chosen)) is not True:
                        raise PermissionError("Autonomous claim was not committed")
                    self._record_round(db, preview, chosen, policy_versions or {})
                    response = _reply("known", {"grant": result["result"], "state": "admitted", "decision": decision})
                else:
                    decision.update(state="blocked", reason=result["reason"])
                    response = result
            self._set(db, "decision", decision)
            self._event(db, "allocation_decided", operation_id=operation_id)
            if request_hash is not None:
                response["result"] = {**(response["result"] or {}), "request_hash": request_hash}
            return self._record(db, operation_id, request, response)

    def allocate_joint(self, requests, operation_id, *, dispatch):
        """Commit and dispatch each member independently without global rollback."""
        _identifier(operation_id)
        if not callable(dispatch):
            raise ValueError("A joint dispatch callback is required")
        requests = self._requests(requests)
        if operation_id in {request["operation_id"] for request in requests}:
            raise ValueError("Joint and activity operations must be distinct")
        request = {"action": "allocate_joint", "requests": requests}
        fingerprint = digest(request)
        pending = []
        with self._admission_gate.hold():
            with self._database(write=True) as db:
                row = db.execute("SELECT * FROM joint_plans WHERE operation_id=?", (operation_id,)).fetchone()
                if row is not None:
                    if row["fingerprint"] != fingerprint:
                        return _reply("rejected", reason="operation_conflict")
                    saved = json.loads(row["response"])
                    return saved
                prior = self._prior(db, operation_id, request)
                if prior is not None:
                    return prior
                refused = self._admission_refusal(db, operation_id, request)
                if refused is not None:
                    return refused
                interrupted = _reply("unknown", {"state": "dispatching",
                                     "operation_ids": [item["operation_id"] for item in requests]},
                                     "joint_dispatch_reconciliation_required")
                db.execute("INSERT INTO joint_plans VALUES (?,?,?,1)", (
                    operation_id, fingerprint, canonical(interrupted),
                ))
            outcomes = []
            for request in requests:
                with self._database(write=True) as db:
                    existing = self._grant(db, request["operation_id"])
                    if request.get("admission") == "api_key":
                        allocated = self._admit_api_key(
                            db, request["member_id"], request["operation_id"],
                            request.get("demand_hash"), request["connection_id"], "autonomous",
                        )
                    else:
                        allocated = self._admit(
                            db, request["member_id"], request["account_ref"], request["operation_id"],
                            request["binding_version"], "autonomous", request.get("demand_hash"),
                            request.get("route_id"),
                        )
                    if allocated["status"] == "known" and existing is None:
                        pending.append((request, dict(allocated["result"])))
                        outcomes.append({"member_id": request["member_id"],
                                         "operation_id": request["operation_id"],
                                         "state": "reserved"})
                    elif allocated["status"] == "known":
                        outcomes.append({"member_id": request["member_id"],
                                         "operation_id": request["operation_id"],
                                         "state": existing["state"]})
                    else:
                        outcomes.append({"member_id": request["member_id"],
                                         "operation_id": request["operation_id"],
                                         "state": "rejected", "reason": allocated["reason"]})
        by_operation = {item["operation_id"]: item for item in outcomes}
        for request, grant in pending:
            try:
                observed = dispatch(dict(grant))
            except Exception:
                observed = "unknown"
            if observed not in {"known", "unknown", "rejected"}:
                observed = "unknown"
            if observed == "unknown":
                settled = self.finish(request["operation_id"], "unknown", "joint_dispatch_unconfirmed")
                grant = settled.get("result") or grant
            elif observed == "rejected":
                settled = self.finish(request["operation_id"], "ended", "joint_dispatch_refused",
                                      worker_quiescent=True)
                grant = settled.get("result") or grant
            by_operation[request["operation_id"]].update({
                "state": "unknown" if observed == "unknown" else grant["state"],
                "reason": grant.get("reason"),
            })
        response = _reply("known", {"operation_id": operation_id, "outcomes": outcomes})
        with self._database(write=True) as db:
            db.execute("UPDATE joint_plans SET response=?,pending=0 WHERE operation_id=?",
                       (canonical(response), operation_id))
        return response

    def events(self, cursor=0, *, member_id=None, authorized_routes=()):
        if not _integer(cursor):
            raise ValueError("Invalid resource event cursor")
        if member_id is not None:
            _identifier(member_id)
        try:
            routes = set(authorized_routes)
        except (TypeError, ValueError):
            raise ValueError("Invalid authorized resource routes") from None
        if len(routes) > 128:
            raise ValueError("Too many authorized resource routes")
        for route in routes:
            if type(route) is not tuple or len(route) != 2:
                raise ValueError("Invalid authorized resource route")
            _account(route[0])
            if route[1] is not None:
                _identifier(route[1])
        with self._database() as db:
            revision = self._setting(db, "revision", 0)
            if cursor > revision:
                return _reply("rejected", reason="resource_cursor_invalid")
            oldest = max(self._setting(db, "event_floor", 0), revision - _EVENTS)
            if cursor < oldest:
                return _reply("rejected", {"revision": revision}, "resource_cursor_expired")
            references = set(routes)
            if member_id is not None:
                references.update((value["account_ref"], value.get("route_id")) for value in (
                    json.loads(row[0]) for row in db.execute(
                        "SELECT data FROM grants WHERE member_id=? AND state!='ended'", (member_id,))))
            items = []
            limit = 64 if member_id is not None else 256
            rows = db.execute("SELECT * FROM events WHERE sequence>? ORDER BY sequence LIMIT ?", (cursor, limit)).fetchall()
            for row in rows:
                value = json.loads(row["data"])
                if (member_id is None or row["member_id"] == member_id or row["member_id"] is None
                        and (row["account_ref"] is None and value["kind"] in {
                            "supply_changed", "resource_ledger_admission_closed"}
                            or (row["account_ref"], value.get("route_id")) in references)):
                    items.append(value)
            next_cursor = rows[-1]["sequence"] if rows else cursor
            return _reply("known", {"events": items, "cursor": next_cursor, "revision": revision,
                                    "more": next_cursor < revision})
