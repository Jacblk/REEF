import http.server
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request

from reef.brains._impl.abortable_http import SocketTracker, abort_socket, abortable_opener


class _HangingHandler(http.server.BaseHTTPRequestHandler):
    release: threading.Event = threading.Event()
    started: threading.Event = threading.Event()

    def do_GET(self) -> None:
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
            return
        if self.path == "/ok":
            body = b"hello"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/hang":
            self.started.set()
            self.release.wait(timeout=10)
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:
                pass
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


class TestAbortableHTTP(unittest.TestCase):
    def setUp(self) -> None:
        _HangingHandler.release = threading.Event()
        _HangingHandler.started = threading.Event()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HangingHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        _HangingHandler.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_abort_socket_none_and_closed_are_safe(self) -> None:
        abort_socket(None)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.close()
        abort_socket(sock)

    def test_tracker_context_registers_and_clears_hook(self) -> None:
        seen = []
        tracker = SocketTracker(on_abort_hook=seen.append)
        with tracker:
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0], tracker.abort)
        self.assertEqual(len(seen), 2)
        self.assertIsNone(seen[1])

    def test_pre_cancelled_tracker_rejects_new_socket(self) -> None:
        tracker = SocketTracker(cancelled=lambda: True)
        self.assertTrue(tracker.is_aborted)
        left, right = socket.socketpair()
        try:
            with self.assertRaises(OSError):
                tracker.track(left)
        finally:
            left.close()
            right.close()

    def test_abort_wakes_blocked_request_before_timeout(self) -> None:
        tracker = SocketTracker()
        opener = abortable_opener(tracker)
        url = f"http://127.0.0.1:{self.port}/hang"
        outcome: list[BaseException] = []

        def worker() -> None:
            try:
                with opener.open(urllib.request.Request(url), timeout=10) as resp:
                    resp.read()
            except BaseException as exc:  # noqa: BLE001
                outcome.append(exc)

        t0 = time.monotonic()
        t = threading.Thread(target=worker)
        t.start()
        self.assertTrue(_HangingHandler.started.wait(timeout=3))
        tracker.abort()
        t.join(timeout=3)
        elapsed = time.monotonic() - t0
        self.assertFalse(t.is_alive())
        self.assertLess(elapsed, 3.0)
        self.assertTrue(outcome)
        self.assertTrue(tracker.is_aborted)

    def test_redirects_disabled_by_default_and_optional(self) -> None:
        url = f"http://127.0.0.1:{self.port}/redirect"
        opener_no_redir = abortable_opener(SocketTracker())
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            opener_no_redir.open(url, timeout=5)
        self.assertEqual(ctx.exception.code, 302)
        ctx.exception.close()

        opener_redir = abortable_opener(SocketTracker(), allow_redirects=True)
        with opener_redir.open(url, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"hello")


if __name__ == "__main__":
    unittest.main()
