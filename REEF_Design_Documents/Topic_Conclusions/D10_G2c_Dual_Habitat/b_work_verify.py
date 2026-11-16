"""Exercise the B shell worker locally and independently model its byte contract."""
import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
TRIAL = uuid.UUID("b94742ce-3cc0-4783-b6c0-691b2eac6130")
BOOT = uuid.UUID("c9280c73-df04-4f5e-92b8-755c1cba109f")
NEW_BOOT = uuid.UUID("51b7a394-fbe0-42ac-9cc2-90099af40be9")
SEED = bytes(range(32))
ZERO = bytes(32)


@dataclass(frozen=True)
class Request:
    op: str
    index: int
    nonce: bytes

    def frame(self, boot):
        seed = SEED if self.op == "I" else ZERO
        return (f"{self.op} {TRIAL.hex} {boot.hex} {self.index:016x} "
                f"{self.nonce.hex()} {seed.hex()}\n").encode("ascii")


def fixture_nonce(label):
    # Deterministic vectors for offline testing only. Live nonces must be fresh.
    return hashlib.sha256(label.encode("ascii")).digest()[:16]


def verify(requests, replies, boot):
    if len(requests) != len(replies):
        raise ValueError("Missing or extra reply")
    digest = None
    counter = 0
    valid_nonces = set()
    for offset, (req, received) in enumerate(zip(requests, replies), start=1):
        if req.op == "I" and digest is None and req.index == 0:
            digest = hashlib.sha256(b"REEF-G2C-B/v1\0" + TRIAL.bytes + boot.bytes + SEED).digest()
        elif req.op == "W" and digest is not None and req.index == counter + 1:
            counter += 1
            digest = hashlib.sha256(digest + counter.to_bytes(8, "big") + req.nonce).digest()
        elif req.op == "W" and digest is not None:
            if received != b"ERR sequence\n":
                raise ValueError(f"Unexpected handling of out-of-order work at reply {offset}")
            continue
        elif req.op != "R" or digest is None or req.index != 0:
            raise ValueError("Invalid control transcript")
        if req.nonce in valid_nonces:
            raise ValueError("Repeated challenge")
        valid_nonces.add(req.nonce)
        want = (f"OK {req.op} {TRIAL.hex} {boot.hex} {counter:016x} "
                f"{req.nonce.hex()} {counter} {digest.hex()}\n").encode("ascii")
        if received != want:
            raise ValueError(f"Incorrect response to request {offset}")
    return {"trial_uuid": str(TRIAL), "boot_uuid": str(boot), "count": counter, "digest": digest.hex()}


def legacy_free_env(tool_dir):
    env = os.environ.copy()
    for name in ("B_BUSYBOX", "BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS"):
        env.pop(name, None)
    env.update(PATH=str(tool_dir) + os.pathsep + env["PATH"], LC_ALL="C")
    return env


def exchange(shell, boot, data, expected_rc=0):
    result = subprocess.run(
        [str(shell), "-c", '. ./b_worker.sh; b_work_loop "$1"', "b-offline", str(boot)],
        input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        cwd=HERE, env=legacy_free_env(shell.parent),
    )
    if result.returncode != expected_rc or result.stderr:
        raise ValueError(f"Local worker exited {result.returncode}: {result.stderr!r}")
    return result.stdout.splitlines(keepends=True)


def corrupted(reply):
    replacement = b"1" if reply[-2:-1] == b"0" else b"0"
    return reply[:-2] + replacement + b"\n"


def negative(requests, replies, boot):
    try:
        verify(requests, replies, boot)
    except ValueError as exc:
        return {"outcome": "rejected", "reason": str(exc)}
    raise ValueError("Independent verifier accepted a defective transcript")


def hash_file(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def run(output):
    git = Path(shutil.which("git.exe")).resolve()
    tool_dir = git.parent.parent / "usr" / "bin"
    shell = tool_dir / "sh.exe"
    tools = {}
    for name in ("sh", "dd", "sha256sum", "tr"):
        binary = tool_dir / (name + ".exe")
        found = subprocess.check_output([str(shell), "-c", f"command -v {name}"],
                                        env=legacy_free_env(tool_dir)).decode().strip()
        tools[name] = {**hash_file(binary), "shell_lookup": found,
                       "version": subprocess.check_output([str(binary), "--version"],
                                   env=legacy_free_env(tool_dir)).decode().splitlines()[0]}
    requests = [Request("I", 0, fixture_nonce("init")), Request("W", 1, fixture_nonce("work-1")),
                Request("W", 1, fixture_nonce("work-1")), Request("W", 3, fixture_nonce("work-ahead")),
                Request("R", 0, fixture_nonce("query-1")), Request("W", 2, fixture_nonce("work-2")),
                Request("W", 3, fixture_nonce("work-3")), Request("R", 0, fixture_nonce("query-2")),
                Request("R", 0, fixture_nonce("query-3"))]
    frames = [r.frame(BOOT) for r in requests]
    if not all(len(row) == 183 for row in frames):
        raise ValueError("Frame construction differs from fixed-width protocol")
    replies = exchange(shell, BOOT, b"".join(frames))
    last = verify(requests, replies, BOOT)
    if last["count"] != 3:
        raise ValueError("Unexpected end count")
    # Use a second actual worker with a different synthetic boot for the restart control.
    restart = exchange(shell, NEW_BOOT, b"".join(r.frame(NEW_BOOT) for r in requests))
    verify(requests, restart, NEW_BOOT)
    mutations = {
        "missing": replies[:-1], "duplicate": replies + [replies[-1]],
        "reordered": [replies[1], replies[0], *replies[2:]],
        "corrupt_digest": [replies[0], corrupted(replies[1]), *replies[2:]],
        "restart_midstream": [*replies[:5], *restart[5:]],
    }
    controls = {name: negative(requests, rows, BOOT) for name, rows in mutations.items()}
    truncated = exchange(shell, BOOT, frames[0][:-1], expected_rc=2)
    if truncated != [b"ERR frame\n"]:
        raise ValueError("Truncated input accepted")
    record = {
        "ended_new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
        "scope": "Local Git-for-Windows shell worker and independent Python state model. Guest BusyBox execution, image integration, serial transport, timing and privilege separation remain unmeasured.",
        "status": "pass", "python_version": sys.version, "tools": tools,
        "sources": [hash_file(HERE/"b_worker.sh"), hash_file(Path(__file__).resolve())],
        "controls": controls, "restarted_worker_final": restart[-1].decode("ascii").rstrip(),
        "seed_hex": SEED.hex(), "final": last, "frame_bytes": 183, "max_frames_per_loop": 4096,
        "truncated_frame": {"status":"rejected", "stdout": truncated[0].decode("ascii"), "exit":2},
        "raw_ascii_exchange": [{"request": sent.decode("ascii"), "reply": got.decode("ascii")}
                               for sent, got in zip(frames, replies)],
    }
    with output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(record, file, indent=2)
        file.write("\n")
    print(json.dumps({"output": str(output), "sha256": hash_file(output)["sha256"], "final": last,
                      "negative_verdicts": list(controls), "status":"pass"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New path for the English offline control record")
    run(parser.parse_args().output.resolve())
