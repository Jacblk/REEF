"""A versioned offset for a bounded view. The reader still checks authority and scope."""

import re


_CURSOR = re.compile(r"([0-9a-f]{64}):([0-9]{1,19})\Z")


def parse_cursor(value):
    if type(value) is str and value == "":
        return None, 0
    match = _CURSOR.fullmatch(value) if type(value) is str else None
    if not match or int(match[2]) >= 2**63:
        raise ValueError("Invalid page cursor")
    return match[1], int(match[2])
