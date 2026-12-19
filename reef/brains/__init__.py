"""Vendor-neutral brain connections and durable member execution.

Trusted embedding applications configure connections, credentials and protocol
adapters here. Member-facing effects use the registered BrainsAdapter.
"""

from pathlib import Path
import re

from .contracts import (BackendCall, BackendResult, BrainConnection, ContextCompactionPolicy,
                        InputBudgetPolicy, ModelRequestPolicy, ModelStepError, ProtocolRegistry)
from ._impl.operator import parser as operator_parser
from ._impl.acp import ACPBackend
from ._impl.anthropic_messages import AnthropicMessagesModel
from ._impl.auth import AuthRequired, CredentialBroker, CredentialLease, RefreshUnknown
from ._impl.calltrace import trace_dir
from ._impl.capability import BrainsAdapter
from ._impl.chat_tools_model import ChatToolsModel
from ._impl.client_model import CodingCliModel, CopilotModel
from ._impl.deepseek_responses import DeepSeekResponsesModel
from ._impl.manager import BrainManager
from ._impl.model import ChatCompletionsBackend
from ._impl.harness import ReefAgentBackend
from ._impl.tool_syntax import unparsed_tool_syntax
from ._impl.codex_cli import CodexCLI
from ._impl.responses_model import OpenAIResponsesModel

_MEMBER_ID = re.compile(r"[0-9a-f]{32}")


def opt_in_member_stores(profile_root, member_id):
    """Locate one member's opt-in call trace and default workspace snapshots.

    Nothing is created. ``call_trace`` is ``trace_dir`` for
    ``<profile>/sessions/<member_id>``. ``workspace_snapshots`` is that
    session's default ``snapshots.git`` directory and ``snapshots.json`` index.
    A missing path means the store was not enabled for this member.
    """
    if type(member_id) is not str or _MEMBER_ID.fullmatch(member_id) is None:
        raise ValueError("A member id is required")
    session = Path(profile_root) / "sessions" / member_id
    return {
        "call_trace": trace_dir(session),
        "workspace_snapshots": (session / "snapshots.git", session / "snapshots.json"),
    }


__all__ = [
    "ACPBackend", "AnthropicMessagesModel", "AuthRequired", "BackendCall", "BackendResult", "BrainConnection",
    "BrainManager", "BrainsAdapter", "ChatCompletionsBackend", "ChatToolsModel", "CodingCliModel", "CopilotModel", "CredentialBroker",
    "CredentialLease", "ContextCompactionPolicy", "InputBudgetPolicy", "ProtocolRegistry", "RefreshUnknown",
    "DeepSeekResponsesModel", "ModelRequestPolicy", "ModelStepError", "CodexCLI", "OpenAIResponsesModel", "ReefAgentBackend",
    "operator_parser", "opt_in_member_stores", "unparsed_tool_syntax",
]
