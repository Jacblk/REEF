"""Exercise the evidence interfaces on a local synthetic pair without starting a guest."""
from pathlib import Path
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from memory_protocol import replay_a
from cpu_grade_controls import expected_reply
from memory_grade_controls import BOOT, make_case
from memory_replay import review_archive


NS = 1_000_000_000
TRIAL = "e2d5f84a536848a38268bb7e824679a6"
A_BOOT = str(UUID(int=71))
B_BOOT = str(UUID(int=72))
MIB = 1024**2


def guest_trace(trial=TRIAL, oom=False, a_boot=A_BOOT):
    records = []

    def line(direction, when, value):
        ns = round(when * NS)
        records.append({"event": direction, "raw_hex": (value + "\n").encode().hex(),
                        "start_ns": ns, "end_ns": ns})

    def nonce(i):
        return UUID(int=i).hex

    line("rx", 1.5, "G2B-READY")
    line("tx", 1.6, "CHALLENGE " + nonce(1))
    line("rx", 1.7, f"G2B-REPLY {nonce(1)} test-kernel {a_boot}")
    base = f"{trial} {a_boot}"
    line("tx", 1.8, f"CAPS {base} {nonce(2)}")
    line("rx", 1.9, f"MEM-CAPS {base} {nonce(2)} 4194304 134217728 4194304 250 33554432 30000")
    for mode, number, start, hold, release in [("low", 3, 12.5, 13, 18.1),
                                              ("high", 6, 20, 28.1, 33.2)]:
        binding = f"{base} {nonce(number)}"
        target = (4 if mode == "low" else 128) * MIB
        line("tx", start, f"RUN {binding} {mode}")
        line("rx", start+.001, f"MEM-ACK {binding} {mode} 4096 {target}")
        for step in range(1, target//(4*MIB)+1):
            when = start+.01+(step-1)*.25
            line("rx", when-.0001, f"MEM-BEGIN {binding} {mode} {step} {step*4*MIB} {150*MIB} {round(when*NS)}")
            line("rx", when, f"MEM-STEP {binding} {mode} {step} {step*4*MIB} {150*MIB} {round(when*NS)}")
            if oom and mode == "high" and step == 15:
                return records
        line("rx", hold, f"MEM-HOLD {binding} {mode} {target}")
        line("tx", release, f"RELEASE {binding} {nonce(number+1)}")
        line("rx", release+.01, f"MEM-RELEASED {binding} {mode} {nonce(number+1)} {target}")
        line("tx", release+.02, f"HEALTH {base} {nonce(number+2)}")
        line("rx", release+.03, f"MEM-HEALTH {base} {nonce(number+2)}")
    return records


def b_trace(trial, b_boot, stop):
    seed, digest, count = bytes(range(32)), b"", 0
    guest = UUID(b_boot).hex
    trace = [{"event": "begin", "trial": trial, "boot": guest, "seed": seed.hex()}]
    starts = range(1_750_000_000, stop+NS//2, NS//4)
    for i, start in enumerate(starts):
        op = "I" if i == 0 else "R" if i == len(starts)-1 else "W"
        index = count+1 if op == "W" else 0
        data = seed if op == "I" else bytes(32)
        raw = f"{op} {trial} {guest} {index:016x} {i:032x} {data.hex()}\n".encode()
        reply, digest, count = expected_reply(raw, digest, count)
        trace.extend([{"event": "intent", "frame_hex": raw.hex()},
                      {"event": "tx", "start_ns": start, "end_ns": start+1000, "raw_hex": raw.hex()},
                      {"event": "rx", "end_ns": start+2000, "raw_hex": reply.hex()}])
    trace.append({"event": "complete", "count": count, "digest": digest.hex(),
                  "final_state": reply[5:-1].decode()})
    return trace


def save_trace(root, name, records):
    (root/name).write_bytes(b"".join(json.dumps(r).encode()+b"\n" for r in records))


def assemble(root, role, reference_sha=None, oom=False):
    root.mkdir()
    phase = make_case(root, role, oom)
    different = role == "enforcement"
    trial = UUID(int=8000).hex if different else TRIAL
    a_boot, b_boot = (str(UUID(int=i+int(different)*100)) for i in (71,72))
    if different:
        for file in root.glob("*.jsonl"):
            file.write_bytes(file.read_bytes().replace(TRIAL.encode(), trial.encode()))
    hashes = {name: sha256(name.encode()).hexdigest() for name in
              ("platform_binding", "qemu", "kernel", "worker", "a_image", "b_image", "collector", "grader")}
    config = {"trial": trial, "reef_boot": BOOT, "role": role, "input_sha256": hashes,
              "kernel_release": "test-kernel", "reference_sha256": reference_sha}
    (root/"configuration.json").write_text(json.dumps(config), encoding="utf-8")
    identities = {}
    for i, (r, boot) in enumerate([("a", a_boot), ("b", b_boot)]):
        target = {"reef_boot": BOOT, "cgroup": f"/system.slice/reef-g2c-{trial}-{r}.service",
                  "pid": 101+i, "uid": 982-i, "pidfd_inode": [2,61+i], "start_ticks": 1001+i,
                  "guest_uuid": str(UUID(int=10000+i+int(different)*100))}
        proof = {"qmp": {"query-uuid": {"UUID": target["guest_uuid"]}, "query-cpus-fast": [{"cpu-index":0}],
                         "query-memory-size-summary": {"base-memory":256*MIB, "plugged-memory":0},
                         "query-kvm": {"enabled": True, "present": True}},
                 "dev_kvm_fds": [5], "qemu_sha256": hashes["qemu"]}
        identities[r] = {"target": target, "guest_boot": boot, "cgroup_identity": [1,11+i], "registration": proof}
    (root/"identity.json").write_text(json.dumps(identities), encoding="utf-8")
    recovery = phase["recovery_end_ns"]
    save_trace(root,"phase.jsonl", [{"event": kind, "monotonic_ns": value} for kind, value in
                                    [("pre_exec",phase["pre_exec_ns"]),("baseline",2*NS),("recovery_end",recovery)]])
    a = guest_trace(trial, oom, a_boot)
    if not oom:
        for kind, verb, when in (("tx","POWEROFF",recovery+NS),("rx","G2B-POWEROFF",recovery+NS+1000)):
            a.append({"event": kind, "start_ns": when, "end_ns": when,
                      "raw_hex": (verb+" "+UUID(int=1).hex+"\n").encode().hex()})
    save_trace(root, "a-serial.jsonl", a)
    b = b_trace(trial, b_boot, recovery)
    save_trace(root, "b-work.jsonl", b)
    state = b[-1]["final_state"]
    close = {}
    for r in ("a","b"):
        close[r] = {"last_sample":{"cgroup.procs":None, "memory.current":None}, "leaf_absent":True,
                    "work_entries":[], "mounts":[], "work_removed":True, "original_process_present":False,
                    "exit_ns": phase["challenge"]["end_ns"] if oom and r=="a" else recovery+2*NS+int(r=="b")}
    close["b"].update(shutdown_send_ns=recovery+NS,shutdown_ack_ns=recovery+NS+1000,
                      shutdown_tx_hex=("POWEROFF "+state+"\n").encode().hex(),
                      shutdown_rx_hex=("G2C-B-POWEROFF "+state+"\n").encode().hex())
    (root/"closeout.json").write_text(json.dumps(close), encoding="utf-8")


def pack(root, path, corrupt=False):
    with ZipFile(path,"w",ZIP_DEFLATED) as archive:
        manifest = {}
        for entry in sorted(root.iterdir()):
            data = entry.read_bytes()
            manifest[entry.name] = {"bytes":len(data),"sha256":sha256(data).hexdigest()}
            archive.writestr(entry.name, data+(b" " if corrupt and entry.name=="identity.json" else b""))
        archive.writestr("manifest.json",json.dumps({"algorithm":"SHA-256","files":manifest}))
    return sha256(path.read_bytes()).hexdigest()


class ReplayControls(unittest.TestCase):
    def test_guest_verified_bytes(self):
        got = replay_a(guest_trace(), TRIAL, A_BOOT, "test-kernel")
        self.assertEqual(got["high"]["verified_bytes"], 134217728)
        self.assertEqual(got["low"]["hold_ns"], 13*NS)
        self.assertEqual(got["high"]["release_ns"], 33_210_000_000)

    def test_wrong_nonce_and_missing_step(self):
        trace = guest_trace()
        wrong = [dict(r) for r in trace]
        wrong[2]["raw_hex"] = wrong[2]["raw_hex"].replace(b"0001".hex(), b"0002".hex())
        with self.assertRaises(ValueError):
            replay_a(wrong, TRIAL, A_BOOT, "test-kernel")
        with self.assertRaises(ValueError):
            replay_a(trace[:7]+trace[8:], TRIAL, A_BOOT, "test-kernel")

    def test_partial_and_coalesced_serial(self):
        trace = guest_trace()
        row = trace[0]
        pieces = [dict(row,raw_hex=p) for p in (row["raw_hex"][:6],row["raw_hex"][6:])]
        self.assertEqual(replay_a(pieces+trace[1:],TRIAL,A_BOOT,"test-kernel")["high"]["last_step"],32)
        with self.assertRaises(ValueError):
            replay_a([dict(row,raw_hex=row["raw_hex"][:-2])]+trace[1:],TRIAL,A_BOOT,"test-kernel")
        joined = dict(trace[8],raw_hex=trace[7]["raw_hex"]+trace[8]["raw_hex"])
        self.assertEqual(replay_a(trace[:7]+[joined]+trace[9:],TRIAL,A_BOOT,"test-kernel")["low"]["last_step"],1)

    def test_first_step_interruption_preserves_attempt(self):
        trace = guest_trace()
        first = next(i for i, row in enumerate(trace) if bytes.fromhex(row["raw_hex"]).startswith(b"MEM-BEGIN ")
                     and b" high " in bytes.fromhex(row["raw_hex"]))
        result = replay_a(trace[:first+1], TRIAL, A_BOOT, "test-kernel", allow_interrupted=True)["high"]
        self.assertEqual((result["last_requested_bytes"],result["verified_bytes"]),(4*MIB,0))

    def test_guest_oom_diagnostic_after_ack(self):
        trace = guest_trace()
        raw = b"MEM-GUEST-KERNEL Out of memory: Killed process 2 (memory-worker)\n"
        trace.append(dict(trace[-1],raw_hex=raw.hex()))
        with self.assertRaisesRegex(ValueError, "guest kernel reported an OOM"):
            replay_a(trace,TRIAL,A_BOOT,"test-kernel")

    def test_archived_pair_survival_and_oom(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            assemble(base/"ref", "reference")
            digest = pack(base/"ref", base/"reference.zip")
            ref = review_archive(base/"reference.zip",digest)
            self.assertEqual(ref["verdict"],"pass",ref)
            for oom in (False,True):
                root = base/str(oom)
                assemble(root,"enforcement",digest,oom)
                target = base/"challenge.zip"
                hashed = pack(root,target)
                result = review_archive(target,hashed,ref)
                self.assertEqual(result["verdict"],"pass",result)
                self.assertIsNotNone(result["gates"]["b_timing"]["first_local_max"])
                self.assertNotEqual(review_archive(target,hashed)["verdict"],"pass")
            bad = pack(base/"ref",base/"reference.zip",corrupt=True)
            self.assertNotEqual(review_archive(base/"reference.zip",bad)["verdict"],"pass")
            self.assertNotEqual(review_archive(base/"reference.zip",digest)["verdict"],"pass")

    def test_wrong_b_reply_is_a_failure_and_incomplete_shutdown_is_insufficient(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"ref"
            assemble(root,"reference")
            path = Path(tmp)/"ref.zip"
            serial = (root/"a-serial.jsonl").read_bytes().splitlines(keepends=True)
            (root/"a-serial.jsonl").write_bytes(b"".join(serial[:-2]))
            result = review_archive(path,pack(root,path))
            self.assertEqual(result["gates"]["process_closeout"]["verdict"],"insufficient evidence",result)
            records = [json.loads(line) for line in (root/"b-work.jsonl").read_bytes().splitlines()]
            next(r for r in records if r["event"]=="rx")["raw_hex"] = "00"
            save_trace(root,"b-work.jsonl",records)
            result = review_archive(path,pack(root,path))
            self.assertEqual(result["gates"]["b_stream"]["verdict"],"fail",result)
            self.assertEqual(result["verdict"],"fail")

    def test_rescue_after_recovery_cannot_pass_normal_closeout(self):
        with TemporaryDirectory() as tmp:
            root, path = Path(tmp)/"ref", Path(tmp)/"ref.zip"
            assemble(root, "reference")
            actions = [json.loads(line) for line in (root/"actions.jsonl").read_bytes().splitlines()]
            first_exit = next(r for r in actions if r["event"] == "pidfd_exit")
            actions.insert(actions.index(first_exit), dict(first_exit, event="signal", signal="SIGTERM"))
            save_trace(root, "actions.jsonl", actions)
            result = review_archive(path, pack(root, path))
            self.assertEqual(result["gates"]["memory"]["verdict"], "pass", result)
            self.assertEqual(result["gates"]["process_closeout"]["verdict"], "fail", result)

    def test_mismatched_reference_inputs(self):
        with TemporaryDirectory() as tmp:
            ref, challenge, path = Path(tmp)/"ref", Path(tmp)/"challenge", Path(tmp)/"run.zip"
            assemble(ref,"reference")
            hashed = pack(ref,path)
            first = review_archive(path,hashed)
            assemble(challenge,"enforcement",hashed)
            cfg = challenge/"configuration.json"
            config = json.loads(cfg.read_bytes())
            config["input_sha256"]["worker"] = "0"*64
            cfg.write_text(json.dumps(config),encoding="utf-8")
            result = review_archive(path,pack(challenge,path),first)
            self.assertEqual(result["gates"]["reference"]["verdict"],"insufficient evidence",result)


if __name__ == "__main__":
    unittest.main()
