"""Link a Core route to one user and workspace of the host's Codex CLI."""

import threading

from reef.brains import CodexCLI
from .accounts import reply


_LOGIN = "codex_cli_login_required"
_RETIRED = "codex_relink_required"
_AUTH = {_LOGIN, "codex_chatgpt_required", "codex_account_mismatch", _RETIRED}
_EMPTY_EXPERIMENT = {"configured_fraction": None, "enforcement": "unverified", "measured_fraction": None}


class CodexSubscriptions:
    """Only explicit verification can link the CLI. Reads use local, dated evidence."""

    def __init__(self, core, configuration_lock, *, enabled):
        self.core = core
        self.client = CodexCLI(core.root)
        self.enabled = enabled
        self._configuration_lock = configuration_lock
        self._probe = threading.Lock()

    @property
    def available(self):
        return self.client.available

    def applies(self, account):
        return self.enabled and account.get("provider", "OpenAI") == "OpenAI"

    @staticmethod
    def _detached(account):
        if (account.get("account_ref") or "").startswith("openai:"):
            return _RETIRED
        if not account.get("codex_linked"):
            return _LOGIN
        return None

    def summary(self, account):
        route = account["account_id"]
        answer = {"account_id": route, "eligible": False, "linked": account.get("codex_linked") is True,
                  "models": {}, "plan": None}
        reason = self._detached(account)
        if reason or not self.available:
            return dict(answer, reason=reason or "codex_cli_unavailable")
        ledger = self.core._resources
        current = ledger.observation(account["account_ref"], route, include_catalog=True)
        if not current or current.get("source") != "codex_cli" or type(current.get("codex")) is not dict:
            return dict(answer, reason="provider_availability_unknown")
        report = current["codex"]
        answer.update({k: report[k] for k in ("models", "plan", "primary", "secondary", "reason") if k in report})
        answer.update(observed_at_ns=current["observed_at_ns"],
                      expires_at_ns=current["expires_at_ns"], renewal_due=current["renewal_due"])
        reason = ledger.provider_reason(current)
        if reason not in {"provider_observation_expired", None} and not current.get("feedback"):
            reason = answer.get("reason") or reason
        return dict(answer, reason=reason, eligible=reason is None)

    @staticmethod
    def issue(summary, connection):
        if not summary or not summary["eligible"]:
            return (summary or {}).get("reason") or "provider_availability_unknown"
        if connection["reasoning_effort"] not in summary["models"].get(connection["model"], []):
            return "codex_model_unavailable"
        return None

    def binding_issue(self, connection, binding):
        if (not self.enabled or not connection or connection["provider"] != "OpenAI"
                or connection["auth_method"] != "oauth" or binding["state"] != "bound"):
            return None
        store = self.core._accounts
        account = store.account(store.read(), binding["account_id"])
        if not self.applies(account) or account["account_ref"] != binding["account_ref"]:
            return "account_provider_mismatch"
        return self.issue(self.summary(account), connection)

    def check(self, route, *, link=False, interrupted=lambda: False):
        if not self._probe.acquire(blocking=False):
            return reply("rejected", reason="codex_check_busy")
        try:
            return self._check(route, link, interrupted)
        finally:
            self._probe.release()

    def _check(self, route, link, interrupted):
        core = self.core
        store = core._accounts
        with core._execution.hold():
            core._current()
            account = store.account(store.read(), route)
            reason = self._detached(account)
            if not self.applies(account) or reason == _RETIRED or reason and not link:
                return reply("rejected", reason=reason or "account_provider_mismatch")
            reference = account.get("account_ref")
            observed = core._decision_clock()
            report = self.client.inspect(reference, interrupted=interrupted)
            if interrupted():
                return reply("rejected", reason="service_stopping")
            identity = report.pop("account_ref", None)
            if not identity and (not reference or reason):
                return reply("rejected", reason=report["reason"])
            with self._configuration_lock(core.root):
                core._current()
                value = store.read()
                if store.account(value, route) != account:
                    return reply("rejected", reason="codex_account_mismatch")
                if link and identity and not account.get("codex_linked"):
                    canonical = next((a["canonical_account_id"] for a in value["accounts"].values()
                                      if a["account_ref"] == identity), route)
                    account.update(state="verified", account_ref=identity,
                                   canonical_account_id=canonical, codex_linked=True)
                    value["accounts"][route] = account
                    store.write(value)
                result = self._publish(account, observed, report)
                if result["status"] != "known":
                    return result
                summary = self.summary(account)
                if link:
                    if not identity or report["reason"] in _AUTH:
                        return reply("rejected", reason=report["reason"])
                    return reply("known", {"account": dict(account, subscription=summary)})
                return reply("known", summary, summary["reason"])

    def _publish(self, account, observed, report):
        ledger = self.core._resources
        route, reference = account["account_id"], account["account_ref"]
        previous = ledger.observation(reference, route)
        reason = report["reason"]
        authorization = "required" if reason in _AUTH else "authorized"
        if reason in {"codex_cli_unavailable", "codex_identity_unavailable", "codex_cli_check_failed",
                      "codex_home_untrusted"}:
            authorization = "unknown"
        availability = {None: "available", "no_allowance": "limited",
                        "included_only_unverified": "available"}.get(reason, "unknown")
        evidence = {"source": "codex_cli", "observed_at_ns": observed, "valid_for_seconds": 60 if reason else 600,
                    "authorization": authorization, "availability": availability,
                    "included_only": "unverified" if reason else "verified",
                    "experiment": previous["experiment"] if previous else _EMPTY_EXPERIMENT}
        return ledger.observe(reference, evidence, ledger.fresh_id(), route_id=route, codex=report)

    def disconnect(self, route):
        core = self.core
        store = core._accounts
        with core._execution.hold(), self._configuration_lock(core.root):
            core._current()
            value = store.read()
            account = store.account(value, route)
            if not self.applies(account):
                raise PermissionError("Expected a Codex registration")
            if account.get("codex_linked"):
                self._publish(account, core._decision_clock(), {"models": {}, "plan": None, "reason": _LOGIN})
                value["accounts"][route]["codex_linked"] = False
                store.write(value)
        return {"state": "auth_required", "revoked": False}
