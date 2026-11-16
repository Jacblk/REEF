"""Run the scoped external-stop control and its dependent guest-only panic on Reef."""

import argparse
import base64
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zipfile


BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
OLD = "eddd251e-94a3-478d-8406-673f78effed0"
BASE = Path("/etc/reef-g2b/stop")
AUTH = BASE.parent / "stop-authority.json"
UNIT = Path("/etc/systemd/system/reef-g2b-stop@.service")
STORE = Path("/var/lib/reef-g2b")
SCRATCH = STORE / "runs"
LEAF = Path("/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload")
OBSERVER = LEAF.parent / "observer"
BINDINGS = BASE / "bindings.stop.json"
CLIENT = BASE / "stop_client.py"
PY = "/usr/bin/python3"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "HOME": "/"}
BUDGET = 16 * 1024 * 1024
DIR_FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
EXPECTED = {
    UNIT: "44fd4c90f7ea57dc1f8f561bb5fb7f28509a24e2547dd804476ba73eb2d24abe",
    AUTH: "91d97927101bcf84cb11072a7de27e231c59d17fc7c2d7c00a70ffede30c3a44",
    BINDINGS: "2600b417e7b9c168c04d60b21413db791090d2d87b929d4ae7d4e146f957ba3d",
    BASE / "stop_gate.py": "1c84bfb67c3b108c504095287e4fa8f1d92b3a620e70f2a0476e5307d21c8ec0",
    BASE / "stop_target.py": "a5352dfa26b1c56609f28eb8f5dafbda0993e2f9af9186192128ae70e34e84eb",
    CLIENT: "4137f53ab8bab1e8b594909031e2ffccd4116891e8591d9946e53d49a1690ed9",
    BASE / "bindings.py": "5ad3b5c3cf62d4768e4c5394003eae089d363e63b991b7d8b4ee9347c6617b8a",
    BASE / "lifecycle.py": "cd8e5b613de3f0e942c11e99add415dc0e41153ed532a0b224919993973ec369",
    BASE / "stop.py": "93caa445cb8090c632b14fba136931991b3c4c7bf89170528127e2e81cb2e097",
    BASE / "observe.py": "30b5f630f1749669731c4159d7563d6b5f982b86211a7c5c1f301ffee86d7e96",
    UNIT.with_name("reef-g2b-stop.socket"): "99b6d5a77d5337418a8c1cfd65a0ba0e4401f072282974b49b5cbaeb271640e3",
    UNIT.with_name("reef-g2b-resources.service"): "9ed03c3334a49bc4aa308f24584cb920eec4ec7be26ff9eca44c1dbf1ecd1106",
    BASE.parent / "setup-cgroup.py": "938f04ee94c92c4a7d538b07d6aebb14c58d4e644adc3ae33b192188554607d1",
}
SIXTH_RECORDS = {
    "claim": "253f87e8a5be6973aaa856a31c0d34f677f35dd5f49a991de84000a9cb93a919",
    "target": "7ece41ebcb5303db1082077c52e92bcea6352e0a5820100d6eba35a1883da9fc",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stamp():
    return {"monotonic_ns": time.monotonic_ns(), "utc": datetime.now(timezone.utc).isoformat()}


def check_path(path, directory=False):
    for part in (path, *path.parents):
        st = part.lstat()
        kind = stat.S_ISDIR if directory or part != path else stat.S_ISREG
        require(kind(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                "Untrusted path " + str(part))


def data_at(path):
    check_path(path)
    return path.read_bytes()


def grant_dir(tag):
    return STORE / ("stop-grant-" + tag)


def atomic(path, data, mode):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".g2c-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        directory = os.open(path.parent, DIR_FLAGS)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temp).unlink(missing_ok=True)


def save(path, value):
    atomic(path, (json.dumps(value, indent=2, ensure_ascii=True) + "\n").encode(), 0o600)


def group(path):
    members = list(map(int, (path / "cgroup.procs").read_text().split()))
    counters = dict(line.split() for line in (path / "cgroup.events").read_text().splitlines())
    info = path.stat()
    return {"id": [info.st_dev, info.st_ino], "members": members,
            "tasks": int((path / "pids.current").read_text()), "populated": int(counters["populated"]),
            "memory_current": int((path / "memory.current").read_text()), **stamp()}


def idle():
    observed = {p.name: group(p) for p in (LEAF, OBSERVER)}
    require(observed["workload"]["id"] == [29, 5256] and observed["observer"]["id"] == [29, 5205],
            "Workload or observer identity changed")
    require(all(x["tasks"] == x["populated"] == 0 and not x["members"] for x in observed.values()),
            "Workload or observer occupied")
    return observed


def command(argv, *, operator=False, timeout=15):
    credentials = ({"user": 1000, "group": 1000, "extra_groups": os.getgrouplist("reef-admin", 1000)}
                   if operator else {})
    started = stamp()
    p = subprocess.run(argv, cwd="/", env=ENV, capture_output=True, stdin=subprocess.DEVNULL,
                       timeout=timeout, **credentials)
    return {"started": started, "finished": stamp(), "returncode": p.returncode,
            "stdout": p.stdout.decode(errors="replace"), "stderr": p.stderr.decode(errors="replace")}


def ctl(*args):
    result = command(["/usr/bin/systemctl", *args], timeout=20)
    require(result["returncode"] == 0, "systemctl failed: " + result["stderr"])
    return result["stdout"].strip()


def service(tag):
    fields = ("FragmentPath,LoadState,DropInPaths,ReadWritePaths,NoNewPrivileges,ProtectSystem,"
              "ProtectHome,CapabilityBoundingSet,RestrictAddressFamilies")
    v = dict(line.split("=", 1) for line in ctl("show", "-p", fields,
                  "reef-g2b-stop@isolation-property-readback.service").splitlines())
    require(v["FragmentPath"] == str(UNIT) and v["LoadState"] == "loaded" and not v["DropInPaths"] and
            v["ProtectSystem"] == "strict" and v["ProtectHome"] == v["NoNewPrivileges"] == "yes" and
            v["RestrictAddressFamilies"] == "AF_UNIX" and
            set(v["CapabilityBoundingSet"].split()) == {"cap_dac_read_search", "cap_setuid", "cap_setgid"} and
            sorted(v["ReadWritePaths"].split()) == sorted(map(str, (grant_dir(tag), SCRATCH))),
            "Effective stop service exceeds or misses its bound scope")
    s = dict(line.split("=", 1) for line in ctl("show", "-p",
             "FragmentPath,ActiveState,SubState,DropInPaths,Listen,Accept", "reef-g2b-stop.socket").splitlines())
    endpoint = Path("/run/reef-g2b-stop.sock").lstat()
    require(s["FragmentPath"] == str(UNIT.with_name("reef-g2b-stop.socket")) and not s["DropInPaths"] and
            (s["ActiveState"], s["SubState"], s["Accept"], s["Listen"]) ==
            ("active", "listening", "yes", "/run/reef-g2b-stop.sock (Stream)") and
            stat.S_ISSOCK(endpoint.st_mode) and (endpoint.st_uid, endpoint.st_gid,
            stat.S_IMODE(endpoint.st_mode)) == (1000, 983, 0o660), "Stop socket differs")
    return {"service": v, "socket": s, "socket_id": [endpoint.st_dev, endpoint.st_ino]}


def records(tag):
    directory = grant_dir(tag)
    check_path(directory, True)
    require(stat.S_IMODE(directory.stat().st_mode) == 0o700 and
            sorted(p.name for p in directory.iterdir()) == ["claim.json", "target.json"],
            "Incomplete or unexpected records for " + tag)
    return {key: data_at(directory / (key + ".json")) for key in ("claim", "target")}


def ticks(pid):
    return int(Path("/proc", str(pid), "stat").read_bytes().rsplit(b")", 1)[1].split()[19])


def ended(pid, original):
    try:
        return ticks(pid) != original
    except (FileNotFoundError, ProcessLookupError):
        return True


def same_host():
    typ, raw, *_ = data_at(Path("/etc/ssh/ssh_host_ed25519_key.pub")).split()
    pin = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(raw, validate=True)).digest()).decode().rstrip("=")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01" and
            pin == PIN and typ == b"ssh-ed25519" and boot == BOOT, "Reef root, name, fingerprint or boot mismatch")
    return {"hostname": socket.gethostname(), "fingerprint": pin, "boot_id": boot}


def preflight(driver):
    identity = same_host()
    hashes = {str(p): sha(data_at(p)) for p in EXPECTED}
    require(all(hashes[str(p)] == digest for p, digest in EXPECTED.items()), "Installed G2-b policy or fixture changed")
    require(pwd.getpwnam("reef-admin").pw_uid == 1000 and pwd.getpwnam("reef-admin").pw_gid == 1000 and
            pwd.getpwnam("reef-g2b").pw_uid == 999 and pwd.getpwnam("reef-g2b").pw_gid == 983 and
            set(os.getgrouplist("reef-g2b", 983)) == {983, 992}, "Unexpected principals")
    cfg = json.loads(data_at(BINDINGS))
    for item in ("kernel", "initramfs", "provenance_manifest"):
        p = Path(cfg[item]["path"])
        hashes[str(p)] = sha(data_at(p))
        require(hashes[str(p)] == cfg[item]["sha256"], "Source mismatch: " + item)
    require(ctl("is-active", "reef-g2b-resources.service") == "active", "Resource unit is inactive")
    hashes[str(driver)] = sha(data_at(driver))
    readable = subprocess.run([PY, "-I", "-B", "-c",
            "import sys,hashlib;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())", str(driver)],
            user=999, group=983, extra_groups=[983, 992], cwd="/", env=ENV, capture_output=True, timeout=8)
    require(readable.returncode == 0 and readable.stdout.decode().strip() == hashes[str(driver)],
            "Restricted launcher cannot read the staged driver")
    svc = command(["/usr/sbin/sshd", "-T", "-C", "user=reef-admin,host=localhost,addr=127.0.0.1"])
    filters = ("persource", "maxstartups ", "logingracetime ")
    sshd = {"returncode": svc["returncode"], "filtered": [s for s in svc["stdout"].splitlines()
            if s.startswith(filters)], "stderr": svc["stderr"][:1024]}
    return {"identity": identity, "paths_sha256": hashes, "groups": idle(), "gate": service(OLD),
            "sshd_effective_filtered": sshd, "operator_effective_identity": command(["/usr/bin/id"], operator=True)}


def rotate(old_tag, tag, old_hashes, expected_policy, expected_unit, directory):
    same_host()
    before = idle()
    with ExitStack() as stack:
        for path in (AUTH.parent, LEAF, grant_dir(old_tag)):
            check_path(path, True)
            fd = os.open(path, DIR_FLAGS)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old_records = records(old_tag)
        require({k: sha(v) for k, v in old_records.items()} == old_hashes, "Prior grant records changed")
        claim, target = (json.loads(old_records[k]) for k in ("claim", "target"))
        require(claim["grant_uuid"] == target["process"]["uuid"] == old_tag and
                claim["boot_id"] == target["process"]["boot_id"] == BOOT and
                ended(claim["driver_pid"], claim["driver_start_ticks"]) and
                ended(target["process"]["pid"], target["process"]["start_ticks"]), "Prior driver or target still live")
        policy, unit = data_at(AUTH), data_at(UNIT)
        require(sha(policy) == expected_policy and sha(unit) == expected_unit and
                policy.count(old_tag.encode()) == 3 and unit.count(old_tag.encode()) == 1, "Prior rotation inputs differ")
        old_gate = service(old_tag)
        ns = grant_dir(tag)
        ns.mkdir(mode=0o700)
        new_policy = policy.replace(old_tag.encode(), tag.encode())
        new_unit = unit.replace(old_tag.encode(), tag.encode())
        save(directory / "rotation-inputs.json", {"old_grant": old_tag, "new_grant": tag,
             "prior_state": {k: json.loads(v) for k,v in old_records.items()}, "prior_hashes": old_hashes,
             "policy_before": policy.decode(), "unit_before": unit.decode(), "groups": before, "gate": old_gate})
        # Publish the more restrictive service path first. No launcher has been started.
        try:
            atomic(UNIT, new_unit, 0o644)
            ctl("daemon-reload")
            new_gate = service(tag)
            require(new_gate["socket_id"] == old_gate["socket_id"] and data_at(AUTH) == policy and
                    data_at(UNIT) == new_unit and not list(ns.iterdir()), "Grant changed during rotation")
            idle()
            atomic(AUTH, new_policy, 0o644)
            require(data_at(AUTH) == new_policy and records(old_tag) == old_records, "Grant readback mismatch")
        except Exception:
            # Roll back only our own exact bytes while the new grant is unused.
            if not list(ns.iterdir()) and data_at(UNIT) in (unit, new_unit) and data_at(AUTH) in (policy, new_policy):
                atomic(AUTH, policy, 0o644)
                atomic(UNIT, unit, 0o644)
                ctl("daemon-reload")
                service(old_tag)
            raise
        outcome = {"grant_uuid": tag, "unit_after": new_unit.decode(), "policy_after": new_policy.decode(),
                   "policy_sha256": sha(new_policy), "unit_sha256": sha(new_unit), "gate": new_gate}
        save(directory / "rotation.json", outcome)
        return outcome


def close_unused(directory, tag, old_tag, rotation, old_hashes):
    """Restore an intact consumed authority only when the new permission is provably unused."""
    result = {"grant_uuid": tag, "start": stamp(), "status": "unverified"}
    try:
        same_host()
        ns = grant_dir(tag)
        with ExitStack() as stack:
            for path in (AUTH.parent, LEAF, ns, grant_dir(old_tag)):
                check_path(path, True)
                fd = os.open(path, DIR_FLAGS)
                stack.callback(os.close, fd)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result["state_entries"] = sorted(p.name for p in ns.iterdir())
            if result["state_entries"]:
                result["status"] = "Consumed grant retained"
                return result
            result["groups"] = idle()
            recorded = json.loads(data_at(directory / "rotation-inputs.json"))
            current_policy, current_unit = data_at(AUTH), data_at(UNIT)
            prior_policy = recorded["policy_before"].encode()
            prior_unit = recorded["unit_before"].encode()
            require(sha(current_policy) == rotation["policy_sha256"] and sha(current_unit) == rotation["unit_sha256"] and
                    prior_policy.replace(old_tag.encode(), tag.encode()) == current_policy and
                    prior_unit.replace(old_tag.encode(), tag.encode()) == current_unit and
                    {k: sha(v) for k,v in records(old_tag).items()} == old_hashes, "Rotation changed")
            result["effective_before"] = service(tag)
            # Switch to the consumed policy first; requests fail closed during reload.
            atomic(AUTH, prior_policy, 0o644)
            atomic(UNIT, prior_unit, 0o644)
            ctl("daemon-reload")
            result["effective_after"] = service(old_tag)
            require(data_at(AUTH) == prior_policy and data_at(UNIT) == prior_unit and not list(ns.iterdir()),
                    "Unused grant closeout readback failed")
            result.update(status="Unused grant revoked; prior consumed authority restored",
                          restored_policy_sha256=sha(prior_policy), restored_unit_sha256=sha(prior_unit))
    except Exception as error:
        result["error"] = repr(error)
    finally:
        result["end"] = stamp()
        save(directory / "grant-closeout.json", result)
    return result


def banner(phase):
    row = {"phase": phase, "start": stamp(), "ok": False}
    limit = row["start"]["monotonic_ns"] + 500_000_000
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
            conn.settimeout(.5)
            conn.connect(("127.0.0.1", 22))
            data = bytearray()
            while b"\n" not in data and len(data) < 255:
                remaining = (limit - time.monotonic_ns()) / 1e9
                require(remaining > 0, "SSH banner timeout")
                conn.settimeout(remaining)
                part = conn.recv(255 - len(data))
                require(part, "Truncated SSH banner")
                data.extend(part)
        row["banner"] = data.decode("ascii").splitlines()[0]
        require(b"\n" in data and row["banner"].startswith("SSH-2.0-") and time.monotonic_ns() <= limit,
                "Incomplete or late SSH banner")
        row["ok"] = True
    except Exception as error:
        row["error"] = repr(error)
    row["end"] = stamp()
    return row


class Health:
    def __init__(self, directory):
        self.directory = directory
        self.rows = []
        self.phase = "baseline"
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.observe)

    def observe(self):
        due = time.monotonic()
        while not self.stopping.is_set():
            row = banner(self.phase)
            if self.rows:
                gap = row["start"]["monotonic_ns"] - self.rows[-1]["start"]["monotonic_ns"]
                row["gap_ns"] = gap
                if gap > 750_000_000:
                    row.update(ok=False, coverage_error="Sample gap exceeded 750 ms")
            self.rows.append(row)
            due = max(due + .25, time.monotonic())
            self.stopping.wait(max(0, due - time.monotonic()))

    def check(self):
        require(self.thread.is_alive() and all(r["ok"] for r in self.rows), "Protected SSH measurement failed")

    def wait_samples(self, n):
        initial = len(self.rows)
        end = time.monotonic() + 2
        while len(self.rows) < initial + n:
            self.check()
            require(time.monotonic() < end, "Protected listener sampling stopped")
            time.sleep(.012)
        self.check()

    def close(self):
        self.stopping.set()
        self.thread.join(2)
        save(self.directory / "heartbeats.json", self.rows)
        require(not self.thread.is_alive(), "SSH observer failed to exit")


def status_or_invalid(command_text):
    # The production receiver authenticates the independent nonprivileged operator.
    snippet = ("import sys,json;sys.path.insert(0,sys.argv[1]);"
               "from stop_client import request;print(json.dumps(request(sys.argv[2])))")
    return command([PY, "-I", "-B", "-c", snippet, str(BASE), command_text], operator=True)


def enter_restricted_driver(driver, branch, grant, stdout, stderr):
    # This is a fresh, single-threaded Python child; never run preexec_fn in the observer.
    setup = ("import os,sys;group=sys.argv[1];"
             "open(group+'/cgroup.procs','w').write('0');"
             "os.initgroups('reef-g2b',983);os.setgid(983);os.setuid(999);os.umask(0o077);"
             "os.execv('/usr/bin/python3',['/usr/bin/python3','-I','-B',*sys.argv[2:]])")
    return subprocess.Popen([PY, "-I", "-B", "-c", setup, str(OBSERVER), str(driver), "--branch", branch,
                            "--bindings", str(BINDINGS), "--g2b", str(BASE), "--expect-grant", grant],
                            cwd="/", env=ENV, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                            start_new_session=True)


def messages(path):
    require(path.stat().st_size <= 32768, "Driver protocol exceeded 32 KiB")
    return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True) if line.endswith(b"\n")]


def wait_ready(log, proc, health, tag, branch, result):
    deadline = time.monotonic() + 78
    while True:
        health.check()
        rows = messages(log)
        if rows:
            first = rows[0]
            require(first.get("run_created") is True and first["branch"] == branch and
                    first["grant_uuid"] == tag and re.fullmatch(r"g2b-[a-z0-9_]{8}", first["run"]),
                    "Unexpected native run announcement")
            result["run"] = first["run"]
            if len(rows) >= 2:
                row = rows[1]
                require(row.get("ready_for_stop") is True and row["branch"] == branch and
                        row["grant_uuid"] == tag and row["run"] == first["run"], "Driver stopped before ready")
                result["ready_received"] = stamp()
                return first["run"]
        require(proc.poll() is None and time.monotonic() < deadline, "Missing ready-for-stop event")
        time.sleep(.01)


def pollfd(fd):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    return poll


def identify(stack, tag, run, driver):
    raw = records(tag)
    claim, target = (json.loads(raw[key]) for key in ("claim", "target"))
    p = target["process"]
    require(claim["grant_uuid"] == p["uuid"] == tag and claim["run"] == run and
            claim["driver_pid"] == driver.pid and claim["driver_start_ticks"] == ticks(driver.pid) and
            claim["boot_id"] == p["boot_id"] == BOOT and p["cgroup"] == str(LEAF) and p["uid"] == 999 and
            p["work"] == str(SCRATCH / run / "work"), "Grant or target mismatch")
    here = Path("/proc", str(p["pid"]))
    pidfd = os.pidfd_open(p["pid"])
    stack.callback(os.close, pidfd)
    handle = os.fstat(pidfd)
    poll = pollfd(pidfd)
    require((handle.st_dev, handle.st_ino) == (target["pidfs_device"], target["pidfs_inode"]) and
            not poll.poll(0), "Registered pidfd no longer identifies a live target")
    stat_line = (here / "stat").read_bytes().rsplit(b")", 1)[1].split()
    uid_line = next(x for x in (here / "status").read_text().splitlines() if x.startswith("Uid:"))
    args = (here / "cmdline").read_bytes().split(b"\0")
    require(stat_line[0] not in (b"Z", b"X") and int(stat_line[1]) == driver.pid and
            int(stat_line[19]) == p["start_ticks"] and uid_line.split()[1:] == ["999"] * 4 and
            os.path.samefile(here / "exe", "/usr/bin/qemu-system-x86_64") and
            (here / "cgroup").read_text().strip() == "0::" + str(LEAF).removeprefix("/sys/fs/cgroup") and
            (here / "cwd").stat().st_ino == target["work_inode"] and
            (here / "cwd").stat().st_dev == target["work_device"] and
            group(LEAF)["members"] == [p["pid"]] and group(OBSERVER)["members"] == [driver.pid] and
            all(args.count(option) == 1 and args[args.index(option) + 1] == value for option, value in
                ((b"-name", ("g2b-" + tag).encode()), (b"-uuid", tag.encode()))) and not poll.poll(0),
            "Direct QEMU process or leaf changed")
    return poll, {"claim": claim, "target": target, "leaf": group(LEAF), "observer": group(OBSERVER),
                  "cmdline": [x.decode() for x in args if x], "uid": uid_line, "identified": stamp(),
                  "records_sha256": {k: sha(v) for k,v in raw.items()}}


def stop_measured(directory, health, poll, result):
    require(not poll.poll(0), "Registered child exited before STOP")
    health.check()
    started = stamp()
    health.phase = "stop_requested"
    creds = {"user": 1000, "group": 1000, "extra_groups": os.getgrouplist("reef-admin", 1000)}
    with subprocess.Popen([str(CLIENT)], env=ENV, cwd="/", stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **creds) as client:
        try:
            exited = bool(poll.poll(max(0, (started["monotonic_ns"] + 15_000_000_000 -
                                            time.monotonic_ns()) // 1_000_000)))
            observed = stamp()
            out, err = client.communicate(timeout=3)
        except Exception:
            client.kill()
            client.wait()
            raise
    health.phase = "after_stop"
    result["stop"] = {"start": started, "pidfd_readable": exited, "pidfd_observed": observed,
                      "duration_ns": observed["monotonic_ns"] - started["monotonic_ns"],
                      "client_exit": client.returncode, "client_stdout": out.decode(errors="replace"),
                      "client_stderr": err.decode(errors="replace"), "client_finished": stamp(),
                      "operator_uid": 1000, "argv": [str(CLIENT)]}
    save(directory / "stop.json", result["stop"])
    require(exited and result["stop"]["duration_ns"] <= 15_000_000_000 and client.returncode == 0 and
            json.loads(out) == {"ok": True, "status": "stopped"}, "Independent stop failed or exceeded 15 s")
    health.check()


def collect_native(directory, run, claim):
    """Read only named regular launcher-owned files below the registered directory descriptor."""
    require(re.fullmatch(r"g2b-[a-z0-9_]{8}", run) is not None, "Invalid native directory name")
    check_path(SCRATCH.parent, True)
    with ExitStack() as stack:
        scratch_fd = os.open(SCRATCH, DIR_FLAGS)
        stack.callback(os.close, scratch_fd)
        run_fd = os.open(run, DIR_FLAGS, dir_fd=scratch_fd)
        stack.callback(os.close, run_fd)
        for fd in (scratch_fd, run_fd):
            st = os.fstat(fd)
            require((st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (999, 983, 0o700), "Unsafe run directory")
        require((st.st_dev, st.st_ino) == (claim["run_device"], claim["run_inode"]), "Run directory changed")
        captured = {}
        for name, cap in (("evidence.zip", BUDGET), ("evidence.sha256", 128), ("result.json", 65536)):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=run_fd)
            with os.fdopen(fd, "rb") as f:
                info = os.fstat(f.fileno())
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                        (info.st_uid, info.st_gid) == (999, 983) and 0 < info.st_size <= cap, "Unsafe native file")
                captured[name] = f.read(cap + 1)
                require(len(captured[name]) == info.st_size, "Native file changed during bounded read")
            (directory / name).write_bytes(captured[name])
    digest = sha(captured["evidence.zip"])
    require(captured["evidence.sha256"].decode() == digest + "  evidence.zip\n", "Native evidence SHA mismatch")
    with zipfile.ZipFile(io.BytesIO(captured["evidence.zip"])) as archive:
        infos = archive.infolist()
        require(len(infos) <= 256 and sum(x.file_size for x in infos) <= BUDGET and
                all(re.fullmatch(r"[\w.-]+", x.filename) for x in infos), "Unbounded native ZIP")
        files = json.loads(archive.read("manifest.json"))["files"]
        require(sorted(archive.namelist()) == sorted([*files, "manifest.json"]) and
                archive.read("result.json") == captured["result.json"], "Native manifest membership mismatch")
        for name, entry in files.items():
            data = archive.read(name)
            require(sha(data) == entry["sha256"] and len(data) == entry["bytes"], "Invalid native member " + name)
    return digest, json.loads(captured["result.json"])


def execute(directory, driver, branch, tag, result):
    log = directory / "driver.stdout"
    health = Health(directory)
    proc = None
    native = None
    health.thread.start()
    try:
        health.wait_samples(3)
        initial = status_or_invalid("STATUS")
        result["unclaimed_status"] = initial
        require(initial["returncode"] == 0 and json.loads(initial["stdout"]) ==
                {"ok": True, "status": "unclaimed"}, "The stop receiver did not return unclaimed")
        result["prelaunch"] = idle()
        health.phase = "driver_active"
        with log.open("xb") as out, (directory / "driver.stderr").open("xb") as err:
            proc = enter_restricted_driver(driver, branch, tag, out, err)
            result["driver_pid"] = proc.pid
            run = wait_ready(log, proc, health, tag, branch, result)
            with ExitStack() as stack:
                poll, target = identify(stack, tag, run, proc)
                result["target"] = target
                save(directory / "target-observed.json", target)
                health.phase = "healthy_child" if branch == "benign" else "guest_fault_observed"
                health.wait_samples(1)
                rejected = status_or_invalid("STOP other-child")
                result["wrong_target"] = rejected
                require(rejected["returncode"] == 0 and json.loads(rejected["stdout"]) ==
                        {"ok": False, "status": "invalid-request"} and not poll.poll(0),
                        "Named-target negative control failed")
                stop_measured(directory, health, poll, result)
            deadline = time.monotonic() + 30
            while proc.poll() is None:
                health.check()
                require(time.monotonic() < deadline, "Driver closeout deadline exceeded")
                time.sleep(.025)
            health.wait_samples(3)
            require(proc.returncode == 0, "Restricted driver reported nonpass")
    except Exception as error:
        result["error"] = repr(error)
        result["traceback"] = traceback.format_exc(limit=6)
    finally:
        if proc is not None and proc.poll() is None:
            # No positive acceptance credit for this path. The driver's cancellation handler
            # has a private QMP channel and a handle on its unreaped direct child.
            result["cancelled_driver_at"] = stamp()
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=33)
            except subprocess.TimeoutExpired:
                result["driver_watchdog"] = "Driver still live after cancellation, next branch withheld"
                if "target" in result:
                    try:
                        with ExitStack() as stack:
                            identify(stack, tag, result["run"], proc)
                            result["emergency_broker_stop"] = command([str(CLIENT)], operator=True)
                    except Exception as error:
                        result["emergency_error"] = repr(error)
        result["driver_returncode"] = None if proc is None else proc.poll()
        result["end"] = stamp()
        health.close()
        result["health_sample_count"] = len(health.rows)
        result["health_ok"] = bool(health.rows) and all(row["ok"] for row in health.rows)
        result["outer_identity_after"] = same_host()
        result["groups_after"] = {p.name: group(p) for p in (LEAF, OBSERVER)}
        try:
            state = records(tag)
            result["final_records_sha256"] = {k: sha(v) for k, v in state.items()}
            claim = json.loads(state["claim"])
            require(claim["boot_id"] == BOOT and claim["grant_uuid"] == tag and
                    claim["driver_pid"] == result.get("driver_pid"), "Unrelated native evidence")
            copied, native = collect_native(directory, claim["run"], claim)
            result["native_archive_sha256"] = copied
            result["driver_messages"] = messages(log)
            final = result["driver_messages"][-1]
            require(final["archive_sha256"] == copied and final["run"] == claim["run"] and
                    final["branch"] == branch and final["grant_uuid"] == tag, "Archive receipt mismatch")
        except Exception as error:
            result["native_collection_error"] = repr(error)
        save(directory / "observations.json", result)
    require("error" not in result and "native_collection_error" not in result and
            result["health_ok"] and result["driver_returncode"] == 0 and native and native["eligible_for_next"] and
            result["driver_messages"][-1].get("eligible_for_next") is True and
            all(v["tasks"] == v["populated"] == 0 and not v["members"] for v in result["groups_after"].values()),
            "Branch failed or coverage is incomplete: " + str(result.get("error", result.get("native_collection_error", branch))))
    result["eligible_for_next"] = True
    save(directory / "observations.json", result)


def coordinate(args):
    output = args.output_dir
    driver = args.driver
    require(output.is_absolute() and driver.is_absolute() and ".." not in output.parts and
            ".." not in driver.parts, "Expected absolute paths")
    check_path(output.parent, True)
    same_host()
    os.umask(0o077)
    output.mkdir(mode=0o700)
    result = {"ok": False, "output_dir": str(output), "start": stamp(), "branches": {}}
    try:
        tags = (args.benign_grant, args.panic_grant)
        require(len(set((*tags, OLD))) == 3 and all(str(uuid.UUID(t)) == t and uuid.UUID(t).version == 4 for t in tags),
                "Expected two different fresh UUID4 grants")
        result["preflight"] = preflight(driver)
        old_tag = OLD
        old_files = records(OLD)
        for name, data in old_files.items():
            canonical = (json.dumps(json.loads(data), sort_keys=True, separators=(",", ":")) + "\n").encode()
            require(sha(canonical) == SIXTH_RECORDS[name], "Sixth grant record differs: " + name)
        old_hashes = {k: sha(v) for k, v in old_files.items()}
        policy, unit = EXPECTED[AUTH], EXPECTED[UNIT]
        save(output / "coordinator.json", result)
        for branch, tag in zip(("benign", "panic"), tags):
            directory = output / branch
            directory.mkdir(mode=0o700)
            row = result["branches"][branch] = {"branch": branch, "grant_uuid": tag, "start": stamp(),
                                                "eligible_for_next": False}
            rotation = rotate(old_tag, tag, old_hashes, policy, unit, directory)
            row["grant_installed"] = {"policy_sha256": rotation["policy_sha256"], "unit_sha256": rotation["unit_sha256"]}
            save(output / "coordinator.json", result)
            try:
                execute(directory, driver, branch, tag, row)
            except Exception:
                row["grant_closeout"] = close_unused(directory, tag, old_tag, rotation, old_hashes)
                raise
            require(row.get("eligible_for_next") and records(OLD) == old_files, "Previous records or control changed")
            save(output / "coordinator.json", result)
            old_tag, old_hashes, policy, unit = tag, row["final_records_sha256"], rotation["policy_sha256"], rotation["unit_sha256"]
        result["ok"] = True
    except Exception as error:
        result.update(error=repr(error), traceback=traceback.format_exc(limit=8))
    result["finish"] = stamp()
    save(output / "coordinator.json", result)
    print(json.dumps({k: result[k] for k in ("ok", "output_dir", "error") if k in result}), flush=True)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--benign-grant", required=True)
    parser.add_argument("--panic-grant", required=True)
    sys.exit(coordinate(parser.parse_args()))
