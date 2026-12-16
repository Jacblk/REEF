"""Canonical route-authentication predicates for Core connections.

Separates supported subscription routes from API-key routes
(including OpenAI API-key connections) and loopback unauthenticated local
routes. Call sites use these predicates instead of duplicating comparisons.
"""

from typing import NamedTuple


class CodingProvider(NamedTuple):
    slug: str
    command: str
    label: str
    suggested_model: str

    @property
    def protocol(self):
        return self.slug + "-cli"


COPILOT = "GitHub-Copilot"
GROK = "Grok"
KIMI_CODE = "Kimi-Code"
CODING_PROVIDERS = {
    GROK: CodingProvider("grok", "grok", "Grok Build", "grok-4.7"),
    KIMI_CODE: CodingProvider("kimi-code", "kimi", "Kimi Code", "kimi-for-coding"),
}
SUBSCRIPTION_PROVIDERS = {"OpenAI": "codex", COPILOT: "github-copilot",
                          **{name: row.slug for name, row in CODING_PROVIDERS.items()}}


def matches_subscription(connection, binding):
    """An account must belong to the provider of the selected subscription."""
    provider, auth_method = _provider_and_auth(connection)
    prefix = SUBSCRIPTION_PROVIDERS.get(provider)
    reference = binding.get("account_ref")
    return (auth_method == "oauth" and prefix is not None and type(reference) is str
            and reference.startswith(prefix + ":"))


def _provider_and_auth(connection):
    if isinstance(connection, dict):
        return connection.get("provider"), connection.get("auth_method")
    return getattr(connection, "provider", None), getattr(connection, "auth_method", None)


def subscription_route(connection):
    """True when this connection uses the subscription account configured for its provider."""
    provider, auth_method = _provider_and_auth(connection)
    return type(provider) is str and provider in SUBSCRIPTION_PROVIDERS and auth_method == "oauth"


def api_key_route(connection):
    """True when this connection authenticates with a provider API key.

    Callers check key availability separately. This predicate reads only the
    connection descriptor.
    """
    provider, auth_method = _provider_and_auth(connection)
    return auth_method == "api_credentials" and type(provider) is str and bool(provider)


def local_no_auth_route(connection):
    """True when this connection targets a loopback local service with ``auth_method='none'``."""
    provider, auth_method = _provider_and_auth(connection)
    return auth_method == "none" and type(provider) is str and bool(provider)


def direct_route(connection):
    """True for non-subscription direct routes (API-key or local loopback no-auth)."""
    return api_key_route(connection) or local_no_auth_route(connection)


def matches_grant(connection, grant, binding):
    """Match a pinned brain connection to the original execution owner."""
    if direct_route(connection):
        return (grant.get("admission") == "api_key" and not grant["account_ref"]
                and grant.get("connection_id") == connection.connection_id)
    return (grant.get("admission") is None and subscription_route(connection)
            and binding is not None and binding["state"] == "bound"
            and matches_subscription(connection, binding)
            and binding["account_ref"] == grant["account_ref"]
            and binding["account_id"] == grant["route_id"]
            and binding["version"] == grant["binding_version"])
