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
from reef.brains.contracts import valid_api_endpoint, valid_model_name
from .routes import CODING_PROVIDERS


_PROVIDER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
_SERVICE_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
_EFFORT = re.compile(r"[a-z]{1,32}")
_DEEPSEEK_EFFORTS = ("none", "low", "high", "max")
_OPENAI_EFFORTS = ChatToolsModel.reasoning_efforts
_OPTIONAL_EFFORT = {"openai-chat": ChatToolsModel.reasoning_efforts,
                    "anthropic": AnthropicMessagesModel.reasoning_efforts}
_PROTOCOLS = {
    "deepseek-responses": DeepSeekResponsesModel,
    "openai-responses": OpenAIResponsesModel,
    "anthropic": AnthropicMessagesModel,
    "openai-chat": ChatToolsModel,
}
_AUTH_METHODS = frozenset({"api_credentials", "none"})


class ApiKeyRegistrationError(ValueError):
    """A rejected provider connection registration. ``reason`` is the stable operator code."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


class ConnectionConflict(PermissionError):
    """The owner requested different settings for an immutable connection."""

    reason = "connection_configuration_conflict"

    def __init__(self, saved, providers=None):
        super().__init__("An existing provider configuration cannot be replaced")
        self.saved = {**saved, "allow_env": saved.get("allow_env", False)}
        if saved["auth_method"] != "oauth":
            self.saved["protocol"] = protocol_for(saved, providers)


@dataclass(frozen=True)
class ApiKeyProvider:
    """One model service preset. ``default_model`` and ``models`` are optional."""

    provider: str
    endpoint: str
    default_model: str | None = None
    models: tuple | None = None
    reasoning_efforts: tuple = _OPENAI_EFFORTS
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
    return valid_api_endpoint(value, https_only=True)


def loopback_endpoint(value):
    return valid_api_endpoint(value, loopback_only=True)


def model_accepted(row, model):
    """True when ``model`` is stored as itself. Never rewrites it to a default."""
    if not valid_model_name(model, allow_slash=getattr(row, "allow_slash", False)):
        return False
    return row.models is None or model in row.models


def effort_choices(protocol, row=None):
    """Only advertise encodings shared by the preset and its request adapter."""
    values = _OPTIONAL_EFFORT.get(protocol, _DEEPSEEK_EFFORTS if protocol == "deepseek-responses" else _OPENAI_EFFORTS)
    return tuple(value for value in values if row is None or value in row.reasoning_efforts)


def configure_effort(configured, providers, effort):
    protocol = protocol_for(configured, providers)
    if protocol in _OPTIONAL_EFFORT:
        if effort is None:
            return
        configured["effort_mode"] = "explicit"
    configured["reasoning_effort"] = "max" if effort is None else effort


def effective_effort(configured, protocol):
    # Earlier Chat and Messages profiles stored a default even though it
    # never reached the provider. Preserve that wire behavior on upgrade.
    if protocol in _OPTIONAL_EFFORT and "effort_mode" not in configured:
        return None
    return configured.get("reasoning_effort")


def api_key_adapter(provider):
    row = find_provider(provider, API_KEY_PROVIDERS)
    return _PROTOCOLS.get(row.protocol) if row else None


def protocol_for(configured, providers=None):
    """A stored protocol may never override a preset or a subscription."""
    if type(configured) is not dict or configured.get("auth_method") == "oauth":
        return None
    explicit = configured.get("protocol")
    provider = configured.get("provider")
    if provider == "Custom":
        return explicit if type(explicit) is str and explicit in _PROTOCOLS and explicit != "deepseek-responses" else None
    row = find_provider(provider, API_KEY_PROVIDERS if providers is None else providers)
    if row is None or not row.protocol or explicit not in (None, row.protocol):
        return None
    return row.protocol


def default_output_tokens(protocol):
    return getattr(_PROTOCOLS.get(protocol), "default_output_tokens", None)


def catalog_supported(protocol, endpoint):
    """Discovery requires an implemented catalog on this exact inference origin."""
    adapter = _PROTOCOLS.get(protocol)
    suffix = getattr(adapter, "catalog_suffix", None)
    return (callable(getattr(adapter, "catalog", None)) and bool(suffix)
            and urlsplit(endpoint).path.endswith(suffix))


def _validate_transport(protocol, endpoint, auth):
    if (type(auth) is not str or auth not in _AUTH_METHODS
            or auth == "none" and protocol != "openai-chat"):
        raise ApiKeyRegistrationError("invalid_api_auth", "Unsupported API authentication method")
    if (protocol == "deepseek-responses" and endpoint != DeepSeekResponsesModel.endpoint
            or not valid_api_endpoint(endpoint, loopback_only=auth == "none", https_only=protocol == "openai-responses")):
        raise ApiKeyRegistrationError("invalid_api_endpoint", "Invalid API endpoint for this protocol")


def validate_api_route(configured, providers):
    """Check the same direct route before saving it and whenever it is selected."""
    provider = configured.get("provider")
    row = find_provider(provider, providers)
    protocol = protocol_for(configured, providers)
    if protocol is None:
        raise ApiKeyRegistrationError("invalid_api_protocol", "No matching API protocol")
    auth, endpoint = configured.get("auth_method"), configured.get("endpoint")
    _validate_transport(protocol, endpoint, auth)
    if (row and auth != row.auth_method
            or configured.get("allow_env") and (row is None or not row.api_key_env or auth == "none")):
        raise ApiKeyRegistrationError("invalid_api_auth", "Unsupported API authentication method")
    if row and endpoint != row.endpoint:
        raise ApiKeyRegistrationError("invalid_api_endpoint", "Preset endpoint cannot be overridden")
    model = configured.get("model")
    if (not valid_model_name(model, allow_slash=protocol != "deepseek-responses")
            or row and not model_accepted(row, model)):
        raise ApiKeyRegistrationError("invalid_api_model", "Invalid API model name")
    effort = configured.get("reasoning_effort")
    explicit = "effort_mode" in configured
    if explicit and (protocol not in _OPTIONAL_EFFORT or configured["effort_mode"] != "explicit"):
        raise ApiKeyRegistrationError("invalid_api_reasoning_effort", "Invalid API reasoning mode")
    if protocol in _OPTIONAL_EFFORT and not explicit:
        if effort is None or (protocol == "anthropic" and effort == "none"):
            return protocol
    if type(effort) is not str or effort not in effort_choices(protocol, row):
        raise ApiKeyRegistrationError("invalid_api_reasoning_effort", "Invalid API reasoning effort")
    return protocol


def build_adapter_factory(protocol, endpoint, *, auth_method="api_credentials"):
    """Bind only the selected adapter to the prevalidated transport and credential."""
    adapter = _PROTOCOLS.get(protocol)
    if adapter is None:
        return None
    try:
        _validate_transport(protocol, endpoint, auth_method)
    except ApiKeyRegistrationError as error:
        raise PermissionError(error.reason) from None
    if adapter is DeepSeekResponsesModel:
        return adapter

    options = {"endpoint": endpoint}
    if adapter is not AnthropicMessagesModel:
        options["auth_method"] = auth_method
    if adapter is OpenAIResponsesModel:
        options["credential_ref"] = adapter.default_credential_ref

    def factory(broker, *, reasoning_effort=None, **extra):
        return adapter(broker, reasoning_effort=reasoning_effort, **options, **extra)

    factory.endpoint = endpoint
    factory.default_credential_ref = adapter.default_credential_ref
    if protocol in _OPTIONAL_EFFORT:
        factory.allowed_efforts = (*_OPTIONAL_EFFORT[protocol], None)
    elif adapter is OpenAIResponsesModel:
        factory.allowed_efforts = _OPENAI_EFFORTS
    return factory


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
        adapter = {"OpenAI": OpenAIResponsesModel, "DeepSeek": DeepSeekResponsesModel,
                   "Anthropic": AnthropicMessagesModel}.get(row.provider)
        fixed_endpoint = getattr(adapter, "endpoint", None) if adapter is not None else None
        if fixed_endpoint is not None and (fixed_endpoint != row.endpoint or _PROTOCOLS.get(row.protocol) != adapter):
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
            "catalog_supported": catalog_supported(row.protocol, row.endpoint),
            "api_key_env": row.api_key_env,
            "suggested_model": row.default_model,
            "reasoning_efforts": list(effort_choices(row.protocol, row)),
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
        "reasoning_efforts": list(effort_choices("openai-chat")),
        "efforts_by_protocol": {name: list(effort_choices(name)) for name in
                                ("openai-chat", "anthropic", "openai-responses")},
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
        service_id="anthropic", protocol="anthropic", reasoning_efforts=AnthropicMessagesModel.reasoning_efforts,
        api_key_env="ANTHROPIC_API_KEY", label="Anthropic",
    ),
    ApiKeyProvider(
        "DeepSeek", "https://api.deepseek.com/responses", "deepseek-flash",
        reasoning_efforts=_DEEPSEEK_EFFORTS,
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
