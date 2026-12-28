"""The optional local service preserves decision bindings over real HTTP."""

from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import stat
import tempfile
import re
import socket
import threading
import time
import unittest

from tools.laya_service import MODEL, create_server
from reef.core import LocalDecisionAdapter


class Tokenizer:
    mask_token = "[MASK]"

    def encode(self, text, *, add_special_tokens=False):
        return re.findall(r"\w+|[^\w\s]", text)


class Engine:
    ready, device, threads = True, "cpu", 2
    tokenizer = Tokenizer()

    def __init__(self):
        self.calls = []

    def predict(self, state, questions, **kwargs):
        self.calls.append((state, questions, kwargs))
        return {"answers": {"allocation_plan": {"type": "choice", "choice": "run_a",
                    "probabilities": {"run_a": 0.75, "hold": 0.25}}},
                "usage": {"input_tokens": 40, "output_tokens": 0,
                          "truncated": False, "state_tokens_dropped": 0}}


def request_body(**overrides):
    candidates = [{"id": "run_a", "description": "Run task A."},
                  {"id": "hold", "description": "Keep the slot idle."}]
    digest = hashlib.sha256(json.dumps(candidates, ensure_ascii=True, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    result = {"format": "reef-decision-v1", "binding": {
        "request_id": "a" * 32, "purpose": "Allocate one slot.",
        "snapshot_revision": "snapshot-1", "policy_revision": "policy-1",
        "candidate_digest": digest}, "projection": {"available_slots": 1},
        "candidates": candidates, "timeout_seconds": 2}
    result.update(overrides)
    return result


@contextmanager
def service(engine=None, **configuration):
    if not hasattr(socket, "SO_PEERCRED") or not hasattr(socket, "AF_UNIX"):
        raise unittest.SkipTest("Private Linux decision socket required")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder).resolve() / "decision.sock"
        with running_server(path, engine, configuration) as server:
            yield server
        if path.exists():
            raise AssertionError("Decision socket was not released")


@contextmanager
def running_server(path, engine, configuration):
    server = create_server(engine=engine or Engine(), socket_path=path, **configuration)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


@contextmanager
def decision_connection(server):
    connection = http.client.HTTPConnection("localhost", timeout=3)
    try:
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.sock.settimeout(3)
        connection.sock.connect(server.server_address)
        yield connection
    finally:
        connection.close()


def send(server, body=None, *, path="/v1/decision", raw=None):
    with decision_connection(server) as connection:
        if body is None and raw is None:
            connection.request("GET", path)
        else:
            payload = raw if raw is not None else json.dumps(body).encode()
            connection.request("POST", path, body=payload, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())


class LayaServiceTests(unittest.TestCase):
    def test_http_selection_preserves_binding_and_fixed_model(self):
        engine = Engine()
        body = request_body()
        with service(engine) as server:
            status, answer = send(server, body)
            self.assertEqual(status, 200)
            self.assertEqual(answer["status"], "selected")
            self.assertEqual(answer["candidate_id"], "run_a")
            self.assertEqual(answer["binding"], body["binding"])
            self.assertEqual(answer["model"], MODEL)
            self.assertEqual(answer["reason"], "model_selection")
            self.assertEqual(len(engine.calls), 1)
            self.assertEqual(engine.calls[0][2], {"max_len": 1024, "head_max_len": 256})
            status, health = send(server, path="/health")
            self.assertEqual(status, 200)
            self.assertTrue(health["ready"])
            self.assertEqual(health["device"], "cpu")
            self.assertEqual(health["model"], MODEL)

    def test_invalid_binding_and_noncanonical_json_never_reach_engine(self):
        engine = Engine()
        bad_digest = request_body()
        bad_digest["binding"]["candidate_digest"] = "0" * 64
        bad_candidate = request_body()
        bad_candidate["candidates"][0]["id"] = "../run"
        bad_controls = request_body()
        bad_controls["binding"]["purpose"] = "a\nb"
        # Reading a rejection does not prove its handler released the inference
        # slot. Isolate validation cases from the preceding request's teardown.
        for body in (bad_digest, bad_candidate, bad_controls,
                     request_body(timeout_seconds=True), request_body(timeout_seconds=121),
                     request_body(projection={"number": float("nan")})):
            with self.subTest(body=body), service(engine) as server:
                self.assertEqual(send(server, body)[0], 422)
        raw = json.dumps(request_body()).replace('"format":', '"format":"duplicate","format":')
        with service(engine) as server:
            self.assertEqual(send(server, raw=raw.encode())[0], 422)
        self.assertEqual(engine.calls, [])

    def test_valid_request_at_the_body_limit_reaches_the_engine(self):
        engine = Engine()
        # JSON whitespace fills the byte budget without changing the decision.
        payload = json.dumps(request_body()).encode().ljust(16 * 1024, b" ")
        self.assertEqual(len(payload), 16 * 1024)
        with service(engine) as server:
            status, result = send(server, raw=payload)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["status"], "selected")
        self.assertEqual(len(engine.calls), 1)

    def test_oversized_content_length_is_rejected_before_the_body(self):
        engine = Engine()
        with service(engine) as server, decision_connection(server) as connection:
            # The server can reply and close as soon as it reads the headers.
            # A body write would race that close and hide the 413 response.
            connection.request("POST", "/v1/decision", headers={
                "Content-Type": "application/json", "Content-Length": str(16 * 1024 + 1)})
            response = connection.getresponse()
            self.assertEqual(response.status, 413)
            self.assertEqual(json.loads(response.read()), {"error": "body_limit"})
        self.assertEqual(engine.calls, [])

    def test_token_budgets_abstain_before_any_model_forward(self):
        engine = Engine()
        long_option = request_body()
        long_option["candidates"][0]["description"] = "." * 60
        long_option["binding"]["candidate_digest"] = hashlib.sha256(json.dumps(
            long_option["candidates"], ensure_ascii=True, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        with service(engine) as server:
            for body in (request_body(projection={"details": "x " * 1100}), long_option):
                with self.subTest(body=body):
                    status, result = send(server, body)
                    self.assertEqual(status, 200)
                    self.assertEqual(result["status"], "abstained")
                    self.assertEqual(result["reason"], "token_budget_exceeded")
                    self.assertIsNone(result["candidate_id"])
        self.assertEqual(engine.calls, [])

    def test_model_truncation_or_invalid_selection_never_becomes_selected(self):
        class BrokenEngine(Engine):
            def predict(self, *args, **kwargs):
                result = super().predict(*args, **kwargs)
                result["usage"]["truncated"] = True
                return result

        with service(BrokenEngine()) as server:
            status, result = send(server, request_body())
            self.assertEqual(status, 200)
            self.assertEqual(result["status"], "abstained")
            self.assertIsNone(result["candidate_id"])

    def test_expired_forward_holds_singleflight_until_it_finishes(self):
        started, release = threading.Event(), threading.Event()

        class SlowEngine(Engine):
            def predict(self, *args, **kwargs):
                started.set()
                release.wait(2)
                return super().predict(*args, **kwargs)

        with service(SlowEngine()) as server:
            try:
                before = time.monotonic()
                status, result = send(server, request_body(timeout_seconds=0.1))
                self.assertEqual(status, 200)
                self.assertLess(time.monotonic() - before, 1)
                self.assertTrue(started.is_set())
                self.assertEqual(result["reason"], "deadline_exceeded")
                self.assertIsNone(result["candidate_id"])
                rejected = request_body()
                status, refusal = send(server, rejected)
                self.assertEqual(status, 503)
                self.assertEqual(refusal, {"error": "busy", "accepted": False,
                    "binding": rejected["binding"], "format": "reef-decision-v1", "model": MODEL})
                status, health = send(server, path="/health")
                self.assertEqual(status, 200)
                self.assertTrue(health["ready"])
                self.assertTrue(health["busy"])
                self.assertEqual(health["inference_state"], "running_after_deadline")
                self.assertEqual(health["option_token_limit"], 48)
                self.assertGreaterEqual(health["active_seconds"], .1)
                self.assertNotIn("binding", health)
                self.assertFalse(health["warmed_up"])
            finally:
                release.set()
            for _ in range(100):
                if send(server, path="/health")[1]["warmed_up"]:
                    break
                time.sleep(0.005)
            restored = send(server, path="/health")[1]
            self.assertTrue(restored["warmed_up"])
            self.assertFalse(restored["busy"])
            self.assertEqual(restored["inference_state"], "idle")
            self.assertIsNone(restored["active_seconds"])

    def test_unready_engine_does_not_accept_work(self):
        engine = Engine()
        engine.ready = False
        with service(engine) as server:
            self.assertFalse(send(server, path="/health")[1]["ready"])
            status, refusal = send(server, request_body())
            self.assertEqual((status, refusal["error"], refusal["accepted"]), (503, "not_ready", False))
        self.assertEqual(engine.calls, [])

    def test_member_control_uses_its_own_question_and_preserves_unicode_facts(self):
        engine = Engine()
        with service(engine) as server:
            adapter = LocalDecisionAdapter("unix://" + server.server_address)
            facts = {"review": "a\u00a0b 👨\u200d💻", "scope": "member_execution"}
            result = adapter.evaluate(facts, request_body()["candidates"], purpose="member_control",
                                      snapshot_revision="1", policy_revision="1")
            self.assertEqual(result["status"], "selected", result)
            state, questions, _ = engine.calls[0]
            self.assertEqual(state["projection"], facts)
            self.assertIn("containment", questions["allocation_plan"]["instructions"])
            self.assertEqual(send(server, request_body(projection={"value": "a\nb"}))[0], 422)

    def test_deployed_questions_use_the_actual_core_purposes(self):
        engine = Engine()
        with service(engine) as server:
            adapter = LocalDecisionAdapter("unix://" + server.server_address)
            for purpose, expected in (
                    ("birth_precheck", "queue"), ("birth_recheck", "Recheck"),
                    ("birth_queue_order", "order"), ("resume_interrupted_activity", "interrupted"),
                    ("termination_recheck", "human"), ("deletion_schedule", "deletion"),
                    ("order_work", "work"), ("resource_admission", "available capacity")):
                result = adapter.evaluate({}, request_body()["candidates"], purpose=purpose,
                                          snapshot_revision="1", policy_revision="1")
                self.assertEqual(result["status"], "selected", result)
                self.assertIn(expected, engine.calls[-1][1]["allocation_plan"]["instructions"])

    def test_paired_cases_expose_position_bias_and_abstention_on_a_tie(self):
        from tools.evaluate_laya_decisions import evaluate

        class FirstOption(Engine):
            def predict(self, state, questions, **kwargs):
                result = super().predict(state, questions, **kwargs)
                first, *others = questions["allocation_plan"]["criteria"]
                probabilities = {first: .9, **{key: .1 / len(others) for key in others}}
                if state["purpose"] == "resume_interrupted_activity":
                    probabilities = {first: .5, others[0]: .5}
                result["answers"]["allocation_plan"].update(choice=first, probabilities=probabilities)
                return result

        engine = FirstOption()
        with service(engine) as server:
            report = evaluate(LocalDecisionAdapter("unix://" + server.server_address))
        self.assertEqual({row["purpose"] for row in report["cases"]}, {
            "member_control", "termination_recheck", "deletion_schedule", "order_work", "birth_precheck",
            "birth_recheck", "birth_queue_order", "resource_admission", "resume_interrupted_activity",
            "Recommend QEMU hardware within host capacity. Disk and memory units are MiB.",
        })
        self.assertEqual(len(engine.calls), 32)
        self.assertEqual(report["case_count"], 16)
        self.assertEqual(report["judgment_count"], 32)
        self.assertEqual(report["matched_pairs"], 0)
        for index in range(0, len(engine.calls), 2):
            state, question, _ = engine.calls[index]
            other, reversed_question, _ = engine.calls[index + 1]
            self.assertEqual(state, other)
            self.assertEqual(list(question["allocation_plan"]["criteria"]),
                             list(reversed_question["allocation_plan"]["criteria"])[::-1])
        self.assertFalse(report["effects"])
        self.assertEqual(report["counts"], {
            "order_disagreements": 15, "matched": 15, "unwarranted_action": 9, "missed_action": 6, "abstained": 2,
        })
        for observed in report["cases"][-1]["judgments"]:
            self.assertIsNone(observed["selected"])
            self.assertEqual(observed["reason"], "indistinguishable_choices")

    def test_paired_judging_credits_only_cases_matching_in_both_orders(self):
        from tools.evaluate_laya_decisions import cases, evaluate

        labels = {name: expected for name, _, _, _, expected in cases()}

        class StableLabels:
            expected_model = {"id": "fixture"}

            def evaluate(self, projection, offered, *, purpose, snapshot_revision, policy_revision):
                return {"status": "selected", "candidate_id": labels[snapshot_revision]}

        report = evaluate(StableLabels())
        self.assertEqual(report["matched_pairs"], report["case_count"])
        self.assertEqual(report["counts"], {"matched": report["judgment_count"], "order_disagreements": 0})

    def test_core_adapter_can_use_the_public_service_without_translation(self):
        body = request_body()
        with service() as server:
            adapter = LocalDecisionAdapter("unix://" + server.server_address)
            result = adapter.evaluate(body["projection"], body["candidates"],
                purpose=body["binding"]["purpose"],
                snapshot_revision=body["binding"]["snapshot_revision"],
                policy_revision=body["binding"]["policy_revision"])
            self.assertEqual(result["status"], "selected")
            self.assertEqual(result["candidate_id"], "run_a")

    def test_operator_input_budgets_apply_to_preflight_inference_and_health(self):
        long_input = request_body(projection={"details": "x " * 1100})
        engine = Engine()
        with service(engine, max_len=1536, head_max_len=320) as server:
            health = send(server, path="/health")[1]
            self.assertEqual((health["max_len"], health["head_max_len"], health["inference_slots"]),
                             (1536, 320, 1))
            self.assertEqual(send(server, long_input)[1]["status"], "selected")
        self.assertEqual(engine.calls[0][2], {"max_len": 1536, "head_max_len": 320})
        with service(engine, max_len=256, head_max_len=128) as server:
            self.assertEqual(send(server, long_input)[1]["reason"], "token_budget_exceeded")
        self.assertEqual(len(engine.calls), 1)
        for total, head in ((0, 128), (8193, 128), (1024, True), (100, 110), (512.5, 64)):
            with self.subTest(total=total, head=head), self.assertRaises(ValueError):
                with service(engine, max_len=total, head_max_len=head):
                    pass

    def test_head_budget_and_indistinguishable_options_are_refused(self):
        class CollidingTokenizer(Tokenizer):
            def encode(self, text, **kwargs):
                if text.startswith((" run_a:", " hold:")):
                    return ["identical"]
                return super().encode(text, **kwargs)

        collision = Engine()
        collision.tokenizer = CollidingTokenizer()
        with service(collision) as server:
            status, result = send(server, request_body())
            self.assertEqual(status, 200)
            self.assertEqual(result["reason"], "option_collision")
        self.assertEqual(collision.calls, [])
        body = request_body(candidates=[{"id": "p%d" % i, "description": "." * 28} for i in range(8)])
        body["binding"]["candidate_digest"] = hashlib.sha256(json.dumps(body["candidates"],
            ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        engine = Engine()
        with service(engine) as server:
            self.assertEqual(send(server, body)[1]["reason"], "token_budget_exceeded")
        self.assertEqual(engine.calls, [])

    def test_out_of_set_and_nonfinite_results_abstain(self):
        class InvalidEngine(Engine):
            def __init__(self, change):
                super().__init__()
                self.change = change

            def predict(self, *args, **kwargs):
                result = super().predict(*args, **kwargs)
                self.change(result)
                return result

        for change in (
            lambda r: r["answers"]["allocation_plan"].update(choice="unknown"),
            lambda r: r["answers"]["allocation_plan"]["probabilities"].update(run_a=float("nan")),
            lambda r: r["usage"].update(diagnostics={"truncated": True}),
        ):
            with self.subTest(change=change), service(InvalidEngine(change)) as server:
                status, result = send(server, request_body())
                self.assertEqual(status, 200)
                self.assertEqual(result["status"], "abstained")
                self.assertIsNone(result["candidate_id"])

    def test_health_and_decisions_use_a_private_same_owner_socket_only(self):
        from tools.benchmark_laya import read_health
        from unittest.mock import Mock
        import struct

        with service() as server:
            path = Path(server.server_address)
            self.assertEqual(server.socket.family, socket.AF_UNIX)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(read_health("unix://" + str(path), 1)["pid"], os.getpid())
            peer = Mock()
            peer.getsockopt.return_value = struct.pack("3i", 1, os.geteuid() + 1, 1)
            self.assertFalse(server.verify_request(peer, ""))
            with self.assertRaises(OSError):
                create_server(engine=Engine(), socket_path=path)
            self.assertTrue(path.exists())
            path.chmod(0o660)
            with self.assertRaises(OSError):
                read_health("unix://" + str(path), 1)
            path.chmod(0o600)
            path.parent.chmod(0o755)
            with self.assertRaises(PermissionError):
                create_server(engine=Engine(), socket_path=path.parent / "other.sock")
            path.parent.chmod(0o700)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux decision socket required")
    def test_private_stale_socket_can_restart_and_expired_health_never_connects(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "decision.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
                stale.bind(str(path))
                path.chmod(0o600)
            with running_server(path, Engine(), {}):
                adapter = LocalDecisionAdapter("unix://" + str(path))
                self.assertTrue(adapter.health()["ready"])
                with patch.object(adapter, "_connect", wraps=adapter._connect) as connect:
                    with self.assertRaises(TimeoutError):
                        adapter.health(deadline=0)
                    connect.assert_not_called()
            self.assertFalse(path.exists())

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux decision socket required")
    def test_overlapping_restart_never_detaches_the_successor_listener(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "decision.sock"
            old = create_server(engine=Engine(), socket_path=path)
            successor = None
            unlink = Path.unlink
            restarting = False

            def restart_at_cleanup(target):
                nonlocal restarting, successor
                if target == path and not restarting:
                    restarting = True
                    try:
                        successor = create_server(engine=Engine(), socket_path=path)
                    except (FileExistsError, BlockingIOError):
                        # The previous instance still owns the address.
                        pass
                unlink(target)

            try:
                with patch.object(Path, "unlink", restart_at_cleanup):
                    old.server_close()
                if successor is None:
                    successor = create_server(engine=Engine(), socket_path=path)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                    peer.settimeout(1)
                    peer.connect(str(path))
            finally:
                old.server_close()
                if successor is not None:
                    successor.server_close()
            self.assertFalse(path.exists())

    def test_socket_refuses_existing_files_and_relative_paths(self):
        with self.assertRaises(ValueError):
            create_server(engine=Engine(), socket_path=Path("decision.sock"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "existing"
            path.write_text("original")
            with self.assertRaises(OSError):
                create_server(engine=Engine(), socket_path=path)
            self.assertEqual(path.read_text(), "original")

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux decision socket required")
    def test_core_and_health_tools_accept_the_same_short_utf8_socket_path(self):
        from tools.benchmark_laya import read_health

        body = request_body()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "決策.sock"
            endpoint = "unix://" + str(path)
            with running_server(path, Engine(), {}):
                self.assertEqual(read_health(endpoint, 1)["pid"], os.getpid())
                result = LocalDecisionAdapter(endpoint).evaluate(body["projection"], body["candidates"],
                    purpose=body["binding"]["purpose"], snapshot_revision=body["binding"]["snapshot_revision"],
                    policy_revision=body["binding"]["policy_revision"])
                self.assertEqual((result["status"], result["candidate_id"]), ("selected", "run_a"))
            self.assertFalse(path.exists())

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux decision socket required")
    def test_laya_rejects_paths_that_cannot_be_used_as_core_endpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("a b", "a\tb", "a?b", "a#b", "a\u200bb", "決" * 36):
                path = Path(folder).resolve() / name
                with self.subTest(name=name):
                    with self.assertRaises(ValueError):
                        LocalDecisionAdapter("unix://" + str(path))
                    with self.assertRaises(ValueError), create_server(engine=Engine(), socket_path=path):
                        pass
                    self.assertFalse(path.exists())

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux decision socket required")
    def test_laya_rejects_noncanonical_socket_spelling_before_loading_the_model(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from tools.laya_service import main

        with tempfile.TemporaryDirectory() as folder:
            for suffix in ("/./decision.sock", "//decision.sock", "/decision.sock/"):
                path = str(Path(folder).resolve()) + suffix
                with self.subTest(path=path):
                    with self.assertRaises(ValueError):
                        LocalDecisionAdapter("unix://" + path)
                    with patch("tools.laya_service.LayaEngine", side_effect=AssertionError("Unexpected model load")), \
                            redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                        main(["--socket", path, "--model-path", folder])
                    self.assertEqual(error.exception.code, 2)
                    with self.assertRaises(ValueError), create_server(engine=Engine(), socket_path=path):
                        pass

    def test_slow_body_cannot_hold_the_inference_slot_indefinitely(self):
        with service() as server:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.settimeout(5)
            connection.connect(server.server_address)
            try:
                connection.sendall(b"POST /v1/decision HTTP/1.1\r\nHost: local\r\n"
                    b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{")
                time.sleep(2)
                connection.sendall(b" ")
                started = time.monotonic()
                response = connection.recv(4096)
                if response:
                    self.assertIn(b"408", response.split(b"\r\n", 1)[0])
                self.assertLess(time.monotonic() - started, 2)
            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
