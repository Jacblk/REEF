"""Observation hooks for the unchanged H15 acceptance and recovery paths."""

import inspect
import sys
from datetime import UTC, datetime
from pathlib import Path

H15 = Path(__file__).resolve().parent.parent / "D10_H15_Evidence"
sys.path.insert(0, str(H15))
from pending_service import Conflict, Service as PendingService, Unavailable


def now():
    return datetime.now(UTC).isoformat()


class Service(PendingService):
    def __init__(self, root, branch):
        super().__init__(root, branch)
        self.rpc_trace = []
        self.cut_observation = None

    def rpc(self, op, **params):
        """Observe the actual RPC in this worker. Never copy credentials or claims."""
        entry = {"op": op, "started_utc": now()}
        try:
            reply = super().rpc(op, **params)
        except (Unavailable, Conflict) as exc:
            cause = exc.__cause__
            entry.update(ok=False, ended_utc=now(), exception_type=type(exc).__name__,
                         cause_type=type(cause).__name__ if cause else None,
                         errno=getattr(cause, "errno", None))
            self.rpc_trace.append(entry)
            raise
        entry.update(ok=True, ended_utc=now(), generation=reply["generation"],
                     pending=reply["pending"], digest=reply["digest"], visibility=reply["visibility"])
        self.rpc_trace.append(entry)
        return reply

    def accept_after_recheck(self, barrier, actor="standing", tick=8):
        """Pause at the unique domain COMMIT in the original H15 writer."""
        original = PendingService.accept_interrupted
        lines, first_line = inspect.getsourcelines(original)
        commit_lines = [first_line + offset for offset, line in enumerate(lines)
                        if line.strip() == "data.commit()"]
        if len(commit_lines) != 1:
            raise RuntimeError("Could not locate a unique H15 acceptance COMMIT")
        commit_line = commit_lines[0]

        def observe_commit(frame, event, arg):
            if event != "line" or frame.f_lineno != commit_line:
                return observe_commit
            # A CPython line event precedes the execution of the identified line.
            # Reaching it implies that H15 took the successful recheck branch.
            fields = frame.f_locals
            current = fields["current"]
            validated = (current["pending"] is True
                         and current["generation"] == fields["external"]["generation"]
                         and current["digest"] == fields["base"]
                         and current["visibility"] == fields["vis"])
            if not validated or not fields["data"].in_transaction:
                raise RuntimeError("Writer did not reach COMMIT with a verified reservation")
            self.cut_observation = {
                "source": "D10_H15_Evidence/pending_service.py", "line": commit_line,
                "transaction_open": fields["data"].in_transaction, "validated": validated,
                **{key: current[key] for key in ("generation", "pending", "digest", "visibility")},
            }
            frame.f_trace_lines = False
            barrier("after-recheck")
            return None

        def trace_calls(frame, event, arg):
            if event == "call" and frame.f_code is original.__code__:
                return observe_commit
            return None

        previous = sys.gettrace()
        try:
            sys.settrace(trace_calls)
            return self.accept(actor, tick)
        finally:
            sys.settrace(previous)
