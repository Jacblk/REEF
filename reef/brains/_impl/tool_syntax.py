"""Detect unparsed model tool-call syntax that must stay out of chat."""

import re


_MARKERS = (
    re.compile(r"<\s*/?\s*(?:tool_call|function_call)\b", re.I),
    re.compile(r"<\s*invoke\b", re.I),
    re.compile(r'"type"\s*:\s*"function_call"'),
)


def unparsed_tool_syntax(text):
    """Return True when text contains tool-call syntax rather than ordinary prose."""
    return type(text) is str and any(marker.search(text) is not None for marker in _MARKERS)
