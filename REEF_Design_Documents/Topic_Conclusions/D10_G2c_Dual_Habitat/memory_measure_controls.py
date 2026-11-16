"""Offline controls for the memory observer. The cgroup tree, poll and journal are synthetic."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import memory_measure as measure


TRIAL = UUID("cde3e7f1-e250-4821-b67c-b354eb73baf0")
BOOT = UUID("e8e9d459-8469-4150-8dd3-aa5b8313b8bb")
COUNTERS = "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n"


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw.encode("ascii"))


def read_rows(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


class FakePoll:
    def __init__(self):
        self.pending = threading.Event()

    def register(self, file, flags):
        self.fd = file.fileno()

    def unregister(self, fd):
        self.fd = None

    def poll(self, timeout_ms):
        if self.pending.wait(timeout_ms / 1000):
            self.pending.clear()
            return [(self.fd, 2)]
        return []


class Controls(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.work = Path(stack.enter_context(TemporaryDirectory()))
        self.cg = self.work / "cgroup"
        self.proc = self.work / "proc"
        self.evidence = self.work / "trial"
        self.evidence.mkdir()
        parent = self.cg / "system.slice"
        self.pids = {"a": 51, "b": 62}
        self.leaves = {r: parent / f"reef-g2c-{TRIAL.hex}-{r}.service" for r in self.pids}
        self.supervisor = parent / "observer.service"
        self.events = FakePoll()
        write(self.proc / "sys/kernel/random/boot_id", str(BOOT))
        write(self.proc / "meminfo", "MemAvailable: 1000000 kB\nMemTotal: 1100000 kB\n")
        write(self.proc / "vmstat", "oom_kill 0\n")
        write(self.proc / "pressure/memory", "some avg10=0.00 total=0\n")
        for path, pid in [(parent, 50), (self.supervisor, os.getpid()),
                          *[(self.leaves[r], self.pids[r]) for r in self.pids]]:
            for key in measure.FIELDS:
                raw = {"cgroup.type": "domain", "memory.events": COUNTERS,
                       "memory.events.local": COUNTERS, "cgroup.procs": str(pid),
                       "cgroup.threads": str(pid), "memory.stat": "anon 1024\n"}.get(key, "0")
                write(path / key, raw + "\n")
        def group_path(pid):
            return self.supervisor if pid == "self" else {51: self.leaves["a"], 62: self.leaves["b"]}[pid]
        self.bookmarks = ["initial"]
        self.journal_calls = []
        def journal(boot, matches, *, cursor=None):
            self.journal_calls.append((boot, matches, cursor))
            indices = self.bookmarks[-1:] if cursor is None else self.bookmarks[self.bookmarks.index(cursor):]
            for i, value in enumerate(indices):
                yield {"__CURSOR": value, "_BOOT_ID": boot, "__MONOTONIC_TIMESTAMP": str(100 + i),
                       "MESSAGE": "synthetic journal event", "_TRANSPORT": "kernel"}
        for name, value in (("ROOT", self.cg), ("PROC", self.proc), ("leaf_path", Path),
                            ("group_path", group_path), ("journal_rows", journal)):
            stack.enter_context(patch.object(measure, name, value))
        for name, value in (("poll", lambda: self.events), ("POLLPRI", 2), ("POLLERR", 8),
                            ("POLLHUP", 16), ("POLLNVAL", 32)):
            stack.enter_context(patch.object(measure.select, name, value, create=True))

    def collector(self, budget=2**20):
        return measure.MemoryCollector(self.evidence, TRIAL, self.leaves, self.pids,
                                       memory_budget=budget, journal_budget=65536)

    def test_ready_and_distinct_sources(self):
        obs = self.collector()
        obs.start()
        try:
            row = obs.boundary("pre-challenge")
            self.assertEqual(set(row["groups"]), {"a", "b", "supervisor"})
            self.assertEqual(len(row["ancestors"]), 2)
            root = next(g for g in row["ancestors"] if Path(g["path"]) == self.cg)
            self.assertIsNone(root["raw"]["memory.events.local"])
            self.assertEqual(row["host"]["raw"]["vmstat_oom_kill"], "0")
            self.assertLessEqual(row["start_ns"], row["groups"]["a"]["start_ns"])
            self.assertLessEqual(row["groups"]["a"]["end_ns"], row["end_ns"])
            self.bookmarks.append("oom-record")
            write(self.leaves["a"] / "memory.events.local", COUNTERS.replace("max 0", "max 1"))
            self.events.pending.set()
            expiry = time.monotonic() + 2
            while time.monotonic() < expiry:
                # Only the writing thread can serialize a sample. Reading under
                # its lock avoids mistaking a partial JSONL write for a record.
                with obs.lock:
                    rows = read_rows(self.evidence / "memory.jsonl")
                if any(r.get("reason") == "local_event" for r in rows):
                    break
                time.sleep(0.01)
            event = next(r for r in rows if r.get("reason") == "local_event")
            self.assertIn("max 1", event["notification"]["raw"])
            self.assertEqual(event["notification"]["group_inode"], event["groups"]["a"]["inode"])
            self.assertEqual(event["notification"]["event_file_inode"], rows[0]["event_file_inode"])
            self.assertLessEqual(event["notification"]["end_ns"], event["start_ns"])
            self.assertEqual(event["groups"]["a"]["raw"]["memory.events.local"], event["notification"]["raw"])
            baseline = rows[1]
            self.assertEqual(baseline["reason"], "pre_exec")
            self.assertIn("max 0", baseline["notification"]["raw"])
            self.assertEqual(baseline["groups"]["a"]["raw"]["memory.events.local"],
                             baseline["notification"]["raw"])
            self.assertIn("max 0", event["groups"]["a"]["raw"]["memory.events"])
        finally:
            obs.stop()
        rows = read_rows(self.evidence / "memory.jsonl")
        self.assertEqual([rows[0]["event"], rows[1]["reason"], rows[-2]["reason"], rows[-1]["event"]],
                         ["begin", "pre_exec", "closeout", "end"])
        journal = read_rows(self.evidence / "kernel-events.jsonl")
        self.assertEqual([r["event"] for r in journal], ["begin", "entry", "end"])
        self.assertEqual(journal[-1]["end_cursor"], "oom-record")
        self.assertEqual(journal[-1]["count"], 1)
        self.assertIn("systemd-oomd.service", journal[0]["units"])

    def test_missing_leaf_is_unknown_and_replacement_is_detected(self):
        obs = self.collector()
        self.leaves["b"].rename(self.work / "retired-b")
        with self.assertRaises(ValueError):
            obs.start()
        initial = read_rows(self.evidence / "memory.jsonl")[1]
        self.assertIsNone(initial["groups"]["b"]["inode"])
        self.assertIn("directory", initial["groups"]["b"]["errors"])
        self.assertNotIn("memory.current", initial["groups"]["b"]["raw"])
        self.leaves["b"].mkdir()
        self.evidence = self.work / "second-evidence"
        self.evidence.mkdir()
        # Use the original registration with its original inode.
        obs.directory = self.evidence
        obs.journal = measure.Journal(self.evidence / "kernel-events.jsonl", BOOT.hex, TRIAL.hex,
                                      ["observer.service"], 65536)
        with self.assertRaisesRegex(ValueError, "replaced"):
            obs.start()

    def test_stale_journal_cursor_blocks_start(self):
        def journal(boot, matches, *, cursor=None):
            yield {"__CURSOR": "fresh" if cursor is None else "rotated"}
        with patch.object(measure, "journal_rows", journal), self.assertRaisesRegex(ValueError, "cursor"):
            self.collector().start()
        rows = read_rows(self.evidence / "kernel-events.jsonl")
        self.assertEqual([r["event"] for r in rows], ["begin"])

    def test_waiter_with_unexpected_member_blocks(self):
        write(self.leaves["a"] / "cgroup.procs", "51\n999\n")
        with self.assertRaisesRegex(ValueError, "waiter"):
            self.collector().start()

    def test_protected_mem_interface_required_before_exec(self):
        (self.leaves["b"] / "memory.events.local").unlink()
        with self.assertRaisesRegex(ValueError, "interface"):
            self.collector().start()

    def test_raw_budget_stops_and_preserves_existing_evidence(self):
        obs = self.collector(16)
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            obs.start()
        self.assertLessEqual((self.evidence / "memory.jsonl").stat().st_size, 16)
        with self.assertRaises(FileExistsError):
            self.collector().start()

    def test_hold_endpoints_schedule_from_first_read_completion(self):
        obs = self.collector()
        times = [10 * measure.NS]
        def timestamp():
            return times[0]
        def wait(seconds):
            times[0] += max(1, round(seconds * measure.NS))
            return False
        def sample(reason, label, **values):
            started = times[0]
            times[0] += 200000
            return {**values, "event": reason, "label": label, "start_ns": started, "end_ns": times[0]}
        with (patch.object(measure, "NOW", timestamp), patch.object(obs, "check"),
              patch.object(obs.stopping, "wait", wait), patch.object(obs, "_sample", sample)):
            first, last = obs.hold_endpoints("low", times[0])
            self.assertEqual(first["start_ns"], 12 * measure.NS)
            self.assertEqual(last["start_ns"], first["end_ns"] + 3 * measure.NS)
            self.assertEqual((first["label"], last["label"]), ("low-hold-first", "low-hold-last"))
            with self.assertRaisesRegex(ValueError, "Repeated"):
                obs.hold_endpoints("low", times[0])


class JournalStreamControls(unittest.TestCase):
    def read_pipe(self, data):
        # Run the real parser and child-exit checks over local file bytes.
        with TemporaryFile() as pipe:
            pipe.write(data)
            pipe.seek(0)
            process = Mock(stdout=pipe)
            process.poll.return_value = process.wait.return_value = 0
            with (patch.object(measure.subprocess, "Popen", return_value=process) as launch,
                  patch.object(measure.select, "select", side_effect=lambda r, *args: (r, [], []))):
                rows = list(measure.journal_rows(BOOT.hex, ["_TRANSPORT=kernel"], cursor="start"))
                self.assertIn("--cursor=start", launch.call_args.args[0])
                self.assertIn("--boot=" + BOOT.hex, launch.call_args.args[0])
                fields = next(arg for arg in launch.call_args.args[0] if arg.startswith("--output-fields="))
                self.assertIn("_SOURCE_BOOTTIME_TIMESTAMP", fields.split("=", 1)[1].split(","))
                self.assertIn("_SOURCE_MONOTONIC_TIMESTAMP", fields.split("=", 1)[1].split(","))
                return rows

    def test_journal_preserves_original_kernel_message_and_clock(self):
        line = {"__CURSOR": "s=1", "_BOOT_ID": BOOT.hex, "__MONOTONIC_TIMESTAMP": "9123",
                "_SOURCE_BOOTTIME_TIMESTAMP": "13111", "_SOURCE_MONOTONIC_TIMESTAMP": "13111",
                "_TRANSPORT": "kernel", "MESSAGE": "synthetic: oom-kill: constraint=CONSTRAINT_MEMCG"}
        self.assertEqual(self.read_pipe(json.dumps(line).encode() + b"\n"), [line])

    def test_wrong_boot_and_truncated_journal_cannot_pass(self):
        wrong = {"__CURSOR": "s=2", "_BOOT_ID": TRIAL.hex, "__MONOTONIC_TIMESTAMP": "9123"}
        with self.assertRaisesRegex(ValueError, "boot"):
            self.read_pipe(json.dumps(wrong).encode() + b"\n")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.read_pipe(b'{"MESSAGE":"truncated"')


if __name__ == "__main__":
    unittest.main()
