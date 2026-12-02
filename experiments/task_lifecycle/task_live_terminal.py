"""One native guest deciding defer/decline from a separate, immutable rule.

There is no credential parameter, cognition grant, sender, or wake-up admission.
The enrolled entry is observed for preservation only. Native execution requires
a fresh reviewed binding; preparation and portable tests admit no launch.
"""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import time
import traceback
from uuid import UUID, uuid4

from reef.capabilities.contracts import Field, validate_fields
from reef.capabilities import Context, Session
from experiments.task_lifecycle.rules import RulesAdapter
from experiments.task_lifecycle.task_cognition import PROJECTION
from experiments.task_lifecycle.task_evidence import Evidence, ROOT, RUNTIME_SUPPORT, source_inventory, source_locator
from experiments.task_lifecycle.task_endpoint import IdentityMemoryAdapter, IdentityMessagingAdapter, ScopedMessageEndpoint
from experiments.task_lifecycle.task_live import BootstrapGrant, LiveAdapter, RunExpired, _backup, _normal_worker, _runtime, inspect_native, require, secure_root, sha, wall_budget
from experiments.task_lifecycle.task_memory import CONTROLLER_LABELS, RULE, TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore
from experiments.task_lifecycle.task_protocol import guest_init
from experiments.task_lifecycle.task_workflow import canonical, digest, operation_id


LIMITS = {"starts": 1, "provider_calls": 0, "windows": 0, "requests": 1,
          "results": 0, "acknowledgements": 0, "wall_seconds": 180,
          "habitat_runtime_seconds": 100, "habitat_memory_bytes": 536870912,
          "guest_memory_mib": 256, "cpus": 1, "message_bytes": 2048,
          "retention_seconds": 86400, "quiet_seconds": 5}
ID = Field(str, pattern="[0-9a-f]{32}")
HASH = Field(str, pattern="[0-9a-f]{64}")
NATIVE_FIELDS = ("reef_boot", "hostname", "bios_uuid", "identities", "source_files",
                 "source_sha256", "entry_files", "enrolled_inventory_sha256",
                 "head_file_sha256", "images")


def draft_manifest(observed, *, choice, run_id, task_id, bootstrap_id,
                   not_before_ns, expires_ns, retain_until_ns):
    from experiments.task_lifecycle.task_rules import build_rule, rule_reference
    scope = run_id + ":" + observed["reef_boot"]
    document = build_rule(choice, run_id=run_id, task_id=task_id, scope=scope)
    row = {key: observed[key] for key in NATIVE_FIELDS}
    row.update(format="reef-native-terminal-run-v1", run_id=run_id, task_id=task_id,
        authorization={"authorized": False, "reference": "pending", "scope": "native-terminal-task"},
        enrolled_rule_ref=observed["rule_ref"], rule_document=document,
        rule_ref=rule_reference(document), fixture=PROJECTION, fixture_sha256=digest(PROJECTION),
        bootstrap={"grant_id": bootstrap_id, "not_before_ns": not_before_ns,
                   "expires_ns": expires_ns, "approval_ref": "pending"},
        limits=dict(LIMITS), not_before_ns=not_before_ns, expires_ns=expires_ns,
        retain_until_ns=retain_until_ns)
    return validate_manifest(row, require_live=False)


def rule_binding(row):
    return {"run_id": row["run_id"], "task_id": row["task_id"],
            "scope": row["run_id"] + ":" + row["reef_boot"], "rule_ref": row["rule_ref"]}


def read_binding(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value, "Duplicate approved-binding field")
            value[key] = item
        return value
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def validate_manifest(row, *, require_live=True, now_ns=None, _opportunity=False):
    from experiments.task_lifecycle.task_rules import validate_rule
    fields = {*NATIVE_FIELDS, "format", "run_id", "task_id", "authorization", "enrolled_rule_ref",
              "rule_document", "rule_ref", "fixture", "fixture_sha256", "bootstrap", "limits",
              "not_before_ns", "expires_ns", "retain_until_ns"}
    if _opportunity:
        fields.add("wake_policy")
    profile = "opportunity" if _opportunity else "terminal"
    limits = {**LIMITS, "starts": 2, "wall_seconds": 240} if _opportunity else LIMITS
    require(type(row) is dict and set(row) == fields and row["format"] == "reef-native-" + profile + "-run-v1",
            "Invalid native terminal manifest fields")
    for key in ("run_id", "task_id"):
        ID.validate(row[key])
    for key in ("reef_boot", "bios_uuid"):
        require(str(UUID(row[key])) == row[key], "Noncanonical native identity")
    require(row["hostname"] == "reef-core-01" and canonical(row["limits"]) == canonical(limits),
            "Host or terminal resource ceilings differ")
    require(all(type(row[key]) is int for key in ("not_before_ns", "expires_ns", "retain_until_ns"))
            and 0 < row["not_before_ns"] < row["expires_ns"] < row["retain_until_ns"]
            <= row["not_before_ns"] + LIMITS["retention_seconds"] * 10 ** 9,
            "Invalid finite validity or retention")
    validate_fields({"authorized": Field(bool), "reference": Field(str, max_length=256),
                     "scope": Field(str, choices=(("native-opportunity-loop" if _opportunity
                                                   else "native-terminal-task"),))}, row["authorization"])
    identities = row["identities"]
    require(type(identities) is dict and set(identities) == {"A", "B", "core", "kvm_gid"},
            "Missing native identities")
    for role in ("A", "B", "core"):
        validate_fields({"name": Field(str, max_length=64), "uid": Field(int, minimum=1),
                         "gid": Field(int, minimum=1)}, identities[role])
    require(len({identities[role]["uid"] for role in ("A", "B", "core")}) == 3
            and type(identities["kvm_gid"]) is int and identities["kvm_gid"] > 0,
            "Overlapping native identities")
    validate_fields(RULE, row["enrolled_rule_ref"])
    require(row["enrolled_rule_ref"]["generation"] == 7
            and row["enrolled_rule_ref"]["rule_version"] == "bounded-rest-deferral-v2",
            "Enrolled generation-7 preservation binding is required")
    validate_rule(row["rule_document"], rule_binding(row))
    require(row["fixture"] == PROJECTION and digest(row["fixture"]) == row["fixture_sha256"],
            "Fixture differs")
    for key in ("source_sha256", "fixture_sha256", "enrolled_inventory_sha256", "head_file_sha256"):
        HASH.validate(row[key])
    require(type(row["source_files"]) is dict and row["source_files"]
            and digest(row["source_files"]) == row["source_sha256"], "Frozen source digest differs")
    for name, value in row["source_files"].items():
        require(type(name) is str and not Path(name).is_absolute() and ".." not in Path(name).parts
                and "\\" not in name and ":" not in name
                and source_locator(name), "Invalid source locator")
        validate_fields({"bytes": Field(int, minimum=0, maximum=32 << 20), "sha256": HASH}, value)
    require(type(row["entry_files"]) is dict and row["entry_files"], "Installed entry inventory absent")
    for name, value in row["entry_files"].items():
        require(Path(name).name == name and name.endswith(".py"), "Invalid entry locator")
        HASH.validate(value)
    validate_fields({name: HASH for name in ("kernel_sha256", "stock_initramfs_sha256", "qemu_sha256",
                                            "image_sha256", "controller_sha256")}, row["images"])
    controller = row["source_files"].get("experiments/task_lifecycle/task_guest.sh")
    require(controller is not None and controller["sha256"] == row["images"]["controller_sha256"],
            "Controller source and image differ")
    bootstrap = row["bootstrap"]
    validate_fields({"grant_id": ID, "not_before_ns": Field(int, minimum=1),
                     "expires_ns": Field(int, minimum=1), "approval_ref": Field(str, max_length=256)}, bootstrap)
    require(len({row["run_id"], row["task_id"], bootstrap["grant_id"]}) == 3
            and row["not_before_ns"] <= bootstrap["not_before_ns"] < bootstrap["expires_ns"] <= row["expires_ns"],
            "Bootstrap identity or validity differs")
    if require_live:
        now_ns = time.time_ns() if now_ns is None else now_ns
        require(row["authorization"]["authorized"] and row["authorization"]["reference"] not in ("", "pending")
                and row["not_before_ns"] <= now_ns < row["expires_ns"]
                and bootstrap["approval_ref"] == row["authorization"]["reference"]
                and bootstrap["not_before_ns"] <= now_ns < bootstrap["expires_ns"],
                "Fresh terminal authorization is absent or expired")
    return row


def coordinate_terminal(adapter):
    """Recover a durable terminal state before seeding or admitting an entry."""
    state = adapter.recover_terminal()
    if state in ("deferred", "declined"):
        return {"state": state, "next_opportunity": None, "reason": None,
                "starts": 0, "replayed": True}
    if state != "received":
        return {"state": "unknown", "next_opportunity": None,
                "reason": "private_state_unconfirmed", "starts": 0, "replayed": False}
    if adapter.a_worker("request").get("status") != "known":
        return {"state": "unknown", "next_opportunity": None,
                "reason": "request_unconfirmed", "starts": 0, "replayed": False}
    outcome = adapter.visit(1)
    require(outcome.get("state") in ("deferred", "declined")
            and outcome.get("next_opportunity") is None and outcome.get("reason") is None,
            "Guest did not establish a terminal decision")
    return {**outcome, "starts": 1, "replayed": False}


def terminal_authority(authority):
    """Keep capability discovery while refusing every downstream effect."""
    def allowed(context, capability, action, args, operation=None):
        if not authority():
            return False
        # Session.describe passes None, whereas an actual call always passes a
        # validated object. Listing an API grants no permission to execute it.
        if args is None:
            return ((capability == "rules" and action == "read")
                    or capability in ("memory", "cognition", "messaging", "wakeup"))
        if capability == "rules":
            return action == "read"
        if capability == "messaging":
            return action == "inbox" and args == {"kind": "request"}
        if capability == "memory":
            return (action in ("discover", "read", "lookup") or action == "transition"
                    and args.get("event") == "decision"
                    and args.get("data", {}).get("choice") in ("defer", "decline"))
        return False
    return allowed


class TerminalAdapter(LiveAdapter):
    """Reuse native identity/transport/release evidence under stricter ceilings."""

    def check_bindings(self):
        require(source_inventory() == self.manifest["source_files"]
                and self.one.check_entry() == self.manifest["entry_files"]
                and sha(self.one.B / "head.json") == self.manifest["head_file_sha256"],
                "Frozen source or preserved enrolled binding changed")
        view = self.entry.open()
        require(view.get("status") == "ready" and not view.get("writes_paused")
                and {"generation": view["generation"], "head_sha256": view["head_sha256"],
                     "rule_version": view["rule"]["rule_version"], "rule_sha256": view["rule"]["rule_sha256"]}
                == self.manifest["rule_ref"], "Independent rule binding changed")

    def a_worker(self, phase):
        require(phase == "request", "Terminal task cannot acknowledge a result")
        return super().a_worker(phase)

    def session(self, context):
        from experiments.task_lifecycle.task_cognition import CognitionAdapter
        from experiments.task_lifecycle.wakeup import WakeupAdapter
        # No cognition backend exists. Session rejects these capabilities before
        # dispatch; the empty wake-up store remains independently inspectable.
        adapters = [IdentityMemoryAdapter(context, self.workers["B"], self.database, self.memory_binding),
                    RulesAdapter(context, self.entry), CognitionAdapter(context, None),
                    IdentityMessagingAdapter(context, self.workers["B"], self.endpoint.path),
                    WakeupAdapter(context, self.windows)]
        return Session(context, adapters, authorize=terminal_authority(self.authority))

    def visit(self, number, claim=None):
        require(number == 1 and claim is None and self.attempts == 0,
                "Terminal task permits one original bootstrap only")
        return super().visit(number, claim)

    def claim(self, operation):
        raise ValueError("Terminal task has no wake-up authority")

    def complete(self, claim):
        raise ValueError("Terminal task has no wake-up authority")

    def recover_terminal(self):
        context = Context("B", self.scope, str(uuid4()))
        response = self.session(context).execute("memory", {"version": 1, "action": "read",
            "arguments": {"task_id": self.manifest["task_id"]}})
        if response.get("status") != "known":
            return "unknown"
        try:
            task = response["result"]["task"]
            if task["binding"] != self.memory_binding:
                return "unknown"
            state = task["state"]
            if state in ("deferred", "declined"):
                document = self.manifest["rule_document"]
                choice = document["rule"]["task_choice"]
                expected_ref = {"generation": document["generation"], "head_sha256": document["head_sha256"],
                    "rule_version": document["rule"]["rule_version"], "rule_sha256": document["rule"]["rule_sha256"]}
                basis = {"task_id": task["task_id"], "fixture_sha256": self.memory_binding["fixture_sha256"],
                         "request_operation": self.memory_binding["request_ref"]["operation_id"],
                         "rule_ref": self.memory_binding["rule_ref"]}
                decision = task["decision"]
                if (choice not in ("defer", "decline")
                        or state != {"defer": "deferred", "decline": "declined"}[choice]
                        or expected_ref != self.memory_binding["rule_ref"]
                        or decision["choice"] != choice or decision["basis"] != basis
                        or task["version"] != 1 or len(task["history"]) != 1):
                    return "unknown"
                receipt, = task["history"]
                if (receipt["event"] != "decision" or receipt["data"] != decision
                        or receipt["head_sha256"] != task["head_sha256"]
                        or receipt["operation_id"] != operation_id(task["task_id"], "memory:decision")):
                    return "unknown"
            return state
        except (KeyError, TypeError):
            return "unknown"

    def terminal_replay(self, messages):
        """Reopen native workers and query/replay only the original decision."""
        context = Context("B", self.scope, str(uuid4()))
        session = self.session(context)
        def snapshot():
            with closing(sqlite3.connect(self.database)) as db:
                version, head = db.execute("SELECT version,head FROM meta").fetchone()
            with closing(sqlite3.connect(messages.path)) as db:
                count, = db.execute("SELECT count(*) FROM messages").fetchone()
            return {"memory_version": version, "memory_head": head, "messages": count,
                    "windows": len(self.windows.snapshot()), "provider_files": [], "starts": self.attempts}
        started_ns, started_mono = time.time_ns(), time.monotonic_ns()
        before = snapshot()
        reference = {"principal": "B", "scope": self.scope, "capability": "memory", "version": 1,
                     "operation_id": operation_id(self.manifest["task_id"], "memory:decision")}
        lookup = {"request": {"method": "lookup", "operation": reference}, "response": session.lookup(reference)}
        require(lookup["response"].get("status") == "known", "Original decision is unavailable")
        receipt = lookup["response"]["result"]["receipt"]
        command = {"version": 1, "action": "transition", "operation_id": reference["operation_id"],
                   "arguments": {"task_id": self.manifest["task_id"], "expected_version": 0,
                                 "event": "decision", "data": receipt["data"]}}
        replay = {"request": {"method": "execute", "capability": "memory", "command": command},
                  "response": session.execute("memory", command)}
        command = {"version": 1, "action": "read", "arguments": {"task_id": self.manifest["task_id"]}}
        read = {"request": {"method": "execute", "capability": "memory", "command": command},
                "response": session.execute("memory", command)}
        coordinator = coordinate_terminal(self)
        after = snapshot()
        require(before == after and replay["response"] == lookup["response"]
                and read["response"].get("status") == "known" and coordinator["replayed"],
                "Terminal replay changed original effects or lost its receipt")
        self.evidence.write("terminal-replay.json", {"started_ns": started_ns, "finished_ns": time.time_ns(),
            "started_monotonic_ns": started_mono, "finished_monotonic_ns": time.monotonic_ns(),
            "context": {"principal": "B", "scope": self.scope, "guest_boot": context.guest_boot},
            "lookup": lookup, "replay": replay, "read": read, "coordinator": coordinator,
            "before": before, "after": after})
        return read["response"]["result"]["task"]


def run(binding_file, out, state_root, grant_root, runtime):
    manifest = validate_manifest(read_binding(binding_file))
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native execution requires Linux root")
    with wall_budget(LIMITS["wall_seconds"]):
        return _execute_run(binding_file, out, state_root, grant_root, runtime, manifest)


def _execute_run(binding_file, out, state_root, grant_root, runtime, manifest, *, opportunity_policy=None,
                 adapter_type=TerminalAdapter, proof_format=None, expected_state=None):
    from experiments.task_lifecycle.native_acceptance import ReadEntry, confirmed_private_denial
    from experiments.task_lifecycle.task_rules import NativeTaskRule, UNAVAILABLE
    raw_binding = Path(binding_file).read_bytes()
    require(read_binding(binding_file) == manifest, "Approved binding changed during admission")
    if expected_state is None:
        expected_state = {"defer": "deferred", "decline": "declined"}[manifest["rule_document"]["rule"]["task_choice"]]
    if proof_format is None:
        proof_format = "reef-native-opportunity-proof-v1" if opportunity_policy is not None else "reef-native-terminal-proof-v1"
    state_root, grant_root = secure_root(state_root, 0o711), secure_root(grant_root)
    out, runtime = Path(out).absolute(), Path(runtime).absolute()
    state = state_root / manifest["run_id"]
    for path in (out, runtime, state):
        require(path.resolve() == path and not os.path.lexists(path), "Run paths must be fresh and canonical")
    require(runtime.parent == Path("/run") and runtime.name == "reef-task-" + manifest["run_id"],
            "Runtime must use the scoped run path")
    scoped = (out, runtime, state, ROOT, grant_root)
    require(all(not left.is_relative_to(right) and not right.is_relative_to(left)
                for index, left in enumerate(scoped) for right in scoped[index + 1:]),
            "Evidence, state, grants, runtime and source overlap")
    bootstrap_file = grant_root / ("bootstrap-" + manifest["bootstrap"]["grant_id"] + ".json")
    require(not os.path.lexists(bootstrap_file), "Bootstrap already has retained consumption")
    observed = inspect_native()
    for key in NATIVE_FIELDS:
        require(observed[key] == manifest[key], "Current native binding differs: " + key)
    require(observed["rule_ref"] == manifest["enrolled_rule_ref"], "Enrolled preservation binding differs")
    one, guard = _runtime()
    require(os.path.samestat(one.B.stat(), (Path("/proc/1/root") / one.B.relative_to("/")).stat())
            and os.path.samestat(one.ENTRY.stat(), (Path("/proc/1/root") / one.ENTRY.relative_to("/")).stat()),
            "Enrolled state is an isolated copy")
    for name in manifest["source_files"]:
        path = ROOT / name
        info = path.lstat()
        require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and stat.S_IMODE(info.st_mode) == 0o444, "Live source is not frozen")
        for directory in (path.parent, *path.parent.parents):
            info = directory.lstat()
            require(directory.resolve() == directory and stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                    and not info.st_mode & 0o022 and info.st_mode & 0o001, "Frozen source parent is unsafe")
    for directory in (state_root, *state_root.parents):
        info = directory.lstat()
        require(directory.resolve() == directory and stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and info.st_mode & 0o001, "State parent is not safely traversable")
    accounts = one.cycle.checked_accounts()
    b = accounts["B"]
    watcher = sys.modules["g4_watch"]
    stopped = watcher.stopped_processes(b.pw_uid, watcher.inode(one.base.QEMU.stat()))
    require(not stopped["qemu_matches"] and not stopped["b_processes"] and not stopped["b_kvm_descriptors"],
            "A B executor is already present")
    available = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    require(available >= 1536 << 20
            and min(shutil.disk_usage(path.parent).free for path in (out, runtime, state)) >= 100 << 20,
            "Insufficient storage or memory headroom")
    evidence = Evidence(out)
    evidence.copy(binding_file, "approved-binding.json")
    evidence.write("admission.json", observed)
    evidence.write("execution-before.json", stopped)
    evidence.freeze(manifest["source_files"])
    evidence.write("enrolled-before.json", observed["enrolled_inventory"])
    evidence.write("entry-before.json", observed["entry_inventory"])
    one.capture(out / "enrolled-raw-before", b)
    evidence.write("independent-rule.json", manifest["rule_document"])
    if opportunity_policy is not None:
        require(opportunity_policy == manifest["wake_policy"], "Opportunity policy changed after admission")
        evidence.write("opportunity-policy.json", opportunity_policy)
    execution, adapter, database, messages, windows = {}, None, None, None, None
    result = {"verdict": "incomplete", "starts": 0}
    try:
        class EntryRecorder:
            def record(self, kind, value):
                evidence.append("entry-workers.jsonl", {"kind": kind, **value})
        enrolled = ReadEntry(EntryRecorder(), one.ENTRY / "persistent_store.py", b.pw_uid, b.pw_gid)
        current = enrolled.open()
        evidence.write("rule-before.json", current)
        require(current.get("status") == "ready" and not current.get("writes_paused")
                and current["generation"] == 7 and current["head_sha256"] == manifest["enrolled_rule_ref"]["head_sha256"],
                "Enrolled private state changed before setup")
        for role in ("A", "core"):
            foreign = ReadEntry(EntryRecorder(), one.ENTRY / "persistent_store.py",
                                accounts[role].pw_uid, accounts[role].pw_gid)
            foreign.open()
            require(confirmed_private_denial(foreign.last_observation, accounts[role].pw_uid, accounts[role].pw_gid),
                    "Enrolled rule denial lacked normal actual-identity evidence")
        state.mkdir(mode=0o711)
        state.chmod(0o711)
        private = state / "private"
        private.mkdir(mode=0o700)
        os.chown(private, b.pw_uid, b.pw_gid)
        rule_path = private / "rule.json"
        with rule_path.open("xb") as stream:
            stream.write(canonical(manifest["rule_document"]) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(rule_path, b.pw_uid, b.pw_gid)
        rule_path.chmod(0o400)
        def independent(role):
            account = accounts[role]
            return NativeTaskRule(rule_path, rule_binding(manifest), account.pw_uid, account.pw_gid,
                owner_uid=b.pw_uid, owner_gid=b.pw_gid,
                record=lambda row: evidence.append("independent-rule-workers.jsonl", row))
        entry = independent("B")
        require(entry.open() == manifest["rule_document"], "Independent B rule read failed")
        for role in ("A", "core"):
            foreign = independent(role)
            require(foreign.open() == UNAVAILABLE
                    and _normal_worker(foreign.last_observation, accounts[role].pw_uid, accounts[role].pw_gid, UNAVAILABLE),
                    "Independent rule denial lacked normal actual-identity evidence")
        runtime.mkdir(mode=0o711)
        runtime.chmod(0o711)
        scope = rule_binding(manifest)["scope"]
        memory_binding = {"task_id": manifest["task_id"], "scope": scope, "principal": "B",
            "source_sha256": manifest["source_sha256"], "fixture_sha256": manifest["fixture_sha256"],
            "fixture": manifest["fixture"], "rule_ref": manifest["rule_ref"],
            "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                            "operation_id": operation_id(manifest["task_id"], "request")},
            "controller": {"version": 1, "operations": {"op:" + label: operation_id(manifest["task_id"], label)
                                                        for label in CONTROLLER_LABELS}},
            "owner_uid": b.pw_uid, "owner_gid": b.pw_gid,
            "retention_until_ns": manifest["retain_until_ns"], "max_events": 64}
        database = private / "task.sqlite"
        TaskLedger.create(database, memory_binding)
        evidence.write("memory/binding.json", memory_binding)
        ledger_folder = state / "windows"
        ledger_folder.mkdir(mode=0o700)
        windows = one.windows.WindowStore.create(ledger_folder, manifest["run_id"], manifest["reef_boot"],
            lambda event, **values: evidence.append("wake-events.jsonl", {"event": event, **values}))
        messages = MessageStore.provision(state / "messages.sqlite", scope=scope, task_id=manifest["task_id"],
            identities={name: accounts[name].pw_uid for name in ("A", "B")},
            fixture_sha256=manifest["fixture_sha256"], source_sha256=manifest["source_sha256"],
            expires_at_ns=manifest["expires_ns"], retention_until_ns=manifest["retain_until_ns"],
            max_message_bytes=LIMITS["message_bytes"])
        shutil.copyfile(one.cycle.STOCK / "vmlinuz", runtime / "vmlinuz")
        image, _ = one.base.image_builder.replace_init((one.cycle.STOCK / "initramfs.cpio").read_bytes(), guest_init())
        (runtime / "normal.cpio").write_bytes(image)
        for path in (runtime / "vmlinuz", runtime / "normal.cpio"):
            path.chmod(0o444)
        def authority():
            return (Path(binding_file).read_bytes() == raw_binding
                    and manifest["not_before_ns"] <= time.time_ns() < manifest["expires_ns"]
                    and not (grant_root / ("revoked-" + manifest["bootstrap"]["grant_id"])).exists())
        contexts = {name: Context(name, scope, str(uuid4())) for name in ("A", "B")}
        with ScopedMessageEndpoint(runtime / "messages.sock", messages, contexts,
                authorize=lambda *args: authority(), record=lambda row: evidence.append("message-transport.jsonl", row)) as endpoint:
            with one.base.HabitatWatch(b.pw_uid, execution) as watch:
                if opportunity_policy is not None and adapter_type is TerminalAdapter:
                    from experiments.task_lifecycle.task_live_opportunity import OpportunityLiveAdapter
                    adapter_type = OpportunityLiveAdapter
                adapter = adapter_type(manifest, evidence, one, guard, accounts, runtime, grant_root,
                    database, memory_binding, windows, endpoint, None, authority, watch, entry)
                _foreign_controls(adapter, contexts)
                if opportunity_policy is None:
                    outcome = coordinate_terminal(adapter)
                else:
                    outcome = adapter.coordinate(messages)
                result = {"verdict": "observations_complete", **outcome}
                require(result["state"] == expected_state
                    and adapter.attempts == manifest["limits"]["starts"],
                    "Native decision differs from the bound rule")
                final = adapter.terminal_replay(messages)
                evidence.write("completion-readback.json", final)
                adapter.verify_stopped()
            measured = [row["pid"] for row in execution["events"] if not row["phase"].endswith("-control")]
            require(execution["verdict"] == "pass" and measured == [row["start"]["pid"] for row in adapter.posts],
                    "Execution observer found missing or extra starts")
    except (Exception, RunExpired) as error:
        result = {"verdict": "incomplete", "error_type": type(error).__name__, "error": traceback.format_exc(),
                  "starts": 0 if adapter is None else adapter.attempts}
    finally:
        evidence.write("execution.json", execution)
        if opportunity_policy is not None and adapter is not None:
            try:
                _backup(adapter.opportunities.path, out / "opportunities.sqlite")
            except (OSError, sqlite3.Error) as error:
                result.update(verdict="incomplete", opportunity_backup_error=type(error).__name__)
                evidence.write("opportunity-backup-error.json", {"error_type": type(error).__name__})
        for source, name in ((database, "memory/task.sqlite"),
                             (None if messages is None else messages.path, "messaging/messages.sqlite"),
                             (None if windows is None else windows.path, "wakeup.sqlite")):
            if source is not None and Path(source).is_file():
                _backup(source, out / name)
        if bootstrap_file.exists():
            evidence.copy(bootstrap_file, "bootstrap-consumed.json")
        enrolled_after, entry_after = guard.tree_snapshot(one.B), guard.tree_snapshot(one.ENTRY)
        one.capture(out / "enrolled-raw-after", b)
        evidence.write("enrolled-after.json", enrolled_after)
        evidence.write("entry-after.json", entry_after)
        source_after = source_inventory()
        evidence.write("source-after.json", source_after)
        boots = [] if adapter is None else adapter.posts
        units = {post["start"]["unit"]: one.management_read(accounts["core"], post["start"]["unit"])
                 for post in boots}
        safe = all(row["properties"]["LoadState"] == "not-found" and not row["cgroup_present"] for row in units.values())
        if safe and (adapter is None or len(boots) == adapter.attempts) and runtime.exists():
            require(runtime.resolve() == runtime and runtime.parent == Path("/run")
                    and runtime.name == "reef-task-" + manifest["run_id"], "Unsafe scoped cleanup path")
            shutil.rmtree(runtime)
        evidence.write("runtime-cleanup.json", {"runtime": str(runtime), "observed_exists": runtime.exists(),
            "units": {unit: {"properties": row["properties"], "cgroup_exists": row["cgroup_present"]}
                      for unit, row in units.items()}})
        for boot in boots:
            boot["release"]["runtime_absent"] = not runtime.exists()
        evidence.write("boots.json", boots)
        preserved = {"enrolled_unchanged": enrolled_after == observed["enrolled_inventory"],
            "entry_unchanged": entry_after == observed["entry_inventory"],
            "source_unchanged": source_after == manifest["source_files"], "runtime_absent": not runtime.exists()}
        evidence.write("preservation.json", preserved)
        if not all(preserved.values()):
            result.update(verdict="incomplete", preservation=preserved)
        evidence.write("summary.json", result)
        evidence.seal({"format": proof_format, "mode": "habitat", "provider_mode": "none",
            **({"handoff_case": manifest["handoff_case"]} if "handoff_case" in manifest else {}),
            **({"policy_sha256": digest(opportunity_policy)} if opportunity_policy is not None else {}),
            "controller_sha256": manifest["images"]["controller_sha256"],
            "expected_state": expected_state,
            "run_id": manifest["run_id"], "scope": rule_binding(manifest)["scope"], "task_id": manifest["task_id"],
            "fixture": manifest["fixture"], "fixture_sha256": manifest["fixture_sha256"],
            "source_sha256": manifest["source_sha256"], "rule_sha256": manifest["rule_ref"]["rule_sha256"],
            "approved_binding_sha256": hashlib.sha256(raw_binding).hexdigest(),
            "kvm_gid": manifest["identities"]["kvm_gid"],
            "identities": {name: {**manifest["identities"][role], "groups": []}
                           for name, role in (("A", "A"), ("B", "B"), ("Core", "core"))},
            "operations": {"bootstrap": manifest["bootstrap"]["grant_id"], **{
                name: operation_id(manifest["task_id"], name) for name in (
                    "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}}})
    return result


def _foreign_controls(adapter, contexts):
    for role in ("A", "core"):
        worker = adapter.workers[role]
        context = contexts["B"]
        session = Session(context, [IdentityMemoryAdapter(context, worker, adapter.database, adapter.memory_binding)],
                          authorize=lambda *args: True)
        denied = session.execute("memory", {"version": 1, "action": "discover", "arguments": {}})
        expected = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
        require(denied == expected and _normal_worker(worker.observations[-1], worker.uid, worker.gid, expected),
                "Private task denial lacked normal actual-identity evidence")
    core = adapter.workers["core"]
    denied = core.messaging(adapter.endpoint.path, contexts["B"], {"method": "execute", "command": {
        "version": 1, "action": "inbox", "arguments": {"kind": "request"}}})
    expected = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
    require(denied == expected and _normal_worker(core.observations[-1], core.uid, core.gid, expected),
            "Core message denial lacked normal actual-identity evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--inspect", action="store_true")
    actions.add_argument("--prepare", type=Path, help="Existing native inspection JSON; prepares an unauthorized draft")
    actions.add_argument("--binding", type=Path, help="Fresh approved terminal binding")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--choice", choices=("defer", "decline"))
    for name in ("run-id", "task-id", "bootstrap-id"):
        parser.add_argument("--" + name)
    for name in ("not-before-ns", "expires-ns", "retain-until-ns"):
        parser.add_argument("--" + name, type=int)
    for name in ("state-root", "grant-root", "runtime"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    prepare_terms = (args.choice, args.run_id, args.task_id, args.bootstrap_id,
                     args.not_before_ns, args.expires_ns, args.retain_until_ns)
    execute_terms = (args.state_root, args.grant_root, args.runtime)
    if args.inspect:
        require(not any((*prepare_terms, *execute_terms)), "Inspection accepts no effect parameters")
        value = inspect_native()
    elif args.prepare:
        require(all(prepare_terms) and not any(execute_terms), "Preparation requires all explicit identities and validity")
        value = draft_manifest(read_binding(args.prepare), choice=args.choice,
            run_id=args.run_id, task_id=args.task_id, bootstrap_id=args.bootstrap_id,
            not_before_ns=args.not_before_ns, expires_ns=args.expires_ns, retain_until_ns=args.retain_until_ns)
    else:
        require(all(execute_terms) and not any(prepare_terms), "Execution accepts only the frozen approved binding and paths")
        value = run(args.binding, args.out, *execute_terms)
        print(json.dumps(value, sort_keys=True))
        raise SystemExit(0 if value["verdict"] == "observations_complete" else 1)
    with args.out.open("xb") as stream:
        stream.write(canonical(value) + b"\n")
    print(json.dumps({"output": str(args.out), "starts": 0, "provider_submissions": 0}, sort_keys=True))


if __name__ == "__main__":
    main()
