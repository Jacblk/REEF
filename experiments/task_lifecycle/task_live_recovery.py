"""Bind same-outer-boot supervisor recovery to the existing native Habitat runtime."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import threading
import time
from uuid import uuid4

from experiments.task_lifecycle.native_acceptance import ReadEntry
from experiments.task_lifecycle.task_cognition import PROJECTION, CognitionAdapter, CognitionBackend, draft_grant, provider_sender
from experiments.task_lifecycle.task_endpoint import IdentityMemoryAdapter, IdentityMessagingAdapter, IdentityWorker, ScopedMessageEndpoint
from experiments.task_lifecycle.task_evidence import Evidence, source_inventory
from experiments.task_lifecycle.task_live import LIMITS, BootstrapGrant, inspect_native, secure_root, sha as file_sha
from experiments.task_lifecycle.task_memory import CONTROLLER_LABELS, TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore
from experiments.task_lifecycle.task_protocol import GuestSession, guest_init
from experiments.task_lifecycle.task_recovery import RemoteBackend
from experiments.task_lifecycle.task_recovery import ConnectorService, RecoveryUnknown, Supervisor, append_json, connect, create_journal, outer_boot_matches, process_alive, process_start, require, validate_manifest, read_json, write_json, json_value
from experiments.task_lifecycle.task_workflow import canonical, digest, operation_id
from reef.capabilities import Context, Session
from experiments.task_lifecycle.rules import RulesAdapter
from experiments.task_lifecycle.wakeup import WakeupAdapter


GRANT_ROOT = Path("/var/lib/reef-task-grants")


class RecoverySender:
    """Observe a durable send boundary without replacing the bound sender."""

    def __init__(self, sender, folder, hold):
        self.sender, self.folder, self.hold = sender, Path(folder), hold

    def __call__(self, body, grant, record):
        def observed(event, values):
            record(event, values)
            if event == "send-return":
                reservation = read_json(self.folder / "reservation.json")
                self.hold("after-provider-send:cognition", operation=reservation["operation_id"], visit=1)
        return self.sender(body, grant, observed)


def read_negative_control(root):
    """Read an optional native experiment ceiling before opening transport."""
    root = Path(root).absolute()
    path = root / "negative-control.json"
    if not os.path.lexists(path):
        return None
    info = path.lstat()
    require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
            "Negative control file must be private, root-owned, and regular")
    control = read_json(path)
    manifest_bytes = (root / "run.json").read_bytes()
    manifest = json_value(manifest_bytes)
    require(type(control) is dict and set(control) == {"format", "run_id", "manifest_sha256",
                "scenario", "max_guest_starts", "authorization_ref"}
            and control["format"] == "reef-native-negative-control-v1"
            and control["run_id"] == manifest["run_id"]
            and control["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
            and control["scenario"] in ("F2U", "GUEST_MISMATCH", "REVOKED_WAIT", "REVOKED_CLAIM")
            and type(control["max_guest_starts"]) is int and control["max_guest_starts"] == 1
            and control["authorization_ref"] == "native-negative-validation-2026-11-28",
            "Negative control binding differs")
    return control


def _native_binding(manifest):
    observed = inspect_native()
    for key in ("reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256",
                "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images"):
        require(observed[key] == manifest[key], "Current native binding differs: " + key)
    require(observed["head"]["generation"] == 7
            and observed["head"]["sha256"] == manifest["rule_ref"]["head_sha256"],
            "Enrolled generation-7 head differs")
    from experiments.task_lifecycle.task_live import _runtime
    one, guard = _runtime()
    accounts = one.cycle.checked_accounts()
    require(os.path.samestat(one.B.stat(), (Path("/proc/1/root") / one.B.relative_to("/")).stat())
            and os.path.samestat(one.ENTRY.stat(), (Path("/proc/1/root") / one.ENTRY.relative_to("/")).stat()),
            "Enrolled state is an isolated copy")
    for name in manifest["source_files"]:
        path = Path("/opt/reef-recovery-" + manifest["run_id"]) / name
        info = path.lstat()
        require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and stat.S_IMODE(info.st_mode) == 0o444, "Live source is not frozen")
    return one, guard, accounts, observed


def build_manifest(run_id, task_id, bootstrap_id, provider_id):
    observed = inspect_native()
    now_ns = time.time_ns()
    now = now_ns // 10**9
    scope = run_id + ":" + observed["reef_boot"]
    grant = draft_grant(scope, task_id=task_id, fixture_sha256=digest(PROJECTION),
        source_sha256=observed["source_sha256"], rule_sha256=observed["rule_ref"]["rule_sha256"],
        projection=PROJECTION, grant_id=provider_id, not_before=now - 1,
        expires_at=now + LIMITS["wall_seconds"], retain_until=now + LIMITS["retention_seconds"], provider="OpenAI")
    grant.update(authorized=True, approval_ref="user-authorized-ssh-model-recovery-2026-11-25")
    identities = {"A": 982, "B": 981, "core": 994}
    memory_binding = {"task_id": task_id, "scope": scope, "principal": "B",
        "source_sha256": observed["source_sha256"], "fixture_sha256": digest(PROJECTION),
        "fixture": PROJECTION, "rule_ref": observed["rule_ref"],
        "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                        "operation_id": operation_id(task_id, "request")},
        "controller": {"version": 1, "operations": {"op:" + label: operation_id(task_id, label)
                                                    for label in CONTROLLER_LABELS}},
        "owner_uid": identities["B"], "owner_gid": identities["B"],
        "retention_until_ns": now_ns + LIMITS["retention_seconds"] * 10**9, "max_events": 64}
    manifest = {"format": "reef-integrated-task-run-v1", "run_id": run_id, "task_id": task_id,
        "reef_boot": observed["reef_boot"], "hostname": observed["hostname"], "bios_uuid": observed["bios_uuid"],
        "scope": scope,
        "authorization": {"authorized": True, "reference": "user-authorized-ssh-model-recovery-2026-11-25",
                          "scope": "bounded-three-visit-task"},
        "identities": observed["identities"], "source_files": observed["source_files"],
        "source_sha256": observed["source_sha256"], "entry_files": observed["entry_files"],
        "enrolled_inventory_sha256": observed["enrolled_inventory_sha256"],
        "head_file_sha256": observed["head_file_sha256"], "rule_ref": observed["rule_ref"],
        "fixture": PROJECTION, "fixture_sha256": digest(PROJECTION), "images": observed["images"],
        "bootstrap": {"grant_id": bootstrap_id, "not_before_ns": now_ns,
                      "expires_ns": now_ns + LIMITS["wall_seconds"] * 10**9,
                      "approval_ref": "user-authorized-ssh-model-recovery-2026-11-25"},
        "provider_grant": grant, "limits": dict(LIMITS), "not_before_ns": now_ns,
        "expires_ns": now_ns + LIMITS["wall_seconds"] * 10**9,
        "retain_until_ns": now_ns + LIMITS["retention_seconds"] * 10**9,
        "outer_boot_observation": {"kind": "linux-proc-boot-id", "value": observed["reef_boot"]},
        "memory_binding": memory_binding,
        "operations": {"bootstrap": bootstrap_id, **{label: operation_id(task_id, label) for label in (
            "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}},
        "stores": {"memory": "private/task.sqlite", "messaging": "messages.sqlite",
                   "wakeup": "windows/windows.sqlite", "grants": "grants",
                   "supervisor": "supervisor.sqlite", "connector": "connector.sqlite"},
        "provider_mode": "live"}
    return validate_manifest(manifest)


def provision(run_id, task_id, bootstrap_id, provider_id, run_dir, proof, runtime):
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Live recovery provision requires Linux root")
    manifest = build_manifest(run_id, task_id, bootstrap_id, provider_id)
    run_dir, proof, runtime = Path(run_dir).absolute(), Path(proof).absolute(), Path(runtime).absolute()
    require(run_dir.parent == Path("/var/lib") and proof.parent == Path("/var/lib")
            and run_dir.name == "reef-recovery-" + run_id and proof.name == "reef-recovery-proof-" + run_id
            and runtime.parent == Path("/run") and runtime.name == "reef-task-" + run_id,
            "Recovery paths are outside the scoped run")
    require(not any(os.path.lexists(path) for path in (run_dir, proof, runtime)), "Run paths must be fresh")
    require(not os.path.lexists(GRANT_ROOT / provider_id)
            and not os.path.lexists(GRANT_ROOT / ("bootstrap-" + bootstrap_id + ".json")),
            "A stable grant already has retained state")
    one, guard, accounts, observed = _native_binding(manifest)
    secure_root(GRANT_ROOT)
    run_dir.mkdir(mode=0o711)
    run_dir.chmod(0o711)
    private = run_dir / "private"
    private.mkdir(mode=0o700)
    b = accounts["B"]
    os.chown(private, b.pw_uid, b.pw_gid)
    (run_dir / "windows").mkdir(mode=0o700)
    TaskLedger.create(run_dir / manifest["stores"]["memory"], manifest["memory_binding"])
    one.windows.WindowStore.create(run_dir / "windows", run_id, manifest["reef_boot"])
    MessageStore.provision(run_dir / manifest["stores"]["messaging"], scope=manifest["scope"], task_id=task_id,
        identities={name: manifest["identities"][name]["uid"] for name in ("A", "B")},
        fixture_sha256=manifest["fixture_sha256"], source_sha256=manifest["source_sha256"],
        expires_at_ns=manifest["expires_ns"], retention_until_ns=manifest["retain_until_ns"],
        max_message_bytes=LIMITS["message_bytes"])
    CognitionBackend.provision(GRANT_ROOT, manifest["provider_grant"])
    runtime.mkdir(mode=0o711)
    runtime.chmod(0o711)
    shutil.copyfile(one.cycle.STOCK / "vmlinuz", runtime / "vmlinuz")
    image, _ = one.base.image_builder.replace_init((one.cycle.STOCK / "initramfs.cpio").read_bytes(), guest_init())
    (runtime / "normal.cpio").write_bytes(image)
    for path in (runtime / "vmlinuz", runtime / "normal.cpio"):
        path.chmod(0o444)
    write_json(run_dir / "run.json", manifest)
    create_journal(run_dir, manifest)
    write_json(run_dir / "authority.json", {"format": "reef-supervisor-authority-v1", "run_id": run_id,
        "manifest_sha256": hashlib.sha256((run_dir / "run.json").read_bytes()).hexdigest(),
        "authorized": True, "revoked": []})
    write_json(run_dir / "connector-auth.json", {"format": "reef-supervisor-connector-auth-v1",
        "run_id": run_id, "key": secrets.token_hex(32)})
    evidence = Evidence(proof)
    evidence.copy(run_dir / "run.json", "approved-binding.json")
    evidence.freeze(manifest["source_files"])
    evidence.write("admission.json", observed)
    return manifest


class LiveConnectorService(ConnectorService):
    def __init__(self, root):
        self.negative_control = read_negative_control(root)
        super().__init__(root)
        self.one, self.guard, self.accounts, self.observed = _native_binding(self.manifest)
        self.grant_root = secure_root(GRANT_ROOT)
        self.runtime = Path("/run/reef-task-" + self.manifest["run_id"])
        require(self.runtime.is_dir() and self.runtime.parent == Path("/run"), "Original runtime is unavailable")
        self.habitat = self.guard.guarded_habitat(self.one.cycle.Habitat, self.one.cycle.properties)
        self.windows = self.one.windows.WindowStore(self.root / "windows", self.manifest["run_id"],
                                                    self.manifest["reef_boot"])
        self.execution = {}
        self.watch = self.one.base.HabitatWatch(self.accounts["B"].pw_uid, self.execution)
        self.watch.__enter__()
        self.observation_closed = False
        self.original_handles = {}

    def _dispatch(self, method, params):
        if method == "execution-report-contained":
            require(params == {}, "Execution observation takes no parameters")
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                guests = database.execute("SELECT visit,state FROM guests ORDER BY visit").fetchall()
            require(guests and any(row["state"] != "released" for row in guests),
                    "Contained observation requires unresolved guest evidence")
            require({row["visit"] for row in guests} == set(self.original_handles),
                    "Original guest control handles are incomplete")
            observations = []
            for row in guests:
                original = self.original_handles[row["visit"]]
                require(type(original["pid"]) is int and original["pid"] > 0
                        and original["process_start"] is not None, "Original guest process identity is incomplete")
                require(process_start(original["pid"]) is None
                        and (not sys.platform.startswith("linux") or not (Path("/proc") / str(original["pid"])).exists()),
                        "Original guest process is still present")
                observations.append({**original, "process_absent": True})
            if not self.observation_closed:
                self.watch.__exit__(None, None, None)
                require(self.execution.get("verdict") == "pass", "Native execution observation is incomplete")
                observed_ns = time.time_ns()
                self.execution.update(connector_pid=os.getpid(), connector_process_start=process_start(os.getpid()),
                    closed_ns=observed_ns, containment={"reason": "negative-control-containment",
                                                       "guests": observations, "observed_ns": observed_ns})
                self.observation_closed = True
                self._event("execution-containment-observation-closed", self.execution["containment"])
            require(self.execution.get("containment", {}).get("guests") == observations,
                    "Closed containment observation differs")
            return json_value(canonical(self.execution))
        if method != "execution-report":
            return super()._dispatch(method, params)
        require(params == {}, "Execution observation takes no parameters")
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            unresolved = database.execute("SELECT COUNT(*) FROM guests WHERE state!='released'").fetchone()[0]
        require(unresolved == 0, "Guest execution is not fully released")
        if not self.observation_closed:
            self.watch.__exit__(None, None, None)
            require(self.execution.get("verdict") == "pass", "Native execution observation is incomplete")
            self.execution.update(connector_pid=os.getpid(), connector_process_start=process_start(os.getpid()),
                                  closed_ns=time.time_ns())
            self.observation_closed = True
            self._event("execution-observation-closed", {"verdict": self.execution["verdict"]})
        return json_value(canonical(self.execution))

    def _start(self, params):
        require(set(params) == {"visit", "launch_operation", "guest_boot", "unit", "invocation"},
                "Invalid launch request")
        visit = params["visit"]
        original = self._guest(visit)
        if original is not None:
            require(original["launch_operation"] == params["launch_operation"]
                    and original["unit"] == params["unit"], "Original launch identity conflicts")
            return self._status(visit)
        if self.negative_control is not None:
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                existing = database.execute("SELECT COUNT(*) FROM guests").fetchone()[0]
            if visit != 1 or existing:
                self._event("negative-launch-refused", {"request": params, "existing_guests": existing,
                                                        "max_guest_starts": 1})
                raise RecoveryUnknown("Negative control permits only one original guest start")
        require(not self.observation_closed, "Native execution observation is already closed")
        require(1 <= visit <= 3 and source_inventory() == self.manifest["source_files"],
                "Visit or controller source changed")
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("INSERT INTO guests(visit,launch_operation,guest_boot,unit,invocation,state,started_ns) "
                             "VALUES(?,?,?,?,?,'starting',?)", (visit, params["launch_operation"],
                             params["guest_boot"], params["unit"], params["invocation"], time.time_ns()))
        self._event("launch-accepted", params)
        folder = Path("/var/lib/reef-recovery-proof-" + self.manifest["run_id"]) / ("boot-" + str(visit))
        folder.mkdir(mode=0o700)
        guest = self.habitat(self.manifest["run_id"], visit, self.runtime, self.runtime / "vmlinuz",
            self.runtime / "normal.cpio", self.accounts, folder, self.watch, self.one.base.Events(folder))
        guest.unit = params["unit"]
        try:
            if visit == 1:
                grant = BootstrapGrant(self.grant_root, self.manifest, guest)
            else:
                claim = self.windows.lookup(params["launch_operation"])
                require(claim is not None and claim["state"] == "claimed", "Original claim is unavailable")
                grant = self.one.Due(self.windows, claim, guest, folder, visit)
            guest.start(grant, visit)
            self.original_handles[visit] = {"visit": visit, "pid": guest.pid,
                "process_start": process_start(guest.pid), "guest_boot": guest.boot,
                "unit": guest.unit, "invocation": guest.unit_id}
            guest.log("recovery_qmp_identity", unit=guest.unit,
                      query_uuid=guest.query("query-uuid"), query_name=guest.query("query-name"),
                      query_status=guest.query("query-status"), query_kvm=guest.query("query-kvm"),
                      query_block=guest.query("query-block"))
            self.shells[visit] = guest
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                database.execute("UPDATE guests SET guest_boot=?,invocation=?,pid=?,process_start=?,state='running' WHERE visit=?",
                                 (guest.boot, guest.unit_id, guest.pid, process_start(guest.pid), visit))
            self._event("guest-started", {"visit": visit, "guest_boot": guest.boot,
                "pid": guest.pid, "process_start": process_start(guest.pid), "invocation": guest.unit_id})
            remote = RemoteBackend(self, visit, guest.boot)
            proxy = GuestSession(guest, remote, lambda row: self._trace(visit, guest.boot, row))
            thread = threading.Thread(target=self._run_controller, args=(visit, proxy), daemon=True)
            self.guest_threads[visit] = thread
            thread.start()
            return self._status(visit)
        except Exception:
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                database.execute("UPDATE guests SET guest_boot=?,invocation=?,pid=?,process_start=?,state='unknown' WHERE visit=?",
                    (getattr(guest, "boot", None) or params["guest_boot"],
                     getattr(guest, "unit_id", None) or params["invocation"],
                     getattr(guest, "pid", None), process_start(getattr(guest, "pid", None)), visit))
            self._event("guest-start-unresolved", {"visit": visit, "guest_boot": getattr(guest, "boot", None)})
            raise

    def _release(self, params):
        visit, guest_boot = params["visit"], params["guest_boot"]
        row = self._guest(visit)
        require(row is not None and row["guest_boot"] == guest_boot, "Guest release identity differs")
        if row["state"] == "released":
            return self._status(visit)
        require(row["state"] == "outcome" and process_alive(row["pid"], row["process_start"]),
                "Guest execution or release is unresolved")
        guest = self.shells[visit]
        try:
            guest.release()
            management = self.one.management_read(self.accounts["core"], guest.unit)
            self._event("guest-release-management", {"visit": visit, "management": management})
            props = management["properties"]
            require(props["Result"] == "success" and props["SubState"] == "exited" and props["MainPID"] == "0"
                    and props["ExecMainStatus"] == "0" and props["InvocationID"] == guest.unit_id,
                    "Normal worker release was not established")
        finally:
            guest.close()
        self.one.idle.h32.require_absent(guest.unit)
        final = self.one.management_read(self.accounts["core"], guest.unit)
        self._event("guest-release-final", {"visit": visit, "management": final})
        require(final["properties"]["LoadState"] == "not-found" and not final["cgroup_present"],
                "Final Core query did not establish scoped unit cleanup")
        release = {"normal": True, "returncode": 0, "process_absent": not process_alive(row["pid"], row["process_start"]),
                   "guest_boot": guest.boot, "unit": guest.unit, "invocation": guest.unit_id,
                   "finished_ns": time.time_ns(), "management": final["properties"]}
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("UPDATE guests SET state='released',release=?,finished_ns=? WHERE visit=?",
                             (canonical(release).decode(), release["finished_ns"], visit))
        self._event("guest-released", release)
        self.watch.checkpoint("after integrated recovery visit " + str(visit))
        return self._status(visit)


class LiveSupervisor(Supervisor):
    def __init__(self, root, hold=None, credential_file=None):
        super().__init__(root, hold)
        self.one, self.guard, self.accounts, self.observed = _native_binding(self.manifest)
        self.credential_file = credential_file
        self.grant_root = secure_root(GRANT_ROOT)
        self.workers = {name: IdentityWorker(self.accounts[name].pw_uid, self.accounts[name].pw_gid,
            record=lambda row, role=name: append_json(Path("/var/lib/reef-recovery-proof-" + self.manifest["run_id"]) / "workers.jsonl",
                                                      {**row, "role": role})) for name in ("A", "B", "core")}
        self.entry = ReadEntry(type("Recorder", (), {"record": lambda _recorder, kind, value: append_json(
            Path("/var/lib/reef-recovery-proof-" + self.manifest["run_id"]) / "entry-workers.jsonl",
            {"kind": kind, **value})})(), self.one.ENTRY / "persistent_store.py",
            self.accounts["B"].pw_uid, self.accounts["B"].pw_gid)
        grant = self.manifest["provider_grant"]
        def key_loader():
            require(self.credential_file is not None, "A private provider credential binding is required")
            path = Path(self.credential_file).absolute()
            info = path.lstat()
            require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                    and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1 and info.st_size <= 512,
                    "Provider credential must be a private root-owned file")
            return path.read_text(encoding="ascii").strip()
        grant_folder = self.grant_root / grant["grant_id"]
        self.provider = CognitionBackend(grant_folder,
            sender=RecoverySender(provider_sender(grant, key_loader), grant_folder, self._hold),
            authorize=self._provider_authority)
        self.a_context = Context("A", self.manifest["scope"], str(uuid4()))
        contexts = {"A": self.a_context, "B": Context("B", self.manifest["scope"], str(uuid4()))}
        self.endpoint = ScopedMessageEndpoint(Path("/run/reef-task-" + self.manifest["run_id"]) / "messages.sock",
            MessageStore(self._store("messaging"), self.manifest["scope"]), contexts,
            authorize=self._message_authority, record=lambda row: append_json(
                Path("/var/lib/reef-recovery-proof-" + self.manifest["run_id"]) / "message-transport.jsonl", row),
            recover_stale=True)
        self.endpoint.__enter__()

    def close(self, reason="stopped"):
        if hasattr(self, "endpoint"):
            self.endpoint.__exit__()
        super().close(reason)

    def _message_authority(self, principal, action, arguments, operation=None):
        context = self.endpoint.contexts[principal]
        return self._authorize(context, "messaging", action, arguments, operation)

    def _provider_submissions(self):
        return int((self.grant_root / self.manifest["provider_grant"]["grant_id"] / "send-enter.json").exists())

    def _provider_authority(self, context, grant, phase):
        current = self._authority(source=True) and grant["grant_id"] not in self.revoked
        if phase == "send":
            visit = next((row["visit"] for row in self._visit_rows() if row["guest_boot"] == context.guest_boot), None)
            if visit is not None:
                self._check_visit_deadline(visit)
            current = current and self.one.check_entry() == self.manifest["entry_files"]
            current = current and file_sha(self.one.B / "head.json") == self.manifest["head_file_sha256"]
        return current

    def _session(self, principal, guest_boot):
        self._authority()
        context = Context(principal, self.manifest["scope"], guest_boot)
        self.endpoint.bind_context(context)
        adapters = [IdentityMessagingAdapter(context, self.workers[principal], self.endpoint.path)]
        if principal == "B":
            adapters = [IdentityMemoryAdapter(context, self.workers["B"], self._store("memory"),
                                              self.manifest["memory_binding"]),
                        RulesAdapter(context, self.entry), CognitionAdapter(context, self.provider),
                        *adapters, WakeupAdapter(context, self._windows())]
        return Session(context, adapters, authorize=self._authorize)

    def _start_visit(self, row):
        self._authority(source=True)
        require(not self.revoked, "Current launch authority is unavailable")
        launch = {key: row[key] for key in ("visit", "launch_operation", "guest_boot", "unit", "invocation")}
        status = self.client.start(launch)
        launch["guest_boot"], launch["invocation"] = status["guest_boot"], status["invocation"]
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("UPDATE visits SET guest_boot=?,invocation=?,state='active' WHERE visit=?",
                             (launch["guest_boot"], launch["invocation"], row["visit"]))
        self._check_guest(status, launch, allow_outcome=True)
        self._event("guest-adopted", status, visit=row["visit"], operation=row["launch_operation"])

    def _verify_stopped(self):
        super()._verify_stopped()
        started = time.time_ns()
        time.sleep(LIMITS["quiet_seconds"])
        append_json(Path("/var/lib/reef-recovery-proof-" + self.manifest["run_id"]) / "quiet-observation.json",
                    {"started_ns": started, "finished_ns": time.time_ns(), "seconds": LIMITS["quiet_seconds"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("provision",))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--bootstrap-id", required=True)
    parser.add_argument("--provider-id", required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--proof", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    result = provision(args.run_id, args.task_id, args.bootstrap_id, args.provider_id,
                       args.run_dir, args.proof, args.runtime)
    print(json.dumps({"verdict": "provisioned", "run_id": result["run_id"], "task_id": result["task_id"]}, sort_keys=True))


if __name__ == "__main__":
    main()
