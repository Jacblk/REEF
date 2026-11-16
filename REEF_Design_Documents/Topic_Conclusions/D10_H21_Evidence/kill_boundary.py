"""Read-only observation of the two H21 SIGKILL points in the original H20 writer."""

import hashlib
import inspect
import json
import os
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

H20 = Path(__file__).resolve().parent.parent / "D10_H20_Evidence"
sys.path.insert(0, str(H20))
from decision_service import OPERATION, Service, anchor, fingerprints, fixture

SOURCE_SHA256 = "d044bbf15b6473d61ab8f1f327760ebba57e8c6db22d446391fe5c3c9d7f3679"
POINT = {"decided": "before-guest-commit", "undecided": "before-external-decision"}


def require(condition, message):
    if not condition:
        raise RuntimeError("Kill barrier rejected: " + message)


def sha(value):
    return hashlib.sha256(value).hexdigest()


def view(db):
    offer = db.execute("SELECT state FROM offers WHERE id='I1'").fetchone()
    refs = [r[0] for r in db.execute("SELECT ref FROM commitments WHERE id='I1'")]
    receipts = [r[0] for r in db.execute("SELECT receipt FROM decisions WHERE id='I1'")]
    return {"offer_state": offer[0], "commitments": refs, "commitment_count": len(refs),
            "receipt_count": len(receipts), "receipt_sha256": sha(receipts[0].encode()) if receipts else None}


def observation(state, service, branch, line, trace_start):
    data, row = state["data"], state["row"]
    checked, orig = state["checked"], state["external"]
    base, target = state["base"], state["target"]
    visibility, target_visibility = state["visibility"], state["target_visibility"]
    claim_sha = sha(row["claim"].encode("ascii"))
    receipt = state["receipt"]
    receipt_sha = sha(fixture.encode(receipt))
    status = "committed" if branch == "decided" else "undecided"
    require(data.in_transaction and state["barrier"] is None, "no active normal acceptance transaction")
    require(checked["pending"] is True and anchor(checked) == anchor(orig) ==
            (row["generation"], base, visibility), "final recheck anchor")
    require(service.cut_observation["validated"] and service.cut_observation["transaction_open"]
            and anchor(service.cut_observation) == anchor(checked), "missing H20 successful recheck")
    require(base != target and fingerprints(data) == (target, target_visibility), "staged target digest")
    require((row["branch"], row["op"], row["actor"], row["tick"]) ==
            (service.branch, OPERATION["operation"], OPERATION["actor"], OPERATION["tick"]),
            "mismatched original operation")
    require(row["claim"] == state["claim"] and row["base"] == base and row["base_visibility"] == visibility
            and row["target"] == target and row["target_visibility"] == target_visibility
            and row["receipt_sha"] == state["receipt_sha"] == receipt_sha, "reservation binding")
    require(all(receipt.get(k) == v for k, v in OPERATION.items()) and receipt["action"] == "accept"
            and fixture.offline_verify(bytes.fromhex(data.execute("SELECT key_hex FROM issuer").fetchone()[0]),
                                       receipt, "I1", "v1"), "signed staged receipt")
    reply = state["confirmed"] if branch == "decided" else state["reservation"]
    decision = service._bound_decision(reply, row)
    require(reply["pending"] is True and anchor(reply) == anchor(checked)
            and decision["status"] == status and decision["claim_sha256"] == claim_sha
            and decision["receipt"] == (receipt if branch == "decided" else None),
            "original witness response did not match this decision and reservation")
    if branch == "decided":
        require(state["decision"] == decision, "writer did not validate matching commit decision")
    rpc_trace = service.rpc_trace[trace_start:]
    expected = ["read", "begin_accept", "read"] + (["decide_commit"] if branch == "decided" else [])
    require([(e["op"], e["ok"]) for e in rpc_trace] == [(op, True) for op in expected],
            "unexpected original RPC sequence")
    writer_view = view(data)
    require(writer_view["offer_state"] == "accepted" and writer_view["commitments"] == ["C1"]
            and writer_view["receipt_count"] == 1 and writer_view["receipt_sha256"] == receipt_sha,
            "writer transaction does not contain exactly the signed C1")
    with closing(fixture.connect(service.db, readonly=True)) as reader:
        reader.execute("BEGIN")
        reader_view = view(reader)
        require(reader_view["offer_state"] == "open" and reader_view["commitment_count"] == 0
                and reader_view["receipt_count"] == 0 and fingerprints(reader) == (base, visibility),
                "independent reader does not see the original base")
    return {"point": POINT[branch], "observer_point": POINT[branch], "writer_pid": os.getpid(),
            "utc": datetime.now(timezone.utc).isoformat(), "source_sha256": SOURCE_SHA256,
            "source_line": line, "transaction_open": data.in_transaction,
            "validated_reservation": dict(service.cut_observation), "rpc_trace": rpc_trace,
            "generation": row["generation"], "base": base, "base_visibility": visibility,
            "target": target, "target_visibility": target_visibility, "claim_sha256": claim_sha,
            "receipt_sha256": receipt_sha, "decision_status": status,
            "writer_view": writer_view, "reader_view": reader_view}


def accept_with_kill_boundary(service, branch, barrier):
    """Call ordinary accept(); stop on a pre-execution line event only in its original frame."""
    require(branch in POINT and type(service) is Service and callable(barrier), "invalid writer arguments")
    require(sys.implementation.name == "cpython" and sys.gettrace() is None, "requires untraced CPython")
    writer = Service.accept_at_boundaries
    source = Path(inspect.getsourcefile(writer)).resolve()
    require(source == H20 / "decision_service.py" and sha(source.read_bytes()) == SOURCE_SHA256,
            "unexpected H20 source file or hash")
    lines, start = inspect.getsourcelines(writer)
    statement = ('confirmed = self.rpc("decide_commit", **self._claim_args(row), receipt=receipt)'
                 if branch == "undecided" else "data.commit()")
    matches = [start + i for i, line in enumerate(lines) if line.strip() == statement]
    require(len(matches) == 1, "boundary statement is not unique")
    line = matches[0]
    trace_start = len(service.rpc_trace)

    def observe(frame, event, arg):
        if event == "line" and frame.f_lineno == line:
            record = observation(frame.f_locals, service, branch, line, trace_start)
            barrier(record)
            raise RuntimeError("Kill barrier returned; refusing to continue acceptance")
        return observe

    def dispatch(frame, event, arg):
        if event == "call" and frame.f_code is writer.__code__ and frame.f_locals.get("self") is service:
            return observe
        return None

    sys.settrace(dispatch)
    try:
        service.accept()
        raise RuntimeError("Ordinary H20 writer exited without the requested kill")
    finally:
        sys.settrace(None)


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] != "--writer" or sys.argv[4] not in POINT:
        raise SystemExit("Usage: kill_boundary.py --writer ROOT DOMAIN decided|undecided")

    def wait_for_kill(record):
        print(json.dumps(record), file=sys.stderr, flush=True)
        sys.stdin.buffer.read(1)  # Supervisor holds stdin open; neither a byte nor EOF authorizes progress.

    accept_with_kill_boundary(Service(Path(sys.argv[2]), sys.argv[3]), sys.argv[4], wait_for_kill)
