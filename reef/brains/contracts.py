"""Trusted configuration and the protocol adapter interface.

Configuration comes from the embedding operator, never from a member command.
Adapters must not retry uncertain effects or turn credentials into public events.
"""

from dataclasses import dataclass, field
import re

from reef.capabilities.contracts import json_copy
from reef.capabilities import Context


CAPABILITIES = frozenset({"resume", "interrupt", "permissions", "usage", "streaming"})
TERMINAL = frozenset({"completed", "failed", "cancelled"})
STATES = TERMINAL | {"ready", "running", "waiting_permission", "auth_required", "unknown"}


class ModelStepError(Exception):
    """Sanitized model failure, distinguishing rejection from uncertain dispatch."""

    def __init__(self, reason, *, uncertain=False):
        if type(reason) is not str or re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
            raise ValueError("Model failure reasons must be safe codes")
        if type(uncertain) is not bool:
            raise ValueError("Invalid model uncertainty")
        super().__init__(reason)
        self.reason, self.uncertain = reason, uncertain


@dataclass(frozen=True)
class BrainConnection:
    connection_id: str
    revision: int
    provider: str
    auth_method: str
    credential_ref: str | None
    protocol: str
    protocol_version: str
    execution_kind: str
    location: str
    model: str = ""
    endpoint: str = ""
    options: dict = field(default_factory=dict, repr=False)
    capabilities: tuple = ()

    def __post_init__(self):
        for value in (self.connection_id, self.provider, self.protocol, self.protocol_version):
            if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value) is None:
                raise ValueError("Invalid connection identifier")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("Invalid connection revision")
        if self.auth_method not in {"api_credentials", "oauth", "none"}:
            raise ValueError("Unsupported authentication method")
        if self.location not in {"local", "remote"} or self.execution_kind not in {"reef_loop", "external_runtime"}:
            raise ValueError("Invalid execution configuration")
        if self.auth_method == "none":
            if self.credential_ref is not None or self.location != "local":
                raise ValueError("Unauthenticated connections must be explicitly local")
        elif type(self.credential_ref) is not str or not self.credential_ref or len(self.credential_ref) > 200:
            raise ValueError("A credential reference is required")
        if type(self.capabilities) is not tuple or not set(self.capabilities) <= CAPABILITIES:
            raise ValueError("Invalid capability declaration")
        if type(self.model) is not str or len(self.model) > 200 or type(self.endpoint) is not str:
            raise ValueError("Invalid model or endpoint")
        object.__setattr__(self, "options", json_copy(self.options, 8192))

    def public(self):
        result = {"connection_id": self.connection_id, "revision": self.revision,
                "provider": self.provider, "auth_method": self.auth_method,
                "protocol": self.protocol, "protocol_version": self.protocol_version,
                "execution_kind": self.execution_kind, "location": self.location,
                "model": self.model, "capabilities": list(self.capabilities)}
        if "reasoning_effort" in self.options:
            result["reasoning_effort"] = self.options["reasoning_effort"]
        return result


@dataclass(frozen=True)
class BackendCall:
    connection: BrainConnection
    member_id: str
    generation: int
    session_id: str | None
    turn_id: str | None
    operation_id: str
    history: tuple = ()
    # Trusted caller context supplied by BrainManager, never parsed from model text.
    context: Context | None = None
    # Stable Reef identity remains available when a runtime has no native turn ID.
    original_operation_id: str | None = None


@dataclass(frozen=True)
class BackendResult:
    state: str
    session_id: str | None = None
    turn_id: str | None = None
    usage: dict | None = None
    reason: str | None = None
    # Controls may fail without stopping the original turn. Only adapter evidence
    # about that original turn may reconcile its state.
    confirms_turn: bool = False

    def __post_init__(self):
        if self.state not in STATES:
            raise ValueError("Invalid backend state")
        if type(self.confirms_turn) is not bool:
            raise ValueError("Invalid original-turn evidence")
        for value in (self.session_id, self.turn_id):
            if value is not None and (type(value) is not str or not value or len(value) > 200):
                raise ValueError("Invalid backend reference")
        if self.reason is not None and (type(self.reason) is not str or
                re.fullmatch(r"[a-z0-9_]{1,100}", self.reason) is None):
            raise ValueError("Reasons must be safe codes")
        if self.usage is not None:
            if (type(self.usage) is not dict or set(self.usage) - {"input_tokens", "output_tokens"}
                    or any(type(v) is not int or v < 0 for v in self.usage.values())):
                raise ValueError("Invalid usage")


class ProtocolRegistry:
    """Explicit trusted registrations; no import-by-name or vendor switches."""

    def __init__(self):
        self._adapters = {}

    def register(self, protocol, version, execution_kind, adapter):
        key = (protocol, version, execution_kind)
        if key in self._adapters:
            raise ValueError("Duplicate protocol registration")
        self._adapters[key] = adapter

    def resolve(self, connection):
        adapter = self._adapters.get((connection.protocol, connection.protocol_version, connection.execution_kind))
        if adapter is None:
            raise ValueError("Unregistered protocol")
        adapter.validate(connection)
        if not set(connection.capabilities) <= set(adapter.capabilities):
            raise ValueError("Unsupported connection capabilities")
        return adapter
