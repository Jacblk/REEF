"""Built-in API-key providers.

Add a vendor as a row in ``API_KEY_PROVIDERS``. Registration stores that row's
official endpoint and a model id the row accepts. It does not add a ``register_*``
function per vendor. OpenAI OAuth is not a row in this table.

A row can name a request adapter. DeepSeek uses the existing Responses adapter.
The built-in model-access object constructs that adapter and reports its
endpoint. A row with no adapter can still be registered and loaded. Model
access then refuses the connection instead of borrowing another vendor's client.
"""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from reef.brains import AnthropicMessagesModel, DeepSeekResponsesModel


_MODEL_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,200}")
_PROVIDER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
_EFFORT = re.compile(r"[a-z]{1,32}")
_DEEPSEEK_EFFORTS = ("none", "low", "high", "max")


class ApiKeyRegistrationError(ValueError):
    """A rejected API-key registration. ``reason`` is the stable operator code."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class ApiKeyProvider:
    """One official API-key route. ``models`` None accepts any well-formed id."""

    provider: str
    endpoint: str
    default_model: str
    models: tuple | None = None
    reasoning_efforts: tuple = _DEEPSEEK_EFFORTS

    def __post_init__(self):
        if type(self.provider) is not str or _PROVIDER_NAME.fullmatch(self.provider) is None:
            raise ValueError("Invalid API provider name")
        if not _official_endpoint(self.endpoint):
            raise ValueError("Invalid official API endpoint")
        if not _well_formed_model(self.default_model):
            raise ValueError("Invalid API model name")
        if self.models is not None:
            if (type(self.models) is not tuple or not self.models or len(set(self.models)) != len(self.models)
                    or self.default_model not in self.models
                    or any(not _well_formed_model(model) for model in self.models)):
                raise ValueError("Invalid API model list")
        if (type(self.reasoning_efforts) is not tuple or not self.reasoning_efforts
                or len(set(self.reasoning_efforts)) != len(self.reasoning_efforts)
                or any(type(effort) is not str or _EFFORT.fullmatch(effort) is None
                       for effort in self.reasoning_efforts)):
            raise ValueError("Invalid API reasoning effort")


def _well_formed_model(model):
    return type(model) is str and _MODEL_NAME.fullmatch(model) is not None


def _official_endpoint(value):
    if type(value) is not str or not 12 <= len(value) <= 200 or any(char in value for char in " \t\r\n\\#?"):
        return False
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or parts.port not in (None, 443)):
        return False
    return value == "https://" + parts.netloc + parts.path


def model_accepted(row, model):
    """True when ``model`` is stored as itself. Never rewrites it to the default."""
    if not _well_formed_model(model):
        return False
    return row.models is None or model in row.models


def effort_accepted(row, effort):
    return type(effort) is str and effort in row.reasoning_efforts


# Provider name to the client that speaks that vendor's protocol.
# Absence refuses the call. It does not select DeepSeek.
_ADAPTERS = {
    "DeepSeek": DeepSeekResponsesModel,
    "Anthropic": AnthropicMessagesModel,
}


def api_key_adapter(provider):
    if type(provider) is not str:
        return None
    return _ADAPTERS.get(provider)


def find_provider(name, providers):
    if type(name) is not str or type(providers) is not tuple:
        return None
    found = [row for row in providers if type(row) is ApiKeyProvider and row.provider == name]
    return found[0] if len(found) == 1 else None


def validate_catalog(providers):
    """Accept a trusted catalog. A request adapter must use its own official endpoint."""
    if type(providers) is not tuple or not 1 <= len(providers) <= 32:
        raise ValueError("Invalid API provider table")
    names = []
    for row in providers:
        if type(row) is not ApiKeyProvider:
            raise ValueError("Invalid API provider table")
        adapter = api_key_adapter(row.provider)
        if adapter is not None and adapter.endpoint != row.endpoint:
            raise ValueError("API provider endpoint does not match its request adapter")
        names.append(row.provider)
    if len(names) != len(set(names)):
        raise ValueError("Invalid API provider table")
    return providers


API_KEY_PROVIDERS = validate_catalog((
    ApiKeyProvider("DeepSeek", "https://api.deepseek.com/responses", "deepseek-flash"),
    ApiKeyProvider("Anthropic", "https://api.anthropic.com/v1/messages", "claude-opus-5-5"),
))
