"""Stop escalation on the first observed scope, memory or coverage violation."""
from pathlib import PurePosixPath
import re
import threading
import time

from cpu_grade import Missing, Violation, need
from memory_grade import EVENT_KEYS, GAP, MIB, file_values, keyed, number, require_bound, stamped


class LiveSafety:
    def __init__(self, role, pids, leaves):
        need(role in ("reference", "enforcement"), "Unknown live memory branch")
        self.role = role
        self.pids = dict(pids)
        root = PurePosixPath("/sys/fs/cgroup")
        a_leaf = PurePosixPath(str(leaves["a"]))
        self.a_path = "/" + str(a_leaf.relative_to(root))
        self.ancestors = {str(p) for p in a_leaf.parents if p.is_relative_to(root)}
        self.phase = {r + "_pid": pids[r] for r in ("a", "b")}
        self.lock = threading.Lock()
        self.failure = None
        self.first_host = self.last_host = None
        self.original_events = {}
        self.previous_events = {}
        self.periodic_start = None
        self.high_started = self.high_done = self.closing = False
        self.a_victim = False
        self.a_local_kill = False
        self.correlation_due = None

    def sample(self, row):
        self._observe(self._sample, row)

    def journal(self, row):
        self._observe(self._journal, row)

    def _observe(self, inspect, row):
        # Retain raw observations after the first failure through scoped closeout.
        with self.lock:
            if self.failure is None:
                try:
                    inspect(row)
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    self.failure = exc

    def check(self, now_ns=None):
        with self.lock:
            when = time.monotonic_ns() if now_ns is None else now_ns
            if self.failure is None:
                if self.periodic_start is not None and when - self.periodic_start > GAP:
                    self.failure = Missing("Independent memory sampler exceeded its 500 ms coverage bound")
                elif self.correlation_due is not None and when > self.correlation_due:
                    self.failure = Missing("A Reef OOM or missing A could not be linked to A's registered leaf")
            if self.failure is not None:
                raise self.failure

    def _sample(self, row):
        start, end = stamped(row)
        if self.periodic_start is not None:
            need(end - self.periodic_start <= GAP, "Independent periodic memory coverage lost")
        if row["reason"] in ("pre_exec", "periodic"):
            self.periodic_start = start
        host = row["host"]
        need(not host["errors"], "Reef memory observation is incomplete")
        host_kills = number(host["raw"]["vmstat_oom_kill"])
        if self.first_host is None:
            self.first_host = host_kills
        need(self.last_host is None or host_kills >= self.last_host, "Reef OOM counter reset")
        self.last_host = host_kills
        candidate = self.high_started and self.role == "enforcement"
        host_delta = host_kills - self.first_host
        require_bound(host_delta <= int(candidate), "Unexpected Reef-wide OOM kill")
        parents = {g["path"]:g for g in row["ancestors"]}
        need(set(row["groups"]) == {"a","b","supervisor"} and set(parents) == self.ancestors
             and len(parents) == len(row["ancestors"]), "Incomplete registered observation scopes")
        groups = {**row["groups"], **parents}
        a_disappeared = False
        for scope, group in groups.items():
            if scope == "/sys/fs/cgroup":
                continue
            raw = group["raw"]
            if scope in self.pids:
                absent = group["inode"] is None or not (raw.get("cgroup.procs") or "").split()
                if absent:
                    if self.closing:
                        continue
                    need(candidate and scope == "a", f"Lost {scope} before orderly closeout")
                    a_disappeared = True
                    # A can disappear between proc, cgroup and event reads. Use the
                    # registered FD and the host counter while final replay checks the pidfd.
                    if raw.get("memory.events.local") is None:
                        continue
                if not absent:
                    cap = 208*MIB if self.role == "enforcement" and scope == "a" else 512*MIB
                    file_values(group, scope, self.phase, cap, False)
                    if scope == "a" and not self.high_started:
                        require_bound(number(raw["memory.peak"]) <= 200*MIB, "A exceeded the boot/low ceiling")
            values = keyed(raw["memory.events.local"])
            self._events(scope, values, candidate, a_disappeared or host_delta == 1)
        notice = row.get("notification")
        if notice and notice.get("raw") is not None:
            # The FD read precedes the group's path read in this sample. Use it
            # to retain evidence for a dying leaf, without reversing counter order.
            counts = keyed(notice["raw"])
            if candidate and counts["oom_kill"] == 1:
                self.a_local_kill = True
        # Host, leaf and journal records are not atomic. Allow one coverage bound
        # for a single potential A kill; an unrelated or second kill aborts.
        if host_delta or a_disappeared or self.a_local_kill or self.a_victim:
            correlated = host_delta == 1 and (self.a_local_kill or self.a_victim)
            if correlated:
                self.correlation_due = None
            elif self.correlation_due is None:
                self.correlation_due = end + GAP
            else:
                need(end <= self.correlation_due, "Uncorroborated Reef OOM or A exit")
        if row["reason"] == "boundary":
            if row["label"] == "pre-challenge":
                self.high_started = True
            elif row["label"] == "high-complete":
                self.high_done = True
            elif row["label"] == "after-recovery":
                self.closing = True

    def _events(self, scope, values, candidate, possible_exit):
        events = tuple(values[k] for k in EVENT_KEYS)
        original = self.original_events.setdefault(scope, events)
        previous = self.previous_events.get(scope, original)
        need(all(v >= old for v,old in zip(events,previous)), f"{scope} local counter reset")
        if scope in self.pids:
            need(not any(original), f"Prior limit events in fresh {scope}")
        delta = dict(zip(EVENT_KEYS, (v-old for v,old in zip(events,original))))
        if scope != "a" or not candidate:
            require_bound(not any(delta.values()), f"Unexpected {scope} local memory events {delta}")
        else:
            require_bound(delta["high"] == 0 and delta["oom_kill"] <= 1,
                          f"Unexpected A limit or multiple A victims {delta}")
            if self.high_done and not (self.a_local_kill or self.a_victim or possible_exit):
                require_bound(events == previous, "New A-local limit event after demand")
            self.a_local_kill |= delta["oom_kill"] == 1
        self.previous_events[scope] = events

    def _journal(self, row):
        msg = row.get("MESSAGE", "")
        if row.get("_SYSTEMD_UNIT") == "systemd-journald.service" and re.search(
                r"\b(?:suppressed|missed|dropped)\b", msg, re.I):
            raise Missing("Journal reported lost observations")
        if row.get("_SYSTEMD_UNIT") == "systemd-oomd.service" and re.search(r"\bkill(?:ed|ing)\b", msg, re.I):
            raise Violation("Userspace OOM intervention")
        if row.get("_TRANSPORT") != "kernel":
            return
        candidate = self.high_started and self.role == "enforcement"
        if "oom-kill:" in msg:
            fields = dict(re.findall(r"(\w+)=([^,\s]+)", msg))
            require_bound(candidate and not self.a_victim and fields.get("constraint") == "CONSTRAINT_MEMCG"
                          and fields.get("oom_memcg") == fields.get("task_memcg") == self.a_path
                          and fields.get("pid") == str(self.pids["a"]), "Unexpected kernel OOM scope or victim")
            self.a_victim = True
        if re.search(r"\b(?:Out of memory|Memory cgroup out of memory): Killed process", msg, re.I):
            victim = re.search(r"Killed process (\d+)", msg, re.I)
            require_bound(candidate and "memory cgroup out of memory:" in msg.lower() and victim
                          and int(victim[1]) == self.pids["a"], "Unexpected kernel OOM victim")
