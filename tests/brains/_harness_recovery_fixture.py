"""Real process-loss fixture for the durable Reef agent backend."""

import argparse
import json
from pathlib import Path
import time

from reef.brains import BackendCall, BrainConnection
from reef.brains._impl.harness import ReefAgentBackend
from reef.capabilities import Context, Session
from reef.capabilities.contracts import CommandSpec, Field, Outcome


class AppendJournal:
    name, version = "journal", 1
    commands = {"append": CommandSpec("Append one durable marker", {"value": Field(str)}, mutating=True)}

    def __init__(self, context, root):
        self.context, self.root = context, root

    def execute(self, action, arguments, operation_id):
        with (self.root / "effects.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"operation_id": operation_id, "value": arguments["value"]}) + "\n")
        return Outcome("known", {"value": arguments["value"]})

    def lookup(self, operation_id):
        path = self.root / "effects.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                item = json.loads(line)
                if item["operation_id"] == operation_id:
                    return Outcome("known", {"value": item["value"]})
        return Outcome("unknown", reason="not_observed")

    def operation_complete(self, operation_id, outcome):
        original = self.lookup(operation_id)
        return original.status == "known" and original.result == outcome.get("result")


class JournalModel:
    def __init__(self, root):
        self.root = root

    def step(self, **request):
        with (self.root / "models.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"input_items": request["input_items"]}) + "\n")
        if any(item.get("type") == "function_call_output" for item in request["input_items"]):
            return {"output": [{"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "Recorded exactly once"}]}]}
        return {"output": [{"type": "function_call", "name": request["tools"][0]["name"],
                            "call_id": "append-original", "arguments": '{"value":"once"}'}]}


def fixture(root, checkpoint=None):
    root = Path(root)
    context = Context("operator", "recovery", "342a93da-3319-4e68-b4e7-cc326a7ddc05")
    member = Context("member-fern", context.scope, context.guest_boot)
    connection = BrainConnection("agent", 1, "fixture", "none", None, "reef_agent", "1", "reef_loop",
                                 "local", model="fixture", capabilities=("resume", "interrupt"))
    call = BackendCall(connection, member.principal, 1, "session-fern", "a" * 32, "a" * 32, context=context)
    session = Session(member, [AppendJournal(member, root)], authorize=lambda *args: True)
    backend = ReefAgentBackend(root / "harness", model=JournalModel(root), sessions=lambda call: session,
                               checkpoint=checkpoint)
    return backend, call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("phase")
    args = parser.parse_args()
    root = Path(args.root)

    def checkpoint(event):
        if event == args.phase:
            (root / "barrier.txt").write_text(event, encoding="utf-8")
            while True:
                time.sleep(.1)

    backend, call = fixture(root, checkpoint)
    backend.submit(call, "Record a durable marker once.", lambda event: None, lambda *args: True)


if __name__ == "__main__":
    main()
