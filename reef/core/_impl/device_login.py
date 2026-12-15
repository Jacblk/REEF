"""Only fixed, local-client device sign-in destinations can reach the desktop."""

import re

from reef.brains import AuthRequired
from .routes import GROK, KIMI_CODE


_SITES = {
    GROK: {"https://accounts.x.ai/oauth2/device", "https://accounts.x.ai/device",
           "https://auth.x.ai/device", "https://auth.x.ai/oauth2/device"},
    KIMI_CODE: {f"https://www.kimi.{region}/code/{path}" for region in ("com", "ai")
                for path in ("authorize_device", "authorize")},
}


def challenge(provider, url, code):
    """Expose only the provider's fixed page and the one-time user code."""
    if (type(url) is not str or type(code) is not str or not re.fullmatch(r"[A-Z0-9]{3,8}-?[A-Z0-9]{3,8}", code)
            or not url.isascii() or not url.isprintable()):
        raise AuthRequired("coding_cli_invalid_challenge")
    page = url.partition("?")[0]
    if page not in _SITES[provider] or url not in (page, page + "?user_code=" + code):
        raise AuthRequired("coding_cli_invalid_challenge")
    return page, code
