"""Prepare or execute one explicitly authorized, frozen three-Habitat task run.

Imports reuse existing launch, authenticated serial, release, and scoped cleanup
primitives only. This runner never installs an entry, resets enrolled B, repairs
historical evidence, or infers a new provider grant from an existing credential.
"""

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import stat
import sys
import threading
import time
import traceback
from uuid import UUID, uuid4

from reef.capabilities.contracts import Field, validate_fields
from reef.capabilities import Context, Session
from experiments.task_lifecycle.rules import RulesAdapter
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.task_lifecycle.task_cognition import CognitionAdapter, CognitionBackend, PROJECTION, INPUT_LIMIT, OUTPUT_LIMIT, provider_sender, validate_grant
from experiments.task_lifecycle.task_endpoint import IdentityMemoryAdapter, IdentityMessagingAdapter, IdentityWorker, ScopedMessageEndpoint
from experiments.task_lifecycle.task_evidence import Evidence, ROOT, RUNTIME_SUPPORT, source_inventory, source_locator
from experiments.task_lifecycle.task_memory import CONTROLLER_LABELS, TaskLedger, RULE
from experiments.task_lifecycle.task_messaging import MessageStore
from experiments.task_lifecycle.task_protocol import GuestSession, guest_init
from experiments.task_lifecycle.task_stage import coordinate
from experiments.task_lifecycle.task_workflow import canonical, digest, operation_id


LIMITS = {"starts": 3, "provider_calls": 1, "requests": 1, "results": 1, "acknowledgements": 1,
          "wall_seconds": 360, "habitat_runtime_seconds": 100, "habitat_memory_bytes": 536870912,
          "guest_memory_mib": 256, "cpus": 1, "message_bytes": 2048,
          "retention_seconds": 86400, "quiet_seconds": 5}
ID = Field(str, pattern="[0-9a-f]{32}")
HASH = Field(str, pattern="[0-9a-f]{64}")


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_manifest(row, *, require_live=True, now_ns=None):
    """Validate reviewable terms without silently filling missing live bindings."""
    fields = {"format", "run_id", "task_id", "reef_boot", "hostname", "bios_uuid", "authorization",
              "identities", "source_files", "source_sha256", "entry_files", "enrolled_inventory_sha256",
              "head_file_sha256", "rule_ref", "fixture", "fixture_sha256", "images", "bootstrap",
              "provider_grant", "limits", "not_before_ns", "expires_ns", "retain_until_ns"}
    require(type(row) is dict and set(row) == fields and row["format"] == "reef-integrated-task-run-v1",
            "Invalid integrated run manifest fields")
    for key in ("run_id", "task_id"):
        ID.validate(row[key])
    require(row["run_id"] != row["task_id"], "Run and workflow IDs must differ")
    for key in ("reef_boot", "bios_uuid"):
        require(str(UUID(row[key])) == row[key], "Noncanonical native identity")
    require(row["hostname"] == "reef-core-01" and row["limits"] == LIMITS,
            "Host or resource ceilings differ")
    require(all(type(row[key]) is int for key in ("not_before_ns", "expires_ns", "retain_until_ns"))
            and 0 < row["not_before_ns"] < row["expires_ns"] < row["retain_until_ns"]
            <= row["not_before_ns"] + LIMITS["retention_seconds"] * 10 ** 9,
            "Invalid finite run validity or retention")
    validate_fields({"authorized": Field(bool), "reference": Field(str, max_length=256),
                     "scope": Field(str, choices=("bounded-three-visit-task",))}, row["authorization"])
    identities = row["identities"]
    require(type(identities) is dict and set(identities) == {"A", "B", "core", "kvm_gid"}, "Missing native identities")
    for name in ("A", "B", "core"):
        validate_fields({"name": Field(str, max_length=64), "uid": Field(int, minimum=1),
                         "gid": Field(int, minimum=1)}, identities[name])
    require(len({identities[name]["uid"] for name in ("A", "B", "core")}) == 3
            and type(identities["kvm_gid"]) is int and identities["kvm_gid"] > 0, "Overlapping native identities")
    validate_fields(RULE, row["rule_ref"])
    require(row["rule_ref"]["generation"] == 7
            and row["rule_ref"]["rule_version"] == "bounded-rest-deferral-v2",
            "Live controller still requires the enrolled generation-7 rule")
    require(row["fixture"] == PROJECTION and digest(row["fixture"]) == row["fixture_sha256"], "Fixture mismatch")
    for key in ("source_sha256", "fixture_sha256", "enrolled_inventory_sha256", "head_file_sha256"):
        HASH.validate(row[key])
    require(type(row["source_files"]) is dict and row["source_files"]
            and digest(row["source_files"]) == row["source_sha256"], "Frozen source digest differs")
    for name, value in row["source_files"].items():
        require(type(name) is str and not Path(name).is_absolute() and ".." not in Path(name).parts
                and "\\" not in name and source_locator(name),
                "Invalid source locator")
        validate_fields({"bytes": Field(int, minimum=0, maximum=32 << 20), "sha256": HASH}, value)
    require(type(row["entry_files"]) is dict and row["entry_files"], "Installed entry inventory absent")
    for name, value in row["entry_files"].items():
        require(Path(name).name == name and name.endswith(".py"), "Invalid entry locator")
        HASH.validate(value)
    require("controller_sha256" in row["images"], "controller image binding is required")
    validate_fields({name: HASH for name in ("kernel_sha256", "stock_initramfs_sha256", "qemu_sha256",
                                            "image_sha256", "controller_sha256")}, row["images"])
    bootstrap = row["bootstrap"]
    validate_fields({"grant_id": ID, "not_before_ns": Field(int, minimum=1), "expires_ns": Field(int, minimum=1),
                     "approval_ref": Field(str, max_length=256)}, bootstrap)
    require(row["not_before_ns"] <= bootstrap["not_before_ns"] < bootstrap["expires_ns"] <= row["expires_ns"],
            "Bootstrap exceeds run validity")
    grant = row["provider_grant"]
    validate_grant(grant)
    require(grant["scope"] == row["run_id"] + ":" + row["reef_boot"]
            and grant["task_id"] == row["task_id"] and grant["source_sha256"] == row["source_sha256"]
            and grant["fixture_sha256"] == row["fixture_sha256"] and grant["projection"] == row["fixture"]
            and grant["rule_sha256"] == row["rule_ref"]["rule_sha256"]
            and grant["retain_until"] * 10 ** 9 <= row["retain_until_ns"], "Provider and task binding differ")
    require(len({row["run_id"], row["task_id"], bootstrap["grant_id"], grant["grant_id"]}) == 4,
            "Run, task, and grant IDs must differ")
    if require_live:
        controller = row["source_files"].get("experiments/task_lifecycle/task_guest.sh")
        require(controller is not None and controller["sha256"] == row["images"]["controller_sha256"],
                "controller image and frozen source differ")
        now_ns = time.time_ns() if now_ns is None else now_ns
        require(row["authorization"]["authorized"] and row["authorization"]["reference"] not in ("", "pending")
                and row["not_before_ns"] <= now_ns < row["expires_ns"], "Fresh run authorization is absent or expired")
        require(grant["authorized"] and grant["approval_ref"] not in ("", "pending")
                and all(grant["rights"].values()) and grant["max_calls"] == 1
                and grant["input_token_limit"] >= INPUT_LIMIT and grant["output_token_limit"] >= OUTPUT_LIMIT
                and grant["spending_limit_nusd"] >= (
                    INPUT_LIMIT * grant["input_rate_nusd"] + OUTPUT_LIMIT * grant["output_rate_nusd"])
                and grant["not_before"] <= now_ns / 10 ** 9 < grant["expires_at"]
                and grant["pricing_verified_at"] <= now_ns / 10 ** 9 < grant["pricing_expires_at"],
                "Fresh provider authorization is absent or expired")
        require(bootstrap["approval_ref"] not in ("", "pending")
                and bootstrap["not_before_ns"] <= now_ns < bootstrap["expires_ns"], "Bootstrap authorization is absent or expired")
    return row


class BootstrapGrant:
    """One exclusive consumption in a stable grant namespace, outside the run."""

    def __init__(self, grant_root, manifest, guest, *, now_ns=time.time_ns):
        self.root, self.manifest, self.guest, self.now_ns = Path(grant_root), manifest, guest, now_ns
        self.record = {**manifest["bootstrap"], "run_id": manifest["run_id"], "reef_boot": manifest["reef_boot"],
                       "unit": guest.unit, "instance": guest.instance, "uid": guest.b.pw_uid, "maximum_starts": 1}

    def consume(self, index):
        require(index == 1 and self.record["not_before_ns"] <= self.now_ns() < self.record["expires_ns"]
                and self.record["approval_ref"] not in ("", "pending")
                and self.record["unit"] == self.guest.unit and self.record["instance"] == self.guest.instance,
                "Original bootstrap is unavailable")
        target = self.root / ("bootstrap-" + self.record["grant_id"] + ".json")
        with target.open("xb") as stream:
            stream.write(canonical({**self.record, "consumed_ns": self.now_ns()}))
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix":
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


class RunExpired(BaseException):
    pass


@contextmanager
def wall_budget(seconds):
    """Separate signal preserves the sender's own bounded SIGALRM deadline."""
    def expired(signum, frame):
        raise RunExpired("Integrated run exceeded its wall-clock budget")
    previous = signal.signal(signal.SIGUSR1, expired)
    timer = threading.Timer(seconds, lambda: os.kill(os.getpid(), signal.SIGUSR1))
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        timer.join(1)
        signal.signal(signal.SIGUSR1, previous)


def secure_root(path, mode=0o700):
    path = Path(path).absolute()
    info = path.lstat()
    require(path.resolve() == path and stat.S_ISDIR(info.st_mode) and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) == mode, "Unbound private operator directory")
    return path


def _runtime():
    from experiments.legacy.g4_cognition.rule_revision_stage import load_runtime
    return load_runtime()[:2]


def inspect_native():
    """Observe native bindings without starts/sends; legacy reads retain safety pauses."""
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native inspection requires Linux root")
    import grp
    one, guard = _runtime()
    accounts = one.cycle.checked_accounts()
    enrolled, entry = guard.tree_snapshot(one.B), guard.tree_snapshot(one.ENTRY)
    current = one.current_head(accounts["B"])
    records = []
    class Recorder:
        def record(self, kind, value):
            records.append({"kind": kind, **value})
    from experiments.task_lifecycle.native_acceptance import ReadEntry
    owner = accounts["B"]
    private = ReadEntry(Recorder(), one.ENTRY / "persistent_store.py", owner.pw_uid, owner.pw_gid).open()
    require(private.get("status") == "ready" and private.get("generation") == 7 and not private.get("writes_paused"),
            "Enrolled generation-7 private rule is unavailable")
    rule_ref = {"generation": private["generation"], "head_sha256": private["head_sha256"],
                "rule_version": private["rule"]["rule_version"], "rule_sha256": private["rule"]["rule_sha256"]}
    source = source_inventory()
    image, image_record = one.base.image_builder.replace_init(
        (one.cycle.STOCK / "initramfs.cpio").read_bytes(), guest_init())
    return {"reef_boot": one.base.BOOT.read_text().strip(), "hostname": socket.gethostname(),
            "bios_uuid": Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower(),
            "identities": {**{name: {"name": accounts[name].pw_name, "uid": accounts[name].pw_uid,
                                     "gid": accounts[name].pw_gid} for name in ("A", "B", "core")},
                           "kvm_gid": grp.getgrnam("kvm").gr_gid},
            "source_files": source, "source_sha256": digest(source), "entry_files": one.check_entry(),
            "head": current, "head_file_sha256": sha(one.B / "head.json"),
            "rule_ref": rule_ref, "private_read_observations": records,
            "enrolled_inventory_sha256": enrolled["tree_sha256"], "enrolled_inventory": enrolled,
            "entry_inventory": entry,
            "images": {"kernel_sha256": sha(one.cycle.STOCK / "vmlinuz"),
                       "stock_initramfs_sha256": image_record["base_sha256"],
                       "qemu_sha256": sha(one.base.QEMU), "image_sha256": hashlib.sha256(image).hexdigest(),
                       "controller_sha256": image_record["init_sha256"]},
            "observed_ns": time.time_ns(), "starts": 0, "provider_submissions": 0}


def _backup(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(destination)) as target:
        src.backup(target)


def _normal_worker(record, uid, gid, expected):
    identity = record.get("observed_identity", {})
    return (record.get("returncode") == 0 and not record.get("exception_type") and not record.get("timed_out")
            and not record.get("stderr")
            and identity.get("uid") == uid and identity.get("gid") == gid and identity.get("groups") == []
            and record.get("reply") == expected)


class LiveAdapter:
    def __init__(self, manifest, evidence, one, guard, accounts, runtime, grant_root, task_database,
                 memory_binding, windows, endpoint, provider, authority, watch, entry):
        self.manifest, self.evidence, self.one, self.accounts = manifest, evidence, one, accounts
        self.runtime, self.grant_root, self.database, self.memory_binding = runtime, grant_root, task_database, memory_binding
        self.windows, self.endpoint, self.provider, self.authority, self.watch, self.entry = windows, endpoint, provider, authority, watch, entry
        self.scope = manifest["run_id"] + ":" + manifest["reef_boot"]
        self.habitat = guard.guarded_habitat(one.cycle.Habitat, one.cycle.properties)
        self.posts, self.boots, self.attempts = [], set(), 0
        def capture_worker(role, row):
            mode = row["request"]["mode"]
            purpose = row["request"].get("phase", mode)
            expected = None
            if role in ("A", "core") and mode == "memory":
                purpose = "negative"
                expected = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
            elif role == "core" and mode == "messaging":
                purpose = "negative"
                expected = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
            evidence.append("workers.jsonl", {**row, "role": "Core" if role == "core" else role,
                "purpose": purpose, **({"expected_response": expected} if expected is not None else {})})
        self.workers = {name: IdentityWorker(accounts[name].pw_uid, accounts[name].pw_gid,
            record=lambda row, role=name: capture_worker(role, row)) for name in ("A", "B", "core")}

    def check_bindings(self):
        require(source_inventory() == self.manifest["source_files"]
                and self.one.check_entry() == self.manifest["entry_files"], "Source or installed entry changed before visit")
        view = self.entry.open()
        require(view.get("status") == "ready" and not view.get("writes_paused")
                and {"generation": view["generation"], "head_sha256": view["head_sha256"],
                     "rule_version": view["rule"]["rule_version"], "rule_sha256": view["rule"]["rule_sha256"]}
                == self.manifest["rule_ref"], "Enrolled rule changed before visit")

    def a_worker(self, phase):
        require(self.authority(), "Run authority no longer current")
        context = self.endpoint.contexts["A"]
        response = self.workers["A"].a_worker(self.endpoint.path, context,
            self.manifest["task_id"], self.manifest["fixture_sha256"], phase)
        self.evidence.append("a-workers.jsonl", {"phase": phase, "response": response})
        return response

    def session(self, context):
        adapters = [IdentityMemoryAdapter(context, self.workers["B"], self.database, self.memory_binding),
                    RulesAdapter(context, self.entry), CognitionAdapter(context, self.provider),
                    IdentityMessagingAdapter(context, self.workers["B"], self.endpoint.path),
                    WakeupAdapter(context, self.windows)]
        return Session(context, adapters, authorize=lambda context, capability, action, args, op=None:
                       self.authority() and not (capability == "rules" and action != "read"))

    def visit(self, number, claim=None):
        self.check_bindings()
        require(self.authority() and number == self.attempts + 1 and 1 <= number <= 3,
                "Visit order, authority, or maximum start count differs")
        require((number == 1) == (claim is None), "Only the bootstrap may start without its original claim")
        self.attempts += 1
        folder = self.evidence.path / ("boot-" + str(number))
        folder.mkdir(mode=0o700)
        guest = self.habitat(self.manifest["run_id"], number, self.runtime, self.runtime / "vmlinuz",
            self.runtime / "normal.cpio", self.accounts, folder, self.watch, self.one.base.Events(folder))
        guest.unit = ("reef-task-" + self.manifest["run_id"] + "-bootstrap-b.service") if claim is None else claim["unit"]
        grant = self.launch_grant(guest, number, claim, folder)
        normal, outcome, proc_status, management, hello = False, None, None, None, None
        try:
            guest.start(grant, number)
            require(guest.boot != self.manifest["reef_boot"] and guest.boot not in self.boots, "Guest boot was reused")
            self.boots.add(guest.boot)
            proc_status = (Path("/proc") / str(guest.pid) / "status").read_text()
            raw_events = [json.loads(line) for line in (folder / "events.jsonl").read_bytes().splitlines()]
            hellos = [row["line"] for row in raw_events if row.get("event") == "from_guest"
                      and row.get("line", "").startswith("G4 READY ")]
            require(len(hellos) == 1 and hellos[0].split()[2] == guest.boot, "Actual guest READY frame unavailable")
            hello = hellos[0]
            self.evidence.write(f"boot-{number}/proc-status.json", {"pid": guest.pid, "text": proc_status})
            context = Context("B", self.scope, guest.boot)
            self.endpoint.bind_context(context)
            backend = self.evidence.session(self.session(context), number)
            outcome = self.run_guest(guest, backend, number)
            management = self.one.management_read(self.accounts["core"], guest.unit)
            self.evidence.write(f"boot-{number}/management-release.json", management)
            props = management["properties"]
            require(props["Result"] == "success" and props["SubState"] == "exited" and props["MainPID"] == "0"
                    and props["ExecMainStatus"] == "0" and props["InvocationID"] == guest.unit_id,
                    "Normal worker release was not established")
            normal = True
        finally:
            try:
                guest.close()
            finally:
                self.evidence.write(f"boot-{number}/release-status.json", {"normal": normal,
                    "unit": guest.unit, "invocation": guest.unit_id, "guest_boot": guest.boot})
        self.one.idle.h32.require_absent(guest.unit)
        final_management = self.one.management_read(self.accounts["core"], guest.unit)
        self.evidence.write(f"boot-{number}/management-final.json", final_management)
        require(final_management["properties"]["LoadState"] == "not-found" and not final_management["cgroup_present"],
                "Final Core query did not establish scoped unit cleanup")
        credentials = dict(line.split(":", 1) for line in proc_status.splitlines() if ":" in line)
        self.posts.append({"visit": number, "guest_boot": guest.boot, "principal": "B",
            "start": {"authority": "bootstrap" if claim is None else "wakeup",
                      "operation_id": self.manifest["bootstrap"]["grant_id"] if claim is None else self.claim_reference(claim),
                      "unit": guest.unit, "invocation": guest.unit_id, "uid": int(credentials["Uid"].split()[0]),
                      "gid": int(credentials["Gid"].split()[0]), "groups": list(map(int, credentials["Groups"].split())),
                      "outer_boot": self.manifest["reef_boot"], "pid": guest.pid, **self.manifest["images"],
                      "authenticated": True, "kvm": True, "proc_status": proc_status,
                      "guest_hello": hello},
            "release": {"normal": normal, "management": management["properties"],
                        "process_absent": not (Path("/proc") / str(guest.pid)).exists(),
                        "unit_absent": True, "runtime_absent": False}, "outcome": outcome})
        self.watch.checkpoint("after integrated task visit " + str(number))
        return outcome

    def run_guest(self, guest, backend, number):
        relay = GuestSession(guest, backend, lambda row: self.evidence.append(
            "guest-frames.jsonl", {"visit": number, **row}), lose_cognition_reply=number == 1)
        outcome = relay.run_controller(self.manifest["source_sha256"])
        guest.release()
        return outcome

    def launch_grant(self, guest, number, claim, folder):
        return (BootstrapGrant(self.grant_root, self.manifest, guest) if claim is None
                else self.one.Due(self.windows, claim, guest, folder, number))

    def claim_reference(self, claim):
        return claim["operation"]

    def claim(self, operation):
        row = self.windows.lookup(operation)
        number = self.attempts + 1
        if row is None or row["state"] != "pending" or row["purpose"] != "visit-" + str(number):
            return None
        require(operation == operation_id(self.manifest["task_id"], row["purpose"]), "Replacement window refused")
        while time.monotonic_ns() < row["due_ns"]:
            require(self.authority(), "Run authority expired while awaiting the original window")
            time.sleep(min(.1, (row["due_ns"] - time.monotonic_ns()) / 10 ** 9))
        claim = self.windows.claim(operation)
        require(self.windows.claim(operation) is None, "Original window was claimable twice")
        self.evidence.write("claim-" + str(number) + ".json", {"original": row, "claim": claim, "duplicate": None})
        return claim

    def complete(self, claim):
        post = self.posts[-1]
        completed = self.windows.finish(claim["operation"], post["start"]["unit"],
                                        post["start"]["invocation"], post["guest_boot"])
        require(completed["state"] == "completed", "Original window completion unavailable")

    def verify_stopped(self):
        replays = []
        for row in self.windows.snapshot():
            if row["state"] in ("claimed", "completed"):
                replay = self.windows.replay(row["operation"])
                require(replay is None, "Consumed window became claimable")
                replays.append({"operation_id": row["operation"], "claim": replay, "monotonic_ns": time.monotonic_ns()})
        self.evidence.write("wakeup-replays.json", replays)
        started, started_monotonic = time.time_ns(), time.monotonic_ns()
        end = time.monotonic() + LIMITS["quiet_seconds"]
        while time.monotonic() < end:
            self.watch.checkpoint("quiet after integrated task")
            time.sleep(.1)
        self.evidence.write("quiet-observation.json", {"started_ns": started, "finished_ns": time.time_ns(),
            "started_monotonic_ns": started_monotonic, "finished_monotonic_ns": time.monotonic_ns(),
            "seconds": LIMITS["quiet_seconds"], "starts_before": self.attempts, "starts_after": self.attempts})


def _execute_run(binding_file, out, state_root, grant_root, runtime, *, key_loader):
    """No live effect is admitted until all exact grants and current bindings pass."""
    raw_binding = Path(binding_file).read_bytes()
    manifest = validate_manifest(json.loads(raw_binding))
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Live execution requires Linux root")
    state_root, grant_root = secure_root(state_root, 0o711), secure_root(grant_root)
    out, runtime = Path(out).absolute(), Path(runtime).absolute()
    state = state_root / manifest["run_id"]
    for path in (out, runtime, state):
        require(path.resolve() == path and not os.path.lexists(path), "Run paths must be fresh and canonical")
    require(runtime.parent == Path("/run") and runtime.name == "reef-task-" + manifest["run_id"],
            "Runtime must use the scoped run path")
    scoped_paths = (out, runtime, state, ROOT)
    require(all(not left.is_relative_to(right) and not right.is_relative_to(left)
                for index, left in enumerate(scoped_paths) for right in scoped_paths[index + 1:]),
            "Evidence, state, runtime, and source overlap")
    require(not os.path.lexists(grant_root / manifest["provider_grant"]["grant_id"])
            and not os.path.lexists(grant_root / ("bootstrap-" + manifest["bootstrap"]["grant_id"] + ".json")),
            "A stable provider or bootstrap grant already has retained state")
    evidence = Evidence(out)
    one, guard = _runtime()
    approved_hash = hashlib.sha256(raw_binding).hexdigest()
    evidence.copy(binding_file, "approved-binding.json")
    observed = inspect_native()
    evidence.write("admission.json", observed)
    for key in ("reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256",
                "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images"):
        require(observed[key] == manifest[key], "Current native binding differs: " + key)
    require(observed["head"]["generation"] == 7 and observed["head"]["sha256"] == manifest["rule_ref"]["head_sha256"],
            "Enrolled generation-7 head differs")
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
                    and not info.st_mode & 0o022 and info.st_mode & 0o001,
                    "Public source parent is unsafe or not traversable by native workers")
    for directory in (state_root, *state_root.parents):
        info = directory.lstat()
        require(directory.resolve() == directory and stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and info.st_mode & 0o001, "Task state parent is not safely traversable")
    accounts = one.cycle.checked_accounts()
    b = accounts["B"]
    execution = {}
    watcher_module = sys.modules["g4_watch"]
    stopped = watcher_module.stopped_processes(b.pw_uid, watcher_module.inode(one.base.QEMU.stat()))
    evidence.write("execution-before.json", stopped)
    require(not stopped["qemu_matches"] and not stopped["b_processes"] and not stopped["b_kvm_descriptors"],
            "A B executor is already present")
    available_memory = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    require(available_memory >= 1536 << 20
            and min(shutil.disk_usage(path.parent).free for path in (out, runtime, state)) >= 100 << 20,
            "Insufficient storage headroom")
    evidence.freeze(manifest["source_files"])
    evidence.write("enrolled-before.json", observed["enrolled_inventory"])
    evidence.write("entry-before.json", observed["entry_inventory"])
    one.capture(out / "enrolled-raw-before", b)

    def authority():
        return (Path(binding_file).read_bytes() == raw_binding and time.time_ns() < manifest["expires_ns"]
                and not (grant_root / ("revoked-" + manifest["bootstrap"]["grant_id"])).exists()
                and not (grant_root / ("revoked-" + manifest["provider_grant"]["grant_id"])).exists())

    class EntryRecorder:
        def record(self, kind, value):
            evidence.append("entry-workers.jsonl", {"kind": kind, **value})
    from experiments.task_lifecycle.native_acceptance import ReadEntry, confirmed_private_denial
    entry = ReadEntry(EntryRecorder(), one.ENTRY / "persistent_store.py", b.pw_uid, b.pw_gid)
    initial_rule = entry.open()
    require(initial_rule.get("status") == "ready" and initial_rule.get("generation") == 7
            and {"generation": initial_rule["generation"], "head_sha256": initial_rule["head_sha256"],
                 "rule_version": initial_rule["rule"]["rule_version"], "rule_sha256": initial_rule["rule"]["rule_sha256"]}
            == manifest["rule_ref"], "Current private rule is unavailable or changed")
    evidence.write("rule-before.json", initial_rule)
    for role in ("A", "core"):
        foreign = ReadEntry(EntryRecorder(), one.ENTRY / "persistent_store.py", accounts[role].pw_uid, accounts[role].pw_gid)
        foreign.open()
        require(confirmed_private_denial(foreign.last_observation, accounts[role].pw_uid, accounts[role].pw_gid),
                "A/Core rule denial was not an explicit normal worker observation")
    state.mkdir(mode=0o711)
    state.chmod(0o711)
    private = state / "private"
    private.mkdir(mode=0o700)
    os.chown(private, b.pw_uid, b.pw_gid)
    runtime.mkdir(mode=0o711)
    runtime.chmod(0o711)
    database, ledger_folder = private / "task.sqlite", state / "windows"
    ledger_folder.mkdir(mode=0o700)
    scope = manifest["run_id"] + ":" + manifest["reef_boot"]
    memory_binding = {"task_id": manifest["task_id"], "scope": scope, "principal": "B",
        "source_sha256": manifest["source_sha256"], "fixture_sha256": manifest["fixture_sha256"],
        "fixture": manifest["fixture"], "rule_ref": manifest["rule_ref"],
        "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                        "operation_id": operation_id(manifest["task_id"], "request")},
        "controller": {"version": 1, "operations": {"op:" + label: operation_id(manifest["task_id"], label)
                                                    for label in CONTROLLER_LABELS}},
        "owner_uid": b.pw_uid, "owner_gid": b.pw_gid, "retention_until_ns": manifest["retain_until_ns"], "max_events": 64}
    TaskLedger.create(database, memory_binding)
    evidence.write("memory/binding.json", memory_binding)
    windows = one.windows.WindowStore.create(ledger_folder, manifest["run_id"], manifest["reef_boot"],
                                            lambda event, **values: evidence.append("wake-events.jsonl", {"event": event, **values}))
    messages = MessageStore.provision(state / "messages.sqlite", scope=scope, task_id=manifest["task_id"],
        identities={name: accounts[name].pw_uid for name in ("A", "B")}, fixture_sha256=manifest["fixture_sha256"],
        source_sha256=manifest["source_sha256"], expires_at_ns=manifest["expires_ns"],
        retention_until_ns=manifest["retain_until_ns"], max_message_bytes=LIMITS["message_bytes"])
    provider_folder = CognitionBackend.provision(grant_root, manifest["provider_grant"])
    def provider_authority(context, grant, phase):
        return (authority() and (phase != "send" or (
            source_inventory() == manifest["source_files"] and one.check_entry() == manifest["entry_files"]
            and sha(one.B / "head.json") == manifest["head_file_sha256"])))
    provider = CognitionBackend(provider_folder,
        sender=provider_sender(manifest["provider_grant"], key_loader), authorize=provider_authority)
    shutil.copyfile(one.cycle.STOCK / "vmlinuz", runtime / "vmlinuz")
    image, _ = one.base.image_builder.replace_init((one.cycle.STOCK / "initramfs.cpio").read_bytes(), guest_init())
    (runtime / "normal.cpio").write_bytes(image)
    for path in (runtime / "vmlinuz", runtime / "normal.cpio"):
        path.chmod(0o444)
    contexts = {name: Context(name, scope, str(uuid4())) for name in ("A", "B")}
    adapter, result = None, {"verdict": "incomplete", "starts": 0}
    try:
        with ScopedMessageEndpoint(runtime / "messages.sock", messages, contexts,
                authorize=lambda *args: authority(), record=lambda row: evidence.append("message-transport.jsonl", row)) as endpoint:
            with one.base.HabitatWatch(b.pw_uid, execution) as watch:
                adapter = LiveAdapter(manifest, evidence, one, guard, accounts, runtime, grant_root, database,
                    memory_binding, windows, endpoint, provider, authority, watch, entry)
                for role in ("A", "core"):
                    worker = adapter.workers[role]
                    context = contexts["B"]
                    session = Session(context, [IdentityMemoryAdapter(context, worker, database, memory_binding)], authorize=lambda *args: True)
                    denied = session.execute("memory", {"version": 1, "action": "discover", "arguments": {}})
                    expected = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
                    require(denied == expected and _normal_worker(worker.observations[-1], worker.uid, worker.gid, expected),
                            "Private task denial lacked normal actual-identity evidence")
                core = adapter.workers["core"]
                denied = core.messaging(endpoint.path, contexts["B"], {"method": "execute", "command": {
                    "version": 1, "action": "inbox", "arguments": {"kind": "request"}}})
                expected = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
                require(denied == expected and _normal_worker(core.observations[-1], core.uid, core.gid, expected),
                        "Core message denial lacked normal actual-identity evidence")
                result = {"verdict": "observations_complete", **coordinate(adapter)}
            measured = [row["pid"] for row in execution["events"] if not row["phase"].endswith("-control")]
            require(execution["verdict"] == "pass" and measured == [row["start"]["pid"] for row in adapter.posts],
                    "Execution observer found missing or extra starts")
            final = adapter.session(endpoint.contexts["B"]).execute("memory", {"version": 1, "action": "read",
                                                                                 "arguments": {"task_id": manifest["task_id"]}})
            require(final["status"] == "known", "Independent post-release task recovery is unavailable")
            evidence.write("completion-readback.json", final["result"]["task"])
    except (Exception, RunExpired) as error:
        result = {"verdict": "incomplete", "error_type": type(error).__name__, "error": traceback.format_exc(),
                  "starts": 0 if adapter is None else adapter.attempts}
    finally:
        evidence.write("execution.json", execution)
        _backup(database, out / "memory/task.sqlite")
        _backup(messages.path, out / "messaging/messages.sqlite")
        _backup(windows.path, out / "wakeup.sqlite")
        for path in provider_folder.iterdir():
            if path.is_file():
                evidence.copy(path, "cognition/" + path.name)
        bootstrap_file = grant_root / ("bootstrap-" + manifest["bootstrap"]["grant_id"] + ".json")
        if bootstrap_file.exists():
            evidence.copy(bootstrap_file, "bootstrap-consumed.json")
        enrolled_after, entry_after = guard.tree_snapshot(one.B), guard.tree_snapshot(one.ENTRY)
        one.capture(out / "enrolled-raw-after", b)
        evidence.write("enrolled-after.json", enrolled_after)
        evidence.write("entry-after.json", entry_after)
        source_after = source_inventory()
        evidence.write("source-after.json", source_after)
        retained_units = [post["start"]["unit"] for post in ([] if adapter is None else adapter.posts)]
        final_units = {unit: one.management_read(accounts["core"], unit) for unit in retained_units}
        safe = all(row["properties"]["LoadState"] == "not-found" and not row["cgroup_present"]
                   for row in final_units.values())
        if safe and (adapter is None or len(adapter.posts) == adapter.attempts):
            require(runtime.resolve() == runtime and runtime != runtime.parent and runtime.parent == Path("/run"),
                    "Refusing cleanup outside the scoped runtime directory")
            shutil.rmtree(runtime)
        evidence.write("runtime-cleanup.json", {"runtime": str(runtime), "observed_exists": runtime.exists(),
            "units": {unit: {"properties": row["properties"], "cgroup_exists": row["cgroup_present"]}
                      for unit, row in final_units.items()}})
        boots = [] if adapter is None else adapter.posts
        for post in boots:
            post["release"]["runtime_absent"] = not runtime.exists()
        evidence.write("boots.json", boots)
        preserved = {"enrolled_unchanged": enrolled_after == observed["enrolled_inventory"],
            "entry_unchanged": entry_after == observed["entry_inventory"], "source_unchanged": source_after == manifest["source_files"],
            "runtime_absent": not runtime.exists()}
        evidence.write("preservation.json", preserved)
        if not all(preserved.values()):
            result.update(verdict="incomplete", preservation=preserved)
        evidence.write("summary.json", result)
        evidence.seal({"format": "reef-task-controller-proof-v1", "mode": "habitat", "provider_mode": "live",
            "controller_sha256": manifest["images"]["controller_sha256"], "expected_state": "completed",
            "run_id": manifest["run_id"], "scope": scope, "task_id": manifest["task_id"],
            "fixture": manifest["fixture"], "fixture_sha256": manifest["fixture_sha256"],
            "source_sha256": manifest["source_sha256"], "rule_sha256": manifest["rule_ref"]["rule_sha256"],
            "approved_binding_sha256": approved_hash, "kvm_gid": manifest["identities"]["kvm_gid"],
            "identities": {name: {**manifest["identities"][role], "groups": []}
                           for name, role in (("A", "A"), ("B", "B"), ("Core", "core"))},
            "operations": {"bootstrap": manifest["bootstrap"]["grant_id"], **{
                name: operation_id(manifest["task_id"], name) for name in (
                    "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}}})
    return result


def run(binding_file, out, state_root, grant_root, runtime, *, key_loader):
    """Retain failed admission/setup attempts without repairing or reusing them."""
    manifest = validate_manifest(json.loads(Path(binding_file).read_bytes()))
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Live execution requires Linux root")
    out, runtime = Path(out).absolute(), Path(runtime).absolute()
    output_was_absent, runtime_was_absent = not os.path.lexists(out), not os.path.lexists(runtime)
    try:
        with wall_budget(LIMITS["wall_seconds"]):
            return _execute_run(binding_file, out, state_root, grant_root, runtime, key_loader=key_loader)
    except (Exception, RunExpired) as error:
        if output_was_absent and out.is_dir() and out.resolve() == out:
            failure = {"verdict": "incomplete", "error_type": type(error).__name__,
                       "error": traceback.format_exc(), "run_id": manifest["run_id"]}
            # Before a boot folder exists this runner has made no launch call.
            # Any failed or unresolved boot keeps its runtime for scoped review.
            if (runtime_was_absent and runtime.is_dir() and runtime.resolve() == runtime
                    and runtime.parent == Path("/run") and runtime.name == "reef-task-" + manifest["run_id"]
                    and not list(out.glob("boot-*"))):
                shutil.rmtree(runtime)
            with (out / "failed-attempt.json").open("xb") as stream:
                stream.write(canonical(failure) + b"\n")
            if not (out / "manifest.json").exists():
                members = {path.relative_to(out).as_posix(): {"bytes": path.stat().st_size, "sha256": sha(path)}
                           for path in out.rglob("*") if path.is_file() and not path.is_symlink()}
                with (out / "failed-manifest.json").open("xb") as stream:
                    stream.write(canonical({"format": "reef-task-failed-attempt-v1", "members": members}) + b"\n")
            return failure
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true", help="Read current native bindings; zero starts and provider sends")
    for name in ("binding", "out", "state-root", "grant-root", "runtime", "credential-file"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.inspect:
        require(not any((args.binding, args.state_root, args.grant_root, args.runtime, args.credential_file)),
                "Inspection accepts no effect or credential arguments")
        observed = inspect_native()
        if args.out:
            Evidence(args.out).write("inspection.json", observed)
        print(json.dumps(observed, sort_keys=True))
        return
    require(all((args.binding, args.out, args.state_root, args.grant_root, args.runtime, args.credential_file)),
            "Explicit binding, output, state, stable grants, runtime, and private credential file are required")
    def credential():
        path = args.credential_file.absolute()
        info = path.lstat()
        require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1 and info.st_size <= 512,
                "Provider credential must be a private root-owned file")
        return path.read_text(encoding="ascii").strip()
    result = run(args.binding, args.out, args.state_root, args.grant_root, args.runtime, key_loader=credential)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["verdict"] == "observations_complete" else 1)


if __name__ == "__main__":
    main()
