"""Run an explicitly authorized revision visit sequence on enrolled B.

This Linux runner never deploys code, restores state, enables a rule, publishes a
contact, submits an invitation, or starts an Inbox. Those prerequisites must
already be bound. Only the sealed authorized binding can admit live execution.
"""

import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from uuid import UUID


HERE = Path(__file__).resolve().parent
SOURCE_ROOT = HERE.parents[2]
FORMAT = "reef-private-rule-run-v1"
INPUTS = {"consider_revision", "candidate_available", "request_followup"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_inputs(inputs):
    require(isinstance(inputs, dict) and set(inputs) == INPUTS
            and all(type(value) is bool for value in inputs.values()), "Unbound decision inputs")


def coordinate(adapter, inputs):
    """Admit A before B, and C only through B's recorded optional opportunity."""
    validate_inputs(inputs)
    first = adapter.visit(1, "admission")
    require(first["outcome"] == "admitted" and first["followup_operation"] is None,
            "Admission did not finish read-only")
    adapter.after_admission()
    decision = adapter.visit(2, "decision", inputs)
    require(decision["outcome"] in ("kept", "postponed", "revised"), "Unknown decision outcome")
    operation = decision["followup_operation"]
    require(bool(operation) == inputs["request_followup"], "Unbound or fabricated follow-up")
    result = dict(decision, starts=2, return_visit="not_exercised")
    if operation:
        require(re.fullmatch(r"[0-9a-f]{32}", operation), "Invalid follow-up operation")
        claim = adapter.claim(operation)
        returned = adapter.visit(3, "return", claim=claim)
        require(returned["outcome"] == "returned" and returned["followup_operation"] is None,
                "Return did not finish read-only")
        adapter.complete(claim)
        result.update(starts=3, return_visit="returned", reevaluation=returned["reevaluation"])
    adapter.verify_followup(operation)
    return result


def validate_binding(binding):
    fields = {"format", "authorization", "run", "reef_boot", "hostname", "guest_bios_uuid",
              "head_sha256", "head_file_sha256", "decision_inputs", "maximum_starts",
              "operator_grants", "source_files", "entry_files", "images", "inbox_binding_sha256",
              "terms_sha256"}
    require(isinstance(binding, dict) and set(binding) == fields and binding["format"] == FORMAT,
            "Unexpected revision authorization binding")
    authorization = binding["authorization"]
    require(isinstance(authorization, dict) and set(authorization) == {"decision", "scope", "reference"}
            and authorization["decision"] == "authorized"
            and authorization["scope"] == "enrolled-private-rule-revision"
            and isinstance(authorization["reference"], str) and 0 < len(authorization["reference"]) <= 256,
            "Explicit live authorization is absent")
    require(re.fullmatch(r"[0-9a-f]{32}", binding["run"]) and binding["hostname"] == "reef-core-01"
            and type(binding["maximum_starts"]) is int and binding["maximum_starts"] == 3,
            "Unbound host, run or start limit")
    for key in ("reef_boot", "guest_bios_uuid"):
        require(str(UUID(binding[key])) == binding[key], "Noncanonical identity binding")
    for key in ("head_sha256", "head_file_sha256", "inbox_binding_sha256", "terms_sha256"):
        require(re.fullmatch(r"[0-9a-f]{64}", binding[key]), "Invalid digest binding: " + key)
    validate_inputs(binding["decision_inputs"])
    require(isinstance(binding["operator_grants"], list) and len(binding["operator_grants"]) == 2,
            "Exactly two operator opportunities are required")
    identifiers = set()
    for number, row in enumerate(binding["operator_grants"], 1):
        require(isinstance(row, dict) and set(row) == {"id", "ordinal", "not_before_monotonic_ns",
                "expires_monotonic_ns"} and type(row["ordinal"]) is int and row["ordinal"] == number
                and re.fullmatch(r"[0-9a-f]{32}", row["id"]) and row["id"] not in identifiers
                and type(row["not_before_monotonic_ns"]) is int
                and type(row["expires_monotonic_ns"]) is int
                and 0 < row["not_before_monotonic_ns"] < row["expires_monotonic_ns"]
                <= row["not_before_monotonic_ns"] + 600_000_000_000,
                "Invalid, duplicate or excessive operator opportunity")
        identifiers.add(row["id"])
    require(set(binding["images"]) == {"kernel_sha256", "stock_initramfs_sha256", "qemu_sha256",
            "image_sha256"} and all(re.fullmatch(r"[0-9a-f]{64}", value)
            for value in binding["images"].values()), "Invalid image bindings")
    require(isinstance(binding["source_files"], dict) and binding["source_files"]
            and isinstance(binding["entry_files"], dict) and binding["entry_files"], "Missing frozen sources")
    for name, record in binding["source_files"].items():
        path = Path(name)
        require(not path.is_absolute() and ".." not in path.parts and "\\" not in name
                and set(record) == {"bytes", "sha256"} and type(record["bytes"]) is int
                and 0 <= record["bytes"] <= 32 << 20
                and re.fullmatch(r"[0-9a-f]{64}", record["sha256"]), "Invalid frozen source record")
    require(all(Path(name).name == name and name.endswith(".py") and re.fullmatch(r"[0-9a-f]{64}", value)
                for name, value in binding["entry_files"].items()), "Invalid installed entry inventory")
    return binding


def load_runtime():
    """Load established Linux primitives only; no imported runner is invoked."""
    def load(name, filename):
        spec = importlib.util.spec_from_file_location(name, HERE / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    one = load("enrolled_revision_return", "return_stage.py")
    guard = load("enrolled_revision_guard", "return_live_stage.py")
    wire = load("enrolled_revision_protocol", "revision_protocol.py")
    return one, guard, wire


class OperatorGrant:
    """Consume one externally approved opportunity, bound to its actual guest."""
    def __init__(self, binding, number, guest, folder, runtime):
        require(number in (1, 2), "Only A and B have operator opportunities")
        self.binding, self.number, self.guest, self.folder, self.runtime = binding, number, guest, folder, runtime
        grant = binding["operator_grants"][number - 1]
        self.record = {**grant, "run": binding["run"], "reef_boot": binding["reef_boot"],
                       "unit": guest.unit, "instance": guest.instance, "uid": guest.b.pw_uid,
                       "maximum_starts": 1, "issuer": "explicit operator authorization",
                       **runtime.stamp()}
        runtime.write(folder / "opportunity.json", self.record)

    def consume(self, number):
        current = json.loads((self.folder / "opportunity.json").read_bytes())
        require(current == self.record and type(number) is int and number == self.number
                and current["unit"] == self.guest.unit and current["instance"] == self.guest.instance
                and current["uid"] == self.guest.b.pw_uid
                and current["reef_boot"] == self.runtime.base.BOOT.read_text().strip()
                and current["not_before_monotonic_ns"] <= time.monotonic_ns() < current["expires_monotonic_ns"],
                "Operator opportunity expired or its identity changed")
        self.runtime.write(self.folder / "bootstrap.json", {"record": current, "unit": self.guest.unit,
                                                            **self.runtime.stamp()})
        self.runtime.store.sync(self.folder)


class ScopedAPI:
    """Restrict reused entry and ledger primitives to this visit's allowed calls."""
    def __init__(self, one, out, accounts, ledger):
        self.one, self.raw, self.ledger = one, one.API(out, accounts, ledger, None), ledger
        self.purpose = None
        self.inputs = None

    def enter(self, number, purpose, boot, inputs):
        require((number, purpose) in ((1, "admission"), (2, "decision"), (3, "return")), "Unbound visit")
        self.purpose, self.inputs = purpose, inputs
        self.raw.scope, self.raw.guest_boot = "boot-" + str(number), boot

    def open(self):
        return self.raw.open()

    def lookup(self, operation):
        return self.raw.lookup(operation)

    def authorize(self, request):
        require(self.purpose == "decision" and self.inputs["consider_revision"]
                and self.inputs["candidate_available"] and request.get("op") == "submit-revision",
                "Private writes are outside this visit's scope")
        return self.raw.authorize(request)

    def publish(self, request):
        require(self.purpose == "decision" and self.inputs["consider_revision"]
                and self.inputs["candidate_available"] and request.get("op") == "submit-revision",
                "Private publication is outside this visit's scope")
        result = self.raw.publish(request)
        return {key: result[key] for key in ("receipt", "head")}

    def register(self, operation, delay, width, purpose):
        require(self.purpose == "decision" and self.inputs["request_followup"]
                and (delay, width, purpose) == (90, 45, "visit-3") and not self.ledger.snapshot(),
                "Only one B-requested follow-up opportunity is authorized")
        return self.raw.register(operation, delay, width, purpose)

    def opportunity(self, operation):
        return self.raw.opportunity(operation)

    def inbox(self):
        require(self.purpose == "return", "Invitation reevaluation is separate from revision")
        return self.raw.inbox()


def revision_habitat(guarded_parent):
    """Carry bounded full receipts while retaining the original cleanup guard."""
    class RevisionHabitat(guarded_parent):
        def send(self, line):
            require(isinstance(line, str) and len(line) <= 4096 and "\n" not in line and "\r" not in line,
                    "Invalid bounded revision response")
            raw = line.encode("ascii") + b"\n"
            self.log("to_guest", unit=self.unit, line=line)
            self.serial.sendall(raw)
    return RevisionHabitat


class LiveAdapter:
    def __init__(self, one, guard, wire, approved, binding, out, runtime, accounts, api, ledger, watch):
        self.one, self.wire, self.approved, self.binding = one, wire, approved, binding
        self.out, self.runtime, self.accounts, self.api, self.ledger, self.watch = out, runtime, accounts, api, ledger, watch
        self.habitat = revision_habitat(guard.guarded_habitat(one.cycle.Habitat, one.cycle.properties))
        self.posts, self.boots = [], set()
        self.attempts = 0

    def visit(self, number, purpose, inputs=None, claim=None):
        require(number == self.attempts + 1 and 1 <= number <= 3
                and (number, purpose) in ((1, "admission"), (2, "decision"), (3, "return")),
                "The maximum start count or visit order would be exceeded")
        self.attempts += 1
        one = self.one
        folder = self.out / ("boot-" + str(number))
        folder.mkdir(mode=0o700)
        guest = self.habitat(self.approved["run"], number, self.runtime, self.runtime / "vmlinuz",
                             self.runtime / "normal.cpio", self.accounts, folder, self.watch, one.base.Events(folder))
        guest.unit = ("reef-g4revision-" + self.approved["run"] + "-" + purpose + "-b.service"
                      if number < 3 else claim["unit"])
        grant = (OperatorGrant(self.approved, number, guest, folder, one) if number < 3
                 else one.Due(self.ledger, claim, guest, folder, number))
        outcome, authenticated, normal = None, None, False
        try:
            guest.start(grant, number)
            require(guest.boot not in self.boots and guest.boot != self.approved["reef_boot"], "Reused guest identity")
            self.boots.add(guest.boot)
            self.api.enter(number, purpose, guest.boot, inputs)
            authenticated = one.stamp()
            one.write(folder / "network-scope.json", one.base.network_scope(guest))
            outcome = self.wire.exchange(guest, self.api, lambda row: one.h36.append(
                folder / "exchange.jsonl", {"recorded": one.stamp(), **row}), purpose, inputs)
            guest.release()
            normal = True
            management = one.management_read(self.accounts["core"], guest.unit)
            one.write(self.out / ("management-release-" + str(number) + ".json"),
                      {"unit": guest.unit, **management, **one.stamp()})
            props = management["properties"]
            require(props["Result"] == "success" and props["SubState"] == "exited" and props["MainPID"] == "0"
                    and props["ExecMainStatus"] == "0" and props["InvocationID"] == guest.unit_id,
                    "Normal release was not independently observed")
        finally:
            try:
                guest.close()
            finally:
                one.write(folder / "release-status.json", {"normal_release": normal,
                          "unit": guest.unit, "invocation": guest.unit_id, **one.stamp()})
        one.idle.h32.require_absent(guest.unit)
        post = {"index": number, "unit": guest.unit, "boot": guest.boot, "instance": guest.instance,
                "invocation": guest.unit_id, "qemu_pid": guest.pid, "outcome": outcome["outcome"],
                "opportunity": grant.record["id"] if number < 3 else claim["operation"],
                "authenticated": authenticated, "released": one.stamp()}
        one.write(folder / "post-release.json", post)
        self.posts.append(post)
        self.watch.checkpoint("after verified revision visit " + str(number))
        return outcome

    def after_admission(self):
        one = self.one
        one.capture(self.out / "after-admission", self.accounts["B"])
        before = {p.name: p.read_bytes() for p in (self.out / "before").iterdir() if p.name != "storage.json"}
        after = {p.name: p.read_bytes() for p in (self.out / "after-admission").iterdir() if p.name != "storage.json"}
        require(before == after and not self.ledger.snapshot(), "Admission changed private state or registered a window")

    def claim(self, operation):
        rows = self.ledger.snapshot()
        require(len(rows) == 1 and rows[0]["operation"] == operation and rows[0]["purpose"] == "visit-3"
                and rows[0]["state"] == "pending", "B's follow-up record is absent or ambiguous")
        row = rows[0]
        while time.monotonic_ns() < row["due_ns"]:
            time.sleep(min(.25, max(0, (row["due_ns"] - time.monotonic_ns()) / 1e9)))
        claim = self.ledger.claim(operation)
        require(claim is not None and self.ledger.claim(operation) is None, "Follow-up claim is unavailable or duplicated")
        self.one.write(self.out / "due-claim-3.json", {"original": row, "claim": claim, "duplicate": None,
                                                      **self.one.stamp()})
        return claim

    def complete(self, claim):
        post = self.posts[-1]
        result = self.ledger.finish(claim["operation"], post["unit"], post["invocation"], post["boot"])
        require(result["state"] == "completed", "Follow-up was not completed")

    def verify_followup(self, operation):
        rows = self.ledger.snapshot()
        require(len(rows) == (1 if operation else 0), "Unrequested follow-up opportunity")
        claims = {"visit-3": self.ledger.replay(operation)} if operation else {}
        require(not any(claims.values()), "Consumed follow-up became claimable")
        self.one.write(self.out / "opportunity-replay.json", {"claims": claims, **self.one.stamp()})


def freeze(one, wire, runtime, approved):
    shutil.copyfile(one.cycle.STOCK / "vmlinuz", runtime / "vmlinuz")
    (runtime / "vmlinuz").chmod(0o444)
    image, record = one.base.image_builder.replace_init(
        (one.cycle.STOCK / "initramfs.cpio").read_bytes(), wire.guest_init())
    (runtime / "normal.cpio").write_bytes(image)
    (runtime / "normal.cpio").chmod(0o444)
    runtime.chmod(0o711)
    actual = {"kernel_sha256": sha(runtime / "vmlinuz"), "stock_initramfs_sha256": record["base_sha256"],
              "qemu_sha256": sha(one.base.QEMU), "image_sha256": sha(runtime / "normal.cpio")}
    require(actual == approved["images"] == {**actual, "image_sha256": record["image_sha256"]},
            "The revision image differs from its authorized digest")
    return {"files": {"vmlinuz": actual["kernel_sha256"]}, "image": record,
            "guest_sources": {name: sha(HERE / name) for name in
                              ("rule_revision_guest.sh", "return_guest.sh", "followup_guest.sh")},
            "protocol_sha256": sha(HERE / "revision_protocol.py"), **one.stamp()}


def guest_controls(one, b):
    stock = one.base.load("revision_stock_image", one.base.image_builder.HELPERS / "cpu_guest_image.py")
    raw = (one.cycle.STOCK / "initramfs.cpio").read_bytes()
    require(stock.sha(raw) == one.base.image_builder.STOCK_SHA256, "Unbound stock image")
    binary = stock.members(raw)["bin/busybox"][1]
    require(stock.sha(binary) == stock.BUSYBOX_SHA256, "Unbound stock BusyBox")
    with tempfile.TemporaryDirectory(prefix="reef-revision-controls-", dir="/var/tmp") as temporary:
        folder = Path(temporary)
        for path in HERE.iterdir():
            if path.suffix in (".py", ".sh", ".txt") and path.is_file():
                shutil.copyfile(path, folder / path.name)
                (folder / path.name).chmod(0o444)
        bb = folder / "busybox"
        bb.write_bytes(binary)
        bb.chmod(0o555)
        os.chown(folder, 0, b.pw_gid)
        folder.chmod(0o750)
        probe = ("import json,os,runpy,sys\n"
                 "print('REEF_ACTUAL_ROLE '+json.dumps({'uid':os.geteuid(),'gid':os.getegid(),"
                 "'groups':os.getgroups()}),flush=True)\n"
                 "script=sys.argv[1];sys.argv=[script,'-v'];runpy.run_path(script,run_name='__main__')\n")
        done = subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", probe,
                               str(folder / "test_rule_revision_guest.py")],
                              user=b.pw_uid, group=b.pw_gid, extra_groups=[], cwd=folder,
                              env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "REEF_INDEX_BUSYBOX": str(bb)},
                              capture_output=True, timeout=120)
    record = {"uid": b.pw_uid, "groups": [], "busybox_sha256": stock.sha(binary),
              "returncode": done.returncode, "stdout": done.stdout.decode(errors="replace"),
              "stderr": done.stderr.decode(errors="replace"), **one.stamp()}
    role_lines = [line.removeprefix("REEF_ACTUAL_ROLE ") for line in record["stdout"].splitlines()
                  if line.startswith("REEF_ACTUAL_ROLE ")]
    record["observed_role"] = json.loads(role_lines[0]) if len(role_lines) == 1 else None
    return record


def finalize(out, result):
    """Seal only this attempt's evidence using the existing live 20-MiB budget."""
    (out / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="ascii")
    records = {}
    for path in sorted(out.rglob("*")):
        info = path.lstat()
        if path == out / "evidence-manifest.json" or stat.S_ISDIR(info.st_mode):
            continue
        require(stat.S_ISREG(info.st_mode), "Unexpected evidence object")
        records[path.relative_to(out).as_posix()] = {"bytes": info.st_size, "sha256": sha(path)}
    require(len(records) <= 128 and sum(row["bytes"] for row in records.values()) <= 20 << 20,
            "Live evidence budget exceeded")
    manifest = {"format": "reef-private-rule-revision-evidence-v1", "files": records}
    (out / "evidence-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="ascii")
    require(all((out / name).stat().st_size == row["bytes"] and sha(out / name) == row["sha256"]
                for name, row in records.items()), "Evidence readback differs")


def capture_failure(one, out, b):
    try:
        one.capture(out / "failure-after", b)
        return
    except Exception:
        one.write(out / "failure-capture-error.json", {"error": traceback.format_exc(), **one.stamp()})
    # Preserve original bytes when chain validation prevents logical capture.
    # Errors remain observations; they must not prevent scoped cleanup.
    folder = out / "failure-after-raw"
    folder.mkdir(mode=0o700)
    records = {}
    paths = [one.B / "head.json", *sorted((one.B / "return" / "editions").glob("*.json"))]
    require(len(paths) <= 16, "Failure capture exceeds the bounded edition count")
    for path in paths:
        name = "head.json" if path.name == "head.json" else "return-" + path.name
        try:
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_size <= 1 << 20,
                    "Failure capture is not a bounded regular object")
            data = path.read_bytes()
            (folder / name).write_bytes(data)
            records[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        except Exception:
            records[name] = {"error": traceback.format_exc()}
    one.write(folder / "capture.json", {"status": "unknown", "files": records, **one.stamp()})


def _run(approved, approved_raw, out):
    validate_binding(approved)
    require(sys.platform.startswith("linux") and os.getresuid() == (0, 0, 0), "Use the authorized root runner on Reef")
    one, guard, wire = load_runtime()
    run_id = approved["run"]
    runtime = Path("/run") / ("reef-g4-revision-" + run_id)
    retained = Path("/var/lib") / ("reef-g4-revision-" + run_id)
    binding = one.base.preflight(out, runtime, retained, run_id)
    require(not out.is_relative_to(SOURCE_ROOT) and not SOURCE_ROOT.is_relative_to(out),
            "Evidence and frozen source must be separate")
    bios = Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()
    one.write(out / "preflight-observation.json", {**binding, "guest_bios_uuid": bios})
    require(binding["reef_boot"] == approved["reef_boot"] and socket.gethostname() == approved["hostname"]
            and bios == approved["guest_bios_uuid"],
            "Current Reef identity differs from authorization")
    require(os.path.samestat(one.B.stat(), (Path("/proc/1/root") / one.B.relative_to("/")).stat())
            and os.path.samestat(one.ENTRY.stat(), (Path("/proc/1/root") / one.ENTRY.relative_to("/")).stat()),
            "The entry or B is an isolated copy")
    source_before = guard.source_files(SOURCE_ROOT)
    one.write(out / "source-before.json", source_before)
    require(all(stat.S_IMODE(path.lstat().st_mode) == (0o755 if path.is_dir() else 0o444)
                for path in (SOURCE_ROOT, *SOURCE_ROOT.rglob("*"))),
            "Public source requires 0755 directories and 0444 files")
    require(source_before == approved["source_files"]
            and sha(HERE / "accepted-design.md") == approved["terms_sha256"], "Frozen source or terms differ")
    entry_before = one.check_entry()
    one.write(out / "entry-before.json", entry_before)
    require(set(approved["entry_files"]) == set(one.ENTRY_MODULES)
            and entry_before == approved["entry_files"]
            == {name: sha(HERE / name) for name in one.ENTRY_MODULES}, "Installed entry differs; deployment is not performed here")
    accounts = one.cycle.checked_accounts()
    b = accounts["B"]
    require((b.pw_uid, b.pw_gid) == (981, 981), "Unbound B account")
    import grp
    binding["kvm_gid"] = grp.getgrnam("kvm").gr_gid
    require(binding["kvm_gid"] == 992 == Path("/dev/kvm").stat().st_gid, "KVM group binding differs")
    watcher = sys.modules["g4_watch"]
    stopped = watcher.stopped_processes(b.pw_uid, watcher.inode(one.base.QEMU.stat()))
    one.write(out / "execution-before.json", stopped)
    require(not stopped["qemu_matches"] and not stopped["b_processes"] and not stopped["b_kvm_descriptors"],
            "A Habitat or B executor is already present")
    units = one.cycle.invoke(["systemctl", "list-units", "--all", "--plain", "--no-legend",
                             "reef-g4revision-" + run_id + "-*", "reef-g4r-" + run_id + "-*"]).decode()
    one.write(out / "units-before.json", {"stdout": units, **one.stamp()})
    require(not units.strip(), "The fresh run already has scoped units")
    head = one.current_head(b)
    one.write(out / "enrolled-head-before.json", {"record": head, "file_sha256": sha(one.B / "head.json")})
    require(head["generation"] == 6 and head["sha256"] == approved["head_sha256"]
            and sha(one.B / "head.json") == approved["head_file_sha256"]
            and sha(one.B / "return" / "inbox.json") == approved["inbox_binding_sha256"],
            "Enrolled head or original Inbox binding differs")
    (out / "approved-binding.json").write_bytes(approved_raw)
    (out / "accepted-design.md").write_bytes((HERE / "accepted-design.md").read_bytes())
    result = {"format": "reef-private-rule-stage-v1", "run": run_id, "verdict": "incomplete", "started": one.stamp()}
    execution, ledger, adapter, outlet, runtime_created = {}, None, None, None, False
    try:
        privacy_before = one.private_access(accounts, sorted((one.B / "return" / "editions").iterdir()), defer_failure=True)
        one.write(out / "privacy-before.json", privacy_before)
        require(privacy_before["verdict"] == "pass", "Private access admission failed")
        controls = guest_controls(one, b)
        one.write(out / "guest-controls.json", controls)
        require(controls["returncode"] == 0 and re.search(r"^OK\s*$", controls["stderr"], re.M)
                and "skipped" not in controls["stderr"].lower()
                and controls["observed_role"] == {"uid": b.pw_uid, "gid": b.pw_gid, "groups": []},
                "Actual-B stock-shell controls failed")
        runtime.mkdir(mode=0o700)
        runtime_created = True
        retained.mkdir(mode=0o700)
        ledger_dir = retained / "ledger"
        ledger_dir.mkdir(mode=0o700)
        ledger = one.windows.WindowStore.create(ledger_dir, run_id, approved["reef_boot"], one.base.Events(out))
        binding.update(approved_binding_sha256=hashlib.sha256(approved_raw).hexdigest(), approved_binding=approved,
                       accounts={k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()},
                       frozen=freeze(one, wire, runtime, approved), design_sha256=approved["terms_sha256"])
        one.write(out / "binding.json", binding)
        api = ScopedAPI(one, out, accounts, ledger)
        one.capture(out / "before", b)
        initial = api.open()
        require(initial["status"] == "ready" and initial["generation"] == 6, "Current private state is unknown")
        one.write(out / "private-before.json", initial)
        provider_before = one.provider.ledger_hashes()
        one.write(out / "sources-before.json", {"provider": provider_before})
        outlet = one.h36.prior.Outlet(out)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")
        with one.base.HabitatWatch(b.pw_uid, execution) as watch:
            adapter = LiveAdapter(one, guard, wire, approved, binding, out, runtime, accounts, api, ledger, watch)
            outcome = coordinate(adapter, approved["decision_inputs"])
            began = one.stamp()
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                require(ledger.claim() is None, "Unexpected opportunity during quiet observation")
                time.sleep(.25)
            watch.checkpoint("end of revision quiet interval")
            one.write(out / "quiet-observation.json", {"started": began, "finished": one.stamp(), "seconds": 25})
        measured = [row["pid"] for row in execution["events"] if not row["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [row["qemu_pid"] for row in adapter.posts],
                "Missing or unexpected guest execution")
        require(outlet.cut("scored-end") == cut, "Measured model outlet activity changed")
        outlet.calibrate("closing-control")
        one.capture(out / "after", b)
        final = api.open()
        require(final["status"] == "ready" and final["generation"] == (7 if outcome["outcome"] == "revised" else 6),
                "Final state differs from B's decision")
        access = one.private_access(accounts, sorted((one.B / "return" / "editions").iterdir()), defer_failure=True)
        one.write(out / "privacy.json", access)
        require(access["verdict"] == "pass", "Actual-account privacy check failed")
        units = {post["unit"]: one.management_read(accounts["core"], post["unit"]) for post in adapter.posts}
        one.write(out / "management-final.json", {"units": units, **one.stamp()})
        require(all(row["properties"]["LoadState"] == "not-found" and not row["cgroup_present"]
                    for row in units.values()), "Scoped units or cgroups remain")
        provider_after = one.provider.ledger_hashes()
        one.write(out / "sources-after.json", {"provider": provider_after})
        source_after, entry_after = guard.source_files(SOURCE_ROOT), one.check_entry()
        one.write(out / "source-after.json", source_after)
        one.write(out / "entry-after.json", entry_after)
        require(provider_after == provider_before and source_after == approved["source_files"]
                and entry_after == approved["entry_files"], "Provider ledger or source changed")
        result.update(verdict="observations_complete", boots=adapter.posts, **outcome)
        one.write(out / "decision.json", {**outcome, "policy": wire.POLICY, "inputs": approved["decision_inputs"]})
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        if adapter is not None:
            result.update(boots=adapter.posts, attempted_starts=adapter.attempts)
        if result["verdict"] != "observations_complete":
            try:
                capture_failure(one, out, b)
            except Exception:
                result["failure_capture_error"] = traceback.format_exc()
        if ledger is not None:
            try:
                with closing(sqlite3.connect(ledger.path.as_uri() + "?mode=ro", uri=True)) as src, \
                        closing(sqlite3.connect(out / "windows.sqlite")) as dst:
                    src.backup(dst)
            except Exception:
                result.update(verdict="incomplete", ledger_capture_error=traceback.format_exc())
        if runtime_created:
            # Remove only this invocation's newly created runtime after proving
            # each attempted guest's scoped unit and cgroup absent.
            names = []
            for folder in out.glob("boot-*"):
                for line in (folder / "events.jsonl").read_bytes().splitlines() if (folder / "events.jsonl").exists() else []:
                    row = json.loads(line)
                    if row.get("event") == "requested_normal_b_unit":
                        names.append(row["unit"])
            absent = all(one.cycle.properties(unit)["LoadState"] == "not-found"
                         and not (one.cycle.CGROUP / unit).exists() for unit in names)
            if absent and runtime.resolve() == Path("/run") / ("reef-g4-revision-" + run_id):
                shutil.rmtree(runtime)
            else:
                result["verdict"] = "incomplete"
            one.write(out / "runtime-cleanup.json", {"units_absent": absent, "removed": not runtime.exists(), **one.stamp()})
        one.write(out / "execution-watch.json", execution)
        result["finished"] = one.stamp()
        finalize(out, result)
    return 0 if result["verdict"] == "observations_complete" else 1


def run(approved, approved_raw, out):
    """Record even prelaunch failures and enforce bounded supervision."""
    validate_binding(approved)
    require(sys.platform.startswith("linux") and os.getresuid() == (0, 0, 0), "Use Linux root on Reef")
    info = out.lstat()
    require(out.is_absolute() and out.resolve(strict=True) == out and stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700 and not any(out.iterdir()),
            "Expected a fresh restricted evidence directory")
    require(signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0), "An unrelated alarm is already installed")
    previous = signal.getsignal(signal.SIGALRM)

    def timeout(signum, frame):
        raise TimeoutError("The authorized 600-second supervision budget expired")

    signal.signal(signal.SIGALRM, timeout)
    signal.setitimer(signal.ITIMER_REAL, 600)
    try:
        return _run(approved, approved_raw, out)
    except Exception:
        failure = {"format": "reef-private-rule-stage-v1", "run": approved["run"],
                   "verdict": "incomplete", "error": traceback.format_exc()}
        (out / "approved-binding.json").write_bytes(approved_raw)
        (out / "boundary-failure.json").write_text(json.dumps(failure, indent=2) + "\n", encoding="ascii")
        finalize(out, failure)
        return 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--expected-binding-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    require(sys.platform.startswith("linux") and os.getresuid() == (0, 0, 0), "Live execution requires Linux root")
    raw = args.binding.read_bytes()
    info = args.binding.lstat()
    require(args.binding.resolve(strict=True) == args.binding and stat.S_ISREG(info.st_mode)
            and info.st_uid == 0 and not info.st_mode & 0o077 and info.st_nlink == 1
            and hashlib.sha256(raw).hexdigest() == args.expected_binding_sha256,
            "Authorized binding is not private or differs from its independent digest")
    os.umask(0o077)
    return run(json.loads(raw), raw, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
