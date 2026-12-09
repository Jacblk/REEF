"""Vendor-neutral brain connections and durable member execution.

Trusted embedding applications configure connections, credentials and protocol
adapters here. Member-facing effects use the registered BrainsAdapter.
"""

from .contracts import (BackendCall, BackendResult, BrainConnection, ContextCompactionPolicy,
                        InputBudgetPolicy, ModelStepError, ProtocolRegistry)
from ._impl.acp import ACPBackend
from ._impl.anthropic_messages import AnthropicMessagesModel
from ._impl.auth import AuthRequired, CredentialBroker, CredentialLease, RefreshUnknown
from ._impl.capability import BrainsAdapter
from ._impl.chat_tools_model import ChatToolsModel
from ._impl.codex import AppServerError, AppServerUnavailable, CodexAppServer
from ._impl.codex_backend import CodexAppServerBackend
from ._impl.deepseek_responses import DeepSeekResponsesModel
from ._impl.manager import BrainManager
from ._impl.model import ChatCompletionsBackend
from ._impl.harness import ReefAgentBackend
from ._impl.openai_oauth import OpenAIPlanOAuth
from ._impl.responses_model import OpenAIResponsesModel

__all__ = [
    "ACPBackend", "AnthropicMessagesModel", "AuthRequired", "BackendCall", "BackendResult", "BrainConnection",
    "BrainManager", "BrainsAdapter", "ChatCompletionsBackend", "ChatToolsModel", "CredentialBroker",
    "AppServerError", "AppServerUnavailable", "CodexAppServer", "CodexAppServerBackend",
    "CredentialLease", "ContextCompactionPolicy", "InputBudgetPolicy", "ProtocolRegistry", "RefreshUnknown",
    "DeepSeekResponsesModel", "ModelStepError", "OpenAIPlanOAuth", "OpenAIResponsesModel", "ReefAgentBackend",
]
