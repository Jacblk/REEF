"""Core-owned OAuth and model access bound to existing Reef member identities.

Instances and their member proxies stay in the core process. A guest receives
model observations through its existing core channel, never this object, a token,
a credential record, or a credential-loader callback. This module composes the
public brains adapters; it does not create another identity or permission store.
"""

import math
from pathlib import Path
import sys
import threading
import time

from reef.brains import (AuthRequired, CredentialBroker, ModelStepError,
                         OpenAIPlanOAuth, OpenAIResponsesModel, RefreshUnknown)
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, ModelRequestPolicy, valid_model_name
from reef.capabilities import Context
from reef.capabilities.contracts import json_copy
from reef.members import retention_allows_activity


_CREDENTIAL = "reef-core-openai-plan"


class _StepCredentials:
    """Renew only at credential acquisition, after the adapter admits the payload."""

    def __init__(self, broker, check):
        self._broker, self._check = broker, check
        self._first_lease = True

    def acquire(self, reference, auth_method):
        if not self._first_lease or auth_method != "oauth":
            return self._broker.acquire(reference, auth_method)
        self._first_lease = False
        try:
            return self._acquire_oauth(reference)
        except RefreshUnknown as error:
            # The credential exchange may have happened, but the adapter has
            # not yet received a lease with which to send this model request.
            error.model_not_sent = True
            raise

    def _acquire_oauth(self, reference):
        try:
            return self._broker.acquire(reference, "oauth")
        except AuthRequired as error:
            if str(error) != "credential_expired":
                raise
        # The same subject-pinned broker rechecks expiry under the profile lock
        # and journals the exchange. No model request is ever retried here.
        self._check()
        result = self._broker.refresh(reference)
        if result["state"] == "unknown":
            raise RefreshUnknown(result["reason"])
        if result["state"] != "ready":
            raise AuthRequired(result["reason"])
        self._check()
        return self._broker.acquire(reference, "oauth")


class _MemberModelPolicy:
    """Shared core-side member binding, model allowlist, and request limits."""

    def __init__(self, *, members, context, models,
                 max_context_bytes=MODEL_REQUEST_MAX_BYTES, max_response_bytes=1048576,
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
        self._limits = {"max_context_bytes": max_context_bytes,
                        "max_response_bytes": max_response_bytes, "timeout_seconds": timeout_seconds}
        self._clock, self._model_factory = clock, model_factory

    def _member_available(self, member_id):
        try:
            outcome = self._members.execute(self._context, "read", {"member_id": member_id}, None)
            member = outcome.result["member"] if outcome.status == "known" else None
            return (type(member) is dict and member.get("member_id") == member_id
                    and member.get("identity_state") == "registered"
                    and retention_allows_activity(member, self._clock()))
        except Exception:
            return False

    def for_member(self, member_id, authorize):
        """Bind existing registry identity and policy; expose no auth operations."""
        if type(member_id) is not str or not callable(authorize) or not self._member_available(member_id):
            raise PermissionError("Existing registered member and current authority required")
        context = Context(member_id, self._context.scope, self._context.guest_boot)
        return _MemberModel(self, context, authorize)

    def _step_model(self, check):
        return self._model()

    def context_limits(self, model):
        """Explicit operator-only catalog lookup; never available on member proxies."""
        if type(model) is not str or model not in self._models:
            raise ModelStepError("core_model_request_rejected")
        try:
            result = self._model().context_limits(model, credential_ref=self._credential_ref)
            if type(result) is not dict:
                raise ValueError("Invalid model limits")
            return json_copy(result, 8192)
        except (AuthRequired, RefreshUnknown, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("model_context_metadata_unavailable") from None


class CoreModelAccess(_MemberModelPolicy):
    """Trusted OAuth operator interface with a shared member-bound model policy.

    ``root`` is the core's private OAuth profile, outside every guest image and
    shared directory. Only operator auth actions or a model request open it.
    The durable harness owns per-turn budgets; this seam caps each model step.
    Explicit reasoning effort is trusted configuration using a supported wire
    value; client delegation policies such as ultra are rejected. None retains
    the original provider default.
    """

    _credential_ref = _CREDENTIAL
    endpoint = OpenAIResponsesModel.endpoint

    def __init__(self, root, *, members, context, models,
                 max_context_bytes=MODEL_REQUEST_MAX_BYTES, max_response_bytes=1048576,
                 timeout_seconds=60, oauth_factory=OpenAIPlanOAuth,
                 model_factory=OpenAIResponsesModel, reasoning_effort=None, clock=time.time_ns,
                 oauth_host_id=None):
        if not callable(oauth_factory):
            raise ValueError("A trusted OAuth factory is required")
        if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in {
                "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid core OpenAI reasoning effort")
        super().__init__(members=members, context=context, models=models,
            max_context_bytes=max_context_bytes, max_response_bytes=max_response_bytes,
            timeout_seconds=timeout_seconds, model_factory=model_factory, clock=clock)
        self._oauth_factory, self._oauth_root = oauth_factory, Path(root).absolute()
        self._oauth_host_id = oauth_host_id
        self._oauth_instance, self._oauth_lock = None, threading.Lock()
        self._reasoning_effort = reasoning_effort

    @property
    def _oauth(self):
        # A core read or guest-tool request must not open the credential profile
        # or contend with an interactive login. Only explicit auth/model actions
        # acquire its storage lock; concurrent first model steps share one owner.
        with self._oauth_lock:
            if self._oauth_instance is None:
                options = {} if self._oauth_host_id is None else {"host_id": self._oauth_host_id}
                self._oauth_instance = self._oauth_factory(self._oauth_root, **options)
            return self._oauth_instance

    def status(self):
        """Operator-only account status; no login, refresh or inference occurs."""
        return self._oauth.status()

    def identity(self):
        """Return only the verified opaque identity used for account grouping."""
        return self._oauth.identity()

    def host_identity(self):
        """Trusted non-secret host identity shared by new account registrations."""
        return self._oauth.host_identity()

    def begin_login(self, *, port=0):
        """Prepare a core-local callback listener before presenting its public URL."""
        return self._oauth.begin_login(port=port)

    def refresh(self, *, refresh_window_seconds=30):
        """Explicit operator renewal, serialized by the existing OAuth profile."""
        return self._oauth.refresh(refresh_window_seconds=refresh_window_seconds)

    def logout(self):
        """Revoke the saved refresh token when possible and clear OAuth tokens."""
        return self._oauth.logout()

    def catalog(self):
        """Operator-only account choices, filtered by the core's model policy."""
        if not self._models:
            raise ModelStepError("model_not_configured")
        return [item for item in self._model().catalog(_CREDENTIAL) if item["slug"] in self._models]

    def _step_model(self, check):
        return self._model(refresh_guard=check)

    def _model(self, *, refresh_guard=None):
        broker = CredentialBroker(clock=self._clock, refresh_window_seconds=0)
        try:
            self._oauth.bind(broker, _CREDENTIAL)
        except RefreshUnknown as error:
            if refresh_guard is not None:
                error.model_not_sent = True
            raise
        if refresh_guard is not None:
            broker = _StepCredentials(broker, refresh_guard)
        if self._reasoning_effort is not None:
            return self._model_factory(broker, reasoning_effort=self._reasoning_effort)
        return self._model_factory(broker)

    def __repr__(self):
        return "CoreModelAccess(credentials=<core-owned>)"


class _MemberModel:
    """A trusted core object; never serialize it or expose it to guest Python."""

    def __init__(self, owner, context, authorize, *, limits=None):
        self._owner, self._context, self._authorize = owner, context, authorize
        self._limits = owner._limits if limits is None else limits

    def _for_turn(self, policy):
        """Only the trusted harness may supply an earlier turn's pinned budget."""
        if type(policy) is not ModelRequestPolicy:
            raise ModelStepError("core_model_request_rejected")
        return _MemberModel(self._owner, self._context, self._authorize, limits={
            "timeout_seconds": policy.first_response_seconds, "max_context_bytes": policy.max_request_bytes,
            "max_response_bytes": policy.max_response_bytes})

    def step(self, *, model, input_items, tools, credential_ref=None, guard,
             timeout_seconds=60, max_response_bytes=1048576, interrupted=lambda: False,
             max_output_tokens=None, attempt=None):
        owner = self._owner
        if (type(model) is not str or model not in owner._models
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= threading.TIMEOUT_MAX
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes < sys.maxsize
                or type(input_items) is not list or type(tools) is not list
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 100000000)
                or not callable(guard) or not callable(interrupted)):
            raise ModelStepError("core_model_request_rejected")
        try:
            copied = json_copy({"input_items": input_items, "tools": tools}, self._limits["max_context_bytes"])
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise ModelStepError("core_model_context_budget_exceeded") from None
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
            try:
                return (action == "model_request" and arguments == {"model": model}
                        and owner._member_available(self._context.principal)
                        and self._authorize(self._context, "brains", "model_request",
                                            dict(policy_arguments), None) is True)
            except Exception:
                return False

        def allowed(action, arguments):
            try:
                return authorized(action, arguments) and guard(action, arguments) is True
            except Exception:
                return False

        requested_model = model

        def binding(*, model, endpoint, input_items, tools, complete=False,
                    request_bytes=None, max_output_tokens=None):
            if model != requested_model or endpoint != owner.endpoint:
                raise ModelStepError("core_model_recipient_rejected")
            actual = json_copy({"input_items": input_items, "tools": tools}, self._limits["max_context_bytes"])
            if complete and (type(request_bytes) is not int
                    or not 1 <= request_bytes <= self._limits["max_context_bytes"]
                    or output_options and max_output_tokens != output_options["max_output_tokens"]):
                raise ModelStepError("core_model_request_rejected")
            bind = getattr(guard, "for_request", None) if complete else None
            if bind is not None:
                actual.update(request_bytes=request_bytes, max_output_tokens=max_output_tokens)
            else:
                bind = getattr(guard, "for_payload", None)
            if bind is None:
                return allowed
            bound = bind(model=model, endpoint=endpoint, **actual)
            if not callable(bound):
                raise ModelStepError("core_model_request_rejected")

            def final(action, arguments):
                try:
                    return authorized(action, arguments) and bound(action, arguments) is True
                except Exception:
                    return False
            return final

        def for_payload(*, model, endpoint, input_items, tools):
            return binding(model=model, endpoint=endpoint, input_items=input_items, tools=tools)

        def for_request(*, model, endpoint, input_items, tools, request_bytes, max_output_tokens):
            return binding(model=model, endpoint=endpoint, input_items=input_items, tools=tools,
                           complete=True, request_bytes=request_bytes, max_output_tokens=max_output_tokens)

        allowed.for_payload = for_payload
        allowed.for_request = for_request

        def check():
            if not allowed("model_request", {"model": model}):
                raise ModelStepError("core_model_not_authorized")
            if interrupted():
                raise ModelStepError("model_interrupted")

        check()
        try:
            adapter = owner._step_model(check)
            transport_options = dict(output_options)
            if attempt is not None and getattr(adapter, "supports_request_policy", False) is True:
                transport_options["attempt"] = attempt
            result = adapter.step(model=model, input_items=copied["input_items"], tools=copied["tools"],
                credential_ref=owner._credential_ref, guard=allowed, timeout_seconds=timeout_seconds,
                max_response_bytes=max_response_bytes, interrupted=interrupted, **transport_options)
            # Only model observations cross this seam. Never return a broker,
            # credential lease, provider transport or arbitrary injected object.
            if type(result) is not dict or set(result) - {"output", "usage", "response_id"}:
                raise ValueError("Invalid core model observation")
            return json_copy(result, max_response_bytes)
        except (AuthRequired, RefreshUnknown, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("core_model_outcome_unknown", uncertain=True) from None

    def __repr__(self):
        return "MemberModelAccess(member=%r, credentials=<core-owned>)" % self._context.principal
