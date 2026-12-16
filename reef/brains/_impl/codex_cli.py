"""One short-lived, tool-isolated app-server for each Codex check or step.

The CLI alone owns its usual CODEX_HOME, including any sign-in renewal. Work,
logs and stdio belong to one disposable action. No auth files are read by REEF.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shutil
import sys
import tempfile
import time

from reef._client_process import ClientProcess, trusted_client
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
    'features.shell_tool=false', 'features.hooks=false',
)
_UNAVAILABLE = "codex_cli_check_failed"


def _wire(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf8")


def _window(value):
    if type(value) is not dict or type(value.get("usedPercent")) is not int or not 0 <= value["usedPercent"] <= 100:
        return None
    result = {"used_percent": value["usedPercent"]}
    for field, key in (("windowDurationMins", "minutes"), ("resetsAt", "resets_at")):
        if type(value.get(field)) is int and 0 < value[field] < 2**53:
            result[key] = value[field]
    return result


def _allowance(snapshot, workspace, report):
    if snapshot.get("accountId") != workspace:
        return "codex_account_mismatch"
    buckets = snapshot.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if buckets else snapshot.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") != "codex":
        return "provider_availability_unknown"
    for name in ("primary", "secondary"):
        report[name] = _window(bucket.get(name))
    if (snapshot.get("ordinaryUsageAllowed") is False or bucket.get("spendControlReached") is True
            or bucket.get("rateLimitReachedType") is not None):
        return "no_allowance"
    if snapshot.get("ordinaryUsageAllowed") is not True or bucket.get("spendControlReached") is not False:
        return "provider_availability_unknown"
    credits = bucket.get("credits")
    if (not isinstance(credits, dict) or credits.get("hasCredits") is not False
            or credits.get("unlimited") is not False):
        return "included_only_unverified"
    return None


class _Server(ClientProcess):
    folder = "scratch"

    def environment(self):
        return {"CODEX_HOME": str(self.login_home)}

    def start(self, login_home):
        self.login_home = login_home
        self.serial = 0
        self.remaining_bytes = 8 * 1024 * 1024
        self.launch("app-server", "--listen", "stdio://", "--log-dir", str(self.home / "logs"),
                    *(arg for option in _OPTIONS for arg in ("-c", option)), duplex=True)
        os.set_blocking(self.process.stdin.fileno(), False)
        self.request("initialize", {"clientInfo": {"name": "reef", "title": "Reef", "version": "0.2.2"},
                                    "capabilities": {"experimentalApi": True}})
        self.send({"method": "initialized", "params": {}})
        providers = self.request("modelProvider/list", {}, "codex_cli_update_required")
        official = [item for item in providers["data"] if item.get("id") == "openai"]
        if (providers.get("defaultProviderId") != "openai" or len(official) != 1
                or official[0].get("canEdit") is not False or official[0].get("baseUrl") is not None
                or official[0].get("settings") != {"type": "openai"}):
            raise ModelRequestBlocked("codex_provider_unsupported")

    def send(self, message):
        data = memoryview(_wire(message))
        with selectors.DefaultSelector() as events:
            stream = self.process.stdin
            events.register(stream, selectors.EVENT_WRITE)
            while data:
                if events.select(min(.1, self.remaining())):
                    data = data[stream.write(data) or 0:]

    def receive(self):
        line = self.line(min(self.remaining_bytes, 4 * 1024 * 1024))
        self.remaining_bytes -= len(line)
        item = json.loads(line.decode("utf8"), object_pairs_hook=_json_object, parse_constant=_invalid_number)
        method = item.get("method")
        # No app-server requests are accepted, even during account discovery.
        if method and ("id" in item or method in {"model/rerouted", "hook/started"}
                or method == "account/updated" and item["params"].get("reason") != "workspaceRoutingReady"):
            raise ValueError("Unexpected server request or route change")
        return item

    def request(self, method, params, refusal=_UNAVAILABLE):
        self.serial += 1
        self.send({"id": self.serial, "method": method, "params": params})
        while True:
            item = self.receive()
            if item.get("method"):
                continue
            if type(item.get("id")) is not int or item["id"] != self.serial:
                raise ValueError("Unmatched app-server response")
            if "error" in item or type(item.get("result")) is not dict:
                raise ModelRequestBlocked(refusal)
            return item["result"]

    def identity(self, expected):
        response = self.request("account/read", {"refreshToken": False})
        account = response.get("account")
        if not account:
            raise ModelRequestBlocked("codex_cli_login_required")
        if account.get("type") != "chatgpt":
            raise ModelRequestBlocked("codex_chatgpt_required")
        user = response.get("userId")
        route = response.get("workspaceRouting") or {}
        workspace = route.get("chatgptAccountId")
        if not all(type(item) is str and 0 < len(item) <= 256 for item in (user, workspace)):
            raise ModelRequestBlocked("codex_identity_unavailable")
        if route.get("backendOrigin") != "https://chatgpt.com":
            raise ModelRequestBlocked("codex_provider_unsupported")
        reference = "codex:" + digest(["codex", user, workspace])
        if expected is not None and expected != reference:
            raise ModelRequestBlocked("codex_account_mismatch")
        plan = account.get("planType")
        return reference, workspace, plan if plan in _PLANS else None

    def catalog(self):
        models, default = {}, None
        params = {"modelProvider": "openai", "limit": 100}
        for _ in range(4):
            page = self.request("model/list", params)
            for item in page["data"]:
                slug = item.get("model")
                if (not valid_model_name(slug) or item.get("hidden") is not False
                        or item.get("id") != slug or slug in models):
                    continue
                efforts = {row["reasoningEffort"] for row in item["supportedReasoningEfforts"]}
                models[slug] = [effort for effort in _EFFORTS if effort in efforts]
                if item.get("isDefault") is True:
                    default = slug
            if not page.get("nextCursor"):
                break
            params["cursor"] = page["nextCursor"]
        if not models or len(models) > 128:
            raise ModelRequestBlocked("codex_model_unavailable")
        return models, default or next(iter(models))

    def thread(self, model):
        result = self.request("thread/start", {
            "model": model, "modelProvider": "openai", "allowProviderModelFallback": False, "serviceTier": None,
            "cwd": str(self.work), "ephemeral": True, "environments": [], "approvalPolicy": "never",
            "sandbox": "read-only", "isolatedDynamicTools": True, "dynamicTools": [],
            "baseInstructions": "Perform a single REEF member step without local tools.",
            "developerInstructions": "Respond only with the requested JSON object.",
        }, "codex_cli_update_required")
        thread = result["thread"]
        if (result.get("isolatedDynamicTools") is not True or thread.get("ephemeral") is not True
                or result.get("instructionSources") != [] or result.get("approvalPolicy") != "never"
                or result.get("sandbox") != {"type": "readOnly", "networkAccess": False}):
            raise ModelRequestBlocked("codex_cli_update_required")
        if (result["model"] != model or result["modelProvider"] != "openai"
                or result.get("serviceTier") not in (None, "default")):
            raise ModelRequestBlocked("codex_model_unavailable")
        if type(thread["id"]) is not str or not 1 <= len(thread["id"]) <= 64 or not thread["id"].isascii():
            raise ValueError("Invalid thread")
        return thread["id"]

    def turn(self, thread, model, effort, data, limit):
        self.remaining_bytes = limit
        self.serial += 1
        self.send({"id": self.serial, "method": "turn/start", "params": _params(thread, model, effort, data)})
        turn = text = usage = None
        while True:
            item = self.receive()
            method = item.get("method")
            if not method:
                if item.get("id") != self.serial or turn is not None:
                    raise ValueError("Unexpected turn acknowledgement")
                turn = item["result"]["turn"]["id"]
                if type(turn) is not str or not turn:
                    raise ValueError("Missing turn")
                continue
            if method not in {"thread/tokenUsage/updated", "item/completed", "turn/completed"}:
                continue
            params = item["params"]
            if not turn or params.get("threadId") != thread:
                raise ValueError("Unmatched thread")
            if method == "turn/completed":
                result = params["turn"]
                if result.get("id") != turn:
                    raise ValueError("Unmatched turn")
                if result.get("status") != "completed" or result.get("error"):
                    _failed_turn(result.get("error") or {})
                if text is None or usage is None:
                    raise ValueError("Missing final message or usage")
                return text, usage
            if params.get("turnId") != turn:
                raise ValueError("Unmatched event")
            if method == "thread/tokenUsage/updated":
                total = params["tokenUsage"]["total"]
                usage = {"input_tokens": total["inputTokens"], "output_tokens": total["outputTokens"]}
                continue
            entry = params["item"]
            if entry["type"] == "agentMessage" and entry.get("phase") in {None, "final_answer"}:
                if text is not None or type(entry["text"]) is not str:
                    raise ValueError("Ambiguous final message")
                text = entry["text"]
            elif entry["type"] not in {"agentMessage", "reasoning", "userMessage"}:
                raise ValueError("Unexpected item in isolated turn")

    def inspect(self, expected, report, model=None, effort=None):
        reference, workspace, plan = self.identity(expected)
        models, default = self.catalog()
        if model is not None and (model not in models or effort is not None and effort not in models[model]):
            raise ModelRequestBlocked("codex_model_unavailable")
        thread = self.thread(model or default)
        snapshot = self.request("account/rateLimits/read", {
            "threadId": thread, "supportsLunaReserve": False, "excludeResetCreditDetails": True})
        reason = _allowance(snapshot, workspace, report)
        self.identity(reference)
        # A failed or mismatched identity must never pin a new registration.
        if reason != "codex_account_mismatch":
            report.update(account_ref=reference, plan=plan, models=models)
        if reason:
            raise ModelRequestBlocked(reason)
        return thread


def _params(thread, model, effort, text):
    return {"threadId": thread, "model": model, "effort": effort, "environments": [], "serviceTier": None,
            "input": [{"type": "text", "text": text, "text_elements": []}]}


def _serialize(data):
    text = data.decode("utf8")
    # Bound the wire envelope before the thread exists. Use the maximum
    # accepted lengths of the model, escaped thread ID and effort.
    params = _params("0" * (6 * 64), "m" * 200, "minimal", text)
    return text, len(_wire({"id": 9999, "method": "turn/start", "params": params}))


def _failed_turn(error):
    reason = {"usageLimitExceeded": "model_quota_exhausted", "rateLimitExceeded": "model_rate_limited",
              "unauthorized": "model_credential_rejected", "modelNotFound": "model_not_found",
              "contextWindowExceeded": "context_budget_exceeded"}.get(error.get("codexErrorInfo"))
    if reason is None:
        raise ValueError("Unconfirmed model response")
    failure = AuthRequired(reason) if reason == "model_credential_rejected" else ModelStepError(reason)
    failure.provider_observation = {"code": reason, "phase": "response"}
    raise failure


class CodexCLI:
    """Trust only the operator-selected client and its first-party ChatGPT provider."""

    def __init__(self, root):
        override = os.environ.get("REEF_CODEX_CLI")
        local = Path(root) / "adapters" / "codex" / "bin" / "codex"
        candidate = Path(override or (local if local.exists() else shutil.which("codex") or local))
        self.executable = candidate if sys.platform == "linux" and trusted_client(candidate) else None
        self.login_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")

    @property
    def available(self):
        return self.executable is not None

    @contextmanager
    def _server(self, deadline, interrupted):
        if not self.available:
            raise ModelRequestBlocked("codex_cli_unavailable")
        if not self.login_home.is_absolute() or not self.login_home.is_dir():
            raise ModelRequestBlocked("codex_cli_login_required")
        try:
            trusted_ancestors(safe_directory(self.login_home))
            if self.login_home.stat().st_uid != os.geteuid():
                raise PermissionError()
        except (OSError, RuntimeError, ValueError):
            raise ModelRequestBlocked("codex_home_untrusted") from None
        with tempfile.TemporaryDirectory(prefix="reef-codex-") as directory:
            scratch = Path(directory)
            (scratch / "scratch").mkdir(mode=0o700)
            server = _Server(self.executable, scratch, deadline, interrupted)
            try:
                server.start(self.login_home)
                yield server
            finally:
                server.close()

    def inspect(self, expected=None, *, interrupted=lambda: False):
        report = {"models": {}, "plan": None, "reason": None}
        try:
            with self._server(time.monotonic() + 24, interrupted) as server:
                server.inspect(expected, report)
        except ModelRequestBlocked as error:
            report["reason"] = str(error)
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
                with self._server(deadline, interrupted) as server:
                    thread = server.inspect(expected, {}, model, effort)
                    if not linked():
                        raise ModelRequestBlocked("codex_cli_login_required")
                    server.remaining()
                    check()
                    sent = True
                    return server.turn(thread, model, effort, data, limit)
            except ModelRequestBlocked as error:
                code = {"codex_account_mismatch": "unauthorized", "codex_chatgpt_required": "unauthorized",
                        "codex_cli_login_required": "unauthorized", "no_allowance": "usage_limit"}.get(error.reason)
                error.provider_observation = {"code": code or error.reason, "phase": "preflight"}
                raise
            except (AuthRequired, ModelStepError):
                raise
            except Exception as error:
                ClientPreflightInterrupted.check(error, _UNAVAILABLE, sent=sent, interrupted=interrupted)
                if sent:
                    raise ModelStepError("model_stream_unconfirmed", uncertain=True) from None
                if interrupted():
                    raise ModelRequestBlocked("model_interrupted") from None
                raise ModelRequestBlocked(_UNAVAILABLE) from None

        return CodingCliModel(exchange, endpoint="codex-cli", serialize=_serialize)
