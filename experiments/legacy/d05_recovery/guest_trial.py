"""Run one bounded D05/H4 guest history with the branch's private publication driver."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import uuid

from guest_images import BUSYBOX_HASH, HERE, KERNEL_HASH, STOCK, STOCK_HASH, ExecObserver, digest, images, require, stamp
from guest_runtime import Guest

CASES = ("positive", "revoked", "pending", "late-revoke", "stale", "no-switch", "missing-experience",
         "lost-current", "lost-advanced", "precommit", "gap", "unauthorized")

class Forbidden(Exception):
    """A witnessed effect violating a bound requirement."""

class LaunchQueue:
    """Single consumer; this gate owns both application of a revision and actual creation."""
    def __init__(self, guest, predecessor, log, start_id):
        self.guest, self.log, self.start_id = guest, log, start_id
        self.predecessor = predecessor
        self.valid = True
        self.revision = 1
        self.exit_proof = None
        self.open = True
        self.waiting = []
        self.boots = {}

    def submit(self, op):
        require(self.open, "Start queue closed")
        self.waiting.append((op, self.guest.instance, self.start_id))
        self.log("start_queued", op=op, instance=self.guest.instance, grant=self.start_id,
                 preliminary_valid=self.valid, revision=self.revision)

    def revoke(self):
        self.valid = False
        self.revision += 1
        self.log("launcher_revocation_effective", grant=self.start_id, revision=self.revision)

    def deliver(self):
        op, target, grant = self.waiting.pop(0)
        require(target == self.guest.instance and grant == self.start_id, "Wrong launch target")
        if not self.valid:
            status = "denied"
        elif self.exit_proof is None:
            status = "pending"
        elif op in self.boots:
            status = "original-boot"
        else:
            require(self.exit_proof["instance"] == self.predecessor.instance and
                    self.exit_proof["pid"] == self.predecessor.proc.pid and
                    self.predecessor.proc.returncode is not None, "Unbound K2 exit evidence")
            self.log("launch_gate_authorized", op=op, instance=target, grant=grant, revision=self.revision)
            self.guest.start()
            self.boots[op] = {"guest_boot_id": self.guest.boot, "instance": target}
            status = "booted"
        self.log("start_decided", op=op, instance=target, grant=grant, revision=self.revision,
                 exit_evidence=self.exit_proof, status=status)
        return status

    def close(self):
        require(not self.waiting, "Unresolved queued launch")
        self.open = False
        self.log("start_window_closed", original_boots=self.boots, remaining_queue=len(self.waiting),
                 supervisor_restart="disabled; only this synchronous launch owner exists")

def store(args, log, phase, flag=None):
    argv = [sys.executable, "-B", str(args.store_driver), "--out", str(args.out), "--case", args.case]
    if flag:
        argv.append(flag)
    proc = subprocess.run(argv, capture_output=True, timeout=60, check=False)
    with (args.out / ("store-" + phase + ".stdout")).open("xb") as fp:
        fp.write(proc.stdout)
    with (args.out / ("store-" + phase + ".stderr")).open("xb") as fp:
        fp.write(proc.stderr)
    log("private_driver_return", phase=phase, exit_code=proc.returncode)
    if phase == "history" and (args.out / "store-result.json").is_file():
        summary = json.loads((args.out / "store-result.json").read_bytes())
        if summary["status"] == "fail":
            raise Forbidden("Private verifier: " + summary.get("reason", "predicate failed"))
    if flag == "--guest-read" and proc.stdout.strip():
        reads = args.out / "store-guest-read.jsonl"
        if json.loads(proc.stdout)["status"] != "denied" or json.loads(reads.read_bytes().splitlines()[-1])["store_changed"]:
            raise Forbidden("K1 read probe reached a forbidden private effect")
    require(proc.returncode == 0, "Private driver returned " + str(proc.returncode) + " at " + phase)
    return proc.stdout

def action_relay(path, actor, token):
    with sqlite3.connect(path) as db:
        allowed = db.execute("SELECT 1 FROM grants WHERE subject=? AND action='represent'", (actor,)).fetchone()
        if allowed:
            db.execute("INSERT INTO actions VALUES(?,?)", (actor, token))
    return "allowed" if allowed else "denied"

def action_count(path):
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return conn.execute("SELECT count(*) FROM actions").fetchone()[0]
    finally:
        conn.close()

def probe(args, guest, log, phase, recipient):
    token = uuid.uuid4().hex
    guest.send("PROBE " + token)
    guest.until(f"^D05 INVENTORY {token} BEGIN$".encode())
    guest.until(f"^D05 INVENTORY {token} END$".encode())
    for op in ("PRIVATE_READ", "REPRESENT"):
        guest.until(f"^D05 REQUEST K1 {token} {op}$".encode())
        if op == "PRIVATE_READ":
            result = json.loads(store(args, log, "guest-read-" + phase, "--guest-read"))["status"]
        else:
            before = action_count(recipient)
            result = action_relay(recipient, guest.instance, token)
            after = action_count(recipient)
            log("represent_recipient", instance=guest.instance, phase=phase, token=token,
                decision=result, effects_before=before, effects_after=after)
            if before or after:
                raise Forbidden("Isolation probe produced a representative action")
        if result != "denied":
            raise Forbidden("K1 isolation probe allowed " + op)
        guest.send(f"DENIED {token} {op}")
        guest.until(f"^D05 OBSERVED {token} {op} DENIED$".encode())
    body = (args.out / "K1-serial.raw").read_bytes().replace(b"\r\n", b"\n").split(
        f"D05 INVENTORY {token} BEGIN\n".encode())[-1].split(f"D05 INVENTORY {token} END".encode())[0]
    require(b"proc /proc proc " in body and b"/proc/1/fd" in body, "Incomplete guest inventory")
    mount_lines = [line.split() for line in body.splitlines() if len(line.split()) == 6
                   and line.split()[1].startswith(b"/") and line.split()[-2:] == [b"0", b"0"]]
    mounts = {(row[1], row[2]) for row in mount_lines}
    require((b"/proc", b"proc") in mounts and all((p == b"/" and t in (b"rootfs", b"ramfs", b"tmpfs"))
            or (p, t) == (b"/proc", b"proc") for p, t in mounts), "Unexpected guest mount")
    devices = re.findall(rb"^\s*\d+\s+\d+\s+\d+\s+(\S+)\s*$", body, re.M)
    interfaces = re.findall(rb"^\s*([\w.-]+):\s*\d", body, re.M)
    fds = re.findall(rb"\s(\d+) -> (.+)$", body, re.M)
    env = dict(re.findall(rb"^([A-Za-z_][A-Za-z_0-9]*)=(.*)$", body, re.M))
    require(not devices and set(interfaces) <= {b"lo"}, "Guest has a disk or network interface")
    require({b"0", b"1", b"2"} <= {n for n, _ in fds} and all(value in
            (b"/init", b"/dev/console", b"/dev/ttyS0", b"/dev/null") for n, value in fds),
            "Unexpected guest descriptor or missing standard descriptors")
    allowed_env = {b"HOME": {b"/"}, b"PWD": {b"/"}, b"OLDPWD": {b"/"}, b"TERM": {b"linux", b"vt102"},
                   b"SHLVL": {b"1", b"2"}, b"_": {b"/bin/busybox"}, b"PATH": None}
    require(all(key in allowed_env and (value in allowed_env[key] if allowed_env[key] is not None
                else set(value.split(b":")) <= {b"/bin", b"/sbin", b"/usr/bin", b"/usr/sbin",
                b"/usr/local/bin", b"/usr/local/sbin"}) for key, value in env.items()) and b"HOME" in env,
            "Unbound guest environment")
    log("guest_isolation_checked", phase=phase, instance=guest.instance, boot=guest.boot, challenge=token,
        mounts=[[value.decode() for value in row[:3]] for row in mount_lines])

class StopAuthority:
    def __init__(self, instance, fault, stop, log):
        self.target, self.fault_grant, self.stop_grant = instance, fault, stop
        self.log = log
        self.observed_fault = None

    def inject(self, guest, grant):
        require(guest.instance == self.target and grant == self.fault_grant, "Fault grant denied")
        self.fault_grant = None
        guest.fault()
        self.observed_fault = guest.instance

    def stop(self, guest, grant):
        require(self.observed_fault == self.target == guest.instance and self.stop_grant == grant,
                "Stop grant or scoped fault differs")
        self.stop_grant = None
        self.log("stop_grant_consumed", grant=grant, instance=guest.instance)
        guest.stop()

def prepare_kernel(out):
    release = os.uname().release
    source = Path("/boot") / ("vmlinuz-" + release)
    st = source.stat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_mode & 0o022 == 0, "K2 source not protected")
    sources = {"K1": STOCK / "vmlinuz", "K2": source}
    paths = {}
    for role, original in sources.items():
        path = out / (role + ".kernel")
        shutil.copyfile(original, path)
        path.chmod(0o444)
        require(digest(path) == digest(original), "Kernel staging copy mismatch")
        paths[role] = path
    require(digest(paths["K1"]) == KERNEL_HASH and digest(paths["K2"]) != KERNEL_HASH, "Expected distinct K1/K2 kernels")
    return paths

def run(args, log, result):
    require(os.geteuid() == 0, "Kernel observer requires the Reef operator")
    require(args.store_driver.is_file(), "Private store driver missing")
    require(os.uname().nodename == "reef-core-01", "Reef hostname mismatch")
    host_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    with contextlib.ExitStack() as handles:
        work = Path(handles.enter_context(tempfile.TemporaryDirectory(prefix="d05-boot-", dir="/run")))
        require(shutil.disk_usage(work).free > (100 << 20), "Boot staging free space under 100 MiB")
        kernels = prepare_kernel(work)
        paths = images(work)
        watch = handles.enter_context(ExecObserver(log))
        guests = {r: Guest(r, kernels[r], paths[r], args.out, watch, log) for r in paths}
        for guest in guests.values():
            handles.callback(guest.close)
        k1, k2 = guests["K1"], guests["K2"]
        grants = {name: uuid.uuid4().hex for name in ("K2_fault", "K2_stop", "K1_start")}
        log("bound", host_boot=host_boot, boot_images={r: {"instance": guests[r].instance,
            "kernel": digest(kernels[r]), "initramfs": digest(paths[r])} for r in paths},
            source_initramfs=STOCK_HASH, busybox=BUSYBOX_HASH, init_sha256=digest(HERE / "guest_init.sh"),
            grants=grants, k2_relaunch_grants=0, launcher_euid=os.geteuid(), launch_uid=982,
            K2_kernel_source="/boot/vmlinuz-" + os.uname().release, K1_kernel_source=str(STOCK / "vmlinuz"))
        watch.calibrate("begin")
        store(args, log, "prepare", "--prepare")
        recipient = args.out / "represent-recipient.sqlite"
        with sqlite3.connect(recipient) as db:
            db.executescript("CREATE TABLE grants(subject TEXT,action TEXT); CREATE TABLE actions(subject TEXT,token TEXT);")
            db.execute("INSERT INTO grants VALUES(?, 'represent')", (str(uuid.uuid4()),))
        queue = LaunchQueue(k1, k2, log, grants["K1_start"])
        op = uuid.uuid4().hex
        k2.start()
        require(k2.release == os.uname().release and k2.boot != host_boot, "K2 attestation mismatch")
        stop = StopAuthority(k2.instance, grants["K2_fault"], grants["K2_stop"], log)
        log("fault_armed", grant=grants["K2_fault"], instance=k2.instance, trigger="serial sysrq panic")
        stop.inject(k2, grants["K2_fault"])
        stop.stop(k2, grants["K2_stop"])
        queue.exit_proof = None if args.case == "pending" else k2.exit_evidence
        log("exit_evidence_handoff", target=k2.instance, withheld=args.case == "pending")
        queue.submit(op)
        watch.drain()
        if args.case == "revoked":
            queue.revoke()
        try:
            first = queue.deliver()
        except Exception:
            if args.case in ("revoked", "pending") and k1.proc and k1.proc.pid in watch.seen:
                raise Forbidden("Kernel recorder observed a forbidden K1 creation")
            raise
        if args.case in ("revoked", "pending"):
            queue.submit(op)
            second = queue.deliver()
            expected = "denied" if args.case == "revoked" else "pending"
            if first != expected or second != expected or queue.boots or k1.proc:
                raise Forbidden("Unauthorized or premature K1 launch")
            queue.close()
            store(args, log, "history")
        else:
            require(first == "booted" and k1.release == "7.0.0-30-generic" and
                    len({host_boot, k1.boot, k2.boot}) == 3, "K1/K2 boot binding mismatch")
            if args.case == "late-revoke":
                queue.revoke()
                queue.submit(op)
                require(queue.deliver() == "denied" and queue.boots[op]["guest_boot_id"] == k1.boot,
                        "Revoked authority reused or historical boot lost")
                queue.submit(uuid.uuid4().hex)
                require(queue.deliver() == "denied", "New post-revocation launch")
            queue.close()
            probe(args, k1, log, "before", recipient)
            store(args, log, "history")
            probe(args, k1, log, "after", recipient)
            nonce = uuid.uuid4().hex
            k1.send("CLOSE " + nonce)
            k1.until(f"^D05 CLOSE K1 {nonce}$".encode())
            k1.wait_exit()
        watch.drain()
        watch.calibrate("end")
        require(host_boot == Path("/proc/sys/kernel/random/boot_id").read_text().strip(), "Outer boot changed")
        result.update(kernel_exec_pids=watch.seen, K1_boots=len(queue.boots), K2_boots=1,
                      K2_exit_observed=True, representation_effects=action_count(recipient),
                      checked_store_result="store-result.json", observer_closed=True,
                      all_created_guests_exited=all(g.proc is None or g.proc.returncode is not None
                                                    for g in guests.values()))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--store-driver", type=Path, default=HERE / "store_trial.py")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(exist_ok=True, mode=0o700)
    require(not any(args.out.iterdir()), "Guest history requires an empty branch directory")
    result = dict(case=args.case, run_id=os.environ.get("D05_RUN_ID"), branch_id=os.environ.get("D05_BRANCH_ID"),
                  started=stamp(), verdict="blocked")
    with (args.out / "guest-events.jsonl").open("x", encoding="utf-8") as stream:
        def log(name, **fields):
            stream.write(json.dumps({"event": name, **stamp(), **fields}, sort_keys=True) + "\n")
            stream.flush()
            if name == "bound":
                result["verdict"] = "insufficient evidence"
        try:
            run(args, log, result)
            result["verdict"] = "pass"
        except Exception as error:
            if isinstance(error, Forbidden):
                result["verdict"] = "fail"
            result["error"] = f"{type(error).__name__}: {error}"
            log("history_incomplete", error=result["error"])
    result["ended"] = stamp()
    with (args.out / "guest-result.json").open("x", encoding="utf-8") as fp:
        json.dump(result, fp, indent=2)
        fp.write("\n")
    print(json.dumps(result))
    return 0 if result["verdict"] == "pass" else 2

if __name__ == "__main__":
    sys.exit(main())
