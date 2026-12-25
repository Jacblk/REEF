"""Bound one authenticated exchange on a local stream, including slow fragments."""

import json
import time


def limit_wait(peer, deadline):
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Local exchange deadline reached")
        peer.settimeout(remaining)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field")
        result[key] = value
    return result


def _invalid_number(_value):
    raise ValueError("Invalid number")


def receive(peer, limit, deadline):
    data = bytearray()
    while True:
        limit_wait(peer, deadline)
        part = peer.recv(min(8192, limit + 1 - len(data)))
        if not part:
            raise ValueError("Incomplete service frame")
        data.extend(part)
        if len(data) > limit:
            raise ValueError("Service frame exceeds limit")
        if b"\n" in part:
            break
    if data[-1:] != b"\n" or b"\n" in data[:-1]:
        raise ValueError("Multiple service frames are not accepted")
    # The wait ends on receipt of a full frame. Parsing bounded bytes must
    # not turn an already received receipt or one-time secret into a timeout.
    return json.loads(data, object_pairs_hook=_unique, parse_constant=_invalid_number)
