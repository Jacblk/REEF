"""Offline controls for the inert controller. No service or cgroup is opened."""
import ast
from copy import deepcopy
import json
import unittest
from uuid import UUID

from dual_launch_profiles import HERE, profiles
from memory_preflight import MIB, NS, WAITER, observer_readback, project_storage, waiter_command


TRIAL = "d589ede2d65740fc83f6075abbc906e3"
BOOT = str(UUID(int=2000))


def profile(role="a"):
    source = json.loads((HERE/"dual_launch_inputs.reef.json").read_bytes())
    source.update(trial_uuid=str(UUID(TRIAL)), a_instance_uuid=str(UUID(int=123)),
                  b_instance_uuid=str(UUID(int=124)))
    return profiles(source)["profiles"][role]


def data(rows):
    return b"".join(json.dumps(r).encode()+b"\n" for r in rows)


def traces():
    begin = {"event":"begin","trial":TRIAL,"boot":BOOT}
    finish = dict(begin,event="end")
    rows = [begin,{"event":"sample","reason":"pre_exec","start_ns":NS,
                   "notification":{"raw":"max 0\n"}}]
    names = {2:"reference-waiters",4:"candidate-waiters",6:"before-waiter-close"}
    for i in range(7):
        start = NS+i*250_000_000+5000
        rows.append({"event":"sample","reason":"periodic","start_ns":start,"end_ns":start+5000})
        if i in names:
            readings = {role:{"raw":{"memory.max":str(mib*MIB)}} for role,mib in
                        (("a",512 if i==2 else 208),("b",512))}
            rows.append({"event":"sample","reason":"boundary","label":names[i],"start_ns":start+10000,
                         "end_ns":start+15000,"groups":readings})
    return rows+[finish], [dict(begin,cursor="initial",kernel_cursor="k"),dict(finish,count=0,end_cursor="initial")]


class PreflightControls(unittest.TestCase):
    def test_waiter_has_no_guest_executable_or_boot_input(self):
        for r in ("a","b"):
            p = profile(r)
            argv = waiter_command(TRIAL,r,p,992)
            self.assertEqual(argv[argv.index("--")+1:],["/usr/bin/python3","-I","-B","-c",WAITER])
            self.assertNotIn(p["qemu_argv"][0],argv)
            self.assertNotIn(p["inputs"]["kernel"]["path"],argv)
        code = ast.parse(WAITER)
        module_names = {alias.name for node in ast.walk(code) if isinstance(node,ast.Import) for alias in node.names}
        self.assertEqual(module_names, {"os","socket","struct"})
        os_calls = {node.attr for node in ast.walk(code) if isinstance(node,ast.Attribute) and
                    isinstance(node.value,ast.Name) and node.value.id=="os"}
        self.assertEqual(os_calls, {"chmod","unlink"})

    def test_modified_unit_or_confinement_is_rejected(self):
        for change in (lambda p: p["service_argv"].insert(3,"--property=User=root"),
                       lambda p: p.update(expected_cgroup="/system.slice/other.service"),
                       lambda p: p.update(uid=0)):
            p = profile()
            change(p)
            with self.assertRaises(ValueError):
                waiter_command(TRIAL,"a",p,992)

    def test_projected_overlap_and_replay_ceiling(self):
        payload = data([{"event":"sample","raw":"m"*4096}])
        generous = project_storage(payload,1024*MIB)
        self.assertTrue(generous["sized"])
        self.assertFalse(project_storage(payload,generous["minimum_available_bytes"]-1)["sized"])
        self.assertFalse(project_storage(data([{"event":"sample","raw":"m"*90000}]),1024*MIB)["sized"])

    def test_periodic_sampling_and_caps(self):
        m,j = traces()
        result = observer_readback(data(m),data(j),TRIAL,BOOT)
        self.assertEqual(result["periodic_samples_before_close"],7)
        self.assertEqual(result["positive_limit_notification"],"not exercised")
        for change in ("separate timer missing","B cap changed","boot mismatched","journal truncated"):
            memory, journal = deepcopy(m),deepcopy(j)
            if change=="separate timer missing":
                memory = [x for x in memory if not (x.get("reason")=="periodic" and
                          NS+250_000_000 < x["start_ns"] < 2*NS)]
            elif change=="B cap changed":
                next(x for x in memory if x.get("label")=="candidate-waiters")["groups"]["b"]["raw"]["memory.max"]="0"
            elif change=="boot mismatched":
                journal[0]["boot"]=str(UUID(int=2001))
            else:
                journal.pop()
            with self.assertRaises(ValueError):
                observer_readback(data(memory),data(journal),TRIAL,BOOT)


if __name__=="__main__":
    unittest.main()
