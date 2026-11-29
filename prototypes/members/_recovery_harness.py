"""Test-only coordinator stopped externally at durable member checkpoints."""

import argparse
import json
import os
from pathlib import Path
import sys
import time


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from prototypes.capabilities import Context, Session
from prototypes.capabilities.members import MembersAdapter
from prototypes.members.registry import MemberRegistry
from prototypes.members.runtime import LocalRuntime


def publish(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--barrier", type=Path, required=True)
    parser.add_argument("--hold", required=True)
    parser.add_argument("--worker-delay", type=float, default=0)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    context = Context(**request["context"])
    runtime = LocalRuntime(args.root / "private", worker_delay_seconds=args.worker_delay)
    reference = {"principal": context.principal, "scope": context.scope,
                 "capability": "members", "version": 1,
                 "operation_id": request["command"]["operation_id"]}

    def checkpoint(event):
        if event != args.hold:
            return
        observation = session.lookup(reference)
        if event == "activate_dispatched":
            deadline = time.monotonic() + 5
            while observation.get("result", {}).get("member", {}).get("activity_state") in ("unknown", "pending"):
                if time.monotonic() >= deadline:
                    break
                time.sleep(.01)
                observation = session.lookup(reference)
        member = observation.get("result", {}).get("member", {})
        process = None
        if "activation_id" in member:
            process = runtime.observe(member["member_id"], member["activation_id"])
        publish(args.barrier, {"event": event, "coordinator_pid": os.getpid(),
                               "observation": observation, "runtime": process})
        # The test, not an injected exception, must interrupt the coordinator.
        time.sleep(30)
        raise TimeoutError("Recovery harness was not interrupted at its checkpoint")

    authorize = lambda *values: True
    registry = MemberRegistry(args.root, authorize=authorize, runtime=runtime, checkpoint=checkpoint)
    session = Session(context, [MembersAdapter(context, registry)], authorize=authorize)
    print(json.dumps(session.execute("members", request["command"]), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
