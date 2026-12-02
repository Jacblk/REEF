"""Bounded stdio transport and operator login for Codex app-server.

Codex owns its OAuth credentials in the explicitly selected private home. This
client never reads token files, copies tokens, or inherits provider credentials.
The transport is not a per-member OS sandbox.
"""

import json
import math
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from urllib.parse import urlsplit

from reef._foundation import safe_directory


_FRAME_BYTES = 1048576
_PROCESS_ENV = frozenset({"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "LANG", "LC_ALL", "LC_CTYPE"})


class AppServerUnavailable(Exception):
    def __init__(self):
        super().__init__("codex_app_server_unavailable")


class AppServerError(Exception):
    def __init__(self, code):
        self.code = code if type(code) is int else None
        super().__init__("codex_app_server_rejected")


class CodexAppServer:
    """One explicitly started process; no retry, restart, or implicit login."""

    def __init__(self, command, cwd, codex_home, timeout_seconds=30):
        if (type(command) is not list or not 1 <= len(command) <= 128
                or any(type(part) is not str or not part or len(part) > 4096 or "\0" in part for part in command)
                or not Path(command[0]).is_absolute() or not Path(command[0]).is_file()):
            raise ValueError("An explicit executable is required")
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .1 <= timeout_seconds <= 300):
            raise ValueError("Invalid app-server timeout")
        self.command = list(command)
        self.cwd = str(safe_directory(cwd))
        self.codex_home = str(safe_directory(codex_home))
        self.timeout = timeout_seconds
        self.failed = False
        self.process = None
        self._lock = threading.RLock()
        self._pending = {}
        self._callbacks = []
        self._outgoing = queue.Queue(maxsize=32)
        self._sequence = 0
        self._reader = self._writer = None
        self._login_condition = threading.Condition(self._lock)
        self._logins = {}
        self._login_requested = False

    def subscribe(self, callback):
        if not callable(callback):
            raise ValueError("A notification callback is required")
        with self._lock:
            if callback not in self._callbacks:
                if len(self._callbacks) >= 32:
                    raise ValueError("Too many notification subscribers")
                self._callbacks.append(callback)

    def unsubscribe(self, callback):
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def start(self):
        with self._lock:
            if self.failed:
                raise AppServerUnavailable()
            if self.process is not None:
                raise ValueError("App-server was already started")
            environment = {key: value for key, value in os.environ.items() if key.upper() in _PROCESS_ENV}
            environment["CODEX_HOME"] = self.codex_home
            try:
                self.process = subprocess.Popen(self.command, cwd=self.cwd, env=environment,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    shell=False, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except OSError:
                self.failed = True
                raise AppServerUnavailable() from None
            self._writer = threading.Thread(target=self._write_loop, daemon=True, name="reef-codex-write")
            self._reader = threading.Thread(target=self._read_loop, daemon=True, name="reef-codex-read")
            self._writer.start()
            self._reader.start()
        try:
            result = self.request("initialize", {"clientInfo": {
                "name": "reef", "title": "REEF", "version": "1.0.0"}})
            self.notify("initialized", {})
            return result
        except Exception:
            self.close()
            raise

    def _fail(self):
        with self._lock:
            self.failed = True
            for waiting in self._pending.values():
                waiting[0].set()
            self._login_condition.notify_all()
        if self.process is not None and self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass
        try:
            self._outgoing.put_nowait(None)
        except queue.Full:
            pass

    def close(self):
        self._fail()
        if self.process is None:
            return
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        for thread in (self._reader, self._writer):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1)
        for stream, thread in ((self.process.stdin, self._writer), (self.process.stdout, self._reader)):
            if thread is None or not thread.is_alive():
                stream.close()

    def _write_loop(self):
        while True:
            item = self._outgoing.get()
            if item is None:
                return
            payload, guard, done, errors = item
            try:
                if self.failed:
                    raise AppServerUnavailable()
                if guard is not None and not guard():
                    raise PermissionError("not_authorized")
                self.process.stdin.write(payload)
                self.process.stdin.flush()
            except PermissionError as error:
                errors.append(error)
            except Exception:
                errors.append(AppServerUnavailable())
                self._fail()
            finally:
                done.set()

    def _send(self, message, guard=None):
        # Codex's JSON-RPC-style stdio protocol omits the jsonrpc field.
        payload = (json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n").encode()
        if len(payload) > _FRAME_BYTES:
            raise ValueError("App-server message exceeds boundary")
        if self.failed or self.process is None:
            raise AppServerUnavailable()
        done, errors = threading.Event(), []
        try:
            self._outgoing.put((payload, guard, done, errors), timeout=self.timeout)
        except queue.Full:
            self._fail()
            raise AppServerUnavailable() from None
        if not done.wait(self.timeout):
            self._fail()
            raise AppServerUnavailable()
        if errors:
            raise errors[0]

    def notify(self, method, params):
        self._send({"method": method, "params": params})

    def request(self, method, params, guard=None):
        with self._lock:
            if self.failed or len(self._pending) >= 32:
                raise AppServerUnavailable()
            self._sequence += 1
            identifier = "reef-" + str(self._sequence)
            waiting = [threading.Event(), None]
            self._pending[identifier] = waiting
        try:
            self._send({"id": identifier, "method": method, "params": params}, guard)
            if not waiting[0].wait(self.timeout):
                self._fail()
                raise AppServerUnavailable()
            message = waiting[1]
            if message is None:
                raise AppServerUnavailable()
            if "error" in message:
                error = message["error"]
                raise AppServerError(error.get("code") if type(error) is dict else None)
            if type(message.get("result")) is not dict:
                self._fail()
                raise AppServerUnavailable()
            return message["result"]
        finally:
            with self._lock:
                self._pending.pop(identifier, None)

    def _read_loop(self):
        try:
            while True:
                line = self.process.stdout.readline(_FRAME_BYTES + 1)
                if not line or len(line) > _FRAME_BYTES or not line.endswith(b"\n"):
                    raise AppServerUnavailable()
                message = json.loads(line.decode("utf-8"))
                if type(message) is not dict:
                    raise AppServerUnavailable()
                identifier = message.get("id")
                if "id" in message and type(identifier) not in (int, str):
                    raise AppServerUnavailable()
                if "method" in message:
                    method, params = message["method"], message.get("params", {})
                    if type(method) is not str or type(params) is not dict:
                        raise AppServerUnavailable()
                    if "id" in message:
                        self._reject_request(identifier, method)
                    else:
                        self._notification(method, params)
                else:
                    if ("result" in message) == ("error" in message):
                        raise AppServerUnavailable()
                    with self._lock:
                        waiting = self._pending.get(identifier)
                        if waiting is not None:
                            waiting[1] = message
                            waiting[0].set()
        except Exception:
            self._fail()

    def _reject_request(self, identifier, method):
        if method in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}:
            reply = {"result": {"decision": "decline"}}
        elif method == "item/permissions/requestApproval":
            reply = {"result": {"permissions": {}, "scope": "turn"}}
        else:
            reply = {"error": {"code": -32601, "message": "Client method unavailable"}}
        self._send({"id": identifier, **reply})

    def _notification(self, method, params):
        with self._lock:
            if method == "account/login/completed" and self._login_requested:
                identifier = params.get("loginId")
                if type(identifier) is str and 0 < len(identifier) <= 200:
                    if len(self._logins) >= 8 and identifier not in self._logins:
                        raise AppServerUnavailable()
                    self._logins[identifier] = params.get("success") is True
                    self._login_condition.notify_all()
            callbacks = tuple(self._callbacks)
        for callback in callbacks:
            callback(method, params)

    def account(self):
        response = self.request("account/read", {"refreshToken": False})
        account = response.get("account")
        kind = account.get("type") if type(account) is dict else None
        # Do not return account identifiers, email, plan details, or diagnostics.
        return {"authenticated": kind == "chatgpt", "auth_type": "chatgpt" if kind == "chatgpt" else None}

    def login_start(self):
        with self._lock:
            if self._login_requested:
                raise ValueError("A login was already requested")
            self._login_requested = True
        response = self.request("account/login/start", {"type": "chatgpt"})
        identifier, url = response.get("loginId"), response.get("authUrl")
        if type(identifier) is not str or not 0 < len(identifier) <= 200 or type(url) is not str:
            self.close()
            raise AppServerUnavailable()
        try:
            parsed = urlsplit(url)
            valid_url = (response.get("type") == "chatgpt" and len(url) <= 16384
                and parsed.scheme == "https" and parsed.hostname == "auth.openai.com"
                and not parsed.username and not parsed.password and parsed.port in (None, 443))
        except ValueError:
            valid_url = False
        if not valid_url:
            self.close()
            raise AppServerUnavailable()
        return {"login_id": identifier, "auth_url": url}

    def wait_login(self, login_id, timeout_seconds=300):
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .1 <= timeout_seconds <= 900):
            raise ValueError("Invalid login timeout")
        deadline = time.monotonic() + timeout_seconds
        with self._login_condition:
            while login_id not in self._logins:
                if self.failed:
                    raise AppServerUnavailable()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._login_condition.wait(min(remaining, 1))
            success = self._logins.pop(login_id)
        return success and self.account()["authenticated"]

    def login_cancel(self, login_id):
        return self.request("account/login/cancel", {"loginId": login_id})
