"""Synthetic raw runtime evidence controls; no Linux or KVM observation is made.

The public verifier consumes JSON/serial/SQLite bytes, with no verifier patches.
The deliberately minimal transcripts isolate its runtime-evidence seam; complete
guest protocol acceptance is covered separately by the real-shell tests.
"""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import unittest

import experiments.legacy.g4_cognition.revision_protocol as revision_protocol
from tests.experiments.legacy.g4_cognition.test_rule_revision_stage import binding_fixture
import tests.experiments.legacy.g4_cognition.test_verify_return_run as prior_controls
from tests.experiments.legacy.g4_cognition.test_verify_revision_run import evidence, raw
import experiments.legacy.g4_cognition.verify_revision_run as verify


def runtime_evidence(with_followup=False):
    members = evidence(False)
    state = verify.verify_state(members)
    operation = "ac" * 16 if with_followup else None
    guest = {"visits": 3 if with_followup else 2, "outcomes": ["admitted", "kept"] + (["returned"] if with_followup else []),
             "followup_operation": operation}
    approved = binding_fixture()
    head = json.loads(members["before/head.json"])
    approved.update(head_sha256=head["sha256"], head_file_sha256=verify.digest(members["before/head.json"]),
                    decision_inputs={"consider_revision": False, "candidate_available": True,
                                     "request_followup": with_followup})
    root, prefix = Path(__file__).resolve().parents[4], "experiments/legacy/g4_cognition/"
    sources = ("rule_revision_guest.sh", "return_guest.sh", "followup_guest.sh", "revision_protocol.py",
               "return_store.py", "persistent_store.py", "rule_revision_stage.py", "verify_revision_run.py",
               "followup_store.py", "index_store.py", "resume_store.py", "review_store.py", "revision_history_evidence.py")
    approved["source_files"] = {prefix + name: {"bytes": (root / prefix / name).stat().st_size,
                                               "sha256": verify.digest((root / prefix / name).read_bytes())}
                                for name in sources}
    approved["entry_files"] = {name: approved["source_files"][prefix + name]["sha256"]
                               for name in ("return_store.py", "persistent_store.py", "followup_store.py",
                                            "index_store.py", "resume_store.py", "review_store.py")}
    approved_raw = raw(approved)
    members["approved-binding.json"] = approved_raw
    binding = {"run": approved["run"], "reef_boot": approved["reef_boot"], "kvm_gid": 992,
               "accounts": {"B": ["synthetic-b", 981, 981]},
               "approved_binding": approved, "approved_binding_sha256": verify.digest(approved_raw),
               "frozen": {"image": {"image_sha256": approved["images"]["image_sha256"],
                                     "busybox_sha256": "bc" * 32,
                                     "init_sha256": verify.digest(revision_protocol.guest_init())},
                          "protocol_sha256": approved["source_files"][prefix + "revision_protocol.py"]["sha256"]}}
    members["binding.json"] = raw(binding)
    members["preflight-observation.json"] = raw({"run": approved["run"], "reef_boot": approved["reef_boot"],
        "reef_host": approved["hostname"], "guest_bios_uuid": approved["guest_bios_uuid"],
        "available_memory_bytes": 2 << 30,
        "free_bytes": {"synthetic-state": 1 << 30, "synthetic-evidence": 1 << 30, "synthetic-runtime": 1 << 30}})
    members["summary.json"] = raw({"verdict": "observations_complete", "run": approved["run"]})
    members["enrolled-head-before.json"] = raw({"record": head, "file_sha256": approved["head_file_sha256"]})
    members["execution-before.json"] = raw({"qemu_matches": [], "b_processes": [], "b_kvm_descriptors": []})
    members["units-before.json"] = raw({"stdout": ""})
    members["guest-controls.json"] = raw({"observed_role": {"uid": 981, "gid": 981, "groups": []},
        "returncode": 0, "stderr": "Ran 9 tests in 0.01s\n\nOK\n", "busybox_sha256": "bc" * 32,
        "stdout": "Synthetic test evidence only; no Linux process or Habitat was started.\n"})
    for phase in ("before", "after"):
        members[f"source-{phase}.json"] = raw(approved["source_files"])
        members[f"entry-{phase}.json"] = raw(approved["entry_files"])
    network = prior_controls.EgressTests()
    network.setUp()
    members.update({name: data for name, data in network.members.items() if with_followup or not name.startswith("boot-3/")})
    members.update({name + ".json": raw(cut) for name, cut in network.cuts.items()})
    final_units = {}
    for number, outcome in enumerate(guest["outcomes"], 1):
        purpose = ("admission", "decision", "return")[number - 1]
        unit = f"reef-g4revision-{approved['run']}-{purpose}-b.service" if number < 3 else f"reef-g4r-{approved['run']}-{operation}-b.service"
        folder, boot = f"boot-{number}", f"00000000-0000-4000-8000-{number:012d}"
        pid, invocation = 10 + number, str(number) * 32
        serial = ["G4 REQ OPEN", f"G4 DONE {outcome} {boot}", f"G4 POWEROFF {boot}"]
        release = {"MainPID": "0", "ExecMainStatus": "0", "InvocationID": invocation}
        events = [{"event": "registered_b", "pid": pid, "kvm": {"enabled": True, "present": True},
                   "descriptors": {"3": "/dev/kvm", "4": "anon_inode:kvm-vm"},
                   "credentials": {"Uid": "981 981 981 981", "Gid": "981 981 981 981", "Groups": "981 992",
                                   "CapEff": "0000000000000000", "CapPrm": "0000000000000000", "NoNewPrivs": "1"},
                   "limits": {"memory.max": "536870912", "memory.swap.max": "0", "pids.max": "32", "cpu.max": "100000 100000"}},
                  {"event": "requested_normal_b_unit", "argv": ["qemu", "-m", "256", "-smp", "1"],
                   "properties": ["RuntimeMaxSec=100s", "Restart=no"], "image_sha256": approved["images"]["image_sha256"]},
                  {"event": "released_original_b", "pidfd_exit": True, "state": release},
                  *({"event": "from_guest", "line": line} for line in serial)]
        members[folder + "/events.jsonl"] = b"".join(map(raw, events))
        exchange = [{"event": "state", "generation": 6},
                    *({"event": "frame", "from": "guest", "line": line} for line in serial)]
        if number == 2:
            exchange.append({"event": "decision-inputs", "inputs": approved["decision_inputs"]})
        members[folder + "/exchange.jsonl"] = b"".join(map(raw, exchange))
        members[folder + "/guest-serial.raw"] = ("\n".join(serial) + "\n").encode("ascii")
        scoped_network = json.loads(members[folder + "/network-scope.json"])
        members[folder + "/network-scope.json"] = raw({**scoped_network, "qemu_argv": ["qemu", "-nic", "none"], "qemu_pid": pid})
        post = {"unit": unit, "instance": f"00000000-0000-4000-9000-{number:012d}", "boot": boot,
                "invocation": invocation, "qemu_pid": pid, "outcome": outcome}
        if number == 3:
            post["opportunity"] = operation
        members[folder + "/post-release.json"] = raw(post)
        members[f"management-release-{number}.json"] = raw({"properties": {**release, "Result": "success"}, "cgroup_present": False})
        final_units[unit] = {"properties": {"LoadState": "not-found", "MainPID": "0"}, "cgroup_present": False}
        if number <= 2:
            grant = {**approved["operator_grants"][number - 1], "run": approved["run"], "reef_boot": approved["reef_boot"],
                     "maximum_starts": 1, "unit": unit, "uid": 981, "instance": post["instance"]}
            members[folder + "/opportunity.json"] = raw(grant)
            members[folder + "/bootstrap.json"] = raw({"record": grant, "unit": unit, "monotonic_ns": 50})
    members["management-final.json"] = raw({"units": final_units})
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE scope(run_id TEXT, reef_boot TEXT)")
        db.execute("INSERT INTO scope VALUES(?, ?)", (approved["run"], approved["reef_boot"]))
        db.execute("CREATE TABLE windows(operation TEXT PRIMARY KEY, state TEXT, unit TEXT, issued_ns INTEGER, due_ns INTEGER, "
                   "expires_ns INTEGER, issued_guest TEXT, delay_seconds INTEGER, width_seconds INTEGER, purpose TEXT, "
                   "claim_ns INTEGER, completed_ns INTEGER, invocation TEXT, completed_guest TEXT, revoked_ns INTEGER)")
        if with_followup:
            row = {"operation": operation, "state": "completed", "unit": unit, "issued_ns": 100,
                   "due_ns": 90_000_000_100, "expires_ns": 135_000_000_100,
                   "issued_guest": "00000000-0000-4000-8000-000000000002", "delay_seconds": 90,
                   "width_seconds": 45, "purpose": "visit-3", "claim_ns": 91_000_000_100,
                   "completed_ns": 92_000_000_100, "invocation": invocation, "completed_guest": boot, "revoked_ns": None}
            db.execute("INSERT INTO windows VALUES(" + ",".join("?" for _ in row) + ")", tuple(row.values()))
            pending = {**row, "state": "pending", "claim_ns": None, "completed_ns": None,
                       "invocation": None, "completed_guest": None}
            claimed = {**pending, "state": "claimed", "claim_ns": row["claim_ns"]}
            members["registrations.jsonl"] = raw({"scope": "boot-2", "row": pending})
            members["boot-3/consumed.json"] = raw({"claim": claimed, "index": 3})
        db.commit()
        members["windows.sqlite"] = db.serialize()
    quiet_start = 93_000_000_000 if with_followup else 10
    members["opportunity-replay.json"] = raw({"claims": {"visit-3": None} if with_followup else {}, "monotonic_ns": quiet_start})
    phases = ["before-control"] + ["expected execution"] * guest["visits"] + ["after-control"]
    watcher = {"verdict": "pass", "boot_id": approved["reef_boot"], "launcher_device": 1, "launcher_inode": 2,
               "events": [{"phase": phase, "pid": number + 10, "device": 1, "inode": 2,
                           "read": {"monotonic_ns": quiet_start + 30_000_000_000 if phase == "after-control"
                                    else 91_000_000_100 if number == 3 else number}}
                          for number, phase in enumerate(phases)],
               "controls": [{"phase": phase, "pid": pid, "exit_code": 0, "argv": ["qemu", "--version"]}
                            for phase, pid in (("before", 10), ("after", 11 + guest["visits"]))]}
    members["execution-watch.json"] = raw(watcher)
    members["quiet-observation.json"] = raw({"started": {"monotonic_ns": quiet_start},
                                             "finished": {"monotonic_ns": quiet_start + 25_000_000_000}})
    editions = sorted(name.removeprefix("after/return-") for name in members
                      if name.startswith("after/return-") and len(name) == len("after/return-") + 69)
    paths = ["/synthetic/B/return", "/synthetic/B/return/rule-offer.json", "/synthetic/B/return/editions", "/synthetic/B/head.json",
             *("/synthetic/B/return/editions/" + name for name in editions), "/synthetic/B/private/checkpoint.sqlite"]
    access = {role: [[role == "B", False]] * (len(paths) - 1) + [[role == "B", role == "B"]] for role in ("A", "B", "core")}
    members["privacy.json"] = raw({"paths": paths, "read_write": access, "expected_read_write": access, "probe_errors": {}, "verdict": "pass"})
    members["privacy-before.json"] = members["privacy.json"]
    members["runtime-cleanup.json"] = raw({"units_absent": True, "removed": True})
    return members, state, guest


class SyntheticRuntimeEvidenceTests(unittest.TestCase):
    def test_two_synthetic_visits_without_followup_satisfy_runtime_contract(self):
        result = verify.verify_live(*runtime_evidence())
        self.assertEqual((result["status"], result["starts"], result["single_use_grants"]), ("pass", 2, 2))

    def test_three_synthetic_visits_use_the_recorded_optional_opportunity(self):
        result = verify.verify_live(*runtime_evidence(with_followup=True))
        self.assertEqual((result["starts"], result["normal_exits"], result["single_use_grants"]), (3, 3, 3))

    def test_followup_completion_bound_to_another_invocation_is_rejected(self):
        members, state, guest = runtime_evidence(with_followup=True)
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(members["windows.sqlite"])
            db.execute("UPDATE windows SET invocation=?", ("ff" * 16,))
            db.commit()
            members["windows.sqlite"] = db.serialize()
        with self.assertRaisesRegex(verify.InvalidEvidence, "original launch"):
            verify.verify_live(members, state, guest)

    def test_missing_cleanup_expired_grant_privacy_or_extra_execution_is_rejected(self):
        controls = (("runtime-cleanup.json", lambda r: r.update(removed=False), "runtime"),
                    ("boot-2/bootstrap.json", lambda r: r.update(monotonic_ns=100), "validity"),
                    ("privacy.json", lambda r: r["read_write"]["A"][0].__setitem__(0, True), "access"),
                    ("execution-watch.json", lambda r: r["events"].insert(2, {"phase": "unexpected", "pid": 999}), "Execution"))
        for name, mutate, message in controls:
            with self.subTest(control=name):
                members, state, guest = runtime_evidence()
                record = json.loads(members[name])
                mutate(record)
                members[name] = raw(record)
                with self.assertRaisesRegex(verify.InvalidEvidence, message):
                    verify.verify_live(members, state, guest)

    def test_changed_source_binding_is_rejected_without_changing_repository_files(self):
        members, state, guest = runtime_evidence()
        approved = json.loads(members["approved-binding.json"])
        approved["source_files"]["experiments/legacy/g4_cognition/return_store.py"]["sha256"] = "00" * 32
        for phase in ("before", "after"):
            members[f"source-{phase}.json"] = raw(approved["source_files"])
        members["approved-binding.json"] = raw(approved)
        binding = json.loads(members["binding.json"])
        binding.update(approved_binding=approved, approved_binding_sha256=verify.digest(members["approved-binding.json"]))
        members["binding.json"] = raw(binding)
        with self.assertRaisesRegex(verify.InvalidEvidence, "frozen source"):
            verify.verify_live(members, state, guest)

    def test_missing_admission_source_control_or_privacy_observation_is_rejected(self):
        names = ("summary.json", "preflight-observation.json", "source-before.json", "source-after.json",
                 "entry-before.json", "entry-after.json", "enrolled-head-before.json", "execution-before.json",
                 "units-before.json", "guest-controls.json", "privacy-before.json")
        for name in names:
            with self.subTest(missing=name):
                members, state, guest = runtime_evidence()
                del members[name]
                with self.assertRaisesRegex(verify.InvalidEvidence, "Required evidence member"):
                    verify.verify_live(members, state, guest)


if __name__ == "__main__":
    unittest.main()
