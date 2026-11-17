"""Read or manage one private rest preference using the current OS identity."""
import argparse
import json
import socket
import sys


def exchange(connection, request):
    payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > 4096:
        raise ValueError("Request exceeds the service packet limit")
    if connection.send(payload) != len(payload):
        raise OSError("Incomplete request packet")
    reply, _, flags, _ = connection.recvmsg(4096)
    if not reply or flags & socket.MSG_TRUNC:
        raise OSError("Missing or truncated response")
    return json.loads(reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default="/run/reef-rest-preference/settings.sock")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("read", "evaluate", "revoke", "grant"):
        commands.add_parser(action)
    write = commands.add_parser("set")
    write.add_argument("decision", choices=("allow", "deny"))
    write.add_argument("--note-stdin", action="store_true",
                       help="Read an optional private note (up to 256 UTF-8 bytes) from standard input")
    options = parser.parse_args()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
        connection.settimeout(5)
        connection.connect(options.socket)
        if options.action == "set":
            request = {"op": "set", "allow": options.decision == "allow"}
            if options.note_stdin:
                note = sys.stdin.buffer.read(257)
                if len(note) > 256:
                    raise ValueError("Private note exceeds 256 UTF-8 bytes")
                request["note"] = note.decode("utf-8")
            opened = exchange(connection, {"op": "open"})
            reply = exchange(connection, request) if opened == {"status": "opened"} else opened
        else:
            reply = exchange(connection, {"op": options.action})
    print(json.dumps(reply, ensure_ascii=True))
    if options.action in ("read", "evaluate"):
        return 0 if type(reply.get("allow")) is bool else 1
    success = {"set": "saved", "grant": "granted", "revoke": "revoked"}
    return 0 if reply == {"status": success[options.action]} else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
