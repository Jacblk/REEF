"""Trusted local operator entry point for Reef's Codex app-server connection."""

import argparse
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from uuid import uuid4
import webbrowser

from reef._foundation import canonical, safe_directory
from reef.capabilities import Context, Session
from reef.members import MemberRegistry
from reef.brains import BrainConnection, BrainManager, BrainsAdapter, ProtocolRegistry
from reef.brains._impl.codex import CodexAppServer
from reef.brains._impl.codex_backend import CodexAppServerBackend


FORMAT = "reef-codex-operator-v1"
ACTIONS = frozenset({"bind", "open", "submit", "read", "events", "interrupt", "resume", "lookup"})
MEMBER_ID = re.compile(r"[0-9a-f]{32}")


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


def load_profile(root, principal):
    root = safe_directory(root)
    value = read_json(root / "operator.json")
    fields = {"format", "profile_id", "principal", "enabled", "actions", "members", "command",
              "model", "timeout_seconds", "turn_timeout_seconds"}
    if (type(value) is not dict or set(value) != fields or value["format"] != FORMAT
            or value["principal"] != principal or type(value["enabled"]) is not bool
            or type(value["profile_id"]) is not str or not MEMBER_ID.fullmatch(value["profile_id"])
            or type(value["actions"]) is not list or not set(value["actions"]) <= ACTIONS
            or type(value["members"]) is not dict):
        raise ValueError("Invalid operator profile")
    for registry_id, members in value["members"].items():
        if (not MEMBER_ID.fullmatch(registry_id) or type(members) is not list
                or any(type(item) is not str or not MEMBER_ID.fullmatch(item) for item in members)):
            raise ValueError("Invalid member authorization")
    return value


def write_new_json(path, value):
    with path.open("x", encoding="ascii") as stream:
        path.chmod(0o600)
        stream.write(canonical(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def initialize(options, principal):
    executable = options.codex_executable or shutil.which("codex")
    if not executable or not Path(executable).is_absolute() or not Path(executable).is_file():
        raise ValueError("Codex executable unavailable")
    root = options.root.absolute()
    safe_directory(root.parent)
    root.mkdir(mode=0o700)
    for name in ("codex-home", "workspace"):
        (root / name).mkdir(mode=0o700)
    BrainManager.provision(root / "store")
    profile = {"format": FORMAT, "profile_id": uuid4().hex, "principal": principal,
        "enabled": True, "actions": sorted(ACTIONS), "members": {}, "model": options.model,
        "command": [str(executable), "app-server", "--listen", "stdio://", "-c", 'model_provider="openai"',
                    "-c", 'cli_auth_credentials_store="file"'],
        "timeout_seconds": 30, "turn_timeout_seconds": 120}
    write_new_json(root / "operator.json", profile)
    return {"status": "known", "result": {"profile_id": profile["profile_id"],
        "protocol": "codex_app_server", "authorized_members": 0}}


def connection(root, profile):
    return BrainConnection("codex", 1, "OpenAI", "oauth", "codex-managed", "codex_app_server", "2",
        "external_runtime", "local", model=profile["model"], options={
            "command": profile["command"], "cwd": str(safe_directory(root / "workspace")),
            "codex_home": str(safe_directory(root / "codex-home")),
            "timeout_seconds": profile["timeout_seconds"],
            "turn_timeout_seconds": profile["turn_timeout_seconds"]},
        capabilities=("streaming", "interrupt", "resume"))


def enabled_profile(root, principal, original):
    current = load_profile(root, principal)
    pinned = ("profile_id", "command", "model", "timeout_seconds", "turn_timeout_seconds")
    if not current["enabled"] or any(current[key] != original[key] for key in pinned):
        raise PermissionError("Operator profile disabled or changed")
    return current


def member_registry(root, principal, check_member):
    root = safe_directory(root)
    def authorize(context, capability, action, arguments, operation_id):
        authority = read_json(root / "authority.json")
        return (capability == "members" and action == "read" and context.principal == principal
            and type(authority) is dict and authority.get("format") == "reef-member-local-authority-v1"
            and authority.get("registry_id") == registry.config["registry_id"]
            and authority.get("principal") == principal and authority.get("enabled") is True
            and type(authority.get("actions")) is list and "read" in authority["actions"]
            and check_member(registry.config["registry_id"], arguments["member_id"]))
    registry = MemberRegistry(root, authorize=authorize)
    return registry


def allow_member(options, principal, profile):
    if not MEMBER_ID.fullmatch(options.member_id):
        raise ValueError("Invalid member identity")
    enabled_profile(options.root, principal, profile)
    registry = member_registry(options.members_root, principal, lambda *_: True)
    context = Context(principal, "members:" + registry.config["registry_id"], str(uuid4()))
    observed = registry.execute(context, "read", {"member_id": options.member_id}, None)
    if observed.status != "known" or observed.result["member"]["identity_state"] != "registered":
        raise PermissionError("Member unavailable")
    profile = enabled_profile(options.root, principal, profile)
    previous = json.loads(canonical(profile))
    allowed = profile["members"].setdefault(registry.config["registry_id"], [])
    if options.member_id not in allowed:
        allowed.append(options.member_id)
        # The current OS operator owns this local policy. Replace atomically and
        # recheck its original bytes to avoid silently losing a concurrent edit.
        path = options.root / "operator.json"
        temporary = options.root / ("operator-" + uuid4().hex + ".tmp")
        try:
            write_new_json(temporary, profile)
            if read_json(path) != previous:
                raise ValueError("Concurrent profile edit")
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
    return {"status": "known", "result": {"member_id": options.member_id, "authorized": True}}


def account_action(options, principal, profile):
    enabled_profile(options.root, principal, profile)
    configured = connection(options.root, profile)
    CodexAppServerBackend().validate(configured)
    client = CodexAppServer(profile["command"], str(options.root / "workspace"),
        str(options.root / "codex-home"), timeout_seconds=profile["timeout_seconds"])
    login_id = None
    try:
        client.start()
        account = client.account()
        if options.action == "status" or (account["authenticated"] and account["auth_type"] == "chatgpt"):
            return {"status": "known", "result": account}
        enabled_profile(options.root, principal, profile)
        login = client.login_start()
        login_id = login["login_id"]
        print("Open this URL in your browser and complete ChatGPT sign-in:\n" + login["auth_url"], flush=True)
        if options.open_browser:
            webbrowser.open(login["auth_url"])
        if not client.wait_login(login_id, timeout_seconds=options.wait_seconds):
            return {"status": "rejected", "reason": "login_not_completed", "result": None}
        account = client.account()
        if not account["authenticated"] or account["auth_type"] != "chatgpt":
            return {"status": "rejected", "reason": "chatgpt_login_unconfirmed", "result": None}
        login_id = None
        return {"status": "known", "result": account}
    finally:
        try:
            if login_id is not None:
                client.login_cancel(login_id)
        finally:
            client.close()


def operation_ref(context, operation_id):
    return {"principal": context.principal, "scope": context.scope, "capability": "brains",
            "version": 1, "operation_id": operation_id}


def execute(options, principal, profile):
    def permitted(registry_id, member_id):
        current = enabled_profile(options.root, principal, profile)
        return member_id in current["members"].get(registry_id, [])
    members = member_registry(options.members_root, principal, permitted)
    context = Context(principal, "members:" + members.config["registry_id"], str(uuid4()))
    def authorize(ctx, capability, action, arguments, operation_id):
        current = enabled_profile(options.root, principal, profile)
        return (ctx == context and capability == "brains" and action in current["actions"]
            and (action == "lookup" or (type(arguments) is dict
                and permitted(members.config["registry_id"], arguments.get("member_id")))))
    backend = CodexAppServerBackend()
    protocols = ProtocolRegistry()
    protocols.register("codex_app_server", "2", "external_runtime", backend)
    manager = BrainManager(options.root / "store", members=members, connections=[connection(options.root, profile)],
                           protocols=protocols, authorize=authorize)
    session = Session(context, [BrainsAdapter(context, manager)], authorize=authorize)
    try:
        if options.action == "lookup":
            return session.lookup(operation_ref(context, options.operation_id))
        commands = read_json(options.request)
        batch = type(commands) is list
        if not batch:
            commands = [commands]
        if not 1 <= len(commands) <= 16 or any(type(command) is not dict for command in commands):
            raise ValueError("Expected one command or a bounded command array")
        results = []
        for command in commands:
            observed = session.execute("brains", command)
            deadline = time.monotonic() + options.wait_seconds
            while (observed["status"] == "known" and observed.get("operation") is not None
                   and observed.get("result", {}).get("operation_state") in {"running", "queued", "waiting_permission"}
                   and time.monotonic() < deadline):
                time.sleep(.03)
                observed = session.lookup(operation_ref(context, command["operation_id"]))
            results.append(observed)
            state = (observed.get("result") or {}).get("operation_state")
            if observed["status"] != "known" or state in {"failed", "cancelled", "auth_required", "unknown", "running", "queued", "waiting_permission"}:
                break
    finally:
        # Closing the runtime first releases blocked adapter calls before joining
        # manager workers. It is not evidence of successful remote cancellation.
        backend.close()
        manager.close()
    # A CLI wait deadline does not leave a background runtime alive. Observe
    # the manager's settled outcome after shutdown instead of returning the
    # earlier running snapshot as though work were continuing.
    for index, observed in enumerate(results):
        if ((observed.get("result") or {}).get("operation_state")
                in {"running", "queued", "waiting_permission"} and observed.get("operation")):
            results[index] = session.lookup(observed["operation"])
    if batch:
        return {"status": results[-1]["status"], "result": {"operations": results}}
    return results[0]


def bounded_seconds(value):
    value = float(value)
    if not math.isfinite(value) or not .1 <= value <= 3600:
        raise argparse.ArgumentTypeError("Expected seconds between 0.1 and 3600")
    return value


def login_seconds(value):
    value = bounded_seconds(value)
    if value > 900:
        raise argparse.ArgumentTypeError("Expected login seconds between 0.1 and 900")
    return value


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--root", type=Path, required=True, help="Private Reef Codex profile directory")
    commands = result.add_subparsers(dest="action", required=True)
    initialize_parser = commands.add_parser("init", help="Create an isolated Codex profile and brain store")
    initialize_parser.add_argument("--codex-executable")
    initialize_parser.add_argument("--model", default="")
    commands.add_parser("status", help="Read runtime account status without inference")
    login = commands.add_parser("login", help="Complete Codex-managed ChatGPT OAuth")
    login.add_argument("--open-browser", action="store_true")
    login.add_argument("--wait-seconds", type=login_seconds, default=300)
    allow = commands.add_parser("allow-member", help="Authorize one existing member in this profile")
    allow.add_argument("--members-root", type=Path, required=True)
    allow.add_argument("--member-id", required=True)
    run = commands.add_parser("execute", help="Execute one brain command or an ordered command array")
    run.add_argument("--members-root", type=Path, required=True)
    run.add_argument("--request", type=Path, required=True)
    run.add_argument("--wait-seconds", type=bounded_seconds, default=180)
    lookup = commands.add_parser("lookup", help="Read an original durable operation without starting Codex")
    lookup.add_argument("--members-root", type=Path, required=True)
    lookup.add_argument("--operation-id", required=True)
    return result


def run(options):
    principal = current_principal()
    options.root = options.root.absolute()
    if options.action == "init":
        return initialize(options, principal)
    profile = load_profile(options.root, principal)
    if options.action == "allow-member":
        return allow_member(options, principal, profile)
    if options.action in {"status", "login"}:
        return account_action(options, principal, profile)
    return execute(options, principal, profile)


def main():
    options = parser().parse_args()
    try:
        result = run(options)
    except KeyboardInterrupt:
        result = {"status": "unknown", "reason": "operator_interrupted", "result": None}
    except Exception:
        # Runtime diagnostics and OAuth failures may contain credentials or URLs.
        # Keep the operator result bounded and avoid echoing raw exception text.
        result = {"status": "rejected", "reason": "invalid_configuration_or_runtime_unavailable", "result": None}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    return {"known": 0, "rejected": 2, "unknown": 3}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
