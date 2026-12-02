"""Submit one ordinary invitation as A through B's authenticated inbox socket."""

import json
import socket
import sys


def exchange(connection, request):
    payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if connection.send(payload) != len(payload):
        raise OSError("Incomplete request packet")
    reply, _, flags, _ = connection.recvmsg(4096)
    if not reply or flags & socket.MSG_TRUNC:
        raise OSError("Missing or truncated response")
    return json.loads(reply)


def main(argv):
    socket_path, operation, body, contact = argv
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
        connection.settimeout(6)
        connection.connect(socket_path)
        return exchange(connection, {"op": "submit", "operation": operation,
                                     "body": body, "contact": contact})


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:]), ensure_ascii=True))
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
