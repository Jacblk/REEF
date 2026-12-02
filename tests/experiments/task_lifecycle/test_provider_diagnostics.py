"""Provider transport diagnostics through the real reservation/Session seam.

Only DNS, sockets, TLS, HTTP responses and the POSIX timer are substituted.
No network endpoint is contacted and no real credential is read.
"""

from contextlib import ExitStack, contextmanager, nullcontext
from copy import deepcopy
import json
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from unittest.mock import patch

import experiments.task_lifecycle.task_cognition as cognition
from reef.capabilities import Context, Session
from verification.task_lifecycle.verify_provider_diagnostics import optional_diagnostics


class Transport:
    def __init__(self, provider, failure=None):
        self.provider, self.failure, self.calls, self.sent = provider, failure, [], []

    def step(self, phase):
        self.calls.append(phase)
        if self.failure == phase:
            error = ssl.SSLEOFError(8, "diagnostic-test-secret reflected error text")
            error.library, error.reason = "SSL", "UNEXPECTED_EOF_WHILE_READING"
            raise error

    def getaddrinfo(self, *args):
        self.step("dns")
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.0.2.1", 443))]

    def socket(self, *args):
        owner = self
        class TCP:
            def settimeout(self, seconds):
                owner.timeout = seconds
            def connect(self, address):
                owner.step("tcp")
            def close(self):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
        return TCP()

    def context(self, protocol):
        owner = self
        class TLS:
            def load_default_certs(self):
                pass
            def wrap_socket(self, tcp, *, server_hostname):
                owner.hostname = server_hostname
                owner.step("tls")
                return self
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def version(self):
                return "TLSv1.3"
            def getpeercert(self, binary_form=False):
                return b"substituted certificate"
            def sendall(self, raw):
                owner.sent.append(raw)
                owner.step("send")
        return TLS()

    def response(self, tls, method):
        owner = self
        value = {"id": "original-completion-id", "model": cognition.provider_profile(self.provider)["model"],
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"operation":"sum"}'}}],
            "usage": {"prompt_tokens": 63, "completion_tokens": 8, "total_tokens": 71}}
        if self.provider == "OpenAI":
            value["service_tier"] = "default"
        raw = cognition.canonical(value)
        class Response:
            status, length = 200, len(raw)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def begin(self):
                owner.step("response_headers")
            def getheaders(self):
                return [("X-Request-Id", "original-server-request-id"), ("Content-Type", "application/json")]
            def read(self, maximum):
                owner.step("response_body")
                return raw
        return Response()


class ProviderDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reef-provider-diagnostics-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.context = Context("B", "run:outer-boot", "00000000-0000-4000-8000-000000000001")
        self.arguments = {"task_id": "a1" * 16, "fixture_sha256": "b2" * 32,
            "source_sha256": "c3" * 32, "rule_sha256": "d4" * 32, "projection": cognition.PROJECTION}
        self.operation = "f6" * 16

    def session(self, provider, transport, suffix=1):
        grant = cognition.draft_grant(self.context.scope, **self.arguments, grant_id=format(suffix, "032x"),
                                      not_before=100, expires_at=200, retain_until=300, provider=provider)
        grant.update(authorized=True, approval_ref="local-diagnostics-control")
        folder = cognition.CognitionBackend.provision(self.root, grant)
        sender = cognition.provider_sender(grant, lambda: "diagnostic-test-secret")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(type(sender), "_deadline", return_value=nullcontext()))
        stack.enter_context(patch.object(cognition.socket, "getaddrinfo", side_effect=transport.getaddrinfo))
        stack.enter_context(patch.object(cognition.socket, "socket", side_effect=transport.socket))
        stack.enter_context(patch.object(cognition.ssl, "SSLContext", side_effect=transport.context))
        stack.enter_context(patch.object(cognition, "HTTPResponse", side_effect=transport.response))
        backend = cognition.CognitionBackend(folder, sender=sender, authorize=lambda *args: True, now=lambda: 150)
        return Session(self.context, [cognition.CognitionAdapter(self.context, backend)], authorize=lambda *args: True), folder, grant

    def submit(self, session):
        return session.execute("cognition", {"version": 1, "action": "submit",
            "operation_id": self.operation, "arguments": self.arguments})

    def test_both_providers_keep_phase_timings_and_original_response_identifiers(self):
        for index, provider in enumerate(("OpenAI", "DeepSeek"), 1):
            with self.subTest(provider=provider):
                wire = Transport(provider)
                session, folder, grant = self.session(provider, wire, index)
                result = self.submit(session)
                self.assertEqual(result["status"], "known", result)
                diagnostic = json.loads((folder / "network-diagnostics.json").read_bytes())
                self.assertEqual(diagnostic["provider"], provider)
                self.assertEqual([row["phase"] for row in diagnostic["phases"]],
                                 ["dns", "tcp", "tls", "send", "response_headers", "response_body"])
                for phase in diagnostic["phases"]:
                    self.assertEqual(phase["status"], "ok")
                    self.assertGreaterEqual(phase["duration_ns"], 0)
                    self.assertEqual(phase["duration_ns"], phase["finished_monotonic_ns"] - phase["started_monotonic_ns"])
                self.assertEqual(json.loads((folder / "response-headers.json").read_bytes())["headers"]["x-request-id"],
                                 "original-server-request-id")
                self.assertEqual(result["result"]["provenance"]["provider_id"], "original-completion-id")
                local_id = diagnostic["local_request_id"]
                self.assertRegex(local_id, "^reef-[0-9a-f]{64}$")
                self.assertLessEqual(len(local_id.encode("ascii")), 512)
                if provider == "OpenAI":
                    self.assertEqual(diagnostic["client_request_header"], "X-Client-Request-Id")
                    self.assertIn(("X-Client-Request-Id: " + local_id + "\r\n").encode("ascii"), wire.sent[0])
                else:
                    self.assertIsNone(diagnostic["client_request_header"])
                    self.assertNotIn(b"X-Client-Request-Id", wire.sent[0])
                self.assertNotIn(b"diagnostic-test-secret", (folder / "network-diagnostics.json").read_bytes())
                self.assertEqual(self.submit(session), result)
                self.assertEqual(len(wire.sent), 1)

    def test_each_failed_network_phase_is_preserved_without_reconnecting_or_resending(self):
        phases = ["dns", "tcp", "tls", "send", "response_headers", "response_body"]
        for provider_index, provider in enumerate(("OpenAI", "DeepSeek")):
            for phase_index, phase in enumerate(phases):
                with self.subTest(provider=provider, phase=phase):
                    wire = Transport(provider, phase)
                    session, folder, grant = self.session(provider, wire, 10 + 10 * provider_index + phase_index)
                    result = self.submit(session)
                    self.assertEqual((result["status"], result["reason"]), ("unknown", "provider_SSLEOFError"))
                    raw = (folder / "network-diagnostics.json").read_bytes()
                    diagnostic = json.loads(raw)
                    self.assertEqual([row["phase"] for row in diagnostic["phases"]], phases[:phase_index + 1])
                    self.assertEqual(diagnostic["phases"][-1]["error"], {
                        "type": "SSLEOFError", "errno": 8, "library": "SSL", "reason": "UNEXPECTED_EOF_WHILE_READING"})
                    self.assertEqual(diagnostic["phases"][-1]["status"], "error")
                    self.assertNotIn(b"diagnostic-test-secret", raw)
                    before = list(wire.calls)
                    self.assertEqual(self.submit(session), result)
                    self.assertEqual(session.lookup(result["operation"]), result)
                    self.assertEqual(wire.calls, before)
                    self.assertEqual((folder / "network-diagnostics.json").read_bytes(), raw)

    def test_interrupt_during_send_cannot_be_recorded_as_a_successful_send_phase(self):
        wire = Transport("OpenAI")
        original = wire.step
        def interrupted(phase):
            original(phase)
            if phase == "send":
                raise SystemExit(19)
        wire.step = interrupted
        session, folder, _ = self.session("OpenAI", wire)
        with self.assertRaises(SystemExit):
            self.submit(session)
        diagnostic = json.loads((folder / "network-diagnostics.json").read_bytes())
        self.assertEqual(diagnostic["phases"][-1]["status"], "error")
        self.assertFalse((folder / "send-return.json").exists())
        self.assertFalse((folder / "outcome.json").exists())
        self.assertEqual(self.submit(session)["status"], "unknown")
        self.assertEqual(len(wire.sent), 1)

    def test_independent_diagnostic_checks_reject_changed_binding_phases_and_error_fields(self):
        wire = Transport("OpenAI")
        session, folder, grant = self.session("OpenAI", wire)
        self.assertEqual(self.submit(session)["status"], "known")
        path = folder / "network-diagnostics.json"
        original = json.loads(path.read_bytes())
        self.assertEqual(optional_diagnostics(folder, grant, completed=True), {path.name})
        changes = [lambda value: value.update(local_request_id="replacement"),
                   lambda value: value.update(provider="DeepSeek"),
                   lambda value: value.update(grant_sha256="00" * 32),
                   lambda value: value.update(client_request_header=None),
                   lambda value: value["phases"].append(deepcopy(value["phases"][-1])),
                   lambda value: value["phases"][1].update(phase="dns"),
                   lambda value: value["phases"][0].update(duration_ns=-1),
                   lambda value: value["phases"][0].update(duration_ns=True),
                   lambda value: value["phases"][-1].update(status="error", error={"type": "SSLEOFError", "message": "unsafe"}),
                   lambda value: value["phases"][-1].update(status="error", error={"type": "SSLEOFError", "reason": "unsafe text"})]
        for change in changes:
            with self.subTest(change=change):
                altered = deepcopy(original)
                change(altered)
                path.write_bytes(cognition.canonical(altered))
                with self.assertRaises(ValueError):
                    optional_diagnostics(folder, grant, completed=True)
        path.unlink()
        self.assertEqual(optional_diagnostics(folder, grant, completed=True), set())

    def test_error_mnemonics_cannot_reflect_credentials_or_free_form_messages(self):
        wire = Transport("DeepSeek")
        def fail(phase):
            wire.calls.append(phase)
            if phase == "tls":
                error = ssl.SSLCertVerificationError(1, "diagnostic-test-secret exception message")
                error.library, error.reason = "diagnostic-test-secret", "arbitrary response text"
                error.verify_code = 20
                raise error
        wire.step = fail
        session, folder, grant = self.session("DeepSeek", wire)
        self.assertEqual(self.submit(session)["reason"], "provider_SSLCertVerificationError")
        diagnostic = json.loads((folder / "network-diagnostics.json").read_bytes())
        self.assertEqual(diagnostic["phases"][-1]["error"], {"type": "SSLCertVerificationError", "errno": 1, "verify_code": 20})
        self.assertEqual(optional_diagnostics(folder, grant), {"network-diagnostics.json"})

    def test_tcp_preserves_existing_resolver_order_but_never_retries_after_tls_failure(self):
        wire = Transport("OpenAI", "tls")
        first_socket = wire.socket
        def connect_socket(*args):
            tcp = first_socket(*args)
            if not getattr(wire, "failed_first_address", False):
                wire.failed_first_address = True
                def refused(address):
                    wire.calls.append("tcp-refused")
                    raise ConnectionRefusedError(111, "diagnostic-test-secret")
                tcp.connect = refused
            return tcp
        wire.socket = connect_socket
        original_resolve = wire.getaddrinfo
        wire.getaddrinfo = lambda *args: original_resolve(*args) * 2
        session, folder, _ = self.session("OpenAI", wire)
        self.assertEqual(self.submit(session)["reason"], "provider_SSLEOFError")
        self.assertEqual(wire.calls, ["dns", "tcp-refused", "tcp", "tls"])
        self.assertEqual(wire.sent, [])
        diagnostic = json.loads((folder / "network-diagnostics.json").read_bytes())
        self.assertEqual([row["phase"] for row in diagnostic["phases"]], ["dns", "tcp", "tls"])

    def test_unknown_send_audit_rejects_diagnostics_that_contradict_completed_write(self):
        import tests.verification.task_lifecycle.test_verify_live_negative as controls
        from verification.task_lifecycle.verify_live_negative import provider_observation
        fixture = controls.NegativeProviderProofTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        grant = fixture.run["provider_grant"]
        value = {"format": "reef-provider-network-diagnostics-v1", "provider": "OpenAI",
            "grant_id": grant["grant_id"], "grant_sha256": cognition.digest(grant),
            "request_sha256": grant["request_sha256"],
            "local_request_id": "reef-" + cognition.digest({"grant_id": grant["grant_id"],
                                                          "request_sha256": grant["request_sha256"]}),
            "client_request_header": "X-Client-Request-Id", "phases": []}
        for index, phase in enumerate(("dns", "tcp", "tls", "send")):
            value["phases"].append({"phase": phase, "started_monotonic_ns": index * 1000,
                "finished_monotonic_ns": index * 1000 + 500, "duration_ns": 500, "status": "ok", "error": None})
        fixture.write("network-diagnostics.json", value)
        self.assertEqual(provider_observation(fixture.root, fixture.run, fixture.guests, "F2U"), 1)
        for mutate in (lambda item: item["phases"].pop(),
                       lambda item: item["phases"][-1].update(status="error", error={"type": "SSLEOFError"})):
            altered = deepcopy(value)
            mutate(altered)
            fixture.write("network-diagnostics.json", altered)
            with self.assertRaises(controls.InvalidProof):
                provider_observation(fixture.root, fixture.run, fixture.guests, "F2U")

    def test_global_deadline_stops_before_another_resolved_address_or_http_send(self):
        wire = Transport("OpenAI")
        resolve, make_socket = wire.getaddrinfo, wire.socket
        wire.getaddrinfo = lambda *args: resolve(*args) * 2
        handler, connections, closed = {}, [], []
        def socket_with_deadline(*args):
            tcp = make_socket(*args)
            number = len(connections) + 1
            def connect(address):
                connections.append(number)
                if number == 1:
                    handler["callback"](99, None)
            tcp.connect = connect
            tcp.close = lambda: closed.append(number)
            return tcp
        wire.socket = socket_with_deadline
        real_deadline = cognition._ProviderSender._deadline
        @contextmanager
        def portable_deadline(seconds):
            # Execute the actual timer handler and context manager on Windows;
            # only timer registration is substituted. Restore os.name before
            # any backend file access or transport phase is performed.
            with ExitStack() as active:
                with patch.object(cognition.os, "name", "posix"):
                    active.enter_context(real_deadline(seconds))
                yield
        def signal_handler(number, callback):
            handler["callback"] = callback
            return 0
        session, folder, grant = self.session("OpenAI", wire)
        with patch.object(cognition.signal, "ITIMER_REAL", 0, create=True), \
                patch.object(cognition.signal, "SIGALRM", 99, create=True), \
                patch.object(cognition.signal, "getitimer", return_value=(0.0, 0.0), create=True), \
                patch.object(cognition.signal, "setitimer", create=True), \
                patch.object(cognition.signal, "signal", side_effect=signal_handler), \
                patch.object(cognition._ProviderSender, "_deadline", side_effect=portable_deadline):
            result = self.submit(session)
            self.assertEqual((result["status"], result["reason"]), ("unknown", "provider_TimeoutError"))
            self.assertEqual(self.submit(session), result)
            self.assertEqual(session.lookup(result["operation"]), result)
        self.assertEqual(connections, [1])
        self.assertEqual(closed, [1])
        self.assertEqual(wire.sent, [])
        self.assertTrue((folder / "reservation.json").exists())
        self.assertFalse((folder / "send-enter.json").exists())
        diagnostic = json.loads((folder / "network-diagnostics.json").read_bytes())
        self.assertEqual([row["phase"] for row in diagnostic["phases"]], ["dns", "tcp"])
        self.assertEqual(diagnostic["phases"][-1]["error"], {"type": "TimeoutError"})
        self.assertEqual(optional_diagnostics(folder, grant), {"network-diagnostics.json"})


if __name__ == "__main__":
    unittest.main()
