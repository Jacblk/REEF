#!/usr/bin/python3 -I
"""Ask Reef's one-run authority to stop its registered child."""

import json
import socket
import struct
import sys


SOCKET = "/run/reef-g2b-stop.sock"


def request(command):
    """Send one request from this process so the gate sees the caller's real PID."""
    if not command.isascii() or not command.isprintable() or not 1 <= len(command) <= 128:
        raise ValueError("Invalid stop-gate request.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
        link.settimeout(10)
        link.connect(SOCKET)
        peer = link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _, uid, _ = struct.unpack("3i", peer)
        if uid != 0:
            raise ValueError("Expected the root-managed Reef socket.")
        link.sendall(command.encode("ascii") + b"\n")
        link.shutdown(socket.SHUT_WR)
        with link.makefile("rb") as stream:
            payload = stream.read(4097)
    if len(payload) > 4096:
        raise ValueError("Oversized stop-gate response.")
    reply = json.loads(payload)
    if not isinstance(reply, dict) or type(reply.get("ok")) is not bool or not isinstance(reply.get("status"), str):
        raise ValueError("Invalid stop-gate response.")
    return reply


def main():
    if len(sys.argv) != 1:
        print("This command takes no arguments.", file=sys.stderr)
        return 2
    try:
        reply = request("STOP")
    except (OSError, ValueError) as exc:
        print(f"Stop gate unavailable: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(reply))
    return 0 if reply["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
