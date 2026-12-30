"""Local TLS peer. Observe connections and HTTP requests independently."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import socket
import ssl
from ssl import create_default_context
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.headers_seen.set()
        size = int(self.headers["Content-Length"])
        try:
            body = self.rfile.read(size)
        except ConnectionResetError:
            return
        if len(body) != size:
            return
        request = json.loads(body)
        self.server.posts.append(request)
        response = self.server.respond(request)
        if response is None:
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, *args):
        pass


class TLSPeer(ThreadingHTTPServer):
    """Drop selected connections after the ClientHello, before any HTTP."""

    def __init__(self, case, respond, *, drops=1, delay=0, hostname_matches=True):
        openssl = shutil.which("openssl")
        if not openssl:
            raise unittest.SkipTest("Local TLS fixture needs the openssl command")
        root = Path(case.enterContext(tempfile.TemporaryDirectory()))
        cert, key = root / "cert.pem", root / "key.pem"
        subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-keyout", str(key), "-out", str(cert), "-days", "1",
                        "-subj", "/CN=fixture", "-addext",
                        "subjectAltName=IP:127.0.0.1" if hostname_matches else "subjectAltName=DNS:wrong.invalid"],
                       check=True, capture_output=True)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(cert, key)
        self.client = create_default_context(cafile=str(cert))
        self.respond, self.drops, self.delay = respond, drops, delay
        self.connections, self.posts, self.errors = [], [], []
        self.lock = threading.Lock()
        self.headers_seen = threading.Event()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.endpoint = f"https://127.0.0.1:{self.server_port}/responses"
        case.addCleanup(self.server_close)
        threading.Thread(target=self.serve_forever, args=(.01,), daemon=True).start()
        case.addCleanup(self.shutdown)
        case.enterContext(patch("ssl.create_default_context", return_value=self.client))

    def finish_request(self, request, address):
        with self.lock:
            self.connections.append(time.monotonic())
            number = len(self.connections)
            drop = self.drops(number) if callable(self.drops) else number <= self.drops
        request.settimeout(10)
        if drop:
            with request.makefile("rb") as reader:
                header = reader.read(5)
                size = int.from_bytes(header[3:], "big")
                hello = reader.read(size)
                if header[:1] != b"\x16" or hello[:1] != b"\x01" or len(hello) != size:
                    self.errors.append("Expected TLS ClientHello")
                    return
            time.sleep(self.delay)
            request.shutdown(socket.SHUT_WR)
            return
        try:
            with self.tls.wrap_socket(request, server_side=True) as secured:
                super().finish_request(secured, address)
        except ssl.SSLError as exc:
            self.errors.append(exc.reason)
        except (ConnectionResetError, ConnectionAbortedError) as exc:
            # A refused HTTP handoff can discard the fresh TLS socket.
            self.errors.append(type(exc).__name__)
