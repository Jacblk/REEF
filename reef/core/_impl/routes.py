"""One definition of the ChatGPT subscription route.

API-key providers stay in the API-key table. This predicate is only the
OpenAI OAuth route that the subscription ledger, quota checks, and ChatGPT
error mapping apply to. Call sites must use it so a later admission change
cannot leave a copy of the comparison behind.
"""


def _provider_and_auth(connection):
    if isinstance(connection, dict):
        return connection.get("provider"), connection.get("auth_method")
    return getattr(connection, "provider", None), getattr(connection, "auth_method", None)


def subscription_route(connection):
    """True when this connection is the ChatGPT subscription route."""
    provider, auth_method = _provider_and_auth(connection)
    return provider == "OpenAI" and auth_method == "oauth"


def api_key_route(connection):
    """True when this connection authenticates with a provider API key.

    OpenAI OAuth is not an API-key route. Callers still check that a key is
    installed; this predicate does not read credentials.
    """
    provider, auth_method = _provider_and_auth(connection)
    return auth_method == "api_credentials" and type(provider) is str and bool(provider)
