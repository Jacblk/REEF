"""Finite local accounting and durable whole-turn account ownership.

Core supplies authorized observations. The ledger does not probe a provider,
estimate a subscription balance, reserve operating-system memory, or execute a
selected allocation. SQLite transactions are the final admission ordering point.
"""

from contextlib import contextmanager, ExitStack
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

from reef._foundation import canonical, digest, safe_directory


_BYTES = 16 * 1024 * 1024
_ADMISSION_BYTES = 12 * 1024 * 1024
_EVENTS = 2048
_ID = re.compile(r"[0-9a-f]{32}\Z")
_ACCOUNT = re.compile(r"openai:[0-9a-f]{64}\Z")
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


class CoreResources:
    """Private Core accounting; caller authorization remains Core's responsibility."""

    def __init__(self, root, *, decision_model=None, clock=time.time_ns):
        self.root = safe_directory(root) / "resources"
        self.root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(self.root)
        _private(self.root, directory=True)
        self.path = self.root / "ledger.sqlite3"
        self._clock, self._decision_model = clock, decision_model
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

    @contextmanager
    def _database(self, *, write=False):
        _private(self.root, directory=True)
        _private(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            path = Path(str(self.path) + suffix)
            try:
                _private(path)
            except FileNotFoundError:
                pass
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA synchronous=FULL")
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

    @staticmethod
    def _setting(db, key, default=None):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    @staticmethod
    def _set(db, key, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, canonical(value)))

    @staticmethod
    def _occupied_bytes(db):
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        return (pages - free) * db.execute("PRAGMA page_size").fetchone()[0]

    def _admission_open(self, db):
        if self._setting(db, "admission_closed", False):
            return False
        if self._occupied_bytes(db) >= _ADMISSION_BYTES:
            # This latch is deliberately not reset by later page reuse. A failed
            # human wake must not become eligible when storage pressure changes.
            # Existing effects keep a separate finite stopping/recovery reserve.
            self._set(db, "admission_closed", True)
            self._event(db, "resource_ledger_admission_closed")
            return False
        return True

    def _event(self, db, kind, *, member_id=None, account_ref=None, operation_id=None, route_id=None):
        revision = self._setting(db, "revision", 0) + 1
        self._set(db, "revision", revision)
        data = {"revision": revision, "kind": kind, "at_ns": self._clock(),
                "member_id": member_id, "account_ref": account_ref, "operation_id": operation_id,
                "route_id": route_id}
        db.execute("INSERT INTO events VALUES (?,?,?,?)",
                   (revision, member_id, account_ref, canonical(data)))
        db.execute("DELETE FROM events WHERE sequence<=?", (revision - _EVENTS,))
        return revision

    @staticmethod
    def _prior(db, operation_id, request):
        row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != digest(request):
            return _reply("rejected", reason="operation_conflict")
        return json.loads(row["response"])

    @staticmethod
    def _record(db, operation_id, request, response):
        db.execute("INSERT INTO receipts VALUES (?,?,?)",
                   (operation_id, digest(request), canonical(response)))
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

    def configure(self, supply, operation_id):
        """Save measured/trusted worker capacity, not a provider request limit."""
        _identifier(operation_id)
        if (type(supply) is not dict or set(supply) != {
                "worker_slots", "reserve_slots", "source", "observed_at_ns"}
                or not _integer(supply["worker_slots"], 1, 128)
                or not _integer(supply["reserve_slots"], 0, supply["worker_slots"])
                or type(supply["source"]) is not str or not 1 <= len(supply["source"]) <= 80
                or not supply["source"].isprintable()
                or not _integer(supply["observed_at_ns"], 1, self._clock())):
            raise ValueError("A finite, dated authorized worker supply is required")
        request = {"action": "configure", "supply": supply}
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            if not self._admission_open(db):
                return _reply("rejected", reason="resource_ledger_capacity")
            occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
            if supply["worker_slots"] - supply["reserve_slots"] < occupied:
                response = _reply("rejected", reason="capacity_committed")
            else:
                self._set(db, "supply", supply)
                revision = self._event(db, "supply_changed", operation_id=operation_id)
                self._set(db, "supply_revision", revision)
                response = _reply("known", {"supply": supply, "revision": revision})
            return self._record(db, operation_id, request, response)

    def observe(self, account_ref, observation, operation_id, *, route_id=None):
        """Ingest trusted route evidence; ordinary clients cannot certify eligibility."""
        _account(account_ref)
        _identifier(operation_id)
        if route_id is not None:
            _identifier(route_id)
        fields = {"source", "observed_at_ns", "valid_for_seconds", "authorization",
                  "availability", "included_only", "experiment"}
        if (type(observation) is not dict or set(observation) != fields
                or type(observation["source"]) is not str or not 1 <= len(observation["source"]) <= 80
                or not observation["source"].isprintable()
                or not _integer(observation["observed_at_ns"], 1, self._clock())
                or type(observation["valid_for_seconds"]) not in (int, float)
                or not math.isfinite(observation["valid_for_seconds"])
                or not .1 <= observation["valid_for_seconds"] <= 3600
                or observation["authorization"] not in {"authorized", "required", "unknown"}
                or observation["availability"] not in {"available", "limited", "unknown", "restricted"}
                or observation["included_only"] not in {"verified", "unverified"}):
            raise ValueError("Invalid dated provider observation")
        experiment = observation["experiment"]
        if (type(experiment) is not dict or set(experiment) != {
                "configured_fraction", "enforcement", "measured_fraction"}
                or experiment["enforcement"] not in {"verified", "unverified"}):
            raise ValueError("Invalid experiment observation")
        for field in ("configured_fraction", "measured_fraction"):
            value = experiment[field]
            if value is not None and (type(value) not in (int, float)
                    or not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError("Invalid experiment fraction")
        request = {"action": "observe", "account_ref": account_ref, "route_id": route_id, "observation": observation}
        with self._database(write=True) as db:
            prior = self._prior(db, operation_id, request)
            if prior is not None:
                return prior
            if not self._admission_open(db):
                return _reply("rejected", reason="resource_ledger_capacity")
            row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                             (account_ref, route_id or "")).fetchone()
            previous = None if row is None else json.loads(row[0])
            if row is None and db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] >= 128:
                response = _reply("rejected", reason="observation_capacity")
            elif previous is not None and max(previous["observed_at_ns"],
                    previous.get("feedback", {}).get("observed_at_ns", 0)) > observation["observed_at_ns"]:
                response = _reply("rejected", reason="observation_stale")
            else:
                revision = self._event(db, "provider_observation_changed", account_ref=account_ref,
                                       operation_id=operation_id, route_id=route_id)
                saved = dict(observation, revision=revision)
                db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?)",
                           (account_ref, route_id or "", canonical(saved)))
                response = _reply("known", {"account_ref": account_ref, "route_id": route_id, "observation": saved})
            return self._record(db, operation_id, request, response)

    def _provider_reason(self, db, account_ref, route_id=None):
        row = db.execute("SELECT data FROM observations WHERE account_ref=? AND route_id=?",
                         (account_ref, route_id or "")).fetchone()
        if row is None:
            return "provider_availability_unknown"
        value = json.loads(row[0])
        if self._clock() >= value["observed_at_ns"] + int(value["valid_for_seconds"] * 1_000_000_000):
            return "provider_observation_expired"
        if value["authorization"] != "authorized":
            return "auth_required" if value["authorization"] == "required" else "authorization_unknown"
        if value["availability"] != "available":
            return {"limited": "no_allowance", "restricted": "provider_restricted"}.get(
                value["availability"], "provider_availability_unknown")
        if value["included_only"] != "verified":
            return "included_only_unverified"
        experiment = value["experiment"]
        fraction = experiment["configured_fraction"]
        if fraction is not None:
            if experiment["enforcement"] != "verified":
                return "experiment_enforcement_unverified"
            if experiment["measured_fraction"] is not None and experiment["measured_fraction"] >= fraction:
                return "no_allowance"
        return None

    def _local_capacity_reason(self, db, member_id):
        """Host worker capacity only. No account, quota, or provider observation."""
        if self._setting(db, "admission_closed", False):
            return "resource_ledger_capacity"
        if db.execute("SELECT 1 FROM grants WHERE member_id=? AND state!='ended'", (member_id,)).fetchone():
            return "member_busy"
        supply = self._setting(db, "supply")
        if supply is None:
            return "resource_supply_unconfigured"
        occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
        if occupied >= supply["worker_slots"] - supply["reserve_slots"]:
            return "local_capacity_busy"
        return None

    def _admission_reason(self, db, member_id, account_ref, route_id=None):
        if self._setting(db, "admission_closed", False):
            return "resource_ledger_capacity"
        if type(account_ref) is not str or not _ACCOUNT.fullmatch(account_ref):
            return "account_identity_unverified"
        if db.execute("SELECT 1 FROM grants WHERE member_id=? AND state!='ended'", (member_id,)).fetchone():
            return "member_busy"
        if db.execute("SELECT 1 FROM grants WHERE account_ref=? AND state!='ended'", (account_ref,)).fetchone():
            return "account_busy"
        reason = self._provider_reason(db, account_ref, route_id)
        if reason is not None:
            return reason
        supply = self._setting(db, "supply")
        if supply is None:
            return "resource_supply_unconfigured"
        occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
        if occupied >= supply["worker_slots"] - supply["reserve_slots"]:
            return "local_capacity_busy"
        return None

    def _admit(self, db, member_id, account_ref, operation_id, binding_version, request_kind, demand_hash=None, route_id=None):
        request = {"action": "admit", "member_id": member_id, "account_ref": account_ref,
                   "binding_version": binding_version, "request_kind": request_kind, "demand_hash": demand_hash,
                   "route_id": route_id}
        prior = self._prior(db, operation_id, request)
        if prior is not None:
            return prior
        if not self._admission_open(db):
            return _reply("rejected", reason="resource_ledger_capacity")
        reason = self._admission_reason(db, member_id, account_ref, route_id)
        if reason is not None:
            return self._record(db, operation_id, request, _reply("rejected", reason=reason))
        now = self._clock()
        grant = {"operation_id": operation_id, "member_id": member_id, "account_ref": account_ref,
            "binding_version": binding_version, "turn_id": None, "state": "active", "worker": True,
            "execution_id": None, "demand_hash": demand_hash, "request_kind": request_kind, "route_id": route_id,
            "stop_state": "none", "reason": None, "created_at_ns": now, "updated_at_ns": now}
        self._save_grant(db, grant)
        revision = self._event(db, "activity_admitted", member_id=member_id,
                               account_ref=account_ref, operation_id=operation_id)
        db.execute("INSERT OR REPLACE INTO rotation VALUES (?,?,0)", (member_id, revision))
        return self._record(db, operation_id, request, _reply("known", grant))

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
            if row is None and db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] >= 128:
                return _reply("rejected", reason="observation_capacity")
            value = json.loads(row[0]) if row is not None else {
                "source": "provider_response", "observed_at_ns": self._clock(), "valid_for_seconds": 60,
                "authorization": "unknown", "availability": "unknown", "included_only": "unverified",
                "experiment": {"configured_fraction": None, "enforcement": "unverified", "measured_fraction": None}}
            if code in {"usage_limit", "usage_limit_reached", "usage_limit_exceeded",
                        "subscription_sharing_usage_limit_exceeded"}:
                value["availability"] = "limited"
            elif code in {"invalid_token", "token_expired", "invalid_grant", "authentication_error",
                          "unauthorized", "subscription_sharing_invalid_user"} or http_status == 401:
                value["authorization"] = "required"
            elif code in {"model_not_found", "model_not_allowed", "permission_denied",
                          "subscription_sharing_user_not_eligible", "chatpass_v2_scope_not_authorized"} or http_status == 403:
                if value["availability"] != "limited":
                    value["availability"] = "restricted"
            elif value["availability"] == "available":
                value["availability"] = "unknown"
            value["feedback"] = feedback
            value["revision"] = self._event(db, "provider_feedback", account_ref=account_ref, route_id=route_id)
            db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?)", (account_ref, route_id or "", canonical(value)))
            return _reply("known", {"account_ref": account_ref, "route_id": route_id, "observation": value})

    def admit(self, member_id, account_ref, operation_id, *, binding_version, request_kind="human", demand_hash=None, route_id=None):
        """Atomically reserve one worker and account for an original member turn."""
        _identifier(member_id)
        _identifier(operation_id)
        if route_id is not None:
            _identifier(route_id)
        if (not _integer(binding_version) or request_kind not in {"human", "autonomous"}
                or demand_hash is not None and (type(demand_hash) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", demand_hash) is None)):
            raise ValueError("Invalid activity admission")
        with self._database(write=True) as db:
            return self._admit(db, member_id, account_ref, operation_id, binding_version, request_kind, demand_hash, route_id)

    def _admit_api_key(self, db, member_id, operation_id, demand_hash, connection_id, request_kind):
        request = {"action": "admit_api_key", "member_id": member_id, "connection_id": connection_id,
                   "request_kind": request_kind, "demand_hash": demand_hash}
        prior = self._prior(db, operation_id, request)
        if prior is not None:
            return prior
        if not self._admission_open(db):
            return _reply("rejected", reason="resource_ledger_capacity")
        reason = self._local_capacity_reason(db, member_id)
        if reason is not None:
            return self._record(db, operation_id, request, _reply("rejected", reason=reason))
        now = self._clock()
        grant = {"operation_id": operation_id, "member_id": member_id, "account_ref": "",
            "binding_version": 0, "turn_id": None, "state": "active", "worker": True,
            "execution_id": None, "demand_hash": demand_hash, "request_kind": request_kind,
            "route_id": None, "admission": "api_key", "connection_id": connection_id,
            "stop_state": "none", "reason": None, "created_at_ns": now, "updated_at_ns": now}
        self._save_grant(db, grant)
        revision = self._event(db, "activity_admitted", member_id=member_id, operation_id=operation_id)
        db.execute("INSERT OR REPLACE INTO rotation VALUES (?,?,0)", (member_id, revision))
        return self._record(db, operation_id, request, _reply("known", grant))

    def admit_api_key(self, member_id, operation_id, *, connection_id, demand_hash=None, request_kind="human"):
        """Reserve one local worker for an API-key turn, without a subscription account."""
        _identifier(member_id)
        _identifier(operation_id)
        if (type(connection_id) is not str or not 1 <= len(connection_id) <= 64
                or connection_id != connection_id.strip() or not connection_id.isprintable()
                or request_kind not in {"human", "autonomous"}
                or demand_hash is not None and (type(demand_hash) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", demand_hash) is None)):
            raise ValueError("Invalid API-key activity admission")
        with self._database(write=True) as db:
            return self._admit_api_key(db, member_id, operation_id, demand_hash, connection_id, request_kind)

    def begin(self, operation_id, execution_id):
        """Claim an admitted turn once; a new process cannot replay an old claim."""
        _identifier(operation_id)
        _identifier(execution_id)
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            reason = None if grant is not None and grant.get("recovering") and grant["worker"] else self._check(db, grant)
            if reason is not None:
                return _reply("rejected", reason=reason)
            if grant.get("execution_id") not in {None, execution_id}:
                grant.update(state="unknown", reason="original_execution_unconfirmed", updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "execution_unconfirmed", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
                return _reply("unknown", grant, "original_execution_unconfirmed")
            if grant.get("execution_id") is None:
                grant.update(execution_id=execution_id, updated_at_ns=self._clock())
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

    def lookup(self, operation_id):
        _identifier(operation_id)
        with self._database() as db:
            grant = self._grant(db, operation_id)
            if grant is not None:
                return _reply("known", grant)
            row = db.execute("SELECT response FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
            return _reply("unknown", reason="operation_unknown") if row is None else json.loads(row[0])

    def owner(self, member_id):
        _identifier(member_id)
        with self._database() as db:
            row = db.execute("SELECT data FROM grants WHERE member_id=? AND state!='ended'",
                             (member_id,)).fetchone()
            return None if row is None else json.loads(row[0])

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
        if kind != "tool" and grant.get("admission") != "api_key":
            return self._provider_reason(db, grant["account_ref"], grant.get("route_id"))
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
            if not self._admission_open(db):
                return _reply("rejected", {"admitted": False}, "resource_ledger_capacity")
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

    def dispatches(self, operation_id):
        _identifier(operation_id)
        with self._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT dispatch_id,kind,state FROM dispatches WHERE operation_id=? ORDER BY rowid",
                (operation_id,))]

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

    def resume(self, operation_id, command_id):
        """Reacquire a worker for an original turn, restricting uncertainty to lookup."""
        _identifier(operation_id)
        _identifier(command_id)
        request = {"action": "resume", "target_operation_id": operation_id}
        with self._database(write=True) as db:
            prior = self._prior(db, command_id, request)
            if prior is not None:
                return prior
            grant = self._grant(db, operation_id)
            reason = None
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
            if reason is None and not recovering and grant.get("admission") != "api_key":
                reason = self._provider_reason(db, grant["account_ref"], grant.get("route_id"))
            if reason is None:
                supply = self._setting(db, "supply")
                occupied = db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0]
                if supply is None:
                    reason = "resource_supply_unconfigured"
                elif not grant["worker"] and occupied >= supply["worker_slots"] - supply["reserve_slots"]:
                    reason = "local_capacity_busy"
            if reason is not None:
                response = _reply("rejected", reason=reason)
            else:
                grant.update(state="active", worker=True, reason=None, recovering=recovering,
                             execution_id=None, updated_at_ns=self._clock())
                self._save_grant(db, grant)
                self._event(db, "activity_resumed", member_id=grant["member_id"],
                            account_ref=grant["account_ref"], operation_id=operation_id)
                response = _reply("known", grant)
            return self._record(db, command_id, request, response)

    def finish(self, operation_id, state, reason=None, *, worker_quiescent=False):
        """End only with reconciled effect evidence; held/unknown retain the account."""
        _identifier(operation_id)
        if type(worker_quiescent) is not bool or state not in _STATES - {"active"} or reason is not None and (
                type(reason) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", reason)):
            raise ValueError("Invalid activity outcome")
        with self._database(write=True) as db:
            grant = self._grant(db, operation_id)
            if grant is None:
                return _reply("unknown", reason="activity_unknown")
            if grant["state"] == "ended":
                return _reply("known", grant)
            unresolved = db.execute("SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                                    (operation_id,)).fetchone() is not None
            if state == "ended" and unresolved:
                state, reason = "unknown", "effects_unresolved"
            grant.update(state=state, worker=grant["worker"] and not worker_quiescent and state != "ended",
                         reason=reason, updated_at_ns=self._clock())
            if grant["stop_state"] != "none":
                grant["stop_state"] = "ended" if state == "ended" else "recovery_needed"
            self._save_grant(db, grant)
            self._event(db, "activity_" + state, member_id=grant["member_id"],
                        account_ref=grant["account_ref"], operation_id=operation_id)
            return _reply("known", grant)

    def snapshot(self, member_id=None):
        """Read authoritative local observations without inference or provider I/O."""
        if member_id is not None:
            _identifier(member_id)
        with self._database() as db:
            query, arguments = "SELECT data FROM grants", ()
            if member_id is not None:
                query, arguments = query + " WHERE member_id=?", (member_id,)
            activities = [json.loads(row[0]) for row in db.execute(
                query + " ORDER BY CASE WHEN state='ended' THEN 1 ELSE 0 END,rowid DESC LIMIT 128", arguments)]
            total = db.execute(query.replace("SELECT data", "SELECT COUNT(*)"), arguments).fetchone()[0]
            references = {(item["account_ref"], item.get("route_id")) for item in activities if item["state"] != "ended"}
            observations = [{"account_ref": row[0], "route_id": row[1] or None, **json.loads(row[2])}
                for row in db.execute("SELECT account_ref,route_id,data FROM observations ORDER BY account_ref,route_id")
                if member_id is None or (row[0], row[1] or None) in references]
            return {"revision": self._setting(db, "revision", 0), "supply": self._setting(db, "supply"),
                "occupancy": {"workers": db.execute("SELECT COUNT(*) FROM grants WHERE worker=1").fetchone()[0],
                    "account_owners": db.execute("SELECT COUNT(*) FROM grants WHERE state!='ended'").fetchone()[0],
                    "unresolved": db.execute("SELECT COUNT(*) FROM grants WHERE state IN ('held','unknown')").fetchone()[0]},
                "activities": activities, "observations": observations,
                "snapshot_truncated": {"activities": {"available": total, "returned": len(activities)}} if total > len(activities) else {},
                "limits": {"turn_elapsed_seconds": None, "model_request_count": None},
                "experiment_configuration": {"configured_fraction": .15, "enforcement": "unverified",
                    "scope": "selected_experiment_only", "account_ref": None},
                "decision": self._setting(db, "decision", {"state": "not_connected",
                    "reason": "no_allocation_observation", "observed_at_ns": None}),
                "ledger_storage": {"limit_bytes": _BYTES, "admission_bytes": _ADMISSION_BYTES,
                    "occupied_bytes": self._occupied_bytes(db),
                    "admission_closed": self._setting(db, "admission_closed", False)},
                "hardware_reservation": "not_enforced_by_ledger"}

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

    def _preview(self, db, requests):
        rotation = {row["member_id"]: (row["last_granted"], row["bypasses"])
                    for row in db.execute("SELECT * FROM rotation")}
        eligible, excluded = [], []
        for request in requests:
            if request.get("admission") == "api_key":
                reason = self._local_capacity_reason(db, request["member_id"])
            else:
                reason = self._admission_reason(db, request["member_id"], request["account_ref"], request.get("route_id"))
            if reason is None and db.execute("SELECT 1 FROM receipts WHERE operation_id=?",
                                             (request["operation_id"],)).fetchone():
                reason = "original_operation_has_receipt"
            if reason is None:
                eligible.append(request)
            else:
                excluded.append({"member_id": request["member_id"], "reason": reason})
        eligible.sort(key=lambda item: (rotation.get(item["member_id"], (0, 0))[0], item["member_id"]))
        overdue = [item for item in eligible if rotation.get(item["member_id"], (0, 0))[1] >= 3]
        covered = overdue[:1] if overdue else eligible[:7]
        candidates = [{"id": "admit_" + str(index),
                       "description": "Allocate one local worker to eligible opportunity " + str(index) + "."}
                      for index in range(len(covered))]
        if candidates:
            candidates.append({"id": "wait", "description": "Leave these opportunities unallocated."})
        return {"snapshot_revision": self._setting(db, "revision", 0), "policy_revision": "allocation-v1",
                "candidates": candidates, "baseline_candidate": "admit_0" if covered else None,
                "eligible": covered, "eligible_count": len(eligible), "excluded": excluded,
                "fairness_forced": bool(overdue), "opportunities": eligible}

    def preview(self, requests):
        """Generate feasible candidates without model calls, grants, or queue custody."""
        requests = self._requests(requests)
        with self._database() as db:
            return self._preview(db, requests)

    def opportunity(self, account_ref, route_id):
        """Project only allowance, authorization and supply facts for autonomy.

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
            facts = {key: observation[key] for key in
                     ("authorization", "availability", "included_only", "experiment")}
            facts["supply"] = {key: supply[key] for key in ("worker_slots", "reserve_slots")}
            return {"kind": "resource", "source_id": digest([account_ref, route_id])[:32],
                "version": digest(facts), "sequence": max(observation["revision"],
                    self._setting(db, "supply_revision", 0)),
                "expires_ns": observation["observed_at_ns"]
                    + int(observation["valid_for_seconds"] * 1_000_000_000)}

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

    def allocate(self, requests, operation_id, *, commit_guard=None, request_hash=None, commit_claim=None):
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
            preview = self._preview(db, requests)
        selected = preview["baseline_candidate"]
        decision = {"state": "deterministic_fallback", "reason": "decision_model_not_configured",
                    "observed_at_ns": self._clock()}
        if len(preview["eligible"]) == 1:
            decision["reason"] = "single_feasible_candidate"
        if len(preview["eligible"]) > 1 and self._decision_model is not None:
            projection = {"worker_package": 1, "eligible_count": preview["eligible_count"],
                          "fairness_forced": preview["fairness_forced"],
                          "candidate_order": "persistent_member_rotation"}
            try:
                judgment = self._decision_model.evaluate(projection, preview["candidates"],
                    purpose="resource_admission", snapshot_revision=str(preview["snapshot_revision"]),
                    policy_revision=preview["policy_revision"])
                reason = judgment.get("reason", "decision_abstained")
                if type(reason) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", reason):
                    reason = "decision_response_invalid"
                decision["reason"] = reason
                if judgment.get("status") == "selected" and judgment.get("candidate_id") in {
                        item["id"] for item in preview["candidates"]}:
                    selected = judgment["candidate_id"]
                    decision["state"] = "laya"
            except Exception:
                decision["reason"] = "decision_unavailable"
        with ExitStack() as guards:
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
            if not self._admission_open(db):
                return _reply("rejected", reason="resource_ledger_capacity")
            if self._setting(db, "revision", 0) != preview["snapshot_revision"]:
                decision.update(state="blocked", reason="allocation_snapshot_changed")
                response = _reply("rejected", reason="allocation_snapshot_changed")
            elif selected is None:
                decision.update(state="blocked", reason="no_feasible_candidate")
                response = _reply("rejected", {"excluded": preview["excluded"]}, "no_feasible_candidate")
            elif selected == "wait":
                response = _reply("known", {"grant": None, "state": "deferred", "decision": decision})
            else:
                if authorized is True and chosen.get("admission") == "api_key":
                    result = self._admit_api_key(db, chosen["member_id"], chosen["operation_id"],
                        chosen.get("demand_hash"), chosen["connection_id"], "autonomous")
                elif authorized is True:
                    result = self._admit(db, chosen["member_id"], chosen["account_ref"],
                        chosen["operation_id"], chosen["binding_version"], "autonomous", chosen.get("demand_hash"), chosen.get("route_id"))
                else:
                    result = _reply("rejected", reason="allocation_authority_changed")
                if result["status"] == "known":
                    if commit_claim is not None and commit_claim(dict(chosen)) is not True:
                        raise PermissionError("Autonomous claim was not committed")
                    for item in preview["opportunities"]:
                        if item["member_id"] != chosen["member_id"]:
                            db.execute("""INSERT INTO rotation VALUES (?,0,1) ON CONFLICT(member_id)
                                DO UPDATE SET bypasses=bypasses+1""", (item["member_id"],))
                    response = _reply("known", {"grant": result["result"], "state": "admitted", "decision": decision})
                else:
                    decision.update(state="blocked", reason=result["reason"])
                    response = result
            self._set(db, "decision", decision)
            self._event(db, "allocation_decided", operation_id=operation_id)
            if request_hash is not None:
                response["result"] = {**(response["result"] or {}), "request_hash": request_hash}
            return self._record(db, operation_id, request, response)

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
            oldest = max(0, revision - _EVENTS)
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
