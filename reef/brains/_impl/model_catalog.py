"""Read a Models API on the same origin as a configured inference adapter."""

import json
from urllib.parse import urlsplit

from .auth import AuthRequired, RefreshUnknown
from .model import _check_direct_status, _invalid_number, _json_object
from .responses_stream import _contains_secret
from reef.brains.contracts import ModelStepError, valid_api_endpoint


def catalog(adapter, *, authenticated=True, anthropic_version=None):
    suffix = adapter.catalog_suffix
    endpoint = urlsplit(adapter.endpoint)
    if not valid_api_endpoint(adapter.endpoint, loopback_only=not authenticated) or not endpoint.path.endswith(suffix):
        raise ModelStepError("model_catalog_unsupported")
    endpoint = endpoint._replace(path=endpoint.path.removesuffix(suffix) + "/models")
    headers = {"Accept": "application/json"}
    token = None
    if authenticated:
        token = adapter.broker.acquire(adapter.credential_ref, "api_credentials").access_token
        if anthropic_version:
            headers.update({"x-api-key": token, "anthropic-version": anthropic_version})
        else:
            headers["Authorization"] = "Bearer " + token
    try:
        status, data = adapter.transport(endpoint, None, headers,
            {"timeout_seconds": 25, "max_response_bytes": 1048576}, lambda *args: True, {}, method="GET")
        _check_direct_status(status, data)
        value = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
        if token and _contains_secret(value, token):
            raise ModelStepError("model_catalog_credential_rejected")
        if type(value) is not dict or type(value.get("data")) is not list:
            raise ValueError("Invalid catalog")
        result = {}
        for row in value["data"]:
            slug = row.get("id") if type(row) is dict else None
            if type(slug) is not str or not slug.isprintable() or not 1 <= len(slug) <= 256:
                raise ValueError("Invalid model identifier")
            result[slug] = {"slug": slug, "display_name": slug}
        return list(result.values())
    except (AuthRequired, RefreshUnknown, ModelStepError):
        raise
    except Exception:
        raise ModelStepError("model_catalog_unavailable") from None
