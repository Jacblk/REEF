"""Conservative local request admission and lossless selected-memory packing."""

import json


def _envelope(items, tools):
    """Match Core's JSON envelope, including escaping and tool declarations."""
    return json.dumps({"input_items": items, "tools": tools}, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")


def envelope_bytes(items, tools):
    return len(_envelope(items, tools))


def measure(items, tools, policy, *, request_bytes=None):
    """Charge complete content, tool schemas, framing and the response reserve.

    UTF-8 bytes deliberately overcount typical text tokens. This is a bounded
    local accounting rule, not a claim about a provider's hidden tokenizer or
    server-added instructions. Final admission also observes serialized HTTP
    bytes; provider normalization can change tools and transport overhead.
    """
    encoded = _envelope(items, tools)
    size = tokens = len(encoded)
    ratio = policy.ascii_bytes_per_token
    if ratio != 1:
        ascii_bytes = size if encoded.isascii() else len(encoded.decode("ascii", errors="ignore"))
        tokens = size - ascii_bytes + (ascii_bytes + ratio - 1) // ratio
    if request_bytes is not None:
        if type(request_bytes) is not int or request_bytes < 0:
            raise ValueError("Invalid serialized request size")
        size = request_bytes
    return {"request_bytes": size,
            "input_tokens": tokens + 8 * len(items) + policy.protocol_overhead_tokens,
            "usable_tokens": policy.usable_tokens,
            "response_allowance_tokens": policy.response_allowance_tokens,
            "protocol_overhead_tokens": policy.protocol_overhead_tokens}


def fits(items, tools, policy, max_request_bytes, *, request_bytes=None, byte_overhead=0, token_overhead=0):
    measured = measure(items, tools, policy, request_bytes=request_bytes)
    return (measured["request_bytes"] + byte_overhead <= max_request_bytes
            and measured["input_tokens"] + token_overhead <= measured["usable_tokens"])


def select_memory(segments, tools, policy, max_request_bytes, *, byte_overhead=0, token_overhead=0,
                  within_window=None):
    """Keep required data, then try optional selections in declared order.

    A large optional entry does not prevent a later small one from fitting.
    Neither source segments nor the complete selection manifest are mutated.
    The caller decides whether required input that still exceeds capacity holds
    the turn or can first be reduced by compacting non-memory history.
    """
    selected = {index for index, segment in enumerate(segments)
                if segment["kind"] != "memory" or segment["required"]}
    omitted = []
    for index, segment in enumerate(segments):
        if index in selected:
            continue
        candidate = selected | {index}
        items = [item for position, value in enumerate(segments) if position in candidate
                 for item in value["items"]]
        if policy is None:
            admitted = (envelope_bytes(items, tools) + byte_overhead <= max_request_bytes
                        and (within_window is None or within_window(items)))
        else:
            admitted = fits(items, tools, policy, max_request_bytes,
                            byte_overhead=byte_overhead, token_overhead=token_overhead)
        if admitted:
            selected = candidate
        else:
            omitted.append(segment)
    return [segment for index, segment in enumerate(segments) if index in selected], omitted
