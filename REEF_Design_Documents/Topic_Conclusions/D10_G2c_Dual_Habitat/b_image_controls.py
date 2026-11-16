"""Check the built image and exercise its shell relay offline, without booting a guest."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from zoneinfo import ZoneInfo

import b_work_verify as model
import build_b_initramfs as builder


HERE = Path(__file__).resolve().parent
ADAPTER = """
. ./b_worker.sh
. ./b-guest-init
b_challenge synthetic-kernel "$1" || exit 2
b_serve "$1" "$2" || exit 3
b_closeout "$final_state" <"$2/closeout.in" >"$2/closeout.out" || exit 4
"""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def exchange(shell, work, closeout, scratch):
    with tempfile.TemporaryDirectory(dir=scratch) as temporary:
        directory = Path(temporary)
        (directory / "closeout.in").write_bytes(closeout)
        env = model.legacy_free_env(shell.parent)
        with subprocess.Popen(
            [str(shell), "-c", ADAPTER, "offline-B", str(model.BOOT), str(directory)],
            cwd=HERE, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as proc:
            proc.stdin.write(work)
            proc.stdin.flush()
            try:
                rc = proc.wait(timeout=10)  # The work input stays open until the relay exits.
            except subprocess.TimeoutExpired:
                proc.stdin.close()
                proc.kill()
                raise
            result = {
                "work_input_ascii": work.decode("ascii"),
                "work_output_ascii": proc.stdout.read().decode("ascii"),
                "closeout_input_ascii": closeout.decode("ascii"),
                "stderr_ascii": proc.stderr.read().decode("ascii"),
                "exit": rc,
            }
        output = directory / "closeout.out"
        result["closeout_output_ascii"] = output.read_bytes().decode("ascii") if output.exists() else ""
        return result


def run(image, busybox, out):
    shell = Path(shutil.which("git.exe")).resolve().parents[1] / "usr" / "bin" / "sh.exe"
    binary = busybox.read_bytes()
    actual = image.read_bytes()
    if builder.build(binary) != actual or builder.build(binary) != actual:
        raise ValueError("Rebuild differs from the retained image")
    requests = [model.Request(op, seq, model.fixture_nonce(label)) for op, seq, label in
                [("I", 0, "init"), ("W", 1, "one"), ("W", 2, "two"), ("R", 0, "final")]]
    digest = hashlib.sha256(b"REEF-G2C-B/v1\0" + model.TRIAL.bytes + model.BOOT.bytes + model.SEED).digest()
    for req in requests[1:-1]:
        digest = hashlib.sha256(digest + req.index.to_bytes(8, "big") + req.nonce).digest()
    fields = f"{model.TRIAL.hex} {model.BOOT.hex} {2:016x} {requests[-1].nonce.hex()} 2 {digest.hex()}"
    closeout = f"POWEROFF {fields}\n".encode("ascii")
    nonce = model.fixture_nonce("boot").hex()
    handshake = f"CHALLENGE {nonce}\n".encode("ascii")
    expected = ["G2C-B-READY\n", f"G2C-B-REPLY {nonce} synthetic-kernel {model.BOOT}\n"]
    # Put a valid W and a valid closeout on the work stream after final readback.
    # The closed worker must send no further reply, and only the second input may close B.
    queued = model.Request("W", 3, model.fixture_nonce("late")).frame(model.BOOT) + closeout
    work = handshake + b"".join(req.frame(model.BOOT) for req in requests) + queued
    wrong = closeout.replace(digest.hex().encode("ascii"), b"0" * 64)
    cases = {}
    for label, command, want_rc in [("matched_closeout", closeout, 0),
                                    ("mismatched_digest", wrong, 4), ("work_port_only", b"", 4)]:
        result = exchange(shell, work, command, out.parent)
        lines = result["work_output_ascii"].splitlines(keepends=True)
        if lines[:2] != expected or result["exit"] != want_rc or result["stderr_ascii"]:
            raise ValueError(f"Unexpected boot or relay result in {label}: {result}")
        final = model.verify(requests, [line.encode("ascii") for line in lines[2:]], model.BOOT)
        ack = f"G2C-B-POWEROFF {fields}\n" if want_rc == 0 else ""
        if result["closeout_output_ascii"] != ack or final["digest"] != digest.hex():
            raise ValueError(f"Unexpected final state or closeout in {label}: {result}")
        cases[label] = result
    rejected = exchange(shell, b"CHALLENGE xyz\n", closeout, out.parent)
    if (rejected["exit"], rejected["work_output_ascii"], rejected["closeout_output_ascii"],
            rejected["stderr_ascii"]) != (2, "G2C-B-READY\n", "", ""):
        raise ValueError(f"Invalid challenge accepted: {rejected}")
    cases["invalid_boot_challenge"] = rejected
    for script in ["b-guest-init", "b_worker.sh"]:
        subprocess.run([str(shell), "-n", script], check=True, cwd=HERE)
    sources = [HERE / name for name in ("b-guest-init", "b_worker.sh", "build_b_initramfs.py",
                                         "b_work_verify.py", "b_image_controls.py")]
    record = {
        "status": "pass",
        "ended_new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
        "scope": "Windows Git shell functions and real local FIFOs, synthetic guest kernel and boot ID, independent Python state calculation, offline image rebuild. The guest PID 1, guest BusyBox, UARTs, KVM, actual poweroff, ACLs and deadlines require live verification.",
        "transport": "Work stdin remained open until process exit in every case. A separate local file supplied closeout input. The offline driver never calls the poweroff syscall.",
        "image": {"name": image.name, "bytes": len(actual), "sha256": sha256(actual),
                  "additional_byte_identical_builds": 2},
        "inputs_and_tools": [model.hash_file(f) for f in [*sources, builder.G2B_BUILDER, busybox, shell]],
        "cases": cases,
    }
    with out.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, indent=2)
        stream.write("\n")
    print(f"{sha256(out.read_bytes())}  {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["image", "busybox", "out"]:
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    run(args.image, args.busybox, args.out)
