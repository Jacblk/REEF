"""A durable agent loop whose model and member-bound capabilities are injected.

No credential, principal, adapter, or operation identity is accepted from a model.
The journal records intent before dispatch; uncertain work is never replayed.
"""

from contextlib import contextmanager, closing
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time

from reef._foundation import canonical, digest, safe_directory
from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains._impl.compaction import (accept_summary, build_plan, context_tokens, estimate_tokens,
                                         replacement, request_bytes, summary_request)
from reef.brains._impl import memory_context as lineage
from reef.brains.contracts import (BackendResult, ContextCompactionPolicy, MODEL_REQUEST_MAX_BYTES,
                                  ModelStepError)
from reef.capabilities import Session
from reef.capabilities.contracts import json_copy, response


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
    """Trusted embedding seam: one model step, a member Session, and a journal."""

    capabilities = frozenset({"resume", "interrupt", "usage"})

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
                 compaction_policy=None, execution_limits=None, memory_context=None):
        if not callable(getattr(model, "step", None)) or not callable(sessions):
            raise ValueError("An injected model and member Session factory are required")
        self.root = safe_directory(root)
        self.path = self.root / "harness.sqlite"
        self.model, self.sessions = model, sessions
        if memory_context is not None and (not callable(getattr(memory_context, "prepare", None))
                or not callable(getattr(memory_context, "check", None))
                or not callable(getattr(memory_context, "dependencies", None))):
            raise ValueError("Memory context requires trusted preparation, lineage and admission")
        self.memory_context = memory_context
        if compaction_policy is not None and type(compaction_policy) is not ContextCompactionPolicy:
            raise ValueError("A trusted context compaction policy is required")
        self.compaction_policy = compaction_policy
        if execution_limits is not None:
            if type(execution_limits) is not dict or set(execution_limits) - {"max_context_bytes", "max_total_tokens"}:
                raise ValueError("Invalid trusted execution limits")
            size = execution_limits.get("max_context_bytes", 262144)
            total = execution_limits.get("max_total_tokens")
            if (type(size) is not int or not 1024 <= size <= MODEL_REQUEST_MAX_BYTES
                    or total is not None and (type(total) is not int or not 1 <= total <= 1000000000)):
                raise ValueError("Invalid trusted execution limits")
        self.execution_limits = json_copy(execution_limits, 8192) if execution_limits is not None else None
        self.checkpoint, self.clock = checkpoint or (lambda event: None), clock
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, 2):
                raise ValueError("Unknown harness store version")
        if version == 1:
            # Upgrade the private journal transactionally; existing turn evidence
            # and previously requested interruptions retain their original keys.
            with self._db(write=True) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 1:
                    db.execute("CREATE TABLE interruptions (turn_key TEXT PRIMARY KEY)")
                    db.execute("INSERT INTO interruptions SELECT turn_key FROM turns WHERE interrupted=1")
                    db.execute("PRAGMA user_version=2")
                elif version != 2:
                    raise ValueError("Unknown harness store version")

    @contextmanager
    def _db(self, write=False):
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Harness store is missing or redirected")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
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

    def _settings(self, connection):
        settings = {"max_model_steps": 12, "max_tool_calls": 32, "max_context_bytes": 262144,
                    "max_response_bytes": 1048576, "max_total_tokens": 32768,
                    "timeout_seconds": 30, "max_elapsed_seconds": 180}
        if type(connection.options) is not dict or set(connection.options) - (set(settings) | {"reasoning_effort"}):
            raise ValueError("Unsupported harness settings")
        if "reasoning_effort" in connection.options and (
                type(connection.options["reasoning_effort"]) is not str
                or connection.options["reasoning_effort"] not in {
                    "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid trusted model reasoning effort")
        settings.update({key: value for key, value in connection.options.items() if key in settings})
        for name, limit in (("max_model_steps", 1000), ("max_tool_calls", 10000),
                            ("max_context_bytes", 8388608), ("max_response_bytes", 8388608),
                            ("max_total_tokens", 10000000)):
            if type(settings[name]) is not int or not 1 <= settings[name] <= limit:
                raise ValueError("Invalid harness budget")
        for name in ("timeout_seconds", "max_elapsed_seconds"):
            if (type(settings[name]) not in (int, float) or not math.isfinite(settings[name])
                    or not .01 <= settings[name] <= 86400):
                raise ValueError("Invalid harness time budget")
        return settings

    def validate(self, connection):
        if (connection.protocol, connection.protocol_version, connection.execution_kind) != (
                "reef_agent", "1", "reef_loop"):
            raise ValueError("Unsupported harness protocol")
        if not connection.model or not set(connection.capabilities) <= self.capabilities:
            raise ValueError("Invalid harness model or capabilities")
        self._settings(connection)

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

    def _read(self, key):
        with self._db() as db:
            row = db.execute("SELECT document FROM turns WHERE turn_key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def _save(self, key, document):
        with self._db(write=True) as db:
            db.execute("UPDATE turns SET state=?,document=? WHERE turn_key=?",
                       (document["state"], canonical(document), key))

    def inspect(self, call):
        """Read a private journal for trusted auditing; never dispatch or renew auth."""
        return self._read(digest(self._identity(call)))

    def _initial_context(self, call, identity, limit):
        # Reuse the previous working context. Its uncompacted evidence remains in
        # that turn's immutable source snapshots and original operation records.
        # The manager's text history is a fallback for an existing external session.
        with self._db() as db:
            rows = db.execute("SELECT identity,document FROM turns WHERE state='completed' ORDER BY rowid DESC")
            candidate = None
            for previous, raw in rows:
                previous_identity = json.loads(previous)
                if previous_identity[:3] != identity[:3]:
                    continue
                prior = json.loads(raw)
                if "memory" in prior:
                    raise ModelStepError("memory_context_required")
                if candidate is None and previous_identity[:-1] == identity[:-1]:
                    candidate = prior
            if candidate is not None:
                return json_copy(candidate["context"], limit), candidate.get("context_usage")
        return json_copy(list(call.history), limit), None

    def _prepare_memory(self, call, session, limit):
        prepared = json_copy(self.memory_context.prepare(call, session), limit)
        return lineage.validate(prepared)

    def _refresh_memory(self, call, key, document, session, settings):
        try:
            prepared = self._prepare_memory(call, session,
                settings["max_context_bytes"] + settings["max_response_bytes"] + 1048576)
            lineage.rebuild(document, prepared)
            self._save(key, document)
            if prepared["manifest"]["required_unavailable"]:
                self._stop(key, document, "failed", "required_memory_unavailable")
                return False
            return True
        except Exception:
            self._stop(key, document, "failed", "memory_preparation_unavailable")
            return False

    def _memory_allowed(self, call, session, payload, manifest):
        try:
            return self.memory_context.check(call, session, payload, manifest) is True
        except Exception:
            return False

    def _model_guard(self, call, key, session, guard, payload, manifest):
        """Bind memory admission again after a provider serializes its tools."""
        def checked(actual):
            return lambda action, arguments: (not self._interrupted(key)
                and self._allowed(guard, action, arguments)
                and (manifest is None or self._memory_allowed(call, session, actual, manifest)))

        allowed = checked(payload)
        if manifest is not None:
            def for_payload(*, model, endpoint, input_items, tools):
                recipient = manifest["recipient"]
                if model != recipient["model"] or endpoint != recipient["endpoint"]:
                    raise ValueError("Serialized memory recipient differs")
                actual = json_copy({"input_items": input_items, "tools": tools}, MODEL_REQUEST_MAX_BYTES)
                return checked(actual)
            allowed.for_payload = for_payload
        return allowed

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
        return BackendResult(document["state"], session_id=call.session_id or "reef-agent-" +
            digest([call.member_id, call.generation])[:32],
            turn_id=call.original_operation_id or call.turn_id or call.operation_id,
            usage=document.get("usage"), reason=document.get("reason"), confirms_turn=confirms)

    def open(self, call, emit, guard):
        self.validate(call.connection)
        if not self._allowed(guard, "open", {}):
            return BackendResult("failed", reason="not_authorized")
        self._session(call)
        return BackendResult("ready", session_id="reef-agent-" + digest([
            call.member_id, call.generation, call.context.scope])[:32])

    def submit(self, call, prompt, emit, guard):
        self.validate(call.connection)
        if type(prompt) is not str or not prompt:
            return BackendResult("failed", reason="invalid_agent_input")
        identity = self._identity(call)
        key = digest(identity)
        with self._lock(key) as acquired:
            if not acquired:
                return BackendResult("running", reason="original_turn_running")
            document = self._read(key)
            if document is None:
                try:
                    settings = self._settings(call.connection)
                    if self.execution_limits is not None:
                        settings.update(self.execution_limits)
                    limit = settings["max_context_bytes"]
                    if self.compaction_policy is not None:
                        # A completed output or a tool batch can exceed the next
                        # request's limit. Load bounded history before compacting.
                        limit += settings["max_response_bytes"] + 1048576
                    prepared = None
                    if self.memory_context is not None:
                        prepared = self._prepare_memory(call, self._session(call), limit)
                        items, context_usage = prepared["items"], None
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
                if prepared is not None:
                    document["memory"] = {"version": 2, "manifest": prepared["manifest"]}
                    document["context_segments"] = lineage.selected_segments(prepared) + [
                        {"kind": "input", "items": [{"role": "user", "content": prompt}], "dependencies": []}]
                if self.compaction_policy is not None:
                    document["compaction_policy"] = {"version": 2, **asdict(self.compaction_policy)}
                    document["compactions"] = []
                    document["context_usage"] = context_usage
                if self.compaction_policy is not None or self.execution_limits is not None:
                    document["settings"] = settings
                with self._db(write=True) as db:
                    db.execute("INSERT INTO turns(turn_key,identity,state,document) VALUES (?,?,?,?)",
                               (key, canonical(identity), "running", canonical(document)))
                self.checkpoint("turn_created")
            elif document["prompt_hash"] != digest(prompt):
                return BackendResult("failed", reason="operation_conflict")
            return self._run(call, key, document, emit, guard)

    def resume(self, call, emit, guard):
        self.validate(call.connection)
        key = digest(self._identity(call))
        with self._lock(key) as acquired:
            if not acquired:
                return BackendResult("running", reason="original_turn_running", confirms_turn=True)
            document = self._read(key)
            if document is None:
                return BackendResult("unknown", reason="original_turn_unavailable")
            return self._run(call, key, document, emit, guard, confirms=True)

    def _emit_final(self, key, document, emit):
        # Stable item IDs let BrainManager deduplicate a crash between emit and return.
        for index, offset in enumerate(range(0, len(document["final"]), 1000)):
            emit({"kind": "output", "text": document["final"][offset:offset + 1000],
                  "item_id": key + "-" + str(index)})
        self.checkpoint("output_emitted")

    def _run(self, call, key, document, emit, guard, *, confirms=False):
        if document["connection_hash"] != digest(asdict(call.connection)):
            return BackendResult("unknown", reason="connection_configuration_changed")
        policy = document.get("compaction_policy")
        if (policy is not None and policy.get("version") != 2
                and document["state"] not in {"completed", "failed", "cancelled"}):
            # Never reinterpret an unsupported intermediate-version checkpoint
            # using new policy semantics or overwrite its original evidence.
            return self._result(call, {**document, "state": "unknown",
                "reason": "compaction_policy_version_unavailable"}, confirms=confirms)
        session = self._session(call)
        settings = document.get("settings") or self._settings(call.connection)
        while True:
            if document["state"] in {"completed", "failed", "cancelled"}:
                if document["state"] == "completed":
                    self._emit_final(key, document, emit)
                return self._result(call, document, confirms=confirms)
            if document["phase"] in {"model_pending", "model_unknown"}:
                self._stop(key, document, "unknown", "model_outcome_unknown")
                return self._result(call, document, confirms=confirms)
            if document["phase"] in {"compaction_pending", "compaction_unknown"}:
                self._stop(key, document, "unknown", "compaction_outcome_unknown")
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
            if self.memory_context is not None and not self._refresh_memory(call, key, document, session, settings):
                continue
            if self._interrupted(key):
                self._stop(key, document, "cancelled", "interrupted")
                continue
            if not self._allowed(guard, "agent_step", {}):
                self._stop(key, document, "failed", "not_authorized")
                continue
            if self.clock() - document["created"] >= settings["max_elapsed_seconds"]:
                self._stop(key, document, "failed", "elapsed_budget_exceeded")
                continue
            if settings["max_total_tokens"] is not None and sum(document["usage"].values()) >= settings["max_total_tokens"]:
                self._stop(key, document, "failed", "observed_token_budget_exceeded")
                continue
            pending = next((item for item in document["calls"] if item["phase"] == "queued"), None)
            if pending is not None:
                if document["tool_calls"] >= settings["max_tool_calls"]:
                    self._stop(key, document, "failed", "tool_budget_exceeded")
                    continue
                if not self._execute(call, key, document, pending, session, guard):
                    return self._result(call, document, confirms=confirms)
                continue
            if document["model_steps"] >= settings["max_model_steps"]:
                self._stop(key, document, "failed", "model_step_budget_exceeded")
                continue
            tools, bindings = _catalog(session)
            if document.get("compaction_policy") is not None:
                policy = ContextCompactionPolicy(**{name: value for name, value
                    in document["compaction_policy"].items() if name != "version"})
                if (document["phase"] == "compaction_ready"
                        or context_tokens(document, tools) >= policy.trigger_tokens):
                    compacted = self._compact(call, key, document, tools, settings, policy, guard, session)
                    if compacted is False:
                        return self._result(call, document, confirms=confirms)
                    if compacted is True:
                        continue
            try:
                json_copy([document["context"], tools], settings["max_context_bytes"])
            except (ValueError, TypeError, RecursionError):
                self._stop(key, document, "failed", "context_budget_exceeded")
                continue
            payload = {"input_items": json_copy(document["context"], settings["max_context_bytes"]),
                       "tools": json_copy(tools, settings["max_context_bytes"])}
            manifest = None
            if self.memory_context is not None:
                manifest = lineage.payload_manifest(document, "inference")
                if not self._memory_allowed(call, session, payload, manifest):
                    self._stop(key, document, "failed", "memory_disclosure_denied")
                    continue
            document.update(state="running", phase="model_pending", reason=None)
            document["model_steps"] += 1
            document["steps"].append({"index": document["model_steps"], "tools": tools, "phase": "dispatched"})
            if manifest is not None:
                document["steps"][-1].update(memory_manifest=manifest, payload_hash=digest(payload),
                                             input_items=payload["input_items"])
            self._save(key, document)
            self.checkpoint("model_intent")
            if self._interrupted(key):
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                self._stop(key, document, "cancelled", "interrupted")
                continue
            try:
                result = self.model.step(model=call.connection.model,
                    input_items=payload["input_items"], tools=payload["tools"],
                    credential_ref=call.connection.credential_ref,
                    guard=self._model_guard(call, key, session, guard, payload, manifest),
                    timeout_seconds=min(settings["timeout_seconds"],
                        max(.01, settings["max_elapsed_seconds"] - (self.clock() - document["created"]))),
                    max_response_bytes=settings["max_response_bytes"],
                    interrupted=lambda: self._interrupted(key))
            except AuthRequired:
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                state = "auth_required" if not document["calls"] and document["model_steps"] == 0 else "unknown"
                self._stop(key, document, state, "credential_required")
                return self._result(call, document, confirms=confirms)
            except RefreshUnknown:
                document["phase"] = "ready"
                document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                self._stop(key, document, "unknown", "credential_exchange_unconfirmed")
                return self._result(call, document, confirms=confirms)
            except ModelStepError as error:
                if not error.uncertain and self._interrupted(key):
                    document["phase"] = "ready"
                    document["steps"][-1]["phase"] = "not_sent"
                    document["model_steps"] -= 1
                    self._stop(key, document, "cancelled", "interrupted")
                    continue
                document["phase"] = "model_unknown" if error.uncertain else "failed"
                self._stop(key, document, "unknown" if error.uncertain else "failed", error.reason)
                return self._result(call, document, confirms=confirms)
            except Exception:
                document["phase"] = "model_unknown"
                self._stop(key, document, "unknown", "model_outcome_unknown")
                return self._result(call, document, confirms=confirms)
            try:
                self._accept_model(key, document, result, bindings, session, settings)
            except (ValueError, KeyError, TypeError, RecursionError):
                self._stop(key, document, "failed", "invalid_model_output")
            self._save(key, document)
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
                plan = build_plan(document["context"], tools, policy, settings["max_context_bytes"], **options)
            except ModelStepError as error:
                if (error.reason in {"compaction_pinned_context_too_large", "compaction_no_reducible_history",
                                     "compaction_input_too_large"}
                        and request_bytes(document["context"], tools) <= settings["max_context_bytes"]
                        and context_tokens(document, tools) < policy.usable_tokens):
                    # A long new objective or indivisible exchange may still fit
                    # a normal request. Compression must not break that request.
                    return None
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
            records.append(plan)
            document["phase"] = "compaction_ready"
            self._save(key, document)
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
                if not self._memory_allowed(call, session, {"input_items": compacted, "tools": tools}, manifest):
                    self._stop(key, document, "failed", "memory_disclosure_denied")
                    return False
            size = request_bytes(compacted, tools)
            tokens = estimate_tokens(compacted, tools)
            if (digest(document["context"]) != plan["source_hash"]
                    or size > settings["max_context_bytes"] or tokens >= policy.trigger_tokens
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
            inputs, group_count = summary_request(plan, policy, settings["max_context_bytes"])
        except ModelStepError as error:
            self._stop(key, document, "failed", error.reason)
            return False
        manifest = None
        payload = {"input_items": inputs, "tools": []}
        if "source_segments" in plan:
            indices = [index for group in plan["group_indices"][plan["next_group"]:plan["next_group"] + group_count]
                       for index in group] + [plan["request_index"]]
            dependencies = lineage.dependencies(lineage.projected(plan["source_segments"], indices))
            dependencies = sorted(set(dependencies + plan["summary_dependencies"]))
            manifest = lineage.payload_manifest(document, "compaction", dependencies)
            if not self._memory_allowed(call, session, payload, manifest):
                self._stop(key, document, "failed", "memory_disclosure_denied")
                return False
        step = {"index": document["model_steps"] + 1, "kind": "compaction",
                "input_items": inputs, "tools": [], "phase": "dispatched", "group_count": group_count}
        if manifest is not None:
            step.update(memory_manifest=manifest, payload_hash=digest(payload))
        plan["steps"].append(step)
        # Keep a separate copy in the general step audit, as with business steps.
        document["steps"].append(dict(step))
        document["model_steps"] += 1
        document.update(state="running", phase="compaction_pending", reason=None)
        self._save(key, document)
        self.checkpoint("compaction_intent")
        if self._interrupted(key):
            step["phase"] = document["steps"][-1]["phase"] = "not_sent"
            document["model_steps"] -= 1
            document["phase"] = "compaction_ready"
            self._stop(key, document, "cancelled", "interrupted")
            return False
        try:
            result = self.model.step(model=call.connection.model, input_items=inputs, tools=[],
                credential_ref=call.connection.credential_ref,
                guard=self._model_guard(call, key, session, guard, payload, manifest),
                timeout_seconds=min(settings["timeout_seconds"],
                    max(.01, settings["max_elapsed_seconds"] - (self.clock() - document["created"]))),
                max_response_bytes=settings["max_response_bytes"],
                interrupted=lambda: self._interrupted(key))
        except (AuthRequired, RefreshUnknown) as error:
            step["phase"] = document["steps"][-1]["phase"] = "not_sent"
            document["model_steps"] -= 1
            document["phase"] = "compaction_ready"
            state = "unknown" if isinstance(error, RefreshUnknown) or document["model_steps"] or document["calls"] else "auth_required"
            self._stop(key, document, state, "credential_exchange_unconfirmed"
                       if isinstance(error, RefreshUnknown) else "credential_required")
            return False
        except ModelStepError as error:
            if not error.uncertain and self._interrupted(key):
                step["phase"] = document["steps"][-1]["phase"] = "not_sent"
                document["model_steps"] -= 1
                document["phase"] = "compaction_ready"
                self._stop(key, document, "cancelled", "interrupted")
                return False
            document["phase"] = "compaction_unknown" if error.uncertain else "failed"
            plan["state"] = "unknown" if error.uncertain else "failed"
            self._stop(key, document, "unknown" if error.uncertain else "failed", error.reason)
            return False
        except Exception:
            document["phase"], plan["state"] = "compaction_unknown", "unknown"
            self._stop(key, document, "unknown", "compaction_outcome_unknown")
            return False
        try:
            result = json_copy(result, settings["max_response_bytes"])
            usage = result.get("usage") or {}
            if (type(usage) is not dict or set(usage) - {"input_tokens", "output_tokens"}
                    or any(type(value) is not int or value < 0 for value in usage.values())):
                raise ValueError("Invalid summary usage")
            # A completed but unusable summary still consumed inference. Retain
            # its result and usage without allowing it to replace the context.
            for name, count in usage.items():
                document["usage"][name] += count
            step.update(phase="completed", output=result.get("output"), usage=usage,
                        response_id=result.get("response_id"))
            document["steps"][-1].update(step)
            summary, _ = accept_summary(result, settings["max_response_bytes"])
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError):
            plan["state"] = "failed"
            document["phase"] = "failed"
            self._stop(key, document, "failed", "invalid_compaction_output")
            return False
        plan["chunks"].append(inputs)
        if manifest is not None:
            plan["summary_dependencies"] = manifest["dependencies"]
        plan.update(summary=summary, next_chunk=plan["next_chunk"] + 1,
                    next_group=plan["next_group"] + group_count)
        document.update(state="running", phase="compaction_ready", reason=None)
        self._save(key, document)
        self.checkpoint("compaction_response_saved")
        return True

    def _stop(self, key, document, state, reason):
        document.update(state=state, reason=reason)
        self._save(key, document)

    def _interrupted(self, key):
        with self._db() as db:
            row = db.execute("SELECT EXISTS(SELECT 1 FROM interruptions WHERE turn_key=?) OR "
                             "EXISTS(SELECT 1 FROM turns WHERE turn_key=? AND interrupted=1)",
                             (key, key)).fetchone()
            return bool(row[0])

    def _accept_model(self, key, document, result, bindings, session, settings):
        output = json_copy(result["output"], settings["max_response_bytes"])
        if type(output) is not list or not output:
            raise ValueError("Missing model output")
        calls, texts = [], []
        identifiers = {item["call_id"] for item in document["calls"]}
        dependencies = (document["steps"][-1]["memory_manifest"]["dependencies"]
                        if "context_segments" in document else None)
        for item in output:
            if type(item) is not dict:
                raise ValueError("Invalid output item")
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
                if item.get("role") != "assistant" or type(item.get("content")) is not list:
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
        usage = result.get("usage") or {}
        if (type(usage) is not dict or set(usage) - {"input_tokens", "output_tokens"}
                or any(type(value) is not int or value < 0 for value in usage.values())):
            raise ValueError("Invalid model usage")
        for name, count in usage.items():
            document["usage"][name] += count
        document["context"].extend(output)
        if dependencies is not None:
            document["context_segments"].append({"kind": "model", "step": document["model_steps"],
                "items": json_copy(output, settings["max_response_bytes"]), "dependencies": dependencies})
        if document.get("compaction_policy") and "input_tokens" in usage and "output_tokens" in usage:
            document["context_usage"] = {"tokens": usage["input_tokens"] + usage["output_tokens"],
                "item_count": len(document["context"]),
                "tools_tokens": estimate_tokens([], document["steps"][-1]["tools"])}
        document["calls"].extend(calls)
        document["steps"][-1].update(phase="completed", output=output,
                                     response_id=result.get("response_id"))
        if calls:
            document.update(state="running", phase="tools")
        elif texts:
            document.update(state="completed", phase="complete", final="".join(texts))
        else:
            raise ValueError("No final output or tool call")

    def _record_tool(self, key, document, item, outcome, call, session):
        item.update(phase="complete", result=outcome)
        result = {"type": "function_call_output", "call_id": item["call_id"], "output": canonical(outcome)}
        if "context_segments" in document:
            try:
                extra = lineage.tokens(self.memory_context.dependencies(call, session, item["binding"],
                    _arguments(item["arguments"]), outcome))
            except Exception:
                # The original operation is already resolved. Keep its evidence,
                # but an unclassified result must never become model context.
                extra = ["unavailable:" + item["call_id"]]
            segment = next((part for part in document["context_segments"]
                            if part.get("step") == item["context_step"]), None)
            if segment is not None:
                segment["items"].append(result)
                segment["dependencies"] = sorted(set(segment["dependencies"] + extra))
            item["observation_dependencies"] = extra
            document["context"] = lineage.flatten(document["context_segments"])
        else:
            document["context"].append(result)
        document.update(state="running", phase="ready", reason=None)
        self._save(key, document)
        self.checkpoint("tool_saved")

    def _execute(self, call, key, document, item, session, guard):
        binding = item["binding"]
        try:
            arguments = _arguments(item["arguments"])
        except (ValueError, TypeError, RecursionError):
            self._record_tool(key, document, item, response("rejected", "invalid_arguments"), call, session)
            return True
        if binding is None:
            self._record_tool(key, document, item, response("rejected", "tool_unavailable"), call, session)
            return True
        guard_arguments = {"capability": binding["capability"], "action": binding["action"],
                           "arguments": arguments, "operation_id": item["operation_id"]}
        if not self._allowed(guard, "tool", guard_arguments):
            self._record_tool(key, document, item, response("rejected", "not_authorized"), call, session)
            return True
        item["phase"] = "dispatched"
        document["tool_calls"] += 1
        self._save(key, document)
        self.checkpoint("tool_intent")
        command = {"version": binding["version"], "action": binding["action"], "arguments": arguments}
        if binding["mutating"]:
            command["operation_id"] = item["operation_id"]
        if self._interrupted(key) or not self._allowed(guard, "tool", guard_arguments):
            # This runner still knows dispatch has not happened; recovery cannot
            # infer that fact from an intent left by a dead process.
            self._record_tool(key, document, item, response("rejected", "dispatch_cancelled"), call, session)
            return True
        outcome = session.execute(binding["capability"], command)
        self.checkpoint("tool_returned")
        if outcome["status"] == "unknown" or (outcome["status"] == "known" and
                item["reference"] is not None and
                not session.operation_complete(item["reference"], outcome)):
            item["result"] = outcome
            self._stop(key, document, "unknown", "tool_outcome_unknown")
            return False
        self._record_tool(key, document, item, outcome, call, session)
        return True

    def _reconcile(self, call, key, document, item, session):
        if item["reference"] is None:
            self._stop(key, document, "unknown", "tool_outcome_unavailable")
            return False
        outcome = session.lookup(item["reference"])
        if outcome["status"] != "known" or not session.operation_complete(item["reference"], outcome):
            item["lookup_result"] = outcome
            self._stop(key, document, "unknown", "tool_outcome_unknown")
            return False
        self._record_tool(key, document, item, outcome, call, session)
        return True

    def interrupt(self, call, emit, guard):
        if not self._allowed(guard, "interrupt", {}):
            return BackendResult("failed", reason="not_authorized")
        key = digest(self._identity(call))
        with self._db(write=True) as db:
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
                    or not self._allowed(guard, "rotate", {})):
                return False
            with self._db(write=True) as db:
                db.execute("INSERT OR IGNORE INTO interruptions(turn_key) VALUES (?)", (key,))
                db.execute("UPDATE turns SET interrupted=1 WHERE turn_key=?", (key,))
            self.checkpoint("turn_fenced")
            return True

    def respond(self, call, request_id, response, emit, guard):
        return BackendResult("failed", reason="permissions_not_supported")
