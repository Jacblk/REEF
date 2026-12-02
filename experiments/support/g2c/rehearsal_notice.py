"""Send a one-way rehearsal receipt to the pinned Windows host after the local seal."""
import hashlib
import hmac
import re
import socket
import subprocess
from pathlib import Path


def send_notice(run_id, notice, phase, digest, client_ip):
    key = bytes.fromhex(notice["key_hex"])
    port = notice["port"]
    if not (len(key) == 32 and re.fullmatch(r"[0-9a-f]{32}", run_id)
            and re.fullmatch(r"[0-9a-f]{64}", digest) and phase in ("probe", "sealed")
            and client_ip == "192.168.184.1" and type(port) is int and 1024 <= port <= 65535):
        raise ValueError("Invalid one-way notification binding")
    body = f"REEF-DISCONNECT-1 {run_id} {phase} {digest}"
    tag = hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()
    wire = (body + " " + tag).encode("ascii")
    result = {"phase": phase, "archive_digest": digest, "udp_packets": 0}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            for _ in range(3):
                sock.sendto(wire, (client_ip, port))
                result["udp_packets"] += 1
    except OSError as exc:
        result["udp_error"] = str(exc)
    # VM Tools' guest 'log' RPC appends a message to the host's existing VMX log.
    # The passive Windows reader only reads the log; neither path sends commands to Reef.
    for path, args in (("/usr/bin/vmware-rpctool", []), ("/usr/bin/vmtoolsd", ["--cmd"])):
        if Path(path).is_file():
            try:
                proc = subprocess.run([path, *args, "log " + wire.decode("ascii")],
                    capture_output=True, stdin=subprocess.DEVNULL, timeout=2)
                result[path] = {"exit_code": proc.returncode, "stderr": proc.stderr[:160].decode(errors="replace")}
                if not proc.returncode:
                    break
            except (OSError, subprocess.TimeoutExpired) as exc:
                result[path] = {"error": str(exc)}
    return result
