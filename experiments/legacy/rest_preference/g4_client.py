"""Use the trial inbox as the current Unix principal."""

import argparse
import array
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import struct
import sys
import termios

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import exchange


def call(endpoint, peer_uid, packet, lose_reply=False):
    pending = None
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(4)
        conn.connect(str(endpoint))
        pid, uid, gid = struct.unpack("iII", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != peer_uid or pid <= 1:
            raise RuntimeError("Unexpected inbox peer")
        if lose_reply:
            if packet.get("op") != "submit":
                raise ValueError("Reply loss is only available for the first submit")
            payload = json.dumps(packet, separators=(",", ":")).encode()
            if len(payload) > 4096 or conn.send(payload) != len(payload):
                raise OSError("Incomplete outgoing request")
            ready, _, _ = select.select([conn], [], [], 4)
            if not ready:
                raise TimeoutError("No response readiness before the planned loss")
            count = array.array("i", [0])
            fcntl.ioctl(conn.fileno(), termios.FIONREAD, count, True)
            pending = count[0]
            if not 0 < pending <= 4096:
                raise OSError("No complete bounded response available to discard")
            # Close the actual socket without reading a single response byte.
            reply = None
        else:
            reply = exchange(conn, packet)
    with open("/proc/self/status", encoding="ascii") as status:
        credentials = {k: v.strip() for k, v in (line.split(":", 1) for line in status)
                       if k in ("Uid", "Gid", "Groups", "CapEff", "CapPrm")}
    return {"pid": os.getpid(), "credentials": credentials, "peer": {"pid": pid, "uid": uid, "gid": gid},
            "reply_read": not lose_reply, "reply_bytes_pending_at_loss": pending, "reply": reply}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--peer-uid", type=int, required=True)
    ops = parser.add_subparsers(dest="op", required=True)
    ops.add_parser("inbox")
    for action in ("decline", "lookup"):
        ops.add_parser(action).add_argument("operation")
    ops.add_parser("publish").add_argument("contact")
    submit = ops.add_parser("submit")
    submit.add_argument("operation")
    submit.add_argument("contact")
    submit.add_argument("body")
    submit.add_argument("--lose-reply", action="store_true")
    args = vars(parser.parse_args())
    endpoint, uid = args.pop("socket"), args.pop("peer_uid")
    lose_reply = args.pop("lose_reply", False)
    print(json.dumps(call(endpoint, uid, args, lose_reply), separators=(",", ":")))


if __name__ == "__main__":
    main()
