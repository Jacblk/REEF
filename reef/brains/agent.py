"""Local operator for the Reef-owned loop and direct ChatGPT-plan OAuth.

The workspace capability is deliberately filesystem-only in this CLI. Trusted
embeddings can inject a process runner with an independently enforced boundary.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import time
from uuid import uuid4
import webbrowser

from reef._foundation import safe_directory
from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.members import MemberRegistry, MembersAdapter
from reef.brains import (AuthRequired, BrainConnection, BrainManager, BrainsAdapter,
                         CredentialBroker, ProtocolRegistry, RefreshUnknown)
from reef.brains._impl.operator import current_principal, read_json, write_new_json, bounded_seconds
from reef.brains._impl.harness import ReefAgentBackend
from reef.brains._impl.openai_oauth import OpenAIPlanOAuth
from reef.brains.contracts import ModelStepError


FORMAT = "reef-agent-operator-v1"


def direct_model(root):
    from reef.brains._impl.responses_model import OpenAIResponsesModel
    broker = CredentialBroker()
    try:
        oauth_profile(root).bind(broker, "reef-openai")
    except AuthRequired:
        # Read and recovery inspection remain available without credentials.
        pass
    return OpenAIResponsesModel(broker)


def oauth_profile(root):
    configuration = read_json(root / "operator.json")
    directory = safe_directory(configuration.get("oauth_profile", root / "oauth"))
    return OpenAIPlanOAuth(directory)


def profile_at(root, principal):
    root = safe_directory(root)
    profile = read_json(root / "operator.json")
    if (profile.get("format") != FORMAT or profile.get("principal") != principal
            or profile.get("enabled") is not True):
        raise PermissionError("Operator profile unavailable")
    safe_directory(profile["workspace"])
    return profile


def initialize(options, principal):
    workspace = safe_directory(options.workspace)
    root = options.root.absolute()
    safe_directory(root.parent)
    if (not 1 <= options.max_steps <= 1000 or not 1 <= options.max_tool_calls <= 10000
            or not 1 <= options.max_total_tokens <= 10000000
            or not .05 <= options.model_timeout_seconds <= 120):
        raise ValueError("Invalid agent budget")
    if workspace == root or root in workspace.parents or workspace in root.parents:
        raise ValueError("Workspace and private profile must be separate")
    auth_root = safe_directory(options.oauth_profile) if options.oauth_profile else root / "oauth"
    if auth_root == workspace or workspace in auth_root.parents or auth_root in workspace.parents:
        raise ValueError("OAuth profile and workspace must be separate")
    root.mkdir(mode=0o700)
    MemberRegistry.provision(root / "members", max_members=1, max_active=1,
                             max_retention_seconds=2678400)
    BrainManager.provision(root / "brains")
    ReefAgentBackend.provision(root / "harness")
    (root / "tool-operations").mkdir(mode=0o700)
    OpenAIPlanOAuth(auth_root)
    profile = {"format": FORMAT, "principal": principal, "enabled": True,
               "profile_id": uuid4().hex, "create_operation": uuid4().hex,
               "oauth_profile": str(auth_root),
               "workspace": str(workspace), "model": options.model,
               "max_steps": options.max_steps, "max_tool_calls": options.max_tool_calls,
               "timeout_seconds": options.model_timeout_seconds,
               "max_elapsed_seconds": options.max_elapsed_seconds,
               "max_total_tokens": options.max_total_tokens}
    # Persist the original creation identity before admission; initialization is
    # never allowed to overwrite a partially initialized or existing profile.
    write_new_json(root / "operator.json", profile)
    members = MemberRegistry(root / "members", authorize=lambda *_: True)
    context = Context(principal, "members:" + members.config["registry_id"], str(uuid4()))
    session = Session(context, [MembersAdapter(context, members)], authorize=lambda *_: True)
    created = session.execute("members", {"version": 1, "action": "create",
        "operation_id": profile["create_operation"], "arguments": {
            "name": "Reef agent", "initial_note": "Work within the delegated workspace and current capabilities.",
            "storage_bytes": 1048576, "retention_seconds": 2678400}})
    if created["status"] != "known":
        return created
    member_id = created["result"]["member"]["member_id"]
    return {"status": "known", "result": {"member_id": member_id,
        "protocol": "reef_agent", "execution_kind": "reef_loop", "process_tools": False}}


def _member_id(members, context, profile):
    original = members.lookup(context, profile["create_operation"])
    if original.status != "known":
        raise ValueError("Original member creation unresolved")
    return original.result["member"]["member_id"]


def execute(options, principal, profile, *, model=None):
    root = options.root

    def current():
        value = profile_at(root, principal)
        if value != profile:
            raise PermissionError("Operator delegation changed")
        return value

    def member_authority(ctx, capability, action, arguments, operation_id):
        current()
        return capability == "members" and action in {"read", "lookup"} and ctx.principal == principal

    members = MemberRegistry(root / "members", authorize=member_authority)
    context = Context(principal, "members:" + members.config["registry_id"], str(uuid4()))
    member_id = _member_id(members, context, profile)

    def authorize(ctx, capability, action, arguments, operation_id):
        current()
        return (ctx == context and capability == "brains" and
                (action == "lookup" or arguments is None or arguments.get("member_id") == member_id))

    def sessions(call):
        if call.member_id != member_id or call.context != context:
            raise PermissionError("Member binding unavailable")
        bound = Context(member_id, context.scope, context.guest_boot)

        def tool_authority(ctx, capability, action, arguments, operation_id):
            current()
            return (ctx == bound and ((capability == "tools" and action in {"discover", "connect", "lookup"})
                    or (capability == "workspace" and action in {"list", "read", "write", "lookup"})))

        def discover():
            current()
            return [WorkspaceAdapter(bound, profile["workspace"], journal_root=root / "tool-operations")]

        return Session(bound, [], authorize=tool_authority, discover=discover)

    if model is None:
        model = direct_model(root)
    backend = ReefAgentBackend(root / "harness", model=model, sessions=sessions)
    protocols = ProtocolRegistry()
    protocols.register("reef_agent", "1", "reef_loop", backend)
    budgets = {"max_model_steps": profile["max_steps"], "max_tool_calls": profile["max_tool_calls"]}
    budgets.update({key: profile[key] for key in ("timeout_seconds", "max_elapsed_seconds", "max_total_tokens")
                    if key in profile})
    connection = BrainConnection("reef-agent", 1, "OpenAI", "oauth", "reef-openai",
        "reef_agent", "1", "reef_loop", "remote", model=profile["model"],
        options=budgets,
        capabilities=("interrupt", "resume", "usage"))
    manager = BrainManager(root / "brains", members=members, connections=[connection],
                           protocols=protocols, authorize=authorize)
    session = Session(context, [BrainsAdapter(context, manager)], authorize=authorize)
    timed_out = []

    def wait(command):
        result = session.execute("brains", command)
        deadline = time.monotonic() + options.wait_seconds
        while ((result.get("result") or {}).get("operation_state") in {"queued", "running"}
               and time.monotonic() < deadline):
            time.sleep(.03)
            result = session.lookup(result["operation"])
        if (result.get("result") or {}).get("operation_state") in {"queued", "running"}:
            # A bounded CLI wait must stop new work, not silently keep dispatching
            # tools while executor shutdown waits for the active request.
            session.execute("brains", command_for_interrupt())
            timed_out.append(result)
        return result

    def command_for_interrupt():
        return {"version": 1, "action": "interrupt", "operation_id": uuid4().hex,
                "arguments": {"member_id": member_id, "generation": 1}}

    def command(action, arguments, operation_id):
        return {"version": 1, "action": action, "operation_id": operation_id,
                "arguments": {"member_id": member_id, **arguments}}

    try:
        if options.action == "read":
            return session.execute("brains", {"version": 1, "action": "read",
                                              "arguments": {"member_id": member_id}})
        if options.action == "events":
            return session.execute("brains", {"version": 1, "action": "events", "arguments": {
                "member_id": member_id, "generation": 1, "cursor": options.cursor, "limit": 32}})
        if options.action in {"resume", "interrupt"}:
            return wait(command(options.action, {"generation": 1}, options.operation_id))
        observed = session.execute("brains", {"version": 1, "action": "read",
                                              "arguments": {"member_id": member_id}})
        brain = observed["result"]["brain"]
        stable = lambda action: hashlib.sha256((profile["profile_id"] + action).encode()).hexdigest()[:32]
        if brain["state"] == "unbound":
            result = wait(command("bind", {"connection_id": "reef-agent", "revision": 1,
                                           "expected_generation": 0}, stable("bind")))
            if result["status"] != "known":
                return result
            brain = result["result"]["brain"]
        if brain["session_id"] is None:
            result = wait(command("open", {"generation": 1}, stable("open")))
            if (result.get("result") or {}).get("operation_state") != "ready":
                return result
        return wait(command("submit", {"generation": 1, "prompt": options.objective}, options.operation_id))
    except KeyboardInterrupt:
        session.execute("brains", command_for_interrupt())
        raise
    finally:
        manager.close()
        # Report the actual durable outcome after shutdown, rather than the
        # running snapshot captured when the CLI deadline expired.
        for observed in timed_out:
            latest = session.lookup(observed["operation"])
            observed.clear()
            observed.update(latest)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--root", type=Path, required=True, help="Private Reef agent profile")
    commands = result.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--workspace", type=Path, required=True)
    init.add_argument("--model", required=True, help="Account-visible model slug")
    init.add_argument("--oauth-profile", type=Path, help="Reuse an existing Reef OAuth registration without copying credentials")
    init.add_argument("--max-steps", type=int, default=12)
    init.add_argument("--max-tool-calls", type=int, default=24)
    init.add_argument("--model-timeout-seconds", type=bounded_seconds, default=60)
    init.add_argument("--max-elapsed-seconds", type=bounded_seconds, default=300)
    init.add_argument("--max-total-tokens", type=int, default=32768)
    login = commands.add_parser("login", help="Sign in with OpenAI OAuth")
    login.add_argument("--open-browser", action="store_true")
    login.add_argument("--wait-seconds", type=bounded_seconds, default=300)
    for action in ("logout", "status", "refresh", "models", "probe", "read"):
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


def run(options):
    principal = current_principal()
    options.root = options.root.absolute()
    if options.action == "init":
        return initialize(options, principal)
    profile = profile_at(options.root, principal)
    if options.action in {"run", "resume", "interrupt", "read", "events"}:
        return execute(options, principal, profile)
    oauth = oauth_profile(options.root)
    if options.action == "login":
        attempt = oauth.begin_login()
        try:
            print("OpenAI OAuth sign-in URL: " + attempt.public_url, flush=True)
            if options.open_browser:
                webbrowser.open(attempt.authorization_url)
            return {"status": "known", "result": attempt.finish(timeout_seconds=options.wait_seconds)}
        finally:
            attempt.close()
    if options.action == "logout":
        return {"status": "known", "result": oauth.logout()}
    if options.action == "status":
        return {"status": "known", "result": oauth.status()}
    if options.action == "refresh":
        return {"status": "known", "result": oauth.refresh()}
    model = direct_model(options.root)
    if options.action == "models":
        return {"status": "known", "result": {"models": model.catalog("reef-openai")}}
    step = model.step(model=profile["model"], credential_ref="reef-openai",
        input_items=[{"role": "user", "content": "Reply with exactly REEF_OK."}], tools=[],
        guard=lambda *_: profile_at(options.root, principal) == profile,
        timeout_seconds=30, max_response_bytes=131072)
    return {"status": "known", "result": {"response_completed": True,
        "output": step["output"], "usage": step.get("usage"), "model": profile["model"]}}


def main():
    options = parser().parse_args()
    try:
        result = run(options)
    except KeyboardInterrupt:
        result = {"status": "unknown", "reason": "operator_interrupted", "result": None}
    except (AuthRequired, RefreshUnknown, ModelStepError) as error:
        reason = error.reason if isinstance(error, ModelStepError) else str(error)
        if not re.fullmatch(r"[a-z0-9_]{1,100}", reason):
            reason = "credential_or_model_unavailable"
        uncertain = isinstance(error, RefreshUnknown) or getattr(error, "uncertain", False)
        result = {"status": "unknown" if uncertain else "rejected", "reason": reason, "result": None}
    except Exception:
        result = {"status": "rejected", "reason": "agent_configuration_or_access_unavailable", "result": None}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    state = (result.get("result") or {}).get("operation_state", (result.get("result") or {}).get("state"))
    return 0 if result["status"] == "known" and state not in {"failed", "auth_required", "held", "unknown", "running", "queued"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
