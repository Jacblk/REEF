"""Reusable harness primitives: turn meter, middle truncation, and tool-call pairing.

Adapted from microsoft/FreeHand (src/freehand/runtime/agent.py and
src/freehand/runtime/providers.py), MIT License, Copyright (c) Microsoft Corporation.
See THIRD_PARTY_NOTICES.md.

Standard library only, pure functions/value objects with no side effects on caller
containers.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from typing import Any

from reef.brains._impl.protocol_convert import ANTHROPIC, CHAT, RESPONSES, SUPPORTED_FORMATS


DEFAULT_MISSING_TOOL_RESULT = (
    "[harness] tool execution was interrupted before a result was returned; re-run if still needed."
)


def _check_nonneg_int(name: str, value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _check_nonneg_float(name: str, value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return float(value)


@dataclass(frozen=True)
class TurnMeter:
    """System-observed per-turn resource telemetry appended after each turn."""

    turn: int
    context_tokens: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    elapsed_seconds: float
    context_window: int | None = None
    cost_usd: float | None = None

    def __post_init__(self) -> None:
        _check_nonneg_int("turn", self.turn)
        _check_nonneg_int("context_tokens", self.context_tokens)
        _check_nonneg_int("input_tokens", self.input_tokens)
        _check_nonneg_int("cached_tokens", self.cached_tokens)
        _check_nonneg_int("output_tokens", self.output_tokens)
        _check_nonneg_float("elapsed_seconds", self.elapsed_seconds)
        if self.context_window is not None:
            if type(self.context_window) is not int or self.context_window <= 0:
                raise ValueError("context_window must be a positive integer or None")
        if self.cost_usd is not None:
            _check_nonneg_float("cost_usd", self.cost_usd)


def format_status_line(meter: TurnMeter) -> str:
    """Format a compact one-line resource meter for the model's next turn."""
    window = f" / {meter.context_window:,}" if meter.context_window is not None else ""
    cost = f" | ${meter.cost_usd:.2f}" if meter.cost_usd is not None else ""
    elapsed_min = meter.elapsed_seconds / 60.0
    return (
        f"[harness] turn {meter.turn} | context {meter.context_tokens:,}{window} tokens | "
        f"total in {meter.input_tokens:,} (cached {meter.cached_tokens:,}) "
        f"out {meter.output_tokens:,}{cost} | {elapsed_min:.1f} min elapsed"
    )


def truncate_middle(text: str, limit: int, full_path: str | None = None) -> str:
    """Keep the head and tail of *text* within *limit* characters.

    When *limit* is <= 0 or *text* already fits, returns *text* unchanged.
    """
    if type(limit) is not int:
        raise ValueError("limit must be an integer")
    if limit <= 0 or len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    removed = len(text) - head - tail
    where = f"; full output: {full_path}" if full_path else ""
    suffix = text[-tail:] if tail > 0 else ""
    return f"{text[:head]}\n…[{removed} chars truncated{where}]…\n{suffix}"


def open_tool_calls(items: list[dict[str, Any]], *, fmt: str = RESPONSES) -> list[str]:
    """Return call IDs that appear in *items* without a matching tool result."""
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported transcript format: {fmt!r}")
    if fmt == RESPONSES:
        have = {
            it.get("call_id")
            for it in items
            if it.get("type") == "function_call_output" and it.get("call_id") is not None
        }
        return [
            str(it["call_id"])
            for it in items
            if it.get("type") == "function_call"
            and it.get("call_id") is not None
            and it["call_id"] not in have
        ]
    if fmt == CHAT:
        have = {
            it.get("tool_call_id")
            for it in items
            if it.get("role") == "tool" and it.get("tool_call_id") is not None
        }
        missing: list[str] = []
        for it in items:
            if it.get("role") == "assistant":
                for tc in it.get("tool_calls") or []:
                    cid = tc.get("id") if isinstance(tc, dict) else None
                    if cid is not None and cid not in have:
                        missing.append(str(cid))
        return missing
    # ANTHROPIC
    have_ids: set[Any] = set()
    for it in items:
        if it.get("role") == "user" and isinstance(it.get("content"), list):
            for block in it["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    tid = block.get("tool_use_id")
                    if tid is not None:
                        have_ids.add(tid)
    missing_anthropic: list[str] = []
    for it in items:
        if it.get("role") == "assistant" and isinstance(it.get("content"), list):
            for block in it["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tid = block.get("id")
                    if tid is not None and tid not in have_ids:
                        missing_anthropic.append(str(tid))
    return missing_anthropic


def repair_tool_pairs(
    items: list[dict[str, Any]],
    *,
    fmt: str = RESPONSES,
    error_text: str = DEFAULT_MISSING_TOOL_RESULT,
) -> tuple[list[dict[str, Any]], int]:
    """Insert synthetic error outputs for orphaned tool calls without mutating *items*.

    Returns ``(repaired_items, added_count)``.
    """
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported transcript format: {fmt!r}")
    working = copy.deepcopy(items)
    if fmt == RESPONSES:
        have = {it.get("call_id") for it in working if it.get("type") == "function_call_output"}
        out: list[dict[str, Any]] = []
        pending: list[Any] = []
        added = 0
        for it in [*working, {}]:
            if pending and it.get("type") not in ("function_call", "function_call_output"):
                out.extend({"type": "function_call_output", "call_id": cid, "output": error_text} for cid in pending)
                added += len(pending)
                pending = []
            if it:
                out.append(it)
            if it.get("type") == "function_call" and it.get("call_id") is not None and it.get("call_id") not in have:
                pending.append(it["call_id"])
        return out, added

    if fmt == CHAT:
        missing = set(open_tool_calls(working, fmt=CHAT))
        if not missing:
            return working, 0
        added = 0
        i = 0
        while i < len(working):
            item = working[i]
            ids = (
                [c.get("id") for c in (item.get("tool_calls") or []) if isinstance(c, dict)]
                if item.get("role") == "assistant"
                else []
            )
            new_msgs = [
                {"role": "tool", "tool_call_id": cid, "content": error_text}
                for cid in ids
                if cid is not None and str(cid) in missing
            ]
            if new_msgs:
                working[i + 1:i + 1] = new_msgs
                added += len(new_msgs)
                i += len(new_msgs)
            i += 1
        return working, added

    # ANTHROPIC
    missing_ids = set(open_tool_calls(working, fmt=ANTHROPIC))
    if not missing_ids:
        return working, 0
    added = 0
    i = 0
    while i < len(working):
        item = working[i]
        content = item.get("content")
        ids = (
            [b.get("id") for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if item.get("role") == "assistant" and isinstance(content, list)
            else []
        )
        blocks = [
            {"type": "tool_result", "tool_use_id": tid, "content": error_text, "is_error": True}
            for tid in ids
            if tid is not None and str(tid) in missing_ids
        ]
        if blocks:
            working.insert(i + 1, {"role": "user", "content": blocks})
            added += len(blocks)
            i += 1
        i += 1
    return working, added
