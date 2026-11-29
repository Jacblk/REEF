"""Bounded guest transport for legacy relay controls and local controllers.

The legacy RPC methods retain the earlier supervisor-workflow regression seam.
The controller method instead accepts only guest-originated requests and outcomes;
the supervisor dispatches them without choosing the next business call. Neither
path interprets model text as executable instructions.
"""

import base64
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .contracts import json_copy


MAX_BYTES = 32768
CHUNK = 768
STATES = ("completed", "recoverable", "waiting", "unknown", "deferred", "declined")
CONTROLLER_STATES = (*STATES, "resting")


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def guest_init():
    return Path(__file__).with_name("task_guest.sh").read_bytes().replace(b"\r\n", b"\n")


class GuestSession:
    """Legacy proxy or controller server bound to one challenged guest boot."""

    def __init__(self, guest, session, trace, *, lose_cognition_reply=False):
        if guest.boot != session.context.guest_boot:
            raise ValueError("Guest boot does not match the authenticated Session")
        if type(lose_cognition_reply) is not bool or not callable(trace):
            raise ValueError("Invalid relay control")
        self.guest, self.backend, self.context = guest, session, session.context
        self.trace, self.lose_cognition_reply = trace, lose_cognition_reply
        self.count, self.closed, self.failed = 0, False, False

    def _send(self, line):
        if type(line) is not str or len(line) > 1024 or "\r" in line or "\n" in line:
            raise ValueError("Invalid bounded guest frame")
        self.guest.send(line)
        self.trace({"event": "frame", "from": "driver", "line": line})

    def _expect(self, expected):
        row = self.guest.line("G4 ", 20)
        self.trace({"event": "frame", "from": "guest", "line": row})
        if len(row) > 1024 or row != expected:
            raise ValueError("Guest RPC correlation or payload differs")

    def _payload(self, value):
        raw = canonical(json_copy(value, MAX_BYTES))
        if not 0 < len(raw) <= MAX_BYTES:
            raise ValueError("Guest RPC exceeds the bounded byte limit")
        encoded = base64.b64encode(raw).decode("ascii")
        chunks = [encoded[index:index + CHUNK] for index in range(0, len(encoded), CHUNK)]
        return raw, hashlib.sha256(raw).hexdigest(), chunks

    def _dispatch(self, request, correlation):
        method = request["method"]
        if method == "describe":
            response = self.backend.describe()
        elif method == "execute":
            response = self.backend.execute(request["capability"], request["command"])
        else:
            response = self.backend.lookup(request["reference"])
        self.trace({"event": "backend-response", "correlation_id": correlation, "response": response})
        if (self.lose_cognition_reply and method == "execute" and request["capability"] == "cognition"
                and request["command"].get("action") == "submit"
                and response.get("status") == "known" and response.get("result", {}).get("state") == "candidate"):
            self.lose_cognition_reply = False
            response = {"status": "unknown", "reason": "guest_cognition_reply_withheld",
                        "operation": response["operation"], "result": None}
            self.trace({"event": "guest-reply-withheld", "correlation_id": correlation,
                        "operation": response["operation"], "response": response})
        return response

    def _reply(self, correlation, response):
        response_raw, response_sha, response_chunks = self._payload(response)
        self._send(f"RES {correlation} {len(response_raw)} {response_sha} {len(response_chunks)}")
        for index, chunk in enumerate(response_chunks):
            self._send(f"DATA {correlation} {index} {chunk}")
        self._send("END " + correlation)
        self._expect(f"G4 RECEIVED {correlation} {len(response_raw)} {response_sha}")
        self.trace({"event": "guest-response", "correlation_id": correlation,
                    "response_sha256": response_sha, "response": response})
        return response

    def _rpc(self, request):
        if self.closed or self.failed or self.count >= 128:
            raise ValueError("Guest relay is closed, uncertain, or exhausted")
        correlation = uuid4().hex
        raw, request_sha, chunks = self._payload(request)
        self.count += 1
        try:
            header = f"RPC {correlation} {len(raw)} {request_sha} {len(chunks)}"
            self._send(header)
            self._expect("G4 " + header)
            # Exchange each chunk before sending the next, keeping pipe and
            # serial backpressure bounded even for the largest permitted frame.
            for index, chunk in enumerate(chunks):
                frame = f"DATA {correlation} {index} {chunk}"
                self._send(frame)
                self._expect("G4 " + frame)
            self._send("END " + correlation)
            self._expect("G4 END " + correlation)
            self.trace({"event": "guest-request", "guest_boot": self.context.guest_boot,
                        "correlation_id": correlation, "request_sha256": request_sha, "request": request})
            response = self._dispatch(request, correlation)
            return self._reply(correlation, response)
        except Exception:
            # A dispatch may have happened. This proxy never retries and does
            # not permit later calls on a desynchronized serial conversation.
            self.failed = True
            raise

    def describe(self):
        return self._rpc({"method": "describe"})

    def execute(self, capability, command):
        return self._rpc({"method": "execute", "capability": capability, "command": command})

    def lookup(self, operation_ref):
        return self._rpc({"method": "lookup", "reference": operation_ref})

    def run_controller(self, source_sha256):
        """Serve guest-originated requests without selecting a business call."""
        if (self.closed or self.failed or self.context.principal != "B"
                or type(source_sha256) is not str or len(source_sha256) != 64
                or any(char not in "0123456789abcdef" for char in source_sha256)):
            raise ValueError("Invalid controller binding")
        if any(char.isspace() for char in self.context.scope):
            raise ValueError("Controller scope must be one bounded token")
        self._send(f"BIND B {self.context.guest_boot} {self.context.scope} {source_sha256}")
        correlations = set()

        def unique(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("Duplicate guest request field")
                value[key] = item
            return value

        def line():
            row = self.guest.line("G4 ", 20)
            self.trace({"event": "frame", "from": "guest", "line": row})
            if len(row) > 1024:
                raise ValueError("Guest controller frame exceeds its bound")
            return row

        try:
            while self.count < 128:
                header = line()
                parts = header.split()
                if len(parts) == 6 and parts[:2] == ["G4", "DONE"]:
                    _, _, state, boot, opportunity, reason = parts
                    if (boot != self.context.guest_boot or state not in CONTROLLER_STATES
                            or (state in ("recoverable", "waiting")) != (opportunity != "-")
                            or opportunity != "-" and (len(opportunity) != 32
                            or any(char not in "0123456789abcdef" for char in opportunity))
                            or reason != "-" and (not 1 <= len(reason) <= 160
                            or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
                            for char in reason))):
                        raise ValueError("Invalid guest controller outcome")
                    self.closed = True
                    outcome = {"state": state, "next_opportunity": None if opportunity == "-" else opportunity,
                               "reason": None if reason == "-" else reason}
                    self.trace({"event": "guest-finished", "guest_boot": boot, **outcome})
                    return outcome
                if len(parts) != 6 or parts[:2] != ["G4", "REQ"]:
                    raise ValueError("Guest did not originate a bounded request or outcome")
                _, _, correlation, size, request_sha, count = parts
                size, count = int(size), int(count)
                if (len(correlation) != 32 or any(char not in "0123456789abcdef" for char in correlation)
                        or correlation in correlations or not 0 < size <= MAX_BYTES or not 0 < count <= 57):
                    raise ValueError("Invalid guest request correlation or budget")
                correlations.add(correlation)
                chunks = []
                for index in range(count):
                    row = line()
                    prefix = f"G4 DATA {correlation} {index} "
                    if not row.startswith(prefix):
                        raise ValueError("Guest request chunk order differs")
                    chunks.append(row[len(prefix):])
                if line() != "G4 END " + correlation:
                    raise ValueError("Guest request end differs")
                raw = base64.b64decode("".join(chunks), validate=True)
                if len(raw) != size or hashlib.sha256(raw).hexdigest() != request_sha:
                    raise ValueError("Guest request bytes differ")
                request = json_copy(json.loads(raw, object_pairs_hook=unique), MAX_BYTES)
                if raw != canonical(request):
                    raise ValueError("Guest request is not canonical JSON")
                method = request.get("method") if type(request) is dict else None
                if not ((method == "describe" and set(request) == {"method"})
                        or (method == "execute" and set(request) == {"method", "capability", "command"})
                        or (method == "lookup" and set(request) == {"method", "reference"})):
                    raise ValueError("Invalid guest Session request")
                self.count += 1
                self.trace({"event": "guest-request", "guest_boot": self.context.guest_boot,
                            "correlation_id": correlation, "request_sha256": request_sha, "request": request})
                response = self._dispatch(request, correlation)
                self._reply(correlation, response)
            raise ValueError("Guest controller request budget exhausted")
        except Exception:
            self.failed = True
            raise

    def finish(self, outcome):
        state = outcome.get("state") if type(outcome) is dict else outcome
        if self.closed or self.failed or state not in STATES:
            raise ValueError("Invalid or uncertain guest completion")
        self._send("FINISH " + state)
        self._expect(f"G4 DONE {state} {self.context.guest_boot}")
        self.closed = True
        self.trace({"event": "guest-finished", "guest_boot": self.context.guest_boot, "state": state})
        # The existing Habitat.release owns CLOSE, observed poweroff, process
        # exit, and scoped cleanup. A relay completion is not a release receipt.
