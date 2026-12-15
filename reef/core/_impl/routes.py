"""Canonical route-authentication predicates for Core connections.

Separates supported OAuth subscription routes from API-key routes
(including OpenAI API-key connections) and loopback unauthenticated local
routes. Call sites use these predicates instead of duplicating comparisons.
"""


COPILOT = "GitHub-Copilot"
SUBSCRIPTION_PROVIDERS = {"OpenAI": "openai", COPILOT: "github-copilot"}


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

    OpenAI OAuth is not an API-key route. Callers still check that a key is
    installed; this predicate does not read credentials.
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
