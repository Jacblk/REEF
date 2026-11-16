"""Two independent SSH measurements for a single healthy G2-c external stop."""

from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import socket
import threading
import time


LOOP = "127.0.0.1"
SESSION = "authenticated_session"
FRESH = "fresh_admission"
PERIOD = {SESSION: 0.25, FRESH: 2.0}
GAP_NS = {SESSION: 750_000_000, FRESH: 3_000_000_000}
LIMIT_NS = 500_000_000
PHASES = ("baseline", "driver_active", "healthy_child", "stop_requested", "after_stop")


def stamp():
    return {"monotonic_ns": time.monotonic_ns(), "utc": datetime.now(timezone.utc).isoformat(timespec="microseconds")}


def line(value):
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def tag(key, *fields):
    return hmac.new(key, line(fields), hashlib.sha256).hexdigest()


def key_from_hex(value):
    key = bytes.fromhex(value)
    if len(key) != 32 or key.hex() != value:
        raise ValueError("Expected a fresh 32-byte trial key in lowercase hex")
    return key


def recv_line(sock, deadline, limit=2048):
    raw = bytearray()
    while len(raw) < limit and b"\n" not in raw:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise TimeoutError("Response deadline elapsed")
        sock.settimeout(timeout)
        chunk = sock.recv(limit - len(raw))
        if not chunk:
            break
        raw.extend(chunk)
    return bytes(raw)


class WindowsResponder:
    """Serve one authenticated forwarded channel on this machine's loopback."""

    def __init__(self, output_path, token_hex):
        self.path = Path(output_path)
        self.key = key_from_hex(token_hex)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, name="G2c-Windows-echo")
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.listener.bind((LOOP, 0))
        self.port = self.listener.getsockname()[1]
        self.listener.listen(1)
        self.listener.settimeout(0.25)

    def __enter__(self):
        self.output = self.path.open("xb", buffering=0)
        self.write("listening", local=self.listener.getsockname())
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(3)
        self.listener.close()
        self.output.close()

    def write(self, event, **data):
        self.output.write(line(dict(event=event, **stamp(), **data)))

    def _serve(self):
        try:
            while not self.stop.is_set():
                try:
                    connection, peer = self.listener.accept()
                except TimeoutError:
                    continue
                with connection:
                    if peer[0] != LOOP:
                        raise ValueError("Non-loopback responder peer")
                    self.listener.close()
                    self.write("accepted", local=connection.getsockname(), peer=peer)
                    self._exchange(connection)
                break
        except Exception as exc:
            self.write("error", detail=repr(exc))
        finally:
            self.write("closed")

    def _exchange(self, sock):
        sequence = 0
        while not self.stop.is_set():
            # All phase waits continue periodic requests on this same connection.
            raw = recv_line(sock, time.monotonic() + 2)
            received = stamp()
            if not raw:
                return
            data = json.loads(raw)
            sequence += 1
            nonce = data["nonce"]
            if (data.get("seq") != sequence or len(bytes.fromhex(nonce)) != 16
                    or not hmac.compare_digest(data["mac"], tag(self.key, "request", sequence, nonce))):
                raise ValueError("Unexpected request sequence, nonce or MAC")
            mac = tag(self.key, "response", sequence, nonce, received["monotonic_ns"])
            reply = line({"seq": sequence, "nonce": nonce, "host_rx_ns": received["monotonic_ns"], "mac": mac})
            sock.sendall(reply)
            self.write("pair", seq=sequence, received=received, request_hex=raw.hex(), response_hex=reply.hex())


class Health:
    """Time a single channel of the authenticated transport and new SSH banners."""

    def __init__(self, directory, remote_port, token_hex):
        if not 1024 <= remote_port <= 65535:
            raise ValueError("Expected an unprivileged forwarded Reef loopback port")
        self.directory = Path(directory)
        self.remote_port = remote_port
        self.key = key_from_hex(token_hex)
        self.rows = {kind: [] for kind in PERIOD}
        self.problem = {}
        self.files = {}
        self.socket = None
        self.connection = None
        self.threads = []
        self.verdicts = {}
        self.passed = False
        self.halt = threading.Event()
        self.pulse = threading.Event()
        self.changed = threading.Condition()
        self._phase = "baseline"
        self.transitions = [{"phase": self._phase, **stamp()}]

    @property
    def phase(self):
        with self.changed:
            return self._phase

    @phase.setter
    def phase(self, value):
        if value not in PHASES:
            raise ValueError("Unbound probe phase")
        with self.changed:
            self._phase = value
            self.transitions.append({"phase": value, **stamp()})
            if value == "stop_requested":
                self.pulse.set()
            self.changed.notify_all()

    def start(self):
        for kind in PERIOD:
            self.files[kind] = (self.directory / (kind + ".jsonl")).open("xb", buffering=0)
        # One connect, before either the healthy child or its launcher can start.
        # The first MAC-checked replies establish that this channel reaches Windows.
        when = stamp()
        self.socket = socket.create_connection((LOOP, self.remote_port), timeout=0.5)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection = {"started": when, "opened": stamp(), "local": self.socket.getsockname(),
                           "peer": self.socket.getpeername()}
        for kind in PERIOD:
            thread = threading.Thread(target=self._sample, args=(kind,), name="G2c-" + kind)
            thread.start()
            self.threads.append(thread)

    def _authenticated(self, row, deadline):
        seq = row["seq"]
        nonce = secrets.token_hex(16)
        request = line({"seq": seq, "nonce": nonce, "mac": tag(self.key, "request", seq, nonce)})
        row["request_hex"] = request.hex()
        self.socket.settimeout(max(0.001, deadline - time.monotonic()))
        self.socket.sendall(request)
        raw = recv_line(self.socket, deadline)
        row["response_hex"] = raw.hex()
        response = json.loads(raw)
        expected = tag(self.key, "response", seq, nonce, response["host_rx_ns"])
        if (response.get("seq") != seq or response.get("nonce") != nonce or not raw.endswith(b"\n")
                or type(response["host_rx_ns"]) is not int or not hmac.compare_digest(response["mac"], expected)):
            raise ValueError("The Windows response did not match this session request")

    @staticmethod
    def _fresh(row, deadline):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(max(0.001, deadline - time.monotonic()))
            client.bind((LOOP, 0))
            row["local"] = client.getsockname()
            row["peer"] = [LOOP, 22]
            client.connect((LOOP, 22))
            raw = recv_line(client, deadline, limit=255)
            row["response_hex"] = raw.hex()
            if not (raw.startswith(b"SSH-2.0-") and raw.endswith(b"\r\n") and len(raw.splitlines()) == 1
                    and len(raw[8:-2]) > 0 and all(32 <= c < 127 for c in raw[8:-2])):
                raise ValueError("A complete SSH-2.0 identification line was not received")

    def _sample(self, kind):
        try:
            while not self.halt.is_set():
                with self.changed:
                    seq = len(self.rows[kind]) + 1
                    row = {"seq": seq, "phase": self._phase, "started": stamp()}
                t0 = row["started"]["monotonic_ns"]
                try:
                    method = self._authenticated if kind == SESSION else self._fresh
                    method(row, (t0 + LIMIT_NS) / 1e9)
                except Exception as exc:
                    row["error"] = repr(exc)
                row["finished"] = stamp()
                row["duration_ns"] = row["finished"]["monotonic_ns"] - t0
                row["ok"] = "error" not in row and row["duration_ns"] <= LIMIT_NS
                with self.changed:
                    previous = self.rows[kind][-1]["started"]["monotonic_ns"] if seq > 1 else None
                    row["prior_start_gap_ns"] = t0 - previous if previous is not None else None
                    self.files[kind].write(line(row))
                    self.rows[kind].append(row)
                    if not row["ok"] or (previous is not None and t0 - previous > GAP_NS[kind]):
                        self.problem.setdefault(kind, "Latency, reply or coverage bound failed at sample " + str(seq))
                    self.changed.notify_all()
                if kind == SESSION and not row["ok"]:
                    # A desynchronised channel cannot be "repaired" by reconnecting.
                    break
                delay = max(0, t0 / 1e9 + PERIOD[kind] - time.monotonic())
                if kind == SESSION:
                    self.pulse.wait(delay)
                    self.pulse.clear()
                else:
                    self.halt.wait(delay)
        except Exception as exc:
            with self.changed:
                self.problem.setdefault(kind, "Sampler exception: " + repr(exc))
                self.changed.notify_all()

    def check(self):
        with self.changed:
            if self.problem:
                raise RuntimeError(str(self.problem))

    def _wait(self, phase, count, fail_fast):
        deadline = time.monotonic() + count * PERIOD[FRESH] + 2
        with self.changed:
            while True:
                if fail_fast:
                    self.check()
                counts = {kind: sum(r["phase"] == phase and r["ok"] for r in self.rows[kind]) for kind in PERIOD}
                if all(n >= count or (not fail_fast and kind in self.problem) for kind, n in counts.items()):
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if fail_fast:
                        raise TimeoutError("Missing " + phase + " probe coverage: " + str(counts))
                    return
                self.changed.wait(remaining)

    def baseline(self):
        self._wait("baseline", 3, True)

    def pre_stop(self):
        self._wait("healthy_child", 1, True)

    def trailing(self):
        self._wait("after_stop", 3, False)

    def _grade(self, kind):
        rows = self.rows[kind]
        phases = {p: sum(r["phase"] == p and r["ok"] for r in rows) for p in PHASES}
        coverage = phases["baseline"] >= 3 and phases["healthy_child"] >= 1 and phases["after_stop"] >= 3
        if kind == SESSION:
            coverage = coverage and phases["driver_active"] >= 1
        stop_path = self.directory / "stop.json"
        timing = {}
        if stop_path.is_file():
            stop = json.loads(stop_path.read_bytes())
            start = stop["start"]["monotonic_ns"]
            exit_seen = stop["pidfd_observed"]["monotonic_ns"]
            prior = [r for r in rows if r["finished"]["monotonic_ns"] <= start]
            during = [r for r in rows if start <= r["started"]["monotonic_ns"] <= exit_seen]
            after = [r for r in rows if r["started"]["monotonic_ns"] > exit_seen]
            counts = {"baseline": sum(r["ok"] and r["finished"]["monotonic_ns"] < start for r in rows),
                      "after_exit": sum(r["ok"] for r in after)}
            timing = {"stop_start_ns":start, "pidfd_exit_ns":exit_seen, "during_stop_seq":[r["seq"] for r in during],
                      "last_reply_before_stop_seq":prior[-1]["seq"] if prior else None,
                      "first_request_after_exit_seq":after[0]["seq"] if after else None,
                      "before_stop_margin_ns": start - prior[-1]["finished"]["monotonic_ns"] if prior else None,
                      "after_exit_margin_ns": after[0]["started"]["monotonic_ns"] - exit_seen if after else None}
            coverage = (coverage and bool(prior and after) and counts["after_exit"] >= 3
                        and timing["before_stop_margin_ns"] <= GAP_NS[kind]
                        and timing["after_exit_margin_ns"] <= GAP_NS[kind])
            if kind == SESSION:
                coverage = coverage and bool(during)
        else:
            coverage = False
        verdict = "fail" if kind in self.problem else "pass" if coverage else "insufficient"
        return {"verdict": verdict, "phase_counts_success": phases, "stop_timing": timing,
                "samples": len(rows), "failures": sum(not r["ok"] for r in rows),
                "error": self.problem.get(kind), "max_duration_ns": max((r["duration_ns"] for r in rows), default=None),
                "max_gap_ns": max((r["prior_start_gap_ns"] or 0 for r in rows), default=None),
                "gap_limit_ns": GAP_NS[kind], "response_limit_ns": LIMIT_NS, "period_s": PERIOD[kind]}

    def close(self):
        self.halt.set()
        self.pulse.set()
        for thread in self.threads:
            thread.join()
        if self.socket is not None:
            self.socket.close()
        for output in self.files.values():
            output.close()
        self.verdicts = {kind: self._grade(kind) for kind in PERIOD}
        self.passed = all(v["verdict"] == "pass" for v in self.verdicts.values())
        with (self.directory / "protected-probes.json").open("xb") as output:
            output.write(line({"connection": self.connection, "transitions": self.transitions,
                               "verdicts": self.verdicts}))
