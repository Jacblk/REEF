"""Offline controls for pre-exec authority, calibrated admission and paused hardware."""
from copy import deepcopy
from pathlib import Path
import unittest

from memory_live_runner import bound_paused_hardware, serve_rescue, service_plan
from memory_preflight import IMAGES, KERNEL, MIB, QEMU, project_storage
from memory_preflight_controls import TRIAL, data, profile, traces


def plan():
    p = {r:profile(r) for r in ("a","b")}
    for r in p:
        p[r]["inputs"]["initramfs"]["sha256"] = IMAGES[r]
    return {"trial":TRIAL,"role":"reference","profiles":p,
            "input_sha256":{"qemu":QEMU,"kernel":KERNEL,"a_image":IMAGES["a"],"b_image":IMAGES["b"]},
            "storage_projection":project_storage(data(traces()[0]),1024*MIB)}


class LiveControls(unittest.TestCase):
    def test_reference_and_candidate_gate(self):
        ref = plan()
        self.assertEqual(service_plan(ref,Path(TRIAL)),512*MIB)
        candidate = dict(ref,role="enforcement",reference_sha256="f"*64,
            reference_replay={"verdict":"pass","sha256":"f"*64,"run":{"role":"reference","trial":"9"*32,
            "input_sha256":deepcopy(ref["input_sha256"]),"instances":["old-a","old-b"]}})
        self.assertEqual(service_plan(candidate,Path(TRIAL)),208*MIB)
        for change in (lambda p:p["reference_replay"].update(verdict="insufficient evidence"),
                       lambda p:p["reference_replay"]["run"].update(trial=TRIAL),
                       lambda p:p["reference_replay"]["run"].update(instances=[p["profiles"]["a"]["instance"]]),
                       lambda p:p.update(reference_sha256="a"*64),
                       lambda p:p["input_sha256"].update(kernel="c"*64),
                       lambda p:p["storage_projection"].update(raw_budget=128*MIB)):
            altered = deepcopy(candidate)
            change(altered)
            with self.assertRaises(ValueError):
                service_plan(altered,Path(TRIAL))

    def test_paused_hardware_rejects_cpu_count_or_added_ram(self):
        qmp = {"query-cpus-fast":[{}],"query-memory-size-summary":{"base-memory":256*MIB}}
        bound_paused_hardware(qmp)
        for q in (dict(qmp,**{"query-cpus-fast":[{},{}]}),
                  dict(qmp,**{"query-memory-size-summary":{"base-memory":128*MIB}}),
                  dict(qmp,**{"query-memory-size-summary":{"base-memory":256*MIB,"plugged-memory":MIB}})):
            with self.assertRaises(ValueError):
                bound_paused_hardware(q)

    def test_original_receiver_probes_denies_and_disarms(self):
        grant = {"grant":"G","a":{"pid":71,"guest_uuid":"A"}}
        a = {"action":"rescue","grant":"G","instance":"A"}
        b = dict(a,instance="B")
        bind = {"action":"bind-qemu","grant":"G"}
        disarm = {"action":"disarm","grant":"G"}
        def run(requests,fail_bind=False):
            checks = []
            replies = []
            def verify_qemu():
                checks.append("pinned QEMU")
                if fail_bind:
                    raise ValueError("foreign QEMU")
            result = serve_rescue(grant,iter(requests).__next__,replies.append,lambda g,r,t:r==a,
                verify_qemu,lambda:checks.append("pinned original"),lambda:checks.append("signal"),99)
            return result,checks,replies
        result,checks,replies = run([{"probe":a},{"probe":b},bind,disarm])
        self.assertEqual(result,{"action":"disarmed"})
        self.assertEqual(checks,["pinned QEMU"])
        self.assertEqual([r["allowed"] for r in replies[:2]],[True,False])
        self.assertEqual(replies[2],{"bound":True,"target":grant["a"]})
        for requests in ([b],[bind,b],[dict(a,grant="old")]):
            with self.assertRaisesRegex(ValueError,"Rejected"):
                run(requests)
        with self.assertRaisesRegex(ValueError,"foreign"):
            run([bind,a],fail_bind=True)
        self.assertEqual(run([a])[1],["pinned original","signal"])
        self.assertEqual(run([bind,a])[1],["pinned QEMU","pinned QEMU","signal"])


if __name__=="__main__":
    unittest.main()
