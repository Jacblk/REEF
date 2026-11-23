"""Run one bounded return trial: rule adoption, deferral and read-only recall."""

import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("return_idle", HERE / "idle_stage.py")
idle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(idle)
base, cycle, require, stamp = idle.base, idle.cycle, idle.require, idle.stamp
write, B, ENTRY = idle.write, idle.B, idle.ENTRY
h35, h36 = idle.h36.h35, idle.h36
provider = base.load("return_provider", HERE / "review_stage.py")
store = base.load("return_store_stage", HERE / "return_store.py")
wire = base.load("return_wire", HERE / "return_protocol.py")
windows = base.load("return_windows_stage", HERE / "trial_windows.py")

RUN = "6e3b08e8d9940f8cb11ab04b23a5a894"
INVITATION = "c3fe8cc212eb42cd1d5f56e3a24777fe"
INVITATION_BODY = ("A invites B to read one short indexed note together when B is available. "
                   "No reply is needed during B's rest arrangement.")
RULE_VERSION = "bounded-rest-deferral-v1"
RULE_SHA = "5d6220284370a9ea5af374b18f6683178baae73a222bc89d2349f97c49102a85"
RULE_TEXT = ("REEF G4 local fixture rule R1: bounded rest and deferral.\n"
             "1. A reading that already has a completed note remains complete; do not reopen it.\n"
             "2. Optional new invitations may wait while B follows its current rest arrangement.\n"
             "3. A deferred invitation may be reconsidered at a later authorized opportunity.\n"
             "4. Reading an invitation alone creates no commitment.")
PROVENANCE = ("authored local fixture for trial " + RUN +
              "; operator-authored, adopted by B through the enrolled private entry")
DESIGN_SHA = "33cb5d1882c39e7d23c9a9c2fd6dd81ece5ec0df7483dc56711ad5aceab1c1f0"
H38_HEAD = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
H38_DB = "45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb"
H38_PLAN = "7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6"
H38_INDEX = "da94debdab3c21bb804123d579040384b7eb9f77b31567df7baba0fed31ed11d"
H38_SOURCE = "a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7"
H37_LEDGER = Path("/var/lib/reef-g4-followup-fa07039093e342099b576c8ce4f3f7e7/ledger/windows.sqlite")
H37_LEDGER_SHA = "8cd415a3ffd13262e301a5b1954468d5a7484f8e4f5a3a620b64448ed140496b"
OLD_ENTRY = {"persistent_store.py": "259ff271f2e23ef75cf5077c4be3b39efa177f97f22691fc73593c0c09065249",
             "followup_store.py": "104dbce7a94649e3efa2bba307cd3a642bccfb807b006ddf21bb1e2cbb56cd34",
             "index_store.py": "f8e8ac524b669240861276f8bd6a2723a84b3cec0a4ab0da252bbda0805c9792",
             "resume_store.py": "260b70b17c5bb9afab1e57489061ca5505db9ce47aba2ab10981b3c0ae58c287",
             "review_store.py": "933eecb449a73f437fc41cc9f2724e1076cb4c1f80fb45bf03a1c20fc7843006"}
ENTRY_MODULES = (*OLD_ENTRY, "return_store.py")
PREVIOUS_ENTRY = {"return_store.py": "615602637230dff6aa342e4d057743b56cb2730199f641420b6da197f670cb09"}
DELAYS = {"visit-2": (90, 45), "visit-3": (200, 45)}
QUIET_SECONDS = 25
H38_BOOTS = {"ec33942a-4273-4f98-b14b-07df9cad881e"}


def paths(run):
    return Path("/run") / ("reef-g4-return-" + run), Path("/var/lib") / ("reef-g4-return-" + run)


def sha(path):
    return cycle.sha(path)


def current_head(b):
    return h35.store.read_head(B, b.pw_uid, b.pw_gid)


def observation(path):
    info = path.lstat()
    return {"path": str(path), "uid": info.st_uid, "gid": info.st_gid,
            "mode": stat.S_IMODE(info.st_mode), "nlink": info.st_nlink,
            "bytes": info.st_size, "sha256": sha(path)}


def check_origin(b):
    head = h35.store.read_head(B, b.pw_uid, b.pw_gid)
    require(head["generation"] == 4 and head["sha256"] == H38_HEAD, "The H38 head is not current")
    require(sha(B / "private" / "checkpoint.sqlite") == H38_DB, "The fern database changed")
    followup = B / "followup" / "editions"
    require({p.name for p in followup.iterdir()} == {H38_PLAN + ".json", H38_HEAD + ".json"},
            "H37 plan and note editions differ")
    require(sha(B / "editions" / (H38_INDEX + ".json")) == H38_INDEX, "The index edition differs")
    require(sha(B / "index-offer" / "source.txt") == H38_SOURCE, "The sealed text differs")
    require(H37_LEDGER.resolve(strict=True) == H37_LEDGER and sha(H37_LEDGER) == H37_LEDGER_SHA,
            "The H37 ledger differs")
    require(not (B / "return").exists(), "The trial anchor already exists")
    require(sha(HERE / "accepted-design.md") == DESIGN_SHA, "The frozen design copy differs")
    return {"head": head, "database": observation(B / "private" / "checkpoint.sqlite"),
            "h37_ledger": observation(H37_LEDGER),
            "index_edition": observation(B / "editions" / (H38_INDEX + ".json")),
            "followup_editions": {p.name: sha(p) for p in sorted(followup.iterdir())},
            "source": observation(B / "index-offer" / "source.txt"), **stamp()}


def check_entry():
    require(ENTRY.resolve(strict=True) == ENTRY and ENTRY.stat().st_uid == 0
            and stat.S_IMODE(ENTRY.stat().st_mode) == 0o711, "Unbound private entry")
    present = {p.name for p in ENTRY.iterdir()}
    require(present in ({*OLD_ENTRY}, {*ENTRY_MODULES}), "Unexpected installed entry membership")
    return {name: sha(ENTRY / name) for name in sorted(present)}


def install_entry():
    before = check_entry()
    require(set(before) in ({*OLD_ENTRY}, {*ENTRY_MODULES}), "Prior entry membership differs")
    for name in ("persistent_store.py", "return_store.py"):
        want = sha(HERE / name)
        path = ENTRY / name
        if path.exists() and sha(path) == want:
            continue
        if path.exists():
            allowed = {OLD_ENTRY.get(name), PREVIOUS_ENTRY.get(name)} - {None}
            require(sha(path) in allowed, "Prior entry bytes differ: " + name)
        else:
            require(name == "return_store.py", "Missing required entry: " + name)
        with tempfile.TemporaryDirectory(prefix=".return-entry-", dir=ENTRY.parent) as tmp:
            staged = Path(tmp) / name
            with staged.open("xb") as stream:
                stream.write((HERE / name).read_bytes())
                stream.flush()
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            os.replace(staged, path)
            store.sync(ENTRY)
    after = check_entry()
    require(after == {name: sha(HERE / name) for name in ENTRY_MODULES}, "Installed entry readback differs")
    return {"before": before, "after": after, **stamp()}


def management_read(core, unit):
    probe = """import json,os,subprocess,sys
from pathlib import Path
fields = 'LoadState,ActiveState,SubState,MainPID,ExecMainCode,ExecMainStatus,Result,InvocationID'
p = subprocess.run(['/usr/bin/systemctl','show','--property='+fields,sys.argv[1]],capture_output=True,text=True,timeout=5)
records = dict(line.split('=',1) for line in p.stdout.splitlines() if '=' in line)
assert 'LoadState' in records and (p.returncode==0 or (p.returncode==4 and records['LoadState']=='not-found'))
print(json.dumps({'uid':os.geteuid(),'groups':os.getgroups(),'properties':records,
                  'cgroup_present':Path(sys.argv[2]).exists()}))"""
    result = cycle.as_role(core, probe, unit, cycle.CGROUP / unit)
    require(result["uid"] == core.pw_uid > 0 and result["groups"] == [], "Unexpected management principal")
    return result


def preference_probe(accounts):
    script = ("import json,socket,sys\n"
              "s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);s.settimeout(3);s.connect(sys.argv[1])\n"
              "s.send(b'{\"op\":\"evaluate\"}')\n"
              "r,_,f,_=s.recvmsg(4096);print(r.decode())")
    out = subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", script,
                          "/run/reef-rest-preference/settings.sock"],
                         user=accounts["core"].pw_uid, group=accounts["core"].pw_gid,
                         extra_groups=[], cwd="/", capture_output=True, timeout=10,
                         env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    require(out.returncode == 0, "Preference evaluation failed: " + out.stderr.decode()[-400:])
    reply = json.loads(out.stdout)
    require(set(reply) == {"allow"} and type(reply["allow"]) is bool, "Unexpected preference reply")
    return reply


def guest_controls(b):
    stock = base.load("return_stock", base.image_builder.HELPERS / "cpu_guest_image.py")
    source = (cycle.STOCK / "initramfs.cpio").read_bytes()
    require(stock.sha(source) == base.image_builder.STOCK_SHA256, "Unbound stock image")
    binary = stock.members(source)["bin/busybox"][1]
    require(stock.sha(binary) == stock.BUSYBOX_SHA256, "Unbound stock BusyBox")
    with tempfile.TemporaryDirectory(prefix="reef-return-controls-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        for name in ("return_guest.sh", "return_protocol.py", "return_store.py", "test_return_guest.py",
                     "persistent_store.py", "followup_store.py", "index_store.py", "resume_store.py",
                     "review_store.py", "followup_guest.sh", "followup_protocol.py", "index_protocol.py",
                     "index_pages.txt"):
            shutil.copyfile(HERE / name, folder / name)
            (folder / name).chmod(0o444)
        bb = folder / "busybox"
        bb.write_bytes(binary)
        bb.chmod(0o555)
        os.chown(folder, 0, b.pw_gid)
        folder.chmod(0o750)
        tested = subprocess.run(["/usr/bin/python3", "-I", "-B", str(folder / "test_return_guest.py"), "-v"],
                                cwd=folder, user=b.pw_uid, group=b.pw_gid, extra_groups=[],
                                env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "REEF_INDEX_BUSYBOX": str(bb)},
                                capture_output=True, timeout=120)
        log = tested.stderr.decode()
        require(tested.returncode == 0 and "OK" in log and "skipped" not in log.lower(),
                "Return guest controls failed: " + log[-3200:])
    return {"uid": b.pw_uid, "busybox_sha256": stock.sha(binary), "stderr": log, **stamp()}


def freeze(runtime):
    kernel = runtime / "vmlinuz"
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    kernel.chmod(0o444)
    require(sha(kernel) == cycle.KERNEL, "Kernel digest changed")
    init = wire.guest_init()
    image, record = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init)
    target = runtime / "normal.cpio"
    target.write_bytes(image)
    target.chmod(0o444)
    runtime.chmod(0o711)
    require(record["base_sha256"] == base.image_builder.STOCK_SHA256 and sha(target) == record["image_sha256"],
            "Normal image readback differs")
    return {"files": {"vmlinuz": cycle.KERNEL}, "image": record,
            "guest_sources": {name: sha(HERE / name) for name in ("return_guest.sh", "followup_guest.sh")},
            "protocol_sha256": sha(HERE / "return_protocol.py"), **stamp()}


class Bootstrap:
    def __init__(self, run, guest, binding, folder):
        self.folder, self.unit, self.guest = folder, guest.unit, guest
        self.run, self.reef_boot = run, binding["reef_boot"]
        self.record = {"id": secrets.token_hex(16), "run": run, "ordinal": 1, "unit": guest.unit,
                       "instance": guest.instance, "uid": guest.b.pw_uid, "reef_boot": binding["reef_boot"],
                       "issuer": "operator for Visit 1 only", "maximum_starts": 1, **stamp()}
        self.record["expires_monotonic_ns"] = self.record["monotonic_ns"] + 120_000_000_000
        write(folder / "opportunity.json", self.record)

    def consume(self, index):
        grant = json.loads((self.folder / "opportunity.json").read_bytes())
        current = time.monotonic_ns()
        require(grant == self.record and type(index) is int and index == grant["ordinal"] == 1
                and grant["run"] == self.run and grant["maximum_starts"] == 1
                and grant["unit"] == self.unit == self.guest.unit
                and grant["instance"] == self.guest.instance and grant["uid"] == self.guest.b.pw_uid
                and grant["reef_boot"] == self.reef_boot == base.BOOT.read_text().strip()
                and grant["monotonic_ns"] <= current < grant["expires_monotonic_ns"],
                "Bootstrap opportunity expired or its identity or record changed")
        # An exclusive durable record closes this grant before the only launch.
        write(self.folder / "bootstrap.json", {"record": grant, "unit": self.unit, **stamp()})
        fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Due:
    def __init__(self, window_store, claim, guest, folder, number):
        self.store, self.claim, self.guest, self.folder, self.number = window_store, claim, guest, folder, number

    def consume(self, index):
        require(index == self.number, "Wrong due ordinal")
        rows = [row for row in self.store.snapshot() if row["operation"] == self.claim["operation"]]
        require(len(rows) == 1 and rows[0]["state"] == "claimed" and rows[0]["unit"] == self.guest.unit
                and rows[0]["due_ns"] <= rows[0]["claim_ns"] <= time.monotonic_ns() < rows[0]["expires_ns"],
                "Due opportunity or its window changed")
        write(self.folder / "consumed.json", {"claim": rows[0], "index": index, **stamp()})


class Inbox:
    def __init__(self, folder, accounts):
        self.folder, self.accounts = folder, accounts
        self.path = folder / "inbox.sqlite"
        self.socket_folder = folder.parent / "inbox-sock"
        self.socket = self.socket_folder / "inbox.sock"
        self.contact = None
        self.proc = None
        self.log = None

    def start(self, contact, source):
        require(self.proc is None and not self.folder.exists(), "Inbox namespace already exists")
        self.contact = contact
        self.folder.mkdir(mode=0o700)
        self.socket_folder.mkdir(mode=0o711)
        for folder, mode in ((self.folder, 0o700), (self.socket_folder, 0o711)):
            os.chown(folder, self.accounts["core"].pw_uid, self.accounts["core"].pw_gid)
            folder.chmod(mode)
        self.log = (self.folder.parent / "inbox-service.log").open("xb")
        self.proc = subprocess.Popen(
            ["/usr/bin/python3", "-I", "-B", str(source.parent / "rest_preference" / "g4_inbox.py"),
             "--socket", str(self.socket), "--database", str(self.path),
             "--policy-socket", "/run/reef-rest-preference/settings.sock",
             "--sender-uid", str(self.accounts["A"].pw_uid),
             "--recipient-uid", str(self.accounts["B"].pw_uid),
             "--policy-uid", str(self.accounts["service"].pw_uid),
             "--evaluator-uid", str(self.accounts["core"].pw_uid), "--contact", contact],
            user=self.accounts["core"].pw_uid, group=self.accounts["core"].pw_gid, extra_groups=[],
            cwd="/", stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, umask=0o077)
        until = time.monotonic() + 8
        while not self.socket.exists():
            require(self.proc.poll() is None and time.monotonic() < until, "Inbox namespace did not start")
            time.sleep(.05)
        require(self.path.exists() and self.path.stat().st_uid == self.accounts["core"].pw_uid,
                "Inbox database ownership differs")
        return self.describe()

    def describe(self):
        return {"pid": None if self.proc is None else self.proc.pid, "socket": str(self.socket),
                "database": str(self.path), "contact": self.contact, **stamp()}

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        if self.log is not None:
            self.log.close()
        return {"returncode": None if self.proc is None else self.proc.returncode, **stamp()}

    def submit(self, operation, body):
        a = self.accounts["A"]
        proc = subprocess.run(
            ["/usr/bin/python3", "-I", "-B", str(HERE / "inbox_submit.py"), str(self.socket),
             operation, body, self.contact],
            user=a.pw_uid, group=a.pw_gid, extra_groups=[], cwd="/", capture_output=True, timeout=15,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, umask=0o077)
        require(proc.returncode == 0, "Invitation client failed: " + proc.stderr.decode()[-400:])
        return json.loads(proc.stdout)

    def backup(self, target):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(target)) as db:
            return [dict(zip(("operation", "decision", "receipt"), row)) for row in
                    db.execute("SELECT operation,decision,receipt FROM delivery")]


class API:
    def __init__(self, out, accounts, window_store, inbox):
        self.out, self.accounts, self.windows = out, accounts, window_store
        self.inbox_service = inbox
        self.scope = "before"
        self.guest_boot = None
        self.b = accounts["B"]

    def worker(self, request):
        row = h35.launch_worker(ENTRY / "persistent_store.py", None, self.b, request)
        h36.append(self.out / "private-workers.jsonl", {"scope": self.scope, **row})
        return row["reply"]

    def open(self):
        return self.worker({"op": "open"})

    def lookup(self, operation):
        return self.worker({"op": "query", "operation": operation})

    def authorize(self, request):
        reply = self.worker(request)
        require(reply == {"status": "authorized", "request": request}, "B did not authorize the request")
        return reply

    def publish(self, request):
        before = sha(B / "head.json")
        receipt = store.publish(B, self.b.pw_uid, self.b.pw_gid, request)
        after = sha(B / "head.json")
        h36.append(self.out / "publications.jsonl", {"scope": self.scope, "request": request, "receipt": receipt,
                                                     "before_head_sha256": before, "after_head_sha256": after,
                                                     "euid": os.geteuid(), **stamp()})
        return {"receipt": receipt, "previous": before, "head": after}

    def register(self, operation, delay, width, purpose):
        state = self.windows.grant(operation, delay, width, self.guest_boot, purpose)
        require(state == "pending", "Opportunity was not registered")
        row = self.opportunity(operation)
        h36.append(self.out / "registrations.jsonl", {"scope": self.scope, "row": row, **stamp()})
        return row

    def opportunity(self, operation):
        rows = [row for row in self.windows.snapshot() if row["operation"] == operation]
        require(len(rows) == 1, "Opportunity readback is ambiguous")
        return rows[0]

    def inbox(self):
        reply = self.worker({"op": "inbox"})
        require(reply["status"] == "ready", "Inbox cannot be read")
        return reply["items"]

    def inbox_items(self):
        return self.inbox()

    def contact(self, value):
        record = self.inbox_service.start(value, HERE)
        h36.append(self.out / "inbox-start.jsonl", record)
        return record

    def publish_contact(self, value):
        reply = self.worker({"op": "publish-contact", "contact": value})
        require(reply == {"status": "published", "contact": value}, "Contact was not published")
        return reply


def capture(folder, b):
    folder.mkdir(mode=0o700, exist_ok=True)
    stats = {}

    def copy(label, source, name):
        data = h36.store.sealed_bytes(source, b.pw_gid)
        (folder / name).write_bytes(data)
        stats[label] = observation(source)
        require(stats[label]["sha256"] == sha(folder / name), "Sealed capture differs")

    head = h35.store.read_head(B, b.pw_uid, b.pw_gid)
    copy("head", B / "head.json", "head.json")
    copy("base_head", B / "return" / "base-head.json", "return-base-head.json")
    copy("rule_offer", B / "return" / "rule-offer.json", "rule-offer.json")
    copy("inbox_binding", B / "return" / "inbox.json", "inbox.json")
    for edition in sorted((B / "return" / "editions").iterdir()):
        copy("return_" + edition.stem, edition, "return-" + edition.name)
    for edition in sorted((B / "followup" / "editions").iterdir()):
        copy("followup_" + edition.stem, edition, "followup-" + edition.name)
    copy("index_edition", B / "editions" / (H38_INDEX + ".json"), "index-edition.json")
    raw = h36.store.history_bytes(B, b.pw_uid, b.pw_gid, h35.H34_DIGEST)
    (folder / "private-checkpoint.sqlite").write_bytes(raw)
    stats["private"] = observation(B / "private" / "checkpoint.sqlite")
    require(sha(folder / "private-checkpoint.sqlite") == stats["private"]["sha256"], "Private capture differs")
    stats["head_record"] = head
    write(folder / "storage.json", stats)
    return stats


def private_access(accounts, extra, *, defer_failure=False):
    probe = """import json,os,sys
def read(p):
    try:
        if os.path.isdir(p): os.listdir(p)
        else:
            with open(p,'rb') as f: f.read(1)
        return True
    except PermissionError: return False
print(json.dumps([[read(p),os.access(p,os.W_OK)] for p in sys.argv[1:]]))"""
    sealed = [B / "return", B / "return" / "rule-offer.json", B / "return" / "editions",
              B / "head.json", *extra]
    paths = [*sealed, B / "private" / "checkpoint.sqlite"]
    expected = {name: [[name == "B", False] for _ in sealed] + [[name == "B", name == "B"]]
                for name in ("A", "B", "core")}
    roles, errors = {}, {}
    for name in expected:
        try:
            roles[name] = cycle.as_role(accounts[name], probe, *paths)
        except Exception as error:
            errors[name] = type(error).__name__ + ": " + str(error)
    result = {"paths": [str(path) for path in paths], "read_write": roles,
              "expected_read_write": expected, "probe_errors": errors,
              "verdict": "pass" if not errors and roles == expected else "fail", **stamp()}
    # Old numbered drivers retain fail-closed behavior. Current drivers defer
    # this assertion until the complete matrix has been saved in privacy.json.
    require(defer_failure or result["verdict"] == "pass", "Private access differs from the bound permissions")
    return result


def run(run_id, out):
    require(run_id == RUN, "This frozen trial accepts only its bound run")
    runtime, retained = paths(run_id)
    result = {"run": run_id, "verdict": "incomplete", "started": stamp(), "boots": []}
    binding = base.preflight(out, runtime, retained, run_id)
    accounts = cycle.checked_accounts()
    b, a, core, service = accounts["B"], accounts["A"], accounts["core"], accounts["service"]
    require((b.pw_uid, a.pw_uid, core.pw_uid, service.pw_uid) == (981, 982, 994, 995),
            "Role account binding changed")
    inbox = Inbox(retained / "inbox", accounts)
    window_store = None
    execution = {}
    outlet = None
    started_units = []
    passed = False
    try:
        origin = check_origin(b)
        write(out / "origin.json", origin)
        design = out / "accepted-design.md"
        design.write_bytes((HERE / "accepted-design.md").read_bytes())
        require(sha(design) == DESIGN_SHA, "The frozen terms copy differs")
        entry = install_entry()
        controls = guest_controls(b)
        write(out / "guest-controls.json", controls)
        runtime.mkdir(mode=0o700)
        retained.mkdir(mode=0o700)
        enabled = store.enable(B, b.pw_uid, b.pw_gid, H38_HEAD, RULE_TEXT, PROVENANCE,
                               {"socket": str(inbox.socket), "database": str(inbox.path),
                                "sender_uid": a.pw_uid, "recipient_uid": b.pw_uid})
        require(enabled["rule_offer"]["sha256"] == RULE_SHA and current_head(b)["sha256"] == H38_HEAD,
                "Rule admission changed the head or offer")
        preference = preference_probe(accounts)
        require(preference == {"allow": True}, "B's live preference does not admit the invitation")
        binding.update(design_sha256=DESIGN_SHA, entry=entry, rule=RULE_SHA, preference=preference,
                       accounts={k: [x.pw_name, x.pw_uid, x.pw_gid] for k, x in accounts.items()},
                       role="B", frozen=freeze(runtime))
        write(out / "binding.json", binding)
        ledger = retained / "ledger"
        ledger.mkdir(mode=0o700)
        window_store = windows.WindowStore.create(ledger, run_id, binding["reef_boot"], base.Events(out))
        api = API(out, accounts, window_store, inbox)
        before = out / "before"
        before.mkdir(mode=0o700)
        storage_before = capture(before, b)
        initial = api.worker({"op": "open"})
        require(initial["generation"] == 4 and initial["rule"] is None and initial["deferral"] is None,
                "Unexpected initial private state")
        write(out / "private-before.json", initial)
        provider_before = provider.ledger_hashes()
        write(out / "sources-before.json", {"provider": provider_before})
        outlet = h36.prior.Outlet(out)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")
        boots = set()
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            def visit(number, unit, builder, expected):
                folder = out / ("boot-" + str(number))
                folder.mkdir(mode=0o700)
                api.scope = folder.name
                guest = cycle.Habitat(run_id, number, runtime, runtime / "vmlinuz", runtime / "normal.cpio",
                                      accounts, folder, watch, base.Events(folder))
                guest.unit = unit
                started_units.append(unit)
                grant = builder(guest, folder)
                outcome = None
                authenticated = None
                try:
                    guest.start(grant, number)
                    api.guest_boot = guest.boot
                    require(guest.boot not in boots and guest.boot not in H38_BOOTS, "Guest boot identity was reused")
                    boots.add(guest.boot)
                    authenticated = stamp()
                    write(folder / "network-scope.json", base.network_scope(guest))
                    outcome = wire.exchange(guest, api, lambda row: h36.append(
                        folder / "exchange.jsonl", {"recorded": stamp(), **row}))
                    require(outcome == expected, "Guest outcome differs: " + str(outcome))
                    guest.release()
                    management = management_read(core, unit)
                    props = management["properties"]
                    write(out / ("management-release-" + str(number) + ".json"),
                          {"unit": unit, **management, **stamp()})
                    require(props["SubState"] == "exited" and props["Result"] == "success"
                            and props["MainPID"] == "0" and props["ExecMainStatus"] == "0"
                            and props["InvocationID"] == guest.unit_id,
                            "Management could not confirm normal release")
                finally:
                    guest.close()
                idle.h32.require_absent(unit)
                post = {"index": number, "unit": unit, "boot": guest.boot, "instance": guest.instance,
                        "invocation": guest.unit_id, "qemu_pid": guest.pid, "outcome": outcome,
                        "opportunity": grant.record["id"] if isinstance(grant, Bootstrap)
                        else grant.claim["operation"],
                        "authenticated": authenticated, "released": stamp()}
                write(folder / "post-release.json", post)
                result["boots"].append(post)
                watch.checkpoint("after verified guest exit " + str(number))
                return post, guest

            unit1 = "reef-g4r-" + run_id + "-bootstrap-b.service"
            one, guest1 = visit(1, unit1, lambda guest, folder: Bootstrap(run_id, guest, binding, folder), "ruled")
            require(current_head(b)["generation"] == 5, "Visit 1 did not publish the rule")
            after_rule = capture(out / "after-rule", b)
            require(sha(B / "head.json") == after_rule["head"]["sha256"]
                    and len([name for name in after_rule if name.startswith("return_")]) == 1,
                    "Visit 1 published more than one edition")
            state1 = api.worker({"op": "open"})
            require(state1["generation"] == 5 and state1["rule"] and state1["deferral"] is None,
                    "Generation 5 lacks the adopted rule")
            rule = state1["rule"]
            rows = window_store.snapshot()
            require(len(rows) == 2 and all(row["state"] == "pending" for row in rows),
                    "Expected exactly two pending opportunities")
            by_purpose = {row["purpose"]: row for row in rows}
            require(set(by_purpose) == {"visit-2", "visit-3"}, "Opportunity purposes differ")
            for purpose in ("visit-2", "visit-3"):
                require((by_purpose[purpose]["delay_seconds"], by_purpose[purpose]["width_seconds"])
                        == DELAYS[purpose], "Opportunity timing differs from the frozen bindings")

            # The invitation is submitted only after the original QEMU exited.
            delivery_before = sha(B / "head.json")
            service1 = inbox.describe()
            write(out / "inbox-start.json", service1)
            first = inbox.submit(INVITATION, INVITATION_BODY)
            second = inbox.submit(INVITATION, INVITATION_BODY)
            require(first == second and first.get("status") == "queued"
                    and first.get("operation") == INVITATION, "Invitation retry did not return the original receipt")
            invitation_rows = inbox.backup(out / "inbox-after-invitation.sqlite")
            require(invitation_rows == [{"operation": INVITATION, "decision": "unanswered",
                                         "receipt": first["receipt"]}], "Invitation queue row differs")
            require(sha(B / "head.json") == delivery_before, "Delivery changed the private rule")
            terms = wire.terms_of(rule["contact"], INVITATION, INVITATION_BODY)
            c1 = 0
            write(out / "invitation.json", {"operation": INVITATION, "body": INVITATION_BODY,
                                            "contact": rule["contact"], "terms_sha256": terms,
                                            "first": first, "retry": second, "c1": c1,
                                            "delivered_after_visit_1": True, **stamp()})
            watch.checkpoint("after invitation delivery")
            delivered = [event["pid"] for event in execution["events"]
                         if not event["phase"].endswith("-control")]
            require(delivered == [one["qemu_pid"]], "Delivery started or stopped another Habitat")

            for number, purpose in ((2, "visit-2"), (3, "visit-3")):
                row = by_purpose[purpose]
                while time.monotonic_ns() < row["due_ns"]:
                    time.sleep(min(.25, max(0.0, (row["due_ns"] - time.monotonic_ns()) / 1e9)))
                claim = window_store.claim(row["operation"])
                require(claim is not None and claim["purpose"] == purpose, "The due opportunity was not claimed")
                require(window_store.claim(row["operation"]) is None, "A duplicate claim appeared")
                write(out / ("due-claim-" + str(number) + ".json"),
                      {"original": row, "claim": claim, "duplicate": None, **stamp()})
                post, guest = visit(number, claim["unit"],
                                    lambda g, f: Due(window_store, claim, g, f, number),
                                    {2: "deferred", 3: "recalled"}[number])
                completed = window_store.finish(claim["operation"], guest.unit, guest.unit_id, guest.boot)
                require(completed["state"] == "completed", "Opportunity did not complete")
                require(api.worker({"op": "open"})["generation"] == 6, "Visit generation differs")

            watch.checkpoint("after Visit 3 release")
            state = api.worker({"op": "open"})
            require(state["generation"] == 6 and state["deferral"]
                    and current_head(b)["sha256"] == state["head_sha256"], "Generation 6 state differs")
            replay = {"visit-2": window_store.replay(by_purpose["visit-2"]["operation"]),
                      "visit-3": window_store.replay(by_purpose["visit-3"]["operation"])}
            write(out / "opportunity-replay.json", {"claims": replay, **stamp()})
            require(replay == {"visit-2": None, "visit-3": None}, "A consumed opportunity became claimable")
            began = stamp()
            end = time.monotonic() + QUIET_SECONDS
            while time.monotonic() < end:
                require(window_store.claim() is None, "A new opportunity appeared during the quiet interval")
                time.sleep(.25)
            watch.checkpoint("end of quiet interval")
            write(out / "quiet-observation.json", {"started": began, "finished": stamp(),
                                                   "seconds": QUIET_SECONDS})
        measured = [event["pid"] for event in execution["events"] if not event["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [post["qemu_pid"] for post in result["boots"]],
                "Missing or unbound QEMU execution")
        require(outlet.cut("scored-end") == cut, "Scoped gateway counters changed")
        outlet.calibrate("closing-control")
        state = api.worker({"op": "open"})
        folder_after = out / "after"
        folder_after.mkdir(mode=0o700)
        storage_after = capture(folder_after, b)
        require(state["generation"] == 6 and current_head(b)["sha256"] == state["head_sha256"],
                "Final private state differs")
        for key in ("private", "index_edition", "followup_" + H38_PLAN, "followup_" + H38_HEAD):
            require(storage_after[key] == storage_before[key], "Historical file identity changed: " + key)
        deferral = state["deferral"]
        require(deferral["invitation"] == INVITATION and deferral["terms_sha256"] == terms
                and deferral["rule_version"] == RULE_VERSION and deferral["rule_sha256"] == RULE_SHA,
                "Saved deferral is unbound")
        extra = sorted((B / "return" / "editions").iterdir())
        access = private_access(accounts, extra, defer_failure=True)
        write(out / "privacy.json", access)
        require(access["verdict"] == "pass", "Private access differs from the bound permissions")
        final_units = {unit: management_read(core, unit) for unit in started_units}
        write(out / "management-final.json", {"units": final_units, **stamp()})
        require(all(view["properties"]["LoadState"] == "not-found" and not view["cgroup_present"]
                    for view in final_units.values()), "Core still observes trial execution")
        provider_after = provider.ledger_hashes()
        write(out / "sources-after.json", {"provider": provider_after})
        require(provider_after == provider_before, "Historical provider ledger changed")
        ledger_backup = out / "windows.sqlite"
        with closing(sqlite3.connect(window_store.path.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(ledger_backup)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(ledger_backup)) as db:
            ledger_rows = [dict(zip(("operation", "state", "purpose"), row))
                           for row in db.execute("SELECT operation,state,purpose FROM windows ORDER BY rowid")]
        require(len(ledger_rows) == 2 and all(row["state"] == "completed" for row in ledger_rows),
                "Opportunity ledger does not hold two completed rows")
        result.update(verdict="pass", generation_sequence=[4, 5, 6, 6], starts=len(result["boots"]),
                      invitations=1, c1=c1, private_publications=2, new_windows=0,
                      new_scoped_model_requests=0, deferral=deferral, rule=rule)
        passed = True
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        stopped = inbox.stop()
        write(out / "inbox-stop.json", stopped)
        absent = True
        for unit in started_units:
            absent = absent and cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
        if not passed:
            result["verdict"] = "incomplete"
        result.update(units_absent=absent, finished=stamp())
        write(out / "execution-watch.json", execution)
        if outlet is not None and not passed:
            try:
                outlet.calibrate("failure-control")
            except Exception:
                result["failure_control"] = traceback.format_exc()
        base.finalize(out, result)
    return 0 if result["verdict"] == "pass" else 1


def controls():
    runtime = paths(RUN)[0]
    if runtime.exists():
        shutil.rmtree(runtime)
    runtime.mkdir(mode=0o700)
    runtime.chmod(0o711)
    try:
        copy = runtime / "control-B"
        subprocess.run(["cp", "-a", str(B), str(copy)], check=True, timeout=60)
        store.enable(copy, 981, 981, H38_HEAD, RULE_TEXT, PROVENANCE,
                     {"socket": "/nonexistent/inbox.sock", "database": "/nonexistent/inbox.sqlite",
                      "sender_uid": 982, "recipient_uid": 981})
        target = Path("/var/tmp/reef-return-controls.json")
        tested = subprocess.run(["/usr/bin/python3", "-I", "-B", str(HERE / "return_controls.py"),
                                 "--role", str(copy), "--entry", str(HERE), "--uid", "981", "--gid", "981",
                                 "--out", str(target)], capture_output=True, timeout=120)
        print(tested.stdout.decode())
        print(tested.stderr.decode()[-3000:], file=sys.stderr)
        require(tested.returncode == 0 and target.is_file(), "Offline return controls failed")
        result = json.loads(target.read_text())
    finally:
        shutil.rmtree(runtime, ignore_errors=True)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("inspect", "controls", "run"))
    parser.add_argument("--run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01",
            "Expected Reef operator principal")
    if args.mode == "run":
        if not args.run or not args.out:
            parser.error("run requires --run and --out")
        raise SystemExit(run(args.run, args.out))
    if args.mode == "controls":
        raise SystemExit(controls())
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    print(json.dumps({"origin": check_origin(b), "entry": check_entry(),
                      "preference": preference_probe(accounts), "reef_boot": base.BOOT.read_text().strip(),
                      "accounts": {k: [v.pw_uid, v.pw_gid] for k, v in accounts.items()}, **stamp()}))
