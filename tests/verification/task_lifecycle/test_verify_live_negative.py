"""Negative proof controls; generated observations are not native evidence."""

from contextlib import closing
from copy import deepcopy
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from verification.task_lifecycle.verify_recovery_proof import InvalidProof, canonical, decoded, digest
from verification.task_lifecycle.verify_live_negative import cognition_observation, containment, effect_inventory, native_identity, negative_control, provider_observation, raw_guest_frames, sealed, terminal_replay
import tests.verification.task_lifecycle.test_verify_live_recovery as native_fixture


class NegativeProviderProofTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-negative-provider-proof-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        (self.root / "cognition").mkdir()
        self.run = {
            "run_id": "12" * 16, "task_id": "34" * 16, "scope": "run:boot",
            "fixture": {"allowed_operations": ["compare", "sum"], "measurements": [17, 29]},
            "operations": {"cognition": "56" * 16},
        }
        prompt = ('Choose one operation for the synthetic measurements. Return only JSON '
                  'with exactly one field, for example {"operation":"compare"}. '
                  'Supported operations are compare and sum. Do not return code or instructions. '
                  'Synthetic input: ' + canonical(self.run["fixture"]).decode("ascii"))
        self.body = canonical({"model": "gpt-6-luna", "messages": [{"role": "user", "content": prompt}],
                               "max_completion_tokens": 128, "reasoning_effort": "none", "stream": False,
                               "store": False, "service_tier": "default"})
        grant = {"grant_id": "78" * 16, "authorized": True, "rights": {"synthetic": True},
                 "provider": "OpenAI", "host": "api.openai.com", "route": "/v1/chat/completions",
                 "model": "gpt-6-luna", "scope": self.run["scope"], "task_id": self.run["task_id"],
                 "fixture_sha256": digest(self.run["fixture"]), "source_sha256": "ab" * 32,
                 "rule_sha256": "cd" * 32, "projection": self.run["fixture"], "max_calls": 1,
                 "request_sha256": hashlib.sha256(self.body).hexdigest(), "not_before": 10, "expires_at": 100,
                 "input_token_limit": 4096, "output_token_limit": 128, "spending_limit_nusd": 10000000}
        self.run["provider_grant"] = grant
        self.guests = [{"guest_boot": "fixture-guest"}]
        self.write("grant.json", grant)
        self.write("reservation.json", {
            "operation_id": self.run["operations"]["cognition"], "calls": 1,
            "grant_sha256": digest(grant), "principal": "B", "scope": self.run["scope"],
            "guest_boot": "fixture-guest", "request_sha256": grant["request_sha256"],
            "arguments_sha256": digest({key: grant[key] for key in
                ("task_id", "fixture_sha256", "source_sha256", "rule_sha256", "projection")}),
            "reserved_at": 20, "input_tokens": 4096, "output_tokens": 128, "spending_nusd": 10000000,
        })
        (self.root / "cognition/request-body.raw").write_bytes(self.body)
        self.write("send-enter.json", {"method": "POST", "host": "api.openai.com",
            "route": "/v1/chat/completions", "body_sha256": grant["request_sha256"], "body_bytes": len(self.body)})
        self.write("send-return.json", {"completed_tls_writes": 1})
        self.write("tls.json", {"server_name": "api.openai.com", "tls_version": "TLSv1.3",
                                "certificate_sha256": "ef" * 32})

    def write(self, name, value):
        (self.root / "cognition" / name).write_bytes(canonical(value))

    def test_sent_without_outcome_is_a_bounded_unknown_provider_observation(self):
        self.assertEqual(provider_observation(self.root, self.run, self.guests, "F2U"), 1)
        for name, value in (("outcome.json", {"status": "known"}),
                            ("provider-response.json", {}), ("response-headers.json", {"status": 200})):
            with self.subTest(name=name):
                self.write(name, value)
                with self.assertRaises(InvalidProof):
                    provider_observation(self.root, self.run, self.guests, "F2U")
                (self.root / "cognition" / name).unlink()

    def test_unknown_cannot_hide_a_second_tls_write_or_missing_send_evidence(self):
        self.write("send-return.json", {"completed_tls_writes": 2})
        with self.assertRaises(InvalidProof):
            provider_observation(self.root, self.run, self.guests, "F2U")
        self.write("send-return.json", {"completed_tls_writes": 1})
        (self.root / "cognition/tls.json").unlink()
        with self.assertRaises((InvalidProof, FileNotFoundError)):
            provider_observation(self.root, self.run, self.guests, "F2U")


class NegativeBindingTests(unittest.TestCase):
    def test_unpinned_or_substituted_binding_is_rejected_before_native_claims(self):
        with tempfile.TemporaryDirectory(prefix="reef-negative-binding-") as folder:
            root = Path(folder)
            manifest = {"format": "reef-live-negative-recovery-proof-v1", "scenario": "F2U",
                        "mode": "native-habitat", "provider_mode": "live", "expected_state": "unknown",
                        "fault_points": ["after-provider-send:cognition", "after-original-unresolved"]}
            (root / "approved-binding.json").write_bytes(b'{"run_id":"original"}')
            (root / "run.json").write_bytes(b'{"run_id":"replacement"}')
            for binding in (None, "00" * 32,
                            hashlib.sha256((root / "approved-binding.json").read_bytes()).hexdigest()):
                with self.subTest(binding=binding), self.assertRaises(InvalidProof):
                    sealed(root, manifest, binding)


class NegativeNativeAuthorityTests(unittest.TestCase):
    def test_native_revocation_is_bound_to_the_original_provider_grant(self):
        fixture = native_fixture.NativePreservationProofTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.run["provider_grant"] = {"grant_id": "ab" * 16}
        fixture.write("run.json", fixture.run)
        authority = json.loads((fixture.root / "authority.json").read_bytes())
        authority["manifest_sha256"] = hashlib.sha256((fixture.root / "run.json").read_bytes()).hexdigest()
        authority["revoked"] = ["ab" * 16]
        fixture.write("authority.json", authority)
        self.assertEqual(native_identity(fixture.root, fixture.run, "REVOKED_CLAIM"), fixture.report)
        for revoked in ([], ["cd" * 16], ["ab" * 16, "cd" * 16]):
            authority["revoked"] = revoked
            fixture.write("authority.json", authority)
            with self.subTest(revoked=revoked), self.assertRaises(InvalidProof):
                native_identity(fixture.root, fixture.run, "REVOKED_CLAIM")


class ContainmentEvidenceTests(unittest.TestCase):
    def test_operator_containment_never_becomes_normal_guest_release(self):
        with tempfile.TemporaryDirectory(prefix="reef-negative-containment-") as folder:
            root = Path(folder)
            guest = {"visit": 1, "pid": 2147483000, "process_start": "fixture-start", "guest_boot": "fixture-boot",
                     "unit": "reef-task-fixture.service", "invocation": "fixture-invocation"}
            record = {"reason": "negative-control-containment", "guest": guest,
                "before": {"MainPID": str(guest["pid"]), "InvocationID": guest["invocation"],
                           "ControlGroup": "/system.slice/" + guest["unit"]},
                "signal": 9, "pidfd_exit": True, "after": {"MainPID": "0", "LoadState": "not-found"},
                "process_absent": True, "cgroup_absent": True, "started_ns": 20, "finished_ns": 30, "normal_release": False}
            execution = {"containment": {"reason": "negative-control-containment", "observed_ns": 40,
                "guests": [{**guest, "process_absent": True}]}}
            (root / "containment.json").write_bytes(canonical(record))
            containment(root, guest, {"injected_ns": 10}, execution)
            for key, value in (("signal", 15), ("normal_release", True), ("pidfd_exit", False)):
                changed = {**record, key: value}
                (root / "containment.json").write_bytes(canonical(changed))
                with self.subTest(key=key), self.assertRaises(InvalidProof):
                    containment(root, guest, {"injected_ns": 10}, execution)


class TerminalReplayTests(unittest.TestCase):
    def test_replay_receipt_must_match_final_raw_effects(self):
        with tempfile.TemporaryDirectory(prefix="reef-negative-replay-") as folder:
            root = Path(folder)
            (root / "memory").mkdir()
            (root / "cognition").mkdir()
            for name, tables in {
                "supervisor.sqlite": {"dispatches": "correlation TEXT, supervisor_id TEXT", "visits": "visit INTEGER"},
                "connector.sqlite": {"guests": "visit INTEGER", "requests": "correlation TEXT"},
                "memory/task.sqlite": {"events": "version INTEGER", "meta": "version INTEGER"},
                "messages.sqlite": {"messages": "kind TEXT"}, "wakeup.sqlite": {"windows": "operation TEXT"},
            }.items():
                with closing(sqlite3.connect(root / name)) as database, database:
                    for table, columns in tables.items():
                        database.execute("CREATE TABLE " + table + "(" + columns + ")")
            summary = {"task_state": "unknown", "created_ns": 10}
            (root / "summary.json").write_bytes(canonical(summary))
            snapshot = {"summary": summary, "effects": effect_inventory(root)}
            record = {"started_ns": 20, "finished_ns": 40, "before": snapshot, "after": snapshot}
            (root / "terminal-replay.json").write_bytes(canonical(record))
            supervisors = [{"supervisor_id": "replay", "started_ns": 25, "ended_ns": 35}]
            terminal_replay(root, supervisors)
            with closing(sqlite3.connect(root / "messages.sqlite")) as database, database:
                database.execute("INSERT INTO messages VALUES('unexpected-result')")
            with self.assertRaises(InvalidProof):
                terminal_replay(root, supervisors)


class PendingNativeFramesTests(unittest.TestCase):
    def test_mismatch_pending_request_has_no_invented_response_or_release(self):
        with tempfile.TemporaryDirectory(prefix="reef-negative-frames-") as directory:
            root = Path(directory)
            folder = root / "boot-1"
            folder.mkdir()
            run = {"scope": "scope", "source_sha256": "ab" * 32}
            guest = {"visit": 1, "guest_boot": "boot", "outcome": None}
            correlation, challenge = "cd" * 16, "ef" * 16
            request = canonical({"method": "execute", "capability": "cognition", "command": {"action": "submit"}})
            body = base64.b64encode(request).decode()
            frames = ["G4 REQ " + correlation + " " + str(len(request)) + " " + hashlib.sha256(request).hexdigest() + " 1",
                      "G4 DATA " + correlation + " 0 " + body, "G4 END " + correlation]
            stream = [("from_guest", "G4 READY boot 7.0.0-30-generic"), ("to_guest", "CHALLENGE " + challenge),
                      ("from_guest", "G4 CHALLENGE " + challenge + " boot"),
                      ("to_guest", "BIND B boot scope " + run["source_sha256"])]
            stream.extend(("from_guest", frame) for frame in frames)
            events = [{"event": sender, "line": line} for sender, line in stream]
            (folder / "guest-serial.raw").write_bytes(("\n".join(line for sender, line in stream if sender == "from_guest") + "\n").encode())
            with closing(sqlite3.connect(root / "connector.sqlite")) as database, database:
                database.execute("CREATE TABLE requests(correlation TEXT,visit INTEGER,request TEXT,response TEXT,created_ns INTEGER)")
                database.execute("INSERT INTO requests VALUES(?,1,?,NULL,1)", (correlation, request.decode()))
                database.execute("CREATE TABLE frames(sequence INTEGER,visit INTEGER,data TEXT)")
                for index, line in enumerate(frames):
                    database.execute("INSERT INTO frames VALUES(?,1,?)", (index, canonical({"event": "frame", "from": "guest", "line": line}).decode()))
                database.execute("INSERT INTO frames VALUES(3,1,?)", (canonical({"event": "guest-request", "guest_boot": "boot", "request": decoded(request)}).decode(),))
            raw_guest_frames(root, run, guest, folder, events, "GUEST_MISMATCH")
            with self.assertRaises(InvalidProof):
                raw_guest_frames(root, run, guest, folder, events + [{"event": "to_guest", "line": "CLOSE boot"}], "GUEST_MISMATCH")


class NegativeControlPolicyTests(unittest.TestCase):
    def test_launch_guard_cannot_hide_an_extra_launch_attempt(self):
        with tempfile.TemporaryDirectory(prefix="reef-negative-control-proof-") as directory:
            root = Path(directory)
            run = {"run_id": "ab" * 16}
            (root / "run.json").write_bytes(canonical(run))
            control = {"format": "reef-native-negative-control-v1", "run_id": run["run_id"],
                "manifest_sha256": hashlib.sha256((root / "run.json").read_bytes()).hexdigest(),
                "scenario": "REVOKED_WAIT", "max_guest_starts": 1,
                "authorization_ref": "native-negative-validation-2026-11-28"}
            (root / "negative-control.json").write_bytes(canonical(control))
            with closing(sqlite3.connect(root / "connector.sqlite")) as database, database:
                database.execute("CREATE TABLE events(kind TEXT,data TEXT)")
            negative_control(root, run, "REVOKED_WAIT")
            for key, value in (("max_guest_starts", 3), ("max_guest_starts", True),
                               ("manifest_sha256", "00" * 32), ("scenario", "F2U")):
                (root / "negative-control.json").write_bytes(canonical({**control, key: value}))
                with self.subTest(key=key, value=value), self.assertRaises(InvalidProof):
                    negative_control(root, run, "REVOKED_WAIT")
            (root / "negative-control.json").write_bytes(canonical(control))
            with closing(sqlite3.connect(root / "connector.sqlite")) as database, database:
                database.execute("INSERT INTO events VALUES('negative-launch-refused','{}')")
            with self.assertRaises(InvalidProof):
                negative_control(root, run, "REVOKED_WAIT")


class PartialCognitionObservationTests(unittest.TestCase):
    def setUp(self):
        fixture = NegativeProviderProofTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture, self.root, self.run = fixture, fixture.root, fixture.run
        grant = self.run["provider_grant"]
        grant.update(input_rate_nusd=1000, output_rate_nusd=1000)
        fixture.write("grant.json", grant)
        reservation = json.loads((self.root / "cognition/reservation.json").read_bytes())
        reservation["grant_sha256"] = digest(grant)
        fixture.write("reservation.json", reservation)
        usage = {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11}
        response = {"service_tier": "default", "model": "gpt-6-luna", "id": "fixture-response",
            "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": '{"operation":"compare"}'}}], "usage": usage}
        fixture.write("response-headers.json", {"status": 200, "headers": {}})
        fixture.write("response-body.raw", response)
        fixture.write("provider-response.json", response)
        self.result = {"state": "candidate", "candidate": '{"operation":"compare"}',
            "operation_id": self.run["operations"]["cognition"], "usage": usage,
            "provenance": {"grant_id": grant["grant_id"], "request_sha256": grant["request_sha256"],
                "provider_id": response["id"], "provider_model": response["model"],
                "response_sha256": hashlib.sha256(canonical(response)).hexdigest()}}
        fixture.write("outcome.json", {"status": "known", "operation_id": self.run["operations"]["cognition"],
            "reservation_sha256": digest(reservation), "result": self.result})
        self.reference = {"capability": "cognition", "version": 1, "principal": "B",
                          "scope": self.run["scope"], "operation_id": self.run["operations"]["cognition"]}
        self.observation = {"slot": "cognition", "status": "known", "reason": "observed",
                            "receipt_sha256": digest(self.result)}
        self.history = [{"event": "observation", "data": self.observation}]
        self.requests = [
            {"request": canonical({"method": "execute", "capability": "cognition", "command": {
                "action": "submit", "operation_id": self.reference["operation_id"]}}).decode(),
             "response": canonical({"status": "known", "operation": self.reference, "result": self.result}).decode(),
             "created_ns": 20, "answered_ns": 30},
            {"request": canonical({"method": "execute", "capability": "memory", "command": {
                "action": "transition", "arguments": {"event": "observation", "data": self.observation}}}).decode(),
             "created_ns": 40, "answered_ns": 50},
        ]

    def test_separately_consistent_provider_and_guest_candidates_cannot_disagree(self):
        self.assertEqual(provider_observation(self.root, self.run, self.fixture.guests, "REVOKED_WAIT"), 1)
        cognition_observation(self.root, self.run, self.history, self.requests, "REVOKED_WAIT")
        other = deepcopy(self.result)
        other["candidate"] = '{"operation":"sum"}'
        other["provenance"]["response_sha256"] = "ff" * 32
        self.requests[0]["response"] = canonical({"status": "known", "operation": self.reference, "result": other}).decode()
        self.observation["receipt_sha256"] = digest(other)
        self.requests[1]["request"] = canonical({"method": "execute", "capability": "memory", "command": {
            "action": "transition", "arguments": {"event": "observation", "data": self.observation}}}).decode()
        self.assertEqual(provider_observation(self.root, self.run, self.fixture.guests, "REVOKED_WAIT"), 1)
        for scenario in ("REVOKED_WAIT", "REVOKED_CLAIM"):
            with self.subTest(scenario=scenario), self.assertRaises(InvalidProof):
                cognition_observation(self.root, self.run, self.history, self.requests, scenario)

    def test_private_observation_binds_full_result_and_follows_guest_response(self):
        cognition_observation(self.root, self.run, self.history, self.requests, "REVOKED_CLAIM")
        self.observation["receipt_sha256"] = "ab" * 32
        with self.assertRaises(InvalidProof):
            cognition_observation(self.root, self.run, self.history, self.requests, "REVOKED_CLAIM")
        self.observation["receipt_sha256"] = digest(self.result)
        self.requests[1]["created_ns"] = 29
        with self.assertRaises(InvalidProof):
            cognition_observation(self.root, self.run, self.history, self.requests, "REVOKED_CLAIM")


if __name__ == "__main__":
    unittest.main()
