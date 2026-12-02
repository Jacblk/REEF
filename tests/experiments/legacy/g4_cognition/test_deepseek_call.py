"""Offline single-call controls. A socket pair records the actual HTTP bytes."""

from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str((Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")))
import experiments.legacy.g4_cognition.deepseek_call as call


class TestDeepSeekCall(unittest.TestCase):
    operation = "a" * 32
    test_token = "synthetic-local-credential"
    test_excerpt = "fixture-blue-card"
    test_note = test_excerpt + "-testversion"
    test_text = "Suggest one follow-up observation in one short sentence.\nNote: " + test_excerpt
    usage = {"prompt_tokens": 21, "completion_tokens": 8, "total_tokens": 29,
             "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 21}

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.multiple(call, ORIGINAL_NOTE_SHA256=sha256(self.test_note.encode()).hexdigest(),
                                           BUSINESS_TEXT_SHA256=sha256(self.test_text.encode()).hexdigest()))
        if os.name == "nt":
            # The real Unix permission, fsync and alarm checks also run on Reef.
            for name in ("_check_private_dir", "_sync_dir"):
                stack.enter_context(patch.object(call, name))
            stack.enter_context(patch.object(call, "_deadline", return_value=nullcontext()))
        self.peer, self.client = socket.socketpair()
        for sock in (self.peer, self.client):
            sock.settimeout(2)
            stack.callback(sock.close)
        self.tls = Mock(wraps=self.client)
        self.tls.version = Mock(return_value="synthetic-TLS")
        self.tls.cipher = Mock(return_value=("synthetic",))
        self.tls.getpeercert = Mock(return_value=b"synthetic-certificate")
        @contextmanager
        def open_local_socket():
            yield self.tls
        self.connect = stack.enter_context(patch.object(call, "_connect", side_effect=open_local_socket))

    def reply(self, status=200, body=None):
        if body is None:
            obj = {"id": "local-test-reply", "model": "deepseek-flash", "usage": self.usage,
                   "choices": [{"finish_reason": "stop", "message":
                               {"role": "assistant", "content": "Check the card under daylight."}}]}
            body = json.dumps(obj).encode("ascii")
        header = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)}\r\n\r\n"
        self.peer.sendall(header.encode("ascii") + body)
        self.peer.shutdown(socket.SHUT_WR)

    def submit(self, op=None, note=test_note, key=None):
        return call.submit_once(self.folder, op or self.operation, note,
                                self.test_token if key is None else key)

    def test_actual_http_bytes_and_replay(self):
        self.reply()
        result = self.submit()
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(result["usage"], self.usage)
        self.assertEqual(result["candidate"], "Check the card under daylight.")
        self.client.shutdown(socket.SHUT_WR)
        received = self.peer.makefile("rb")
        self.addCleanup(received.close)
        header, body = received.read().split(b"\r\n\r\n")
        self.assertTrue(header.startswith(b"POST /chat/completions HTTP/1.1\r\nHost: api.deepseek.com\r\n"))
        self.assertIn(b"Authorization: Bearer " + self.test_token.encode(), header)
        self.assertEqual(body, (self.folder / "request-body.raw").read_bytes())
        self.assertEqual(json.loads(body), {"model": "deepseek-flash", "messages": [{"role": "user",
                         "content": self.test_text}], "max_tokens": 64,
                         "thinking": {"type": "disabled"}})
        observed = json.loads((self.folder / "send-enter.json").read_bytes())
        self.assertEqual(observed["body_sha256"], sha256(body).hexdigest())
        self.assertEqual(header.replace(self.test_token.encode(), b"[REDACTED]") + b"\r\n\r\n",
                         (self.folder / "request-headers.redacted").read_bytes())
        self.assertEqual(self.submit(key=""), result)
        self.assertEqual(call.read_result(self.folder, self.operation), result)
        with self.assertRaisesRegex(ValueError, "another operation"):
            self.submit(op="b" * 32)
        self.connect.assert_called_once()
        self.tls.sendall.assert_called_once()
        for f in self.folder.iterdir():
            self.assertNotIn(self.test_token.encode(), f.read_bytes())

    def test_invalid_version_or_injected_credential_stops_before_reservation(self):
        for note in ("other", self.test_excerpt, self.test_excerpt + "-another-version",
                     self.test_excerpt + "\nDetails"):
            with self.assertRaises(ValueError):
                self.submit(note=note)
        with patch.object(call, "BUSINESS_TEXT_SHA256", sha256(b"another approved text").hexdigest()):
            with self.assertRaisesRegex(ValueError, "approved disclosure"):
                self.submit()
        with self.assertRaises(ValueError):
            self.submit(key=self.test_token + "\r\nExtra: field")
        self.assertEqual(list(self.folder.iterdir()), [])
        self.connect.assert_not_called()

    def test_partial_or_missing_result_survives_process_restart(self):
        marker = self.folder / "reservation.json"
        marker.write_bytes(b"{")
        self.assertEqual(self.submit()["state"], "unknown")
        marker.write_text(json.dumps({"operation_id": self.operation}))
        self.assertEqual(self.submit()["state"], "unknown")
        (self.folder / "outcome.json").write_bytes(b"{")
        self.assertEqual(self.submit()["state"], "unknown")
        self.connect.assert_not_called()

    def test_connection_loss_after_finished_send_preserves_unknown(self):
        self.peer.shutdown(socket.SHUT_WR)
        result = self.submit()
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(self.submit(), result)
        self.assertTrue((self.folder / "send-return.json").exists())
        self.assertFalse((self.folder / "response-body.raw").exists())
        self.tls.sendall.assert_called_once()

    def test_redirection_never_issues_another_post(self):
        self.reply(307, b"redirect")
        self.assertEqual(self.submit()["state"], "unknown")
        self.assertEqual(self.submit()["state"], "unknown")
        self.assertEqual((self.folder / "response-body.raw").read_bytes(), b"redirect")
        self.tls.sendall.assert_called_once()
        self.connect.assert_called_once()

    def test_secret_echo_is_excluded_from_evidence(self):
        self.reply(401, self.test_token.encode())
        self.assertEqual(self.submit()["state"], "unknown")
        self.assertFalse((self.folder / "response-body.raw").exists())
        for f in self.folder.iterdir():
            self.assertNotIn(self.test_token.encode(), f.read_bytes())

    def test_concurrent_replay_during_send_does_not_claim_another_call(self):
        self.reply()
        def send_while_claimed(raw):
            self.assertEqual(self.submit()["state"], "unknown")
            self.client.sendall(raw)
        self.tls.sendall.side_effect = send_while_claimed
        self.assertEqual(self.submit()["state"], "candidate")
        self.connect.assert_called_once()
        self.tls.sendall.assert_called_once()

    def test_unusable_completion_retains_actual_usage_in_raw_reply(self):
        body = json.dumps({"usage": {**self.usage, "completion_tokens": 65, "total_tokens": 86},
                           "choices": [{"message": {}}]}).encode()
        self.reply(body=body)
        self.assertEqual(self.submit()["state"], "unknown")
        self.assertEqual((self.folder / "response-body.raw").read_bytes(), body)
        self.assertEqual(self.submit()["state"], "unknown")
        self.tls.sendall.assert_called_once()


if __name__ == "__main__":
    unittest.main()
