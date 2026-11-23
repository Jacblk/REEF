"""Bounded three-visit coordinator; no retry or replacement launch policy."""

import re


def coordinate(adapter):
    seeded = adapter.a_worker("request")
    if seeded.get("status") != "known":
        return {"state": "unknown", "starts": 0, "reason": "request_unconfirmed"}
    outcome = adapter.visit(1)
    starts = 1
    used = set()
    for number in (2, 3):
        operation = outcome.get("next_opportunity")
        if operation is None:
            break
        if (type(operation) is not str or re.fullmatch(r"[0-9a-f]{32}", operation) is None
                or operation in used or outcome.get("state") not in ("recoverable", "waiting")):
            raise ValueError("Invalid or replacement opportunity")
        used.add(operation)
        if number == 3:
            # Queueing the result never serves as its acknowledgement. Even an
            # uncertain A worker leaves the original visit-3 observation valid.
            adapter.a_worker("acknowledge")
        claim = adapter.claim(operation)
        if claim is None:
            outcome = {"state": "unknown", "next_opportunity": None, "reason": "original_claim_unavailable"}
            break
        if claim.get("operation") != operation:
            raise ValueError("Claim differs from the original opportunity")
        outcome = adapter.visit(number, claim=claim)
        starts += 1
        adapter.complete(claim)
    if starts == 3 and outcome.get("next_opportunity") is not None:
        raise ValueError("A fourth start is outside the experiment")
    adapter.verify_stopped()
    return {**outcome, "starts": starts}
