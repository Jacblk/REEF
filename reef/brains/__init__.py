"""Vendor-neutral brain connections and durable member execution.

Trusted embedding applications configure connections, credentials and protocol
adapters here. Member-facing effects use the registered BrainsAdapter.
"""

from .contracts import BackendCall, BackendResult, BrainConnection, ProtocolRegistry
from ._impl.acp import ACPBackend
from ._impl.auth import AuthRequired, CredentialBroker, CredentialLease, RefreshUnknown
from ._impl.capability import BrainsAdapter
from ._impl.codex import AppServerError, AppServerUnavailable, CodexAppServer
from ._impl.codex_backend import CodexAppServerBackend
from ._impl.manager import BrainManager
from ._impl.model import ChatCompletionsBackend

__all__ = [
    "ACPBackend", "AuthRequired", "BackendCall", "BackendResult", "BrainConnection",
    "BrainManager", "BrainsAdapter", "ChatCompletionsBackend", "CredentialBroker",
    "AppServerError", "AppServerUnavailable", "CodexAppServer", "CodexAppServerBackend",
    "CredentialLease", "ProtocolRegistry", "RefreshUnknown",
]
