"""Observe one registered QEMU exit and request workload-only reclaim on outer Reef."""

from contextlib import ExitStack
from datetime import datetime, timezone
import errno
import fcntl
import importlib.util
import os
from pathlib import Path
import select
import stat
import threading
import time


INSTALLED = Path("/etc/reef-g2b/stop")
LEAF = Path("/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload")
WINDOW_NS = 10_000_000_000
PERIOD_NS = 100_000_000
CLOCK = time.monotonic_ns
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def require(ok, message):
    if not ok:
        raise ValueError(message)


def installed(name):
    # The coordinating wrapper checks the installed source hashes before arming.
    path = INSTALLED / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def utc():
    return datetime.now(timezone.utc).isoformat()


def identity(info):
    return [info.st_dev, info.st_ino]


def read_control(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
    with os.fdopen(fd, "r", encoding="ascii") as stream:
        return stream.read()


def memory_sample(leaf, expected):
    start = CLOCK()
    stamp = utc()
    gid = identity(os.fstat(leaf))
    require(gid == expected == identity(LEAF.lstat()), "Workload cgroup identity changed")
    current = int(read_control(leaf, "memory.current"))
    procs = list(map(int, read_control(leaf, "cgroup.procs").split()))
    threads = list(map(int, read_control(leaf, "cgroup.threads").split()))
    pids = int(read_control(leaf, "pids.current"))
    events = dict(line.split() for line in read_control(leaf, "cgroup.events").splitlines())
    descendants = sorted(name for name in os.listdir(leaf) if
                         stat.S_ISDIR(os.stat(name, dir_fd=leaf, follow_symlinks=False).st_mode))
    counters = {k: int(v) for k, v in
                (line.split() for line in read_control(leaf, "memory.stat").splitlines())}
    final = int(read_control(leaf, "memory.current"))
    return {"start_ns": start, "utc": stamp, "group_id": gid, "current_start": current,
            "current_end": final, "pids": pids, "procs": procs, "threads": threads,
            "populated": int(events["populated"]), "descendants": descendants,
            "stat": counters, "end_ns": CLOCK()}


def empty(sample):
    return not any(sample[k] for k in ("pids", "procs", "threads", "populated", "descendants"))


class ActiveReclaimObserver:
    """Arm before launch, supply the trusted driver PID, then collect after its exit."""

    def __init__(self, grant_uuid, expected_cgroup=(29, 12512)):
        self.grant_uuid = grant_uuid
        self.expected = list(expected_cgroup)
        self.leaf = None
        self.thread = None
        self.finished = threading.Event()
        self.record = {"grant_uuid": grant_uuid, "clock": "outer Reef CLOCK_MONOTONIC in ns",
                       "period_ns": PERIOD_NS, "window_ns": WINDOW_NS, "samples": [], "errors": [],
                       "write": {"attempts": 0}, "exit_clock": "poll(POLLIN) on registered QEMU pidfd"}

    def arm(self):
        require(self.leaf is None and os.geteuid() == 0, "Expected one privileged arm")
        self.gate = installed("stop_gate")
        self.target_checks = installed("stop_target")
        self.policy, self.state = self.gate.load_policy()
        require(self.policy["grant_uuid"] == self.grant_uuid and
                self.policy["cgroup"] == str(LEAF), "Unexpected grant or workload")
        require(not list(self.state.iterdir()), "Stop grant is occupied before launch")
        self.gate.protected(LEAF, directory=True)
        membership = Path("/proc/self/cgroup").read_text().splitlines()
        target_group = "0::/" + str(LEAF.relative_to("/sys/fs/cgroup"))
        require(any(line.startswith("0::") for line in membership) and
                all(line != target_group and not line.startswith(target_group + "/")
                    for line in membership), "Observer is inside the workload")
        self.leaf = os.open(LEAF, DIRECTORY)
        self.record["baseline"] = memory_sample(self.leaf, self.expected)
        require(empty(self.record["baseline"]), "Workload is occupied before launch")
        self.record["observer_membership"] = membership
        self.record["observer_pid"] = os.getpid()
        self.record["arm_ns"] = CLOCK()
        self.record["arm_utc"] = utc()
        return self.record["baseline"]

    def watch(self, driver_pid):
        require("arm_ns" in self.record and self.thread is None, "Observer must be armed once")
        self.record["driver_pid"] = driver_pid
        self.thread = threading.Thread(target=self._observe, name="g2b-pidfd-observer", daemon=True)
        self.thread.start()

    def _pin_registered(self, stack):
        checks = self.target_checks
        deadline = CLOCK() + 80_000_000_000
        while not (self.state / "target.json").exists():
            if self.finished.wait(.002) or CLOCK() >= deadline:
                raise ValueError("No registered target observed before driver completion or timeout")
        claim = self.gate.read_record(self.state / "claim.json")
        target = self.gate.read_record(self.state / "target.json")
        require(claim["grant_uuid"] == self.grant_uuid and
                claim["driver_pid"] == self.record["driver_pid"] and
                claim["boot_id"] == checks.BOOT_ID.read_text().strip(), "Unexpected claim identity")
        pid = target["process"]["pid"]
        fd, poller = checks.pin(stack, pid)
        run_fd, work = checks.locate_run(stack, claim["run"])
        actual = checks.process_view(pid, claim, work, registration=True)
        require(checks.same_record(target, checks.binding(actual, run_fd, work, fd)),
                "Live QEMU differs from protected target or pidfd identity")
        require(not poller.poll(0), "QEMU exited before observer pin")
        self.record["identity"] = {"claim": claim, "target": target, "verified_ns": CLOCK()}
        self.record["live"] = memory_sample(self.leaf, self.expected)
        require(pid in self.record["live"]["procs"], "Live QEMU missing from workload")
        return poller, claim, target

    def _write_once(self, directory, claim, target):
        write = self.record["write"]
        try:
            with ExitStack() as files:
                files.callback(os.close, directory)
                # Use the deployed stop gate's own lock. Its immutable registered target
                # already prevents another fixture launch through this single-use grant.
                state_fd = os.open(self.state, DIRECTORY)
                files.callback(os.close, state_fd)
                fcntl.flock(state_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                write["gate_lock_ns"] = CLOCK()
                policy, state = self.gate.load_policy()
                require(state == self.state and policy == self.policy and
                        claim == self.gate.read_record(state / "claim.json") and
                        target == self.gate.read_record(state / "target.json"),
                        "Protected run binding changed before reclaim")
                fd = os.open("memory.reclaim", os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                             dir_fd=directory)
                files.callback(os.close, fd)
                # PID exit can precede final kernel task accounting. Require actual emptiness.
                while True:
                    sample = memory_sample(directory, self.expected)
                    self.record["prewrite"] = sample
                    if empty(sample):
                        break
                    require(not sample["descendants"] and
                            set(sample["procs"]) <= {target["process"]["pid"]},
                            "Unexpected process or child cgroup after target exit")
                    require(CLOCK() < self.record["deadline_ns"], "Workload never became empty in time")
                    time.sleep(.002)
                amount = max(os.sysconf("SC_PAGE_SIZE"), sample["stat"]["file"])
                payload = str(amount).encode("ascii")
                write.update(requested_bytes=amount, payload_ascii=payload.decode(),
                             control=str(LEAF / "memory.reclaim"))
                require(CLOCK() < self.record["deadline_ns"], "Reclaim could not start within window")
                write["attempts"] = 1
                write["start_ns"] = CLOCK()
                try:
                    count = os.write(fd, payload)
                finally:
                    write["end_ns"] = CLOCK()
                write["bytes_written"] = count
                require(count == len(payload), "Partial memory.reclaim write")
        except OSError as exc:
            write.update(errno=exc.errno, error=str(exc))
            # EAGAIN can accompany a partial reclaim. Its measured effect is retained.
            if exc.errno != errno.EAGAIN or not write["attempts"]:
                self.record["errors"].append("reclaim: " + repr(exc))
        except Exception as exc:
            write["error"] = repr(exc)
            self.record["errors"].append("reclaim: " + repr(exc))
        finally:
            write["worker_finished_ns"] = CLOCK()

    def _observe(self):
        try:
            with ExitStack() as files:
                poller, claim, target = self._pin_registered(files)
                events = poller.poll(95_000)
                t0 = CLOCK()
                require(len(events) == 1 and events[0][1] & select.POLLIN,
                        "No exit readiness on the pinned QEMU pidfd")
                self.record.update(exit_observed_ns=t0, exit_utc=utc(), pidfd_revents=events[0][1],
                                   deadline_ns=t0 + WINDOW_NS)
                # Capture the pre-write charge and the elapsed time for this read.
                self.record["exit_sample"] = memory_sample(self.leaf, self.expected)
                worker = threading.Thread(target=self._write_once, args=(os.dup(self.leaf), claim, target),
                                          name="g2b-single-reclaim-write", daemon=True)
                worker.start()
                sample_at = t0
                while sample_at <= t0 + WINDOW_NS + PERIOD_NS:
                    left = sample_at - CLOCK()
                    if left > 0:
                        time.sleep(left / 1_000_000_000)
                    self.record["samples"].append(memory_sample(self.leaf, self.expected))
                    sample_at += PERIOD_NS
                worker.join(4)
                if worker.is_alive():
                    self.record["errors"].append("Reclaim syscall completion was not observed by closeout")
        except Exception as exc:
            self.record["errors"].append("observer: " + repr(exc))
        finally:
            self.record["observer_finished_ns"] = CLOCK()

    def finish(self):
        self.finished.set()
        if self.thread is not None:
            self.thread.join(16)
            if self.thread.is_alive():
                self.record["errors"].append("Observer did not finish within its closeout bound")
                return self.record
        if self.leaf is not None:
            os.close(self.leaf)
            self.leaf = None
        return self.record

    close = finish
