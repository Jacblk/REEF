"""One B-adopted policy for an opportunity received while its Habitat is stopped.

MessageStore remains the authority for message bytes and sender receipts. This
ledger retains only their bound reference and one launch reservation. The guest
interface cannot claim or launch; trusted scheduler calls require fresh current
authority and observations. A consumed launch is never made retryable.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import UUID

from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy, validate_fields
from experiments.task_lifecycle.task_messaging import canonical, digest
from experiments.legacy.g4_cognition.trial_windows import live_boot


FORMAT = "reef-stopped-opportunity-policy-v1"
ID = Field(str, pattern="[0-9a-f]{32}")
HASH = Field(str, pattern="[0-9a-f]{64}")
SECOND = 1_000_000_000
KINDS = ("adoption", "queue", "claim", "launch", "completion", "revocation")


def _require(value, detail):
    if not value:
        raise ValueError(detail)


def _boot(value):
    _require(type(value) is str and str(UUID(value)) == value, "Invalid outer boot")


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, "Duplicate opportunity evidence field")
            result[key] = value
        return result
    _require(type(raw) is str and len(raw) <= 32768, "Oversized opportunity evidence")
    return json_copy(json.loads(raw, object_pairs_hook=unique), 32768)


def validate_policy(policy):
    fields = {"format": Field(str, choices=(FORMAT,)), "run_id": ID, "reef_boot": Field(str),
        "scope": Field(str, max_length=128), "task_id": ID, "fixture_sha256": HASH,
        "source_sha256": HASH, "identities": Field(dict),
        **{name: ID for name in ("request_operation", "arm_operation", "revoke_operation",
                                "claim_operation", "launch_operation")},
        "not_before_ns": Field(int, minimum=1), "expires_ns": Field(int, minimum=1),
        "retention_until_ns": Field(int, minimum=1), "wake_enabled": Field(bool),
        "delay_seconds": Field(int, minimum=5, maximum=600),
        "width_seconds": Field(int, minimum=5, maximum=180),
        "maximum_starts": Field(int, choices=(1,)), "sender": Field(str, choices=("A",)),
        "recipient": Field(str, choices=("B",)), "event_kind": Field(str, choices=("opportunity",))}
    validate_fields(fields, policy)
    _boot(policy["reef_boot"])
    _require(policy["scope"] == policy["run_id"] + ":" + policy["reef_boot"], "Policy scope differs")
    validate_fields({"A": Field(int, minimum=1), "B": Field(int, minimum=1)}, policy["identities"])
    _require(policy["identities"]["A"] != policy["identities"]["B"], "Policy identities overlap")
    ids = [policy[name] for name in ("run_id", "task_id", "request_operation", "arm_operation",
                                   "revoke_operation", "claim_operation", "launch_operation")]
    _require(len(set(ids)) == len(ids), "Policy operation identities overlap")
    _require(policy["not_before_ns"] < policy["expires_ns"] <= policy["retention_until_ns"]
             and policy["retention_until_ns"] - policy["not_before_ns"] <= 7 * 86400 * SECOND,
             "Policy validity or retention is unbounded")
    return json_copy(policy, 8192)


def build_policy(*, run_id, reef_boot, task_id, fixture_sha256, source_sha256, identities,
                 request_operation, arm_operation, revoke_operation, claim_operation,
                 launch_operation, not_before_ns, expires_ns, retention_until_ns,
                 wake_enabled=False, delay_seconds=5, width_seconds=30):
    """Build reviewable finite terms. Construction does not adopt or authorize them."""
    return validate_policy({"format": FORMAT, "run_id": run_id, "reef_boot": reef_boot,
        "scope": run_id + ":" + reef_boot, "task_id": task_id,
        "fixture_sha256": fixture_sha256, "source_sha256": source_sha256,
        "identities": identities, "request_operation": request_operation,
        "arm_operation": arm_operation, "revoke_operation": revoke_operation,
        "claim_operation": claim_operation, "launch_operation": launch_operation,
        "not_before_ns": not_before_ns, "expires_ns": expires_ns,
        "retention_until_ns": retention_until_ns, "wake_enabled": wake_enabled,
        "delay_seconds": delay_seconds, "width_seconds": width_seconds,
        "maximum_starts": 1, "sender": "A", "recipient": "B", "event_kind": "opportunity"})


def policy_hash(policy):
    return digest(validate_policy(policy))


class OpportunityLedger:
    """An explicitly provisioned append-only journal with one event of each kind."""

    @classmethod
    def provision(cls, path, policy, *, clock_ns=time.time_ns, monotonic_ns=time.monotonic_ns,
                  boot_id=live_boot):
        policy = validate_policy(policy)
        _require(policy["not_before_ns"] <= clock_ns() < policy["expires_ns"], "Policy is not current")
        actual = boot_id()
        _require(actual is None or actual == policy["reef_boot"], "Policy outer boot differs")
        path = Path(path).absolute()
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE binding (slot INTEGER PRIMARY KEY CHECK(slot=1), policy TEXT NOT NULL) STRICT")
            db.execute("INSERT INTO binding VALUES(1,?)", (canonical(policy),))
            db.execute("CREATE TABLE events (kind TEXT PRIMARY KEY CHECK(kind IN "
                       "('adoption','queue','claim','launch','completion','revocation')), value TEXT NOT NULL) STRICT")
            for table in ("binding", "events"):
                for action in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER forbid_{table}_{action.lower()} BEFORE {action} ON {table} "
                               "BEGIN SELECT RAISE(ABORT, 'Append-only opportunity evidence'); END")
        with path.open("r+b") as stream:
            os.fsync(stream.fileno())
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return cls(path, policy_hash(policy), clock_ns=clock_ns, monotonic_ns=monotonic_ns, boot_id=boot_id)

    def __init__(self, path, expected_policy_hash, *, clock_ns=time.time_ns,
                 monotonic_ns=time.monotonic_ns, boot_id=live_boot):
        HASH.validate(expected_policy_hash)
        self.path = Path(path).absolute()
        self.expected_policy_hash = expected_policy_hash
        self.clock_ns, self.monotonic_ns, self.boot_id = clock_ns, monotonic_ns, boot_id
        with closing(self._connect()) as db:
            self.policy = self._binding(db)
            self._events(db)

    def _connect(self, write=False):
        db = sqlite3.connect(self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=5)
        if write:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
        return db

    def _binding(self, db):
        rows = db.execute("SELECT slot,policy FROM binding").fetchall()
        _require(len(rows) == 1 and rows[0][0] == 1, "Missing opportunity binding")
        policy = validate_policy(_json(rows[0][1]))
        _require(policy_hash(policy) == self.expected_policy_hash, "Opportunity policy binding changed")
        actual = self.boot_id()
        _require(actual is None or actual == policy["reef_boot"], "Opportunity outer boot changed")
        return policy

    def _events(self, db):
        policy = self._binding(db)
        events = {kind: _json(raw) for kind, raw in db.execute("SELECT kind,value FROM events ORDER BY rowid")}
        _require(set(events) <= set(KINDS), "Unexpected opportunity evidence")
        for kind, row in events.items():
            _require(type(row) is dict and row.get("policy_sha256") == self.expected_policy_hash,
                     "Opportunity event binding changed")
            if kind == "adoption":
                validate_fields({"operation_id": ID, "policy_sha256": HASH, "guest_boot": Field(str),
                                 "uid": Field(int), "adopted_ns": Field(int)}, row)
                _boot(row["guest_boot"])
                _require(row["operation_id"] == policy["arm_operation"] and row["uid"] == policy["identities"]["B"],
                         "Policy adoption identity changed")
                _require(policy["not_before_ns"] <= row["adopted_ns"] < policy["expires_ns"]
                         and row["guest_boot"] != policy["reef_boot"], "Policy adoption time or guest differs")
            elif kind == "queue":
                validate_fields({"policy_sha256": HASH, "operation_id": ID, "receipt_id": ID,
                    "receipt_sha256": HASH, "queued_ns": Field(int), "observed_ns": Field(int),
                    "request_expires_ns": Field(int),
                    "observed_monotonic_ns": Field(int, minimum=0),
                    "due_monotonic_ns": Field(int), "expires_monotonic_ns": Field(int)}, row)
                _require(row["operation_id"] == policy["request_operation"], "Original request changed")
                due = row["observed_monotonic_ns"] + row["queued_ns"] + policy["delay_seconds"] * SECOND - row["observed_ns"]
                _require(policy["not_before_ns"] <= row["queued_ns"] <= row["observed_ns"] < policy["expires_ns"]
                         and row["queued_ns"] < row["request_expires_ns"]
                         and row["due_monotonic_ns"] == due
                         and row["expires_monotonic_ns"] == due + policy["width_seconds"] * SECOND,
                         "Original queue timing differs")
            elif kind == "claim":
                validate_fields({"policy_sha256": HASH, "operation_id": ID, "launch_id": ID,
                    "unit": Field(str), "receipt_id": ID, "receipt_sha256": HASH,
                    "claimed_ns": Field(int), "claimed_monotonic_ns": Field(int)}, row)
                _require(row["operation_id"] == policy["claim_operation"]
                         and row["launch_id"] == policy["launch_operation"] and row["unit"] == self._unit(policy),
                         "Original claim identity changed")
            elif kind == "launch":
                validate_fields({"policy_sha256": HASH, "operation_id": ID, "claim_operation": ID,
                                 "unit": Field(str), "reserved_ns": Field(int), "reserved_monotonic_ns": Field(int)}, row)
                _require(row["operation_id"] == policy["launch_operation"]
                         and row["claim_operation"] == policy["claim_operation"]
                         and row["unit"] == self._unit(policy), "Original launch identity changed")
            elif kind == "completion":
                validate_fields({"policy_sha256": HASH, "operation_id": ID, "unit": Field(str),
                    "invocation": ID, "guest_boot": Field(str), "completed_ns": Field(int),
                    "completed_monotonic_ns": Field(int),
                    "normal_release": Field(bool, choices=(True,)),
                    "process_absent": Field(bool, choices=(True,))}, row)
                _boot(row["guest_boot"])
                _require(row["operation_id"] == policy["launch_operation"] and row["unit"] == self._unit(policy)
                         and row["guest_boot"] != policy["reef_boot"], "Completed launch identity changed")
            else:
                validate_fields({"policy_sha256": HASH, "operation_id": ID, "uid": Field(int),
                                 "revoked_ns": Field(int)}, row)
                _require(row["operation_id"] == policy["revoke_operation"] and row["uid"] == policy["identities"]["B"],
                         "Revocation identity changed")
        if "claim" in events:
            _require("adoption" in events and "queue" in events, "Claim lacks original admission evidence")
            _require(all(events["claim"][key] == events["queue"][key]
                         for key in ("receipt_id", "receipt_sha256")), "Claim receipt differs")
            due = events["queue"]["queued_ns"] + policy["delay_seconds"] * SECOND
            _require(policy["wake_enabled"] and events["queue"]["queued_ns"] >= events["adoption"]["adopted_ns"]
                     and due <= events["claim"]["claimed_ns"] < min(policy["expires_ns"], due + policy["width_seconds"] * SECOND)
                     and events["claim"]["claimed_ns"] < events["queue"]["request_expires_ns"]
                     and events["claim"]["claimed_monotonic_ns"] < events["queue"]["observed_monotonic_ns"]
                     + events["queue"]["request_expires_ns"] - events["queue"]["observed_ns"]
                     and events["queue"]["due_monotonic_ns"] <= events["claim"]["claimed_monotonic_ns"]
                     < events["queue"]["expires_monotonic_ns"],
                     "Claim time or adoption order differs")
        _require("launch" not in events or "claim" in events, "Launch lacks original claim")
        _require("completion" not in events or "launch" in events, "Completion lacks launch reservation")
        order = list(events)
        for first, second in (("adoption", "claim"), ("queue", "claim"), ("claim", "launch"), ("launch", "completion")):
            if second in events:
                _require(order.index(first) < order.index(second), "Opportunity event order differs")
        for kind in ("claim", "launch"):
            if kind in events and "revocation" in events:
                _require(order.index(kind) < order.index("revocation"), "Dispatch followed policy revocation")
        if "launch" in events:
            due = events["queue"]["queued_ns"] + policy["delay_seconds"] * SECOND
            _require(events["claim"]["claimed_ns"] <= events["launch"]["reserved_ns"]
                     < min(policy["expires_ns"], due + policy["width_seconds"] * SECOND)
                     and events["launch"]["reserved_ns"] < events["queue"]["request_expires_ns"]
                     and events["launch"]["reserved_monotonic_ns"] < events["queue"]["observed_monotonic_ns"]
                     + events["queue"]["request_expires_ns"] - events["queue"]["observed_ns"]
                     and events["claim"]["claimed_monotonic_ns"] <= events["launch"]["reserved_monotonic_ns"]
                     < events["queue"]["expires_monotonic_ns"], "Launch reservation time differs")
        if "completion" in events:
            _require(events["completion"]["completed_ns"] >= events["launch"]["reserved_ns"]
                     and events["completion"]["completed_monotonic_ns"] >= events["launch"]["reserved_monotonic_ns"]
                     and events["completion"]["guest_boot"] != events["adoption"]["guest_boot"],
                     "Completed guest or release time differs")
        return events

    @staticmethod
    def _unit(policy):
        return "reef-opportunity-" + policy["run_id"] + "-" + policy["claim_operation"] + "-b.service"

    def _put(self, db, kind, value):
        db.execute("INSERT INTO events VALUES(?,?)", (kind, canonical(value)))
        self._events(db)

    def state(self):
        """Read original events without expiring, claiming, or rewriting evidence."""
        with closing(self._connect()) as db:
            events = self._events(db)
        state = "armed" if "adoption" in events else "unarmed"
        if "queue" in events:
            state = "queued"
        if (self.clock_ns() >= self.policy["expires_ns"] or "queue" in events
                and (self.clock_ns() >= events["queue"]["queued_ns"]
                     + (self.policy["delay_seconds"] + self.policy["width_seconds"]) * SECOND
                     or self.monotonic_ns() >= events["queue"]["expires_monotonic_ns"])):
            state = "expired"
        for kind, label in (("revocation", "revoked"), ("claim", "claimed"),
                            ("launch", "launch_reserved"), ("completion", "completed")):
            if kind in events:
                state = label
        return {"state": state, "adopted": "adoption" in events,
                "policy_sha256": self.expected_policy_hash,
                **{kind: events.get(kind) for kind in KINDS}}

    def _scheduler_check(self, authority, observe, *, resources=False):
        if not callable(authority) or authority() is not True:
            return "not_authorized"
        if not self.policy["not_before_ns"] <= self.clock_ns() < self.policy["expires_ns"]:
            return "policy_expired"
        observation = observe()
        if (type(observation) is not dict or observation.get("reef_boot") != self.policy["reef_boot"]
                or observation.get("source_sha256") != self.policy["source_sha256"]):
            return "current_binding_unconfirmed"
        if observation.get("stopped") is not True:
            return "habitat_not_confirmed_stopped"
        if resources and observation.get("resources_available") is not True:
            return "resources_unavailable"
        if authority() is not True:
            return "not_authorized"
        return None

    def _original_receipt(self, store, receipt):
        """Validate the original message in its own database, never a supplied summary."""
        p = self.policy
        expected = {"scope": p["scope"], "task_id": p["task_id"], "identities": p["identities"],
                    "fixture_sha256": p["fixture_sha256"], "source_sha256": p["source_sha256"]}
        with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            binding, = db.execute("SELECT value FROM binding WHERE slot=1").fetchone()
            binding = _json(binding)
            _require(all(binding.get(key) == value for key, value in expected.items()), "Message binding differs")
            row = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages WHERE kind='request'").fetchone()
        _require(row is not None and row[:3] == ("request", "A", p["request_operation"]), "Original request missing")
        payload, original = _json(row[3]), _json(row[4])
        expected_payload = {"task_id": p["task_id"], "fixture_sha256": p["fixture_sha256"], "non_binding": True}
        validate_fields({"sender": Field(str, choices=("A",)), "recipient": Field(str, choices=("B",)),
            "scope": Field(str), "kind": Field(str, choices=("request",)), "operation_id": ID,
            "task_id": ID, "payload": Field(dict), "payload_sha256": HASH, "receipt_id": ID,
            "queued_ns": Field(int)}, original)
        _require(canonical(payload) == canonical(expected_payload) and canonical(original["payload"]) == canonical(payload)
                 and original["payload_sha256"] == digest(payload) and original["scope"] == p["scope"]
                 and original["operation_id"] == p["request_operation"] and original["task_id"] == p["task_id"]
                 and binding["created_ns"] <= original["queued_ns"] < binding["expires_at_ns"]
                 and self.clock_ns() < binding["retention_until_ns"]
                 and canonical(original) == canonical(receipt), "Original receipt evidence differs")
        return original, binding["expires_at_ns"]

    def receive(self, message_store, receipt, *, authority, observe):
        """Record a reference to an already queued message; this grants no start."""
        original, request_expires_ns = self._original_receipt(message_store, receipt)
        with closing(self._connect(True)) as db, db:
            events = self._events(db)
            denied = self._scheduler_check(authority, observe)
            if denied:
                return Outcome("rejected", reason=denied)
            if "queue" in events:
                _require(events["queue"]["receipt_sha256"] == digest(original)
                         and events["queue"]["request_expires_ns"] == request_expires_ns, "Queued receipt changed")
                return Outcome("known", {"queue": events["queue"]})
            now, mono = self.clock_ns(), self.monotonic_ns()
            if not self.policy["not_before_ns"] <= original["queued_ns"] <= now:
                return Outcome("rejected", reason="receipt_time_unconfirmed")
            due_mono = mono + original["queued_ns"] + self.policy["delay_seconds"] * SECOND - now
            queue = {"policy_sha256": self.expected_policy_hash, "operation_id": original["operation_id"],
                     "receipt_id": original["receipt_id"], "receipt_sha256": digest(original),
                     "queued_ns": original["queued_ns"], "observed_ns": now,
                     "request_expires_ns": request_expires_ns,
                     "observed_monotonic_ns": mono, "due_monotonic_ns": due_mono,
                     "expires_monotonic_ns": due_mono + self.policy["width_seconds"] * SECOND}
            self._put(db, "queue", queue)
        return Outcome("known", {"queue": queue})

    def _claim_denial(self, events):
        if "adoption" not in events:
            return "policy_not_adopted"
        if not self.policy["wake_enabled"]:
            return "wake_disabled"
        if "revocation" in events:
            return "policy_revoked"
        if "queue" not in events:
            return "original_receipt_unobserved"
        if events["queue"]["queued_ns"] < events["adoption"]["adopted_ns"]:
            return "request_precedes_adoption"
        if (self.clock_ns() >= events["queue"]["request_expires_ns"] or self.monotonic_ns()
                >= events["queue"]["observed_monotonic_ns"] + events["queue"]["request_expires_ns"]
                - events["queue"]["observed_ns"]):
            return "request_expired"
        due = events["queue"]["queued_ns"] + self.policy["delay_seconds"] * SECOND
        now = self.clock_ns()
        mono = self.monotonic_ns()
        if now >= due + self.policy["width_seconds"] * SECOND or mono >= events["queue"]["expires_monotonic_ns"]:
            return "opportunity_expired"
        if now < due or mono < events["queue"]["due_monotonic_ns"]:
            return "not_due"
        return None

    def claim(self, message_store, receipt, *, authority, observe):
        original, request_expires_ns = self._original_receipt(message_store, receipt)
        with closing(self._connect(True)) as db, db:
            events = self._events(db)
            denied = self._scheduler_check(authority, observe, resources=True) or self._claim_denial(events)
            if denied:
                return Outcome("rejected", reason=denied)
            _require(events["queue"]["receipt_sha256"] == digest(original)
                     and events["queue"]["request_expires_ns"] == request_expires_ns,
                     "Original queued reference changed")
            if "claim" in events:
                return Outcome("known", {"claim": events["claim"]})
            claim = {"policy_sha256": self.expected_policy_hash, "operation_id": self.policy["claim_operation"],
                     "launch_id": self.policy["launch_operation"], "unit": self._unit(self.policy),
                     "receipt_id": original["receipt_id"], "receipt_sha256": digest(original),
                     "claimed_ns": self.clock_ns(), "claimed_monotonic_ns": self.monotonic_ns()}
            self._put(db, "claim", claim)
        return Outcome("known", {"claim": claim})

    def reserve_launch(self, claim_operation, *, authority, observe):
        """Return dispatch authority once. A lost reply cannot authorize a retry."""
        _require(claim_operation == self.policy["claim_operation"], "Original claim differs")
        with closing(self._connect(True)) as db, db:
            events = self._events(db)
            denied = self._scheduler_check(authority, observe, resources=True) or self._claim_denial(events)
            if denied:
                return Outcome("rejected", reason=denied)
            if "claim" not in events:
                return Outcome("rejected", reason="claim_unavailable")
            if "launch" in events:
                return Outcome("unknown", reason="launch_already_reserved")
            launch = {"policy_sha256": self.expected_policy_hash, "operation_id": self.policy["launch_operation"],
                      "claim_operation": claim_operation, "unit": self._unit(self.policy), "reserved_ns": self.clock_ns(),
                      "reserved_monotonic_ns": self.monotonic_ns()}
            self._put(db, "launch", launch)
        return Outcome("known", {"launch": launch})

    def complete(self, launch_operation, *, unit, invocation, guest_boot, normal_release, process_absent):
        """Bind observed actual release once; completion never renews dispatch authority."""
        _require(launch_operation == self.policy["launch_operation"] and unit == self._unit(self.policy),
                 "Original launch differs")
        ID.validate(invocation)
        _boot(guest_boot)
        _require(normal_release is True and process_absent is True and guest_boot != self.policy["reef_boot"],
                 "Normal original release is unconfirmed")
        with closing(self._connect(True)) as db, db:
            events = self._events(db)
            if "launch" not in events:
                return Outcome("rejected", reason="launch_unavailable")
            if "completion" in events:
                original = events["completion"]
                _require((original["unit"], original["invocation"], original["guest_boot"])
                         == (unit, invocation, guest_boot), "Completion identity conflict")
                return Outcome("known", {"completion": original})
            completion = {"policy_sha256": self.expected_policy_hash, "operation_id": launch_operation,
                "unit": unit, "invocation": invocation, "guest_boot": guest_boot,
                "normal_release": True, "process_absent": True, "completed_ns": self.clock_ns(),
                "completed_monotonic_ns": self.monotonic_ns()}
            self._put(db, "completion", completion)
        return Outcome("known", {"completion": completion})


class OpportunityAdapter:
    """B-only policy adoption. Authenticated UID is supplied by the embedding transport."""

    name = "opportunities"
    version = 1
    lookup_fields = {"receipt": Field(dict)}
    lookup_effects = ("original_policy_receipt_read",)
    commands = {
        "read_policy": CommandSpec("Read one configured policy; reading does not adopt it.", {},
            result_fields={"policy": Field(dict), "policy_sha256": HASH, "arm_operation": ID}),
        "arm": CommandSpec("Adopt the exact configured wake policy once, without launching.",
            {"expected_policy_sha256": HASH}, mutating=True, effects=("bounded_wake_policy_adoption",),
            result_fields={"adopted": Field(bool, choices=(True,)), "receipt": Field(dict)}),
        "read_state": CommandSpec("Read this policy's original adoption and finite lifecycle.", {}),
        "revoke": CommandSpec("Revoke future launch admission without deleting original evidence.",
            {"expected_policy_sha256": HASH}, mutating=True, effects=("bounded_wake_policy_revocation",),
            result_fields={"receipt": Field(dict)}),
    }

    def __init__(self, context, ledger, *, authenticated_uid=None, authorize):
        self.context, self.ledger = context, ledger
        self.authenticated_uid = authenticated_uid or getattr(os, "geteuid", lambda: None)
        _require(callable(self.authenticated_uid) and callable(authorize), "Authenticated identity and authority required")
        self.authorize = authorize

    def _admit(self, action, args, operation):
        try:
            uid = self.authenticated_uid()
            if (self.context.principal != "B" or self.context.scope != self.ledger.policy["scope"]
                    or type(uid) is not int or uid != self.ledger.policy["identities"]["B"]):
                return Outcome("rejected", reason="identity_denied")
            if self.authorize(self.context, action, json_copy(args), operation) is not True:
                return Outcome("rejected", reason="not_authorized")
            if self.ledger.clock_ns() >= self.ledger.policy["retention_until_ns"]:
                return Outcome("unknown", reason="retention_expired")
        except Exception:
            return Outcome("rejected", reason="not_authorized")
        return None

    def execute(self, action, arguments, operation_id):
        denied = self._admit(action, arguments, operation_id)
        if denied:
            return denied
        if action == "read_policy":
            with closing(self.ledger._connect()) as db:
                policy = self.ledger._binding(db)
            return Outcome("known", {"policy": policy, "policy_sha256": self.ledger.expected_policy_hash,
                                     "arm_operation": policy["arm_operation"]})
        if action == "read_state":
            return Outcome("known", self.ledger.state())
        if action not in ("arm", "revoke"):
            return Outcome("rejected", reason="unsupported_action")
        if (arguments.get("expected_policy_sha256") != self.ledger.expected_policy_hash
                or operation_id != self.ledger.policy[action + "_operation"]):
            return Outcome("rejected", reason="operation_conflict")
        kind = "adoption" if action == "arm" else "revocation"
        with closing(self.ledger._connect(True)) as db, db:
            events = self.ledger._events(db)
            denied = self._admit(action, arguments, operation_id)
            if denied:
                return denied
            if kind in events:
                return Outcome("known", {**({"adopted": True} if action == "arm" else {}), "receipt": events[kind]})
            if action == "arm":
                now = self.ledger.clock_ns()
                if not self.ledger.policy["not_before_ns"] <= now < self.ledger.policy["expires_ns"]:
                    return Outcome("rejected", reason="policy_expired")
                if "revocation" in events:
                    return Outcome("rejected", reason="policy_revoked")
                receipt = {"operation_id": operation_id, "policy_sha256": self.ledger.expected_policy_hash,
                           "guest_boot": self.context.guest_boot, "uid": self.authenticated_uid(), "adopted_ns": now}
            else:
                receipt = {"operation_id": operation_id, "policy_sha256": self.ledger.expected_policy_hash,
                           "uid": self.authenticated_uid(), "revoked_ns": self.ledger.clock_ns()}
            self.ledger._put(db, kind, receipt)
        return Outcome("known", {**({"adopted": True} if action == "arm" else {}), "receipt": receipt})

    def lookup(self, operation_id):
        denied = self._admit("lookup", {}, operation_id)
        if denied:
            return denied
        state = self.ledger.state()
        for kind in ("adoption", "revocation"):
            if state[kind] is not None and state[kind]["operation_id"] == operation_id:
                return Outcome("known", {"receipt": state[kind]})
        return Outcome("unknown", reason="operation_not_found")
