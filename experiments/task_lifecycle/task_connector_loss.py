"""Same-boot handoff of a live guest awaiting its original decision receipt."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from experiments.task_lifecycle.rules import RulesAdapter
from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_cognition import CognitionAdapter, PROJECTION
from experiments.task_lifecycle.task_evidence import Evidence, source_inventory
from experiments.task_lifecycle.task_live_terminal import terminal_authority
from experiments.task_lifecycle.task_memory import CONTROLLER_LABELS, MemoryAdapter, TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_protocol import guest_init
from experiments.task_lifecycle.task_recovery import observe_outer_boot, outer_boot_matches, process_start
from experiments.task_lifecycle.task_rules import FrozenTaskRule, build_rule, rule_reference
from experiments.task_lifecycle.task_workflow import a_worker, digest, operation_id
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.legacy.g4_cognition.trial_windows import WindowStore, live_boot


def run_connector_session(root, *, binding, transport, session, deadline_ns, authority, inject_fault=False):
    """Dispatch only guest requests. The connector owns the resumable wire protocol."""
    from experiments.task_lifecycle.connector_transport import ConnectorPair

    evidence = Evidence(root, existing=True)
    journal = "supervisor.jsonl"
    (evidence.path / journal).touch(mode=0o600, exist_ok=False)
    pid = os.getpid()
    start = process_start(pid)
    context = session.context
    if start is None or context != Context("B", binding["scope"], binding["guest_boot"]):
        raise ValueError("Supervisor or authenticated Session binding differs")
    if binding["scope"] != binding["run_id"] + ":" + binding["reef_boot"] or binding["visit"] != 1:
        raise ValueError("Unexpected connector run or visit")
    boot = {**binding, "outer_boot_observation": observe_outer_boot(binding["reef_boot"])}

    def record(kind, **fields):
        evidence.append(journal, {"kind": kind, "ns": time.time_ns(), "pid": pid,
                                  "process_start": start, **fields})

    def current():
        return time.time_ns() < deadline_ns and authority() and outer_boot_matches(boot)

    def check_current():
        if not current():
            raise ValueError("Original authority, boot or deadline no longer permits handoff")

    def guest_identity():
        guest_pid = transport["guest_pid"]
        observed = process_start(guest_pid)
        if observed is None or observed != transport["process_start"]:
            raise ValueError("Original guest process identity changed")
        return {"guest_pid": guest_pid, "guest_process_start": observed,
                **{key: binding[key] for key in ("guest_boot", "reef_boot", "unit", "invocation")}}

    pair = ConnectorPair(root, deadline_ns=deadline_ns)
    seen = set()
    resumed = False
    decision = operation_id(binding["task_id"], "memory:decision")
    try:
        check_current()
        pair.start(transport, binding)
        while True:
            check_current()
            correlation, request = pair.next_request()
            if correlation is None:
                if ((inject_fault and not resumed) or len(seen) != 7
                        or request != {"state": "declined", "reason": None, "next_opportunity": None}):
                    raise ValueError("Original guest did not complete the terminal handoff")
                pair.finish()
                record("outcome", state=request["state"], guest_boot=binding["guest_boot"])
                return request
            if correlation in seen or len(seen) >= 7:
                raise ValueError("Duplicate request or terminal request budget exhausted")
            seen.add(correlation)
            check_current()
            method = request["method"]
            command = request.get("command", {})
            operation = command.get("operation_id")
            is_decision = operation == decision
            if operation is not None and not (
                    is_decision and len(seen) == 6 and method == "execute"
                    and request["capability"] == "memory" and command["action"] == "transition"
                    and command["arguments"]["event"] == "decision"
                    and command["arguments"]["data"]["choice"] == "decline"):
                raise ValueError("Unexpected effect in the terminal connector profile")
            record("dispatch", correlation=correlation, request_sha=digest(request), operation=operation)
            if method == "describe":
                response = session.describe()
            elif method == "execute":
                response = session.execute(request["capability"], command)
            elif method == "lookup":
                response = session.lookup(request["reference"])
            else:
                raise ValueError("Unsupported guest request")
            record("response", correlation=correlation, response_sha=digest(response))
            if is_decision and (response.get("status") != "known"
                                or response["result"]["receipt"]["operation_id"] != decision):
                raise ValueError("Original decision receipt is unavailable")
            if not (is_decision and inject_fault):
                pair.answer(correlation, response, before_delivery=check_current)
                continue
            pair.hold_answer(correlation, response)
            record("held", correlation=correlation, **guest_identity())
            check_current()
            pair.replace(before_delivery=check_current)
            check_current()
            record("resumed", correlation=correlation, **guest_identity())
            resumed = True
    except (ValueError, OSError, TimeoutError, RuntimeError, EOFError, sqlite3.Error) as error:
        outcome = {"state": "unknown", "next_opportunity": None, "reason": str(error)[:240]}
        record("outcome", state="unknown", reason=outcome["reason"], guest_boot=binding["guest_boot"])
        return outcome
    finally:
        pair.close()


def run_local(out):
    """Run one actual shell with substituted local identities and no model backend."""
    from experiments.task_lifecycle.connector_bridge import start_local_bridge

    out = Path(out).absolute()
    evidence = Evidence(out)
    run_id, task_id = uuid4().hex, uuid4().hex
    reef_boot = live_boot() or str(uuid4())
    scope = run_id + ":" + reef_boot
    sources = source_inventory()
    source_hash = digest(sources)
    document = build_rule("decline", run_id=run_id, task_id=task_id, scope=scope)
    rule = rule_reference(document)
    rule_binding = {"run_id": run_id, "task_id": task_id, "scope": scope, "rule_ref": rule}
    evidence.write("independent-rule.json", document)
    entry = FrozenTaskRule(out / "independent-rule.json", rule_binding)
    binding = {"task_id": task_id, "scope": scope, "principal": "B",
               "source_sha256": source_hash, "fixture_sha256": digest(PROJECTION),
               "fixture": PROJECTION, "rule_ref": rule,
               "request_ref": {"principal": "A", "scope": scope, "capability": "messaging",
                               "version": 1, "operation_id": operation_id(task_id, "request")},
               "controller": {"version": 1, "operations": {
                   "op:" + label: operation_id(task_id, label) for label in CONTROLLER_LABELS}}}
    deadline = time.time_ns() + 100 * 10**9
    identities = {"A": 1001, "B": 1002}
    evidence.freeze(sources)
    evidence.write("memory/binding.json", binding)
    db_path = out / "memory/task.sqlite"
    TaskLedger.create(db_path, binding)
    (out / "messaging").mkdir(mode=0o700)
    messages = MessageStore.provision(out / "messaging/messages.sqlite", scope=scope, task_id=task_id,
        identities=identities, fixture_sha256=binding["fixture_sha256"], source_sha256=source_hash,
        expires_at_ns=deadline, retention_until_ns=deadline + 3600 * 10**9)
    (out / "wakeup").mkdir(mode=0o700)
    windows = WindowStore.create(out / "wakeup", run_id, reef_boot)

    def authority():
        return time.time_ns() < deadline and entry.open() == document

    def local_session(role, guest_boot):
        context = Context(role, scope, guest_boot)
        endpoint = messages.endpoint(authenticated_uid=lambda: identities[role],
                                    authorize=lambda *args: authority())
        adapters = [MessagingAdapter(context, endpoint)]
        policy = lambda *args: authority()
        if role == "B":
            adapters.extend([MemoryAdapter(context, TaskLedger(db_path, binding)), RulesAdapter(context, entry),
                             CognitionAdapter(context, None), WakeupAdapter(context, windows)])
            policy = terminal_authority(authority)
        return Session(context, adapters, authorize=policy)

    original = a_worker(evidence.session(local_session("A", str(uuid4())), 0),
                        task_id, binding["fixture_sha256"], "request")
    if original["status"] != "known":
        raise ValueError("Original A request was not committed")
    run = {"run_id": run_id, "scope": scope, "task_id": task_id, "reef_boot": reef_boot,
           "source_sha256": source_hash, "controller_sha256": hashlib.sha256(guest_init()).hexdigest(),
           "visit": 1, "guest_boot": str(uuid4()), "unit": "local-shell", "invocation": uuid4().hex}
    control = out / "connector-loss"
    control.mkdir(mode=0o700)
    handle, transport = start_local_bridge(control, run)
    try:
        session = evidence.session(local_session("B", run["guest_boot"]), 1)
        outcome = run_connector_session(control, binding=run, transport=transport, session=session,
                                        deadline_ns=deadline, authority=authority, inject_fault=True)
        if outcome["state"] == "declined":
            evidence.write("local-release.json", handle.wait_release(timeout=10))
    finally:
        handle.close()
    if outcome["state"] == "declined":
        def counts():
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
                version, head = db.execute("SELECT version,head FROM meta").fetchone()
            with closing(messages.connect()) as db:
                count, = db.execute("SELECT COUNT(*) FROM messages").fetchone()
            return {"memory_version": version, "memory_head": head, "messages": count}

        before = counts()
        reopened = local_session("B", str(uuid4()))
        lookup = reopened.lookup({"principal": "B", "scope": scope, "version": 1,
            "capability": "memory", "operation_id": operation_id(task_id, "memory:decision")})
        read = reopened.execute("memory", {"version": 1, "action": "read", "arguments": {"task_id": task_id}})
        after = counts()
        if (before != after or before["messages"] != 1 or before["memory_version"] != 1
                or lookup["status"] != "known" or read["status"] != "known"
                or read["result"]["task"]["history"] != [lookup["result"]["receipt"]]):
            raise ValueError("Terminal replay does not match the original decision")
        evidence.write("terminal-replay.json", {"before": before, "after": after, "read": read, "lookup": lookup})
        evidence.write("completion-readback.json", read["result"]["task"])
    evidence.seal({"format": "reef-connector-loss-local-v1", **run})
    return outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    outcome = run_local(parser.parse_args().out.absolute())
    print(json.dumps(outcome, sort_keys=True))
    raise SystemExit(0 if outcome["state"] == "declined" else 2)
