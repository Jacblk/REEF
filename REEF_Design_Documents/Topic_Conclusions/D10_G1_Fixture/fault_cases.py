"""G1 X06 process-interruption and known-restore cases for one synthetic object."""

from cases import BODY, FIRST_PUBLICATION, check_added_publication, check_first_receipt


def publication(op="O1"):
    return {**FIRST_PUBLICATION, "op": op}


def business_state(view):
    """Fields compared in a single committed verifier view, excluding restore status."""
    return {
        key: view[key]
        for key in (
            "domain", "head", "versions", "receipts", "charges", "references",
            "charge_bytes_by_version", "ref_by_version", "candidates", "reserved",
            "window_open", "expiry",
        )
    }


def prepare(ctx):
    ctx.prepare()
    before = ctx.view()
    candidate = before["candidates"]["c1"]
    ctx.check(
        "Prepared a publishable seal on the healthy h0 history",
        before["head"] == "h0" and not before["held"]
        and [row["version"] for row in before["versions"]] == ["h0"]
        and not before["receipts"] and before["charges"] == 0
        and before["references"] == 1 and candidate["sealed"]
        and candidate["body_bytes"] == 4096 and candidate["part_bytes"] == 256,
        before,
    )
    return before


def check_published(ctx, before, view, label):
    check_added_publication(ctx, before, view, "O1", "h1", "c1", BODY)
    ctx.check(label, view["domain"] == before["domain"], view)


def cut_before_commit(ctx, point):
    before = prepare(ctx)
    observations = []

    def observe(writer):
        observations.append(writer)
        if point == "E4":
            ctx.check("Writer reached E4 on h0 before modifying any publication rows",
                      writer["in_transaction"] is True and writer["head"] == "h0", writer)
        else:
            ctx.check(
                "Writer staged h1, its receipt and charge inside the open transaction",
                writer["in_transaction"] is True and writer["head"] == "h1"
                and writer["version_count"] == 2 and writer["receipt_count"] == 1
                and writer["charge_count"] == 1,
                writer,
            )
        independent = ctx.view()
        ctx.check(
            f"Independent reader sees the complete old business state at {point}",
            business_state(independent) == business_state(before),
            independent,
        )

    ctx.fault({"action": "publish", **publication()}, point, observe)
    ctx.check(f"Observed the {point} barrier once before terminating the worker",
              len(observations) == 1, observations)
    ctx.reopen()
    after = ctx.view()
    ctx.check(
        "Ordinary reopen retains h0, the sealed reservation and all original counts",
        business_state(after) == business_state(before) and not after["held"],
        after,
    )


def before_write(ctx):
    cut_before_commit(ctx, "E4")


def pending(ctx):
    cut_before_commit(ctx, "E5")


def committed(ctx):
    before = prepare(ctx)
    committed_views = []

    def observe(writer):
        ctx.check(
            "Commit returned before reply delivery and the writer left its transaction",
            writer["in_transaction"] is False and writer["head"] == "h1",
            writer,
        )
        view = ctx.view()
        check_published(ctx, before, view, "Independent reader sees the whole commit at E6")
        committed_views.append(view)

    ctx.fault({"action": "publish", **publication()}, "E6", observe)
    ctx.check("Observed one committed state before worker termination",
              len(committed_views) == 1, len(committed_views))
    original = committed_views[0]
    ctx.reopen()
    after = ctx.view()
    ctx.check("Ordinary reopen retains the entire E6 business state",
              business_state(after) == business_state(original) and not after["held"], after)
    for attempt in (1, 2):
        reply = ctx.call("query", op="O1")
        check_first_receipt(ctx, reply, original["receipts"]["O1"], "h1")
        view = ctx.view()
        ctx.check(f"Lookup {attempt} leaves publication and accounting intact",
                  business_state(view) == business_state(original), view)


def stale_restore(ctx):
    before = prepare(ctx)
    ctx.snapshot()
    # This source and its snapshot share the sealed data, starting head and grants.
    positive = ctx.call("publish", **publication())
    ctx.check("Healthy control admits O1 with the same grants, adoption and expected h0",
              positive["status"] == "committed", positive)
    later = ctx.view()
    check_published(ctx, before, later, "Verifier records O1 and its h1 receipt on the continuing source")

    # Keep the later proof with the verifier. Only client requests reach the import.
    ctx.restore()

    def check_hold(label):
        view = ctx.view()
        ctx.check(label, view["held"] and business_state(view) == business_state(before), view)

    def query_gap(label):
        reply = ctx.call("query", op="O1")
        ctx.check(label, reply == {"status": "unknown", "head": "h0", "freshness": "uncertain"},
                  reply)
        check_hold("Lookup preserves the hold and pre-publication business state")

    def try_publish(op):
        reply = ctx.call("publish", **publication(op))
        ctx.check(f"Publication endpoint holds otherwise valid {op}",
                  reply == {"status": "held"}, reply)
        check_hold(f"Held {op} leaves all counts, reservations and references intact")

    check_hold("Import exposes a held object with the whole pre-publication state")
    query_gap("The import lacks historical coverage for O1")
    try_publish("O1")
    try_publish("O2")
    ctx.reopen()
    check_hold("The write hold survives an ordinary restart of the restored store")
    query_gap("Historical coverage remains unknown after restart")
    try_publish("O1")


CASES = {
    "X06.before": before_write,
    "X06.pending": pending,
    "X06.committed": committed,
    "X06.restore": stale_restore,
}
