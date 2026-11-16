"""Read-only memory observation on Reef. Start with both launch waiters still held."""
import json
import math
import os
from pathlib import Path
import re
import select
import subprocess
import threading
from uuid import UUID

from cpu_measure import NOW, PERIOD, ROOT, Trace
from healthy_capacity import group_path, leaf_path


PROC = Path("/proc")
NS = 1_000_000_000
FIELDS = ("memory.events.local", "memory.events", "memory.current", "memory.peak",
          "memory.max", "memory.high", "memory.swap.current", "memory.swap.max",
          "memory.stat", "cgroup.procs", "cgroup.threads", "cgroup.events", "cgroup.type",
          "memory.oom.group", "memory.min", "memory.low", "cpu.max", "cpu.max.burst", "pids.max")
# journalctl also emits __MONOTONIC_TIMESTAMP for journal ingestion. Kernel
# source time is a separate value: journald-kmsg can emit the same source
# microseconds under both BOOTTIME and the legacy MONOTONIC field name.
JOURNAL_FIELDS = ("MESSAGE,_BOOT_ID,_SOURCE_BOOTTIME_TIMESTAMP,_SOURCE_MONOTONIC_TIMESTAMP,"
                  "_TRANSPORT,_PID,_UID,_COMM,_SYSTEMD_UNIT,_SYSTEMD_CGROUP,"
                  "SYSLOG_IDENTIFIER,MESSAGE_ID,UNIT,OBJECT_SYSTEMD_UNIT,_KERNEL_SUBSYSTEM")


def raw_read(path, maximum=131072):
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError(f"Interface exceeds capture bound: {path.name}")
    return raw.decode("ascii")


def identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


def group_read(path, leaf=False):
    row = {"path": str(path), "start_ns": NOW(), "raw": {}, "errors": {},
           "device": None, "inode": None, "device_after": None, "inode_after": None}
    try:
        row["device"], row["inode"] = identity(path)
        if leaf:
            row["children"] = sorted(child.name for child in path.iterdir() if child.is_dir())
        for name in FIELDS:
            try:
                row["raw"][name] = raw_read(path / name)
            except OSError as error:
                row["raw"][name] = None
                row["errors"][name] = error.errno
        row["device_after"], row["inode_after"] = identity(path)
    except OSError as error:
        row["errors"]["directory"] = error.errno
    row["end_ns"] = NOW()
    return row


def host_read():
    row = {"start_ns": NOW(), "raw": {}, "errors": {}}
    for name in ("meminfo", "pressure/memory", "vmstat_oom_kill"):
        try:
            if name == "vmstat_oom_kill":
                vmstat = dict(line.split() for line in raw_read(PROC / "vmstat").splitlines())
                row["raw"][name] = vmstat["oom_kill"]
            else:
                row["raw"][name] = raw_read(PROC / name)
        except (OSError, KeyError) as error:
            row["raw"][name] = None
            row["errors"][name] = str(error)
    row["end_ns"] = NOW()
    return row


def journal_rows(boot, matches, *, cursor=None):
    """Bound records and read time even when journalctl produces unexpected output."""
    argv = ["/usr/bin/journalctl", "--no-pager", "--all", "--boot=" + boot, "--output=json",
            "--output-fields=" + JOURNAL_FIELDS]
    argv += ["--cursor=" + cursor] if cursor is not None else ["--lines=1"]
    child = subprocess.Popen(argv + matches, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    deadline = NOW() + 4 * NS
    buf = bytearray()
    try:
        with child.stdout:
            fd = child.stdout.fileno()
            while NOW() < deadline:
                if not select.select([fd], [], [], max(0, deadline - NOW()) / NS)[0]:
                    break
                block = os.read(fd, 65536)
                if not block:
                    if buf or child.wait(timeout=1):
                        raise ValueError("Incomplete journal record or unsuccessful journalctl exit")
                    return
                buf.extend(block)
                while (end := buf.find(b"\n")) >= 0:
                    if end > 131072:
                        raise ValueError("Journal record exceeded capture bound")
                    row = json.loads(buf[:end])
                    del buf[:end + 1]
                    if (row.get("_BOOT_ID") != boot or not row.get("__CURSOR") or
                            not str(row.get("__MONOTONIC_TIMESTAMP", "")).isdigit()):
                        raise ValueError("Journal record lacks bound boot, time or cursor")
                    yield row
                if len(buf) > 131072:
                    raise ValueError("Unterminated journal record exceeded capture bound")
        raise TimeoutError("Boot-scoped journal capture timed out")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)


class Journal:
    """Inclusive bookmarks detect lost cursors. Only named services and the kernel are read."""

    def __init__(self, path, boot, trial, units, budget, live_guard=None):
        self.path, self.boot, self.trial, self.budget = path, boot, trial, budget
        self.live_guard = live_guard
        self.units = sorted(set(units) | {"systemd-oomd.service", "systemd-journald.service"})
        self.matches = ["_TRANSPORT=kernel"]
        for unit in self.units:
            if not re.fullmatch(r"[A-Za-z0-9@_.:-]+\.service", unit):
                raise ValueError("Expected bound systemd service names")
            self.matches += ["+", "_SYSTEMD_UNIT=" + unit, "+", "_PID=1", "UNIT=" + unit,
                             "+", "_PID=1", "OBJECT_SYSTEMD_UNIT=" + unit]
        self.error = None
        self.count = 0
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, name="memory-journal", daemon=True)

    def start(self):
        self.stream = self.path.open("xb")
        self.trace = Trace(self.stream, self.budget)
        try:
            before = NOW()
            kernel, = journal_rows(self.boot, ["_TRANSPORT=kernel"])
            anchor, = journal_rows(self.boot, self.matches)
            self.cursor = anchor["__CURSOR"]
            self.trace.write("begin", trial=self.trial, boot=self.boot, cursor=self.cursor,
                             units=self.units, kernel_cursor=kernel["__CURSOR"], matches=self.matches,
                             start_ns=before, end_ns=NOW())
            self._capture()  # Verify the inclusive seek before admitting exec.
            self.thread.start()
        except BaseException:
            self.stream.close()
            raise

    def _capture(self):
        rows = journal_rows(self.boot, self.matches, cursor=self.cursor)
        try:
            first = next(rows, None)
            if first is None or first["__CURSOR"] != self.cursor:
                raise ValueError("Bound journal cursor disappeared or moved")
            for record in rows:
                self.trace.write("entry", raw=record)
                if self.live_guard is not None:
                    self.live_guard.journal(record)
                self.cursor = record["__CURSOR"]
                self.count += 1
        finally:
            rows.close()

    def _run(self):
        try:
            while not self.stopping.wait(1):
                self._capture()
        except Exception as error:
            self.error = error

    def stop(self):
        self.stopping.set()
        self.thread.join(7)
        if self.thread.is_alive():
            raise TimeoutError("Journal observer did not stop")
        try:
            if self.error is not None:
                raise RuntimeError("Journal observation failed") from self.error
            before = NOW()
            self._capture()
            self.trace.write("end", boot=self.boot, trial=self.trial, end_cursor=self.cursor,
                             count=self.count, start_ns=before, end_ns=NOW())
        finally:
            self.stream.close()


def validate_waiters(sample, paths, pids, ancestors):
    for row in [*sample["groups"].values(), *sample["ancestors"]]:
        if (row["device"] is None or (row["device"], row["inode"]) !=
                (row["device_after"], row["inode_after"])):
            raise ValueError("Cgroup identity changed during the pre-exec read")
        if Path(row["path"]) != ROOT and any(row["raw"].get(k) is None for k in FIELDS[:11]):
            raise ValueError("Missing pre-exec memory or membership interface")
    if (set(ancestors) != {Path(row["path"]) for row in sample["ancestors"]} or
            sample["host"]["errors"] or "MemAvailable:" not in sample["host"]["raw"]["meminfo"]):
        raise ValueError("Missing ancestor or Reef memory observation")
    for role in ("a", "b"):
        row = sample["groups"][role]
        if (row["path"] != str(paths[role]) or row["children"] or
                row["raw"]["cgroup.procs"].split() != [str(pids[role])] or
                row["raw"]["cgroup.type"].strip() != "domain"):
            raise ValueError("A launch waiter is not alone in its registered domain leaf")


class MemoryCollector:
    """Use a fresh evidence directory. start() returns only after observers are armed."""

    def __init__(self, evidence_dir, trial, leaves, pids, *, memory_budget, journal_budget,
                 extra_units=(), live_guard=None):
        self.live_guard = live_guard
        self.trial = UUID(str(trial)).hex
        self.directory = Path(evidence_dir)
        if set(leaves) != {"a", "b"} or set(pids) != set(leaves):
            raise ValueError("Expected a pair of registered leaves and waiter PIDs")
        self.paths = {role: leaf_path(path) for role, path in leaves.items()}
        self.pids = dict(pids)
        self.paths["supervisor"] = group_path("self")
        for role in ("a", "b"):
            if (self.paths[role].name != f"reef-g2c-{self.trial}-{role}.service" or
                    type(pids[role]) is not int or pids[role] < 2 or
                    group_path(pids[role]) != self.paths[role]):
                raise ValueError("Waiter process and trial-scoped cgroup mismatch")
        if (len(set(self.paths.values())) != 3 or self.paths["supervisor"].parent !=
                self.paths["a"].parent or min(memory_budget, journal_budget) <= 0):
            raise ValueError("Require a separate supervisor and positive evidence budgets")
        self.parents = sorted({parent for path in self.paths.values() for parent in path.parents
                               if parent.is_relative_to(ROOT)})
        self.identities = {path: identity(path) for path in [*self.paths.values(), *self.parents]}
        self.boot = UUID(raw_read(PROC / "sys/kernel/random/boot_id").strip()).hex
        self.journal = Journal(self.directory / "kernel-events.jsonl", self.boot, self.trial,
                               [p.name for p in self.paths.values()] + list(extra_units), journal_budget, live_guard)
        self.budget = memory_budget
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.modes = set()
        self.error = None
        self.thread = threading.Thread(target=self._run, name="memory-cgroup-sampler", daemon=True)

    def start(self):
        self.stream = (self.directory / "memory.jsonl").open("xb")
        self.trace = Trace(self.stream, self.budget)
        journal_started = False
        self.events = None
        try:
            self.journal.start()
            journal_started = True
            self.events = (self.paths["a"] / "memory.events.local").open("rb", buffering=0)
            self.poll = select.poll()
            self.poll.register(self.events, select.POLLPRI | select.POLLERR)
            event_stat = os.fstat(self.events.fileno())
            a_identity = self.identities[self.paths["a"]]
            if ((event_stat.st_dev, event_stat.st_ino) != identity(self.paths["a"] / "memory.events.local")
                    or identity(self.paths["a"]) != a_identity):
                raise ValueError("A event descriptor does not match the registered leaf")
            self.event_identity = {"group_device": a_identity[0], "group_inode": a_identity[1],
                                   "event_file_device": event_stat.st_dev, "event_file_inode": event_stat.st_ino}
            self.trace.write("begin", boot=self.boot, trial=self.trial, root=str(ROOT),
                             leaves={r: str(self.paths[r]) for r in ("a", "b")}, pids=self.pids,
                             supervisor=str(self.paths["supervisor"]), ancestors=list(map(str, self.parents)),
                             observer_pid=os.getpid(), **self.event_identity)
            initial = self._sample("pre_exec", notification=self._event_read())
            validate_waiters(initial, self.paths, self.pids, self.parents)
            self.thread.start()
        except BaseException:
            if self.events:
                self.events.close()
            self.stream.close()
            if journal_started:
                self.journal.stop()
            raise

    def _event_read(self):
        before = NOW()
        self.events.seek(0)
        raw = self.events.read(4097)
        if not raw or len(raw) > 4096:
            raise ValueError("Unreadable or oversized A-local counter notification")
        return {"start_ns": before, "end_ns": NOW(), "raw": raw.decode("ascii"), **self.event_identity}

    def _sample(self, reason, label=None, **extra):
        with self.lock:
            start = NOW()
            groups = {role: group_read(path, leaf=role in ("a", "b")) for role, path in self.paths.items()}
            parents = [group_read(path) for path in self.parents]
            sample = dict(reason=reason, label=label, start_ns=start, groups=groups,
                          ancestors=parents, host=host_read(), end_ns=NOW(), **extra)
            self.trace.write("sample", **sample)
            if self.live_guard is not None:
                self.live_guard.sample(sample)
            for group in [*groups.values(), *parents]:
                expected = self.identities[Path(group["path"])]
                for pair in [(group["device"], group["inode"]), (group["device_after"], group["inode_after"])]:
                    if pair[0] is not None and pair != expected:
                        raise ValueError("Cgroup replaced during observation: " + group["path"])
            return sample

    def _run(self):
        due = NOW()
        try:
            while not self.stopping.is_set():
                events = self.poll.poll(max(0, math.ceil((due - NOW()) / 1_000_000)))
                for fd, flags in events:
                    try:
                        counters = self._event_read()
                    except (ValueError, OSError) as error:
                        if self.paths["a"].exists():
                            raise
                        counters = {"raw": None, "error": str(error), "end_ns": NOW(), **self.event_identity}
                    self._sample("local_event", notification=counters, poll_flags=flags)
                    if not self.paths["a"].exists() or flags & (select.POLLHUP | select.POLLNVAL):
                        self.poll.unregister(fd)
                        if self.paths["a"].exists():
                            raise ValueError("A-local event watcher lost on a present cgroup")
                if NOW() >= due:
                    self._sample("periodic", due_ns=due)
                    due += (1 + max(0, NOW() - due) // PERIOD) * PERIOD
                self._check_journal()
        except Exception as error:
            self.error = error

    def _check_journal(self):
        if self.journal.error is not None:
            raise RuntimeError("Kernel or service journal observation failed") from self.journal.error

    def check(self):
        self._check_journal()
        if self.error is not None:
            raise RuntimeError("Cgroup observation failed") from self.error
        if not self.thread.is_alive() and not self.stopping.is_set():
            raise RuntimeError("Cgroup observer is not running")

    def boundary(self, label):
        self.check()
        if not re.fullmatch(r"[a-z0-9-]{1,48}", label):
            raise ValueError("Invalid phase label")
        return self._sample("boundary", label)

    def hold_endpoints(self, mode, ack_ns, *, guard=None):
        """Call on the verified hold ACK. Release only after this returns."""
        self.check()
        if mode not in ("low", "high") or mode in self.modes or not 0 < ack_ns <= NOW():
            raise ValueError("Repeated or invalid hold acknowledgment")
        self.modes.add(mode)
        due = ack_ns + 2 * NS
        endpoints = []
        for suffix in ("first", "last"):
            while (remaining := due - NOW()) > 0:
                if guard is not None:
                    guard()
                if self.stopping.wait(min(0.1, remaining / NS)):
                    raise RuntimeError("Observer stopped during hold")
                self.check()
            if guard is not None:
                guard()
            row = self._sample("endpoint", f"{mode}-hold-{suffix}", target_ns=due, ack_ns=ack_ns)
            endpoints.append(row)
            due = row["end_ns"] + 3 * NS
        return endpoints

    def stop(self):
        """After closeout, finish the journal interval and preserve both tails."""
        self.stopping.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise TimeoutError("Cgroup observer did not stop")
        try:
            try:
                self._sample("closeout")
            finally:
                self.journal.stop()
            self.check()
            self.trace.write("end", trial=self.trial, boot=self.boot)
        finally:
            self.events.close()
            self.stream.close()
