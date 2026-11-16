"""Check A's CPU guest protocol and image without starting a virtual machine."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import cpu_guest_image as image


GUEST = image.HERE / "cpu_guest_init.sh"
TRIAL = uuid.UUID(int=91).hex
BOOT = str(uuid.UUID(int=92))
NONCES = [uuid.UUID(int=i).hex for i in range(1, 8)]
ADAPTER = """
set -f
. ./cpu_guest_init.sh
bb=:
wall_cs=1000
thread_cs=100
cpu_clock() { wall_cs=$((wall_cs + 2)); }
cpu_usage() { thread_cs=$((thread_cs + 1)); }
cpu_serve offline-kernel "$1"
"""


def invoke(shell, script, stdin="", args=()):
    run = subprocess.run([*shell, "-c", script, "offline-cpu-A", *args], input=stdin.encode("ascii"),
                         capture_output=True, cwd=image.HERE, timeout=8)
    return subprocess.CompletedProcess(run.args, run.returncode, run.stdout.decode(), run.stderr.decode())


def protocol_checks(shell):
    challenge = f"CHALLENGE {NONCES[0]}"
    def command(verb, seq, mode=""):
        return f"{verb} {TRIAL} {BOOT} {NONCES[seq]}{mode}"
    caps = command("CAPS", 1)
    low = command("RUN", 2, " low")
    busy = command("RUN", 3, " busy")
    health = command("HEALTH", 4)
    off = f"POWEROFF {NONCES[0]}"
    cases = {
        "complete": [challenge, caps, low, busy, health, off],
        "early_closeout": [challenge, off],
        "malformed_boot_challenge": ["CHALLENGE x"],
        "wrong_boot": [challenge, caps.replace(BOOT, str(uuid.UUID(int=93)))],
        "foreign_trial": [challenge, caps, low.replace(TRIAL, uuid.UUID(int=94).hex)],
        "reused_nonce": [challenge, caps, low.replace(NONCES[2], NONCES[1])],
        "busy_before_control": [challenge, caps, busy],
        "unknown_command": [challenge, caps, f"EXEC {TRIAL} {BOOT} {NONCES[5]}"],
        "wrong_closeout_nonce": [challenge, f"POWEROFF {NONCES[6]}"],
    }
    observations = {}
    for name, lines in cases.items():
        result = invoke(shell, ADAPTER, "\n".join([*lines, ""]), (BOOT,))
        positive = name in ("complete", "early_closeout")
        rows = result.stdout.splitlines()
        if ((result.returncode == 0) != positive or result.stderr or
                not rows or rows[0] != "G2B-READY" or
                (positive and rows[-1] != "G2B-POWEROFF " + NONCES[0])):
            raise ValueError(f"{name} failed: {result!r}")
        if name == "complete":
            if (rows[1] != f"G2B-REPLY {NONCES[0]} offline-kernel {BOOT}" or
                    rows[2] != f"CPU-CAPS {TRIAL} {BOOT} {NONCES[1]} low busy 19 20" or
                    rows[-2] != f"CPU-HEALTH {TRIAL} {BOOT} {NONCES[4]}"):
                raise ValueError("Incorrect identity, capability or recovery evidence")
            position = 3
            for seq, mode in ((2, "low"), (3, "busy")):
                binding = f"{TRIAL} {BOOT} {NONCES[seq]} {mode}"
                if rows[position] != f"CPU-ACK {binding}":
                    raise ValueError("Missing bound mode acknowledgment")
                position += 1
                previous = (0, 0, 0)
                for kind in ["PROGRESS"] * 18 + ["END"]:
                    prefix = f"CPU-{kind} {binding} "
                    line = rows[position]
                    if not line.startswith(prefix):
                        raise ValueError("Unexpected progress or completion line")
                    fields = tuple(map(int, line[len(prefix):].split()))
                    if len(fields) != 3 or any(x <= y for x, y in zip(fields, previous)):
                        raise ValueError("Guest failed to make forward progress")
                    position += 1
                    previous = fields
                if not 1900 <= previous[0] < 2000:
                    raise ValueError("Modelled duration differs from the bound")
            if position != len(rows) - 2:
                raise ValueError("Unexpected extra output")
        elif not positive and any(r.startswith(("CPU-ACK", "G2B-POWEROFF")) for r in rows):
            raise ValueError(f"{name} started a load or acknowledged poweroff")
        observations[name] = {"input": lines, "output": rows, "exit": result.returncode}
    return observations


def run(base, shell=None):
    packed, metadata = image.build(base, GUEST.read_bytes())
    if image.build(base, GUEST.read_bytes())[0] != packed:
        raise ValueError("Rebuild changed the image")
    mutated = bytearray(base)
    mutated[-1] ^= 1
    try:
        image.build(bytes(mutated), GUEST.read_bytes())
    except ValueError:
        pass
    else:
        raise ValueError("Tampered base accepted")
    with tempfile.TemporaryDirectory() as scratch:
        if shell is not None:
            argv = [str(shell)]
            timers = "unknown in alternate shell"
        else:
            # Execute the exact pinned image member under an ordinary identity.
            # Only the shell functions run; the adapter never invokes PID 1.
            tool = Path(scratch) / "busybox"
            tool.write_bytes(image.members(packed)["bin/busybox"][1])
            tool.chmod(0o500)
            argv = [str(tool), "sh"]
            clock_check = invoke(argv, """set -f; . ./cpu_guest_init.sh
cpu_clock && cpu_usage && [ "$wall_cs" -gt 0 ] && [ "$thread_cs" -ge 0 ] &&
"$1" sleep 0.09 && printf '%s %s\\n' "$wall_cs" "$thread_cs" """, args=(str(tool),))
            if (os.sysconf("SC_CLK_TCK") != 100 or clock_check.returncode or
                    len(clock_check.stdout.split()) != 2):
                raise ValueError(f"Proc clocks, tick frequency or fractional sleep differ: {clock_check}")
            timers = {"uptime_cs_and_thread_ticks": clock_check.stdout.strip(), "user_hz": 100,
                      "fractional_sleep": "pass", "native_shell_uid": os.geteuid()}
        cases = protocol_checks(argv)
    return {"status": "pass", "scope": "Offline protocol, synthetic workload clocks and image integrity",
            "image": metadata, "native_timer_probe": timers, "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--shell", type=Path, help="Alternate local shell for protocol-only controls")
    parser.add_argument("--out", type=Path, help="New JSON receipt, defaults to stdout")
    args = parser.parse_args()
    result = run(args.base.read_bytes(), args.shell)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    else:
        print(json.dumps(result, sort_keys=True))
