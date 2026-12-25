"""One short-lived official Codex process for each account home.

Each registration keeps its own ``CODEX_HOME``. ``codex exec`` forwards one
member step as the official client. A local tool or a second model turn stops
that process. REEF reads only the ChatGPT identity claims the CLI stored; it
does not use access or refresh tokens and does not start ``app-server``.
"""

from base64 import urlsafe_b64decode
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shutil
import stat
import sys
import tempfile
import time

from reef._client_process import ClientLineTooLarge, ClientProcess, trusted_client
from reef._foundation import digest, safe_directory, trusted_ancestors
from reef.brains.contracts import ClientPreflightInterrupted, ModelRequestBlocked, ModelStepError, valid_model_name
from .auth import AuthRequired
from .client_model import CodingCliModel
from .model import _invalid_number, _json_object


_PLANS = {"free", "go", "plus", "pro", "prolite", "promax", "team", "business", "enterprise", "edu"}
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_OPTIONS = (
    'model_provider="openai"', 'chatgpt_base_url="https://chatgpt.com/backend-api"',
    'web_search="disabled"', 'analytics.enabled=false', 'history.persistence="none"',
    'check_for_update_on_startup=false', 'notify=[]', 'features.memories=false',
    'features.apps=false', 'features.plugins=false', 'features.multi_agent=false',
    'features.shell_tool=false', 'features.hooks=false', 'features.unified_exec=false',
)
_LOCAL = {"command_execution", "file_change", "mcp_tool_call", "web_search"}
_FAILURES = (
    ("usage limit", "model_quota_exhausted"),
    ("rate limit", "model_rate_limited"),
    ("refresh token", "model_credential_rejected"),
    ("unauthorized", "model_credential_rejected"),
    ("not found", "model_not_found"),
    ("not supported", "model_not_found"),
    ("context window", "context_budget_exceeded"),
)
_UNAVAILABLE = "codex_cli_check_failed"
_CLAIM = "https://api.openai.com/auth"


def _serialize(data):
    text = data.decode("utf8")
    return text, len(text.encode("utf8"))


def _failed_message(error):
    message = error.get("message") if type(error) is dict else error
    if type(message) is not str or not message or len(message) > 400:
        raise ValueError("Unconfirmed model response")
    lowered = message.casefold()
    reason = next((code for needle, code in _FAILURES if needle in lowered), None)
    if reason is None:
        raise ValueError("Unconfirmed model response")
    failure = AuthRequired(reason) if reason == "model_credential_rejected" else ModelStepError(reason)
    failure.provider_observation = {"code": reason, "phase": "response"}
    raise failure


def _claims(home):
    """Read the CLI's stored ChatGPT identity. Leave both tokens on disk."""
    path = home / "auth.json"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise ModelRequestBlocked("codex_cli_login_required") from None
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 65536):
            raise ModelRequestBlocked("codex_home_untrusted")
        raw = os.read(descriptor, 65537)
    finally:
        os.close(descriptor)
    try:
        document = json.loads(raw.decode("utf8"), object_pairs_hook=_json_object, parse_constant=_invalid_number)
        token = document["tokens"]["id_token"]
        payload = token.split(".")[1]
        padded = payload + "=" * ((4 - len(payload) % 4) % 4)
        claims = json.loads(urlsafe_b64decode(padded), object_pairs_hook=_json_object, parse_constant=_invalid_number)
        auth = claims[_CLAIM]
        user, workspace = auth["chatgpt_user_id"], auth["chatgpt_account_id"]
        plan = auth.get("chatgpt_plan_type")
    except (KeyError, ValueError, TypeError, IndexError, UnicodeError):
        raise ModelRequestBlocked("codex_identity_unavailable") from None
    if not all(type(item) is str and 0 < len(item) <= 256 for item in (user, workspace)):
        raise ModelRequestBlocked("codex_identity_unavailable")
    if type(plan) is not str or plan not in _PLANS:
        plan = None
    return user, workspace, plan


def _models(payload):
    if type(payload) is not dict or payload.get("base_url") not in (None,):
        raise ModelRequestBlocked("codex_provider_unsupported")
    rows = payload.get("models")
    if type(rows) is not list:
        raise ModelRequestBlocked("codex_cli_update_required")
    models, default = {}, None
    for item in rows:
        if type(item) is not dict or item.get("visibility") not in (None, "list"):
            continue
        slug = item.get("slug")
        levels = item.get("supported_reasoning_levels")
        if not valid_model_name(slug) or type(levels) is not list:
            raise ModelRequestBlocked("codex_cli_update_required")
        efforts = []
        for level in levels:
            effort = level.get("effort") if type(level) is dict else None
            if effort not in _EFFORTS or effort in efforts:
                raise ModelRequestBlocked("codex_cli_update_required")
            efforts.append(effort)
        if slug in models:
            raise ModelRequestBlocked("codex_cli_update_required")
        models[slug] = [effort for effort in _EFFORTS if effort in efforts]
        if item.get("is_default") is True:
            if default is not None:
                raise ModelRequestBlocked("codex_cli_update_required")
            default = slug
    chosen = payload.get("default_model", default)
    if not models or len(models) > 128 or chosen not in models:
        raise ModelRequestBlocked("codex_model_unavailable")
    return models, chosen


class _Client(ClientProcess):
    """Run one official CLI command against one account home."""

    folder = "scratch"

    def environment(self):
        return {"CODEX_HOME": str(self.login_home)}

    def start(self, login_home):
        self.login_home = login_home

    def status(self):
        self.launch("login", "status")
        try:
            text = self.complete(4096).decode("utf8").strip()
        finally:
            self.close()
        if text == "Logged in using ChatGPT":
            return
        if text in {"Logged in using an API key", "Logged in using Agent Identity"}:
            raise ModelRequestBlocked("codex_chatgpt_required")
        if text == "Not logged in":
            raise ModelRequestBlocked("codex_cli_login_required")
        raise ModelRequestBlocked(_UNAVAILABLE)

    def identify(self, expected):
        self.status()
        user, workspace, plan = _claims(self.login_home)
        reference = "codex:" + digest(["codex", user, workspace])
        if expected is not None and expected != reference:
            raise ModelRequestBlocked("codex_account_mismatch")
        return reference, plan

    def catalog(self):
        self.launch("debug", "models")
        try:
            payload = json.loads(self.complete(1048576), object_pairs_hook=_json_object,
                                 parse_constant=_invalid_number)
        finally:
            self.close()
        return _models(payload)

    def _write(self, prompt):
        data = memoryview(prompt.encode("utf8"))
        os.set_blocking(self.process.stdin.fileno(), False)
        with selectors.DefaultSelector() as events:
            events.register(self.process.stdin, selectors.EVENT_WRITE)
            while data:
                if events.select(min(.1, self.remaining())):
                    data = data[self.process.stdin.write(data) or 0:]
        self.process.stdin.close()

    def execute(self, model, effort, prompt, limit, event_limit):
        remaining = limit
        args = ["exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                "--ignore-rules", "--sandbox", "read-only", "--color", "never", "-m", model]
        if effort is not None:
            args.extend(("-c", 'model_reasoning_effort="' + effort + '"'))
        args.extend(arg for option in _OPTIONS for arg in ("-c", option))
        self.launch(*args, "-", duplex=True)
        self._write(prompt)
        text = usage = None
        turns = 0
        try:
            while True:
                try:
                    # An exact-size final record still needs an EOF check.
                    raw = self.line(max(1, min(remaining, event_limit)))
                except ClientLineTooLarge:
                    reason = "model_event_too_large" if event_limit < remaining else "model_response_too_large"
                    raise ModelStepError(reason, uncertain=True, delivery="response_received") from None
                except ConnectionError:
                    break
                if len(raw) > remaining:
                    raise ModelStepError("model_response_too_large", uncertain=True, delivery="response_received")
                remaining -= len(raw)
                if not raw.strip():
                    continue
                event = json.loads(raw, object_pairs_hook=_json_object, parse_constant=_invalid_number)
                kind = event.get("type")
                if kind == "turn.started":
                    turns += 1
                    if turns > 1:
                        raise ModelStepError("model_stream_unconfirmed", uncertain=True)
                elif kind == "item.completed":
                    item = event.get("item")
                    if type(item) is not dict:
                        raise ValueError("Unconfirmed model response")
                    if item.get("type") in _LOCAL:
                        raise ModelStepError("model_stream_unconfirmed", uncertain=True)
                    if item.get("type") == "agent_message" and type(item.get("text")) is str:
                        text = item["text"]
                        if text:
                            self.progress()
                elif kind == "turn.failed":
                    _failed_message(event.get("error") or {})
                elif kind == "turn.completed":
                    usage = event.get("usage")
                elif kind not in {"thread.started", "item.started", "item.updated", "error"}:
                    continue
        finally:
            self.close()
        counts = None if type(usage) is not dict else (usage.get("input_tokens"), usage.get("output_tokens"))
        if text is None or counts is None or any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("Missing final message or usage")
        return text, {"input_tokens": counts[0], "output_tokens": counts[1]}


class CodexCLI:
    """Trust only the operator-selected client and its first-party ChatGPT login."""

    def __init__(self, root, *, home=None):
        override = os.environ.get("REEF_CODEX_CLI")
        local = Path(root) / "adapters" / "codex" / "bin" / "codex"
        candidate = Path(override or (local if local.exists() else shutil.which("codex") or local))
        self._root = root
        self.executable = candidate if sys.platform == "linux" and trusted_client(candidate) else None
        self.login_home = Path(home) if home is not None else Path(
            os.environ.get("CODEX_HOME") or Path.home() / ".codex")

    def bound(self, home):
        """Another account uses the same binary and its own Codex home."""
        return CodexCLI(self._root, home=home)

    @property
    def available(self):
        return self.executable is not None

    def _trusted(self):
        if not self.available:
            raise ModelRequestBlocked("codex_cli_unavailable")
        if not self.login_home.is_absolute() or not self.login_home.is_dir():
            raise ModelRequestBlocked("codex_cli_login_required")
        try:
            trusted_ancestors(safe_directory(self.login_home))
            if self.login_home.stat().st_uid != os.geteuid() or self.login_home.stat().st_mode & 0o077:
                raise PermissionError()
        except (OSError, RuntimeError, ValueError):
            raise ModelRequestBlocked("codex_home_untrusted") from None

    @contextmanager
    def _session(self, deadline, interrupted):
        self._trusted()
        with tempfile.TemporaryDirectory(prefix="reef-codex-") as directory:
            scratch = Path(directory)
            (scratch / "scratch").mkdir(mode=0o700)
            client = _Client(self.executable, scratch, deadline, interrupted)
            client.start(self.login_home)
            try:
                yield client
            finally:
                client.close()

    def inspect(self, expected=None, *, interrupted=lambda: False):
        report = {"models": {}, "plan": None, "reason": None}
        try:
            with self._session(time.monotonic() + 24, interrupted) as client:
                reference, plan = client.identify(expected)
                models, _ = client.catalog()
                reference, plan = client.identify(reference)
                report.update(account_ref=reference, plan=plan, models=models)
        except ModelRequestBlocked as error:
            report["reason"] = str(error)
        except ModelStepError:
            report["reason"] = _UNAVAILABLE
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            report["reason"] = _UNAVAILABLE
        return report

    def model(self, expected, effort, *, linked=lambda: True):
        """Bind the opaque identity before any member can submit input."""
        def exchange(model, data, deadline, limit, interrupted, check):
            sent = False
            try:
                if not expected or not linked():
                    raise ModelRequestBlocked("codex_cli_login_required")
                with self._session(deadline, interrupted) as client:
                    reference, _ = client.identify(expected)
                    models, _ = client.catalog()
                    if model not in models or effort is not None and effort not in models[model]:
                        raise ModelRequestBlocked("codex_model_unavailable")
                    client.identify(reference)
                    if not linked():
                        raise ModelRequestBlocked("codex_cli_login_required")
                    client.remaining()
                    check()
                    client.response_clock = getattr(check, "response_clock", None)
                    client.remaining()
                    sent = True
                    # Older turn snapshots used the original 1 MiB line budget.
                    return client.execute(model, effort, data, limit, check.max_event_bytes or 1048576)
            except ModelRequestBlocked as error:
                code = {"codex_account_mismatch": "unauthorized", "codex_chatgpt_required": "unauthorized",
                        "codex_cli_login_required": "unauthorized"}.get(error.reason)
                error.provider_observation = {"code": code or error.reason, "phase": "preflight"}
                raise
            except (AuthRequired, ModelStepError):
                raise
            except Exception as error:
                if not sent and isinstance(error, OSError) and not interrupted():
                    error = ConnectionError("Codex client exited")
                ClientPreflightInterrupted.check(error, _UNAVAILABLE, sent=sent, interrupted=interrupted)
                if sent:
                    raise ModelStepError("model_stream_unconfirmed", uncertain=True) from None
                if interrupted():
                    raise ModelRequestBlocked("model_interrupted") from None
                raise ModelRequestBlocked(_UNAVAILABLE) from None

        return CodingCliModel(exchange, endpoint="codex-cli", serialize=_serialize)
