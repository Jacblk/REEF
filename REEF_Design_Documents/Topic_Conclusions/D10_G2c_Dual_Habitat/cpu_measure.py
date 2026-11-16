"""Collect CPU and B evidence outside the two workload cgroups on Reef."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

PERIOD = 250_000_000
B_DEADLINE = 500_000_000
MAX_GAP = 750_000_000
OFFSETS = (2, 7, 12, 17)
ROOT = Path("/sys/fs/cgroup")
NOW = time.monotonic_ns


class Trace:
    def __init__(self, stream, budget):
        self.stream = stream
        self.budget = budget

    def write(self, event, **fields):
        wall = datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds")
        raw = (json.dumps({"event": event, "new_york": wall, "monotonic_ns": NOW(), **fields},
                          separators=(",", ":")) + "\n").encode("ascii")
        if self.stream.tell() + len(raw) > self.budget:
            raise ValueError("Raw evidence budget exhausted")
        self.stream.write(raw)
        self.stream.flush()


def group_read(path, pid=None):
    before = NOW()
    raw = (path / "cpu.stat").read_text()
    after = NOW()
    stat = path.stat()
    row = {"path": str(path), "device": stat.st_dev, "inode": stat.st_ino,
           "start_ns": before, "end_ns": after, "stat": raw}
    for key in ("cpu.max", "cpu.max.burst", "cpuset.cpus.effective"):
        file = path / key
        row[key] = file.read_text().strip() if file.exists() else None
    if pid is not None:
        row["expected_pid"] = pid
        row["procs"] = (path / "cgroup.procs").read_text()
        row["threads"] = (path / "cgroup.threads").read_text()
        # Read scheduling policies directly on each live QEMU thread. New or
        # disappearing threads produce an incomplete sample rather than a guess.
        row["policies"] = {tid: os.sched_getscheduler(int(tid))
                           for tid in row["threads"].split()}
        placement_start = NOW()
        chain = []
        for directory in (path, *(p for p in path.parents if p.is_relative_to(ROOT))):
            cpuset_file = directory / "cpuset.cpus.effective"
            try:
                raw = cpuset_file.read_text()
            except FileNotFoundError:
                raw = None
            chain.append({"path": str(cpuset_file), "raw": raw})
        masks = {tid: sorted(os.sched_getaffinity(int(tid))) for tid in row["threads"].split()}
        after_threads = (path / "cgroup.threads").read_text()
        after_stat = path.stat()
        row["placement"] = {"start_ns": placement_start, "end_ns": NOW(),
                            "thread_source": "sched_getaffinity", "by_tid": masks,
                            "cpuset_chain": chain, "threads_after": after_threads,
                            "device_after": after_stat.st_dev, "inode_after": after_stat.st_ino}
    return row


class CPUCollector:
    def __init__(self, evidence_dir, leaves, pids):
        self.output = Path(evidence_dir) / "cpu.jsonl"
        self.leaves = {role: Path(path).resolve() for role, path in leaves.items()}
        self.pids = dict(pids)
        if set(leaves) != {"a", "b"} or set(pids) != set(leaves):
            raise ValueError("Two role-bound leaves and PIDs required")
        parents = set()
        for path in self.leaves.values():
            if not path.is_relative_to(ROOT) or path == ROOT:
                raise ValueError("Leaf is outside the cgroup mount")
            parents.update(parent for parent in path.parents if parent.is_relative_to(ROOT))
        self.ancestors = sorted(parents)
        self.condition = threading.Condition()
        self.queue = []
        self.armed = set()
        self.stopping = False
        self.error = None
        self.thread = threading.Thread(target=self._run, name="cpu-cgroup-sampler", daemon=True)

    def start(self):
        self.thread.start()

    def check(self):
        if self.error is not None:
            raise RuntimeError("CPU sampler failed: " + str(self.error)) from self.error
        if self.thread.ident and not self.thread.is_alive() and not self.stopping:
            raise RuntimeError("CPU sampler exited early")

    def arm(self, mode, ack_ns):
        self.check()
        with self.condition:
            if mode not in ("low", "busy") or mode in self.armed or not 0 < ack_ns <= NOW():
                raise ValueError("Unbound mode, repeated mode or invalid acknowledgment")
            self.armed.add(mode)
            self.queue.extend((ack_ns + offset * 1_000_000_000, mode, offset, ack_ns) for offset in OFFSETS)
            self.queue.sort()
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify()
        self.thread.join(2)
        if self.thread.is_alive():
            raise TimeoutError("CPU sampler did not stop")
        self.check()

    def _run(self):
        try:
            with self.output.open("xb") as stream:
                trace = Trace(stream, 8 * 1024 * 1024)
                trace.write("begin", pid=os.getpid(), tid=threading.get_native_id(),
                            sampler_cgroup=Path("/proc/thread-self/cgroup").read_text(),
                            leaves={role: str(path) for role, path in self.leaves.items()},
                            pids=self.pids, ancestors=[str(p) for p in self.ancestors])
                next_background = NOW()
                while True:
                    with self.condition:
                        if self.stopping:
                            return
                        current = NOW()
                        if self.queue and self.queue[0][0] <= current:
                            endpoint = self.queue.pop(0)
                        elif next_background <= current:
                            endpoint = None
                        else:
                            due = min(next_background, self.queue[0][0]) if self.queue else next_background
                            self.condition.wait((due - current) / 1e9)
                            continue
                    if endpoint:
                        due, mode, offset, ack = endpoint
                        trace.write("endpoint", target_ns=due, mode=mode, offset=offset,
                                    ack_ns=ack, a=group_read(self.leaves["a"], self.pids["a"]))
                        continue
                    roles = {role: group_read(path, self.pids[role]) for role, path in self.leaves.items()}
                    parents = [group_read(path) for path in self.ancestors]
                    trace.write("background", due_ns=next_background, leaves=roles, ancestors=parents)
                    next_background += PERIOD
                    while next_background <= NOW():
                        next_background += PERIOD
        except Exception as error:
            self.error = error


class BObserver:
    def __init__(self, evidence_dir, work, trial, boot):
        self.path = Path(evidence_dir) / "b-work.jsonl"
        self.work = work
        self.trial = trial
        self.boot = boot
        self.error = None
        self.first_work_ns = None
        self.final = None
        self.finishing = threading.Event()
        self.aborting = threading.Event()
        self.thread = threading.Thread(target=self._run, name="cpu-peer-observer", daemon=True)

    def start(self):
        self.thread.start()

    def check(self):
        if self.error is not None:
            raise RuntimeError("B observer failed: " + str(self.error)) from self.error
        if self.thread.ident and not self.thread.is_alive() and self.final is None and not self.aborting.is_set():
            raise RuntimeError("B observer exited early")

    def finish(self):
        self.finishing.set()
        self.thread.join(2)
        self.check()
        if self.final is None:
            raise TimeoutError("Missing final B state")
        return self.final

    def abort(self):
        self.aborting.set()
        self.thread.join(2)

    def _run(self):
        try:
            with self.path.open("xb") as stream:
                trace = Trace(stream, 8 * 1024 * 1024)
                try:
                    self._exchange(trace)
                except Exception as error:
                    trace.write("failure", reason=repr(error))
                    raise
        except Exception as error:
            self.error = error

    def _exchange(self, trace):
        trial = self.trial
        boot = self.boot
        if trial == boot or not trial.int or not boot.int:
            raise ValueError("B must have distinct valid trial and boot IDs")
        seed = secrets.token_bytes(32)
        digest = hashlib.sha256(b"REEF-G2C-B/v1\0" + trial.bytes + boot.bytes + seed).digest()
        trace.write("begin", trial=trial.hex, boot=boot.hex, seed=seed.hex(), pid=os.getpid(),
                    tid=threading.get_native_id())
        last = None
        nonces = set()
        count = 0
        while not self.aborting.is_set():
            if last is not None and self.aborting.wait(max(0, last + PERIOD - NOW()) / 1e9):
                return
            op = "I" if last is None else "R" if self.finishing.is_set() else "W"
            nonce = secrets.token_bytes(16)
            if nonce in nonces:
                raise ValueError("Repeated work nonce")
            nonces.add(nonce)
            if op == "W":
                count += 1
                digest = hashlib.sha256(digest + count.to_bytes(8, "big") + nonce).digest()
            index = count if op == "W" else 0
            payload = seed if op == "I" else bytes(32)
            cmd = f"{op} {trial.hex} {boot.hex} {index:016x} {nonce.hex()} {payload.hex()}\n".encode()
            expect = f"OK {op} {trial.hex} {boot.hex} {count:016x} {nonce.hex()} {count} {digest.hex()}\n".encode()
            trace.write("intent", frame_hex=cmd.hex())
            self.work.settimeout(B_DEADLINE / 1e9)
            start = NOW()
            self.work.sendall(cmd)
            sent = NOW()
            trace.write("tx", start_ns=start, end_ns=sent, raw_hex=cmd.hex())
            if last is not None and start - last > MAX_GAP:
                raise ValueError("B consecutive start gap exceeded")
            last = start
            received = bytearray()
            while received != expect:
                remaining = (start + B_DEADLINE - NOW()) / 1e9
                if remaining <= 0:
                    raise TimeoutError("B reply deadline expired")
                self.work.settimeout(remaining)
                raw = self.work.recv(512)
                end = NOW()
                trace.write("rx", end_ns=end, raw_hex=raw.hex())
                received.extend(raw)
                if not raw or not expect.startswith(received) or end - start > B_DEADLINE:
                    raise ValueError("Wrong, missing or late B reply")
            if op == "W" and self.first_work_ns is None:
                self.first_work_ns = start
            if op == "R":
                self.final = {"trial": trial.hex, "boot": boot.hex, "count": count, "digest": digest.hex(),
                              "final_state": expect[5:-1].decode("ascii"),
                              "start_ns": start, "end_ns": end}
                trace.write("complete", **self.final)
                return
