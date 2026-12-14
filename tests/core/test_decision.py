"""Core judgments are bounded local requests, never resource dispatches."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef._foundation import digest
from reef.core import Core, LocalDecisionAdapter
from tests.habitats._image import raw_image


MODEL = {"id": "convaiinnovations/laya-multilingual",
         "revision": "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67",
         "runtime": "laya", "runtime_version": "0.5.12"}


class LocalDecisionTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.transform = lambda value: value
        self.status = 200
        self.body_writer = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.requests.append({"path": self.path, "body": request,
                                       "authorization": self.headers.get("Authorization")})
                result = {"format": "reef-decision-v1", "binding": request["binding"],
                          "status": "selected", "candidate_id": request["candidates"][0]["id"],
                          "reason": "model_selection", "model": dict(MODEL),
                          "usage": {"input_tokens": 25, "truncated": False}, "elapsed_seconds": .01}
                result = owner.transform(result)
                data = result if type(result) is bytes else json.dumps(result).encode("utf-8")
                self.send_response(owner.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    if owner.body_writer is None:
                        self.wfile.write(data)
                    else:
                        owner.body_writer(self.wfile, data)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.endpoint = "http://127.0.0.1:%s" % self.server.server_port
        self.adapter = LocalDecisionAdapter(self.endpoint)
        self.projection = {"request": "A bounded synthetic request", "available_slots": 1}
        self.candidates = [{"id": "run", "description": "Run the eligible request"},
                           {"id": "defer", "description": "Defer the request"}]

    def evaluate(self, adapter=None, **changes):
        return (adapter or self.adapter).evaluate(**{"projection": self.projection,
            "candidates": self.candidates, "purpose": "shadow_admission",
            "snapshot_revision": "snapshot-1", "policy_revision": "policy-1", **changes})

    def test_local_judgment_binds_exact_candidates_without_member_credentials(self):
        result = self.evaluate()
        self.assertEqual((result["status"], result["candidate_id"]), ("selected", "run"))
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request["path"], "/v1/decision")
        self.assertIsNone(request["authorization"])
        self.assertEqual(request["body"]["binding"], result["binding"])
        self.assertEqual(result["binding"]["candidate_digest"], digest(self.candidates))
        self.assertEqual(request["body"]["projection"], self.projection)
        self.assertEqual(result["model"], MODEL)

    def test_invalid_caller_input_never_reaches_the_service(self):
        for changes in ({"projection": []}, {"projection": {"invalid": float("nan")}},
                        {"projection": {"large": "x" * 16384}}, {"purpose": ""},
                        {"snapshot_revision": "\nunsafe"}, {"candidates": self.candidates[:1]},
                        {"candidates": [self.candidates[0], self.candidates[0]]},
                        {"candidates": [{"id": "invalid/id", "description": "A"}, self.candidates[1]]}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises(ValueError):
                    self.evaluate(**changes)
        self.assertEqual(self.requests, [])

    def test_only_numeric_loopback_http_is_accepted(self):
        for endpoint in ("http://localhost:1234", "https://127.0.0.1:1234", "http://192.0.2.1:1234",
                         "http://user:password@127.0.0.1:1234", self.endpoint + "/other",
                         self.endpoint + "?target=elsewhere", self.endpoint + "#fragment", "\n" + self.endpoint):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    LocalDecisionAdapter(endpoint)
        result = self.evaluate(LocalDecisionAdapter(self.endpoint + "/v1/decision"))
        self.assertEqual(result["status"], "selected")

    def test_projection_limits_are_enforced_before_http_dispatch(self):
        too_deep = {}
        for _ in range(9):
            too_deep = {"nested": too_deep}
        invalid = ({"note": "x" * 4097}, {"values": [0] * 129},
                   {str(index): 0 for index in range(129)}, {"x" * 129: 0},
                   {"": 0}, {" ": 0}, {"line\nbreak": 0}, {"note": "line\nbreak"},
                   {"note": "\ud800"}, too_deep)
        for projection in invalid:
            with self.subTest(projection=repr(projection)[:80]), self.assertRaises(ValueError):
                self.evaluate(projection=projection)
        self.assertEqual(self.requests, [])

    def test_projection_boundary_values_match_the_service_contract(self):
        deepest = {}
        for _ in range(8):
            deepest = {"nested": deepest}
        valid = ({"note": "x" * 4096}, {"values": [0] * 128},
                 {str(index): 0 for index in range(128)}, {"x" * 128: 0},
                 {"note": "", "format_character": "\u200b"}, deepest)
        for projection in valid:
            with self.subTest(projection=repr(projection)[:80]):
                self.assertEqual(self.evaluate(projection=projection)["status"], "selected")
        self.assertEqual(len(self.requests), len(valid))

    def test_mismatched_binding_model_and_candidate_are_abstentions(self):
        cases = ((lambda result: {**result, "binding": {**result["binding"], "policy_revision": "old"}},
                  "local_response_binding_mismatch"),
                 (lambda result: {**result, "model": {**result["model"], "revision": "different"}},
                  "local_model_mismatch"),
                 (lambda result: {**result, "candidate_id": "invented"}, "local_response_invalid"))
        for transform, reason in cases:
            with self.subTest(reason=reason):
                self.transform = transform
                result = self.evaluate()
                self.assertEqual((result["status"], result["candidate_id"], result["reason"]),
                                 ("abstained", None, reason))

    def test_malformed_duplicate_nonfinite_and_oversized_responses_are_rejected(self):
        transforms = (lambda result: b"not json",
            lambda result: json.dumps(result).replace('"candidate_id": "run"',
                '"candidate_id": "run", "candidate_id": "run"').encode(),
            lambda result: {**result, "elapsed_seconds": float("nan")},
            lambda result: {**result, "usage": {"input_tokens": float("inf")}},
            lambda result: b"x" * 32769)
        for transform in transforms:
            with self.subTest(transform=transform):
                self.transform = transform
                result = self.evaluate()
                self.assertEqual((result["status"], result["reason"]), ("abstained", "local_response_invalid"))

    def test_truncated_input_cannot_produce_a_selection(self):
        for usage in ({"truncated": True}, {"state_tokens_dropped": 2},
                      {"truncated_questions": ["allocation_plan"]}, {"truncated_options": [1]}):
            with self.subTest(usage=usage):
                self.transform = lambda result: {**result, "usage": usage}
                result = self.evaluate()
                self.assertEqual((result["status"], result["reason"]), ("abstained", "local_input_truncated"))

    def test_service_abstention_is_preserved_without_inventing_a_candidate(self):
        self.transform = lambda result: {**result, "status": "abstained", "candidate_id": None,
                                         "reason": "token_budget_exceeded", "usage": {"truncated": True}}
        result = self.evaluate()
        self.assertEqual((result["status"], result["candidate_id"], result["reason"]),
                         ("abstained", None, "token_budget_exceeded"))

    def test_http_error_is_not_retried_or_redirected(self):
        for status in (302, 422, 503):
            self.status = status
            before = len(self.requests)
            result = self.evaluate()
            self.assertEqual(result["reason"], "local_service_http_error")
            self.assertEqual(len(self.requests), before + 1)

    def test_only_bound_busy_refusals_are_proven_non_admissions(self):
        def refusal(result):
            return {"format": result["format"], "binding": result["binding"],
                    "model": result["model"], "accepted": False, "error": "busy"}

        self.status = 503
        self.transform = refusal
        busy = self.evaluate()
        self.assertEqual((busy["status"], busy["reason"]), ("abstained", "local_service_busy"))
        self.assertIs(busy["accepted"], False)
        self.transform = lambda result: {**refusal(result), "error": "not_ready"}
        self.assertEqual(self.evaluate()["reason"], "local_service_not_ready")
        for change in ({"binding": {}}, {"accepted": 0}, {"error": "timeout"}, {"model": {}},
                       {"extra": "unknown"}, {"accepted": True}):
            self.transform = lambda result: {**refusal(result), **change}
            self.assertNotIn("accepted", self.evaluate())
        self.transform = lambda result: {"error": "busy"}
        self.assertNotIn("accepted", self.evaluate())
        self.status = 200
        self.transform = lambda result: {**result, "status": "abstained", "candidate_id": None,
                                         "reason": "local_service_busy"}
        self.assertNotIn("accepted", self.evaluate())
        self.assertEqual(len(self.requests), 10)

    def test_deadline_bounds_waiting_for_response_headers(self):
        def slow(result):
            time.sleep(.4)
            return result

        self.transform = slow
        started = time.monotonic()
        result = self.evaluate(LocalDecisionAdapter(self.endpoint, timeout_seconds=.1))
        self.assertEqual((result["status"], result["reason"]), ("abstained", "local_service_timeout"))
        self.assertLess(time.monotonic() - started, .35)

    def test_absolute_deadline_stops_a_body_that_keeps_sending_bytes(self):
        def drip(stream, data):
            for value in data:
                stream.write(bytes([value]))
                stream.flush()
                time.sleep(.02)

        self.body_writer = drip
        started = time.monotonic()
        result = self.evaluate(LocalDecisionAdapter(self.endpoint, timeout_seconds=.15))
        self.assertEqual((result["status"], result["reason"]), ("abstained", "local_service_timeout"))
        self.assertLess(time.monotonic() - started, .4)


class CoreDecisionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-core-decision-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        self.principal, self.host_boot = "decision-operator", str(uuid4())
        Core.provision(self.root, image=image, disk_mb=32, principal=self.principal)
        self.calls = []
        self.on_evaluate = lambda: None
        owner = self

        class DecisionFixture:
            def evaluate(self, projection, candidates, **binding):
                owner.calls.append((projection, candidates, binding))
                owner.on_evaluate()
                return {"status": "abstained", "reason": "fixture"}

        self.decision = DecisionFixture()

    def core(self, **changes):
        return Core(self.root, principal=self.principal, host_boot=self.host_boot,
                    model_access_factory=lambda *args, **kwargs: object(),
                    **{"decision_model": self.decision, **changes})

    def evaluate(self, core):
        return core.evaluate_decision({"capacity": 1}, [{"id": "a", "description": "First"},
            {"id": "b", "description": "Second"}], purpose="shadow", snapshot_revision="1", policy_revision="1")

    def revoke(self):
        path = self.root / "core.json"
        profile = json.loads(path.read_text(encoding="ascii"))
        profile["enabled"] = False
        path.write_text(json.dumps(profile), encoding="ascii")

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def test_core_judgment_does_not_create_a_member_or_change_runtime_state(self):
        core = self.core()
        before = self.snapshot()
        self.assertEqual(self.evaluate(core), {"status": "abstained", "reason": "fixture"})
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][2], {"purpose": "shadow", "snapshot_revision": "1", "policy_revision": "1"})
        self.assertEqual([item["name"] for item in core._operator.describe()], ["habitats", "members"])

    def test_revocation_before_evaluation_prevents_dispatch(self):
        core = self.core()
        self.revoke()
        with self.assertRaises(PermissionError):
            self.evaluate(core)
        self.assertEqual(self.calls, [])

    def test_revocation_during_evaluation_prevents_returning_the_judgment(self):
        core = self.core()
        self.on_evaluate = self.revoke
        with self.assertRaises(PermissionError):
            self.evaluate(core)
        self.assertEqual(len(self.calls), 1)

    def test_missing_decision_model_is_explicitly_disabled(self):
        core = self.core(decision_model=None)
        with self.assertRaisesRegex(RuntimeError, "not configured"):
            self.evaluate(core)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
