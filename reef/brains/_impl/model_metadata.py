"""Advisory model capability, effort-level, and per-token pricing metadata.

Adapted from microsoft/FreeHand (src/freehand/modelmetadata.py and
src/freehand/runtime/agent.py), MIT License, Copyright (c) Microsoft Corporation.
See THIRD_PARTY_NOTICES.md.

Scope for REEF:
- Built-in limits and pricing tables are advisory estimates for UI display and
  turn meters; they never establish provider admission or spending caps.
- Standard library only; supports optional strict-JSON loading of an external
  synced catalog file without bundling a multi-megabyte data blob in ``reef/``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import stat
from typing import Any, Mapping
import urllib.parse

from reef._foundation import safe_directory


LIMITS = ("context_window", "max_output_tokens")
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_CATALOG_BYTES = 16 * 1024 * 1024

HOST_PROVIDERS = (
    ("api.openai.com", "openai"),
    ("chatgpt.com", "openai"),
    ("api.anthropic.com", "anthropic"),
    ("api.deepseek.com", "deepseek"),
    ("generativelanguage.googleapis.com", "google"),
    ("api.x.ai", "xai"),
    ("api.groq.com", "groq"),
    ("api.mistral.ai", "mistral"),
    ("amazonaws.com", "amazon-bedrock"),
    ("openai.azure.com", "azure"),
    ("services.ai.azure.com", "azure-cognitive-services"),
    ("services.ai.azure.com", "azure"),
    ("aiplatform.googleapis.com", "google-vertex"),
    ("aiplatform.googleapis.com", "google-vertex-anthropic"),
)

LONG_CONTEXT_ABOVE = 272_000


def _per_million(inp: float, cached: float, write: float, out: float) -> dict[str, float]:
    return {
        "input": inp / 1e6,
        "cached_input": cached / 1e6,
        "cache_write": write / 1e6,
        "output": out / 1e6,
    }


# Advisory USD-per-token rates adapted from microsoft/FreeHand (snapshot Oct 2026).
# Unknown models return None rather than a guessed cost.
PRICING: dict[str, dict[str, Any]] = {
    "gpt-6.2-astra": {**_per_million(8, 0.40, 10, 40), "long": _per_million(16, 0.80, 20, 60)},
    "gpt-6.2-sol": {**_per_million(2, 0.10, 2.50, 10), "long": _per_million(4, 0.20, 5, 15)},
    "gpt-6.1-sol": {**_per_million(2, 0.10, 2.50, 10), "long": _per_million(4, 0.20, 5, 15)},
    "gpt-6.1-terra": {**_per_million(1, 0.05, 1.25, 5), "long": _per_million(2, 0.10, 2.50, 7.50)},
    "gpt-6-astra": {**_per_million(10, 1, 12.50, 50), "long": _per_million(20, 2, 25, 75)},
    "gpt-6-sol": {**_per_million(2, 0.20, 2.50, 10), "long": _per_million(4, 0.40, 5, 15)},
    "gpt-6-luna": {**_per_million(0.10, 0.01, 0.125, 0.50), "long": _per_million(0.20, 0.02, 0.25, 0.75)},
    "gpt-5.6-sol": {**_per_million(4, 0.40, 5, 20), "long": _per_million(8, 0.80, 10, 30)},
    "gpt-5.6-terra": {**_per_million(2, 0.20, 2.50, 12), "long": _per_million(4, 0.40, 5, 18)},
    "gpt-5.6-luna": {**_per_million(0.20, 0.02, 0.25, 1.20), "long": _per_million(0.40, 0.04, 0.50, 1.80)},
    "claude-fable-5-2": _per_million(8, 0.20, 10, 40),
    "claude-fable-5-1": _per_million(10, 0.25, 12.50, 50),
    "claude-fable-5": _per_million(10, 1, 12.50, 50),
    "claude-opus-5-5": _per_million(4, 0.20, 5, 20),
    "claude-opus-5": _per_million(5, 0.50, 6.25, 25),
    "claude-opus-4-8": _per_million(5, 0.50, 6.25, 25),
    "claude-opus-4-7": _per_million(5, 0.50, 6.25, 25),
    "claude-opus-4-6": _per_million(5, 0.50, 6.25, 25),
    "claude-sonnet-4-6": _per_million(3, 0.30, 3.75, 15),
    "claude-sonnet-5-5": _per_million(2, 0.20, 2.50, 10),
    "claude-sonnet-5": _per_million(2, 0.20, 2.50, 10),
    "claude-haiku-5-5": {
        **_per_million(0.10, 0.01, 0.125, 0.50),
        "long": _per_million(0.50, 0.05, 0.625, 2.50),
        "long_above": 100_000,
    },
    "claude-haiku-4-5": _per_million(1, 0.10, 1.25, 5),
    "claude-sonnet-4-5": _per_million(3, 0.30, 3.75, 15),
    "claude-opus-4-5": _per_million(5, 0.50, 6.25, 25),
    "gemini-4-neon": _per_million(3.00, 0.15, 3.00, 15.00),
    "gemini-4-hydrogen": _per_million(1.50, 0.075, 1.50, 7.50),
    "gemini-4-carbon": _per_million(2.00, 0.10, 2.00, 10.00),
    "gemini-4-argon": _per_million(2.00, 0.10, 2.00, 10.00),
    "gemini-2.5-pro": {
        **_per_million(1.25, 0.125, 1.25, 10),
        "long": _per_million(2.50, 0.25, 2.50, 15),
        "long_above": 200_000,
    },
    "gemini-2.5-flash": _per_million(0.30, 0.03, 0.30, 2.50),
    "gemini-2.5-flash-lite": _per_million(0.10, 0.01, 0.10, 0.40),
    "deepseek-v4-pro": _per_million(0.66, 0.022, 0.66, 1.98),
    "deepseek-v4.1-flash": _per_million(0.15, 0.003, 0.15, 0.60),
    "deepseek-v4-flash": _per_million(0.15, 0.003, 0.15, 0.60),
    "deepseek-chat": _per_million(0.28, 0.028, 0.28, 0.42),
    "deepseek-reasoner": _per_million(0.28, 0.028, 0.28, 0.42),
    "kimi-k3.1-pro": _per_million(2.00, 0.20, 2.00, 10.00),
    "kimi-k3": _per_million(2.00, 0.20, 3.00, 10.00),
    "kimi-k2.7-code": _per_million(0.60, 0.10, 0.60, 3.50),
    "kimi-k2.6": _per_million(0.60, 0.10, 0.60, 3.00),
    "qwen3.8-max": _per_million(2.00, 0.25, 2.50, 6.00),
    "qwen3.8-flash": _per_million(0.15, 0.016, 0.20, 0.47),
    "glm-5.3": _per_million(1.40, 0.26, 1.40, 4.40),
    "glm-5": _per_million(1.00, 0.20, 1.00, 3.20),
    "glm-4.7": _per_million(0.60, 0.11, 0.60, 2.20),
    "minimax-m3": {
        **_per_million(0.30, 0.06, 0.30, 1.20),
        "long": _per_million(0.60, 0.12, 0.60, 2.40),
        "long_above": 512_000,
    },
    "minimax-m3.1-flash": _per_million(0.15, 0.015, 0.15, 0.60),
    "mistral-large-4": _per_million(0.70, 0.07, 0.70, 2.10),
    "gpt-oss-120b": _per_million(0.15, 0.075, 0.15, 0.60),
    "grok-4.7": {
        **_per_million(2.00, 0.50, 2.00, 6.00),
        "long": _per_million(4.00, 1.00, 4.00, 12.00),
        "long_above": 200_000,
    },
    "grok-4": _per_million(3.00, 0.75, 3.00, 15.00),
}


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def base_model(model: Any) -> str:
    """Strip gateway/provider prefixes and version suffixes to match built-in tables."""
    name = str(model or "").split("@", 1)[0]
    slug = name.rsplit("/", 1)[-1].split(":", 1)[0]
    low = slug.lower()
    if low in PRICING:
        return low
    # Longest known prefix match for dated snapshots (e.g. claude-opus-4-6-20260101)
    # or gateway-prefixed names (e.g. gw-gpt-6-astra).
    for candidate in sorted(PRICING, key=len, reverse=True):
        if low == candidate or low.startswith(candidate + "-") or low.endswith("-" + candidate):
            return candidate
        if ("-" + candidate + "-") in low:
            return candidate
    return low


def lookup_pricing(
    model: str,
    *,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the per-token pricing entry for *model*, or None if unknown."""
    bm = base_model(model)
    if overrides:
        for key in (model, bm, bm.lower()):
            entry = overrides.get(key)
            if isinstance(entry, Mapping):
                return dict(entry)
    return dict(PRICING[bm]) if bm in PRICING else None


def estimate_cost_usd(
    model: str,
    *,
    input_tokens: int = 0,
    cached_tokens: int = 0,
    cache_write_tokens: int = 0,
    output_tokens: int = 0,
    context_tokens: int | None = None,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> float | None:
    """Estimate USD cost for one request/accumulation; returns None when pricing is unknown."""
    for name, val in (
        ("input_tokens", input_tokens),
        ("cached_tokens", cached_tokens),
        ("cache_write_tokens", cache_write_tokens),
        ("output_tokens", output_tokens),
    ):
        if type(val) is not int or val < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if context_tokens is not None and (type(context_tokens) is not int or context_tokens < 0):
        raise ValueError("context_tokens must be a non-negative integer or None")

    rates = lookup_pricing(model, overrides=overrides)
    if rates is None:
        return None

    total_input = context_tokens if context_tokens is not None else (input_tokens + cached_tokens + cache_write_tokens)
    long_above = rates.get("long_above", LONG_CONTEXT_ABOVE)
    if isinstance(rates.get("long"), Mapping) and total_input > long_above:
        active = rates["long"]
    else:
        active = rates

    non_cached = max(0, input_tokens - cached_tokens - cache_write_tokens) if context_tokens is None and input_tokens >= cached_tokens + cache_write_tokens else input_tokens
    cost = (
        non_cached * float(active.get("input", 0.0))
        + cached_tokens * float(active.get("cached_input", 0.0))
        + cache_write_tokens * float(active.get("cache_write", 0.0))
        + output_tokens * float(active.get("output", 0.0))
    )
    if not math.isfinite(cost) or cost < 0:
        raise ValueError("Computed cost is invalid")
    return cost


def clean_capabilities(value: Any) -> dict[str, Any]:
    """Keep only well-formed public capability fields."""
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {
        k: value[k]
        for k in LIMITS
        if type(value.get(k)) is int and 0 < value[k] <= 100_000_000
    }
    modalities = value.get("input_modalities")
    if isinstance(modalities, list) and modalities and all(isinstance(m, str) and m for m in modalities):
        result["input_modalities"] = sorted(set(modalities))
    if type(value.get("reasoning")) is bool:
        result["reasoning"] = value["reasoning"]
    return result


def extract_capabilities(info: dict[str, Any]) -> dict[str, Any]:
    limits = info.get("limit") if isinstance(info.get("limit"), dict) else {}
    modalities = info.get("modalities") if isinstance(info.get("modalities"), dict) else {}
    return clean_capabilities({
        "context_window": limits.get("context"),
        "max_output_tokens": limits.get("output"),
        "input_modalities": modalities.get("input"),
        "reasoning": info.get("reasoning"),
    })


def build_capabilities(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Merge multi-provider catalog entries conservatively (min limits, intersected modalities)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for provider in catalog.values():
        models = provider.get("models") if isinstance(provider, dict) else None
        if not isinstance(models, dict):
            continue
        for name, info in models.items():
            if isinstance(name, str) and name and isinstance(info, dict):
                entry = extract_capabilities(info)
                if entry:
                    groups.setdefault(name, []).append(entry)
    aliases: dict[str, list[dict[str, Any]]] = {}
    for name, entries in groups.items():
        bare = name.rsplit("/", 1)[-1]
        if bare and bare not in groups:
            aliases.setdefault(bare, []).extend(entries)
    result: dict[str, dict[str, Any]] = {}
    for name, entries in sorted({**groups, **aliases}.items()):
        merged: dict[str, Any] = {}
        for key in LIMITS:
            values = [entry[key] for entry in entries if key in entry]
            if values:
                merged[key] = min(values)
        inputs = [set(entry["input_modalities"]) for entry in entries if "input_modalities" in entry]
        if inputs:
            merged["input_modalities"] = sorted(set.intersection(*inputs))
        reasoning = [entry["reasoning"] for entry in entries if "reasoning" in entry]
        if reasoning:
            merged["reasoning"] = all(reasoning)
        cleaned = clean_capabilities(merged)
        if cleaned:
            result[name] = cleaned
    return result


def effort_levels(options: Any) -> str | None:
    """Normalize reasoning_options to space-separated levels, '' if unsupported, None if unknown."""
    if not isinstance(options, list):
        return None
    if not options:
        return ""
    levels: set[str] = set()
    toggle = known = False
    for option in options:
        if isinstance(option, dict) and option.get("type") == "effort" and isinstance(option.get("values"), list):
            known = True
            levels.update(v for v in option["values"] if v in LEVELS)
        elif isinstance(option, dict) and option.get("type") == "toggle":
            known = toggle = True
    if not known:
        return None
    if toggle:
        levels.add("none")
        if levels == {"none"}:
            levels.add("high")
    return " ".join(level for level in LEVELS if level in levels)


def clean_efforts(value: Any) -> dict[str, dict[str, str]]:
    if not isinstance(value, dict):
        return {}
    return {
        service: {
            name: levels
            for name, levels in models.items()
            if isinstance(name, str)
            and isinstance(levels, str)
            and all(level in LEVELS for level in levels.split())
        }
        for service, models in value.items()
        if isinstance(service, str) and isinstance(models, dict)
    }


def build_efforts(catalog: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Build {service: {model: 'low high ...'}} with conservative intersection per host."""
    result: dict[str, dict[str, str]] = {}
    for name, provider in sorted(catalog.items()):
        models = provider.get("models") if isinstance(provider, dict) else None
        if not isinstance(models, dict):
            continue
        api = provider.get("api")
        host = urllib.parse.urlparse(api).hostname if isinstance(api, str) else None
        service = result.setdefault(host or str(name), {})
        for model, info in models.items():
            levels = effort_levels(info.get("reasoning_options")) if isinstance(info, dict) else None
            if isinstance(model, str) and levels is not None:
                if model in service:
                    levels = " ".join(v for v in service[model].split() if v in levels.split())
                service[model] = levels
    return {service: models for service, models in result.items() if models}


def lookup_efforts(
    tables: list[dict[str, dict[str, str]]],
    api_base: Any,
    model: str,
) -> list[str] | None:
    """Resolve published reasoning effort levels for *model* at *api_base*."""
    host = (urllib.parse.urlparse(str(api_base or "")).hostname or "").lower()
    if not host or not model:
        return None
    services = [name for suffix, name in HOST_PROVIDERS if host == suffix or host.endswith("." + suffix)] + [host]
    plain = model.split("@", 1)[0]
    names = list(dict.fromkeys((model, plain, plain.rsplit("/", 1)[-1], plain + "@default")))
    for table in tables:
        for service in services:
            found = table.get(service) or {}
            for name in names:
                if name in found:
                    return found[name].split()
    return None


def load_metadata_file(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, str]]]:
    """Load and validate an external FreeHand-format ``model-metadata.json`` file."""
    target = Path(path).absolute()
    safe_directory(target.parent)
    if target.is_symlink():
        raise PermissionError("Symlink metadata files are not allowed")
    st = target.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise PermissionError("Metadata path must be a regular file")
    if st.st_size > MAX_CATALOG_BYTES:
        raise ValueError(f"Metadata file exceeds limit ({st.st_size} > {MAX_CATALOG_BYTES})")
    data = json.loads(
        target.read_text(encoding="utf-8"),
        object_pairs_hook=_strict_object,
        parse_constant=_reject_nonfinite,
    )
    if not isinstance(data, dict):
        raise ValueError("Metadata file must be a JSON object")
    raw_models = data.get("models")
    models = (
        {name: clean_capabilities(info) for name, info in raw_models.items() if isinstance(name, str) and clean_capabilities(info)}
        if isinstance(raw_models, dict)
        else {}
    )
    efforts = clean_efforts(data.get("efforts"))
    return models, efforts
