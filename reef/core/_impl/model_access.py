"""Core model policy and member-bound access to the host Codex CLI."""

import math
import sys
import threading
import time

from reef.brains import AuthRequired, CodexCLI, ModelStepError, RefreshUnknown
from reef.brains.contracts import (INCOMPLETE_STOP_REASONS, MODEL_REQUEST_MAX_BYTES, MODEL_RESPONSE_MAX_BYTES,
                                  ModelRequestBlocked, ModelRequestPolicy, copy_model_result, valid_model_name)
from reef.capabilities import Context
from reef.capabilities.contracts import json_copy
from reef.members import retention_allows_activity


class _MemberModelPolicy:
    """Shared core-side member binding, model allowlist, and request limits."""

    def __init__(self, *, members, context, models,
                 max_context_bytes=MODEL_REQUEST_MAX_BYTES, max_response_bytes=MODEL_RESPONSE_MAX_BYTES,
                 max_event_bytes=None, max_result_bytes=None,
                 timeout_seconds=60, model_factory, clock=time.time_ns):
        # An empty allowlist authorizes account operations only. It must stay
        # empty: no caller may fill it with a placeholder model name.
        if (not isinstance(context, Context) or not callable(getattr(members, "execute", None))
                or type(models) is not tuple or len(models) > 128
                or len(set(models)) != len(models)
                or any(not valid_model_name(model, allow_slash=True) for model in models)
                or not callable(model_factory) or not callable(clock)):
            raise ValueError("Core model access requires trusted registry, context and model configuration")
        if (type(max_context_bytes) is not int or not 1 <= max_context_bytes < sys.maxsize
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes < sys.maxsize
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= threading.TIMEOUT_MAX):
            raise ValueError("Invalid core model request limits")
        self._members, self._context, self._models = members, context, frozenset(models)
        limits = ModelRequestPolicy(max_response_bytes=max_response_bytes, max_event_bytes=max_event_bytes,
                                    max_result_bytes=max_result_bytes).resolved()
        self._limits = {"max_context_bytes": max_context_bytes, "timeout_seconds": timeout_seconds,
                        "max_response_bytes": max_response_bytes, "max_event_bytes": limits.max_event_bytes,
                        "max_result_bytes": limits.max_result_bytes}
        self._clock, self._model_factory = clock, model_factory

    def _member_available(self, member_id, *, observe=False):
        try:
            outcome = self._members.execute(self._context, "read", {"member_id": member_id}, None)
            if outcome.status == "unknown" and observe:
                raise OSError("Member authority unavailable")
            member = outcome.result["member"] if outcome.status == "known" else None
            return (type(member) is dict and member.get("member_id") == member_id
                    and member.get("identity_state") == "registered"
                    and retention_allows_activity(member, self._clock()))
        except Exception:
            if observe:
                raise
            return False

    def for_member(self, member_id, authorize):
        """Bind existing registry identity and policy; expose no auth operations."""
        if type(member_id) is not str or not callable(authorize) or not self._member_available(member_id):
            raise PermissionError("Existing registered member and current authority required")
        context = Context(member_id, self._context.scope, self._context.guest_boot)
        return _MemberModel(self, context, authorize)

    def _step_model(self):
        try:
            return self._model()
        except RefreshUnknown:
            # Adapter construction precedes every possible inference send.
            raise ModelRequestBlocked("credential_exchange_unconfirmed") from None
        except (AuthRequired, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("model_adapter_unavailable", delivery="local") from None

    def context_limits(self, model):
        """Explicit operator-only catalog lookup; never available on member proxies."""
        if type(model) is not str or model not in self._models:
            raise ModelStepError("core_model_request_rejected", delivery="local")
        try:
            limits = getattr(self._model(), "context_limits", None)
            if not callable(limits):
                raise ModelStepError("model_context_metadata_unsupported")
            result = limits(model, credential_ref=self._credential_ref)
            if type(result) is not dict:
                raise ValueError("Invalid model limits")
            return json_copy(result, 8192)
        except (AuthRequired, RefreshUnknown, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("model_context_metadata_unavailable") from None


class CoreModelAccess(_MemberModelPolicy):
    """A registered connection alone cannot authorize the CLI login."""

    _credential_ref = None
    endpoint = "codex-cli"

    def __init__(self, root, *, members, context, models,
                 max_context_bytes=MODEL_REQUEST_MAX_BYTES, max_response_bytes=MODEL_RESPONSE_MAX_BYTES,
                 max_event_bytes=None, max_result_bytes=None,
                 timeout_seconds=60, reasoning_effort=None, clock=time.time_ns,
                 client=None, expected_ref=None, linked=lambda: False):
        if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in {
                "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid core OpenAI reasoning effort")
        client = client or CodexCLI(root)
        super().__init__(members=members, context=context, models=models,
            max_context_bytes=max_context_bytes, max_response_bytes=max_response_bytes,
            max_event_bytes=max_event_bytes, max_result_bytes=max_result_bytes,
            timeout_seconds=timeout_seconds, model_factory=client.model, clock=clock)
        self._expected_ref, self._linked, self._effort = expected_ref, linked, reasoning_effort

    def _model(self):
        if not self._expected_ref:
            raise AuthRequired("codex_cli_login_required")
        return self._model_factory(self._expected_ref, self._effort, linked=self._linked)

    def __repr__(self):
        return "CoreModelAccess(client=CodexCLI)"


class _MemberModel:
    """A trusted core object; never serialize it or expose it to guest Python."""

    def __init__(self, owner, context, authorize, *, limits=None):
        self._owner, self._context, self._authorize = owner, context, authorize
        self._limits = owner._limits if limits is None else limits

    def _for_turn(self, policy):
        """Only the trusted harness may supply an earlier turn's pinned budget."""
        if type(policy) is not ModelRequestPolicy:
            raise ModelStepError("core_model_request_rejected", delivery="local")
        return _MemberModel(self._owner, self._context, self._authorize, limits={
            "timeout_seconds": policy.first_response_seconds, "max_context_bytes": policy.max_request_bytes,
            "max_response_bytes": policy.max_response_bytes, "max_event_bytes": policy.max_event_bytes,
            "max_result_bytes": policy.result_limit})

    def step(self, *, model, input_items, tools, credential_ref=None, guard,
             timeout_seconds=60, max_response_bytes=None, interrupted=lambda: False,
             max_output_tokens=None, attempt=None):
        owner = self._owner
        if max_response_bytes is None:
            max_response_bytes = self._limits["max_response_bytes"]
        if (type(model) is not str or model not in owner._models
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= threading.TIMEOUT_MAX
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes < sys.maxsize
                or type(input_items) is not list or type(tools) is not list
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 100000000)
                or not callable(guard) or not callable(interrupted)):
            raise ModelStepError("core_model_request_rejected", delivery="local")
        try:
            copied = json_copy({"input_items": input_items, "tools": tools}, self._limits["max_context_bytes"])
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise ModelStepError("core_model_context_budget_exceeded", delivery="local") from None
        # The guest cannot select a credential. This argument exists solely for
        # compatibility with ReefAgentBackend's injected one-step interface.
        del credential_ref
        timeout_seconds = min(timeout_seconds, self._limits["timeout_seconds"])
        max_response_bytes = min(max_response_bytes, self._limits["max_response_bytes"])
        policy_arguments = {"member_id": self._context.principal, "model": model,
                            "timeout_seconds": timeout_seconds, "max_response_bytes": max_response_bytes}
        output_options = {} if max_output_tokens is None else {"max_output_tokens": max_output_tokens}
        policy_arguments.update(output_options)

        def authorized(action, arguments):
            return (action == "model_request" and arguments == {"model": model}
                    and owner._member_available(self._context.principal, observe=True)
                    and self._authorize(self._context, "brains", "model_request",
                                        dict(policy_arguments), None) is True)

        def allowed(action, arguments):
            return authorized(action, arguments) and guard(action, arguments) is True

        requested_model = model

        def binding(*, model, endpoint, input_items, tools, complete=False,
                    request_bytes=None, max_output_tokens=None):
            if model != requested_model or endpoint != owner.endpoint:
                raise ModelStepError("core_model_recipient_rejected", delivery="local")
            actual = json_copy({"input_items": input_items, "tools": tools}, self._limits["max_context_bytes"])
            if complete and (type(request_bytes) is not int
                    or not 1 <= request_bytes <= self._limits["max_context_bytes"]
                    or output_options and max_output_tokens != output_options["max_output_tokens"]):
                raise ModelStepError("core_model_request_rejected", delivery="local")
            bind = getattr(guard, "for_request", None) if complete else None
            if bind is not None:
                actual.update(request_bytes=request_bytes, max_output_tokens=max_output_tokens)
            else:
                bind = getattr(guard, "for_payload", None)
            if bind is None:
                return allowed
            bound = bind(model=model, endpoint=endpoint, **actual)
            if not callable(bound):
                raise ModelStepError("core_model_request_rejected", delivery="local")

            def final(action, arguments):
                return authorized(action, arguments) and bound(action, arguments) is True
            return final

        def for_payload(*, model, endpoint, input_items, tools):
            return binding(model=model, endpoint=endpoint, input_items=input_items, tools=tools)

        def for_request(*, model, endpoint, input_items, tools, request_bytes, max_output_tokens):
            return binding(model=model, endpoint=endpoint, input_items=input_items, tools=tools,
                           complete=True, request_bytes=request_bytes, max_output_tokens=max_output_tokens)

        allowed.for_payload = for_payload
        allowed.for_request = for_request

        def check():
            try:
                permitted = allowed("model_request", {"model": model})
            except Exception:
                raise ModelStepError("model_authority_unavailable", delivery="local") from None
            if not permitted:
                raise ModelStepError("core_model_not_authorized", delivery="local")
            try:
                stopped = interrupted()
            except Exception:
                raise ModelStepError("model_interruption_check_unavailable", delivery="local") from None
            if stopped:
                raise ModelStepError("model_interrupted", delivery="local")

        check()
        try:
            adapter = owner._step_model()
            if (attempt is not None and attempt.handoff is not None
                    and getattr(adapter, "supports_controlled_handoff", False) is not True):
                raise ModelRequestBlocked("model_handoff_unsupported")
            transport_options = dict(output_options)
            if attempt is not None and getattr(adapter, "supports_request_policy", False) is True:
                transport_options["attempt"] = attempt
            elif getattr(adapter, "supports_response_limits", False) is True:
                transport_options.update(max_event_bytes=self._limits["max_event_bytes"],
                                         max_result_bytes=self._limits["max_result_bytes"])
            result = adapter.step(model=model, input_items=copied["input_items"], tools=copied["tools"],
                credential_ref=owner._credential_ref, guard=allowed, timeout_seconds=timeout_seconds,
                max_response_bytes=max_response_bytes, interrupted=interrupted, **transport_options)
            # Only model observations cross this seam. Never return a broker,
            # credential lease, provider transport or arbitrary injected object.
            fields = {"output", "usage", "response_id"}
            if type(result) is dict and result.get("status") == "incomplete":
                if result.get("stop_reason") not in INCOMPLETE_STOP_REASONS:
                    raise ValueError("Invalid model stop reason")
                fields.update(("status", "stop_reason"))
            if type(result) is not dict or set(result) - fields:
                raise ValueError("Invalid core model observation")
            return copy_model_result(result, self._limits["max_result_bytes"])
        except (AuthRequired, RefreshUnknown, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("core_model_outcome_unknown", uncertain=True) from None

    def __repr__(self):
        return "MemberModelAccess(member=%r, credentials=<core-owned>)" % self._context.principal
