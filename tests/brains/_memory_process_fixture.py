"""Bounded child-process fixtures for memory-aware Harness recovery."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import time

from reef.brains import (BackendCall, BrainConnection, BrainManager, BrainsAdapter,
                         ContextCompactionPolicy, InputBudgetPolicy, ModelStepError,
                         ProtocolRegistry, ReefAgentBackend)
from reef.capabilities import Context, Session
from reef.members import MemberRegistry
from tests.brains._harness_recovery_fixture import AppendJournal
from tests.brains.test_harness import choose, final
from tests.brains.test_memory_context import MemoryContext


OBJECTIVE = "Complete the original memory-aware task and record its marker once."
CONTEXT = Context("operator", "memory-process", "910901a3-e4d9-4dac-a5eb-852439b8847a")
ORIGINAL = "a" * 32
REPAIR = "b" * 32
EXIT_CODE = 73


def append(root, name, value):
    with (root / name).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def records(root, name):
    path = root / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def connection():
    return BrainConnection("first", 1, "fixture", "none", None, "reef_agent", "1", "reef_loop",
        "local", model="first-model", capabilities=("resume", "interrupt", "usage"))


class RecordingModel:
    def __init__(self, root, compact):
        self.root, self.compact = root, compact

    def step(self, **request):
        if request["guard"]("model_request", {"model": request["model"]}) is not True:
            raise ModelStepError("model_permission_revoked")
        previous = records(self.root, "models.jsonl")
        summary = any(item.get("role") == "developer" for item in request["input_items"])
        append(self.root, "models.jsonl", {"model": request["model"],
            "input_items": request["input_items"], "tools": request["tools"], "summary": summary})
        if summary:
            return final("Cedar-derived saved summary.")
        if not previous:
            response = choose("journal.append", {"value": "original marker"})(request)
            response["usage"] = {"input_tokens": 4, "output_tokens": 2}
            if self.compact:
                response["output"].extend(final("Cedar-derived observation: " + "x" * 18000)["output"])
                response["usage"] = {"input_tokens": 20, "output_tokens": 4500}
            return response
        return final("Completed the original task.")


def fixture(root, *, compact=False, checkpoint=None, member="member-fern", now=1.0,
            hold_after_effect=False):
    root = Path(root)
    memory = MemoryContext()
    policy_path = root / "memory.json"
    if policy_path.exists():
        for name, value in json.loads(policy_path.read_text(encoding="utf-8")).items():
            setattr(memory, name, value)
    member_context = Context(member, CONTEXT.scope, CONTEXT.guest_boot)
    session = Session(member_context, [AppendJournal(member_context, root)], authorize=lambda *args: True)

    def observe(event):
        if hold_after_effect and event == "tool_saved":
            memory.allowed = False
            policy_path.write_text(json.dumps({"allowed": False}), encoding="utf-8")
        if checkpoint:
            checkpoint(event)

    backend = ReefAgentBackend(root / "harness", model=RecordingModel(root, compact),
        sessions=lambda call: session, memory_context=memory, checkpoint=observe, clock=lambda: now,
        input_budget=InputBudgetPolicy(65536, 4096),
        compaction_policy=ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000) if compact else None)
    call = BackendCall(connection(), member, 1, "session-fern", ORIGINAL, ORIGINAL, context=CONTEXT)
    return backend, call, session, memory


def command(member, action, operation_id=None, **arguments):
    result = {"version": 1, "action": action, "arguments": {"member_id": member, **arguments}}
    if operation_id:
        result["operation_id"] = operation_id
    return result


def repair_command(member):
    return command(member, "repair", REPAIR, expected_generation=1, connection_id="second", revision=1)


def manager_fixture(root, *, checkpoint=None, now=1.0, hold_after_effect=False):
    root = Path(root)
    member = (root / "member.txt").read_text(encoding="utf-8")
    backend, _, _, memory = fixture(root, member=member, checkpoint=checkpoint,
        now=now, hold_after_effect=hold_after_effect)
    first = connection()
    second = replace(first, connection_id="second", model="second-model",
        options={"max_elapsed_seconds": 86400, "max_model_steps": 1000, "max_total_tokens": 10000000})
    protocols = ProtocolRegistry()
    protocols.register("reef_agent", "1", "reef_loop", backend)
    manager = BrainManager(root / "brains",
        members=MemberRegistry(root / "members", authorize=lambda *args: True),
        connections=[first, second], protocols=protocols,
        authorize=lambda *args: True, checkpoint=checkpoint)
    session = Session(CONTEXT, [BrainsAdapter(CONTEXT, manager)], authorize=lambda *args: True)
    return manager, session, backend, memory, member


def wait(session, reference, expected):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = session.lookup(reference)
        if result.get("result", {}).get("operation_state") == expected:
            return result
        time.sleep(.005)
    raise AssertionError("Expected " + expected + ": " + repr(result))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("scenario", choices=("compact", "tool", "repair"))
    parser.add_argument("phase")
    args = parser.parse_args()

    def checkpoint(event):
        if event == args.phase:
            append(args.root, "exits.jsonl", {"phase": event})
            os._exit(EXIT_CODE)

    if args.scenario == "repair":
        manager, session, _, _, member = manager_fixture(args.root, checkpoint=checkpoint)
        try:
            result = session.execute("brains", repair_command(member))
            if result["status"] != "known":
                raise AssertionError(result)
            checkpoint("repair_committed")
        finally:
            manager.close()
    else:
        backend, call, _, _ = fixture(args.root, compact=args.scenario == "compact", checkpoint=checkpoint)
        backend.submit(call, OBJECTIVE, lambda event: None, lambda *args: True)
    raise AssertionError("Requested exit checkpoint was not reached")


if __name__ == "__main__":
    main()
