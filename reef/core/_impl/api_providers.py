"""Built-in model service presets and protocol adapter resolution.

Preset catalog and protocol separation adapted from microsoft/FreeHand
(src/freehand/session.py and src/freehand/connections.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Registration stores a preset row's official HTTPS endpoint (or an explicitly
permitted loopback endpoint for ``auth_method="none"``) and an accepted model
id. ``default_model`` is optional; presets without one require an explicit model
id at registration time. Codex subscriptions use a separate CLI preset.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from reef.brains import (
    AnthropicMessagesModel,
    ChatToolsModel,
    DeepSeekResponsesModel,
    OpenAIResponsesModel,
)
from reef.brains.contracts import valid_model_name
from .routes import CODING_PROVIDERS


_PROVIDER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
_SERVICE_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
_EFFORT = re.compile(r"[a-z]{1,32}")
_DEEPSEEK_EFFORTS = ("none", "low", "high", "max")
_OPENAI_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_PROTOCOLS = frozenset({"deepseek-responses", "openai-responses", "anthropic", "openai-chat"})
_AUTH_METHODS = frozenset({"api_credentials", "none"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class ApiKeyRegistrationError(ValueError):
    """A rejected provider connection registration. ``reason`` is the stable operator code."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class ApiKeyProvider:
    """One model service preset. ``default_model`` and ``models`` are optional."""

    provider: str
    endpoint: str
    default_model: str | None = None
    models: tuple | None = None
    reasoning_efforts: tuple = _DEEPSEEK_EFFORTS
    service_id: str = ""
    protocol: str = ""
    auth_method: str = "api_credentials"
    api_key_env: str = ""
    label: str = ""
    allow_slash: bool = False

    def __post_init__(self):
        if type(self.provider) is not str or _PROVIDER_NAME.fullmatch(self.provider) is None:
            raise ValueError("Invalid API provider name")
        if type(self.auth_method) is not str or self.auth_method not in _AUTH_METHODS:
            raise ValueError("Invalid API authentication method")
        if self.auth_method == "none":
            if not loopback_endpoint(self.endpoint):
                raise ValueError("Unauthenticated local provider must use a loopback endpoint")
        elif not _official_endpoint(self.endpoint):
            raise ValueError("Invalid official API endpoint")
        if self.default_model is not None and not valid_model_name(self.default_model, allow_slash=self.allow_slash):
            raise ValueError("Invalid API model name")
        if self.models is not None:
            if (type(self.models) is not tuple or not self.models or len(set(self.models)) != len(self.models)
                    or (self.default_model is not None and self.default_model not in self.models)
                    or any(not valid_model_name(model, allow_slash=self.allow_slash) for model in self.models)):
                raise ValueError("Invalid API model list")
        if (type(self.reasoning_efforts) is not tuple or not self.reasoning_efforts
                or len(set(self.reasoning_efforts)) != len(self.reasoning_efforts)
                or any(type(effort) is not str or _EFFORT.fullmatch(effort) is None
                       for effort in self.reasoning_efforts)):
            raise ValueError("Invalid API reasoning effort")
        if self.service_id and (type(self.service_id) is not str or _SERVICE_ID.fullmatch(self.service_id) is None):
            raise ValueError("Invalid service identifier")
        if self.protocol and (type(self.protocol) is not str or self.protocol not in _PROTOCOLS):
            raise ValueError("Invalid provider protocol")
        if self.api_key_env and (type(self.api_key_env) is not str or _ENV_NAME.fullmatch(self.api_key_env) is None):
            raise ValueError("Invalid API key variable name")
        if self.auth_method == "none" and self.api_key_env:
            raise ValueError("Unauthenticated local provider cannot name an API key variable")


def _official_endpoint(value):
    if type(value) is not str or not 12 <= len(value) <= 200 or any(char in value for char in " \t\r\n\\#?"):
        return False
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or parts.port not in (None, 443)):
        return False
    return value == "https://" + parts.netloc + parts.path


def loopback_endpoint(value):
    """True when ``value`` is a well-formed loopback HTTP/HTTPS endpoint without credentials."""
    if type(value) is not str or not 12 <= len(value) <= 200 or any(char in value for char in " \t\r\n\\#?"):
        return False
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError:
        return False
    if (parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.hostname.lower() not in _LOOPBACK_HOSTS
            or parts.username or parts.password or parts.query or parts.fragment):
        return False
    if port is not None and not 1 <= port <= 65535:
        return False
    return value == f"{parts.scheme}://{parts.netloc}{parts.path}"


def custom_endpoint_valid(value, auth_method="api_credentials"):
    """Validate an operator-supplied Custom connection endpoint."""
    if auth_method == "none":
        return loopback_endpoint(value)
    if auth_method == "api_credentials":
        return _official_endpoint(value) or loopback_endpoint(value)
    return False


def model_accepted(row, model):
    """True when ``model`` is stored as itself. Never rewrites it to a default."""
    if not valid_model_name(model, allow_slash=getattr(row, "allow_slash", False)):
        return False
    return row.models is None or model in row.models


def effort_accepted(row, effort):
    return type(effort) is str and effort in row.reasoning_efforts


# Built-in provider name to adapter class (backwards-compatible lookup).
# Absence refuses the call rather than silently falling back to another vendor.
_ADAPTERS = {
    "DeepSeek": DeepSeekResponsesModel,
    "Anthropic": AnthropicMessagesModel,
    "OpenAI": OpenAIResponsesModel,
    "DeepSeek-Chat": ChatToolsModel,
    "OpenRouter": ChatToolsModel,
    "Gemini": ChatToolsModel,
    "Kimi": ChatToolsModel,
    "Kimi-CN": ChatToolsModel,
    "Qwen": ChatToolsModel,
    "Qwen-CN": ChatToolsModel,
    "Zai": ChatToolsModel,
    "Zhipu": ChatToolsModel,
    "MiniMax": ChatToolsModel,
    "MiniMax-CN": ChatToolsModel,
    "xAI": ChatToolsModel,
    "Groq": ChatToolsModel,
    "Mistral": ChatToolsModel,
    "Ollama": ChatToolsModel,
    "LMStudio": ChatToolsModel,
}


def api_key_adapter(provider):
    if type(provider) is not str:
        return None
    return _ADAPTERS.get(provider)


def protocol_for(configured, providers=None):
    """Resolve the wire protocol for a saved connection configuration."""
    if type(configured) is not dict:
        return None
    explicit = configured.get("protocol")
    if type(explicit) is str and explicit in _PROTOCOLS:
        return explicit
    provider = configured.get("provider")
    table = API_KEY_PROVIDERS if providers is None else providers
    row = find_provider(provider, table)
    if row is not None and row.protocol:
        return row.protocol
    adapter = api_key_adapter(provider)
    if adapter is DeepSeekResponsesModel:
        return "deepseek-responses"
    if adapter is AnthropicMessagesModel:
        return "anthropic"
    if adapter is OpenAIResponsesModel:
        return "openai-responses"
    if adapter is ChatToolsModel:
        return "openai-chat"
    return None


def build_adapter_factory(protocol, endpoint, *, auth_method="api_credentials"):
    """Construct a model factory bound to a validated protocol, endpoint, and auth method."""
    if protocol == "deepseek-responses":
        if auth_method != "api_credentials" or endpoint != DeepSeekResponsesModel.endpoint:
            raise PermissionError("DeepSeek Responses requires its official API-key route")
        return DeepSeekResponsesModel
    if protocol == "openai-responses":
        if auth_method != "api_credentials":
            raise PermissionError("OpenAI Responses API route requires api_credentials")

        def openai_factory(broker, *, reasoning_effort=None, **extra):
            return OpenAIResponsesModel(
                broker,
                reasoning_effort=reasoning_effort,
                auth_method="api_credentials",
                endpoint=endpoint,
                credential_ref=OpenAIResponsesModel.default_credential_ref,
                **extra,
            )

        openai_factory.endpoint = endpoint
        openai_factory.default_credential_ref = OpenAIResponsesModel.default_credential_ref
        return openai_factory
    if protocol == "anthropic":
        if auth_method != "api_credentials":
            raise PermissionError("Anthropic Messages requires api_credentials")

        def anthropic_factory(broker, *, reasoning_effort=None, **extra):
            del reasoning_effort
            return AnthropicMessagesModel(broker, endpoint=endpoint, **extra)

        anthropic_factory.endpoint = endpoint
        anthropic_factory.default_credential_ref = AnthropicMessagesModel.default_credential_ref
        return anthropic_factory
    if protocol == "openai-chat":
        if auth_method not in _AUTH_METHODS:
            raise PermissionError("Unsupported Chat Completions authentication method")

        def chat_factory(broker, *, reasoning_effort=None, **extra):
            return ChatToolsModel(
                broker,
                endpoint=endpoint,
                auth_method=auth_method,
                reasoning_effort=reasoning_effort,
                **extra,
            )

        chat_factory.endpoint = endpoint
        chat_factory.default_credential_ref = ChatToolsModel.default_credential_ref
        return chat_factory
    return None


def find_provider(name, providers):
    if type(name) is not str or type(providers) is not tuple:
        return None
    found = [row for row in providers if type(row) is ApiKeyProvider and row.provider == name]
    return found[0] if len(found) == 1 else None


def find_service(identifier, providers=None):
    """Look up a preset by case-insensitive ``service_id`` or ``provider`` name."""
    if type(identifier) is not str or not identifier.strip():
        return None
    table = API_KEY_PROVIDERS if providers is None else providers
    if type(table) is not tuple:
        return None
    target = identifier.strip().lower()
    matches = [
        row for row in table
        if type(row) is ApiKeyProvider
        and (row.service_id.lower() == target or row.provider.lower() == target)
    ]
    return matches[0] if len(matches) == 1 else None


def validate_catalog(providers):
    """Accept a trusted catalog. Fixed-endpoint adapters must match their official endpoint."""
    if type(providers) is not tuple or not 1 <= len(providers) <= 64:
        raise ValueError("Invalid API provider table")
    names = []
    service_ids = []
    for row in providers:
        if type(row) is not ApiKeyProvider:
            raise ValueError("Invalid API provider table")
        adapter = api_key_adapter(row.provider)
        fixed_endpoint = getattr(adapter, "endpoint", None) if adapter is not None else None
        if fixed_endpoint is not None and fixed_endpoint != row.endpoint:
            raise ValueError("API provider endpoint does not match its request adapter")
        names.append(row.provider)
        if row.service_id:
            service_ids.append(row.service_id)
    if len(names) != len(set(names)) or len(service_ids) != len(set(service_ids)):
        raise ValueError("Invalid API provider table")
    return providers


def preset_catalog(providers=None, *, copilot=False, coding_clients=(), codex=False):
    """Non-secret preset summary for CLI and desktop service responses."""
    table = API_KEY_PROVIDERS if providers is None else providers
    items = [
        {
            "service_id": row.service_id or row.provider.lower(),
            "provider": row.provider,
            "label": row.label or row.provider,
            "protocol": row.protocol or protocol_for({"provider": row.provider}, table) or "",
            "auth_method": row.auth_method,
            "api_key_env": row.api_key_env,
            "suggested_model": row.default_model,
            "reasoning_efforts": list(row.reasoning_efforts),
        }
        for row in table
        if type(row) is ApiKeyProvider
    ]
    items.append({
        "service_id": "codex",
        "provider": "OpenAI",
        "label": "OpenAI · Codex CLI",
        "protocol": "codex-cli",
        "available": codex,
        "auth_method": "oauth",
        "api_key_env": "",
        "suggested_model": None,
        "reasoning_efforts": list(_OPENAI_EFFORTS),
    })
    for provider, row in CODING_PROVIDERS.items():
        items.append({
            "service_id": row.slug, "provider": provider, "label": row.label,
            "protocol": row.protocol, "auth_method": "oauth", "api_key_env": "",
            "available": provider in coding_clients,
            "suggested_model": row.suggested_model, "reasoning_efforts": [],
        })
    if copilot:
        items.append({
            "service_id": "github-copilot", "provider": "GitHub-Copilot", "label": "GitHub Copilot",
            "protocol": "copilot-sdk", "auth_method": "oauth", "api_key_env": "",
            "suggested_model": "auto", "reasoning_efforts": [],
        })
    items.append({
        "service_id": "custom",
        "provider": "Custom",
        "label": "Custom compatible endpoint",
        "protocol": "openai-chat",
        "auth_method": "api_credentials",
        "api_key_env": "",
        "suggested_model": None,
        "reasoning_efforts": list(_OPENAI_EFFORTS),
    })
    return items


API_KEY_PROVIDERS = validate_catalog((
    ApiKeyProvider(
        "OpenAI", "https://api.openai.com/v1/responses", None,
        reasoning_efforts=_OPENAI_EFFORTS, service_id="openai",
        protocol="openai-responses", api_key_env="OPENAI_API_KEY", label="OpenAI",
    ),
    ApiKeyProvider(
        "Anthropic", "https://api.anthropic.com/v1/messages", "claude-opus-5-5",
        service_id="anthropic", protocol="anthropic",
        api_key_env="ANTHROPIC_API_KEY", label="Anthropic",
    ),
    ApiKeyProvider(
        "DeepSeek", "https://api.deepseek.com/responses", "deepseek-flash",
        service_id="deepseek", protocol="deepseek-responses",
        api_key_env="DEEPSEEK_API_KEY", label="DeepSeek",
    ),
    ApiKeyProvider(
        "DeepSeek-Chat", "https://api.deepseek.com/v1/chat/completions", "deepseek-v4-pro",
        service_id="deepseek-chat", protocol="openai-chat",
        api_key_env="DEEPSEEK_API_KEY", label="DeepSeek (Chat Completions)",
    ),
    ApiKeyProvider(
        "OpenRouter", "https://openrouter.ai/api/v1/chat/completions", "anthropic/claude-opus-5.5",
        service_id="openrouter", protocol="openai-chat",
        api_key_env="OPENROUTER_API_KEY", label="OpenRouter", allow_slash=True,
    ),
    ApiKeyProvider(
        "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-4-neon",
        service_id="gemini", protocol="openai-chat",
        api_key_env="GEMINI_API_KEY", label="Google Gemini",
    ),
    ApiKeyProvider(
        "Kimi", "https://api.moonshot.ai/v1/chat/completions", "kimi-k3.1-pro",
        service_id="kimi", protocol="openai-chat",
        api_key_env="MOONSHOT_API_KEY", label="Moonshot Kimi",
    ),
    ApiKeyProvider(
        "Kimi-CN", "https://api.moonshot.cn/v1/chat/completions", "kimi-k3.1-pro",
        service_id="kimi-cn", protocol="openai-chat",
        api_key_env="MOONSHOT_API_KEY", label="Moonshot Kimi (CN)",
    ),
    ApiKeyProvider(
        "Qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions", "qwen3.8-max",
        service_id="qwen", protocol="openai-chat",
        api_key_env="DASHSCOPE_API_KEY", label="Alibaba Qwen",
    ),
    ApiKeyProvider(
        "Qwen-CN", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "qwen3.8-max",
        service_id="qwen-cn", protocol="openai-chat",
        api_key_env="DASHSCOPE_API_KEY", label="Alibaba Qwen (CN)",
    ),
    ApiKeyProvider(
        "Zai", "https://api.z.ai/api/paas/v4/chat/completions", "glm-5.3",
        service_id="zai", protocol="openai-chat",
        api_key_env="ZAI_API_KEY", label="Z.ai GLM",
    ),
    ApiKeyProvider(
        "Zhipu", "https://open.bigmodel.cn/api/paas/v4/chat/completions", "glm-5.3",
        service_id="zhipu", protocol="openai-chat",
        api_key_env="ZHIPU_API_KEY", label="Zhipu GLM (CN)",
    ),
    ApiKeyProvider(
        "MiniMax", "https://api.minimax.io/v1/chat/completions", "MiniMax-M3",
        service_id="minimax", protocol="openai-chat",
        api_key_env="MINIMAX_API_KEY", label="MiniMax",
    ),
    ApiKeyProvider(
        "MiniMax-CN", "https://api.minimax.cn/v1/chat/completions", "MiniMax-M3",
        service_id="minimax-cn", protocol="openai-chat",
        api_key_env="MINIMAX_API_KEY", label="MiniMax (CN)",
    ),
    ApiKeyProvider(
        "xAI", "https://api.x.ai/v1/chat/completions", "grok-4.7",
        service_id="xai", protocol="openai-chat",
        api_key_env="XAI_API_KEY", label="xAI",
    ),
    ApiKeyProvider(
        "Groq", "https://api.groq.com/openai/v1/chat/completions", "openai/gpt-oss-120b",
        service_id="groq", protocol="openai-chat",
        api_key_env="GROQ_API_KEY", label="Groq", allow_slash=True,
    ),
    ApiKeyProvider(
        "Mistral", "https://api.mistral.ai/v1/chat/completions", "mistral-large-4",
        service_id="mistral", protocol="openai-chat",
        api_key_env="MISTRAL_API_KEY", label="Mistral",
    ),
    ApiKeyProvider(
        "Ollama", "http://localhost:11434/v1/chat/completions", None,
        service_id="ollama", protocol="openai-chat",
        auth_method="none", api_key_env="", label="Ollama (local)", allow_slash=True,
    ),
    ApiKeyProvider(
        "LMStudio", "http://localhost:1234/v1/chat/completions", None,
        service_id="lmstudio", protocol="openai-chat",
        auth_method="none", api_key_env="", label="LM Studio (local)", allow_slash=True,
    ),
))
