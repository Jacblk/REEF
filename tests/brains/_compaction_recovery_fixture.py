"""Real process-loss fixture for tool-free context compaction."""

import argparse
import json
import os
from pathlib import Path
import threading

from reef.brains import BackendCall, BrainConnection, ContextCompactionPolicy, ReefAgentBackend
from reef.capabilities import Context, Session


OBJECTIVE = "Finish the report using the checked marker 42."
HISTORICAL_TEXT = "Verified marker 42. " + "x" * 18000


class RecordingModel:
    def __init__(self, root):
        self.root = root

    def step(self, **request):
        summary = any(item.get("role") == "developer" for item in request["input_items"])
        record = {"kind": "summary" if summary else "task", "input_items": request["input_items"],
                  "tools": request["tools"]}
        with (self.root / "models.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return {"output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Keep marker 42." if summary else "Final 42."}]}],
            "usage": {"input_tokens": 11, "output_tokens": 3},
            "response_id": "response_summary" if summary else "response_task"}


def fixture(root, checkpoint=None):
    root = Path(root)
    context = Context("operator", "compaction-recovery", "bb857169-0e5a-4e1e-97ae-399adca35141")
    member = Context("member-fern", context.scope, context.guest_boot)
    connection = BrainConnection("agent", 1, "fixture", "none", None, "reef_agent", "1", "reef_loop",
        "local", model="fixture", options={"max_context_bytes": 32768},
        capabilities=("resume", "interrupt", "usage"))
    history = ({"role": "user", "content": "Check marker 42."},
               {"role": "assistant", "content": HISTORICAL_TEXT})
    call = BackendCall(connection, member.principal, 1, "session-fern", "a" * 32, "a" * 32,
                       history=history, context=context)
    session = Session(member, [], authorize=lambda *args: True)
    backend = ReefAgentBackend(root / "harness", model=RecordingModel(root), sessions=lambda call: session,
        checkpoint=checkpoint, compaction_policy=ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000))
    return backend, call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("phase", choices=("compaction_planned", "compaction_intent",
                                          "compaction_response_saved", "compaction_applied"))
    args = parser.parse_args()
    root = Path(args.root)

    def checkpoint(event):
        if event == args.phase:
            # The parent treats the marker's existence as permission to read it immediately.
            marker = root / "barrier.pending"
            marker.write_text(event, encoding="utf-8")
            marker.replace(root / "barrier.txt")
            threading.Event().wait(30)
            raise TimeoutError("The recovery test did not terminate its fixture")

    backend, call = fixture(root, checkpoint)
    backend.submit(call, OBJECTIVE, lambda event: None, lambda *args: True)


if __name__ == "__main__":
    main()
