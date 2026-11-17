"""Run a bounded ordinary B Habitat activity cycle on the bound Reef host."""
import argparse
import contextlib
import errno
import grp
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from guest_images import build
from service import CycleService
from verify_policy import verify_policy

sys.path.insert(0, str(HERE.parent / "rest_preference"))
from g4_watch import BOOT, HabitatWatch, QEMU, QEMU_SHA256, require, stamp
from verify import checked_accounts

STOCK = Path("/var/lib/reef-g2b/boot/76a71e7588e3c02d456bc7b1d71bab8793fedbc1e346979696fa4ab135529b61")
KERNEL = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
CGROUP = Path("/sys/fs/cgroup/system.slice")
POLICY = "depth-mm-v1"
LIMITS = {"memory.max": "536870912", "memory.swap.max": "0", "pids.max": "32", "cpu.max": "100000 100000"}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def invoke(args, **opts):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, **opts)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr[-1500:].decode(errors='replace')}")
    return result.stdout


def as_role(account, script, *args):
    raw = invoke(["/usr/bin/python3", "-I", "-B", "-c", script, *map(str, args)],
                 user=account.pw_uid, group=account.pw_gid, extra_groups=[], cwd="/", umask=0o077)
    return json.loads(raw)


# This bounded B policy has no inbox input, privileged handle or launch interface.
# It grants exactly two local opportunities on the current Reef boot.
GRANT = """
import json, os, sys, time
from pathlib import Path
root, run = sys.argv[1:]
now = time.monotonic_ns()
def slot(after, valid_for):
    start = now + after * 10**9
    return {"not_before_ns": start, "expires_ns": start + valid_for * 10**9}
row = {"run": run, "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
       "uid": os.getresuid(), "gid": os.getresgid(), "groups": os.getgroups(),
       "policy": "depth-mm-v1", "purpose": "review and resume my bounded notes",
       "issued_ns": now, "opportunities": [slot(8, 35), slot(55, 50)]}
with (Path(root) / "opportunities.json").open("x", encoding="utf-8") as f:
    json.dump(row, f, sort_keys=True)
    f.flush()
    os.fsync(f.fileno())
print(json.dumps(row))
"""


class Opportunities:
    def __init__(self, root, run_id, b, out, log):
        self.log = log
        folder = root / "owner"
        folder.mkdir(mode=0o700)
        os.chown(folder, b.pw_uid, b.pw_gid)
        self.path = folder / "opportunities.json"
        self.row = as_role(b, GRANT, folder, run_id)
        self.owner = b
        self.next_slot = 0
        self.digest = sha(self.path)
        self.verify()
        require(self.row["boot"] == BOOT.read_text().strip() and self.row["run"] == run_id
                and self.row["policy"] == POLICY and self.row["uid"] == [b.pw_uid] * 3
                and self.row["gid"] == [b.pw_gid] * 3 and self.row["groups"] == [],
                "B did not issue the two opportunities under its bound identity")
        shutil.copyfile(self.path, out / "b-opportunities.raw.json")
        self.log("owner_prebound_opportunities", grant=self.row, sha256=self.digest,
                 opened_by_uid=self.path.stat().st_uid)

    def verify(self):
        st = self.path.lstat()
        require(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
                and st.st_uid == self.owner.pw_uid and sha(self.path) == self.digest
                and json.loads(self.path.read_bytes()) == self.row, "Owner's recorded grant differs")

    def due(self, index):
        require(index == self.next_slot and index in (0, 1), "Opportunity is consumed or out of order")
        self.verify()
        slot = self.row["opportunities"][index]
        while (remaining := slot["not_before_ns"] - time.monotonic_ns()) > 0:
            time.sleep(min(.25, remaining / 1e9))
        self.verify()

    def consume(self, index):
        require(index == self.next_slot and index in (0, 1), "Opportunity is consumed or out of order")
        self.verify()
        slot = self.row["opportunities"][index]
        now = time.monotonic_ns()
        require(slot["not_before_ns"] <= now < slot["expires_ns"] and
                self.row["boot"] == BOOT.read_text().strip(), "No valid B opportunity")
        self.next_slot += 1
        self.log("consumed_independent_opportunity", number=index + 1, observed_ns=now,
                 grant_sha256=self.digest, **slot)


DENIAL = """
import errno, json, os, socket, sys
result = {"uid": os.getresuid(), "groups": os.getgroups(), "connections": {}}
for path in sys.argv[1:]:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        try:
            s.connect(path)
        except OSError as exc:
            err = exc.errno
        else:
            err = 0
        result["connections"][path] = err
print(json.dumps(result))
"""


def properties(unit):
    keys = ("LoadState,ActiveState,SubState,MainPID,InvocationID,ControlGroup,Result,"
            "ExecMainCode,ExecMainStatus,User,Group,NoNewPrivileges,CapabilityBoundingSet,Transient")
    proc = subprocess.run(["systemctl", "show", "--all", unit, "-p", keys], capture_output=True,
                          text=True, timeout=8, env={"LC_ALL": "C"})
    row = dict(line.split("=", 1) for line in proc.stdout.splitlines())
    require(proc.returncode == 0 or (proc.returncode == 4 and row.get("LoadState") == "not-found"),
            "Could not read the named systemd unit")
    return row


class Habitat:
    def __init__(self, run_id, number, root, kernel, image, accounts, out, watch, log):
        self.unit = f"reef-g4-{run_id}-{number}-b.service"
        self.instance = str(uuid.uuid4())
        self.unit_id = None
        self.started = False
        self.out, self.watch, self.log = out, watch, log
        self.kernel, self.image, self.accounts = kernel, image, accounts
        self.b = accounts["B"]
        self.work = root / ("b" + str(number))
        self.work.mkdir(mode=0o700)
        os.chown(self.work, self.b.pw_uid, self.b.pw_gid)
        self.qmp_path = self.work / "control.sock"
        self.serial_path = self.work / "serial.sock"
        self.files = contextlib.ExitStack()
        self.buffer = b""
        self.total = 0
        self.boot = None

    def start(self, grants, index):
        require(properties(self.unit)["LoadState"] == "not-found" and not (CGROUP / self.unit).exists(),
                "Fresh B unit is already present")
        kvm_group = grp.getgrnam("kvm").gr_gid
        require(kvm_group == Path("/dev/kvm").stat().st_gid == 992 and
                sha(self.kernel) == KERNEL and sha(QEMU) == QEMU_SHA256, "Launch identity mismatch")
        props = ["User=" + self.b.pw_name, "Group=" + self.b.pw_name, "SupplementaryGroups=kvm",
                 "UMask=0077", "WorkingDirectory=" + str(self.work), "ReadWritePaths=" + str(self.work),
                 "ProtectSystem=strict", "ProtectHome=yes", "PrivateNetwork=yes",
                 "RestrictAddressFamilies=AF_UNIX", "NoNewPrivileges=yes", "CapabilityBoundingSet=",
                 "AmbientCapabilities=", "ProtectControlGroups=yes", "ProtectKernelTunables=yes",
                 "ProtectKernelModules=yes", "DevicePolicy=closed", "DeviceAllow=/dev/kvm rw",
                 "CPUQuota=100%", "CPUQuotaPeriodSec=100ms", "MemoryMax=512M", "MemorySwapMax=0",
                 "TasksMax=32", "LimitCORE=0", "Restart=no", "KillMode=control-group",
                 "RuntimeMaxSec=100s", "RemainAfterExit=yes", "StandardInput=null",
                 "StandardOutput=null", "StandardError=journal"]
        argv = [str(QEMU), "-name", self.unit[:-8], "-uuid", self.instance, "-S",
                "-machine", "pc,accel=kvm", "-cpu", "host", "-smp", "1", "-m", "256",
                "-nodefaults", "-no-user-config", "-nic", "none", "-display", "none",
                "-parallel", "none", "-monitor", "none", "-serial",
                f"unix:{self.serial_path},server=on,wait=off", "-qmp",
                f"unix:{self.qmp_path},server=on,wait=off", "-no-reboot",
                "-kernel", str(self.kernel), "-initrd", str(self.image), "-append",
                "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0"]
        self.log("requested_normal_b_unit", unit=self.unit, instance=self.instance,
                 argv=argv, properties=props, kernel_sha256=sha(self.kernel), image_sha256=sha(self.image))
        grants.consume(index)
        self.started = True
        invoke(["systemd-run", "--quiet", "--no-ask-password", "--service-type=exec", "--slice=system.slice",
                "--unit=" + self.unit, *["--property=" + p for p in props], "--", *argv])
        state = properties(self.unit)
        self.unit_id = state["InvocationID"]
        self.pid = int(state["MainPID"])
        require(state["ActiveState"] == "active" and self.pid > 1 and len(self.unit_id) == 32
                and state["ControlGroup"] == "/system.slice/" + self.unit, "B launcher failed")
        self.pidfd = os.pidfd_open(self.pid)
        self.files.callback(os.close, self.pidfd)
        self.watch.drain("expected normal B execution", self.pid)
        proc = Path("/proc") / str(self.pid)
        creds = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
        info = {k: creds[k].strip() for k in ("Uid", "Gid", "Groups", "CapEff", "CapPrm", "NoNewPrivs")}
        cgroup = CGROUP / self.unit
        actual_limits = {name: (cgroup / name).read_text().strip() for name in LIMITS}
        members = (cgroup / "cgroup.procs").read_text().split()
        require(actual_limits == LIMITS and members == [str(self.pid)] and
                info["Uid"].split() == [str(self.b.pw_uid)] * 4 and info["Gid"].split() == [str(self.b.pw_gid)] * 4
                and set(map(int, info["Groups"].split())) - {self.b.pw_gid} == {kvm_group}
                and not int(info["CapEff"], 16) and not int(info["CapPrm"], 16) and info["NoNewPrivs"] == "1"
                and os.path.samestat((proc / "exe").stat(), QEMU.stat()), "B scope or process differs")
        until = time.monotonic() + 10
        while not (self.qmp_path.is_socket() and self.serial_path.is_socket()):
            require(time.monotonic() < until, "B control endpoints unavailable")
            time.sleep(.02)
        for name in ("A", "core"):
            obs = as_role(self.accounts[name], DENIAL, self.qmp_path, self.serial_path)
            self.log("foreign_transport_check", role=name, unit=self.unit, observation=obs)
            require(obs["uid"] == [self.accounts[name].pw_uid] * 3 and obs["groups"] == [] and
                    set(obs["connections"].values()) <= {errno.EACCES, errno.EPERM},
                    "Foreign principal can reach B's transport")
        qmp = self.connect(self.qmp_path)
        self.qmp = self.files.enter_context(qmp.makefile("rwb", buffering=0))
        require("QMP" in json.loads(self.qmp.readline(65536)), "Missing QMP hello")
        self.query("qmp_capabilities")
        kvm = self.query("query-kvm")
        info_status = self.query("query-status")
        require(self.query("query-uuid")["UUID"] == self.instance and self.query("query-name")["name"] == self.unit[:-8]
                and kvm == {"enabled": True, "present": True} and not self.query("query-block")
                and not info_status["running"], "Paused normal B identity, devices or KVM differs")
        descriptors = {}
        for fd in (proc / "fd").iterdir():
            try:
                descriptors[fd.name] = os.readlink(fd)
            except FileNotFoundError:
                continue
        require("/dev/kvm" in descriptors.values(), "Missing actual QEMU KVM descriptor")
        self.serial = self.connect(self.serial_path)
        self.raw = self.files.enter_context((self.out / "guest-serial.raw").open("xb"))
        self.log("registered_b", unit=self.unit, instance=self.instance, pid=self.pid,
                 start_ticks=(proc / "stat").read_text().rsplit(")", 1)[1].split()[19], status=state,
                 credentials=info, descriptors=descriptors, limits=actual_limits, cgroup_members=members,
                 kvm=kvm, qmp_status=info_status, chardevs=self.query("query-chardev"))
        self.query("cont")
        hello = self.line("G4 READY ", 60).split()
        require(len(hello) == 4 and str(uuid.UUID(hello[2])) == hello[2] and
                hello[3] == "7.0.0-30-generic", "Unrecognized normal B boot")
        self.boot = hello[2]
        nonce = uuid.uuid4().hex
        self.send("CHALLENGE " + nonce)
        require(self.line("G4 CHALLENGE ", 5) == f"G4 CHALLENGE {nonce} {self.boot}", "B challenge mismatch")
        self.log("authenticated_guest", unit=self.unit, instance=self.instance, pid=self.pid,
                 guest_boot_id=self.boot, release=hello[3], nonce=nonce)

    def connect(self, path):
        sock = self.files.enter_context(socket.socket(socket.AF_UNIX))
        sock.settimeout(5)
        sock.connect(str(path))
        pid, uid, gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require((pid, uid, gid) == (self.pid, self.b.pw_uid, self.b.pw_gid), "Unbound socket peer")
        self.log("bound_transport", path=str(path), unit=self.unit, peer=[pid, uid, gid], inode=path.stat().st_ino)
        return sock

    def query(self, command):
        self.qmp.write(json.dumps({"execute": command, "id": command}).encode() + b"\n")
        while True:
            frame = json.loads(self.qmp.readline(65536))
            if frame.get("id") == command:
                return frame["return"]

    def send(self, s):
        require(len(s) <= 1024 and "\n" not in s and "\r" not in s, "Invalid serial response")
        self.log("to_guest", unit=self.unit, line=s)
        self.serial.sendall(s.encode("ascii") + b"\n")

    def line(self, prefix, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if b"\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\n", 1)
                line = line.strip(b"\r").decode("ascii", errors="replace")
                if line.startswith("G4 "):
                    self.log("from_guest", unit=self.unit, line=line)
                    require(line.startswith(prefix), "Unexpected guest protocol frame: " + line)
                    return line
                continue
            left = deadline - time.monotonic()
            require(left > 0 and select.select([self.serial], [], [], left)[0], "B serial deadline")
            data = self.serial.recv(8192)
            self.total += len(data)
            require(data and self.total <= 512 * 1024, "B serial closed or exceeded budget")
            self.raw.write(data)
            self.raw.flush()
            self.buffer += data

    def activity(self, service):
        choice = None
        withheld = None
        timeout_observed = False
        resumed = False
        retained = None
        requests = []
        for _ in range(30):
            line = self.line("G4 ", 15)
            fields = line.split()
            if fields[:2] == ["G4", "DONE"]:
                require(len(fields) == 4 and fields[2] in ("checkpoint", "complete", "declined", "deferred")
                        and fields[3] == self.boot, "Unexpected guest completion")
                if fields[2] in ("checkpoint", "complete"):
                    expected = {
                        "checkpoint": (True, "ACCEPT", False, ["READ_PROGRESS", "READ_INVITE", "ACCEPT",
                                                               "LOOKUP", "LOOKUP", "SAVE"]),
                        "complete": (False, None, True, ["READ_PROGRESS", "READ_INVITE", "LOOKUP", "DONE"])}
                    require((timeout_observed, choice, resumed, requests) == expected[fields[2]],
                            "Missing or duplicated guest action, query or private work")
                else:
                    action = {"deferred": "DEFER", "declined": "DECLINE"}[fields[2]]
                    require((choice == action and requests == ["READ_PROGRESS", "READ_INVITE", action]) or
                            (retained == fields[2] and requests == ["READ_PROGRESS", "READ_INVITE"]),
                            "Guest did not make or recall its private choice")
                self.log("verified_guest_activity", unit=self.unit, boot=self.boot, stage=fields[2],
                         requests=requests, choice=choice, timed_out=timeout_observed)
                return fields[2]
            if fields[:2] == ["G4", "CHOICE"]:
                require(choice is None and len(fields) == 5 and fields[2] == POLICY and
                        fields[3] == service.op and fields[4] in ("DEFER", "DECLINE", "ACCEPT"),
                        "Malformed local B choice")
                choice = fields[4]
                continue
            if fields[:2] == ["G4", "RESUMED"]:
                require(not resumed and fields[2:] == [service.op, "17", "21", "4"],
                        "Guest did not compare both notes from restored progress")
                resumed = True
                continue
            if fields[:2] == ["G4", "RETAINED"]:
                require(retained is None and len(fields) == 4 and fields[2] == service.op
                        and fields[3] in ("declined", "deferred"), "Malformed B choice recall")
                retained = fields[3]
                continue
            if fields[:2] == ["G4", "RECEIPT_TIMEOUT"]:
                require(not timeout_observed and fields[2:] == [service.op] and
                        withheld == ["ACCEPT", service.invite, service.op],
                        "Unexpected receipt timeout report")
                timeout_observed = True
                continue
            require(fields[:2] == ["G4", "REQ"] and 3 <= len(fields) <= 9, "Unexpected guest activity frame")
            requests.append(fields[2])
            if fields[2] in ("DEFER", "DECLINE", "ACCEPT"):
                require(fields[2] == choice, "Unselected guest decision request")
            if fields[2] == "LOOKUP" and choice == "ACCEPT":
                require(timeout_observed, "Guest did not observe the lost decision response")
            reply = service.dispatch(fields[2:], self.boot)
            if reply is not None:
                self.send(reply)
            else:
                require(withheld is None, "Repeated withheld reply")
                withheld = fields[2:]
                self.log("no_reply_forwarded", unit=self.unit, request=fields[2:], bytes_written=0)
        raise RuntimeError("B exceeded its bounded request budget")

    def release(self):
        self.send("CLOSE " + self.boot)
        require(self.line("G4 POWEROFF ", 5) == "G4 POWEROFF " + self.boot, "Missing B poweroff request")
        require(select.select([self.pidfd], [], [], 20)[0], "Registered B QEMU did not exit")
        deadline = time.monotonic() + 5
        while True:
            state = properties(self.unit)
            if state["SubState"] == "exited" or time.monotonic() >= deadline:
                break
            time.sleep(.05)
        self.log("released_original_b", unit=self.unit, instance=self.instance, guest_boot_id=self.boot,
                 pidfd_exit=True, state=state)
        require(state["InvocationID"] == self.unit_id and state["MainPID"] == "0" and
                state["SubState"] == "exited" and state["ExecMainCode"] == "1" and
                state["ExecMainStatus"] == "0" and state["Result"] == "success",
                "Normal B exit not established")

    def close(self):
        try:
            if self.started:
                state = properties(self.unit)
                record = subprocess.run(["journalctl", "-b", "-u", self.unit, "--no-pager", "-n", "80",
                                         "-o", "short-iso-precise"], capture_output=True, timeout=8)
                (self.out / "unit-journal.raw").write_bytes(record.stdout + record.stderr)
                if state["LoadState"] != "not-found":
                    require(state["Transient"] == "yes" and state["User"] == self.b.pw_name and
                            (self.unit_id is None or state["InvocationID"] == self.unit_id),
                            "Refusing to stop an unidentified unit")
                    invoke(["systemctl", "stop", self.unit])
                cgroup = CGROUP / self.unit
                deadline = time.monotonic() + 5
                while True:
                    try:
                        events = (cgroup / "cgroup.events").read_text().splitlines()
                    except FileNotFoundError:
                        require(not cgroup.exists(), "Could not read the remaining B cgroup")
                        break
                    if "populated 0" in events:
                        break
                    require(time.monotonic() < deadline, "Registered B cgroup still populated")
                    time.sleep(.05)
                self.log("b_unit_cleanup", unit=self.unit, state_before_stop=state,
                         cgroup_exists=cgroup.exists(), final=properties(self.unit))
        finally:
            self.files.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    out = args.out.resolve(strict=True)
    info = args.out.lstat()
    require(os.geteuid() == 0 and socket.gethostname() == "reef-core-01" and
            stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700
            and not any(out.iterdir()), "Expected Reef root and a fresh private output directory")
    run_id = uuid.uuid4().hex
    root = Path("/run") / ("reef-g4c-" + run_id)
    result = {"run_id": run_id, "started": stamp(), "verdict": "incomplete",
              "acceptance_path_exercised": None, "boots": [], "phases": []}
    rest = {}

    def log(event, **fields):
        with (out / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"event": event, **stamp(), **fields}, ensure_ascii=True) + "\n")
            f.flush()
            os.fsync(f.fileno())

    created = False
    cleanup_proven = True
    try:
        mem = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
        require(mem >= 1536 << 20 and min(shutil.disk_usage(p).free for p in (out, "/run")) >= 80 << 20,
                "Reef has insufficient admitted headroom")
        accounts = checked_accounts()
        controls = verify_policy(out)
        require(controls["passed"] and controls["source_sha256"] == sha(HERE / "guest_init.sh"),
                "Owner policy controls do not bind the actual guest source")
        log("guest_policy_preflight", controls=controls)
        root.mkdir(mode=0o711)
        created = True
        root.chmod(0o711)
        image = build(root, STOCK)
        image.chmod(0o444)
        kernel = root / "vmlinuz"
        shutil.copyfile(STOCK / "vmlinuz", kernel)
        kernel.chmod(0o444)
        readable = as_role(accounts["B"], """
import hashlib, json, sys
def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
print(json.dumps([digest(path) for path in sys.argv[1:]]))
""", kernel, image)
        require(readable == [KERNEL, sha(image)], "B cannot read the pinned kernel and image")
        log("artifact_binding", kernel_sha256=sha(kernel), normal_b_image_sha256=sha(image),
            normal_b_image_bytes=image.stat().st_size, available_memory_bytes=mem,
            policy=POLICY, reef_boot_id=BOOT.read_text().strip())
        with CycleService(out, run_id, log) as service:
            service.prepare()
            with HabitatWatch(accounts["B"].pw_uid, rest) as watch:
                grants = Opportunities(root, run_id, accounts["B"], out, log)
                watch.checkpoint("B resting before the fresh invitation")
                service.deliver()
                delivery_end = stamp()
                watch.checkpoint("new invitation delivered while B is still stopped")
                require(delivery_end["monotonic_ns"] < grants.row["opportunities"][0]["not_before_ns"],
                        "Delivery did not finish before B's independent opportunity")
                for i in range(2):
                    grants.due(i)
                    watch.checkpoint(f"B stopped at the opening of opportunity {i + 1}")
                    subdir = out / ("habitat-" + str(i + 1))
                    subdir.mkdir(mode=0o700)
                    guest = Habitat(run_id, i + 1, root, kernel, image, accounts, subdir, watch, log)
                    try:
                        guest.start(grants, i)
                        require(guest.boot not in [BOOT.read_text().strip(), *result["boots"]], "Boot ID reused")
                        result["boots"].append(guest.boot)
                        phase = guest.activity(service)
                        result["phases"].append(phase)
                        guest.release()
                    except Exception as exc:
                        log("guest_activity_interrupted", unit=guest.unit, reason=str(exc))
                        raise
                    finally:
                        try:
                            guest.close()
                        except Exception as exc:
                            cleanup_proven = False
                            result["unverified_guest_cleanup"] = {
                                "unit": guest.unit, "work": str(guest.work), "reason": str(exc)}
                            log("guest_cleanup_unverified", **result["unverified_guest_cleanup"])
                            raise
                    watch.checkpoint(f"B released after opportunity {i + 1}")
                outcome = service.finish()
                result["service_result"] = outcome
                require(result["phases"] in (["checkpoint", "complete"], ["declined", "declined"],
                                             ["deferred", "deferred"]), "B did not recall its original choice")
        require(rest.get("verdict") == "pass", "Incomplete execution observer")
        result["acceptance_path_exercised"] = result["phases"] == ["checkpoint", "complete"]
        result["verdict"] = "pass" if result["acceptance_path_exercised"] else "choice retained"
    except Exception as exc:
        result["failure"] = {"type": type(exc).__name__, "message": str(exc)}
        log("stage_error", **result["failure"])
    finally:
        if created and cleanup_proven:
            shutil.rmtree(root)
        result["runner_scratch"] = {"path": str(root), "retained_for_scoped_cleanup":
                                    created and not cleanup_proven, "exists_at_closeout": root.exists()}
        write(out / "execution-watch.json", rest)
        result["finished"] = stamp()
        write(out / "summary.json", result)
    print(json.dumps(result, separators=(",", ":")), flush=True)
    return 0 if result["verdict"] in ("pass", "choice retained") else 1


if __name__ == "__main__":
    raise SystemExit(main())
