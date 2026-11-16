"""Offline controls for live guard decisions. All counters and journal records are synthetic."""
import unittest

from cpu_grade import Missing, Violation
from memory_grade import GAP, NS
from memory_grade_controls import PATHS, PIDS, ROOT, SLICE, SUPERVISOR, phases, sample
from memory_live_safety import LiveSafety


class LiveSafetyControls(unittest.TestCase):
    def setUp(self):
        self.begin = NS
        self.guard = LiveSafety("enforcement", PIDS, PATHS)

    def row(self, delta=0, label=None, role="enforcement"):
        t = self.begin+delta
        groups = {r:sample(r,path,i,t,phases(False),role,False)
                  for i,(r,path) in enumerate({**PATHS,"supervisor":SUPERVISOR}.items())}
        ancestors = [sample(p,p,i,t,phases(False),role,False) for i,p in enumerate((SLICE,ROOT))]
        return {"start_ns":t, "end_ns":t+1000, "reason":"boundary" if label else "periodic",
                "label":label, "groups":groups,"ancestors":ancestors,
                "host":{"raw":{"vmstat_oom_kill":"73"},"errors":{}}}

    def check(self,row):
        self.guard.sample(row)
        self.guard.check(row["end_ns"])

    def high(self):
        self.check(self.row())
        self.check(self.row(10000,"pre-challenge"))

    def test_unexpected_local_event_in_each_scope_and_reference(self):
        for role,scope in (("enforcement","a"),("enforcement","b"),("enforcement","supervisor"),
                           ("enforcement","ancestor"),("reference","a")):
            with self.subTest(role=role,scope=scope):
                self.guard = LiveSafety(role,PIDS,PATHS)
                self.check(self.row(role=role))
                if scope != "a" or role == "reference":
                    self.check(self.row(10000,"pre-challenge",role))
                row = self.row(20000,role=role)
                group = row["ancestors"][0] if scope=="ancestor" else row["groups"][scope]
                group["raw"]["memory.events.local"] = group["raw"]["memory.events.local"].replace("max 0","max 1")
                with self.assertRaises(Violation):
                    self.check(row)

    def test_sample_stalls_without_new_input(self):
        self.check(self.row())
        with self.assertRaises(Missing):
            self.guard.check(self.begin+GAP+1)
        with self.assertRaises(Missing):
            self.check(self.row(2*GAP))

    def test_unrelated_global_oom(self):
        self.high()
        row = self.row(100_000)
        row["host"]["raw"]["vmstat_oom_kill"] = "74"
        self.check(row)
        for delta in (NS//4,NS//2):
            late = self.row(delta)
            late["host"]["raw"]["vmstat_oom_kill"] = "74"
            self.check(late)
        with self.assertRaisesRegex(Missing,"linked to A"):
            self.guard.check(row["end_ns"]+GAP+1)

    def test_bound_a_oom_and_teardown(self):
        self.high()
        live = self.row(20_000)
        local = live["groups"]["a"]["raw"]["memory.events.local"]
        live["groups"]["a"]["raw"]["memory.events.local"] = local.replace("max 0","max 3").replace("oom 0","oom 1").replace("oom_kill 0","oom_kill 1")
        self.check(live)
        sample_after_exit = self.row(50_000,"high-complete")
        sample_after_exit["host"]["raw"]["vmstat_oom_kill"] = "74"
        sample_after_exit["groups"]["a"].update(inode=None,raw={})
        self.check(sample_after_exit)
        self.guard.journal({"_TRANSPORT":"kernel","MESSAGE":
            f"oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg={self.guard.a_path},task_memcg={self.guard.a_path},pid=101"})
        self.guard.check(sample_after_exit["end_ns"])
        after_recovery = self.row(90_000,"after-recovery")
        after_recovery["host"] = sample_after_exit["host"]
        after_recovery["groups"]["a"] = sample_after_exit["groups"]["a"]
        self.check(after_recovery)
        closing = self.row(100_000)
        closing["host"] = after_recovery["host"]
        for r in PIDS:
            closing["groups"][r].update(inode=None,raw={})
        self.check(closing)

    def test_wrong_victim_or_intervening_userspace_kill(self):
        for msg in ({"_TRANSPORT":"kernel","MESSAGE":"Out of memory: Killed process 102"},
                    {"_SYSTEMD_UNIT":"systemd-oomd.service","MESSAGE":"Killed a workload due to pressure"}):
            self.guard = LiveSafety("enforcement",PIDS,PATHS)
            self.high()
            self.guard.journal(msg)
            with self.assertRaises(Violation):
                self.guard.check(self.begin+50_000)

    def test_b_loss_during_recovery(self):
        self.high()
        self.check(self.row(20_000,"high-complete"))
        row = self.row(50_000)
        row["groups"]["b"].update(inode=None,raw={})
        with self.assertRaisesRegex(Missing,"Lost b"):
            self.check(row)

    def test_missing_ancestor_aborts(self):
        self.check(self.row())
        row = self.row(10000)
        row["ancestors"] = row["ancestors"][1:]
        with self.assertRaisesRegex(Missing,"observation scopes"):
            self.check(row)

    def test_late_final_a_counter_after_exit(self):
        self.high()
        gone = self.row(30_000, "high-complete")
        gone["groups"]["a"].update(inode=None,raw={})
        gone["host"]["raw"]["vmstat_oom_kill"] = "74"
        self.check(gone)
        late = self.row(100_000)
        late["host"] = gone["host"]
        a = late["groups"]["a"]["raw"]
        a["cgroup.procs"] = a["cgroup.threads"] = ""
        a["memory.events.local"] = a["memory.events.local"].replace("max 0","max 1").replace("oom 0","oom 1").replace("oom_kill 0","oom_kill 1")
        self.check(late)
        self.assertTrue(self.guard.a_local_kill)
        self.assertIsNone(self.guard.correlation_due)


if __name__ == "__main__":
    unittest.main()
