"""A durable agent loop whose model and member-bound capabilities are injected.

No credential, principal, adapter, or operation identity is accepted from a model.
The journal records intent before dispatch; uncertain work is never replayed.
"""

from contextlib import contextmanager, closing, ExitStack, nullcontext
from dataclasses import asdict, replace
from inspect import getattr_static
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

from reef._client_process import group_exited, observe_client_groups
from reef._foundation import canonical, digest, recovery_read, safe_directory, sqlite_busy_timeout
from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains._impl.calltrace import Trace
from reef.brains._impl.compaction import (accept_summary, build_plan, context_tokens, estimate_tokens,
                                         replacement, request_bytes, summary_request)
from reef.brains._impl.harness_helpers import TurnMeter, format_status_line, truncate_middle
from reef.brains._impl.model_metadata import estimate_cost_usd
from reef.brains._impl.progress import ProgressReminder
from reef.brains._impl.request_clock import read_observer
from reef.brains._impl import memory_context as lineage
from reef.brains._impl import input_budget as capacity
from reef.brains._impl import inference, journal_capacity, journal_evidence, transcripts
from reef.brains._impl.tool_syntax import unparsed_tool_syntax
from reef.brains.contracts import (BackendResult, ContextCompactionPolicy, INCOMPLETE_STOP_REASONS,
                                  MODEL_REQUEST_MAX_BYTES, MODEL_RESPONSE_MAX_BYTES, InputBudgetPolicy,
                                  LegacyRequestLimits, ModelRequestBlocked, ModelRequestPolicy, ModelStepError,
                                  copy_model_result, provider_diagnostic, result_failure, stream_diagnostic,
                                  usage_counters)
from reef.capabilities import Session
from reef.capabilities.contracts import COMMAND_BYTES, FrameTooLarge, json_copy, response


# Only a confirmed refusal can be retried after the operator restores access.
# Unsupported routes and capabilities remain terminal configuration failures.
_PROVIDER_HOLDS = frozenset({
    "credential_exchange_unconfirmed",
    "model_access_denied", "model_http_402", "model_rate_limited", "model_quota_exhausted",
    "subscription_expired", "subscription_sharing_usage_limit_exceeded",
    "subscription_sharing_usage_unavailable", "subscription_sharing_user_not_eligible",
    "subscription_sharing_invalid_user", "subscription_sharing_user_unavailable",
    "chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context",
})


def _arguments(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate argument")
            value[key] = item
        return value

    def nonfinite(value):
        raise ValueError("Non-finite argument")

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=nonfinite)
    if type(value) is not dict:
        raise ValueError("Arguments must be an object")
    return json_copy(value, 16000)


def _catalog(session):
    tools, bindings = [], {}
    for capability in session.describe():
        for action, command in capability["commands"].items():
            qualified = capability["name"] + "." + action
            name = re.sub(r"[^A-Za-z0-9_]", "_", qualified)[:42] + "_" + digest(qualified)[:16]
            tools.append({"type": "function", "name": name,
                          "description": qualified + ": " + command["description"],
                          "parameters": command["input_schema"], "strict": False})
            bindings[name] = {"capability": capability["name"], "version": capability["version"],
                              "action": action, "mutating": command["operation_id_required"]}
    return tools, bindings


class ReefAgentBackend:
    """Trusted embedding seam: one model step, a member Session, and a journal.

    Optional dispatch_admission(call, kind, dispatch_id) rechecks a host-owned
    grant immediately before model/tool dispatch. Repeated transport checks use
    the same identity; no request-count limit is implied. dispatch_result takes
    those arguments plus ``settled`` or ``unknown``. Callbacks must preserve the
    original turn and serialize admission with a host stop. They must not hold a
    host lock during the actual model or tool call. Callback failure never grants
    permission or makes uncertain work replayable.

    Core sets guest_workspace when workspace runs in the member's QEMU. The
    harness can settle its local dispatch with an unknown guest outcome.
    """

    capabilities = frozenset({"resume", "interrupt", "usage"})

    @staticmethod
    def journal_commitments(root, manager_root, volume):
        """Bytes still required by current journal operations on the given volume."""
        try:
            return journal_capacity.committed(Path(root), Path(manager_root), Path(volume))
        except (OSError, AttributeError, NotImplementedError, ValueError, sqlite3.Error):
            return None

    @staticmethod
    def journal_storage(root, manager_root):
        """Advisory observation for member planning. No grant or private turn data."""
        try:
            with transcripts.database(root, "harness.sqlite") as db:
                remaining = journal_capacity.remaining(db, Path(root), Path(manager_root))
        except (OSError, AttributeError, NotImplementedError, ValueError, sqlite3.Error):
            remaining = None
        return {"planning": "member", "available_bytes": remaining}

    @classmethod
    def resumable_inference(cls, root, call, *, reason=None, effect=None):
        """Confirm an unsent step or a recorded response missing only local settlement."""
        identity = cls._identity(call)
        key = digest(identity)
        with transcripts.database(root, "harness.sqlite") as db:
            row = db.execute("SELECT identity,document FROM turns WHERE turn_key=? AND interrupted=0 "
                             "AND NOT EXISTS (SELECT 1 FROM interruptions WHERE turn_key=?)",
                             (key, key)).fetchone()
        if not row or json.loads(row["identity"]) != identity:
            return False
        document = json.loads(row["document"])
        steps = document["steps"]
        expires = document.get("transcript_expires")
        if (not steps or document.get("transcript_expired") or expires is not None and expires <= time.time()
                or document.get("connection_hash") != digest(asdict(call.connection))
                or not transcripts.settled({"steps": steps[:-1], "calls": document["calls"]})):
            return False
        step = steps[-1]
        kind = step.get("kind", "model")
        if (kind not in {"model", "compaction"} or step.get("dispatch_admitted") is not True
                or step.get("dispatch_id") != digest([key, kind, len(steps)])[:32]
                or step.get("resume_id", call.original_operation_id) != call.operation_id
                or call.connection.auth_method == "oauth" and "client_group" not in step
                or not group_exited(step.get("client_group", 0))):
            return False
        if effect is not None:
            return (effect == {"dispatch_id": step["dispatch_id"], "kind": kind, "state": "active"}
                    and document["state"] in {"completed", "running"} and step.get("phase") == "completed"
                    and step.get("dispatch_state") in {None, "settled"}
                    and not step.get("rejection_reason") and step.get("dispatch_reported") is None)
        retries = document.get("settings", {}).get("request_policy", {}).get("max_retries")
        return (type(retries) is int and retries > 0 and reason is not None and document["state"] == "held"
                and step.get("dispatch_state") == "settled"
                and document.get("reason") == reason and step.get("rejection_reason") == reason
                and document["phase"] == ("ready" if kind == "model" else "compaction_ready")
                and step.get("phase") == "not_sent" and not step.get("possible_duplicate_charge")
                and all(item.get("phase") == "complete" for item in document["calls"]))

    @classmethod
    def interrupted_inference(cls, root, call, *, allow_active=False):
        """Identify the one uncertain send without returning its prompt or opening a session."""
        identity = cls._identity(call)
        key = digest(identity)
        with transcripts.database(root, "harness.sqlite") as db:
            row = db.execute("SELECT identity,document FROM turns WHERE turn_key=?", (key,)).fetchone()
        if not row or json.loads(row["identity"]) != identity:
            return None
        document = json.loads(row["document"])
        effect = cls._last_inference(document, key, call)
        if effect and (allow_active or effect["state"] == "unknown"):
            if allow_active and "resume_id" in document["steps"][-1]:
                effect["resume_id"] = document["steps"][-1]["resume_id"]
            return effect
        return None

    @staticmethod
    def _last_inference(document, key, call):
        steps = document["steps"]
        if (not steps or document["connection_hash"] != digest(asdict(call.connection))
                or any(item["phase"] != "complete" for item in document["calls"])
                or not transcripts.settled({"steps": steps[:-1], "calls": document["calls"]})):
            return None
        step = steps[-1]
        kind = step.get("kind", "model")
        if (kind not in {"model", "compaction"} or step.get("phase") != "dispatched"
                or step.get("dispatch_admitted") is not True
                or step.get("dispatch_id") != digest([key, kind, len(steps)])[:32]):
            return None
        state = step.get("dispatch_state")
        if document["phase"] == kind + "_pending":
            if document["state"] not in {"running", "unknown"} or state is not None:
                return None
            # Older subscription journals cannot prove whether the client survived Core.
            if call.connection.auth_method == "oauth" and "client_group" not in step:
                return None
        elif (document["phase"] != kind + "_unknown" or document["state"] != "unknown"
              or state not in {None, "unknown"}):
            return None
        group = step.get("client_group", 0)
        if type(group) is not int or group < 0 or group > 2**31 - 1:
            return None
        if not group_exited(group):
            raise BlockingIOError("Client shutdown unconfirmed")
        return {"dispatch_id": step["dispatch_id"], "kind": kind, "state": state or "active"}

    def recover_inference(self, call, effect):
        """Finish local crash bookkeeping under the original lock, without an adapter request."""
        key = digest(self._identity(call))
        with self._lock(key) as acquired:
            if not acquired:
                return None
            document = self._read(key)
            actual = self._last_inference(document, key, call) if document else None
            if (not actual or document["steps"][-1].get("resume_id", call.original_operation_id) != call.operation_id
                    or actual["dispatch_id"] != effect["dispatch_id"] or actual["kind"] != effect["kind"]
                    or actual["state"] == "active" and effect["state"] != "active"
                    or document["steps"][-1].get("dispatch_reported") and effect["state"] == "active"):
                return None
            kind = actual["kind"]
            if kind == "compaction":
                plan = document["compactions"][-1]
                if plan["steps"][-1].get("dispatch_id") != actual["dispatch_id"]:
                    return None
                plan["state"] = "unknown"
            document.update(phase=kind + "_unknown", state="unknown",
                            reason=document.get("reason") or kind + "_outcome_unknown")
            self._dispatch_finished(call, key, document, kind, actual["dispatch_id"], "unknown")
            return self._result(call, document, confirms=True)

    @staticmethod
    def memory_uses(root, member_id, reference):
        """Find exact context and summary dependencies without returning text."""
        key = reference["record_id"] + "@" + reference["revision"]
        tokens = {"record:" + key, "current:" + key}
        tag = digest(key)
        turns, summaries = [], []
        with transcripts.database(root, "harness.sqlite") as db:
            for row in db.execute("SELECT identity, document FROM turns WHERE instr(identity,?) "
                                  "AND (instr(document,?) OR instr(document,?)) ORDER BY turn_key",
                                  (member_id, key, tag)):
                identity = json.loads(row["identity"])
                if identity[2] != member_id:
                    continue
                document = json.loads(row["document"])
                segments = document.get("context_segments", [])
                used = tag in document.get("memory_uses", ())
                for segment in segments:
                    if tokens.intersection(segment.get("dependencies", ())):
                        used = True
                        if segment["kind"] == "summary":
                            summaries.append(digest([identity, segment]))
                for plan in document.get("compactions", []):
                    if tokens.intersection(plan.get("summary_dependencies", ())):
                        used = True
                        summaries.append(digest([identity, plan.get("summary")]))
                if used:
                    turns.append(identity[-1])
        return {"turn_count": len(turns), "turns": turns[:16], "summary_count": len(summaries),
                "context_revision": digest([turns, summaries])}

    @classmethod
    def expire_transcripts(cls, root, *, now=None, source_valid=None):
        """Scrub expired ordinary transcripts; never invoke a model or tool."""
        now = time.time() if now is None else now
        with transcripts.database(root, "harness.sqlite") as db:
            # Never hold a journal cursor across a source callback. Other stores
            # can be acquired in the opposite order by a foreground turn.
            invalid = set()
            for row in transcripts.turns(db) if source_valid is not None else ():
                document = json.loads(row["document"])
                if "transcript_expires" not in document:
                    continue
                identity = json.loads(row["identity"])
                if source_valid is not None and not document.get("transcript_expired"):
                    try:
                        if any(source_valid(identity[2], token) is not True
                               for token in document.get("transcript_sources", [])):
                            invalid.add(row["turn_key"])
                    except Exception:
                        invalid.add(row["turn_key"])
            db.execute("BEGIN IMMEDIATE")
            try:
                expired = []
                for row in transcripts.turns(db):
                    document = json.loads(row["document"])
                    if "transcript_expires" not in document or (not document.get("transcript_expired")
                            and (document["transcript_expires"] is None or document["transcript_expires"] > now)
                            and row["turn_key"] not in invalid):
                        continue
                    identity = json.loads(row["identity"])
                    expired.append({"member_id": identity[2], "operation_id": identity[-1]})
                    if not document.get("transcript_expired"):
                        journal_evidence.expire(db, row["turn_key"])
                        transcripts.scrub(document, terminal=document["state"])
                        db.execute("UPDATE turns SET state=?,document=? WHERE turn_key=?",
                                   (document["state"], canonical(document), row["turn_key"]))
                db.commit()
                return expired
            except BaseException:
                db.rollback()
                raise

    @classmethod
    def provision(cls, root):
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        path = root / "harness.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.executescript("""
                PRAGMA synchronous=FULL;
                CREATE TABLE turns (
                    turn_key TEXT PRIMARY KEY, identity TEXT NOT NULL,
                    state TEXT NOT NULL, interrupted INTEGER NOT NULL DEFAULT 0,
                    document TEXT NOT NULL);
                CREATE TABLE interruptions (turn_key TEXT PRIMARY KEY);
                PRAGMA user_version=2;
            """)
        return root

    def __init__(self, root, *, model, sessions, checkpoint=None, clock=time.time,
                 compaction_policy=None, execution_limits=None, memory_context=None, input_budget=None,
                 dispatch_admission=None, dispatch_result=None, trace_dir=None,
                 tool_output_max_chars=None, turn_meter=False, progress_reminder=None,
                 guest_workspace=False, manager_root=None, request_policy=None, dispatch_control=None):
        if not callable(getattr(model, "step", None)) or not callable(sessions):
            raise ValueError("An injected model and member Session factory are required")
        self.root = safe_directory(root)
        self.path = self.root / "harness.sqlite"
        self.manager_root = safe_directory(manager_root) if manager_root is not None else None
        self.model, self.sessions = model, sessions
        self.clear_terminal_content = getattr(memory_context, "clear_terminal_content", False) is True
        if type(guest_workspace) is not bool:
            raise ValueError("guest_workspace must be a boolean")
        self.guest_workspace = guest_workspace
        for callback in (dispatch_admission, dispatch_result):
            if callback is not None and not callable(callback):
                raise ValueError("Dispatch callbacks must be callable")
        self.dispatch_admission, self.dispatch_result = dispatch_admission, dispatch_result
        if dispatch_control is not None and (
                type(getattr(dispatch_control, "identity", None)) is not str
                or not re.fullmatch("[0-9a-f]{32}", dispatch_control.identity)
                or any(not callable(getattr(dispatch_control, name, None)) for name in ("check", "handoff", "observe"))):
            raise ValueError("Invalid external dispatch control")
        self.dispatch_control = dispatch_control
        if trace_dir is not None:
            if self.clear_terminal_content:
                raise ValueError("Ordinary activities cannot keep a second transcript")
            trace_path = Path(trace_dir).absolute()
            if trace_path == self.root or trace_path.is_relative_to(self.root):
                raise ValueError("Call trace directory must reside outside the harness store")
            self.trace = Trace(trace_path)
        else:
            self.trace = None
        if tool_output_max_chars is not None and (type(tool_output_max_chars) is not int or tool_output_max_chars <= 0):
            raise ValueError("tool_output_max_chars must be a positive integer or None")
        self.tool_output_max_chars = tool_output_max_chars
        if type(turn_meter) is not bool:
            raise ValueError("turn_meter must be a boolean")
        self.turn_meter = turn_meter
        if progress_reminder is not None and not isinstance(progress_reminder, ProgressReminder):
            raise ValueError("progress_reminder must be a ProgressReminder instance or None")
        self.progress_reminder = progress_reminder
        if memory_context is not None and (not callable(getattr(memory_context, "prepare", None))
                or not callable(getattr(memory_context, "check", None))
                or not callable(getattr(memory_context, "dependencies", None))):
            raise ValueError("Memory context requires trusted preparation, lineage and admission")
        self.memory_context = memory_context
        if input_budget is not None and type(input_budget) is not InputBudgetPolicy:
            raise ValueError("A trusted input budget is required")
        self.input_budget = input_budget
        if compaction_policy is not None and type(compaction_policy) is not ContextCompactionPolicy:
            raise ValueError("A trusted context compaction policy is required")
        self.compaction_policy = compaction_policy
        if request_policy is not None and type(request_policy) is not ModelRequestPolicy:
            raise ValueError("A trusted inference policy is required")
        self.request_policy = request_policy
        if execution_limits is not None:
            if type(execution_limits) is not dict or set(execution_limits) - {
                    "max_context_bytes", "max_total_tokens", "max_journal_bytes",
                    "max_model_steps", "max_tool_calls", "max_elapsed_seconds"}:
                raise ValueError("Invalid trusted execution limits")
            size = execution_limits.get("max_context_bytes", 262144)
            total = execution_limits.get("max_total_tokens")
            journal = execution_limits.get("max_journal_bytes")
            steps, elapsed = execution_limits.get("max_model_steps"), execution_limits.get("max_elapsed_seconds")
            tools = execution_limits.get("max_tool_calls")
            if (type(size) is not int or not 1024 <= size <= MODEL_REQUEST_MAX_BYTES
                    or total is not None and (type(total) is not int or not 1 <= total <= 1000000000)
                    or journal is not None and (type(journal) is not int or not 65536 <= journal <= 1024 * 1024 * 1024)
                    or steps is not None and (type(steps) is not int or not 1 <= steps <= 1000)
                    or tools is not None and (type(tools) is not int or not 1 <= tools <= 10000)
                    or elapsed is not None and (type(elapsed) not in (int, float)
                        or not math.isfinite(elapsed) or not .01 <= elapsed <= 86400)):
                raise ValueError("Invalid trusted execution limits")
        self.execution_limits = json_copy(execution_limits, 8192) if execution_limits is not None else None
        self.checkpoint, self.clock = checkpoint or (lambda event: None), clock
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != 4:
            # An older writer cannot safely resume a reference-backed context.
            # Existing inline rows remain readable and migrate on a later save.
            with self._db(write=True) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (1, 2, 3, 4):
                    raise ValueError("Unknown harness store version")
                if version == 1:
                    db.execute("CREATE TABLE interruptions (turn_key TEXT PRIMARY KEY)")
                    db.execute("INSERT INTO interruptions SELECT turn_key FROM turns WHERE interrupted=1")
                if version < 3:
                    db.execute("CREATE INDEX IF NOT EXISTS running_turns ON turns(state) WHERE state='running'")
                    db.execute("""CREATE TABLE IF NOT EXISTS turn_audit (
                        turn_key TEXT NOT NULL, section TEXT NOT NULL, position INTEGER NOT NULL,
                        payload TEXT NOT NULL, PRIMARY KEY(turn_key,section,position)) WITHOUT ROWID""")
                db.execute("PRAGMA user_version=4")

    @contextmanager
    def _db(self, write=False):
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Harness store is missing or redirected")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None,
                             timeout=sqlite_busy_timeout(5))
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _settings(self, connection, *, legacy=False):
        settings = {"max_model_steps": 12, "max_tool_calls": None, "max_context_bytes": 262144,
                    "max_response_bytes": 1048576 if legacy else MODEL_RESPONSE_MAX_BYTES, "max_total_tokens": 32768,
                    "timeout_seconds": 30, "max_elapsed_seconds": 180,
                    "max_journal_bytes": None}
        if type(connection.options) is not dict or set(connection.options) - (set(settings) | {"reasoning_effort"}):
            raise ValueError("Unsupported harness settings")
        if "reasoning_effort" in connection.options and (
                type(connection.options["reasoning_effort"]) is not str
                or connection.options["reasoning_effort"] not in {
                    "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid trusted model reasoning effort")
        settings.update({key: value for key, value in connection.options.items() if key in settings})
        for name, limit in (("max_model_steps", 1000), ("max_tool_calls", 10000),
                            ("max_context_bytes", MODEL_REQUEST_MAX_BYTES), ("max_response_bytes", sys.maxsize - 1),
                            ("max_journal_bytes", 1024 * 1024 * 1024),
                            ("max_total_tokens", 10000000)):
            if name in ("max_model_steps", "max_tool_calls", "max_journal_bytes") and settings[name] is None:
                continue
            if type(settings[name]) is not int or not 1 <= settings[name] <= limit:
                raise ValueError("Invalid harness budget")
            if name == "max_journal_bytes" and settings[name] < 65536:
                raise ValueError("Invalid harness evidence budget")
        for name in ("timeout_seconds", "max_elapsed_seconds"):
            if name == "max_elapsed_seconds" and settings[name] is None:
                continue
            if (type(settings[name]) not in (int, float) or not math.isfinite(settings[name])
                    or not .01 <= settings[name] <= 86400):
                raise ValueError("Invalid harness time budget")
        if not legacy and settings["timeout_seconds"] < .05:
            raise LegacyRequestLimits("Invalid harness time budget")
        if (not legacy and self.request_policy is None and isinstance(self.model, inference.BuiltinAdapter)
                and not inference.valid(settings["timeout_seconds"], settings["max_response_bytes"], None)):
            raise LegacyRequestLimits("Invalid standalone model limits")
        return settings

    def _can_write(self, growth=0, *, reader=None):
        try:
            with (reader or self._db)() as db:
                return journal_capacity.writable(db, self.root, self.manager_root, growth, reader=reader)
        except (OSError, ValueError, sqlite3.Error):
            return False

    def _journal_available(self, document, settings, extra=None):
        extra_bytes = len(canonical(extra)) if extra is not None else 0
        if not self._can_write(extra_bytes):
            return False
        # Only explicit limits and older saved policies retain the finite check.
        if settings.get("max_journal_bytes") is None:
            return True
        reserve = 4 * settings.get("max_result_bytes", settings["max_response_bytes"]) + 2 * settings["max_context_bytes"] + 131072
        return len(canonical(document)) + extra_bytes + reserve <= settings["max_journal_bytes"]

    def _request_settings(self, settings, connection):
        if self.request_policy is None and "max_response_bytes" in connection.options:
            # A standalone connection with an explicit legacy limit keeps it.
            return
        policy = self.request_policy or ModelRequestPolicy()
        output = None
        if None in (policy.max_response_bytes, policy.max_event_bytes, policy.max_result_bytes):
            output = (self.input_budget.response_allowance_tokens if self.input_budget is not None
                      else getattr_static(self.model, "max_output_tokens", None))
        policy = policy.resolved(output if type(output) is int and output > 0 else None)
        settings.update(max_response_bytes=policy.max_response_bytes, max_result_bytes=policy.result_limit)
        if self.request_policy is None:
            settings["max_event_bytes"] = policy.max_event_bytes
            return
        settings.update(request_policy=asdict(policy), timeout_seconds=policy.first_response_seconds,
                        max_context_bytes=policy.max_request_bytes)

    def _observe_dispatch(self, operation, status):
        """A failed observer stops further dispatch without erasing the effect."""
        if self.dispatch_control is not None:
            try:
                if self.dispatch_control.observe(operation, status) is not True:
                    return "dispatch_admission_denied"
            except Exception:
                return "dispatch_control_unavailable"

    def _infer(self, call, key, document, settings, model_guard, payload, *, summary_step=None):
        def record(retries, error):
            evidence = {"retries": retries, "retry_reason": error.reason, "possible_duplicate_charge": False}
            # Bound journal growth even if the owner chose a large retry limit.
            if observation := self._stream_observation(error, call):
                evidence["retry_observation"] = observation
            document["steps"][-1].update(evidence)
            if summary_step is not None:
                summary_step.update(evidence)
            # A restart observes a pending dispatch. Only this live call may retry.
            self._save(key, document)

        budget = self._input_budget(document)
        output_options = {"max_output_tokens": budget.response_allowance_tokens} if budget is not None else {}
        policy = ModelRequestPolicy(**settings["request_policy"]) if "request_policy" in settings else None
        if policy is None and getattr(self.model, "supports_response_limits", False) is True:
            # Legacy standalone connections supplied only a body limit.
            body = settings["max_response_bytes"]
            output_options.update(max_event_bytes=settings.get("max_event_bytes", body),
                                  max_result_bytes=settings.get("max_result_bytes", min(sys.maxsize - 1, body + 4096)))
        remaining = settings["max_elapsed_seconds"]
        timeout = settings["timeout_seconds"]
        if remaining is not None:
            remaining -= self.clock() - document["created"]
            timeout = min(timeout, remaining)
        # Preserve a short interval accepted by an older custom model. A
        # shrinking elapsed budget never authorizes a shorter transport wait.
        legacy_custom = (policy is None and not isinstance(self.model, inference.BuiltinAdapter)
                         and .01 <= settings["timeout_seconds"] < .05)
        if (remaining is not None and remaining < .05) or (timeout < .05 and not legacy_custom):
            raise ModelStepError("elapsed_budget_exceeded", delivery="local")

        def client_group(group):
            step = document["steps"][-1]
            if group is None and not group_exited(step.get("client_group", 0)):
                raise BlockingIOError("Previous client group is still active")
            step["client_group"] = group
            self._save(key, document)

        control = self.dispatch_control
        sent = False
        operation = document["steps"][-1]["dispatch_id"]

        def handoff():
            nonlocal sent
            if control.handoff(call.member_id, "compaction" if summary_step else "model", operation) is not True:
                raise ModelRequestBlocked("dispatch_admission_denied")
            sent = True

        try:
            with observe_client_groups(client_group), self._request_reader() as reader:
                result = inference.infer(self.model, policy, remaining=remaining, record=record,
                    handoff=handoff if control is not None else None,
                    model=call.connection.model, input_items=payload["input_items"], tools=payload["tools"],
                    credential_ref=call.connection.credential_ref, guard=model_guard,
                    timeout_seconds=timeout,
                    max_response_bytes=settings["max_response_bytes"],
                    interrupted=lambda: self._interrupted(key, reader=reader), **output_options)
                if control is not None and not sent:
                    self._observe_dispatch(operation, "unknown")
                    raise ModelStepError("model_handoff_unconfirmed", uncertain=True)
                if "max_result_bytes" in settings:
                    result = copy_model_result(result, settings["max_result_bytes"])
                if sent:
                    sent = False
                    if reason := self._observe_dispatch(operation, "known"):
                        # Stopping admission withholds the answer and any proposed
                        # tools. The completed inference still consumed its usage.
                        raise result_failure(reason, result)
                return result
        except inference.SerializedOverflow as error:
            # The adapter checked the exact wire size before any external I/O.
            # Preserve the same unsent evidence as a refusal by the final guard.
            size = capacity.envelope_bytes(payload["input_items"], payload["tools"])
            model_guard.rejection.update(
                reason="required_memory_overflow" if self.memory_context is not None else error.reason,
                packing={"byte_overhead": max(0, error.size - size), "token_overhead": 0})
            raise
        except BaseException as error:
            if (isinstance(error, ModelStepError) and error.reason == "model_permission_revoked"
                    and error.delivery == "response_received" and hasattr(error, "verified_usage")):
                if sent:
                    self._observe_dispatch(operation, "known")
                receipt = {"usage": error.verified_usage}
                if model_guard.rejection.get("reason") == "memory_disclosure_denied":
                    raise result_failure("model_result_withheld", receipt) from None
                # An operator's revocation still blocks resumption. A verified
                # reply can settle its token counts independently of that outcome.
                evidence = result_failure(error.reason, receipt)
                if hasattr(evidence, "confirmed_usage"):
                    error.confirmed_usage = evidence.confirmed_usage
                    prior = self._stream_observation(error) or {}
                    error.stream_observation = {**evidence.stream_observation, **prior,
                                                "usage_unknown": evidence.stream_observation["usage_unknown"]}
                raise
            if sent:
                status = "unknown"
                if isinstance(error, ModelStepError) and not error.uncertain:
                    status = ("known" if error.reason in {"model_result_too_large", "model_result_withheld"}
                              and error.delivery == "response_received" else "rejected")
                self._observe_dispatch(operation, status)
            raise

    def _dispatch_block(self, call, kind, operation_id, *, key=None, reader=None):
        if self.dispatch_control is not None:
            try:
                if read_observer(self.dispatch_control.check, call.member_id, kind, operation_id) is not True:
                    return "dispatch_admission_denied"
            except Exception:
                return "dispatch_control_unavailable"
        if key is None:
            key = self._turn_key(call)
        document = self._read(key, metadata=True, reader=reader)
        if document is not None and "transcript_expires" in document:
            if document.get("transcript_expired"):
                return "transcript_expired"
            prior = document["transcript_expires"], document.get("transcript_sources")
            self._tighten_transcript(call, document, self._session(call))
            if (prior != (document["transcript_expires"], document.get("transcript_sources"))
                    or document["transcript_expires"] is not None and document["transcript_expires"] <= self.clock()):
                self._save(key, document)
            if document.get("transcript_expired"):
                return "transcript_expired"
        # The actual intent is already durable, including any disclosure copy.
        # Recheck at the transport boundary as space can disappear mid-turn.
        if not self._can_write(reader=reader):
            return "turn_storage_unavailable"
        if self.dispatch_admission is None:
            return None
        try:
            if read_observer(self.dispatch_admission, call, kind, operation_id) is True:
                return None
        except Exception:
            return "dispatch_admission_unavailable"
        return "dispatch_admission_denied"

    def _admit_inference(self, call, key, document):
        step = document["steps"][-1]
        step["dispatch_admitted"] = True
        if call.connection.auth_method == "oauth":
            step["client_group"] = 0
        if call.original_operation_id and call.operation_id != call.original_operation_id:
            step["resume_id"] = call.operation_id
        self._save(key, document)

    def _dispatch_finished(self, call, key, document, kind, operation_id, state):
        records, identity = (document["calls"], "operation_id") if kind == "tool" else (document["steps"], "dispatch_id")
        item = next(item for item in records if item.get(identity) == operation_id)
        item["dispatch_state"] = state
        if self.dispatch_result is not None:
            self._save(key, document)
            self.dispatch_result(call, kind, operation_id, state)
        item["dispatch_reported"] = state
        self._save(key, document)

    def _restore_dispatch_results(self, call, key, document):
        # Reconcile durable observations, never the model or tool effects.
        # A callback can lose its acknowledgement after saving the result.
        for kind, records, identity, complete in (
                ("model", document["steps"], "dispatch_id", "completed"),
                ("tool", document["calls"], "operation_id", "complete")):
            for item in records:
                settled = item.get("dispatch_state") == "settled" or (
                    item.get("dispatch_admitted") and item["phase"] == complete)
                if settled and item.get("dispatch_reported") != "settled":
                    self._dispatch_finished(call, key, document, item.get("kind", kind), item[identity], "settled")

    def validate(self, connection):
        if (connection.protocol, connection.protocol_version, connection.execution_kind) != (
                "reef_agent", "1", "reef_loop"):
            raise ValueError("Unsupported harness protocol")
        if not connection.model or not set(connection.capabilities) <= self.capabilities:
            raise ValueError("Invalid harness model or capabilities")
        self._settings(connection)

    def _legacy_hash(self, connection):
        try:
            self.validate(connection)
        except LegacyRequestLimits:
            return digest(asdict(connection))

    @staticmethod
    def _turn_snapshot(db, key, required_hash=None):
        row = db.execute("SELECT document FROM turns WHERE turn_key=?", (key,)).fetchone()
        document = json.loads(row[0]) if row else None
        if required_hash is not None and (document is None or document.get("connection_hash") != required_hash):
            raise LegacyRequestLimits("Original turn with matching limits required")
        return document

    @contextmanager
    def _locked_turn(self, call):
        required_hash = self._legacy_hash(call.connection)
        key = self._turn_key(call)
        with self._lock(key) as acquired:
            if not acquired:
                # A busy lock alone cannot confirm a retired connection.
                if required_hash is not None:
                    with self._db() as db:
                        self._turn_snapshot(db, key, required_hash)
                yield None, None
                return
            yield key, self._read(key, required_hash=required_hash)

    @staticmethod
    def _identity(call):
        if call.context is None:
            raise ValueError("A trusted caller context is required")
        original = call.original_operation_id or call.turn_id or call.operation_id
        if type(original) is not str or re.fullmatch(r"[0-9a-f]{32}", original) is None:
            raise ValueError("An original Reef turn operation is required")
        return [call.context.principal, call.context.scope, call.member_id, call.generation,
                call.connection.connection_id, call.connection.revision, original]

    def _session(self, call):
        session = self.sessions(call)
        if (not isinstance(session, Session) or session.context.principal != call.member_id
                or session.context.scope != call.context.scope):
            raise ValueError("Tools must belong to this member and delegated scope")
        return session

    @staticmethod
    def _allowed(guard, action, arguments):
        try:
            return guard(action, arguments) is True
        except Exception:
            return False

    def _read(self, key, *, audit=False, metadata=False, reader=None, required_hash=None):
        with (reader or self._db)() as db:
            if not metadata:
                db.execute("BEGIN")
            document = self._turn_snapshot(db, key, required_hash)
            if audit and document is not None:
                journal_evidence.restore(db, key, document)
            if document is not None and not metadata:
                journal_evidence.restore_receipts(db, key, document)
        if (document is not None and "transcript_expires" in document
                and not document.get("transcript_expired") and document["transcript_expires"] is not None
                and document["transcript_expires"] <= self.clock()):
            self._save(key, document)
        return document

    def _save(self, key, document, *, admission=False):
        """Check known growth under the write lock before recording new work.

        Settlement and control records must remain writable under pressure.
        Restore the durable checkpoint on refusal, before any dispatch intent.
        """
        with self._db(write=True) as db:
            previous_row = db.execute("SELECT document FROM turns WHERE turn_key=?", (key,)).fetchone()
            previous = json.loads(previous_row[0]) if previous_row else {}
            if previous.get("content_cleared"):
                retained = transcripts.report_after_clear(previous, document)
                db.execute("UPDATE turns SET document=? WHERE turn_key=?", (canonical(retained), key))
                if (document.get("state") != retained["state"] or document.get("phase") != retained["phase"]
                        or admission):
                    document.clear()
                    document.update(retained)
                    return False
                return True
            if "transcript_expires" in previous:
                deadlines = [value for value in (previous["transcript_expires"], document.get("transcript_expires"))
                             if value is not None]
                document["transcript_expires"] = min(deadlines) if deadlines else None
                document["transcript_sources"] = sorted(set(previous.get("transcript_sources", [])
                    + document.get("transcript_sources", [])))
                if previous.get("transcript_expired") or (document["transcript_expires"] is not None
                                                          and document["transcript_expires"] <= self.clock()):
                    terminal = previous.get("transcript_terminal_state") if previous.get("transcript_expired") else previous["state"]
                    journal_evidence.expire(db, key)
                    transcripts.scrub(document, terminal=terminal)
            stored, additions = journal_evidence.pack_receipts(document, previous)
            if admission and not document.get("transcript_expired"):
                old_size = len(previous_row[0])
                increase = max(0, len(canonical(stored)) - old_size) + sum(len(raw) for _, raw in additions)
                # The old running row is already included in rollback_bytes.
                # Include the new bytes both on disk and in a later rewrite.
                needed = 2 * increase
                if previous["state"] != "running":
                    needed += old_size + db.execute("PRAGMA page_size").fetchone()[0]
                if not journal_capacity.writable(db, self.root, self.manager_root, needed):
                    journal_evidence.restore_receipts(db, key, previous)
                    document.clear()
                    document.update(previous)
                    return False
            if self.clear_terminal_content and document["state"] in transcripts.TERMINAL:
                journal_evidence.expire(db, key)
                stored = transcripts.terminal_receipt(document)
            else:
                if additions:
                    db.executemany("INSERT INTO turn_audit VALUES (?,'receipts',?,?)",
                                   ((key, index, raw) for index, raw in additions))
                journal_evidence.separate(db, key, document, stored)
            db.execute("UPDATE turns SET state=?,document=? WHERE turn_key=?",
                       (document["state"], canonical(stored), key))
            return True

    def _save_intent(self, key, document):
        if not self._save(key, document, admission=True):
            self._hold(key, document, "turn_storage_unavailable")
            return False
        return not document.get("transcript_expired")

    def _save_observation(self, call, key, document, result):
        """Fall back to a small terminal receipt only for the same uncommitted intent."""
        try:
            self._save(key, document)
        except (sqlite3.Error, OSError):
            # Commit itself can lose its acknowledgement. Re-read under the
            # turn lock before discarding any output or accounting for usage.
            saved = self._read(key)
            step = document["steps"][-1]
            if (not saved or not saved.get("steps")
                    or saved["steps"][-1].get("dispatch_id") != step["dispatch_id"]):
                raise
            original = saved["steps"][-1]
            if original["phase"] == "completed":
                return
            kind = original.get("kind", "model")
            if (original["phase"] != "dispatched" or not original.get("dispatch_admitted")
                    or saved["phase"] != kind + "_pending" or saved["state"] != "running"):
                raise
            summary = None
            if kind == "compaction":
                saved["compactions"][-1]["state"] = "failed"
                summary = saved["compactions"][-1]["steps"][-1]
            error = result_failure("model_result_storage_unavailable", result)
            self._record_failure(saved, error, summary, call)
            saved.update(phase="failed", state="failed", reason=error.reason)
            # A second storage failure leaves the durable intent unresolved.
            # Never execute a tool from the uncommitted in-memory response.
            self._save(key, saved)
            document.clear()
            document.update(saved)

    def _retained(self, key, document):
        saved = self._read(key, metadata=True)
        if saved is not None and saved.get("transcript_expired"):
            document.clear()
            document.update(saved)
            return False
        return True

    def _tighten_transcript(self, call, document, session):
        callback = getattr(self.memory_context, "transcript_deadline", None)
        dependencies = lineage.dependencies(document.get("context_segments", []))
        dependencies = sorted(set(dependencies + document.get("transcript_sources", [])))
        try:
            value = callback(call, session, dependencies) if callable(callback) else 0
        except Exception:
            value = 0
        value = transcripts.deadline(value, self.clock())
        deadlines = [item for item in (document.get("transcript_expires"), value) if item is not None]
        document["transcript_expires"] = min(deadlines) if deadlines else None
        document["transcript_sources"] = sorted(set(document.get("transcript_sources", [])
            + [token for token in dependencies if token.startswith(("chat:", "invitation:"))]))

    @staticmethod
    def turn_evidence(root, context, member_id, generation, operation_id):
        """Audit one original turn without opening a model, tool or credential.

        Include the identities of all admitted effects, even after transcript
        expiry or a held-turn route repair. Never return transcript contents.
        """
        with recovery_read(Path(root) / "harness.sqlite") as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (2, 3, 4):
                raise ValueError("Unknown harness schema")
            matches = []
            for row in db.execute("SELECT turn_key,identity FROM turns WHERE identity LIKE ?",
                                  ('%,"' + operation_id + '"]',)):
                identity = json.loads(row["identity"])
                if (len(identity) != 7 or identity[:4] != [context.principal, context.scope, member_id, generation]
                        or identity[-1] != operation_id or digest(identity) != row["turn_key"]):
                    raise ValueError("Conflicting turn identity")
                matches.append(row["turn_key"])
            if not matches:
                return None
            key, = matches
            document = json.loads(db.execute("SELECT document FROM turns WHERE turn_key=?", (key,)).fetchone()[0])
        effects = []
        for items, field, kind in ((document["steps"], "dispatch_id", "model"),
                                   (document["calls"], "operation_id", "tool")):
            for item in items:
                if item.get("dispatch_admitted") or item.get("dispatch_state") is not None:
                    effects.append((item[field], item.get("kind", kind), item.get("dispatch_state")))
        return {"state": document["state"], "prompt_hash": document["prompt_hash"], "effects": effects}

    def inspect(self, call):
        """Read a private journal for trusted auditing; never dispatch or renew auth."""
        return self._read(self._turn_key(call), audit=True)

    def _turn_key(self, call):
        identity = self._identity(call)
        key = digest(identity)
        with self._db() as db:
            if db.execute("SELECT 1 FROM turns WHERE turn_key=?", (key,)).fetchone():
                return key
        # A held-only repair retains the original journal and turn identity.
        # The manager remains the sole route authority; this is a bounded alias
        # admitted by its repair hook, not an independent member route.
        with self._db() as db:
            for row in db.execute("SELECT turn_key,identity,document FROM turns"):
                prior = json.loads(row[1])
                if prior[:4] == identity[:4] and prior[-1] == identity[-1]:
                    document = json.loads(row[2])
                    if digest(asdict(call.connection)) in {
                            document["connection_hash"], *(digest(item["connection"])
                            for item in document.get("repairs", []))}:
                        return row[0]
        return key

    def repair(self, call, connection, *, guard):
        """Prepare an idempotent local route change while the task stays held.

        The manager commits its authoritative binding after this hook. A crash
        between stores leaves this inert preparation and the original hold.
        """
        if not self._allowed(guard, "repair", {}):
            return False
        self.validate(connection)
        key = self._turn_key(call)
        with self._lock(key) as acquired:
            if not acquired:
                return False
            document = self._read(key)
            if (document is None or document["state"] != "held"
                    or document.get("transcript_expired")
                    or digest(asdict(call.connection)) not in {
                        document["connection_hash"], *(digest(item["connection"])
                        for item in document.get("repairs", []))}
                    or document["phase"] not in {"ready", "tools", "compaction_ready"}
                    or any(item["phase"] == "dispatched" for item in document["calls"])):
                return False
            change = {"operation_id": call.operation_id, "connection": json.loads(canonical(asdict(connection)))}
            previous = next((item for item in document.get("repairs", [])
                             if item["operation_id"] == call.operation_id), None)
            if previous is not None:
                return previous == change
            if len(document.get("repairs", [])) >= 64 or not self._allowed(guard, "repair", {}):
                return False
            document.setdefault("repairs", []).append(change)
            self._save(key, document)
            self.checkpoint("memory_repair_prepared")
            return True

    def _initial_context(self, call, identity, limit, *, empty_manifest=None):
        # Reuse the previous working context. Its uncompacted evidence remains in
        # that turn's immutable source snapshots and original operation records.
        # The manager's text history is a fallback for an existing external session.
        with self._db() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT turn_key,identity,document FROM turns WHERE state='completed' ORDER BY rowid DESC")
            candidate = None
            for turn_key, previous, raw in rows:
                previous_identity = json.loads(previous)
                if previous_identity[:3] != identity[:3]:
                    continue
                prior = json.loads(raw)
                if empty_manifest is not None:
                    # Unscoped adapter history and stripped or differently bound
                    # turns cannot prove independence from a former chat.
                    if (previous_identity[:-1] != identity[:-1] or prior.get("output_reclaimed")
                            or prior.get("transcript_expired") or "memory" not in prior
                            or "context_segments" not in prior or prior["memory"]["manifest"] != empty_manifest
                            or set(lineage.dependencies(prior["context_segments"])) - {"collection:0", "sources:0"}):
                        return [], None
                    journal_evidence.restore_receipts(db, turn_key, prior)
                    return json_copy(prior["context"], limit), prior.get("context_usage")
                if "memory" in prior:
                    raise ModelStepError("memory_context_required")
                if prior.get("output_reclaimed"):
                    continue
                if candidate is None and previous_identity[:-1] == identity[:-1]:
                    journal_evidence.restore_receipts(db, turn_key, prior)
                    candidate = prior
            if candidate is not None:
                return json_copy(candidate["context"], limit), candidate.get("context_usage")
        if empty_manifest is not None:
            return [], None
        return json_copy(list(call.history), limit), None

    def _prepare_memory(self, call, session, limit, dependencies=None):
        prepare = getattr(self.memory_context, "prepare_for_context", None)
        value = (prepare(call, session, dependencies) if dependencies is not None and callable(prepare)
                 else self.memory_context.prepare(call, session))
        prepared = json_copy(value, limit)
        return lineage.validate(prepared)

    def _refresh_memory(self, call, key, document, session, settings):
        try:
            prepared = self._prepare_memory(call, session,
                settings["max_context_bytes"] + settings["max_response_bytes"] + 1048576,
                lineage.dependencies(document["context_segments"]))
            # Reading the catalog can resolve a previously undiscovered adapter.
            # Pack and dispatch with the same authorized tool declarations.
            tools, bindings = _catalog(session)
            budget = self._input_budget(document)
            compaction = document.get("compaction_policy")
            window = None
            if compaction and budget is None:
                window = ContextCompactionPolicy(**{k: v for k, v in compaction.items() if k != "version"})
            working = [part for part in document["context_segments"] if part["kind"] != "memory"]
            basis = digest([prepared["manifest"], working, tools, document.get("input_budget"),
                            compaction, settings["max_context_bytes"]])
            packing = document.get("memory_packing", {})
            if packing.get("basis") != basis:
                packing = {"basis": basis, "byte_overhead": 0, "token_overhead": 0}
            document["memory_packing"] = packing
            prefer_cues = getattr(self.memory_context, "prefer_cues", None)
            if callable(prefer_cues):
                items = lineage.flatten(working)
                remaining = settings["max_context_bytes"] - capacity.envelope_bytes(items, tools)
                remaining -= packing["byte_overhead"]
                if window is not None:
                    remaining = min(remaining, 4 * (window.usable_tokens - estimate_tokens(items, tools)))
                if budget is not None:
                    remaining = min(remaining, budget.usable_tokens - packing["token_overhead"]
                                    - capacity.measure(items, tools, budget)["input_tokens"])
                prefer_cues(prepared, max(0, remaining))

            def select(segments):
                selected, omitted = capacity.select_memory(segments, tools, budget,
                    settings["max_context_bytes"], byte_overhead=packing["byte_overhead"],
                    token_overhead=packing["token_overhead"],
                    within_window=lambda items: window is None or estimate_tokens(items, tools) < window.usable_tokens)
                document["memory_omitted"] = [segment["dependencies"] for segment in omitted]
                return selected
            lineage.rebuild(document, prepared, select)
            if "transcript_expires" in document:
                self._tighten_transcript(call, document, session)
            if not self._save_intent(key, document):
                return False
            if prepared["manifest"]["required_unavailable"]:
                self._hold(key, document, "required_memory_unavailable")
                return False
            return tools, bindings
        except Exception:
            self._stop(key, document, "failed", "memory_preparation_unavailable")
            return False

    def _memory_allowed(self, call, session, payload, manifest, settings, *, observe=False):
        try:
            if "request_policy" in settings:
                call = replace(call, request_limit_bytes=settings["max_context_bytes"])
            return self.memory_context.check(call, session, payload, manifest) is True
        except Exception:
            if observe:
                raise
            return False

    def _memory_admission(self, call, session):
        admission = getattr(self.memory_context, "admission", None)
        return admission(call, session) if callable(admission) else nullcontext()

    @staticmethod
    def _input_budget(document):
        return InputBudgetPolicy(**document["input_budget"]) if "input_budget" in document else None

    def _fits(self, document, payload, settings, *, request_bytes=None):
        budget = self._input_budget(document)
        if budget is None:
            return (capacity.envelope_bytes(payload["input_items"], payload["tools"]) <= settings["max_context_bytes"]
                    and (request_bytes is None or request_bytes <= settings["max_context_bytes"]))
        return capacity.fits(payload["input_items"], payload["tools"], budget,
                             settings["max_context_bytes"], request_bytes=request_bytes)

    @staticmethod
    def _increase_reserve(saved, observed):
        changed = False
        for name in ("byte_overhead", "token_overhead"):
            if observed[name] > saved.get(name, 0):
                saved[name] = observed[name]
                changed = True
        return changed

    def _repack_optional(self, document, rejection):
        """Use known-unsent serializer evidence to retry a smaller projection.

        Each retry increases an observed reserve and removes optional input.
        No model effect is repeated; a changed context gets a fresh packing basis.
        """
        observed = rejection.get("packing")
        saved = document.get("memory_packing")
        if (observed is None or saved is None or not any(
                part["kind"] == "memory" and not part["required"] for part in document["context_segments"])):
            return False
        return self._increase_reserve(saved, observed)

    @contextmanager
    def _model_guard(self, call, key, session, guard, payload, manifest, document, settings,
                     kind, operation_id):
        """Bind memory admission again after a provider serializes its tools."""
        rejection = {}
        budget = self._input_budget(document)
        def checked(actual, serialized_bytes=None, output_limit=None):
            fits = self._fits(document, actual, settings, request_bytes=serialized_bytes)
            def evaluate(action, arguments):
                if self._interrupted(key, reader=reader) or guard(action, arguments) is not True:
                    return False
                if (not fits
                        or budget is not None and output_limit is not None
                        and output_limit != budget.response_allowance_tokens):
                    rejection["reason"] = "required_memory_overflow" if manifest is not None else "context_budget_exceeded"
                    if budget is not None:
                        before = capacity.measure(payload["input_items"], payload["tools"], budget)
                        after = capacity.measure(actual["input_items"], actual["tools"], budget,
                                                 request_bytes=serialized_bytes)
                        rejection["packing"] = {
                            "byte_overhead": max(0, after["request_bytes"] - before["request_bytes"]),
                            "token_overhead": max(0, after["input_tokens"] - before["input_tokens"])}
                    return False
                if manifest is not None and not self._memory_allowed(
                        call, session, actual, manifest, settings, observe=True):
                    rejection["reason"] = "memory_disclosure_denied"
                    return False
                if action == "model_request":
                    reason = self._dispatch_block(call, kind, operation_id, key=key, reader=reader)
                    if reason:
                        rejection["reason"] = reason
                        if reason in {"dispatch_control_unavailable", "dispatch_admission_unavailable",
                                      "turn_storage_unavailable"}:
                            # The transport owns the delivery phase. Preserve
                            # an unavailable observer separately from denial.
                            raise OSError("Dispatch authority unavailable")
                        return False
                return True
            def allowed(action, arguments):
                with self._memory_admission(call, session):
                    return evaluate(action, arguments)
            return allowed

        allowed = checked(payload)
        allowed.rejection = rejection
        if manifest is not None:
            def for_payload(*, model, endpoint, input_items, tools):
                recipient = manifest["recipient"]
                if model != recipient["model"] or endpoint != recipient["endpoint"]:
                    raise ValueError("Serialized memory recipient differs")
                actual = json_copy({"input_items": input_items, "tools": tools}, settings["max_context_bytes"])
                return checked(actual)
            allowed.for_payload = for_payload
        if budget is not None:
            def for_request(*, model, endpoint, input_items, tools, request_bytes, max_output_tokens):
                if model != call.connection.model:
                    raise ValueError("Serialized model differs")
                if manifest is not None and isinstance(manifest["recipient"], dict) and (
                        endpoint != manifest["recipient"]["endpoint"]):
                    raise ValueError("Serialized memory endpoint differs")
                actual = json_copy({"input_items": input_items, "tools": tools}, settings["max_context_bytes"])
                if max_output_tokens != budget.response_allowance_tokens:
                    rejection["reason"] = "input_budget_unavailable"
                    return lambda *args: False
                return checked(actual, request_bytes, max_output_tokens)
            allowed.for_request = for_request
        # An authority or capacity check may wait on the manager. It must
        # never hold the separate watchdog reader while doing so.
        with self._request_reader() as reader:
            yield allowed

    @contextmanager
    def _lock(self, key):
        """OS-owned locks release on process death; never infer a stale lease."""
        path = self.root / (key + ".lock")
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Redirected harness lock")
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        acquired = False
        try:
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except OSError:
                pass
            yield acquired
        finally:
            if acquired:
                os.lseek(descriptor, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _result(self, call, document, *, confirms=False):
        last = document["steps"][-1] if document.get("steps") else {}
        diagnostic = provider_diagnostic(last.get("provider_observation"))
        return BackendResult(document["state"], session_id=call.session_id or "reef-agent-" +
            digest([call.member_id, call.generation])[:32],
            turn_id=call.original_operation_id or call.turn_id or call.operation_id,
            usage=document.get("usage"), reason=document.get("reason"), confirms_turn=confirms,
            provider_observation=diagnostic if document["state"] in {"held", "failed", "unknown"} else None)

    def open(self, call, emit, guard):
        self.validate(call.connection)
        if not self._allowed(guard, "open", {}):
            return BackendResult("failed", reason="not_authorized")
        self._session(call)
        return BackendResult("ready", session_id="reef-agent-" + digest([
            call.member_id, call.generation, call.context.scope])[:32])

    def _with_topics(self, call, prompt):
        extract = getattr(self.memory_context, "topics", None)
        if not callable(extract):
            return call
        return replace(call, memory_topics=extract(prompt))

    def submit(self, call, prompt, emit, guard):
        if type(prompt) is not str or not prompt:
            return BackendResult("failed", reason="invalid_agent_input")
        with self._locked_turn(call) as (key, document):
            if key is None:
                return BackendResult("running", reason="original_turn_running")
            call = self._with_topics(call, prompt)
            if document is None:
                identity = self._identity(call)
                try:
                    settings = self._settings(call.connection)
                    if self.execution_limits is not None:
                        settings.update(self.execution_limits)
                    self._request_settings(settings, call.connection)
                    limit = settings["max_context_bytes"]
                    if self.compaction_policy is not None or self.memory_context is not None:
                        # A completed output or a tool batch can exceed the next
                        # request's limit. Load bounded history before compacting.
                        limit += settings["max_response_bytes"] + 1048576
                    prepared, history = None, []
                    if self.memory_context is not None:
                        prepared = self._prepare_memory(call, self._session(call), limit)
                        items, context_usage = prepared["items"], None
                        reuse = getattr(self.memory_context, "continue_empty_history", None)
                        if not self.clear_terminal_content and callable(reuse) and reuse(prepared):
                            history, context_usage = self._initial_context(call, identity, limit,
                                empty_manifest=prepared["manifest"])
                            items = list(history)
                    else:
                        items, context_usage = self._initial_context(call, identity, limit)
                    items.append({"role": "user", "content": prompt})
                    json_copy(items, limit)
                except ModelStepError as error:
                    return BackendResult("failed", reason=error.reason)
                except (ValueError, TypeError, RecursionError):
                    return BackendResult("failed", reason="memory_preparation_unavailable"
                                         if self.memory_context is not None else "context_budget_exceeded")
                document = {"state": "running", "phase": "ready", "prompt_hash": digest(prompt),
                    "connection_hash": digest(asdict(call.connection)), "context": items,
                    "model_steps": 0, "tool_calls": 0, "calls": [], "steps": [],
                    "usage": {"input_tokens": 0, "output_tokens": 0}, "created": self.clock(),
                    "final": "", "reason": None}
                if self.dispatch_control is not None:
                    document["dispatch_control"] = self.dispatch_control.identity
                if prepared is not None:
                    document["memory"] = {"version": 2, "manifest": prepared["manifest"]}
                    document["context_segments"] = lineage.selected_segments(prepared)
                    if history:
                        document["context_segments"].extend({"kind": "input", "items": [item],
                            "dependencies": []} for item in history)
                    document["context_segments"].append(
                        {"kind": "input", "items": [{"role": "user", "content": prompt}], "dependencies": []})
                if self.compaction_policy is not None:
                    document["compaction_policy"] = {"version": 2, **asdict(self.compaction_policy)}
                    document["compactions"] = []
                    document["context_usage"] = context_usage
                if self.input_budget is not None:
                    document["input_budget"] = asdict(self.input_budget)
                # Persist absence of limits as explicitly as finite legacy limits.
                document["settings"] = settings
                if callable(getattr(self.memory_context, "transcript_deadline", None)):
                    self._tighten_transcript(call, document, self._session(call))
                if document.get("transcript_expires") is not None and document["transcript_expires"] <= self.clock():
                    transcripts.scrub(document)
                encoded = canonical(document)
                if settings["max_journal_bytes"] is not None and len(encoded) + 32768 > settings["max_journal_bytes"]:
                    return BackendResult("failed", reason="turn_storage_unavailable")
                with self._db(write=True) as db:
                    needed = 2 * len(encoded) + db.execute("PRAGMA page_size").fetchone()[0]
                    if not journal_capacity.writable(db, self.root, self.manager_root, needed):
                        return BackendResult("failed", reason="turn_storage_unavailable")
                    db.execute("INSERT INTO turns(turn_key,identity,state,document) VALUES (?,?,?,?)",
                               (key, canonical(identity), document["state"], encoded))
                self.checkpoint("turn_created")
            elif document["prompt_hash"] != digest(prompt):
                return BackendResult("failed", reason="operation_conflict")
            if document.get("content_cleared"):
                self._restore_dispatch_results(call, key, document)
                return self._result(call, document)
            if document["state"] == "held":
                return self._result(call, document)
            return self._run(call, key, document, emit, guard)

    def resume(self, call, emit, guard):
        with self._locked_turn(call) as (key, document):
            if key is None:
                return BackendResult("running", reason="original_turn_running", confirms_turn=True)
            if document is None:
                return BackendResult("unknown", reason="original_turn_unavailable")
            if document.get("transcript_expired"):
                return self._result(call, document, confirms=True)
            self._restore_dispatch_results(call, key, document)
            if document.get("content_cleared"):
                return self._result(call, document, confirms=True)
            if document["state"] == "held":
                if self._interrupted(key):
                    self._stop(key, document, "cancelled", "interrupted")
                    return self._result(call, document, confirms=True)
                if not self._allowed(guard, "resume", {}):
                    return self._result(call, document, confirms=True)
                document.update(state="running", reason=None)
                if not self._save(key, document, admission=True):
                    return self._result(call, {**document, "reason": "turn_storage_unavailable"}, confirms=True)
            return self._run(call, key, document, emit, guard, confirms=True)

    def _emit_final(self, key, document, emit):
        if self.clear_terminal_content:
            # One stable event identity suffices. Never pass temporary text
            # through the second journal, even during a crash between writes.
            emit({"kind": "output", "text": "", "item_id": key + "-0"})
            self.checkpoint("output_emitted")
            return
        # Stable item IDs let BrainManager deduplicate a crash between emit and return.
        # Observe commits on one connection, without a read transaction across
        # emit. An unchanged journal needs only a deadline check per chunk.
        # Time-limited and revocable transcripts keep per-event publication.
        batch = None if "transcript_expires" in document else getattr_static(emit, "outputs", None)
        pending = []
        with self._db() as watch:
            identity = self.path.lstat()
            version = expires = None
            for index, offset in enumerate(range(0, len(document["final"]), 1000)):
                current = watch.execute("PRAGMA data_version").fetchone()
                if not os.path.samestat(identity, self.path.lstat()) or self.path.resolve() != self.path:
                    raise ValueError("Harness store changed during emission")
                if current != version or expires is not None and self.clock() >= expires:
                    saved = self._read(key)
                    if saved is None:
                        raise ValueError("Missing output evidence")
                    if saved.get("transcript_expired"):
                        document.clear()
                        document.update(saved)
                        return
                    version, expires = current, saved.get("transcript_expires")
                event = {"kind": "output", "text": document["final"][offset:offset + 1000],
                         "item_id": key + "-" + str(index)}
                if callable(batch):
                    pending.append(event)
                    if len(pending) == 16:
                        batch(pending)
                        pending = []
                else:
                    emit(event)
            if pending:
                batch(pending)
        self.checkpoint("output_emitted")

    def _run(self, call, key, document, emit, guard, *, confirms=False):
        if (document["state"] not in transcripts.TERMINAL
                and document.get("dispatch_control") != getattr(self.dispatch_control, "identity", None)):
            # A process-local controller is never reconstructed from the journal.
            return BackendResult("unknown", reason="dispatch_control_unavailable", confirms_turn=confirms)
        if "memory" in document:
            manifest = document["memory"]["manifest"]
            if "wake_sources" in manifest or self.clear_terminal_content:
                call = replace(call, memory_wake_sources=tuple(manifest.get("wake_sources", ())))
        if not getattr(call, "memory_topics", ()):
            for segment in reversed(document.get("context_segments", [])):
                if segment["kind"] == "input" and segment["items"]:
                    request = segment["items"][-1].get("content")
                    if type(request) is str and digest(request) == document["prompt_hash"]:
                        call = self._with_topics(call, request)
                    break
        if not self._retained(key, document):
            return self._result(call, document, confirms=confirms)
        if document["state"] == "unknown" and document.get("reason") == "credential_exchange_unconfirmed":
            return self._result(call, document, confirms=confirms)
        repair = next((item for item in reversed(document.get("repairs", []))
                       if digest(item["connection"]) == digest(asdict(call.connection))), None)
        pending_repair = repair is not None and repair["operation_id"] != document.get("applied_repair")
        if document["connection_hash"] != digest(asdict(call.connection)) or confirms and pending_repair:
            if (not confirms or repair is None
                    or not self._allowed(guard, "resume", {})):
                return BackendResult("unknown", reason="connection_configuration_changed")
            # Only request capacity and recipient may change. Original task
            # limits, elapsed origin, effects and usage are never replenished.
            document["connection_hash"] = digest(asdict(call.connection))
            if self.memory_context is not None:
                try:
                    limit = self.request_policy.max_request_bytes if self.request_policy else MODEL_REQUEST_MAX_BYTES
                    fresh = self._prepare_memory(call, self._session(call), limit)
                except Exception:
                    self._hold(key, document, "memory_preparation_unavailable")
                    return self._result(call, document, confirms=confirms)
                document["memory"]["manifest"]["recipient"] = fresh["manifest"]["recipient"]
            if document["phase"] == "compaction_ready":
                document["compactions"][-1]["state"] = "invalidated"
                document["phase"] = "ready"
            if self.compaction_policy is not None:
                document["compaction_policy"] = {"version": 2, **asdict(self.compaction_policy)}
                document.setdefault("compactions", [])
            else:
                document.pop("compaction_policy", None)
            if self.execution_limits is not None:
                document["settings"]["max_context_bytes"] = self.execution_limits.get("max_context_bytes", 262144)
            if self.input_budget is not None:
                document["input_budget"] = asdict(self.input_budget)
            self._request_settings(document["settings"], call.connection)
            document["applied_repair"] = repair["operation_id"]
            self._save(key, document)
        policy = document.get("compaction_policy")
        if (policy is not None and policy.get("version") != 2
                and document["state"] not in {"completed", "failed", "cancelled"}):
            # Never reinterpret an unsupported intermediate-version checkpoint
            # using new policy semantics or overwrite its original evidence.
            return self._result(call, {**document, "state": "unknown",
                "reason": "compaction_policy_version_unavailable"}, confirms=confirms)
        session = self._session(call)
        settings = document.get("settings") or self._settings(call.connection, legacy=True)
        if "settings" not in document or "max_journal_bytes" not in settings:
            # A missing legacy field predates explicit unlimited snapshots.
            settings["max_journal_bytes"] = call.connection.options.get("max_journal_bytes") or 128 * 1024**2
            document["settings"] = settings
            self._save(key, document)
        while True:
            if not self._retained(key, document):
                return self._result(call, document, confirms=confirms)
            if document["state"] == "held":
                return self._result(call, document, confirms=confirms)
            if document["state"] in {"completed", "failed", "cancelled"}:
                if document["state"] == "completed" or document.get("reason") == "output_truncated":
                    self._emit_final(key, document, emit)
                return self._result(call, document, confirms=confirms)
            if document["phase"] in {"model_pending", "model_unknown", "compaction_pending", "compaction_unknown"}:
                self._observe_dispatch(document["steps"][-1]["dispatch_id"], "unknown")
                # Only an intent without an outcome needs a generic reason.
                # A later lookup cannot refine a classified transport failure.
                if document["state"] != "unknown" or not document.get("reason"):
                    kind = document["phase"].split("_", 1)[0]
                    self._stop(key, document, "unknown", kind + "_outcome_unknown")
                return self._result(call, document, confirms=confirms)
            # Resolve outstanding side effects before honouring interruption or a budget.
            unresolved = next((item for item in document["calls"] if item["phase"] == "dispatched"), None)
            if unresolved is not None:
                if not self._reconcile(call, key, document, unresolved, session):
                    return self._result(call, document, confirms=confirms)
                continue
            if (("memory" in document) != (self.memory_context is not None)
                    or "memory" in document and (document["memory"].get("version") != 2
                                                or "context_segments" not in document)):
                self._stop(key, document, "failed", "memory_context_required")
                continue
            if self._interrupted(key):
                self._stop(key, document, "cancelled", "interrupted")
                continue
            if not self._allowed(guard, "agent_step", {}):
                self._stop(key, document, "failed", "not_authorized")
                continue
            if (settings["max_elapsed_seconds"] is not None
                    and self.clock() - document["created"] >= settings["max_elapsed_seconds"]):
                self._stop(key, document, "failed", "elapsed_budget_exceeded")
                continue
            if settings["max_total_tokens"] is not None and sum(document["usage"].values()) >= settings["max_total_tokens"]:
                self._stop(key, document, "failed", "observed_token_budget_exceeded")
                continue
            if not self._journal_available(document, settings):
                self._hold(key, document, "turn_storage_unavailable")
                continue
            if self.memory_context is not None and self.input_budget is not None and "input_budget" not in document:
                document.setdefault("settings", settings)
                self._hold(key, document, "input_budget_unavailable")
                continue
            catalog = None
            if self.memory_context is not None:
                catalog = self._refresh_memory(call, key, document, session, settings)
                if not catalog:
                    continue
            pending = next((item for item in document["calls"] if item["phase"] == "queued"), None)
            if pending is not None:
                if (settings["max_tool_calls"] is not None
                        and document["tool_calls"] >= settings["max_tool_calls"]):
                    self._stop(key, document, "failed", "tool_budget_exceeded")
                    continue
                if not self._execute(call, key, document, pending, session, guard):
                    return self._result(call, document, confirms=confirms)
                continue
            if settings["max_model_steps"] is not None and document["model_steps"] >= settings["max_model_steps"]:
                self._stop(key, document, "failed", "model_step_budget_exceeded")
                continue
            tools, bindings = catalog or _catalog(session)
            payload = {"input_items": document["context"], "tools": tools}
            fits = self._fits(document, payload, settings)
            if document.get("compaction_policy") is not None:
                policy = ContextCompactionPolicy(**{name: value for name, value
                    in document["compaction_policy"].items() if name != "version"})
                already_compacted = (document.get("compactions")
                    and document["compactions"][-1].get("state") == "completed"
                    and document["compactions"][-1].get("context_hash") == digest(document["context"]))
                if (document["phase"] == "compaction_ready"
                        or not fits or not already_compacted and context_tokens(document, tools) >= policy.trigger_tokens):
                    compacted = self._compact(call, key, document, tools, settings, policy, guard, session)
                    if compacted is False:
                        return self._result(call, document, confirms=confirms)
                    if compacted is True:
                        continue
            if not fits:
                if self.memory_context is not None:
                    self._hold(key, document, "required_memory_overflow")
                else:
                    self._stop(key, document, "failed", "context_budget_exceeded")
                continue
            try:
                inputs, definitions = json_copy([document["context"], tools], settings["max_context_bytes"])
            except (ValueError, TypeError, RecursionError):
                self._stop(key, document, "failed", "context_budget_exceeded")
                continue
            payload = {"input_items": inputs, "tools": definitions}
            manifest = None
            if self.memory_context is not None:
                manifest = lineage.payload_manifest(document, "inference")
                if not self._memory_allowed(call, session, payload, manifest, settings):
                    self._hold(key, document, "memory_disclosure_denied")
                    continue
            document.update(state="running", phase="model_pending", reason=None)
            document["model_steps"] += 1
            document["steps"].append({"index": document["model_steps"], "tools": tools, "phase": "dispatched"})
            dispatch_id = digest([key, "model", len(document["steps"])])[:32]
            document["steps"][-1]["dispatch_id"] = dispatch_id
            if manifest is not None:
                document["steps"][-1].update(memory_manifest=manifest, payload_hash=digest(payload),
                                             input_items=payload["input_items"])
            if not self._save_intent(key, document):
                continue
            self.checkpoint("model_intent")
            if self._interrupted(key):
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                self._stop(key, document, "cancelled", "interrupted")
                continue
            if reason := self._dispatch_block(call, "model", dispatch_id):
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                self._hold(key, document, reason)
                continue
            self._admit_inference(call, key, document)
            trace_n = None
            try:
                with self._model_guard(call, key, session, guard, payload, manifest, document, settings,
                                       "model", dispatch_id) as model_guard:
                    if self.trace is not None:
                        trace_n = self.trace.request(
                            {"model": call.connection.model, "input": payload["input_items"], "tools": payload["tools"]},
                            "input",
                            turn=document["model_steps"],
                        )
                    result = self._infer(call, key, document, settings, model_guard, payload)
            except (AuthRequired, ModelRequestBlocked) as error:
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=False, error=type(error).__name__)
                self._provider_refused(call, key, document, error)
                return self._result(call, document, confirms=confirms)
            except RefreshUnknown:
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=False, error="RefreshUnknown")
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                self._stop(key, document, "unknown", "credential_exchange_unconfirmed")
                self._dispatch_finished(call, key, document, "model", dispatch_id, "unknown")
                return self._result(call, document, confirms=confirms)
            except ModelStepError as error:
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=False, error=error.reason, uncertain=error.uncertain)
                if error.reason == "model_result_withheld" and not error.uncertain:
                    self._withhold_result(call, key, document, error, session, settings)
                    return self._result(call, document, confirms=confirms)
                if not error.uncertain and self._interrupted(key):
                    document["phase"] = "ready"
                    self._record_failure(document, error, call=call)
                    self._stop(key, document, "cancelled", "interrupted")
                    self._dispatch_finished(call, key, document, "model", dispatch_id, "settled")
                    continue
                if not error.uncertain and error.delivery != "response_received" and model_guard.rejection:
                    document["phase"] = "ready"
                    document["steps"][-1]["phase"] = "not_sent"
                    document["model_steps"] -= 1
                    if self._repack_optional(document, model_guard.rejection):
                        self._save(key, document)
                        self._dispatch_finished(call, key, document, "model", dispatch_id, "settled")
                        continue
                    self._hold(key, document, model_guard.rejection["reason"])
                    self._dispatch_finished(call, key, document, "model", dispatch_id, "settled")
                    continue
                if not error.uncertain and error.reason in _PROVIDER_HOLDS:
                    self._provider_refused(call, key, document, error)
                    return self._result(call, document, confirms=confirms)
                self._record_failure(document, error, call=call)
                document["phase"] = "model_unknown" if error.uncertain else "failed"
                self._stop(key, document, "unknown" if error.uncertain else "failed", error.reason)
                self._dispatch_finished(call, key, document, "model", dispatch_id,
                                        "unknown" if error.uncertain else "settled")
                return self._result(call, document, confirms=confirms)
            except Exception as error:
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=False, error=type(error).__name__, uncertain=True)
                document["phase"] = "model_unknown"
                self._stop(key, document, "unknown", "model_outcome_unknown")
                self._dispatch_finished(call, key, document, "model", dispatch_id, "unknown")
                return self._result(call, document, confirms=confirms)
            try:
                self._accept_model(key, document, result, bindings, session, settings)
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=document["state"] != "failed", output=document["steps"][-1]["output"],
                                        usage=result.get("usage"), response_id=result.get("response_id"),
                                        stop_reason=result.get("stop_reason"))
            except (ValueError, KeyError, TypeError, RecursionError):
                if self.trace is not None and trace_n is not None:
                    self.trace.response(trace_n, ok=False, error="invalid_model_output")
                # The response arrived even when none of its fields are usable.
                document["steps"][-1]["phase"] = "completed"
                document.update(state="failed", phase="failed", reason="invalid_model_output")
            self._save_observation(call, key, document, result)
            self._dispatch_finished(call, key, document, "model", dispatch_id, "settled")
            self.checkpoint("model_saved")

    def _compact(self, call, key, document, tools, settings, policy, guard, session):
        """One journaled summary step, or the atomic installation of its result."""
        records = document["compactions"]
        if document["phase"] != "compaction_ready":
            try:
                options = {}
                if "context_segments" in document:
                    indexed = lineage.positions(document["context_segments"])
                    options = {"pinned_indices": [index for index, segment in enumerate(indexed)
                                if segment["kind"] in {"memory", "operation"}],
                               "request_index": max(index for index, segment in enumerate(indexed)
                                                    if segment["kind"] == "input")}
                plan = build_plan(document["context"], tools, policy, settings["max_context_bytes"],
                                  input_budget=self._input_budget(document), **options)
            except ModelStepError as error:
                if (error.reason in {"compaction_pinned_context_too_large", "compaction_no_reducible_history",
                                     "compaction_input_too_large"}
                        and self._fits(document, {"input_items": document["context"], "tools": tools}, settings)
                        and (self._input_budget(document) is not None
                             or context_tokens(document, tools) < policy.usable_tokens)):
                    # A long new objective or indivisible exchange may still fit
                    # a normal request. Compression must not break that request.
                    return None
                if self.memory_context is not None and error.reason in {
                        "compaction_pinned_context_too_large", "compaction_no_reducible_history",
                        "compaction_input_too_large"}:
                    self._hold(key, document, "required_memory_overflow")
                else:
                    self._stop(key, document, "failed", error.reason)
                return False
            plan.update(source_context=json_copy(document["context"],
                            settings["max_context_bytes"] + settings["max_response_bytes"] + 1048576),
                        source_hash=digest(document["context"]),
                        before_bytes=request_bytes(document["context"], tools),
                        before_tokens=context_tokens(document, tools), steps=[])
            if "context_segments" in document:
                plan.update(source_segments=json_copy(document["context_segments"],
                    settings["max_context_bytes"] + settings["max_response_bytes"] + 1048576), summary_dependencies=[])
            if not self._journal_available(document, settings, extra=plan):
                self._hold(key, document, "turn_storage_unavailable")
                return False
            records.append(plan)
            document["phase"] = "compaction_ready"
            if not self._save_intent(key, document):
                return False
            self.checkpoint("compaction_planned")
            return True
        plan = records[-1]
        if plan["next_group"] == len(plan["groups"]):
            compacted = replacement(plan, plan["summary"])
            replacement_segments = None
            if "source_segments" in plan:
                source = plan["source_segments"]
                prefix = lineage.projected(source, plan["instruction_indices"] + plan["pinned_indices"])
                summary_item = compacted[len(plan["instruction_indices"]) + len(plan["pinned_indices"])]
                replacement_segments = prefix + [{"kind": "summary", "items": [summary_item],
                    "dependencies": plan["summary_dependencies"]}] + lineage.projected(source, plan["retained_indices"])
                manifest = lineage.payload_manifest(document, "summary_install", lineage.dependencies(replacement_segments))
                if not self._memory_allowed(call, session, {"input_items": compacted, "tools": tools}, manifest, settings):
                    self._hold(key, document, "memory_disclosure_denied")
                    return False
            size = request_bytes(compacted, tools)
            tokens = estimate_tokens(compacted, tools)
            if (digest(document["context"]) != plan["source_hash"]
                    or size > settings["max_context_bytes"]
                    or (not self._fits(document, {"input_items": compacted, "tools": tools}, settings)
                        if self._input_budget(document) is not None else tokens >= policy.trigger_tokens)
                    or tokens >= plan["before_tokens"]):
                self._stop(key, document, "failed", "compaction_replacement_invalid")
                return False
            # One SQLite commit saves the source snapshot, result and new working
            # context. A restart can never observe a half-installed replacement.
            document["context"] = compacted
            if replacement_segments is not None:
                document["context_segments"] = replacement_segments
            document["context_usage"] = None
            plan.update(state="completed", after_bytes=size, after_tokens=tokens, context_hash=digest(compacted))
            document.update(state="running", phase="ready", reason=None)
            self._save(key, document)
            self.checkpoint("compaction_applied")
            return True
        try:
            inputs, group_count = summary_request(plan, policy, settings["max_context_bytes"],
                                                input_budget=self._input_budget(document))
        except ModelStepError as error:
            if self.memory_context is not None and error.reason == "compaction_input_too_large":
                self._hold(key, document, "required_memory_overflow")
            else:
                self._stop(key, document, "failed", error.reason)
            return False
        manifest = None
        payload = {"input_items": inputs, "tools": []}
        if not self._fits(document, payload, settings):
            self._hold(key, document, "required_memory_overflow") if self.memory_context is not None else self._stop(
                key, document, "failed", "context_budget_exceeded")
            return False
        if "source_segments" in plan:
            indices = [index for group in plan["group_indices"][plan["next_group"]:plan["next_group"] + group_count]
                       for index in group] + [plan["request_index"]]
            dependencies = lineage.dependencies(lineage.projected(plan["source_segments"], indices))
            dependencies = sorted(set(dependencies + plan["summary_dependencies"]))
            manifest = lineage.payload_manifest(document, "compaction", dependencies)
            if not self._memory_allowed(call, session, payload, manifest, settings):
                self._hold(key, document, "memory_disclosure_denied")
                return False
        step = {"index": document["model_steps"] + 1, "kind": "compaction",
                "input_items": inputs, "tools": [], "phase": "dispatched", "group_count": group_count}
        dispatch_id = digest([key, "compaction", len(document["steps"]) + 1])[:32]
        step["dispatch_id"] = dispatch_id
        if manifest is not None:
            step.update(memory_manifest=manifest, payload_hash=digest(payload))
        plan["steps"].append(step)
        # Keep a separate copy in the general step audit, as with business steps.
        document["steps"].append(dict(step))
        document["model_steps"] += 1
        document.update(state="running", phase="compaction_pending", reason=None)
        if not self._save_intent(key, document):
            return False
        self.checkpoint("compaction_intent")
        if self._interrupted(key):
            step["phase"] = document["steps"][-1]["phase"] = "not_sent"
            document["model_steps"] -= 1
            document["phase"] = "compaction_ready"
            self._stop(key, document, "cancelled", "interrupted")
            return False
        if reason := self._dispatch_block(call, "compaction", dispatch_id):
            step["phase"] = document["steps"][-1]["phase"] = "not_sent"
            document["model_steps"] -= 1
            document["phase"] = "compaction_ready"
            self._hold(key, document, reason)
            return False
        step["dispatch_admitted"] = True
        self._admit_inference(call, key, document)
        try:
            with self._model_guard(call, key, session, guard, payload, manifest, document, settings,
                                   "compaction", dispatch_id) as model_guard:
                result = self._infer(call, key, document, settings, model_guard, payload, summary_step=step)
        except (AuthRequired, ModelRequestBlocked) as error:
            self._provider_refused(call, key, document, error)
            return False
        except RefreshUnknown:
            step["phase"] = document["steps"][-1]["phase"] = "not_sent"
            document["model_steps"] -= 1
            document["phase"] = "compaction_ready"
            self._stop(key, document, "unknown", "credential_exchange_unconfirmed")
            self._dispatch_finished(call, key, document, "compaction", dispatch_id, "unknown")
            return False
        except ModelStepError as error:
            if error.reason == "model_result_withheld" and not error.uncertain:
                self._withhold_result(call, key, document, error, session, settings, step)
                return False
            if not error.uncertain and self._interrupted(key):
                self._record_failure(document, error, step, call=call)
                document["phase"] = "compaction_ready"
                self._stop(key, document, "cancelled", "interrupted")
                self._dispatch_finished(call, key, document, "compaction", dispatch_id, "settled")
                return False
            if not error.uncertain and error.delivery != "response_received" and model_guard.rejection:
                step["phase"] = document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                document["phase"] = "compaction_ready"
                overhead = model_guard.rejection.get("packing")
                if overhead is not None and self._increase_reserve(plan.setdefault("request_overhead", {}), overhead):
                    self._save(key, document)
                    self._dispatch_finished(call, key, document, "compaction", dispatch_id, "settled")
                    return True
                self._hold(key, document, model_guard.rejection["reason"])
                self._dispatch_finished(call, key, document, "compaction", dispatch_id, "settled")
                return False
            if not error.uncertain and error.reason in _PROVIDER_HOLDS:
                self._provider_refused(call, key, document, error)
                return False
            self._record_failure(document, error, step, call=call)
            document["phase"] = "compaction_unknown" if error.uncertain else "failed"
            plan["state"] = "unknown" if error.uncertain else "failed"
            self._stop(key, document, "unknown" if error.uncertain else "failed", error.reason)
            self._dispatch_finished(call, key, document, "compaction", dispatch_id,
                                    "unknown" if error.uncertain else "settled")
            return False
        except Exception:
            document["phase"], plan["state"] = "compaction_unknown", "unknown"
            self._stop(key, document, "unknown", "compaction_outcome_unknown")
            self._dispatch_finished(call, key, document, "compaction", dispatch_id, "unknown")
            return False
        try:
            result = json_copy(result, settings.get("max_result_bytes", settings["max_response_bytes"]))
            self._record_usage(document, step, result)
            step.update(output=result.get("output"), response_id=result.get("response_id"))
            if result.get("status") == "incomplete" and result.get("stop_reason") in INCOMPLETE_STOP_REASONS:
                step.update(status="incomplete", stop_reason=result["stop_reason"])
            document["steps"][-1].update(step)
            summary, _ = accept_summary(result, settings.get("max_result_bytes", settings["max_response_bytes"]))
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError):
            step["phase"] = document["steps"][-1]["phase"] = "completed"
            plan["state"] = "failed"
            document.update(phase="failed", state="failed", reason="invalid_compaction_output")
            self._save_observation(call, key, document, result)
            self._dispatch_finished(call, key, document, "compaction", dispatch_id, "settled")
            return False
        if "chunks" in plan:  # Continue an older, already materialized journal.
            plan["chunks"].append(inputs)
        if manifest is not None:
            plan["summary_dependencies"] = manifest["dependencies"]
        plan.update(summary=summary, next_chunk=plan["next_chunk"] + 1,
                    next_group=plan["next_group"] + group_count)
        document.update(state="running", phase="compaction_ready", reason=None)
        self._save_observation(call, key, document, result)
        self._dispatch_finished(call, key, document, "compaction", dispatch_id, "settled")
        self.checkpoint("compaction_response_saved")
        return document["state"] == "running"

    def _withhold_result(self, call, key, document, error, session, settings, summary_step=None):
        """Settle verified usage before refreshing the dependencies of a held turn."""
        self._record_failure(document, error, summary_step, call=call)
        if summary_step is not None:
            document["compactions"][-1]["state"] = "invalidated"
        document.update(phase="ready", context_usage=None)
        self._hold(key, document, "memory_disclosure_denied")
        kind = "compaction" if summary_step is not None else "model"
        self._dispatch_finished(call, key, document, kind, document["steps"][-1]["dispatch_id"], "settled")
        self._refresh_memory(call, key, document, session, settings)

    @staticmethod
    def _stream_observation(error, call=None):
        raw = getattr(error, "stream_observation", None)
        if type(raw) is not dict:
            return None
        if call is not None:
            raw = {**raw, "operation_id": call.original_operation_id or call.operation_id,
                   "model": call.connection.model}
        return stream_diagnostic(raw)

    @staticmethod
    def _record_failure(document, error, summary_step=None, call=None):
        """Only positive preflight evidence can release a reserved model step."""
        step = document["steps"][-1]
        if diagnostic := provider_diagnostic(getattr(error, "provider_observation", None)):
            step["provider_observation"] = diagnostic
        if observation := ReefAgentBackend._stream_observation(error, call):
            step["stream_observation"] = observation
        if error.delivery:
            step["delivery"] = error.delivery
        refused = (error.reason in {"model_response_empty", "model_response_failed"}
                   and error.delivery == "response_received" and not error.uncertain)
        if (hasattr(error, "confirmed_usage") and
                (refused or error.reason in {"model_result_too_large", "model_result_storage_unavailable",
                                             "model_result_withheld", "model_permission_revoked",
                                             "dispatch_admission_denied", "dispatch_control_unavailable"})):
            # Usage can be confirmed even while a revoked operation remains unknown.
            ReefAgentBackend._add_usage(document, step, error.confirmed_usage)
        if error.delivery in {"local", "not_sent"} and not error.uncertain and not step.get("possible_duplicate_charge"):
            document["model_steps"] -= 1
            step["phase"] = "not_sent"
        elif not error.uncertain:
            step["phase"] = "completed"
        if summary_step is not None:
            summary_step.update(step)

    def _provider_refused(self, call, key, document, error):
        """Checkpoint the refusal and its settlement before notifying the owner."""
        step = document["steps"][-1]
        kind = step.get("kind", "model")
        if diagnostic := provider_diagnostic(getattr(error, "provider_observation", None)):
            step["provider_observation"] = diagnostic
        if observation := self._stream_observation(error, call):
            step["stream_observation"] = observation
        credential_error = isinstance(error, AuthRequired)
        missing = credential_error and str(error) != "model_credential_rejected"
        reason = "credential_required" if credential_error else error.reason
        # The trusted adapter can confirm a pending credential exchange
        # preceded model dispatch. A raw RefreshUnknown has no such guarantee.
        refused_before_send = missing or isinstance(error, ModelRequestBlocked) or reason == "credential_exchange_unconfirmed"
        not_sent = refused_before_send and not step.get("possible_duplicate_charge")
        if not_sent:
            document["model_steps"] -= 1
        step.update(phase="not_sent" if not_sent else "completed", rejection_reason=reason,
                    delivery="not_sent" if not_sent else "response_received",
                    dispatch_state="settled")
        if kind == "compaction":
            document["compactions"][-1]["steps"][-1].update(step)
            document["phase"] = "compaction_ready"
        else:
            document["phase"] = "ready"
        if self._interrupted(key):
            self._stop(key, document, "cancelled", "interrupted")
        elif missing and not document["model_steps"] and not document["calls"]:
            self._stop(key, document, "auth_required", reason)
        else:
            self._hold(key, document, reason)
        self._dispatch_finished(call, key, document, kind, step["dispatch_id"], "settled")

    def _stop(self, key, document, state, reason):
        document.update(state=state, reason=reason)
        self._save(key, document)

    def _hold(self, key, document, reason):
        """Known local deferral: preserve the continuation and cumulative work."""
        document["hold"] = {"reason": reason, "phase": document["phase"]}
        self._stop(key, document, "held", reason)
        self.checkpoint("memory_held")

    @staticmethod
    def _read_interruption(db, key):
        row = db.execute("SELECT EXISTS(SELECT 1 FROM interruptions WHERE turn_key=?) OR "
                         "EXISTS(SELECT 1 FROM turns WHERE turn_key=? AND interrupted=1)",
                         (key, key)).fetchone()
        return bool(row[0])

    @contextmanager
    def _request_reader(self):
        """One read-only connection per store and observer, never a cached snapshot."""
        # Capacity can inspect both stores on the same thread. A transport
        # may also check for interruption from a different thread.
        lock = threading.RLock()
        with ExitStack() as stack:
            def connect(path):
                safe_directory(path.parent)
                if path.resolve(strict=True) != path or not path.is_file():
                    raise ValueError("Request store is missing or redirected")
                identity = path.lstat()
                # Poll cadence is not the allowed SQLite contention window.
                # Split the ordinary five-second read wait over the first
                # observation and one busy retry. Control reads still use zero.
                db = stack.enter_context(closing(sqlite3.connect(
                    path.as_uri() + "?mode=ro", uri=True, isolation_level=None,
                    check_same_thread=False, timeout=sqlite_busy_timeout(5 / 2))))
                db.execute("PRAGMA trusted_schema=OFF")
                return identity, db

            handles = {self.path: connect(self.path)}
            active = True

            @contextmanager
            def reader(manager_root=None):
                with lock:
                    if not active:
                        raise OSError("Request has ended")
                    path = self.path
                    if manager_root is not None:
                        transcripts.private_uri(manager_root, "brains.sqlite")
                        path = manager_root / "brains.sqlite"
                    if path not in handles:
                        handles[path] = connect(path)
                    identity, db = handles[path]
                    if not os.path.samestat(identity, path.lstat()):
                        raise OSError("Request store changed during active request")
                    yield db

            try:
                yield reader
            finally:
                with lock:
                    active = False

    def _interrupted(self, key, *, reader=None):
        with (reader or self._db)() as db:
            return self._read_interruption(db, key)

    @staticmethod
    def _record_usage(document, step, result):
        """Retain verified counters even if the completed output is unusable locally."""
        if type(result) is not dict:
            raise ValueError("Invalid model result")
        usage = ReefAgentBackend._add_usage(document, step, result.get("usage"))
        step["phase"] = "completed"
        return usage

    @staticmethod
    def _add_usage(document, step, counters):
        usage = usage_counters(counters)
        if usage is None:
            raise ValueError("Invalid model usage")
        # Keep missing counters absent. Turn totals alone cannot reconcile
        # individual model requests with the transport's usage records.
        step["usage"] = usage
        for name, count in usage.items():
            document["usage"][name] += count
        return usage

    def _accept_model(self, key, document, result, bindings, session, settings):
        usage = self._record_usage(document, document["steps"][-1], result)
        limit = settings.get("max_result_bytes", settings["max_response_bytes"])
        output = result["output"] if "max_result_bytes" in settings else json_copy(result["output"], limit)
        truncated = result.get("status") == "incomplete"
        if (type(output) is not list or any(type(item) is not dict for item in output)
                or not output and not truncated
                or truncated and result.get("stop_reason") not in INCOMPLETE_STOP_REASONS
                or not truncated and ("stop_reason" in result or result.get("status", "completed") != "completed")):
            raise ValueError("Invalid model output or stop reason")
        if truncated:
            # Discard the entire action batch, even apparently complete calls.
            output = [item for item in output if item.get("type") == "message"]
        calls, texts = [], []
        identifiers = {item["call_id"] for item in document["calls"]}
        dependencies = (document["steps"][-1]["memory_manifest"]["dependencies"]
                        if "context_segments" in document else None)
        for item in output:
            kind = item.get("type")
            if kind == "function_call":
                call_id = item.get("call_id")
                if (type(call_id) is not str or not call_id or not call_id.isprintable()
                        or len(call_id) > 200 or call_id in identifiers
                        or type(item.get("name")) is not str
                        or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item["name"]) is None
                        or type(item.get("arguments")) is not str
                        or item.get("namespace", "reef") != "reef"
                        or item.get("status", "completed") != "completed"):
                    raise ValueError("Malformed or duplicate tool call")
                identifiers.add(call_id)
                binding = bindings.get(item["name"])
                operation_id = digest([key, call_id])[:32]
                reference = None
                if binding and binding["mutating"]:
                    reference = {"principal": session.context.principal, "scope": session.context.scope,
                        "capability": binding["capability"], "version": binding["version"],
                        "operation_id": operation_id}
                calls.append({"call_id": call_id, "name": item["name"], "arguments": item["arguments"],
                    "binding": binding, "operation_id": operation_id, "reference": reference,
                    "phase": "queued", "result": None})
                if dependencies is not None:
                    calls[-1].update(dependencies=dependencies, context_step=document["model_steps"])
            elif kind == "message":
                if (item.get("role") != "assistant" or type(item.get("content")) is not list
                        or not truncated and item.get("status", "completed") != "completed"):
                    raise ValueError("Invalid assistant message")
                for part in item["content"]:
                    if type(part) is not dict:
                        raise ValueError("Invalid message content")
                    if part.get("type") == "output_text" and type(part.get("text")) is str:
                        texts.append(part["text"])
                    elif part.get("type") == "refusal" and type(part.get("refusal")) is str:
                        texts.append(part["refusal"])
                    else:
                        raise ValueError("Unsupported message content")
            elif kind != "reasoning":
                raise ValueError("Unsupported model action")
        if truncated:
            document["steps"][-1].update(status="incomplete", delivery="response_received",
                                         stop_reason=result["stop_reason"], output=output,
                                         response_id=result.get("response_id"))
            joined = "".join(texts)
            if unparsed_tool_syntax(joined):
                document["diagnostic"] = {"kind": "unparsed_tool_syntax", "text": joined}
                joined = ""
            document.update(state="failed", phase="failed", reason="output_truncated", final=joined)
            return
        document["context"].extend(output)
        if dependencies is not None:
            document["context_segments"].append({"kind": "model", "step": document["model_steps"],
                "items": json_copy(output, limit), "dependencies": dependencies})
        if document.get("compaction_policy") and "input_tokens" in usage and "output_tokens" in usage:
            document["context_usage"] = {"tokens": usage["input_tokens"] + usage["output_tokens"],
                "item_count": len(document["context"]),
                "tools_tokens": estimate_tokens([], document["steps"][-1]["tools"])}
        document["calls"].extend(calls)
        document["steps"][-1].update(output=output, response_id=result.get("response_id"))
        if self.progress_reminder is not None:
            self.progress_reminder.observe("".join(texts))
            if calls:
                reminder_note = self.progress_reminder.note()
                if reminder_note:
                    document["pending_progress_note"] = reminder_note
        if calls:
            document.update(state="running", phase="tools")
        elif unparsed_tool_syntax("".join(texts)):
            # Keep the raw syntax as private journal evidence. It is not a
            # conversational final and must not be forwarded into chat.
            joined = "".join(texts)
            document["diagnostic"] = {"kind": "unparsed_tool_syntax", "text": joined}
            if document.get("unparsed_tool_feedback"):
                document.update(state="completed", phase="complete", final="")
            else:
                feedback = {"role": "user", "content": json.dumps({
                    "type": "unparsed_tool_syntax", "continuity": "Self",
                    "note": "Unparsed tool-call syntax was kept in this private turn "
                            "and was not sent to any conversation."}, sort_keys=True)}
                document["context"].append(feedback)
                if "context_segments" in document:
                    document["context_segments"].append(
                        {"kind": "input", "items": [feedback], "dependencies": []})
                document["unparsed_tool_feedback"] = True
                document.update(state="running", phase="ready", final="")
        elif "".join(texts).strip():
            document.update(state="completed", phase="complete", final="".join(texts))
        else:
            raise ValueError("No final output or tool call")

    def _meter_note(self, call, document):
        try:
            tools_list = document["steps"][-1]["tools"] if document.get("steps") else ()
            usage = document.get("usage") or {}
            in_tok = int(usage.get("input_tokens", 0))
            out_tok = int(usage.get("output_tokens", 0))
            started = document.get("created")
            elapsed = max(0.0, float(self.clock()) - float(started)) if started is not None else 0.0
            budget = self._input_budget(document)
            window = budget.context_window_tokens if budget is not None else None
            meter = TurnMeter(
                turn=int(document.get("model_steps", 0)),
                context_tokens=int(context_tokens(document, tools_list)),
                context_window=window,
                input_tokens=in_tok,
                cached_tokens=0,
                output_tokens=out_tok,
                cost_usd=estimate_cost_usd(call.connection.model or "", input_tokens=in_tok, output_tokens=out_tok),
                elapsed_seconds=elapsed,
            )
            return format_status_line(meter)
        except Exception:
            # Optional telemetry cannot invalidate a completed effect.
            return None

    def _record_tool(self, key, document, item, outcome, call, session, *, arguments=None, local=False):
        item.update(phase="complete", result=outcome)
        encoded = canonical(outcome)
        if self.tool_output_max_chars is not None:
            encoded = truncate_middle(encoded, self.tool_output_max_chars)
        result = {"type": "function_call_output", "call_id": item["call_id"], "output": encoded}
        notes = []
        all_done = all(entry.get("phase") == "complete" for entry in document.get("calls", ()))
        if all_done and self.turn_meter:
            if note := self._meter_note(call, document):
                notes.append(note)
        if all_done and document.get("pending_progress_note"):
            notes.append(document.pop("pending_progress_note"))
        note_item = (
            {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "\n".join(notes)}]}
            if notes
            else None
        )
        if local and outcome["reason"] in {"invalid_arguments", "tool_arguments_too_large", "command_too_large"}:
            # Keep the call/output pair protocol-valid. The original model
            # observation stays in the audit journal, never in this next send.
            groups = (document["context"],) if "context_segments" not in document else (
                segment["items"] for segment in document["context_segments"]
                if segment.get("step") == item["context_step"])
            for group in groups:
                # IDs are unique within this turn only. Its call follows
                # any inherited exchange with the same provider ID.
                for index in range(len(group) - 1, -1, -1):
                    part = group[index]
                    if part.get("type") == "function_call" and part.get("call_id") == item["call_id"]:
                        group[index] = {**part, "arguments": "{}"}
                        break
        if "context_segments" in document:
            try:
                # A local rejection contains no observation from the tool.
                # Inherited model dependencies still apply to the whole step.
                extra = [] if local else lineage.tokens(self.memory_context.dependencies(
                    call, session, item["binding"],
                    arguments if arguments is not None else _arguments(item["arguments"]), outcome))
            except Exception:
                # The original operation is already resolved. Keep its evidence,
                # but an unclassified result must never become model context.
                extra = ["unavailable:" + item["call_id"]]
            segment = next((part for part in document["context_segments"]
                            if part.get("step") == item["context_step"]), None)
            if segment is not None:
                segment["items"].append(result)
                if note_item is not None:
                    segment["items"].append(note_item)
                segment["dependencies"] = sorted(set(segment["dependencies"] + extra))
            item["observation_dependencies"] = extra
            document["context"] = lineage.flatten(document["context_segments"])
        else:
            document["context"].append(result)
            if note_item is not None:
                document["context"].append(note_item)
        document.update(state="running", phase="ready", reason=None)
        if "transcript_expires" in document and not document.get("transcript_expired"):
            self._tighten_transcript(call, document, session)
        self._save(key, document)
        self.checkpoint("tool_saved")

    def _guest_tool(self, item):
        return self.guest_workspace and item["binding"]["capability"] == "workspace"

    @staticmethod
    def _guest_unknown(item, observation=None):
        # Bind the observation to the original call. A nonterminal guest reply
        # cannot establish success or authorize a replacement operation.
        if (item["binding"]["action"] == "run" and item.get("reference") is not None
                and observation is not None and observation.get("operation") == item["reference"]
                and observation.get("status") == "unknown" and observation.get("reason") == "guest_command_pending"):
            run_id = item["operation_id"]
            return response("unknown", "guest_command_pending", item["reference"], {
                "state": "pending", "run_id": run_id, "do_not_retry": True,
                "stdout_path": f".reef-run-{run_id}/stdout", "stderr_path": f".reef-run-{run_id}/stderr"})
        return response("unknown", "guest_operation_unconfirmed_do_not_retry", item["reference"])

    def _local_query(self, item):
        # Only the trusted command binding recorded before dispatch can
        # establish that the call had no durable effect. A missing reference
        # alone proves nothing. Guest observations have a separate contract.
        binding = item.get("binding")
        return (type(binding) is dict and binding.get("mutating") is False
                and item.get("reference") is None and not self._guest_tool(item))

    def _finish_lost_query(self, call, key, document, item):
        item.update(phase="complete", result=response("unknown", "tool_read_unavailable"))
        if self._interrupted(key):
            self._stop(key, document, "cancelled", "interrupted")
        else:
            self._stop(key, document, "failed", "tool_read_unavailable")
        if item.get("dispatch_admitted"):
            self._dispatch_finished(call, key, document, "tool", item["operation_id"], "settled")

    def _execute(self, call, key, document, item, session, guard):
        binding = item["binding"]

        def refuse(reason):
            self._record_tool(key, document, item, response("rejected", reason), call, session, local=True)
            return True

        try:
            arguments = _arguments(item["arguments"])
        except FrameTooLarge:
            return refuse("tool_arguments_too_large")
        except (ValueError, TypeError, RecursionError):
            return refuse("invalid_arguments")
        if binding is None:
            return refuse("tool_unavailable")
        command = {"version": binding["version"], "action": binding["action"], "arguments": arguments}
        if binding["mutating"]:
            command["operation_id"] = item["operation_id"]
        try:
            json_copy(command, COMMAND_BYTES)
        except FrameTooLarge:
            return refuse("command_too_large")
        guard_arguments = {"capability": binding["capability"], "action": binding["action"],
                           "arguments": arguments, "operation_id": item["operation_id"]}
        if not self._allowed(guard, "tool", guard_arguments):
            return refuse("not_authorized")
        item["phase"] = "dispatched"
        document["tool_calls"] += 1
        if not self._save_intent(key, document):
            return False
        self.checkpoint("tool_intent")
        with self._memory_admission(call, session):
            if self._interrupted(key) or not self._allowed(guard, "tool", guard_arguments):
                # This runner still knows dispatch has not happened; recovery cannot
                # infer that fact from an intent left by a dead process.
                return refuse("dispatch_cancelled")
            if callable(getattr(self.memory_context, "admission", None)):
                payload = {"input_items": document["context"], "tools": _catalog(session)[0]}
                manifest = lineage.payload_manifest(document, "inference")
                if not self._memory_allowed(call, session, payload, manifest, document["settings"]):
                    item["phase"] = "queued"
                    document["tool_calls"] -= 1
                    self._hold(key, document, "memory_disclosure_denied")
                    return False
            if reason := self._dispatch_block(call, "tool", item["operation_id"]):
                item["phase"] = "queued"
                document["tool_calls"] -= 1
                self._hold(key, document, reason)
                return False
            item["dispatch_admitted"] = True
            self._save(key, document)
            if not self._retained(key, document):
                return False
        control = self.dispatch_control
        if control is not None:
            try:
                admitted = control.handoff(call.member_id, "tool", item["operation_id"]) is True
            except Exception:
                admitted = False
            if not admitted:
                refuse("dispatch_admission_denied")
                self._dispatch_finished(call, key, document, "tool", item["operation_id"], "settled")
                self._hold(key, document, "dispatch_admission_denied")
                return False
        outcome = session.execute(binding["capability"], command)
        uncertain = outcome["status"] == "unknown" or (outcome["status"] == "known" and
                item["reference"] is not None and not session.operation_complete(item["reference"], outcome))
        blocked = self._observe_dispatch(item["operation_id"], "unknown" if uncertain else outcome["status"])
        self.checkpoint("tool_returned")
        if uncertain:
            if self._local_query(item):
                self._finish_lost_query(call, key, document, item)
                return False
            if not self._guest_tool(item):
                item["result"] = outcome
                self._stop(key, document, "unknown", "tool_outcome_unknown")
                self._dispatch_finished(call, key, document, "tool", item["operation_id"], "unknown")
                return False
            outcome = self._guest_unknown(item, outcome)
        self._record_tool(key, document, item, outcome, call, session, arguments=arguments)
        self._dispatch_finished(call, key, document, "tool", item["operation_id"], "settled")
        if blocked:
            self._hold(key, document, blocked)
            return False
        return True

    def _reconcile(self, call, key, document, item, session):
        if self._local_query(item):
            self._observe_dispatch(item["operation_id"], "unknown")
            self._finish_lost_query(call, key, document, item)
            return False
        # A guest intent can precede admission. In that case neither a guest
        # lookup nor settlement of a host dispatch is warranted.
        guest = self._guest_tool(item)
        admitted = not guest or item.get("dispatch_admitted")
        reference = item["reference"]
        outcome = session.lookup(reference) if admitted and reference is not None else None
        terminal = outcome is not None and (
            outcome["status"] == "known" and session.operation_complete(reference, outcome)
            or guest and outcome["status"] == "rejected" and session.operation_refused(reference, outcome))
        blocked = self._observe_dispatch(item["operation_id"], outcome["status"] if terminal else "unknown")
        if not terminal:
            if not guest:
                if outcome is not None:
                    item["lookup_result"] = outcome
                self._stop(key, document, "unknown",
                           "tool_outcome_unavailable" if outcome is None else "tool_outcome_unknown")
                return False
            outcome = self._guest_unknown(item, outcome)
        self._record_tool(key, document, item, outcome, call, session)
        if admitted:
            self._dispatch_finished(call, key, document, "tool", item["operation_id"], "settled")
        if blocked:
            self._hold(key, document, blocked)
            return False
        return True

    def interrupt(self, call, emit, guard):
        if not self._allowed(guard, "interrupt", {}):
            return BackendResult("failed", reason="not_authorized")
        required_hash = self._legacy_hash(call.connection)
        key = self._turn_key(call)
        with self._db(write=True) as db:
            if required_hash is not None:
                self._turn_snapshot(db, key, required_hash)
            # The control can arrive after manager dispatch but before submit has
            # created its first turn row. Record its intent independently, so a
            # later submit or a new process cannot miss that cancellation.
            db.execute("INSERT OR IGNORE INTO interruptions(turn_key) VALUES (?)", (key,))
            changed = db.execute("UPDATE turns SET interrupted=1 WHERE turn_key=?", (key,)).rowcount
        if not changed:
            return BackendResult("unknown", reason="interruption_recorded")
        with self._lock(key) as acquired:
            if not acquired:
                return BackendResult("running", reason="interruption_requested")
            document = self._read(key)
            # With the original worker gone, cancellation can close a local
            # guest dispatch without contacting the VM or cancelling its effect.
            for item in document["calls"]:
                if item["phase"] == "dispatched" and self._local_query(item):
                    self._finish_lost_query(call, key, document, item)
                if item["phase"] == "dispatched" and self._guest_tool(item):
                    item.update(phase="complete", result=self._guest_unknown(item))
                    self._save(key, document)
            if self.guest_workspace or document.get("transcript_expired"):
                self._restore_dispatch_results(call, key, document)
            if document.get("transcript_expired"):
                if document["state"] in transcripts.TERMINAL:
                    return self._result(call, document, confirms=True)
                with self._db(write=True) as db:
                    saved = db.execute("SELECT document FROM turns WHERE turn_key=?", (key,)).fetchone()
                    document = json.loads(saved[0])
                    if transcripts.settled(document):
                        document["transcript_terminal_state"] = "cancelled"
                        transcripts.scrub(document, terminal="cancelled")
                        if self.clear_terminal_content:
                            journal_evidence.expire(db, key)
                            document = transcripts.terminal_receipt(document)
                        db.execute("UPDATE turns SET state=?,document=? WHERE turn_key=?",
                                   (document["state"], canonical(document), key))
                return self._result(call, document, confirms=True)
            if document["phase"] in {"model_pending", "model_unknown", "compaction_pending", "compaction_unknown"} or any(
                    item["phase"] == "dispatched" for item in document["calls"]):
                return BackendResult("unknown", reason="original_turn_unresolved")
            if document["state"] not in {"completed", "failed", "cancelled"}:
                self._stop(key, document, "cancelled", "interrupted")
            return self._result(call, document, confirms=True)

    def fence(self, call, *, guard):
        """Stop local dispatch without asserting the uncertain model completed.

        An acquired original-turn lock proves no local worker is executing it.
        Only uncertain model replies with no unfinished tool calls can be fenced.
        No Session is constructed and no provider or guest is contacted here.
        """
        if not self._allowed(guard, "rotate", {}):
            return False
        key = digest(self._identity(call))
        with self._lock(key) as acquired:
            if not acquired:
                return False
            document = self._read(key)
            if (document is None or document.get("connection_hash") != digest(asdict(call.connection))
                    or document.get("phase") not in {"model_pending", "model_unknown", "compaction_pending", "compaction_unknown"}
                    or any(item.get("phase") != "complete" for item in document["calls"])
                    or not group_exited(document["steps"][-1].get("client_group", 0))
                    or not self._allowed(guard, "rotate", {})):
                return False
            with self._db(write=True) as db:
                db.execute("INSERT OR IGNORE INTO interruptions(turn_key) VALUES (?)", (key,))
                db.execute("UPDATE turns SET interrupted=1 WHERE turn_key=?", (key,))
                if self.clear_terminal_content and not document.get("content_cleared"):
                    journal_evidence.expire(db, key)
                    receipt = transcripts.terminal_receipt(document)
                    receipt["state"] = "unknown"
                    db.execute("UPDATE turns SET state='unknown',document=? WHERE turn_key=?",
                               (canonical(receipt), key))
            self.checkpoint("turn_fenced")
            return True

    def respond(self, call, request_id, response, emit, guard):
        return BackendResult("failed", reason="permissions_not_supported")
