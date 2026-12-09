"""Canonical route-authentication predicates for Core connections.

Separates the optional OpenAI OAuth subscription route from API-key routes
(including OpenAI API-key connections) and loopback unauthenticated local
routes. Call sites use these predicates instead of duplicating comparisons.
"""


def _provider_and_auth(connection):
    if isinstance(connection, dict):
        return connection.get("provider"), connection.get("auth_method")
    return getattr(connection, "provider", None), getattr(connection, "auth_method", None)


def subscription_route(connection):
    """True when this connection uses the optional OpenAI OAuth subscription route."""
    provider, auth_method = _provider_and_auth(connection)
    return provider == "OpenAI" and auth_method == "oauth"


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
