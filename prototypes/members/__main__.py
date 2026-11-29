"""Trusted local operator CLI for the bounded member prototype."""

import argparse
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from uuid import uuid4

from prototypes.capabilities import Context, Session
from prototypes.capabilities.members import MembersAdapter
from .registry import MemberRegistry, canonical


def current_principal():
    """Bind the operator to the actual OS account, not a caller-supplied name."""
    if os.name == "nt":
        output = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True,
            capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        rows = list(csv.reader(io.StringIO(output)))
        if len(rows) != 1 or len(rows[0]) != 2 or not rows[0][1].startswith("S-1-"):
            raise ValueError("Current Windows account is unavailable")
        return "sid:" + rows[0][1]
    return "uid:" + str(os.getuid())


def read_json(path):
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("Duplicate JSON field")
            result[name] = value
        return result
    path = Path(path).absolute()
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Redirected local input")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Local input too large")
    return json.loads(data, object_pairs_hook=unique)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--root", type=Path, required=True, help="Private registry directory")
    actions = result.add_subparsers(dest="action", required=True)
    initialize = actions.add_parser("init", help="Create a fresh registry for the current OS operator")
    initialize.add_argument("--max-members", type=int, default=8)
    initialize.add_argument("--capacity-bytes", type=int, default=8 * 1048576)
    initialize.add_argument("--max-active", type=int, default=1)
    initialize.add_argument("--max-retention-seconds", type=int, default=86400)
    create = actions.add_parser("create", help="Execute or resume the same original creation")
    create.add_argument("--operation-id", required=True)
    create.add_argument("--request", type=Path, required=True, help="JSON initial materials and retention request")
    read = actions.add_parser("read", help="Observe member metadata")
    read.add_argument("--member-id", required=True)
    activate = actions.add_parser("activate", help="Execute or reconcile the original first activation")
    activate.add_argument("--member-id", required=True)
    activate.add_argument("--operation-id", required=True)
    lookup = actions.add_parser("lookup", help="Observe an original operation without executing effects")
    lookup.add_argument("--operation-id", required=True)
    return result


def run(options):
    principal = current_principal()
    if options.action == "init":
        MemberRegistry.provision(options.root, max_members=options.max_members,
            capacity_bytes=options.capacity_bytes, max_active=options.max_active,
            max_retention_seconds=options.max_retention_seconds)
        registry = MemberRegistry(options.root, authorize=lambda *args: False)
        authority = {"format": "reef-member-local-authority-v1", "registry_id": registry.config["registry_id"],
            "principal": principal, "enabled": True, "actions": ["create", "read", "activate", "lookup"]}
        path = options.root / "authority.json"
        with path.open("x", encoding="ascii") as stream:
            path.chmod(0o600)
            stream.write(canonical(authority) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return {"status": "known", "result": {"registry_id": registry.config["registry_id"],
                "runtime_profile": "local-bootstrap-v1"}}

    def authorize(context, capability, action, arguments, operation_id):
        authority = read_json(options.root / "authority.json")
        return (set(authority) == {"format", "registry_id", "principal", "enabled", "actions"}
            and authority["format"] == "reef-member-local-authority-v1"
            and authority["registry_id"] == registry.config["registry_id"]
            and authority["principal"] == context.principal == principal
            and authority["enabled"] is True and type(authority["actions"]) is list
            and action in authority["actions"] and capability == "members")

    registry = MemberRegistry(options.root, authorize=authorize)
    # Context's historical guest_boot field carries this authenticated operator
    # session UUID here. It does not assert that an operator is a guest/member.
    context = Context(principal, "members:" + registry.config["registry_id"], str(uuid4()))
    session = Session(context, [MembersAdapter(context, registry)], authorize=authorize)
    if options.action == "lookup":
        return session.lookup({"principal": principal, "scope": context.scope, "capability": "members",
                               "version": 1, "operation_id": options.operation_id})
    arguments = read_json(options.request) if options.action == "create" else {"member_id": options.member_id}
    command = {"version": 1, "action": options.action, "arguments": arguments}
    if options.action != "read":
        command["operation_id"] = options.operation_id
    return session.execute("members", command)


def main():
    options = parser().parse_args()
    try:
        result = run(options)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, KeyError, TypeError):
        result = {"status": "rejected", "reason": "invalid_local_configuration_or_input", "result": None}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return {"known": 0, "rejected": 2, "unknown": 3}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
