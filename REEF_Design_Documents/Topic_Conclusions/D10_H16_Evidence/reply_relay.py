"""Loopback HTTP relay that can withhold one successful checkpoint finish reply."""

import http.client
import json
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/checkpoint":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError
            body = self.rfile.read(size)
            request = json.loads(body)
        except ValueError:
            self.send_error(400)
            return
        relay = self.server.relay
        headers = {"Authorization": self.headers.get("Authorization", ""), "Content-Type": "application/json"}
        with closing(http.client.HTTPConnection("127.0.0.1", relay.upstream_port, timeout=5)) as conn:
            conn.request("POST", self.path, body, headers)
            upstream = conn.getresponse()
            response = upstream.read()
            status = upstream.status
        if relay.withhold(request, status, response):
            # No status line, headers, or body for this one response entered the SSH path.
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


class ReplyRelay:
    def __init__(self, upstream_port):
        self.upstream_port = upstream_port
        self.domain = None
        self.record = None
        self.lock = Lock()
        self.held = Event()
        self.discard = Event()
        self.discarded = Event()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.relay = self
        self.port = self.server.server_address[1]
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.discard.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def arm(self, domain):
        with self.lock:
            if self.domain is not None:
                raise RuntimeError("Relay already armed")
            self.domain = domain

    def withhold(self, request, status, response):
        with self.lock:
            if (self.domain is None or request.get("branch") != self.domain or request.get("op") != "finish"
                    or status != 200 or self.record is not None):
                return False
            ack = json.loads(response)
            self.record = {
                "domain": self.domain, "op": "finish", "http_status_from_witness": status,
                "upstream_reply_bytes": len(response), "downstream_reply_bytes": 0,
                "external_reply": {k: ack[k] for k in ("generation", "pending", "digest", "visibility")},
                "held_utc": datetime.now(UTC).isoformat(),
            }
            self.held.set()
        released = self.discard.wait(timeout=40)
        self.record["controller_requested_discard"] = released
        self.record["discarded_utc"] = datetime.now(UTC).isoformat()
        self.discarded.set()
        return True
