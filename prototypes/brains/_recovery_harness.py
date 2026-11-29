"""Local-only external-kill fixture; never connects to a model provider."""

import argparse
from pathlib import Path
import threading
from uuid import uuid4

from prototypes.capabilities import Context, Session
from prototypes.capabilities.brains import BrainsAdapter
from prototypes.members.registry import MemberRegistry
from .contracts import BackendResult, BrainConnection, ProtocolRegistry
from .manager import BrainManager


class RecordingBackend:
    capabilities = set()

    def __init__(self, directory):
        self.directory = Path(directory)

    def validate(self, connection):
        if connection.protocol != "recording":
            raise ValueError("Fixture protocol only")

    def open(self, call, emit, guard):
        return BackendResult("ready", session_id="fixture-session")

    def submit(self, call, prompt, emit, guard):
        if not guard("submit", {}):
            return BackendResult("failed", reason="not_authorized")
        with (self.directory / "effects.txt").open("a", encoding="utf-8") as stream:
            stream.write(call.operation_id + "\n")
            stream.flush()
        emit({"kind": "output", "text": "Recorded once"})
        return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)


def fixture_session(directory, checkpoint=None):
    directory = Path(directory)
    context = Context("operator", "brain-recovery", str(uuid4()))
    authorize = lambda *args: True
    connection = BrainConnection("fixture", 1, "Fixture", "none", None, "recording", "1",
                                 "reef_loop", "local")
    protocols = ProtocolRegistry()
    protocols.register("recording", "1", "reef_loop", RecordingBackend(directory))
    members = MemberRegistry(directory / "members", authorize=authorize)
    manager = BrainManager(directory / "brains", members=members, connections=[connection],
                           protocols=protocols, authorize=authorize, checkpoint=checkpoint)
    return Session(context, [BrainsAdapter(context, manager)], authorize=authorize), manager


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    parser.add_argument("--member-id", required=True)
    parser.add_argument("--operation-id", required=True)
    parser.add_argument("--phase", required=True)
    args = parser.parse_args()
    directory = Path(args.directory)

    def checkpoint(phase):
        if phase == args.phase:
            (directory / "barrier.txt").write_text(phase, encoding="utf-8")
            threading.Event().wait(30)

    session, manager = fixture_session(directory, checkpoint)
    try:
        session.execute("brains", {"version": 1, "action": "submit", "operation_id": args.operation_id,
            "arguments": {"member_id": args.member_id, "generation": 1, "prompt": "Record once"}})
        threading.Event().wait(30)
    finally:
        manager.close()


if __name__ == "__main__":
    main()
