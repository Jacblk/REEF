"""Optional Core-host integration with FreeHand's isolated official Copilot SDK adapter.

Only the host operator selects an interpreter. REEF never opens SDK credential
files, and neither the process environment nor the adapter accepts member tools.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import threading
import time

from reef._client_process import start_client
from reef._foundation import canonical, digest, safe_directory, trusted_ancestors
from reef.brains import AuthRequired, CopilotModel, ModelStepError, RefreshUnknown
from reef.brains.contracts import ClientPreflightInterrupted

from .client_profiles import ClientProfile
from .model_access import _MemberModelPolicy


# FreeHand a5e3ebefb17393649549ff855551e4fd74bccadc. This code runs in the
# optional host interpreter, never in Core. Pin the tool-free bridge contract.
_RUN_BRIDGE = """
import hashlib, importlib.metadata, importlib.util, pathlib, runpy
if importlib.metadata.version("microsoft-copilot-sdk") != "2.0.6":
    raise SystemExit(1)
spec = importlib.util.find_spec("freehand.copilot_bridge")
source = pathlib.Path(spec.origin).read_bytes()
if hashlib.sha256(source).hexdigest() != "9d3e2b8d6ee4116c3d8601496e6e428fa93e4d02bfaf59ea246f6ae068ad8540":
    raise SystemExit(1)
runpy.run_module("freehand.copilot_bridge", run_name="__main__")
"""
_DEVICE = "https://github.com/login/device"
_CODE = re.compile(r"[A-Z0-9]{4}-[A-Z0-9]{4}\Z")
_UNAVAILABLE = "copilot_adapter_unavailable"


def configured_python(root):
    """Only the Core operator can enable the adapter. Never probe it from a snapshot."""
    path = Path(os.environ.get("REEF_COPILOT_PYTHON") or root / "adapters" / "copilot" / "bin" / "python")
    if sys.platform != "linux" or not path.is_absolute():
        return None
    try:
        if not path.is_file():
            return None
        trusted_ancestors(safe_directory(path.parent))
        trusted_ancestors(path.resolve(strict=True).parent)
        if (not os.access(path, os.X_OK)
                or path.stat().st_uid not in {0, os.geteuid()} or path.stat().st_mode & 0o022):
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return str(path)


def _identity(status):
    login = status.get("login")
    if (status.get("authenticated") is not True or type(login) is not str
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", login)):
        raise AuthRequired("copilot_login_required")
    return {"provider": "github-copilot", "account_identity": digest(["github-copilot", login.lower()])}


class _Bridge:
    """One bounded owner action or inference. Deny overlapping access to the same account."""

    def __init__(self, python, folder, *, login=False):
        if not python or not folder:
            raise AuthRequired(_UNAVAILABLE)
        self.profile = ClientProfile(folder, login=login, storage="copilot-sdk")
        folder = self.profile.home
        self.buffer = bytearray()
        self.response_clock = None
        self.process = None
        self.cancelled = threading.Event()
        try:
            self.process = start_client(
                [python, "-I", "-B", "-c", _RUN_BRIDGE], cwd=folder,
                env={"HOME": str(folder), "FREEHAND_HOME": str(folder), "PATH": os.defpath, "LANG": "C.UTF-8"},
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=0, close_fds=True, umask=0o077)
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            self.stop()
        finally:
            self.profile.close()

    def stop(self):
        if self.process is not None:
            process, self.process = self.process, None
            process.stdin.close()
            try:
                process.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()

    def _wait(self, stream, mode, deadline, interrupted):
        with selectors.DefaultSelector() as selector:
            selector.register(stream, mode)
            while True:
                if self.cancelled.is_set():
                    raise AuthRequired("login_cancelled")
                if interrupted():
                    raise InterruptedError()
                remaining = (self.response_clock.remaining() if self.response_clock is not None
                             else deadline - time.monotonic())
                if remaining <= 0:
                    raise TimeoutError()
                if selector.select(min(.1, remaining)):
                    return

    def send(self, data, deadline, interrupted=lambda: False):
        stream = self.process.stdin
        pending = memoryview(data + b"\n")
        while pending:
            self._wait(stream, selectors.EVENT_WRITE, deadline, interrupted)
            written = stream.write(pending[:65536])
            if written:
                pending = pending[written:]

    def receive(self, deadline, *, limit=16384, interrupted=lambda: False, login=False):
        stream = self.process.stdout
        while limit > 0:
            while b"\n" not in self.buffer:
                if len(self.buffer) >= limit:
                    raise ValueError("Copilot reply too large")
                self._wait(stream, selectors.EVENT_READ, deadline, interrupted)
                chunk = stream.read(min(65536, limit - len(self.buffer)))
                if not chunk:
                    raise ConnectionError("Copilot process closed")
                self.buffer.extend(chunk)
            end = self.buffer.index(b"\n") + 1
            if end > limit:
                break
            limit -= end
            if self.response_clock is not None:
                self.response_clock.remaining()
                if interrupted():
                    raise InterruptedError()
            frame = json.loads(self.buffer[:end])
            del self.buffer[:end]
            if type(frame) is not dict or "error" in frame:
                raise ValueError("Copilot operation unavailable")
            if login and type(frame.get("login")) is dict:
                return frame["login"]
            if not login and type(frame.get("result")) is dict:
                return frame["result"]
            if "event" not in frame:
                raise ValueError("Invalid Copilot response")
            if (self.response_clock is not None and frame["event"] in
                    ("response.output_text.delta", "response.reasoning_summary_text.delta")):
                data = frame.get("data")
                if type(data) is dict and type(data.get("delta")) is str and data["delta"]:
                    self.response_clock.progress()
        raise ValueError("Copilot reply too large")

    def action(self, operation, deadline, interrupted=lambda: False):
        self.send(canonical({"operation": operation}).encode("ascii"), deadline, interrupted)
        return self.receive(deadline, interrupted=interrupted)


class _DeviceAttempt:
    verification_uri = _DEVICE

    def __init__(self, bridge, verify):
        self.bridge = bridge
        self.verify = verify
        self.lock = threading.Lock()
        self.committing = False
        deadline = time.monotonic() + 30
        bridge.send(b'{"operation":"login","allow_plaintext":true}', deadline)
        data = bridge.receive(deadline, login=True)
        code = data.get("code")
        if (data.get("url") not in (_DEVICE, _DEVICE + "/")
                or type(code) is not str or not _CODE.fullmatch(code)):
            raise ValueError("Invalid verification challenge")
        self.device_code = code

    def finish(self, *, timeout_seconds):
        try:
            deadline = time.monotonic() + timeout_seconds
            self.verify(self.bridge.receive(deadline))
            self.bridge.stop()
            with self.lock:
                if self.bridge.cancelled.is_set():
                    raise AuthRequired("login_cancelled")
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                self.committing = True
            self.bridge.profile.publish()
            return {"state": "ready"}
        except TimeoutError:
            raise AuthRequired("login_callback_timeout") from None
        except (OSError, ValueError, RecursionError):
            raise RefreshUnknown("login_unconfirmed") from None
        finally:
            self.close()

    def cancel(self):
        with self.lock:
            if self.committing:
                return False
            self.bridge.cancelled.set()
            return True

    def close(self):
        self.bridge.close()


class CopilotAccess(_MemberModelPolicy):
    """Identity-pinned official SDK profile. No fall back to a host-wide credential."""

    _credential_ref = "reef-copilot-sdk"
    endpoint = "copilot-sdk"

    def __init__(self, root, *, python, expected_ref, **options):
        super().__init__(model_factory=self._model, **options)
        self._python = python
        self._folder = root / "copilot" if root is not None else None
        self._expected_ref = expected_ref

    def _bridge(self):
        return _Bridge(self._python, self._folder)

    def begin_login(self, *, allow_plaintext=False):
        if allow_plaintext is not True:
            raise AuthRequired("copilot_storage_consent_required")
        try:
            bridge = _Bridge(self._python, self._folder, login=True)
            try:
                return _DeviceAttempt(bridge, self._verify)
            except BaseException:
                bridge.close()
                raise
        except (OSError, ValueError, RecursionError):
            raise AuthRequired(_UNAVAILABLE) from None

    def _observe(self, operation):
        try:
            with closing(self._bridge()) as bridge:
                return bridge.action(operation, time.monotonic() + 15)
        except (OSError, ValueError, RecursionError):
            raise RefreshUnknown("copilot_status_unconfirmed") from None

    def _verify(self, result):
        identity = _identity(result)
        if self._expected_ref not in (None, "github-copilot:" + identity["account_identity"]):
            raise AuthRequired("credential_subject_mismatch")
        return identity

    def identity(self):
        return self._verify(self._observe("status"))

    def status(self):
        try:
            self.identity()
        except AuthRequired:
            return {"state": "auth_required"}
        return {"state": "ready"}

    def refresh(self):
        # The SDK alone owns its refresh policy.
        return self.status()

    def logout(self):
        result = self._observe("logout")
        if result.get("authenticated") is not False:
            raise RefreshUnknown("copilot_logout_unconfirmed")
        return {"state": "auth_required", "revoked": False}

    def _model(self):
        if not self._expected_ref:
            raise AuthRequired("copilot_login_required")
        return CopilotModel(self._exchange)

    def _exchange(self, data, deadline, limit, interrupted, check):
        sent = False
        try:
            with closing(self._bridge()) as bridge:
                # Check the account immediately before dispatch in the very
                # same isolated SDK process, with the per-account lock held.
                self._verify(bridge.action("status", deadline, interrupted))
                check()
                sent = True
                bridge.send(data, deadline, interrupted)
                bridge.response_clock = getattr(check, "response_clock", None)
                return bridge.receive(deadline, limit=limit, interrupted=interrupted)
        except (AuthRequired, ModelStepError):
            raise
        except (ValueError, OSError, RecursionError) as error:
            ClientPreflightInterrupted.check(error, "copilot_adapter_unavailable", sent=sent, interrupted=interrupted)
            reason = ("model_interrupted" if interrupted() else
                      "model_stream_unconfirmed" if sent else "copilot_adapter_unavailable")
            raise ModelStepError(reason, uncertain=sent) from None
