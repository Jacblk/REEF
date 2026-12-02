"""Synthetic in-memory negative controls for the repaired live-run verifier."""

import base64
import copy
import json
import sqlite3
import unittest

import experiments.legacy.g4_cognition.verify_return_run as verifier


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def frame(origin, text):
    return {"event": "frame", "from": origin, "line": text}


class CompletenessTests(unittest.TestCase):
    def test_each_required_final_capture_is_required(self):
        complete = {name: b"{}" for name in verifier.FINAL_MEMBERS}
        verifier.require_final_members(complete)
        for name in verifier.FINAL_MEMBERS:
            with self.subTest(name=name), self.assertRaisesRegex(verifier.old.InvalidEvidence, "missing"):
                verifier.require_final_members({key: value for key, value in complete.items() if key != name})

    def test_historical_run_cannot_be_relabelled_complete(self):
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "fresh"):
            verifier.verify({}, {}, next(iter(verifier.OLD_RUNS)), "current-boot")


class ReasonTests(unittest.TestCase):
    def setUp(self):
        self.operation, self.invitation = "a" * 32, "b" * 32
        self.head, self.terms = "c" * 64, "d" * 64
        self.reason64 = base64.b64encode(verifier.REASON.encode()).decode()
        self.current = ["RES", "CURRENT", "6", self.head, "index", "source", "fern", "plan", "note",
                        "rule-op", verifier.RULE, "rule-sha", "contact", self.operation, self.invitation,
                        self.terms, self.reason64]
        self.receipt = ["RES", "DEFERRED", "6", self.operation, self.head, self.reason64]
        self.rows = [frame("guest", "G4 REQ OPEN"), frame("driver", " ".join(self.current)),
                     frame("guest", "G4 REQ LOOKUP_DEFER " + self.operation),
                     frame("driver", " ".join(self.receipt)), frame("guest", "G4 DONE recalled guest-boot")]
        self.members = {"after/head.json": encoded({"sha256": self.head}),
                        "after/return-" + self.head + ".json": encoded({"receipt": {
                            "operation": self.operation, "reason": verifier.REASON,
                            "invitation": self.invitation, "terms_sha256": self.terms,
                            "rule_version": verifier.RULE}})}

    def check(self):
        self.members["boot-3/exchange.jsonl"] = b"".join(map(encoded, self.rows))
        return verifier.verify_reason(self.members)

    def test_guest_recalled_matching_original_reason(self):
        result = self.check()
        self.assertTrue(result["guest_reached_recalled_after_comparison"])
        self.assertNotIn(verifier.REASON, json.dumps(result))

    def test_receipt_without_reason_fails(self):
        self.rows[3]["line"] = " ".join(self.receipt[:-1])
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "both"):
            self.check()

    def test_different_original_receipt_reason_fails(self):
        self.rows[3]["line"] = " ".join(self.receipt[:-1] + [base64.b64encode(b"changed").decode()])
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "reasons differ"):
            self.check()

    def test_matching_wrong_reasons_fail(self):
        wrong = base64.b64encode(b"changed").decode()
        self.rows[1]["line"] = " ".join(self.current[:-1] + [wrong])
        self.rows[3]["line"] = " ".join(self.receipt[:-1] + [wrong])
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "bound rule"):
            self.check()

    def test_done_before_original_query_fails(self):
        self.rows.insert(0, self.rows.pop())
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "out of order"):
            self.check()

    def test_recall_write_fails(self):
        self.rows.insert(-1, frame("guest", "G4 REQ SAVE_DEFER something"))
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "read-only"):
            self.check()


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.editions = ["a" * 64 + ".json", "b" * 64 + ".json"]
        self.paths = ["/synthetic/B/return", "/synthetic/B/return/rule-offer.json",
                      "/synthetic/B/return/editions", "/synthetic/B/head.json",
                      *["/synthetic/B/return/editions/" + name for name in self.editions],
                      "/synthetic/B/private/checkpoint.sqlite"]
        self.matrix = {role: [[role == "B", False]] * 6 + [[role == "B", role == "B"]]
                       for role in ("A", "B", "core")}
        self.record = {"paths": self.paths, "read_write": copy.deepcopy(self.matrix),
                       "expected_read_write": self.matrix, "probe_errors": {}, "verdict": "pass"}

    def check(self):
        members = {"after/return-" + name: b"{}" for name in self.editions}
        members["privacy.json"] = encoded(self.record)
        return verifier.verify_privacy(members)

    def test_sealed_editions_and_writable_private_checkpoint(self):
        self.assertEqual(self.check()["paths_checked"], 7)

    def test_foreign_read_cannot_be_hidden_by_pass_summary(self):
        self.record["read_write"]["A"][0][0] = True
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "matrix"):
            self.check()

    def test_missing_private_path_is_not_accepted(self):
        self.paths.pop()
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "omitted"):
            self.check()


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.run, self.boot = "e" * 32, "current-reef-boot"
        self.rows = []
        self.members = {}
        registrations = []
        for number in (2, 3):
            row = {"operation": str(number) * 32, "state": "completed", "unit": "unit-" + str(number),
                   "issued_ns": number, "due_ns": number + 100, "expires_ns": number + 200,
                   "issued_guest": "first-boot", "delay_seconds": 90 if number == 2 else 200,
                   "width_seconds": 45, "purpose": "visit-" + str(number), "claim_ns": number + 110,
                   "completed_ns": number + 120, "invocation": "invocation-" + str(number),
                   "completed_guest": "guest-" + str(number), "revoked_ns": None}
            self.rows.append(row)
            registrations.append({"row": dict(row, state="pending")})
            claim = dict(row, state="claimed", completed_ns=None, invocation=None, completed_guest=None)
            self.members[f"boot-{number}/post-release.json"] = encoded({
                "opportunity": row["operation"], "unit": row["unit"], "invocation": row["invocation"],
                "boot": row["completed_guest"]})
            self.members[f"boot-{number}/consumed.json"] = encoded({"claim": claim})
            self.members[f"due-claim-{number}.json"] = encoded({"claim": claim, "duplicate": None})
        self.members["registrations.jsonl"] = b"".join(map(encoded, registrations))

    def check(self, boot=None):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE scope(run_id,reef_boot)")
            db.execute("INSERT INTO scope VALUES(?,?)", (self.run, boot or self.boot))
            columns = list(self.rows[0])
            db.execute("CREATE TABLE windows(" + ",".join(columns) + ")")
            for row in self.rows:
                db.execute("INSERT INTO windows VALUES(" + ",".join("?" for _ in columns) + ")", list(row.values()))
            db.commit()
            self.members["windows.sqlite"] = db.serialize()
        return verifier.verify_ledger(self.members, self.run, self.boot)

    def test_original_launch_completions_match(self):
        self.assertEqual(self.check()["completed_opportunities"], 2)

    def test_other_reef_boot_fails(self):
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "another run or Reef boot"):
            self.check("old-boot")

    def test_an_extra_retained_window_fails(self):
        self.rows.append(dict(self.rows[-1], operation="f" * 32))
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "exactly two"):
            self.check()

    def test_wrong_completion_identity_fails(self):
        self.rows[-1]["invocation"] = "unrelated"
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "original launch"):
            self.check()


class EgressTests(unittest.TestCase):
    @staticmethod
    def raw(value):
        return "header\nheader\nlo:" + " ".join(map(str, [value, value, 0, 0, 0, 0, 0, 0,
                                                          value, value, 0, 0, 0, 0, 0, 0])) + "\n"

    def setUp(self):
        self.cuts = {}
        names = ("opening-control-start", "opening-control-end", "scored-start", "scored-end",
                 "closing-control-start", "closing-control-end")
        for number, (name, value) in enumerate(zip(names, (0, 1, 1, 1, 1, 2))):
            events = [{"event": "socket.sendto"}] * value
            self.cuts[name] = {"netdev_raw": self.raw(value), "counts": verifier.counters(self.raw(value)),
                               "scope": "gateway", "monotonic_ns": number, "gateway_inet_events": events}
        self.members = {"gateway-network.json": encoded({"original_netns": "original", "gateway_netns": "gateway",
                                                         "inherited_sockets": {}, "routes": {"v4": "[]", "v6": "[]"}})}
        provider = {str(number): {"sha256": str(number) * 64} for number in range(9)}
        for name in ("sources-before.json", "sources-after.json"):
            self.members[name] = encoded({"provider": provider})
        for number in (1, 2, 3):
            self.members[f"boot-{number}/network-scope.json"] = encoded({"gateway_netns": "gateway",
                                                                         "qemu_netns": "guest-" + str(number),
                                                                         "qemu_netdev_raw": self.raw(0)})

    def check(self):
        self.members.update({name + ".json": encoded(row) for name, row in self.cuts.items()})
        return verifier.verify_egress(self.members)

    def test_both_calibrations_surround_zero_scored_activity(self):
        self.assertEqual(self.check()["positive_controls"], 2)

    def test_missing_positive_calibration_fails(self):
        self.cuts["closing-control-end"] = dict(self.cuts["closing-control-start"])
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "positive control"):
            self.check()

    def test_scored_activity_cannot_be_hidden_in_counts(self):
        self.cuts["scored-end"]["netdev_raw"] = self.raw(2)
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "raw readings"):
            self.check()

    def test_scored_activity_fails_even_with_consistent_raw_counts(self):
        row = self.cuts["scored-end"]
        row["netdev_raw"], row["counts"] = self.raw(2), verifier.counters(self.raw(2))
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "during the measured interval"):
            self.check()


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.visits = [{"pid": value} for value in (11, 12, 13)]
        phases = ("before-control", "expected normal B execution", "expected normal B execution",
                  "expected normal B execution", "after-control")
        self.watcher = {"verdict": "pass", "boot_id": "reef-boot", "launcher_device": 1, "launcher_inode": 2,
                        "events": [{"phase": phase, "pid": number + 10, "device": 1, "inode": 2,
                                    "read": {"monotonic_ns": number}}
                                   for number, phase in enumerate(phases)],
                        "controls": [{"phase": "before", "pid": 10, "exit_code": 0, "argv": ["qemu", "--version"]},
                                     {"phase": "after", "pid": 14, "exit_code": 0, "argv": ["qemu", "--version"]}]}

    def test_exactly_three_executions_between_controls(self):
        self.assertEqual(verifier.verify_executions(self.watcher, self.visits, "reef-boot")["measured_executions"], 3)

    def test_unreported_extra_execution_fails(self):
        self.watcher["events"].insert(3, {"phase": "unexpected", "pid": 99})
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "additional executions"):
            verifier.verify_executions(self.watcher, self.visits, "reef-boot")

    def test_missing_positive_execution_control_fails(self):
        self.watcher["controls"].pop()
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "positive controls"):
            verifier.verify_executions(self.watcher, self.visits, "reef-boot")


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.binding = {"accounts": {"B": ["test-b", 981, 981]}, "run": "e" * 32, "reef_boot": "reef-boot"}
        self.visits = [{"normal_release_verified": True}] * 3
        self.members, final = {}, {}
        self.events = []
        for number in (1, 2, 3):
            unit = "unit-" + str(number)
            events = [{"event": "registered_b", "limits": {"memory.max": "536870912", "memory.swap.max": "0",
                                                              "pids.max": "32", "cpu.max": "100000 100000"},
                       "credentials": {"Uid": "981 981 981 981", "CapEff": "0000000000000000", "NoNewPrivs": "1"}},
                      {"event": "requested_normal_b_unit", "argv": ["qemu", "-m", "256", "-smp", "1"],
                       "properties": ["RuntimeMaxSec=100s", "Restart=no"]}]
            self.events.append(events)
            self.members[f"boot-{number}/post-release.json"] = encoded({"unit": unit, "instance": "instance-" + str(number)})
            final[unit] = {"properties": {"LoadState": "not-found", "MainPID": "0"}, "cgroup_present": False}
        self.members["management-final.json"] = encoded({"units": final})
        grant = {"run": self.binding["run"], "reef_boot": "reef-boot", "uid": 981, "unit": "unit-1",
                 "instance": "instance-1", "maximum_starts": 1, "ordinal": 1, "monotonic_ns": 1,
                 "expires_monotonic_ns": 3}
        self.members["boot-1/opportunity.json"] = encoded(grant)
        self.members["boot-1/bootstrap.json"] = encoded({"record": grant, "unit": "unit-1", "monotonic_ns": 2})

    def check(self):
        self.members.update({f"boot-{number}/events.jsonl": b"".join(map(encoded, events))
                             for number, events in enumerate(self.events, start=1)})
        return verifier.verify_resources(self.members, self.binding, self.visits)

    def test_bound_limits_and_original_releases(self):
        self.assertEqual(self.check()["normal_exits"], 3)

    def test_larger_actual_memory_limit_is_not_accepted(self):
        self.events[1][0]["limits"]["memory.max"] = "max"
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "resource or account"):
            self.check()

    def test_expired_bootstrap_is_not_accepted(self):
        consumed = json.loads(self.members["boot-1/bootstrap.json"])
        consumed["monotonic_ns"] = 3
        self.members["boot-1/bootstrap.json"] = encoded(consumed)
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "admitted identity or time"):
            self.check()


class IsolationTests(unittest.TestCase):
    def setUp(self):
        identity = lambda number: {"device": 1, "inode": number}
        head = {"generation": 6, "sha256": "a" * 64}
        head_digest = verifier.digest(encoded(head))
        self.bindings = {"enrolled_edition_sha256": "a" * 64, "enrolled_head_sha256": head_digest,
                         "enrolled_identity": {"B": identity(1), "entry": identity(2)},
                         "mounts": {label: {"source": "/synthetic/copy/" + label,
                                            **identity(number + 10), "mount_id": number + 20}
                                    for number, label in enumerate(("B", "entry"), start=1)}}
        self.before = {"format": "reef-g4-return-isolation-v1", "self_mount_namespace": "private",
                       "pid1_mount_namespace": "original", "mounts": {}, "enrolled": {},
                       "head": {"record": head, "sha256": head_digest}, "mountinfo_raw": ""}
        for number, label in enumerate(("B", "entry"), start=1):
            entries = {".": {"kind": "directory", "uid": 0, "gid": 0, "mode": 448,
                             **identity(number), "mtime_ns": 1, "ctime_ns": 1}}
            if label == "B":
                entries["head.json"] = {"kind": "file", "uid": 0, "gid": 981, "mode": 288,
                                        **identity(99), "mtime_ns": 1, "ctime_ns": 1,
                                        "bytes": len(encoded(head)), "sha256": head_digest}
            self.before["enrolled"][label] = {"root_identity": identity(number), "entries": entries,
                                                "tree_sha256": verifier.digest(encoded(entries).rstrip(b"\n"))}
            bound = self.bindings["mounts"][label]
            target = verifier.PRIVATE_TARGETS[label]
            raw = f"{bound['mount_id']} 1 0:1 /copy/{label} {target} rw - ext4 /dev/test rw\n"
            self.before["mountinfo_raw"] += raw
            self.before["mounts"][label] = {"target": target, "source": bound["source"], "mount_id": bound["mount_id"],
                                            "target_identity": identity(number + 10), "source_identity": identity(number + 10),
                                            "pid1_identity": identity(number),
                                            "mountinfo": verifier.mount_rows(raw)[0]}
        self.after = copy.deepcopy(self.before)

    def test_private_copies_leave_real_generation_six_unchanged(self):
        result = verifier.verify_isolation(self.before, self.after, self.bindings)
        self.assertTrue(result["real_enrolled_trees_unchanged"])

    def test_real_tree_metadata_change_fails(self):
        self.after["enrolled"]["B"]["entries"]["."]["mtime_ns"] += 1
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "changed"):
            verifier.verify_isolation(self.before, self.after, self.bindings)

    def test_same_namespace_is_not_isolation(self):
        self.before["self_mount_namespace"] = self.after["self_mount_namespace"] = "original"
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "separate mount"):
            verifier.verify_isolation(self.before, self.after, self.bindings)

    def test_private_mount_cannot_alias_the_real_tree(self):
        for snapshot in (self.before, self.after):
            snapshot["mounts"]["B"]["target_identity"] = self.bindings["enrolled_identity"]["B"]
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "private mount"):
            verifier.verify_isolation(self.before, self.after, self.bindings)

    def test_raw_mount_propagation_is_not_hidden_by_derived_record(self):
        for snapshot in (self.before, self.after):
            snapshot["mountinfo_raw"] = snapshot["mountinfo_raw"].replace(" rw - ", " rw shared:10 - ")
        with self.assertRaisesRegex(verifier.old.InvalidEvidence, "propagation"):
            verifier.verify_isolation(self.before, self.after, self.bindings)


if __name__ == "__main__":
    unittest.main()
