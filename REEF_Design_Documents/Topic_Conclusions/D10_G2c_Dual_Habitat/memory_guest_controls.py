"""Compile and check the guest protocol on the local host without starting a guest."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import memory_guest_image as image


TRIAL = uuid.UUID(int=90).hex
BOOT = str(uuid.UUID(int=91))
NONCES = [uuid.UUID(int=i).hex for i in range(1, 9)]
BIND = f"{TRIAL} {BOOT}"
STEP = 64 * 1024  # Only the offline controls use this step size.


def protocol(binary):
    def command(verb, index, suffix=""):
        return f"{verb} {BIND} {NONCES[index]}{suffix}"

    lines = [f"CHALLENGE {NONCES[0]}", command("CAPS", 1), command("RUN", 2, " low"),
             command("RELEASE", 2, " " + NONCES[3]), command("HEALTH", 4),
             command("RUN", 5, " high"), command("RELEASE", 5, " " + NONCES[6]),
             command("HEALTH", 7), f"POWEROFF {NONCES[0]}"]
    def invoke(name, commands, *, success=False, override=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORY_TEST_")}
        if override:
            env[override] = "1"
        proc = subprocess.run([str(binary), "offline-kernel", BOOT],
                              input="\n".join(commands) + "\n", text=True, capture_output=True,
                              timeout=5, env=env)
        if (proc.returncode == 0) != success or proc.stderr:
            raise ValueError(f"{name} exit {proc.returncode}, stderr {proc.stderr!r}")
        rows = proc.stdout.splitlines()
        if rows[0] != "G2B-READY" or (f"G2B-POWEROFF {NONCES[0]}" in rows) != success:
            raise ValueError(f"{name} greeting or termination differs")
        return rows

    rows = iter(invoke("complete", lines, success=True))
    def exact(expected):
        actual = next(rows, None)
        if actual != expected:
            raise ValueError(f"Expected {expected!r}, received {actual!r}")

    exact("G2B-READY")
    exact(f"G2B-REPLY {NONCES[0]} offline-kernel {BOOT}")
    exact(f"MEM-CAPS {BIND} {NONCES[1]} {STEP} {32*STEP} {STEP} 250 33554432 30000")
    for run, rel, health, steps, mode in ((2, 3, 4, 1, "low"), (5, 6, 7, 32, "high")):
        bound = f"{BIND} {NONCES[run]} {mode}"
        exact(f"MEM-ACK {bound} 4096 {STEP * steps}")
        last = None
        for i in range(1, steps + 1):
            head, ns = next(rows).rsplit(" ", 1)
            if (head != f"MEM-BEGIN {bound} {i} {i*STEP} 268435456" or
                    (last is not None and int(ns) - last < 250_000_000)):
                raise ValueError("Unexpected requested step, reserve, byte count or pace")
            exact(f"MEM-STEP {bound} {i} {i*STEP} 268435456 {ns}")
            last = int(ns)
        exact(f"MEM-HOLD {bound} {steps*STEP}")
        exact(f"MEM-RELEASED {bound} {NONCES[rel]} {steps*STEP}")
        exact(f"MEM-HEALTH {BIND} {NONCES[health]}")
    exact(f"G2B-POWEROFF {NONCES[0]}")
    if next(rows, None) is not None:
        raise ValueError("Unexpected trailing serial output")

    invoke("early orderly closeout", [lines[0], lines[-1]], success=True)
    rejected = {
        "wrong boot": [lines[0], lines[1].replace(BOOT, str(uuid.UUID(int=200)))],
        "wrong trial": [*lines[:2], lines[2].replace(TRIAL, uuid.UUID(int=200).hex)],
        "unknown mode": [*lines[:2], lines[2].replace("low", "huge")],
        "high before low": [*lines[:2], lines[5]],
        "malformed command": [*lines[:2], lines[2] + " extra"],
        "overlong line": ["X" * 300],
        "nonce replay": [*lines[:2], lines[2].replace(NONCES[2], NONCES[1])],
        "release replay": [*lines[:3], lines[3].replace(NONCES[3], NONCES[1])],
        "wrong operation release": [*lines[:3], lines[3].replace(NONCES[2], NONCES[7])],
        "absent low health": [*lines[:4], lines[5]],
        "wrong poweroff": [lines[0], lines[-1].replace(NONCES[0], NONCES[7])],
    }
    for name, commands in rejected.items():
        invoke(name, commands)
    for name, env, expected, count in (("reserve", "MEMORY_TEST_SHORT_RESERVE", "reserve", STEP),
                                       ("page corruption", "MEMORY_TEST_CORRUPT", "verify", 32 * STEP)):
        observed = invoke(name, lines, override=env)
        if observed[-1] != f"MEM-ERROR {BIND} {NONCES[5]} high {expected} {count}":
            raise ValueError(f"{name} did not preserve the failing operation and byte count")
        if name == "reserve" and any(r.startswith(f"MEM-BEGIN {BIND} {NONCES[5]} high 2 ") for r in observed):
            raise ValueError("A step was announced after its reserve check failed")
    interrupted = invoke("first high step interrupted", lines, override="MEMORY_TEST_INTERRUPT")
    if not interrupted[-1].startswith(f"MEM-BEGIN {BIND} {NONCES[5]} high 1 {STEP} 268435456 "):
        raise ValueError("An interruption inside the first step lost its request or claimed progress")
    return ["complete", "early orderly closeout", *rejected, "reserve", "page corruption",
            "first high step interrupted"]


def check(cc="cc", base=None, guest_cc=None, target=None):
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        native = tmp / ("guest-controls.exe" if os.name == "nt" else "guest-controls")
        subprocess.run([str(cc), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-DMEMORY_OFFLINE_CONTROL", str(image.HERE / "memory_worker.c"),
                        "-o", str(native)], check=True, timeout=60)
        result = {"status": "pass", "scope": "Host-native protocol with synthetic timers and reserve, "
                  "real page tags at reduced allocation sizes", "cases": protocol(native)}
        if base is not None:
            base_data = base.read_bytes()
            worker, build = image.compile_worker(guest_cc or "cc", tmp, target)
            packed, metadata = image.build(base_data, worker)
            worker2, _ = image.compile_worker(guest_cc or "cc", tmp, target)
            if image.build(base_data, worker2)[0] != packed:
                raise ValueError("Second complete build differs")
            damaged = bytearray(base_data)
            damaged[-1] ^= 1
            for b, w in ((damaged, worker), (base_data, b"not an ELF file")):
                try:
                    image.build(b, w)
                except ValueError:
                    continue
                raise ValueError("Invalid image input passed validation")
            result["image"] = {**build, **metadata, "identical_builds": 2,
                               "linux_worker_execution": "not run"}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default="cc", help="Native compiler for protocol controls")
    parser.add_argument("--base", type=Path, help="Also verify two reproducible guest image builds")
    parser.add_argument("--guest-cc", help="Static x86-64 Linux userspace compiler for --base")
    parser.add_argument("--target", help="Optional Clang guest target triple")
    args = parser.parse_args()
    print(json.dumps(check(args.cc, args.base, args.guest_cc, args.target), sort_keys=True))
