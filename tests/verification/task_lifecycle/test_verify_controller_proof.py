"""Independent audits of real local guest-controller captures."""

from contextlib import closing
import copy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from tests.experiments.task_lifecycle.test_task_controller import capture_controller_local
from verification.task_lifecycle.verify_controller_proof import audit


class ControllerProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="reef-controller-proof-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.captures = {}
        for choice in (None, "defer", "decline"):
            name = choice or "perform"
            cls.captures[name] = Path(cls.temp.name) / name
            capture_controller_local(cls.captures[name], choice)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reef-controller-proof-copy-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "proof"
        shutil.copytree(self.captures["perform"], self.root)

    def use_capture(self, name):
        shutil.rmtree(self.root)
        shutil.copytree(self.captures[name], self.root)

    def reseal(self, name):
        manifest_path = self.root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        raw = (self.root / name).read_bytes()
        manifest["members"][name] = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
        manifest_path.write_bytes(self.encoded(manifest))

    def update_json(self, name, modify):
        path = self.root / name
        value = json.loads(path.read_bytes())
        modify(value)
        path.write_bytes(self.encoded(value))
        self.reseal(name)

    def rewrite_history(self, mutate):
        path = self.root / "memory/task.sqlite"
        with closing(sqlite3.connect(path)) as database:
            rows = database.execute(
                "SELECT version,operation,request,receipt FROM events ORDER BY version").fetchall()
            binding = json.loads(database.execute("SELECT binding FROM meta").fetchone()[0])
            records = [[version, operation, json.loads(request), json.loads(receipt)]
                       for version, operation, request, receipt in rows]
            mutate(records, binding)
            previous = self.digest({"format": "reef-task-ledger-v1", "binding": binding})
            for version, operation, request, receipt in records:
                receipt["request_sha256"] = self.digest(request)
                receipt["previous_head_sha256"] = previous
                receipt["head_sha256"] = self.digest(
                    {key: value for key, value in receipt.items() if key != "head_sha256"})
                previous = receipt["head_sha256"]
                database.execute("UPDATE events SET operation=?,request=?,receipt=? WHERE version=?",
                                 (operation, self.encoded(request).decode(),
                                  self.encoded(receipt).decode(), version))
            database.execute("UPDATE meta SET head=?", (previous,))
            database.commit()
        self.reseal("memory/task.sqlite")

    @staticmethod
    def encoded(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

    @classmethod
    def digest(cls, value):
        return sha256(cls.encoded(value)).hexdigest()

    def test_perform_passes_only_substituted_gates(self):
        result = audit(self.root)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["task_state"], "completed")
        self.assertEqual(result["gates"], {
            "sealed_source": True, "functional": True,
            "native": False, "habitat": False, "provider": False,
        })
        self.assertEqual(result["pending"], ["native", "habitat", "provider"])
        incomplete = audit(self.root, require_live=True)
        self.assertEqual(incomplete["status"], "incomplete")
        self.assertEqual(incomplete["pending"], ["native", "habitat", "provider"])

    def test_resealed_completion_readback_must_match_the_original_task(self):
        baseline = audit(self.root)
        self.assertEqual(baseline["status"], "pass", baseline)
        foreign_task = json.loads((self.root / "manifest.json").read_bytes())["run_id"]
        mutations = (
            ("task_identity", lambda task: task.update(task_id=foreign_task)),
            ("binding", lambda task: task["binding"].update(task_id=foreign_task)),
            ("decision", lambda task: task["decision"].update(choice="decline")),
            ("original_intents", lambda task: task.update(intents={})),
            ("observations", lambda task: task.update(observations=[])),
            ("candidate", lambda task: task["candidate"].update(operation="sum")),
            ("result", lambda task: task["result"].update(value=999)),
            ("delivery", lambda task: task.update(delivery=None)),
            ("acknowledgement", lambda task: task.update(acknowledgement=None)),
            ("checkpoint", lambda task: task.update(checkpoint=None)),
            ("version_type", lambda task: task.update(version=float(task["version"]))),
            ("reference_version_type", lambda task: task["binding"]["request_ref"].update(version=True)),
            ("result_number_type", lambda task: task["result"].update(value=-1.0)),
            ("history_version_type", lambda task: task["history"][0].update(version=True)),
            ("missing_field", lambda task: task.pop("result")),
            ("unexpected_field", lambda task: task.update(unrecorded_state=True)),
        )
        for label, mutate in mutations:
            with self.subTest(readback_field=label):
                self.use_capture("perform")
                self.update_json("completion-readback.json", mutate)
                result = self.assert_rejected_after_reseal()
                self.assertFalse(result["gates"]["functional"], result)

    def test_defer_and_decline_are_bounded_terminal_outcomes(self):
        for choice, state in (("defer", "deferred"), ("decline", "declined")):
            with self.subTest(choice=choice):
                self.use_capture(choice)
                result = audit(self.root)
                self.assertEqual(result["status"], "pass", result)
                self.assertEqual(result["task_state"], state)
                self.assertEqual(result["gates"], {
                    "sealed_source": True, "functional": True,
                    "native": False, "habitat": False, "provider": False,
                })
                self.assertEqual(result["pending"], ["native", "habitat", "provider"])
                self.assertEqual(audit(self.root, require_live=True)["status"], "incomplete")
                events = [json.loads(line) for line in (self.root / "events.jsonl").read_bytes().splitlines()]
                b_events = [row for row in events if row["principal"] == "B"]
                self.assertEqual(len(b_events), 7)
                self.assertEqual([row["request"]["method"] for row in b_events],
                                 ["describe", "execute", "execute", "execute", "execute", "execute", "execute"])
                self.assertEqual([row["request"].get("capability") for row in b_events],
                                 [None, "memory", "memory", "rules", "messaging", "memory", "memory"])
                self.assertFalse(any(row["request"].get("capability") in ("cognition", "wakeup")
                                     for row in b_events))
                self.assertFalse(any(row["request"].get("command", {}).get("action") == "send_result"
                                     for row in b_events))
                self.assertEqual({path.name for path in (self.root / "cognition").iterdir()}, {"grant.json"})
                with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as database:
                    self.assertEqual(database.execute("SELECT * FROM windows").fetchall(), [])

    def assert_rejected_after_reseal(self):
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertTrue(result["gates"]["sealed_source"], result)
        self.assertFalse(result["gates"]["native"] or result["gates"]["habitat"]
                         or result["gates"]["provider"], result)
        return result

    def test_local_capture_contains_challenge_binding(self):
        rows = [json.loads(line) for line in (self.root / "guest-frames.jsonl").read_bytes().splitlines()]
        boots = json.loads((self.root / "boots.json").read_bytes())
        for boot in boots:
            frames = [row["line"] for row in rows if row.get("visit") == boot["visit"]
                      and row.get("event") == "frame"]
            self.assertEqual(frames[0], f"G4 READY {boot['guest_boot']} fixture")
            self.assertTrue(frames[1].startswith("CHALLENGE "))
            nonce = frames[1].split()[1]
            self.assertEqual(frames[2], f"G4 CHALLENGE {nonce} {boot['guest_boot']}")

    def test_local_capture_contains_original_memory_and_message_recovery(self):
        events = [json.loads(line) for line in (self.root / "events.jsonl").read_bytes().splitlines()]
        candidate = next(row for row in events if row["request"].get("capability") == "memory"
                         and row["request"].get("command", {}).get("arguments", {}).get("event") == "candidate")
        self.assertEqual(candidate["response"]["status"], "unknown")
        self.assertTrue(any(row["request"].get("method") == "lookup"
                            and row["request"].get("operation") == candidate["response"]["operation"]
                            and row["response"]["status"] == "known" and row["sequence"] > candidate["sequence"]
                            for row in events))
        delivery = next(row for row in events if row["request"].get("capability") == "messaging"
                        and row["request"].get("command", {}).get("action") == "send_result")
        self.assertEqual(delivery["response"]["status"], "unknown")
        self.assertTrue(any(row["request"].get("method") == "lookup"
                            and row["request"].get("operation") == delivery["response"]["operation"]
                            and row["response"]["status"] == "known" and row["sequence"] > delivery["sequence"]
                            for row in events))

    def test_driver_rpc_echo_cannot_replace_guest_origin(self):
        path = self.root / "guest-frames.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        request_index = next(index for index, row in enumerate(rows)
                             if row.get("line", "").startswith("G4 REQ "))
        header = rows[request_index]["line"]
        count = int(header.split()[-1])
        end = request_index + count + 1
        replacement = [
            {"visit": 1, "event": "frame", "from": "driver", "line": header.replace("G4 REQ", "RPC", 1)},
            {"visit": 1, "event": "frame", "from": "guest", "line": header.replace("G4 REQ", "G4 RPC", 1)},
        ]
        for row in rows[request_index + 1:end]:
            line = row["line"].replace("G4 DATA", "DATA", 1)
            replacement.append({"visit": 1, "event": "frame", "from": "driver", "line": line})
            replacement.append({"visit": 1, "event": "frame", "from": "guest", "line": "G4 " + line})
        correlation = header.split()[2]
        replacement.extend([
            {"visit": 1, "event": "frame", "from": "driver", "line": "END " + correlation},
            {"visit": 1, "event": "frame", "from": "guest", "line": "G4 END " + correlation},
        ])
        rows[request_index:end + 1] = replacement
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("guest-frames.jsonl")
        self.assert_rejected_after_reseal()

    def test_host_preconstructed_request_summary_cannot_replace_raw_frames(self):
        path = self.root / "guest-frames.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        request_index = next(index for index, row in enumerate(rows)
                             if row.get("line", "").startswith("G4 REQ "))
        count = int(rows[request_index]["line"].split()[-1])
        del rows[request_index:request_index + count + 2]
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("guest-frames.jsonl")
        self.assert_rejected_after_reseal()

    def test_missing_challenge_is_rejected(self):
        path = self.root / "guest-frames.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        del rows[:3]
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("guest-frames.jsonl")
        self.assert_rejected_after_reseal()

    def test_missing_original_memory_or_message_lookup_is_rejected(self):
        for capability, action in (("memory", "transition"), ("messaging", "send_result")):
            with self.subTest(capability=capability):
                self.use_capture("perform")
                path = self.root / "events.jsonl"
                events = [json.loads(line) for line in path.read_bytes().splitlines()]
                if capability == "memory":
                    target = next(row for row in events if row["request"].get("capability") == "memory"
                                  and row["request"].get("command", {}).get("arguments", {}).get("event") == "candidate")
                else:
                    target = next(row for row in events if row["request"].get("capability") == "messaging"
                                  and row["request"].get("command", {}).get("action") == action)
                reference = target["response"]["operation"]
                events = [row for row in events if not (row["request"].get("method") == "lookup"
                          and row["request"].get("operation") == reference and row["sequence"] > target["sequence"])]
                for index, row in enumerate(events, 1):
                    row["sequence"] = index
                path.write_bytes(b"\n".join(self.encoded(row) for row in events) + b"\n")
                self.reseal("events.jsonl")
                self.assert_rejected_after_reseal()

    def test_additional_conflicting_original_lookup_is_rejected(self):
        for capability in ("memory", "messaging", "cognition"):
            with self.subTest(capability=capability):
                self.use_capture("perform")
                path = self.root / "events.jsonl"
                events = [json.loads(line) for line in path.read_bytes().splitlines()]
                if capability == "memory":
                    target = next(row for row in events if row["request"].get("capability") == "memory"
                                  and row["request"].get("command", {}).get("arguments", {}).get("event") == "candidate")
                elif capability == "messaging":
                    target = next(row for row in events if row["request"].get("capability") == "messaging"
                                  and row["request"].get("command", {}).get("action") == "send_result")
                else:
                    target = next(row for row in events if row["request"].get("capability") == "cognition"
                                  and row["request"].get("command", {}).get("action") == "submit")
                reference = target["response"]["operation"]
                original = next(row for row in events if row["request"].get("method") == "lookup"
                                and row["request"].get("operation") == reference
                                and row["sequence"] > target["sequence"])
                conflict = copy.deepcopy(original)
                conflict["response"]["result"] = {"conflicting": True}
                events.insert(events.index(original) + 1, conflict)
                for index, row in enumerate(events, 1):
                    row["sequence"] = index
                path.write_bytes(b"\n".join(self.encoded(row) for row in events) + b"\n")
                self.reseal("events.jsonl")
                result = self.assert_rejected_after_reseal()
                expected = {"memory": "Committed memory reply did not recover by original lookup",
                            "messaging": "Committed result reply did not recover by original lookup",
                            "cognition": "Original cognition did not recover by lookup after the lost reply"}
                self.assertEqual(result["errors"], [expected[capability]])

    def test_changed_controller_hash_is_rejected(self):
        path = self.root / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["controller_sha256"] = "00" * 32
        path.write_bytes(self.encoded(manifest))
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["gates"]["sealed_source"])
        self.assertEqual(result["errors"], ["Frozen controller source digest differs"])

    def test_resealed_decision_basis_change_is_rejected(self):
        def mutate(records, binding):
            for request, receipt in ((records[0][2], records[0][3]),):
                changed = "00" * 32
                request["data"]["basis"]["task_id"] = changed
                receipt["data"]["basis"]["task_id"] = changed
        self.rewrite_history(mutate)
        result = self.assert_rejected_after_reseal()
        self.assertEqual(result["errors"], ["Persisted decision basis differs"])

    def test_resealed_authorized_history_change_is_rejected(self):
        def mutate(records, binding):
            record = next(row for row in records if row[3]["event"] == "observation"
                          and row[3]["data"]["slot"] == "cognition")
            operation = binding["controller"]["operations"]["op:memory:waiting:1"]
            record[1] = operation
            record[3]["operation_id"] = operation
        self.rewrite_history(mutate)
        result = self.assert_rejected_after_reseal()
        self.assertEqual(result["errors"], ["Task history operation is outside its authorized catalogue entry"])

    def test_resealed_result_arithmetic_and_exact_ack_are_enforced(self):
        for kind in ("result", "acknowledgement"):
            with self.subTest(kind=kind):
                self.use_capture("perform")
                def mutate(records, binding):
                    record = next(row for row in records if row[3]["event"] == kind)
                    for value in (record[2]["data"], record[3]["data"]):
                        if kind == "result":
                            value["value"] = 46
                            value["result_sha256"] = self.digest({"operation": "compare", "value": 46})
                        else:
                            value["result_sha256"] = "00" * 32
                self.rewrite_history(mutate)
                self.assert_rejected_after_reseal()

    def test_resealed_missing_cognition_reply_loss_is_rejected(self):
        path = self.root / "guest-frames.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows = [row for row in rows if row.get("event") != "guest-reply-withheld"]
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("guest-frames.jsonl")
        self.assert_rejected_after_reseal()

    def test_terminal_added_session_effects_are_rejected(self):
        for choice in ("defer", "decline"):
            for capability, action, operation in (
                    ("cognition", "submit", "cognition"),
                    ("wakeup", "register", "visit-2"),
                    ("messaging", "send_result", "result")):
                with self.subTest(choice=choice, capability=capability):
                    self.use_capture(choice)
                    path = self.root / "events.jsonl"
                    events = [json.loads(line) for line in path.read_bytes().splitlines()]
                    manifest = json.loads((self.root / "manifest.json").read_bytes())
                    event = copy.deepcopy(events[-1])
                    event["sequence"] = len(events) + 1
                    event["request"] = {"method": "execute", "capability": capability, "command": {
                        "version": 1, "action": action, "operation_id": manifest["operations"][operation],
                        "arguments": {},
                    }}
                    event["response"] = {"status": "rejected", "reason": "fabricated",
                                         "operation": None, "result": None}
                    events.append(event)
                    path.write_bytes(b"\n".join(self.encoded(row) for row in events) + b"\n")
                    self.reseal("events.jsonl")
                    self.assert_rejected_after_reseal()

    def test_terminal_cognition_artifacts_and_windows_are_rejected(self):
        for choice in ("defer", "decline"):
            for artifact in ("reservation.json", "provider-response.json"):
                with self.subTest(choice=choice, artifact=artifact):
                    self.use_capture(choice)
                    relative = "cognition/" + artifact
                    (self.root / relative).write_bytes(b"{}")
                    self.reseal(relative)
                    self.assert_rejected_after_reseal()
            with self.subTest(choice=choice, effect="wakeup-row"):
                self.use_capture(choice)
                manifest = json.loads((self.root / "manifest.json").read_bytes())
                boot = json.loads((self.root / "boots.json").read_bytes())[0]["guest_boot"]
                with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as database:
                    database.execute(
                        "INSERT INTO windows (purpose,operation,state,issued_guest,completed_guest,"
                        "issued_ns,due_ns,claim_ns,expires_ns,completed_ns,unit,invocation,"
                        "delay_seconds,width_seconds,revoked_ns) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("visit-2", manifest["operations"]["visit-2"], "completed", boot, boot,
                         1, 2, 3, 100, 4, "fabricated.service", "00" * 32, 5, 180, None))
                    database.commit()
                self.reseal("wakeup.sqlite")
                self.assert_rejected_after_reseal()

    def test_manifest_labels_cannot_promote_substituted_evidence(self):
        for mode, provider_mode in (("native", "substituted"), ("habitat", "substituted"),
                                    ("substituted", "live")):
            with self.subTest(branch="perform", mode=mode, provider_mode=provider_mode):
                self.use_capture("perform")
                path = self.root / "manifest.json"
                manifest = json.loads(path.read_bytes())
                manifest.update(mode=mode, provider_mode=provider_mode)
                path.write_bytes(self.encoded(manifest))
                result = audit(self.root, require_live=True)
                self.assertEqual(result["status"], "fail", result)
                self.assertFalse(result["gates"]["native"] or result["gates"]["habitat"]
                                 or result["gates"]["provider"])
        for choice in ("defer", "decline"):
            for mode, provider_mode in (("native", "substituted"), ("habitat", "live"),
                                        ("substituted", "live")):
                with self.subTest(branch=choice, mode=mode, provider_mode=provider_mode):
                    self.use_capture(choice)
                    path = self.root / "manifest.json"
                    manifest = json.loads(path.read_bytes())
                    manifest.update(mode=mode, provider_mode=provider_mode)
                    path.write_bytes(self.encoded(manifest))
                    result = audit(self.root, require_live=True)
                    self.assertEqual(result["status"], "fail", result)
                    self.assertFalse(result["gates"]["native"] or result["gates"]["habitat"]
                                     or result["gates"]["provider"])

    def test_local_windows_complete_under_the_next_authenticated_boot(self):
        boots = json.loads((self.root / "boots.json").read_bytes())
        with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as database:
            for index in (2, 3):
                completed, = database.execute(
                    "SELECT completed_guest FROM windows WHERE purpose=?", ("visit-" + str(index),)).fetchone()
                self.assertEqual(completed, boots[index - 1]["guest_boot"])

    def test_resealed_window_completion_guest_is_rejected(self):
        boots = json.loads((self.root / "boots.json").read_bytes())
        with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as database:
            database.execute("UPDATE windows SET completed_guest=?", (boots[0]["guest_boot"],))
            database.commit()
        self.reseal("wakeup.sqlite")
        self.assert_rejected_after_reseal()

    def test_missing_visit_session_events_return_structured_failure(self):
        path = self.root / "events.jsonl"
        events = [json.loads(line) for line in path.read_bytes().splitlines()]
        events = [row for row in events if not (row["principal"] == "B" and row["visit"] == 2)]
        for index, row in enumerate(events, 1):
            row["sequence"] = index
        path.write_bytes(b"\n".join(self.encoded(row) for row in events) + b"\n")
        self.reseal("events.jsonl")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["errors"], ["Session visit has no B events"])

    def test_native_transport_reconstructs_a_worker_calls(self):
        manifest_path = self.root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["mode"] = "native"
        manifest["operations"]["bootstrap"] = "f" * 32
        for identity in manifest["identities"].values():
            identity["groups"] = []
        manifest_path.write_bytes(self.encoded(manifest))
        boots = json.loads((self.root / "boots.json").read_bytes())
        for boot in boots:
            boot["mode"] = "native"
        (self.root / "boots.json").write_bytes(self.encoded(boots))
        self.reseal("boots.json")
        events = [json.loads(line) for line in (self.root / "events.jsonl").read_bytes().splitlines()]
        a_events = [row for row in events if row["principal"] == "A"]
        transports, workers = [], []
        for index, event in enumerate(a_events):
            request = copy.deepcopy(event["request"])
            request.pop("capability", None)
            transport_id = f"{index + 1:032x}"
            context = {"principal": "A", "scope": manifest["scope"],
                       "guest_boot": boots[0]["guest_boot"]}
            transports.append({"started_ns": (index + 1) * 1_000_000_000,
                               "finished_ns": (index + 2) * 1_000_000_000,
                "peer": {"uid": 1001, "gid": 1001, "pid": 100 if index == 0 else 102},
                "request_raw": self.encoded({"transport_id": transport_id, "request": request}).decode(),
                "response": {"transport_id": transport_id, "context": context,
                             "response": copy.deepcopy(event["response"])}})
            if index in (0, 2):
                phase = "request" if index == 0 else "acknowledge"
                workers.append({"role": "A", "purpose": phase, "returncode": 0, "stderr": "",
                    "request": {"mode": "a_worker", "socket": "/run/reef-task-" + manifest["run_id"] + "/messages.sock",
                                "context": copy.deepcopy(context), "task_id": manifest["task_id"],
                                "fixture_sha256": manifest["fixture_sha256"], "phase": phase},
                    "requested_uid": 1001, "requested_gid": 1001,
                    "observed_identity": {"uid": 1001, "gid": 1001, "groups": [], "pid": 100 + index},
                    "started_ns": 0, "finished_ns": 10_000_000_000,
                    "stdout": self.encoded({"identity": {"uid": 1001, "gid": 1001, "groups": [], "pid": 100 + index},
                                            "response": event["response"]}).decode(),
                    "reply": copy.deepcopy(event["response"])})
        (self.root / "message-transport.jsonl").write_bytes(
            b"\n".join(self.encoded(row) for row in transports) + b"\n")
        self.reseal("message-transport.jsonl")
        (self.root / "workers.jsonl").write_bytes(
            b"\n".join(self.encoded(row) for row in workers) + b"\n")
        self.reseal("workers.jsonl")
        b_events = [row for row in events if row["principal"] == "B"]
        for index, row in enumerate(b_events, 1):
            row["sequence"] = index
        (self.root / "events.jsonl").write_bytes(
            b"\n".join(self.encoded(row) for row in b_events) + b"\n")
        self.reseal("events.jsonl")
        for visit, event, timestamp in ((1, "authenticated_guest", "1970-01-01T00:00:02+00:00"),
                                        (2, "released_original_b", "1970-01-01T00:00:02+00:00"),
                                        (3, "authenticated_guest", "1970-01-01T00:00:04+00:00")):
            (self.root / f"boot-{visit}").mkdir()
            (self.root / f"boot-{visit}/events.jsonl").write_bytes(
                self.encoded({"event": event, "new_york": timestamp}) + b"\n")
            self.reseal(f"boot-{visit}/events.jsonl")
        for name in ("entry-before.json", "entry-after.json"):
            self.update_json(name, lambda value: value.update(fixture={"bytes": 0, "sha256": "00" * 32}))
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertTrue(result["gates"]["functional"], result)
        self.assertNotEqual(result["errors"], ["Bounded A worker observations differ"])

    def test_file_a_events_cannot_bypass_native_transport_checks(self):
        self.test_native_transport_reconstructs_a_worker_calls()
        original = self.captures["perform"] / "events.jsonl"
        original_events = [json.loads(line) for line in original.read_bytes().splitlines()]
        transport_context = json.loads((self.root / "message-transport.jsonl").read_bytes().splitlines()[0])["response"]["context"]
        for event in original_events:
            if event["principal"] == "A":
                event["guest_boot"] = transport_context["guest_boot"]
        (self.root / "events.jsonl").write_bytes(
            b"\n".join(self.encoded(row) for row in original_events) + b"\n")
        self.reseal("events.jsonl")
        result = audit(self.root)
        self.assertTrue(result["gates"]["functional"], result)
        path = self.root / "message-transport.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows[-1]["peer"]["pid"] = 999
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("message-transport.jsonl")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)

    def test_native_transport_rejects_mixed_session_context(self):
        self.test_native_transport_reconstructs_a_worker_calls()
        path = self.root / "message-transport.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows[-1]["response"]["context"]["guest_boot"] = "22222222-2222-4222-8222-222222222222"
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("message-transport.jsonl")
        worker_path = self.root / "workers.jsonl"
        workers = [json.loads(line) for line in worker_path.read_bytes().splitlines()]
        workers[-1]["request"]["context"]["guest_boot"] = "22222222-2222-4222-8222-222222222222"
        worker_path.write_bytes(b"\n".join(self.encoded(row) for row in workers) + b"\n")
        self.reseal("workers.jsonl")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["errors"], ["A worker Session context differs"])

    def test_native_transport_rejects_split_ack_worker(self):
        self.test_native_transport_reconstructs_a_worker_calls()
        path = self.root / "message-transport.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows[-1]["peer"]["pid"] = 999
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("message-transport.jsonl")
        worker_path = self.root / "workers.jsonl"
        workers = [json.loads(line) for line in worker_path.read_bytes().splitlines()]
        for worker in workers:
            worker["observed_identity"]["pid"] = 999
            output = json.loads(worker["stdout"])
            output["identity"]["pid"] = 999
            worker["stdout"] = self.encoded(output).decode()
        worker_path.write_bytes(b"\n".join(self.encoded(row) for row in workers) + b"\n")
        self.reseal("workers.jsonl")
        self.assert_rejected_after_reseal()

    def test_native_transport_rejects_late_ack(self):
        self.test_native_transport_reconstructs_a_worker_calls()
        path = self.root / "message-transport.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows[-1]["started_ns"] = 5_000_000_000
        rows[-1]["finished_ns"] = 6_000_000_000
        path.write_bytes(b"\n".join(self.encoded(row) for row in rows) + b"\n")
        self.reseal("message-transport.jsonl")
        result = audit(self.root)
        self.assertEqual(result["errors"], ["A worker request or acknowledgement is outside its Habitat visit sequence"])

    def test_native_worker_crash_cannot_count_as_an_explicit_denial(self):
        self.test_native_transport_reconstructs_a_worker_calls()
        manifest_path = self.root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["mode"] = "native"
        manifest["operations"]["bootstrap"] = "f" * 32
        for identity in manifest["identities"].values():
            identity["groups"] = []
        manifest_path.write_bytes(self.encoded(manifest))
        boots = json.loads((self.root / "boots.json").read_bytes())
        for boot in boots:
            boot["mode"] = "native"
        (self.root / "boots.json").write_bytes(self.encoded(boots))
        self.reseal("boots.json")
        with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as database:
            for index, boot in enumerate(boots[1:], 2):
                database.execute("UPDATE windows SET completed_guest=? WHERE purpose=?",
                                 (boot["guest_boot"], "visit-" + str(index)))
            database.commit()
        self.reseal("wakeup.sqlite")
        for name in ("entry-before.json", "entry-after.json"):
            self.update_json(name, lambda value: value.update(
                fixture={"bytes": 0, "sha256": "00" * 32}))
        identity = manifest["identities"]["Core"]
        denial = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
        worker = {"role": "Core", "purpose": "negative", "returncode": 7, "stderr": "",
                  "stdout": json.dumps({"identity": identity, "response": denial}),
                  "expected_response": denial}
        workers = [json.loads(line) for line in (self.root / "workers.jsonl").read_bytes().splitlines()]
        workers.append(worker)
        (self.root / "workers.jsonl").write_bytes(b"\n".join(self.encoded(row) for row in workers) + b"\n")
        self.reseal("workers.jsonl")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertFalse(result["gates"]["native"])
        self.assertEqual(result["errors"], ["A failed/timed-out worker cannot establish permission denial"])

    def test_resealed_preservation_change_is_rejected(self):
        self.update_json("enrolled-after.json", lambda value: value.update(
            fabricated={"bytes": 0, "sha256": "00" * 32}))
        self.assert_rejected_after_reseal()

    def test_cli_json_and_exit_codes(self):
        script = Path(__file__).resolve().parents[3] / "verification/task_lifecycle/verify_controller_proof.py"
        for name, state in (("perform", "completed"), ("defer", "deferred"), ("decline", "declined")):
            with self.subTest(name=name):
                self.use_capture(name)
                completed = subprocess.run(
                    [sys.executable, "-B", str(script), str(self.root)],
                    cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=30)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)
                self.assertEqual(result["status"], "pass")
                self.assertEqual(result["task_state"], state)
                self.assertEqual(result["pending"], ["native", "habitat", "provider"])
                incomplete = subprocess.run(
                    [sys.executable, "-B", str(script), str(self.root), "--require-live"],
                    cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=30)
                self.assertEqual(incomplete.returncode, 1, incomplete.stderr)
                self.assertEqual(json.loads(incomplete.stdout)["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
