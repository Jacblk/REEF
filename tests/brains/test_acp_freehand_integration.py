"""Integration tests for REEF ACPBackend against FreeHand's ACP v1 wire contract.

1. Always-on tests exercise ``reef.brains.ACPBackend`` against
   ``_freehand_acp_fixture.py``, which mirrors ``freehand acp``'s JSON-RPC v1
   surface (``initialize`` with ``loadSession: true``, ``session/new``,
   ``session/load``, streamed ``session/prompt``, and ``session/cancel``, with
   zero client filesystem/terminal RPCs).
2. Optional black-box test launches the real ``freehand acp`` binary against a
   local loopback mock OpenAI-compatible HTTP server (zero external network or
   provider spend) whenever ``freehand`` is installed on ``PATH``.
"""

from __future__ import annotations

from dataclasses import replace
import http.server
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest

from reef.brains import ACPBackend
from reef.brains.contracts import BackendCall, BrainConnection


class _MockOpenAIChatHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        _ = self.rfile.read(length) if length > 0 else b""
        chunks = [
            {"id": "chatcmpl-local", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "local-freehand-ok"}, "finish_reason": None}]},
            {"id": "chatcmpl-local", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


class TestACPFreeHandIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="reef-fh-acp-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.backend = ACPBackend()
        self.addCleanup(self.backend.close)
        self.events: list[dict] = []

    def _emit(self, event: dict) -> None:
        self.events.append(event)

    def _allow(self, action: str, arguments: dict) -> bool:
        return True

    def _fixture_call(self, **changes) -> BackendCall:
        conn = BrainConnection(
            "freehand-fixture",
            1,
            "FreeHand",
            "none",
            None,
            "acp",
            "1",
            "external_runtime",
            "local",
            options={
                "command": [sys.executable, "-u", str(Path(__file__).with_name("_freehand_acp_fixture.py"))],
                "cwd": str(self.root),
                "timeout_seconds": 5,
            },
            capabilities=tuple(self.backend.capabilities),
        )
        return BackendCall(conn, "1" * 32, 1, None, None, "2" * 32, **changes)

    def test_freehand_acp_contract_open_prompt_resume_and_cancel(self) -> None:
        call = self._fixture_call()
        opened = self.backend.open(call, self._emit, self._allow)
        self.assertEqual(opened.state, "ready", opened)
        self.assertTrue(opened.session_id and opened.session_id.startswith("fh-"))

        prompt_call = replace(call, session_id=opened.session_id, turn_id="3" * 32)
        done = self.backend.submit(prompt_call, "hello", self._emit, self._allow)
        self.assertEqual(done.state, "completed", done)
        joined = "".join(ev["text"] for ev in self.events if ev.get("kind") == "output")
        self.assertEqual(joined, "freehand-acp:hello")

        # Resume the same session via session/load (loadSession=True).
        self.events.clear()
        resumed = self.backend.resume(
            replace(call, session_id=opened.session_id, operation_id="4" * 32),
            self._emit,
            self._allow,
        )
        self.assertEqual(resumed.state, "ready", resumed)

        # Cancel an in-flight slow turn cleanly via session/cancel.
        slow_call = replace(call, session_id=opened.session_id, turn_id="5" * 32, operation_id="6" * 32)
        outcome: list = []

        def worker() -> None:
            outcome.append(self.backend.submit(slow_call, "slow task", self._emit, self._allow))

        t = threading.Thread(target=worker)
        t.start()
        deadline = time.monotonic() + 3.0
        while not self.events and time.monotonic() < deadline:
            time.sleep(0.02)
        cancel_res = self.backend.interrupt(
            replace(slow_call, operation_id="7" * 32),
            self._emit,
            self._allow,
        )
        self.assertEqual(cancel_res.state, "running")
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(outcome), 1)
        self.assertEqual(outcome[0].state, "cancelled")

    @unittest.skipUnless(shutil.which("freehand"), "freehand CLI not installed on PATH")
    def test_real_freehand_acp_binary_against_local_mock_server(self) -> None:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIChatHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        freehand_bin = shutil.which("freehand")
        assert freehand_bin is not None
        conn = BrainConnection(
            "freehand-live-local",
            1,
            "FreeHand",
            "none",
            None,
            "acp",
            "1",
            "external_runtime",
            "local",
            options={
                "command": [
                    freehand_bin,
                    "--provider", "openai-chat",
                    "--api-base", f"http://127.0.0.1:{port}/v1",
                    "--model", "mock-local",
                    "acp",
                ],
                "cwd": str(self.root),
                "timeout_seconds": 15,
            },
            capabilities=tuple(self.backend.capabilities),
        )
        call = BackendCall(conn, "a" * 32, 1, None, None, "b" * 32)
        opened = self.backend.open(call, self._emit, self._allow)
        self.assertEqual(opened.state, "ready", opened)
        done = self.backend.submit(
            replace(call, session_id=opened.session_id, turn_id="c" * 32, operation_id="d" * 32),
            "say ok",
            self._emit,
            self._allow,
        )
        self.assertEqual(done.state, "completed", done)
        joined = "".join(ev["text"] for ev in self.events if ev.get("kind") == "output")
        self.assertIn("local-freehand-ok", joined)


if __name__ == "__main__":
    unittest.main()
