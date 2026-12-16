"""Shared trusted local operator identity, bounded inputs, and file writes."""

import argparse
import csv
import io
import math
import os
from pathlib import Path
import json
import subprocess

from reef._foundation import canonical, safe_directory


def current_principal():
    if os.name != "nt":
        return "uid:" + str(os.getuid())
    process = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True,
        capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
    rows = list(csv.reader(io.StringIO(process.stdout)))
    if len(rows) != 1 or len(rows[0]) != 2 or not rows[0][1].startswith("S-1-"):
        raise ValueError("Current operator unavailable")
    return "sid:" + rows[0][1]


def read_json(path):
    path = Path(path).absolute()
    safe_directory(path.parent)
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Redirected input")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate field")
            result[key] = value
        return result
    with path.open("rb") as stream:
        raw = stream.read(262145)
    if len(raw) > 262144:
        raise ValueError("Input too large")
    return json.loads(raw, object_pairs_hook=unique)


def write_new_json(path, value):
    with path.open("x", encoding="ascii") as stream:
        path.chmod(0o600)
        stream.write(canonical(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def bounded_seconds(value):
    value = float(value)
    if not math.isfinite(value) or not .1 <= value <= 3600:
        raise argparse.ArgumentTypeError("Expected seconds between 0.1 and 3600")
    return value


def parser():
    result = argparse.ArgumentParser(description='Local operator for the Reef-owned loop and the official Codex CLI.\n\nThe workspace capability is deliberately filesystem-only in this CLI. Trusted\nembeddings can inject a process runner with an independently enforced boundary.\n')
    result.add_argument("--root", type=Path, required=True, help="Private Reef agent profile")
    commands = result.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--workspace", type=Path, required=True)
    init.add_argument("--model", required=True, help="Account-visible model slug")
    init.add_argument("--max-steps", type=int, default=12)
    init.add_argument("--max-tool-calls", type=int, default=24)
    init.add_argument("--model-timeout-seconds", type=bounded_seconds, default=60)
    init.add_argument("--max-elapsed-seconds", type=bounded_seconds, default=300)
    init.add_argument("--max-total-tokens", type=int, default=32768)
    commands.add_parser("login", help="Link this profile to the current Codex CLI ChatGPT account")
    for action in ("logout", "status", "models", "probe", "read"):
        commands.add_parser(action)
    events = commands.add_parser("events")
    events.add_argument("--cursor", type=int, default=0)
    for action in ("run", "resume", "interrupt"):
        child = commands.add_parser(action)
        child.add_argument("--operation-id", required=True)
        child.add_argument("--wait-seconds", type=bounded_seconds, default=180)
        if action == "run":
            child.add_argument("--objective", required=True)
    return result
