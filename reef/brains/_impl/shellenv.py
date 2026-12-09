"""Subprocess environment filtering policy.

Adapted from microsoft/FreeHand (src/freehand/runtime/shellenv.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Hardened for REEF:
- Defaults to least-privilege ``inherit="core"`` and drops secret-like variable
  names (``*KEY*``, ``*SECRET*``, ``*TOKEN*``, ``*PASSWORD*``, ``*CREDENTIAL*``)
  unless explicitly overridden by a caller policy.
- This filter reduces accidental credential leakage; it is not an OS sandbox.
"""

from __future__ import annotations

import fnmatch
from typing import Any, Mapping


CORE_ENV = frozenset({
    "HOME", "LANG", "LC_ALL", "LC_CTYPE", "LOGNAME", "PATH",
    "SHELL", "TERM", "TMPDIR", "USER", "TZ",
})
DEFAULT_ENV_EXCLUDES = ("*KEY*", "*SECRET*", "*TOKEN*", "*PASSWORD*", "*CREDENTIAL*")
VALID_INHERIT_MODES = frozenset({"none", "core", "all"})


def filter_env(
    env: Mapping[str, str],
    policy: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Filter *env* for a child process according to *policy*.

    Supported policy keys:
    - ``inherit``: ``"core"`` (default), ``"none"``, or ``"all"``.
    - ``ignore_default_excludes``: ``False`` (default) or ``True``.
    - ``exclude``: list of case-insensitive glob patterns to drop.
    - ``include_only``: optional list of case-insensitive glob patterns to keep.
    - ``set``: mapping of explicit key/value overrides applied after filtering.
    """
    cfg: Mapping[str, Any] = policy if policy is not None else {}
    if not isinstance(cfg, Mapping):
        raise ValueError("Environment policy must be a mapping")

    inherit = str(cfg.get("inherit", "core")).lower()
    if inherit not in VALID_INHERIT_MODES:
        raise ValueError(f"Unsupported inherit mode: {inherit!r}")

    if inherit == "none":
        out: dict[str, str] = {}
    elif inherit == "core":
        out = {k: str(v) for k, v in env.items() if k in CORE_ENV}
    else:
        out = {k: str(v) for k, v in env.items()}

    ignore_defaults = bool(cfg.get("ignore_default_excludes", False))
    excludes: list[str] = [] if ignore_defaults else list(DEFAULT_ENV_EXCLUDES)
    raw_excludes = cfg.get("exclude")
    if raw_excludes is not None:
        if not isinstance(raw_excludes, (list, tuple)):
            raise ValueError("Policy 'exclude' must be a list of patterns")
        excludes.extend(str(p) for p in raw_excludes if isinstance(p, str) and p)
    if excludes:
        patterns = [p.upper() for p in excludes]
        out = {
            k: v for k, v in out.items()
            if not any(fnmatch.fnmatchcase(k.upper(), pat) for pat in patterns)
        }

    raw_only = cfg.get("include_only")
    if raw_only is not None:
        if not isinstance(raw_only, (list, tuple)):
            raise ValueError("Policy 'include_only' must be a list of patterns")
        only = [p.upper() for p in raw_only if isinstance(p, str) and p]
        if only:
            out = {
                k: v for k, v in out.items()
                if any(fnmatch.fnmatchcase(k.upper(), pat) for pat in only)
            }

    raw_set = cfg.get("set")
    if raw_set is not None:
        if not isinstance(raw_set, Mapping):
            raise ValueError("Policy 'set' must be a mapping")
        for key, value in raw_set.items():
            if not isinstance(key, str) or not key:
                raise ValueError("Environment variable names in 'set' must be non-empty strings")
            if value is not None:
                out[key] = str(value)

    return out
