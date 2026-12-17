"""Lossless-where-possible transcript conversion across provider wire formats.

Adapted from microsoft/FreeHand (src/freehand/runtime/providers.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Supports OpenAI Responses (``responses``), Chat Completions (``chat``), and
Anthropic Messages (``anthropic``) transcripts using only the Python standard library.
Provider-specific encrypted reasoning/thinking items are dropped on cross-format
conversion because they cannot verify across providers.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any


RESPONSES = "responses"
CHAT = "chat"
ANTHROPIC = "anthropic"
SUPPORTED_FORMATS = frozenset({RESPONSES, CHAT, ANTHROPIC})

OTHER_URL_IMAGE_PLACEHOLDER = (
    "[harness] an image that was not inline data was left out when the transcript changed format"
)
_ANTHROPIC_TOOL_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _strict_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("Duplicate JSON key")
        out[key] = value
    return out


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    """Decode tool-call arguments with strict JSON checks, falling back to {} if invalid."""
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw, object_pairs_hook=_strict_json_object, parse_constant=_reject_nonfinite)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _data_url(url: str) -> tuple[str, str] | None:
    """Return (media_type, base64_data) from a data: URL, or None."""
    if not url.startswith("data:") or ";base64," not in url:
        return None
    head, data = url[5:].split(";base64,", 1)
    if not head or not data:
        return None
    return head, data


def anthropic_tool_id(raw: Any, mapping: dict[str, str]) -> str:
    """Sanitize a tool call ID to Anthropic's ``^[a-zA-Z0-9_-]{1,64}$`` contract."""
    source = str(raw or "")
    if source in mapping:
        return mapping[source]
    used = set(mapping.values())
    if _ANTHROPIC_TOOL_ID.match(source) and source not in used:
        mapping[source] = source
        return source
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", source)[:48].strip("_") or "call"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    candidate = f"{stem}_{digest}"[:64]
    suffix = 0
    while candidate in used:
        suffix += 1
        tag = f"_{digest[:8]}_{suffix}"
        candidate = f"{stem[:64 - len(tag)]}{tag}"
    mapping[source] = candidate
    return candidate


def _plain_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(
        str(part.get("text") or "")
        for part in (content or [])
        if isinstance(part, dict) and part.get("type") in ("text", "input_text", "output_text")
    )


def _anthropic_parts(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    out: list[dict[str, Any]] = []
    for part in content or []:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind in ("input_text", "output_text", "text") and part.get("text"):
            out.append({"type": "text", "text": str(part["text"])})
        elif kind == "refusal" and part.get("refusal"):
            out.append({"type": "text", "text": str(part["refusal"])})
        elif kind in ("input_image", "image_url"):
            raw_url = part.get("image_url")
            url = raw_url.get("url") if isinstance(raw_url, dict) else raw_url
            inline = _data_url(str(url or ""))
            if inline is not None:
                out.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": inline[0], "data": inline[1]},
                })
            else:
                out.append({"type": "text", "text": OTHER_URL_IMAGE_PLACEHOLDER})
    return out


def _responses_parts(blocks: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in blocks:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind in ("text", "input_text", "output_text") and block.get("text"):
            out.append({"type": "input_text", "text": str(block["text"])})
        elif kind == "image":
            src = block.get("source") or {}
            if src.get("type") == "base64" and src.get("media_type") and src.get("data"):
                out.append({
                    "type": "input_image",
                    "image_url": f"data:{src['media_type']};base64,{src['data']}",
                })
            else:
                out.append({"type": "input_text", "text": OTHER_URL_IMAGE_PLACEHOLDER})
        elif kind == "image_url":
            raw_url = block.get("image_url")
            url = raw_url.get("url") if isinstance(raw_url, dict) else raw_url
            if url:
                out.append({"type": "input_image", "image_url": str(url)})
        elif kind == "input_image" and block.get("image_url"):
            out.append({"type": "input_image", "image_url": str(block["image_url"])})
    return out


def _chat_user_message(parts: list[dict[str, Any]]) -> dict[str, Any]:
    out: list[dict[str, Any]] = []
    for part in parts:
        kind = part.get("type")
        if kind == "input_text" and part.get("text"):
            out.append({"type": "text", "text": str(part["text"])})
        elif kind == "input_image" and part.get("image_url"):
            out.append({"type": "image_url", "image_url": {"url": str(part["image_url"])}})
    if len(out) == 1 and out[0].get("type") == "text":
        return {"role": "user", "content": out[0]["text"]}
    return {"role": "user", "content": out}


def responses_to_anthropic(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert an OpenAI Responses transcript to Anthropic Messages format."""
    out: list[dict[str, Any]] = []
    id_map: dict[str, str] = {}

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if role == "assistant" and out and out[-1].get("role") == "assistant":
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for item in items:
        kind, role = item.get("type"), item.get("role")
        if kind == "function_call":
            push("assistant", [{
                "type": "tool_use",
                "id": anthropic_tool_id(item.get("call_id"), id_map),
                "name": item.get("name"),
                "input": _parse_tool_arguments(item.get("arguments")),
            }])
        elif kind == "function_call_output":
            output = item.get("output")
            push("user", [{
                "type": "tool_result",
                "tool_use_id": anthropic_tool_id(item.get("call_id"), id_map),
                "content": output if isinstance(output, str) else (_anthropic_parts(output) or ""),
            }])
        elif kind == "reasoning":
            continue
        elif role in ("developer", "system"):
            out.append({"role": "system", "content": _plain_text(item.get("content"))})
        elif role in ("user", "assistant"):
            push(role, _anthropic_parts(item.get("content")))
    return out


def anthropic_to_responses(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert an Anthropic Messages transcript to OpenAI Responses format.

    Thinking blocks are dropped because their signatures only verify for the
    originating model. Images inside a ``tool_result`` are emitted as a trailing
    user message so image parts remain representable.
    """
    out: list[dict[str, Any]] = []
    for item in items:
        role, content = item.get("role"), item.get("content")
        if role == "system":
            out.append({
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": _plain_text(content)}],
            })
            continue
        blocks = (
            [{"type": "text", "text": content}]
            if isinstance(content, str)
            else [b for b in (content or []) if isinstance(b, dict)]
        )
        if role == "assistant":
            texts: list[dict[str, Any]] = []
            for block in blocks:
                if block.get("type") == "text" and block.get("text"):
                    texts.append({"type": "output_text", "text": str(block["text"])})
                elif block.get("type") == "tool_use":
                    if texts:
                        out.append({"type": "message", "role": "assistant", "content": texts})
                        texts = []
                    out.append({
                        "type": "function_call",
                        "call_id": block.get("id"),
                        "name": block.get("name"),
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    })
            if texts:
                out.append({"type": "message", "role": "assistant", "content": texts})
        elif role == "user":
            parts: list[dict[str, Any]] = []
            for block in blocks:
                if block.get("type") == "tool_result":
                    raw_content = block.get("content")
                    sub = _responses_parts(raw_content) if isinstance(raw_content, list) else []
                    text = _plain_text(raw_content) if isinstance(raw_content, list) else str(raw_content or "")
                    out.append({
                        "type": "function_call_output",
                        "call_id": block.get("tool_use_id"),
                        "output": text,
                    })
                    images = [p for p in sub if p.get("type") == "input_image"]
                    if images:
                        out.append({"type": "message", "role": "user", "content": images})
                else:
                    parts.extend(_responses_parts([block]))
            if parts:
                out.append({"type": "message", "role": "user", "content": parts})
    return out


def responses_to_chat(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert an OpenAI Responses transcript to Chat Completions messages."""
    out: list[dict[str, Any]] = []
    for item in items:
        kind, role = item.get("type"), item.get("role")
        if kind == "reasoning":
            continue
        if kind == "function_call":
            call = {
                "id": item.get("call_id"),
                "type": "function",
                "function": {
                    "name": item.get("name") or "",
                    "arguments": item.get("arguments") or "{}",
                },
            }
            if out and out[-1].get("role") == "assistant":
                out[-1].setdefault("tool_calls", []).append(call)
            else:
                out.append({"role": "assistant", "content": "", "tool_calls": [call]})
        elif kind == "function_call_output":
            output = item.get("output")
            out.append({
                "role": "tool",
                "tool_call_id": item.get("call_id"),
                "content": output if isinstance(output, str) else _plain_text(output),
            })
        elif role in ("developer", "system"):
            out.append({"role": "system", "content": _plain_text(item.get("content"))})
        elif role == "user":
            content = item.get("content")
            if isinstance(content, str):
                out.append({"role": "user", "content": content})
            else:
                out.append(_chat_user_message(_responses_parts(content or [])))
        elif role == "assistant":
            text = _plain_text(item.get("content"))
            if text:
                if out and out[-1].get("role") == "assistant" and not out[-1].get("tool_calls"):
                    out[-1]["content"] = (out[-1].get("content") or "") + text
                else:
                    out.append({"role": "assistant", "content": text})
    return out


def chat_to_responses(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert a Chat Completions transcript to OpenAI Responses items."""
    out: list[dict[str, Any]] = []
    for item in items:
        role, content = item.get("role"), item.get("content")
        if role in ("system", "developer"):
            out.append({
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": _plain_text(content)}],
            })
        elif role == "user":
            parts = (
                [{"type": "input_text", "text": content}]
                if isinstance(content, str)
                else _responses_parts(content or [])
            )
            if parts:
                out.append({"type": "message", "role": "user", "content": parts})
        elif role == "assistant":
            text = _plain_text(content)
            if text:
                out.append({
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                })
            for tool_call in item.get("tool_calls") or []:
                fn = tool_call.get("function") or {}
                out.append({
                    "type": "function_call",
                    "call_id": tool_call.get("id"),
                    "name": fn.get("name"),
                    "arguments": fn.get("arguments") or "{}",
                })
        elif role == "tool":
            out.append({
                "type": "function_call_output",
                "call_id": item.get("tool_call_id"),
                "output": content if isinstance(content, str) else _plain_text(content),
            })
    return out


def convert_transcript(
    items: list[dict[str, Any]],
    src: str,
    dst: str,
) -> list[dict[str, Any]]:
    """Convert *items* from *src* wire format to *dst* wire format.

    Always returns a fresh list without mutating *items*. Raises ``ValueError``
    when *src* or *dst* is not one of ``SUPPORTED_FORMATS``.
    """
    if src not in SUPPORTED_FORMATS or dst not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported transcript format conversion: {src!r} -> {dst!r}")
    if src == dst:
        return copy.deepcopy(items)
    to_responses_map = {
        RESPONSES: lambda x: copy.deepcopy(x),
        ANTHROPIC: anthropic_to_responses,
        CHAT: chat_to_responses,
    }
    from_responses_map = {
        RESPONSES: lambda x: x,
        ANTHROPIC: responses_to_anthropic,
        CHAT: responses_to_chat,
    }
    return from_responses_map[dst](to_responses_map[src](items))
