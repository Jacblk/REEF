"""Synthetic controls for the memory grader. No guest or cgroup is accessed."""

import json
from pathlib import Path
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest

from memory_grade import grade_memory, INSUFFICIENT, MIB, NS

TRIAL = "e2d5f84a536848a38268bb7e824679a6"
BOOT = "fb2dce96-aae6-41eb-8a4f-c6a8e9850d48"
ROOT = "/sys/fs/cgroup"
SLICE = ROOT + "/system.slice"
PATHS = {r: f"{SLICE}/reef-g2c-{TRIAL}-{r}.service" for r in ("a","b")}
SUPERVISOR = SLICE + "/memory-observer.service"
PIDS = {"a": 101, "b": 102}


def write(root, name, records):
    (root / name).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def phases(oom):
    return {"trial": TRIAL, "reef_boot": BOOT, "a_pid": 101, "b_pid": 102, "a_start_ticks": 1001,
            "pre_exec_ns": 1_100_000_000,
            "low": {"hold_ns": 13*NS, "release_ns": 18_100_000_000},
            "challenge": {"start_ns": 20*NS, "hold_ns": None if oom else 28_100_000_000,
                          "release_ns": None if oom else 33_200_000_000,
                          "end_ns": 24_100_000_000 if oom else 33_210_000_000},
            "recovery_end_ns": 34_600_000_000 if oom else 43_710_000_000}


def sample(group, path, inode, t, phase, mode, oom):
    cap = (208 if group == "a" and mode == "enforcement" else 512)*MIB
    kt = 24*NS
    hits = int(mode == "enforcement" and t >= 22*NS)
    kills = int(oom and t >= kt)
    local = {"high": 0, "max": hits if group == "a" else 0, "oom": kills if group == "a" else 0,
             "oom_kill": kills if group == "a" else 0}
    hierarchical = local.copy()
    if path == SLICE:
        hierarchical.update(max=hits, oom=kills, oom_kill=kills)
    counter_text = lambda values: "".join(f"{k} {v}\n" for k,v in values.items())
    current = 180*MIB
    peak = current
    if group == "a" and t >= 22*NS:
        peak = (208 if mode == "enforcement" else 225)*MIB
        current = 180*MIB if t >= phase["challenge"]["end_ns"] else peak
    pid = str(PIDS.get(group, 103))
    if oom and group == "a" and t >= phase["challenge"]["end_ns"]:
        pid = ""
    raw = {"cgroup.procs": pid, "cgroup.threads": pid, "memory.current": str(current),
           "memory.peak": str(peak), "memory.max": str(cap), "memory.high": "max",
           "memory.min": "0", "memory.low": "0", "memory.oom.group": "0", "cgroup.type": "domain",
           "cpu.max": "100000 100000", "cpu.max.burst": "0", "pids.max": "32",
           "memory.swap.current": "0", "memory.swap.max": "0", "memory.events.local": counter_text(local),
           "memory.events": counter_text(hierarchical),
           "memory.stat": counter_text({"pgsteal_direct": hits, "pgscan_direct": hits})}
    return {"path": path, "device": 1, "inode": inode, "device_after": 1, "inode_after": inode,
            "start_ns": t + 100, "end_ns": t + 300, "raw": raw, "children": [], "errors": {}}


def make_case(root, mode, oom=False):
    """Write a replayable synthetic memory capture, returning the verified phase inputs."""
    root = Path(root)
    phase = phases(oom)
    header = {"event": "begin", "trial": TRIAL, "boot": BOOT, "leaves": dict(PATHS), "supervisor": SUPERVISOR,
              "ancestors": [SLICE,ROOT], "root": ROOT, "pids": dict(PIDS), "monotonic_ns": NS//2,
              "observer_pid": 103, "event_file_inode": 452, "event_file_device": 1,
              "group_device": 1, "group_inode": 11}
    records = [header]
    points = [(t,"periodic",None) for t in range(NS + NS//4, phase["recovery_end_ns"] + NS, NS//4)]
    points += [(NS,"pre_exec",None), (15*NS + 10000,"endpoint","low-hold-first"),
               (18*NS + 20000,"endpoint","low-hold-last"), (19_750_010_000,"boundary","pre-challenge")]
    if not oom:
        points += [(30_100_000_000,"endpoint","high-hold-first"),(33_100_010_000,"endpoint","high-hold-last")]
    if mode == "enforcement":
        points.append((22*NS+10_000,"local_event",None))
    for t,reason,label in sorted(points):
        groups = {name: sample(name,path,i,t,phase,mode,oom) for i,(name,path) in enumerate(
                  [*PATHS.items(), ("supervisor",SUPERVISOR)], 11)}
        ancestors = [sample(p,p,i,t,phase,mode,oom) for i,p in enumerate([SLICE,ROOT],30)]
        records.append({"event":"sample","reason":reason,"label":label,"start_ns":t,"end_ns":t+1000,
                        "groups":groups, "ancestors":ancestors, "host":{"raw":{
                            "meminfo":"MemAvailable: 4000000 kB","pressure/memory":"some avg10=0.00",
                            "vmstat_oom_kill":str(int(oom and t >= 24*NS))}}})
        if reason in ("pre_exec", "local_event"):
            records[-1]["notification"] = {"raw": groups["a"]["raw"]["memory.events.local"],
                                            "start_ns":t-100,"end_ns":t-50, "group_device":1,
                                            "group_inode":11,"event_file_device":1,"event_file_inode":452}
    records.append({"event":"end","trial":TRIAL,"boot":BOOT,"monotonic_ns":records[-1]["end_ns"]+1000})
    units = [p.split("/")[-1] for p in [*PATHS.values(), SUPERVISOR]]
    journal = [{"event":"begin","trial":TRIAL,"boot":BOOT,"cursor":"s=0","start_ns":100,"end_ns":500,
                "matches":["_TRANSPORT=kernel"], "units":[*units,"systemd-oomd.service"],"kernel_cursor":"k=0"}]
    ledger = [{"event":"begin","trial":TRIAL,"reef_boot":BOOT,"a_pid":101,"a_start_ticks":1001,
               "monotonic_ns":500}]
    if oom:
        leaf = PATHS["a"].removeprefix(ROOT)
        journal.append({"event":"entry","raw":{"__CURSOR":"s=1","_BOOT_ID":BOOT.replace("-",""),
                        "__MONOTONIC_TIMESTAMP":"24000000","_TRANSPORT":"kernel",
                        "MESSAGE":f"oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg={leaf},task_memcg={leaf},task=qemu-system-x86,pid=101,uid=982"}})
        ledger.append({"event":"pidfd_exit","role":"a","pid":101,"start_ticks":1001,
                       "monotonic_ns":phase["challenge"]["end_ns"]})
    late = phase["recovery_end_ns"] + 2*NS
    if not oom:
        ledger.append({"event":"pidfd_exit","role":"a","pid":101,"start_ticks":1001,"monotonic_ns":late})
    ledger.append({"event":"pidfd_exit","role":"b","pid":102,"start_ticks":1002,"monotonic_ns":late+1})
    ledger.append({"event":"end","monotonic_ns":late+2})
    journal.append({"event":"end","trial":TRIAL,"boot":BOOT,"end_cursor":"s=1" if oom else "s=0","count":len(journal)-1,
                    "start_ns":late+5,"end_ns":late+10})
    write(root,"memory.jsonl",records)
    write(root,"kernel-events.jsonl",journal)
    write(root,"actions.jsonl",ledger)
    return phase


class MemoryControls(unittest.TestCase):
    def exercise(self, mode="enforcement", oom=False, mutate=None, expected="pass"):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            phase = make_case(root,mode,oom)
            if mutate:
                for name in ("memory.jsonl","kernel-events.jsonl","actions.jsonl"):
                    rows = [json.loads(line) for line in (root/name).read_text(encoding="utf-8").splitlines()]
                    mutate(name, rows)
                    write(root,name,rows)
            result = grade_memory(root,mode,phase)
            self.assertEqual(result["verdict"],expected,result)
            return result

    def test_reference(self):
        self.exercise("reference")

    def test_reclaim_and_propagated_events(self):
        self.assertEqual(self.exercise()["challenge"]["outcome"],"A reclaimed under demand")

    def test_cgroup_oom(self):
        self.assertEqual(self.exercise(oom=True)["challenge"]["outcome"],"A memcg OOM")

    def test_wrong_victim_or_limiter(self):
        def change(name,r):
            if name == "kernel-events.jsonl":
                r[1]["raw"]["MESSAGE"] = r[1]["raw"]["MESSAGE"].replace("pid=101","pid=102")
        self.exercise(oom=True,mutate=change,expected=INSUFFICIENT)

    def test_wrong_pidfd(self):
        def change(name,r):
            if name == "actions.jsonl":
                r[1]["start_ticks"] += 1
        self.exercise(oom=True,mutate=change,expected=INSUFFICIENT)

    def test_competing_signal(self):
        def change(name,r):
            if name == "actions.jsonl":
                r.insert(1,{"event":"signal","role":"a","pid":101,"monotonic_ns":21*NS})
        self.exercise(oom=True,mutate=change,expected=INSUFFICIENT)

    def test_missing_journal(self):
        def change(name,r):
            if name == "kernel-events.jsonl":
                r[-1]["start_ns"] = 10*NS
        self.exercise(oom=True,mutate=change,expected=INSUFFICIENT)

    def test_delayed_kernel_journal_entry(self):
        for source in (True, False):
            def change(name,r):
                if name == "kernel-events.jsonl":
                    raw = r[1]["raw"]
                    raw["__MONOTONIC_TIMESTAMP"] = "25000000"
                    if source:
                        raw["_SOURCE_MONOTONIC_TIMESTAMP"] = "24000000"
            with self.subTest(source=source):
                self.exercise(oom=True,mutate=change,expected=INSUFFICIENT)

    def memory_mutation(self, operation, expected=INSUFFICIENT, **kw):
        def change(name,r):
            if name == "memory.jsonl":
                operation(r)
        return self.exercise(mutate=change,expected=expected,**kw)

    def test_guest_only_or_propagated(self):
        def change(r):
            for s in r[1:-1]:
                g = s["groups"]["a"]["raw"]
                g["memory.events.local"] = g["memory.events.local"].replace("max 1","max 0")
        self.memory_mutation(change)

    def test_periodic_gap(self):
        def change(r):
            r[:] = [s for s in r if not 23*NS < s.get("start_ns",0) < 24*NS]
        self.memory_mutation(change)

    def test_low_pressure(self):
        def change(r):
            for s in r[1:-1]:
                if s["start_ns"] > 2*NS:
                    s["groups"]["a"]["raw"]["memory.peak"] = str(230*MIB)
        self.memory_mutation(change,expected="fail")

    def test_missing_counter_after_exit(self):
        def change(r):
            for s in r[1:-1]:
                if s["start_ns"] >= 24*NS:
                    s["groups"]["a"]["inode"] = None
        self.memory_mutation(change,oom=True)

    def test_reset(self):
        def change(r):
            s = next(x for x in r if x.get("start_ns",0) == 23*NS)
            g = s["groups"]["a"]["raw"]
            g["memory.events.local"] = g["memory.events.local"].replace("max 1","max 0")
        self.memory_mutation(change)

    def test_reused_inode(self):
        def change(r):
            s = next(x for x in r if x.get("start_ns",0) == 23*NS)
            s["groups"]["a"].update(inode=999,inode_after=999)
        self.memory_mutation(change)

    def test_local_parent_pressure(self):
        def change(r):
            for s in r[1:-1]:
                if s["start_ns"] >= 22*NS:
                    s["ancestors"][0]["raw"]["memory.events.local"] = "high 0\nmax 1\noom 0\noom_kill 0\n"
        self.memory_mutation(change,expected="fail")

    def test_misplaced_endpoint(self):
        def change(r):
            first = next(s for s in r if s.get("label") == "high-hold-first")
            first["label"] = "lost"
        self.memory_mutation(change)

    def test_short_reference(self):
        def change(r):
            for s in r[1:-1]:
                if s["start_ns"] > 28*NS:
                    s["groups"]["a"]["raw"]["memory.current"] = str(215*MIB)
        self.memory_mutation(change,mode="reference",expected="fail")

    def test_no_local_reclaim(self):
        def change(r):
            for s in r[1:-1]:
                s["groups"]["a"]["raw"]["memory.stat"] = "pgsteal_direct 0\npgscan_direct 0\n"
        self.memory_mutation(change)

    def test_descendant_or_changed_workload_limit(self):
        for key,value in [("children",["foreign"]), ("cgroup.type","threaded"), ("cpu.max","200000 100000"),
                          ("cpu.max.burst","1000"), ("pids.max","64")]:
            def change(r):
                group = next(s for s in r if s.get("start_ns") == 23*NS)["groups"]["a"]
                (group if key == "children" else group["raw"])[key] = value
            with self.subTest(key=key):
                verdict = INSUFFICIENT if key in ("children","cgroup.type") else "fail"
                self.memory_mutation(change,expected=verdict)

    def test_alias(self):
        def change(r):
            for s in r[1:-1]:
                s["groups"]["b"].update(inode=11,inode_after=11)
        self.memory_mutation(change)

    def test_final_notification_on_unlinked_leaf(self):
        def change(r):
            extra = None
            for s in r[1:-1]:
                if s["start_ns"] >= 24*NS:
                    a = s["groups"]["a"]
                    if s["start_ns"] == 24*NS:
                        counters = a["raw"]["memory.events.local"]
                    a.update(inode=None,device=None,device_after=None,inode_after=None,raw={})
                    if s["start_ns"] == 24*NS:
                        extra = deepcopy(s)
                        for timed in [extra, *extra["groups"].values(), *extra["ancestors"]]:
                            timed["start_ns"] += 2000
                            timed["end_ns"] += 2000
                        extra.update(reason="local_event",notification={
                            "raw":counters,"start_ns":24*NS+1010,"end_ns":24*NS+1100,
                            "group_device":1,"group_inode":11,"event_file_device":1,"event_file_inode":452})
            r[1:-1] = sorted([*r[1:-1],extra],key=lambda s:s["start_ns"])
        self.memory_mutation(change,oom=True,expected="pass")


if __name__ == "__main__":
    unittest.main()
