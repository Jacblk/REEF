"""Observe one bounded QEMU/KVM boot, guest shutdown and resource closeout on Reef."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import selectors
import signal
import socket
import struct
import subprocess
import sys
import time
import uuid
import zipfile


QEMU = "/usr/bin/qemu-system-x86_64"
HERE = Path(__file__).resolve().parent
clock = time.monotonic


class Rejected(Exception):
    """The observation contradicted an acceptance criterion."""


class Incomplete(Exception):
    """The instruments could not establish the requested claim."""


@contextmanager
def cancellation():
    # Defer interrupts until Popen and its scoped stop record belong to the driver.
    pending = []

    def handle(signum, _frame):
        if not pending:
            pending.append(signum)

    def check():
        if pending:
            raise InterruptedError(f"Operator requested stop (signal {pending[0]}).")

    saved = {sig: signal.signal(sig, handle) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield check
    finally:
        for sig, previous in saved.items():
            signal.signal(sig, previous)


def require(condition, message):
    if not condition:
        raise Rejected(message)


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True) + "\n").encode()


class Evidence:
    """Reserve space for closeout records and a second, archived copy."""

    def __init__(self, root, limit):
        self.root = root
        self.payload_cap = (limit - 65536) // 2
        self.trace_cap = self.payload_cap // 2
        self.used = 0
        self.names = []
        self.trace = (root / "observations.jsonl").open("xb", buffering=0)
        self.names.append("observations.jsonl")

    def event(self, kind, value):
        data = encode({"utc": datetime.now(timezone.utc).isoformat(),
                       "monotonic_s": clock(), "event": kind, "value": value})
        if self.trace.tell() + len(data) > self.trace_cap:
            raise ValueError("Raw evidence exceeded the trace budget.")
        self.trace.write(data)

    def save(self, name, value):
        data = encode(value)
        reserve = 4096 if name == "result.json" else 65536
        if self.used + len(data) + self.trace_cap > self.payload_cap - reserve:
            raise ValueError("Observation exceeds the bound for retained evidence.")
        with (self.root / name).open("xb") as out:
            out.write(data)
        self.used += len(data)
        self.names.append(name)

    def seal(self):
        self.trace.close()
        for name in ("target.json", "external-stop.json"):
            if (self.root / name).is_file():
                self.names.append(name)
        files = {}
        for name in self.names:
            data = (self.root / name).read_bytes()
            files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if sum(row["bytes"] for row in files.values()) > self.payload_cap:
            raise ValueError("Archive cannot fit in the evidence allocation.")
        with (self.root / "manifest.json").open("xb") as out:
            out.write(encode({"algorithm": "SHA-256", "files": files}))
        archive = self.root / "evidence.zip"
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED) as out:
            for name in [*files, "manifest.json"]:
                out.write(self.root / name, name)
        with zipfile.ZipFile(archive) as z:
            if sorted(z.namelist()) != sorted([*files, "manifest.json"]) or z.testzip():
                raise OSError("Archive membership or CRC verification failed.")
            for name in z.namelist():
                data = z.read(name)
                if data != (self.root / name).read_bytes():
                    raise OSError("Archive member differs from its loose copy: " + name)
                if name in files and hashlib.sha256(data).hexdigest() != files[name]["sha256"]:
                    raise OSError("Archive digest mismatch: " + name)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        with (self.root / "evidence.sha256").open("x", encoding="ascii") as out:
            out.write(f"{digest}  evidence.zip\n")
        return digest


class Monitor:
    """Bounded line framing for this child's serial, stderr and QMP connections."""

    def __init__(self, proc, cfg, cgroup, evidence, beat, check_cancel):
        self.proc = proc
        self.cfg = cfg
        self.cgroup = cgroup
        self.evidence = evidence
        self.beat = beat
        self.check_cancel = check_cancel
        self.select = selectors.DefaultSelector()
        self.qmp = None
        self.identified = False
        self.next_sample = clock()
        self.buffers = {"serial": b"", "qmp": b""}
        self.ready = False
        self.nonce = None
        self.reply = None
        self.poweroff_sent = False
        self.ack = False
        self.shutdown = None
        self.exit_observed = None
        self.greeting = False
        self.replies = {}
        self.request_id = 0
        for label, pipe in [("serial", proc.stdout), ("stderr", proc.stderr)]:
            os.set_blocking(pipe.fileno(), False)
            self.select.register(pipe, selectors.EVENT_READ, label)

    def close(self):
        self.select.close()
        if self.qmp is not None:
            self.qmp.close()

    def sample(self):
        now = clock()
        if now < self.next_sample:
            return
        pulse = self.beat(self.cfg)
        self.evidence.event("outer heartbeat", pulse)
        require(pulse["ok"], "Protected heartbeat failed.")
        counters = {}
        for name in ("cpu.stat", "memory.current", "pids.current"):
            counters[name] = (self.cgroup / name).read_text().strip()
        fs = os.statvfs(self.evidence.root)
        counters["scratch_free_bytes"] = fs.f_bavail * fs.f_frsize
        self.evidence.event("workload sample", counters)
        require(counters["scratch_free_bytes"] >= self.cfg["storage_reserve_bytes"],
                "Sampled scratch free space fell below the bound reserve.")
        self.next_sample = now + self.cfg["sample_interval_s"]

    def line(self, label, raw):
        if label == "serial":
            fields = raw.decode("ascii", "replace").strip().split()
            if fields == ["G2B-READY"]:
                self.ready = True
            elif self.nonce and fields[:2] == ["G2B-REPLY", self.nonce] and len(fields) == 4:
                self.reply = fields
            elif self.poweroff_sent and fields == ["G2B-POWEROFF", self.nonce]:
                self.ack = True
            return
        packet = json.loads(raw)
        if "QMP" in packet:
            self.greeting = True
        elif "id" in packet:
            require(packet["id"] == self.request_id, "Unexpected QMP response ID.")
            self.replies[packet["id"]] = packet
        elif packet.get("event") == "SHUTDOWN":
            require(self.poweroff_sent and self.shutdown is None, "Unsolicited or repeated QMP shutdown.")
            self.shutdown = packet.get("data", {})

    def exited(self):
        if self.proc.poll() is None:
            return False
        if self.exit_observed is None:
            self.exit_observed = clock()
        return True

    def tick(self, deadline):
        self.check_cancel()
        self.sample()
        delay = min(deadline, self.next_sample) - clock()
        for key, _ in self.select.select(max(0, min(delay, .05))):
            label = key.data
            chunk = os.read(key.fd, 8192)
            if not chunk:
                self.select.unregister(key.fileobj)
                continue
            self.evidence.event(label + " received base64", base64.b64encode(chunk).decode())
            if label == "stderr":
                continue
            lines = (self.buffers[label] + chunk).split(b"\n")
            self.buffers[label] = lines.pop()
            if len(self.buffers[label]) > 65536:
                raise ValueError("Observer line exceeded the capture bound.")
            for line in lines:
                if line.strip():
                    self.line(label, line)

    def wait_for(self, predicate, deadline, description):
        while True:
            if clock() > deadline:
                if not self.exited():
                    raise Rejected(f"Child was still running at the deadline for {description}.")
                raise TimeoutError(description)
            if predicate():
                return
            if self.exited() and not self.select.get_map():
                raise Rejected("Child exited before " + description)
            self.tick(deadline)

    def connect(self, path, deadline):
        while clock() < deadline and self.proc.poll() is None:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(min(.2, max(.001, deadline - clock())))
                sock.connect(str(path))
            except (FileNotFoundError, ConnectionRefusedError):
                sock.close()
                self.tick(deadline)
                continue
            self.qmp = sock
            peer = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            require(peer[:2] == (self.proc.pid, os.geteuid()), "QMP peer PID or UID disagrees.")
            self.evidence.event("QMP peer pid/uid/gid", peer)
            sock.setblocking(False)
            self.select.register(sock, selectors.EVENT_READ, "qmp")
            self.wait_for(lambda: self.greeting, deadline, "QMP greeting")
            return
        raise TimeoutError("Bound QMP socket was unavailable.")

    def command(self, name, deadline):
        self.request_id += 1
        packet = {"execute": name, "id": self.request_id}
        self.evidence.event("QMP sent", packet)
        self.qmp.sendall(encode(packet))
        self.wait_for(lambda: self.request_id in self.replies, deadline, name)
        response = self.replies.pop(self.request_id)
        require("return" in response, f"QMP {name} was rejected.")
        return response["return"]

    def send_serial(self, line):
        self.evidence.event("serial sent", line)
        # Each request is smaller than PIPE_BUF and this is the sole writer.
        fd = self.proc.stdin.fileno()
        os.set_blocking(fd, False)
        data = (line + "\n").encode("ascii")
        if os.write(fd, data) != len(data):
            raise OSError("Incomplete serial request.")


def qemu_args(cfg, env, tag):
    return [QEMU, "-name", "g2b-" + tag, "-uuid", tag, "-S", "-machine", "pc,accel=kvm",
            "-cpu", "host", "-smp", str(cfg["vcpus"]), "-m", str(int(cfg["ram_mib"])),
            "-nodefaults", "-no-user-config", "-nic", "none", "-display", "none",
            "-monitor", "none", "-parallel", "none", "-serial", "stdio",
            "-qmp", "unix:qmp.sock,server=on,wait=off",
            "-no-reboot", "-kernel", f"/proc/self/fd/{env['kernel_fd']}",
            "-initrd", f"/proc/self/fd/{env['initrd_fd']}",
            "-append", "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0"]


def force_stop(proc, pidfd, monitor, timeout):
    """Only address this direct child via the bound QMP stream or its process handle."""
    if proc.poll() is not None:
        return "already exited"
    deadline = clock() + timeout
    if monitor and monitor.identified:
        try:
            monitor.qmp.sendall(encode({"execute": "quit"}))
            proc.wait(timeout=timeout / 3)
            return "instance QMP quit"
        except (OSError, subprocess.TimeoutExpired):
            pass
    if pidfd is None:
        # The sole waiter owns this unreaped direct Popen child if pidfd_open failed.
        proc.kill()
    else:
        try:
            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=max(.001, deadline - clock()))
    return "direct-child kill"


def cleanup_grade(before, samples, after, evaluate):
    # Keep owner FDs, KVM handles, mapping and socket identities from each observation.
    # An FD number can name a different object at the two ends of the idle interval.
    grades = {name: evaluate(before, sample, after) for name, sample in samples.items()}
    statuses = {grade["status"] for grade in grades.values()}
    status = "insufficient evidence"
    if "fail" in statuses:
        status = "fail"
    elif statuses == {"pass"}:
        status = "pass"
    return {"status": status, "by_live_observation": grades}


def lifecycle(cfg, env, check_cancel):
    from bindings import child_setup
    from observe import evaluate_cleanup, heartbeat, snapshot
    from stop import record_target

    root, work, cgroup = (env[key] for key in ("root", "work", "cgroup"))
    grant_uuid = env.get("stop_grant_uuid")
    tag = grant_uuid or str(uuid.uuid4())
    evidence = Evidence(root, cfg["evidence_max_bytes"])
    print(f"Evidence directory: {root}", flush=True)
    rows = {key: "not run" for key in ("boot", "normal_shutdown", "reclamation")}
    result = {"uuid": tag, "verdicts": rows, "errors": []}
    proc = pidfd = monitor = before = None
    samples = {}
    exit_observed = None
    external_record = root / "external-stop.json"
    stage = "boot"
    start = None
    args = qemu_args(cfg, env, tag)
    try:
        sources = ["lifecycle.py", "bindings.py", "observe.py", "stop.py"]
        if grant_uuid:
            from stop_client import request
            sources.append("stop_client.py")
        evidence.save("run.json", {"bindings": cfg, "readbacks": env["preflight"], "uuid": tag,
                                  "argv": args, "utc": datetime.now(timezone.utc).isoformat(),
                                  "sources": {p: hashlib.sha256((HERE/p).read_bytes()).hexdigest()
                                              for p in sources}})
        require(len(os.fsencode(work / "qmp.sock")) < 108, "Bound QMP path exceeds Linux socket length.")
        require(hasattr(signal, "pidfd_send_signal") and hasattr(os, "pidfd_open"),
                "This target cannot supply a pidfd-scoped external stop.")
        outer_boot = uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip())
        pulse = heartbeat(cfg)
        evidence.event("before heartbeat", pulse)
        require(pulse["ok"], "Baseline heartbeat failed.")
        before = snapshot(cgroup, work, None)
        evidence.save("before.json", before)
        if not before["complete"]:
            raise Incomplete("Baseline control or resource observations were unavailable.")
        require(before["groups"] == {".": []} and not before["work_entries"]
                and not before["work_mounts"] and not before["work_unix_sockets"],
                "Baseline scope or work directory was occupied or unobservable.")
        check_cancel()
        driver_pid = os.getpid()
        if grant_uuid:
            reply = request(f"CLAIM {root.name} {tag}")
            evidence.event("external stop grant claim", reply)
            require(reply["ok"] and reply["status"] == "claimed" and reply.get("grant_uuid") == tag,
                    "The external stop grant was not claimed for this run.")
            check_cancel()
        start = clock()
        deadline = start + cfg["boot_timeout_s"]
        proc = subprocess.Popen(args, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, bufsize=0, start_new_session=True,
                                pass_fds=(env["kernel_fd"], env["initrd_fd"]),
                                preexec_fn=lambda: child_setup(cgroup, driver_pid),
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                                     "HOME": str(work), "TMPDIR": str(work)})
        pidfd = os.pidfd_open(proc.pid)
        target = record_target(root, work, cgroup, proc.pid, tag)
        if grant_uuid:
            reply = request(f"REGISTER {proc.pid}")
            evidence.event("external stop target registration", reply)
            require(reply["ok"] and reply["status"] == "registered",
                    "The external stop gate did not register the paused child.")
        monitor = Monitor(proc, cfg, cgroup, evidence, heartbeat, check_cancel)
        monitor.connect(work / "qmp.sock", deadline)
        monitor.command("qmp_capabilities", deadline)
        require(monitor.command("query-name", deadline).get("name") == "g2b-" + tag,
                "QMP instance name disagrees with the run identity.")
        monitor.identified = True
        kvm = monitor.command("query-kvm", deadline)
        require(kvm.get("enabled") is True and kvm.get("present") is True, "KVM is not active.")
        monitor.command("cont", deadline)
        monitor.wait_for(lambda: monitor.ready, deadline, "guest ready")
        monitor.nonce = secrets.token_hex(16)
        monitor.send_serial("CHALLENGE " + monitor.nonce)
        monitor.wait_for(lambda: monitor.reply is not None, deadline, "guest challenge reply")
        _, _, release, boot_id = monitor.reply
        require(release == cfg["kernel_release"] and uuid.UUID(boot_id) not in (outer_boot, uuid.UUID(int=0)),
                "Guest kernel release or independent boot identity disagrees.")
        result["ready_seconds"] = clock() - start
        live = samples["live.json"] = snapshot(cgroup, work, proc.pid)
        evidence.save("live.json", live)
        if not live["complete"] or not live["kvm_fds"]:
            raise Incomplete("Missing attributable live KVM FD or resource evidence.")
        require(live["members"][str(proc.pid)]["start_ticks"] == target["start_ticks"],
                "Live QEMU identity differs from the child-scoped stop target.")
        require(clock() <= deadline, "Boot verification exceeded its bound.")
        idle_start = clock()
        idle_end = idle_start + cfg["idle_s"]
        while clock() < idle_end:
            require(proc.poll() is None, "Child exited during idle sampling.")
            monitor.tick(idle_end)
        idle_end_sample = samples["idle-end.json"] = snapshot(cgroup, work, proc.pid)
        evidence.save("idle-end.json", idle_end_sample)
        if not idle_end_sample["complete"] or not idle_end_sample["kvm_fds"]:
            raise Incomplete("Idle-end QEMU ownership or resource observations were unavailable.")
        require(idle_end_sample["members"][str(proc.pid)]["start_ticks"] == target["start_ticks"],
                "Idle-end QEMU identity differs from the child-scoped stop target.")
        require(all(idle_end_sample[key] == live[key] for key in ("outer_boot_id", "work_id", "cgroup_id")),
                "Target identity changed across the idle interval.")
        result["idle_seconds"] = clock() - idle_start
        check_cancel()
        rows["boot"] = "pass"
        stage = "normal_shutdown"
        stop_start = clock()
        deadline = stop_start + cfg["stop_timeout_s"]
        monitor.poweroff_sent = True
        monitor.send_serial("POWEROFF " + monitor.nonce)
        monitor.wait_for(lambda: monitor.exited() and monitor.ack and monitor.shutdown is not None,
                         deadline, "guest poweroff acknowledgment, QMP shutdown and QEMU exit")
        exit_observed = monitor.exit_observed
        result["shutdown"] = monitor.shutdown
        result["stop_seconds"] = clock() - stop_start
        require(monitor.shutdown.get("guest") is True and monitor.shutdown.get("reason") == "guest-shutdown"
                and proc.returncode == 0 and not external_record.exists(),
                "Normal, unassisted guest-initiated shutdown was not observed.")
        rows[stage] = "pass"
    except (Exception, KeyboardInterrupt) as exc:
        if proc is None:
            rows[stage] = "blocked"
        else:
            rows[stage] = "insufficient evidence" if isinstance(exc, (OSError, ValueError, Incomplete)) else "fail"
        result["errors"].append(f"{stage}: {type(exc).__name__}: {exc}")
    finally:
        # Finish observing and sealing even after a cancelled or failed normal path.
        if proc is not None:
            try:
                if proc.poll() is None:
                    try:
                        stopping = samples["live-at-stop.json"] = snapshot(cgroup, work, proc.pid)
                        evidence.save("live-at-stop.json", stopping)
                    except Exception as exc:
                        result["errors"].append(f"Live capture at stop: {exc}")
                    result["external_stop"] = force_stop(proc, pidfd, monitor, cfg["stop_timeout_s"])
            except (OSError, subprocess.TimeoutExpired) as exc:
                result["errors"].append(f"Child-scoped stop: {exc}")
            result["returncode"] = proc.poll()
            if result["returncode"] is not None and exit_observed is None:
                exit_observed = monitor.exit_observed if monitor and monitor.exit_observed is not None else clock()
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()
        if monitor:
            monitor.close()
        if pidfd is not None:
            os.close(pidfd)
        try:
            cleanup_start = exit_observed if exit_observed is not None else clock()
            result["exit_observed_monotonic_s"] = exit_observed
            deadline = cleanup_start + cfg["cleanup_timeout_s"]
            after = snapshot(cgroup, work, None)
            outcome = {"status": "insufficient evidence", "reason": "Missing baseline or live capture."}
            if before is not None and samples:
                outcome = cleanup_grade(before, samples, after, evaluate_cleanup)
                if outcome["status"] != "pass":
                    evidence.save("after-first.json", after)
                    while clock() < deadline and outcome["status"] != "pass":
                        time.sleep(min(cfg["sample_interval_s"], max(0, deadline - clock())))
                        after = snapshot(cgroup, work, None)
                        outcome = cleanup_grade(before, samples, after, evaluate_cleanup)
            sampled = clock()
            evidence.save("after.json", after)
            rows["reclamation"] = outcome["status"] if proc is not None else "not run"
            result["cleanup"] = outcome
            result["cleanup_seconds"] = sampled - cleanup_start
            if rows["reclamation"] == "pass" and (exit_observed is None or sampled > deadline):
                rows["reclamation"] = "insufficient evidence"
                result["errors"].append("Resource release was first observed after the cleanup deadline.")
            pulse = heartbeat(cfg)
            evidence.event("after heartbeat", pulse)
            if not pulse["ok"] or (proc is not None and proc.poll() is None):
                rows["reclamation"] = "fail"
        except Exception as exc:
            rows["reclamation"] = "insufficient evidence"
            result["errors"].append(f"Closeout: {exc}")
        if external_record.exists() and rows["normal_shutdown"] == "pass":
            rows["normal_shutdown"] = "fail"
            result["errors"].append("External stop record prevents a normal shutdown verdict.")
        result["elapsed_seconds"] = None if start is None else clock() - start
        evidence.save("result.json", result)
        digest = evidence.seal()
        print(f"Evidence ZIP SHA-256: {digest}", flush=True)
    return 0 if not result["errors"] and all(v == "pass" for v in rows.values()) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings", required=True, type=Path)
    parser.add_argument("--run", action="store_true", help="Execute one bound child lifecycle on Reef.")
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    from bindings import load_bindings, prepare_run
    cfg = load_bindings(args.bindings)
    if not args.run:
        print("Binding file is complete. Target preflight and child lifecycle are pending.")
        return 0
    if sys.platform != "linux":
        raise ValueError("Active lifecycle requires the bound Linux Reef target.")
    os.umask(0o077)
    with cancellation() as check_cancel, prepare_run(cfg) as env:
        return lifecycle(cfg, env, check_cancel)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as error:
        print(f"G2-b stopped: {error}", file=sys.stderr)
        sys.exit(2)
