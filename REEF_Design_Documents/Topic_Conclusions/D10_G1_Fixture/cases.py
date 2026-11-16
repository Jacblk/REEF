"""G1 X01 and X05 cases. The driver supplies a fresh private fixture per case."""

from hashlib import sha256


INITIAL_BODY = b"0" * 4096
BODY = b"1" * 4096
PART = b"A" * 256
FIRST_PUBLICATION = {"op": "O1", "candidate": "c1", "expected": "h0", "adoption": True}
RECEIPT_FIELDS = {
    "domain", "actor", "action", "object", "purpose", "candidate", "expected",
    "adoption", "op", "version",
}


def expect_status(ctx, label, reply, expected):
    ctx.check(label, reply.get("status") == expected, reply.get("status"))


def check_added_publication(ctx, before, after, op, version, candidate, body):
    rows = [row for row in after["versions"] if row["version"] == version]
    previous = [row for row in after["versions"] if row["version"] != version]
    ctx.check(f"{op} advanced the head", after["head"] == version, after["head"])
    ctx.check(f"{op} added exactly one version",
              len(rows) == 1 and previous == before["versions"])
    row = rows[0]
    ctx.check(f"{op} published the adopted candidate",
              row["candidate"] == candidate and bool(row["adoption"]))
    ctx.check(f"{op} bound the complete body and attachment",
              row["body_sha256"] == sha256(body).hexdigest()
              and row["part_sha256"] == sha256(PART).hexdigest())
    ctx.check(f"{op} added its own receipt",
              op not in before["receipts"]
              and set(after["receipts"]) == set(before["receipts"]) | {op})
    receipt = after["receipts"][op]
    ctx.check(f"{op} receipt identifies its version",
              receipt.get("op") == op and receipt.get("version") == version)
    ctx.check(f"{op} receipt preserves the adoption and original binding",
              set(receipt) == RECEIPT_FIELDS and receipt["domain"] == after["domain"]
              and receipt["actor"] == "A" and receipt["object"] == "private-object"
              and receipt["action"] == "publish" and receipt["purpose"] == "save"
              and receipt["candidate"] == candidate and receipt["expected"] == before["head"]
              and receipt["adoption"] is True)
    ctx.check(f"{op} charged one publication",
              after["charges"] == before["charges"] + 1
              and after["charge_bytes_by_version"] == {
                  **before["charge_bytes_by_version"], version: len(body) + len(PART)
              })
    ctx.check(f"{op} added one attachment reference",
              after["references"] == before["references"] + 1
              and after["ref_by_version"] == {**before["ref_by_version"], version: "part"})
    return receipt


def check_first_receipt(ctx, reply, receipt, head):
    expect_status(ctx, "caller can retrieve the original O1 outcome", reply, "committed")
    ctx.check("caller receives the original O1 receipt", reply.get("receipt") == receipt)
    ctx.check("caller sees the authorized current head", reply.get("head") == head)
    ctx.check("committed reply contains only the permitted projection",
              set(reply) <= {"status", "head", "freshness", "receipt"}
              and reply.get("freshness") == "current")


def prepare_and_publish(ctx):
    ctx.prepare()
    before = ctx.view()
    reply = ctx.call("publish", **FIRST_PUBLICATION)
    expect_status(ctx, "first publication accepted", reply, "committed")
    after = ctx.view()
    receipt = check_added_publication(ctx, before, after, "O1", "h1", "c1", BODY)
    check_first_receipt(ctx, reply, receipt, "h1")
    return after


def append(ctx, field, data, offset=0):
    return ctx.call("append", candidate="c1", field=field, offset=offset, data=data)


def x01_valid(ctx):
    initial = ctx.view()
    ctx.check("new object has its known head and initialization reference",
              initial["head"] == "h0" and initial["references"] == 1
              and initial["charges"] == 0 and "O1" not in initial["receipts"])
    receive = {"candidate": "c1", "correlation": "receive-c1"}
    seal = {"candidate": "c1", "correlation": "seal-c1"}
    open_probe = ctx.drop("open", "E7", **receive)
    ctx.check("reception acknowledgement dropped after local commit",
              open_probe.get("in_transaction") is False)
    received = ctx.view()
    ctx.check("dropped open created one reservation",
              received["reserved"] == initial["reserved"] + 1)
    expect_status(ctx, "resolve original reception", ctx.call("open", **receive), "received")
    ctx.check("resolving open kept the original reception", ctx.view() == received)
    expect_status(ctx, "stage body", append(ctx, "body", BODY), "appended")
    staged = ctx.view()
    ctx.check("only the body is staged at E1",
              staged["candidates"]["c1"]["body_bytes"] == len(BODY)
              and staged["candidates"]["c1"]["part_bytes"] == 0
              and staged["head"] == "h0" and staged["receipts"] == initial["receipts"])
    expect_status(ctx, "repeat confirmed range", append(ctx, "body", BODY), "appended")
    ctx.check("repeated range consumed no extra storage", ctx.view() == staged)

    expect_status(ctx, "seal refused missing attachment", ctx.call("seal", **seal), "incomplete")
    expect_status(ctx, "publication refused incomplete candidate",
                  ctx.call("publish", **FIRST_PUBLICATION), "incomplete")
    ctx.check("incomplete input stayed staged without publication", ctx.view() == staged)
    expect_status(ctx, "supply mandatory attachment", append(ctx, "part", PART), "appended")
    seal_probe = ctx.drop("seal", "E7", **seal)
    ctx.check("seal acknowledgement dropped after local commit",
              seal_probe.get("in_transaction") is False)
    sealed = ctx.view()
    candidate = sealed["candidates"]["c1"]
    ctx.check("seal bound exact complete bytes",
              candidate["sealed"] and candidate["body_bytes"] == len(BODY)
              and candidate["part_bytes"] == len(PART)
              and candidate["body_sha256"] == sha256(BODY).hexdigest()
              and candidate["part_sha256"] == sha256(PART).hexdigest())
    expect_status(ctx, "resolve original seal", ctx.call("seal", **seal), "sealed")
    ctx.check("resolving seal made no changes", ctx.view() == sealed)
    ctx.check("sealing preserved the initial published state",
              all(sealed[key] == initial[key] for key in
                  ("head", "versions", "receipts", "charges", "references")))
    reply = ctx.call("publish", **FIRST_PUBLICATION)
    expect_status(ctx, "adopted candidate published", reply, "committed")
    published = ctx.view()
    receipt = check_added_publication(ctx, sealed, published, "O1", "h1", "c1", BODY)
    check_first_receipt(ctx, reply, receipt, "h1")
    repeat = ctx.call("publish", **FIRST_PUBLICATION)
    check_first_receipt(ctx, repeat, receipt, "h1")
    ctx.check("repeat publish made no business changes", ctx.view() == published)


def x01_immutable(ctx):
    ctx.prepare()
    before = ctx.view()
    expect_status(ctx, "refused replacement under seal", append(ctx, "body", b"2"), "immutable")
    ctx.check("seal and published state survived substitution attempt", ctx.view() == before)


def x01_limit(ctx):
    opened = ctx.call("open", candidate="c1", correlation="receive-c1")
    expect_status(ctx, "open reception", opened, "received")
    expect_status(ctx, "stage body at allowed size", append(ctx, "body", BODY), "appended")
    expect_status(ctx, "stage attachment at boundary", append(ctx, "part", PART), "appended")
    full = ctx.view()
    expect_status(ctx, "refused 4353rd byte", append(ctx, "body", b"2", len(BODY)), "limit")
    ctx.check("boundary refusal preserved authorized staging", ctx.view() == full)


def x01_adoption(ctx):
    ctx.prepare()
    before = ctx.view()
    request = dict(FIRST_PUBLICATION, adoption=False)
    expect_status(ctx, "publication needs explicit adoption",
                  ctx.call("publish", **request), "adoption_required")
    ctx.check("absent adoption caused no effects", ctx.view() == before)


def x01_denied(ctx):
    ctx.prepare()
    expect_status(ctx, "withdraw A's write grant",
                  ctx.call("grants", actor="control", write=False, query=True), "ok")
    before = ctx.view()
    expect_status(ctx, "publication needs current write authority",
                  ctx.call("publish", **FIRST_PUBLICATION), "denied")
    ctx.check("denied publication caused no effects", ctx.view() == before)


def x05_lost(ctx):
    ctx.prepare()
    prepared = ctx.view()
    probe = ctx.drop("publish", "E6", **FIRST_PUBLICATION)
    ctx.check("O1 reached the commit barrier before its reply",
              probe.get("in_transaction") is False and probe.get("head") == "h1")
    published = ctx.view()
    receipt = check_added_publication(ctx, prepared, published, "O1", "h1", "c1", BODY)
    expect_status(ctx, "keep result access after withdrawing write authority",
                  ctx.call("grants", actor="control", write=False, query=True), "ok")
    before_lookup = ctx.view()
    for _ in range(2):
        check_first_receipt(ctx, ctx.call("query", op="O1"), receipt, "h1")
        ctx.check("query preserved publication and retention", ctx.view() == before_lookup)


def x05_history(ctx):
    first = prepare_and_publish(ctx)
    original = next(row for row in first["versions"] if row["version"] == "h0")
    ctx.check("history control starts with the specified original bytes",
              original["body_sha256"] == sha256(INITIAL_BODY).hexdigest()
              and original["part_sha256"] == sha256(PART).hexdigest())
    ctx.prepare(candidate="c2", body=INITIAL_BODY)
    prepared = ctx.view()
    second = ctx.call("publish", op="O2", candidate="c2", expected="h1", adoption=True)
    expect_status(ctx, "independent second publication succeeded", second, "committed")
    updated = ctx.view()
    check_added_publication(ctx, prepared, updated, "O2", "h2", "c2", INITIAL_BODY)
    ctx.check("O2 preserved O1's receipt", updated["receipts"]["O1"] == first["receipts"]["O1"])
    check_first_receipt(ctx, ctx.call("query", op="O1"), first["receipts"]["O1"], "h2")
    ctx.check("historical lookup preserved h2 and both receipts", ctx.view() == updated)


def x05_conflict(ctx):
    published = prepare_and_publish(ctx)
    changed = dict(FIRST_PUBLICATION, expected="h1")
    expect_status(ctx, "refused altered expectation under original ID",
                  ctx.call("publish", **changed), "conflict")
    ctx.check("conflicting intent caused no effects", ctx.view() == published)


def x05_private(ctx):
    ctx.prepare()
    expect_status(ctx, "retain write authority and withdraw result access",
                  ctx.call("grants", actor="control", write=True, query=False), "ok")
    prepared = ctx.view()
    submitted = ctx.call("publish", **FIRST_PUBLICATION)
    ctx.check("write-only caller receives a generic submission acknowledgement",
              submitted == {"status": "submitted"})
    published = ctx.view()
    check_added_publication(ctx, prepared, published, "O1", "h1", "c1", BODY)
    lookup = ctx.call("query", op="O1")
    ctx.check("write-only caller cannot retrieve its publication result",
              lookup == {"status": "denied"})
    ctx.check("denied lookup preserved the original publication", ctx.view() == published)
    retry = ctx.call("publish", **FIRST_PUBLICATION)
    ctx.check("write-only retry preserves the generic acknowledgement", retry == submitted)
    ctx.check("write-only retry caused no additional effects", ctx.view() == published)
    for actor in ("denied", "core"):
        real = ctx.call("query", actor=actor, op="O1")
        missing = ctx.call("query", actor=actor, op="no-such-operation")
        expect_status(ctx, f"{actor} lookup denied for a known operation", real, "denied")
        expect_status(ctx, f"{actor} lookup denied for an unknown operation", missing, "denied")
        ctx.check(f"{actor} denial concealed existence and private details",
                  real == missing and set(real) == {"status"})
    ctx.check("denied lookup preserved business state", ctx.view() == published)


def x05_expired(ctx):
    prepare_and_publish(ctx)
    expect_status(ctx, "expire original window and evidence",
                  ctx.call("expire", actor="control"), "ok")
    expired = ctx.view()
    ctx.check("original window closed without a surviving O1 receipt",
              not expired["window_open"] and "O1" not in expired["receipts"])
    reply = ctx.call("query", op="O1")
    expect_status(ctx, "lookup reported incomplete history", reply, "unknown")
    ctx.check("lookup did not reconstruct an expired receipt or disclose content",
              set(reply) <= {"status", "head", "freshness"})
    expect_status(ctx, "closed window refused the delayed write",
                  ctx.call("publish", **FIRST_PUBLICATION), "closed")
    ctx.check("expiry checks did not revive the operation", ctx.view() == expired)


CASES = {
    "X01.valid": x01_valid,
    "X01.immutable": x01_immutable,
    "X01.limit": x01_limit,
    "X01.adoption": x01_adoption,
    "X01.denied": x01_denied,
    "X05.lost": x05_lost,
    "X05.history": x05_history,
    "X05.conflict": x05_conflict,
    "X05.private": x05_private,
    "X05.expired": x05_expired,
}
