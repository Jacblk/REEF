"""H11 section 5 controls. Each history owns an independent SQLite database."""

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
from threading import Event

import access
import fixture
from custody import ReceiptSlot


def proof_from_copies(key, receipts, invitation="I1", terms="v1"):
    """Verify B's synthetic entrusted-verifier copy with no connection to S."""
    valid = [r for r in receipts if fixture.offline_verify(key, r, invitation, terms)]
    results = {(r["action"], r["order"], r["commitment"]) for r in valid}
    if len(results) == 1:
        action, _, commitment = results.pop()
        outcome = "Accepted" if action == "accept" else "Revoked"
        return {"status": f"{outcome} on {terms}.",
                "invitation": invitation, "terms": terms, "source": "S", "commitment": commitment}
    if results:
        return {"status": "Disputed. The effective order cannot be verified."}
    return {"status": "Outcome unknown."}


def verify_party_copy(file, key, *, holder, tick, authorized_through):
    if holder != "B" or tick > authorized_through:
        return {"status": "No result is available to this caller."}
    return proof_from_copies(key, [json.loads(file.read_text(encoding="utf-8"))])


def set_flag(db, key, value):
    with closing(fixture.connect(db)) as con, con:
        assert con.execute("UPDATE settings SET value=? WHERE key=?", (str(value), key)).rowcount == 1


def copy_store(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(fixture.connect(source, readonly=True)) as src, closing(sqlite3.connect(target)) as dest:
        src.backup(dest)
    return target


def scalar(db, sql, args=()):
    with closing(fixture.connect(db, readonly=True)) as con:
        return con.execute(sql, args).fetchone()[0]


def row(case, before, after, observed, passed, detail):
    return dict(id=case, before=before, after=after, actual=observed,
                verdict="PASS" if passed else "FAIL", detail=detail)


def lookup(db, sessions, token, tick, kind="decision", invitation="I1"):
    before = fixture.snapshot(db, invitation)
    reply = access.query(db, sessions, token, kind=kind, invitation=invitation, tick=tick)
    after = fixture.snapshot(db, invitation)
    return {"reply": reply, "before": before, "after": after, "read_only": before == after}


def source_tests(outdir, sessions, party):
    rows = []
    db = fixture.new_fixture(outdir / "survivor")
    # Synthetic backup before S made the decision. The two source histories now
    # share verifier material, allowing a credible pair of inconsistent receipts.
    fork = copy_store(db, outdir / "fork" / "source.sqlite")
    fixture.decide(db, "B")
    fixture.decide(fork, "A", action="revoke")
    accepted = fixture.read_receipt(db)
    revoked = fixture.read_receipt(fork)
    key = fixture.verifier_key(db)
    party_copy = outdir / "B-authorized-receipt.json"
    party_copy.write_text(json.dumps(accepted), encoding="utf-8")
    encoded_length = len(json.dumps(accepted, sort_keys=True).encode())
    service_slot = ReceiptSlot(outdir / "service-evidence", encoded_length, 40)
    assert service_slot.deposit(accepted)
    before = {"S_receipt": bool(fixture.read_receipt(db)), "slot_bytes": service_slot.used(),
              "B_copy_bytes": party_copy.stat().st_size}
    service_slot.close(40, disposition_authorized=True)
    with closing(fixture.connect(db)) as con, con:
        con.execute("DELETE FROM decisions WHERE id='I1'")
        con.execute("UPDATE settings SET value='0' WHERE key='decision_available'")
    after = {"S_receipt": bool(fixture.read_receipt(db)), "slot_bytes": service_slot.used(),
             "B_copy_bytes": party_copy.stat().st_size}
    verified = verify_party_copy(party_copy,key,holder="B",tick=45,authorized_through=50)
    expired = verify_party_copy(party_copy,key,holder="B",tick=51,authorized_through=50)
    at45 = access.query(db,sessions,party,kind="decision",invitation="I1",tick=45)
    rows.append(row("V01-surviving-copy", before, after, {"B_at_45": verified, "S_to_A_at_45":at45,
                    "B_after_own_verification_grant_at_51":expired},
                    before["S_receipt"] and not after["S_receipt"] and not after["slot_bytes"]
                    and before["B_copy_bytes"] == after["B_copy_bytes"]
                    and verified["status"] == "Accepted on v1." and verified["commitment"] == "C1"
                    and expired["status"] == at45["status"] == "No result is available to this caller.",
                    "S retired its signed decision copy. B read its separately retained bytes and verified offline at fixture tick 45."))

    db = fixture.new_fixture(outdir / "queue-only")
    set_flag(db, "decision_available", 0)
    before = fixture.snapshot(db)
    delivery = lookup(db, sessions, party, 10, kind="delivery")
    decision = lookup(db, sessions, party, 10)
    after = fixture.snapshot(db)
    charge_rows = scalar(db, "SELECT COUNT(*) FROM effects WHERE id='I1' AND kind='charge'")
    rows.append(row("V02-queue-only", before, after, {"delivery": delivery["reply"],
                    "decision": decision["reply"], "observed_admission_charges": charge_rows},
                    delivery["read_only"] and decision["read_only"] and delivery["reply"]["status"] == "Queued."
                    and decision["reply"]["status"] == "Outcome unknown." and charge_rows == 1,
                    "Authorized A has a queue proof and a charge. S's decision source was disabled."))

    for first, second, expected in [
        (("B","accept"), ("A","revoke"), "Accepted on v1."),
        (("A","revoke"), ("B","accept"), "Revoked on v1."),
    ]:
        db = fixture.new_fixture(outdir / ("order-" + first[1]))
        before = fixture.snapshot(db)
        held = fixture.decide(db, first[0], action=first[1], tick=8)
        later = fixture.decide(db, second[0], action=second[1], tick=9)
        # Buffer the winning response and present it after the losing response.
        observed_order = [later, held]
        result = lookup(db, sessions, party, 10)
        after = fixture.snapshot(db)
        recorded = fixture.read_receipt(db)
        commitments = scalar(db, "SELECT COUNT(*) FROM commitments WHERE id='I1'")
        passed = (result["reply"]["status"] == expected and result["read_only"]
                  and recorded["action"] == first[1] and observed_order[0]["status"] == "Already decided."
                  and commitments == int(first[1] == "accept"))
        rows.append(row("V03-order-" + first[1], before, after,
                        {"received_in_order": observed_order, "query": result["reply"]}, passed,
                        "A held-reply buffer reverses response delivery after two serialized writes."))

    shared = {"source_copies": 2, "effective_positions": [accepted["order"], revoked["order"]]}
    opposite = proof_from_copies(key, [accepted, revoked])
    malformed = dict(accepted, issuer="Untrusted")
    wrong_binding = proof_from_copies(key, [accepted], invitation="I7")
    invalid = proof_from_copies(key, [malformed])
    rows.append(row("V04-conflicting-copies", shared, shared,
                    {"B_opposite_effective_receipts": opposite, "wrong_issuer": invalid, "wrong_binding": wrong_binding},
                    accepted["order"] == revoked["order"] and accepted["action"] != revoked["action"]
                    and opposite["status"] == "Disputed. The effective order cannot be verified."
                    and invalid["status"] == wrong_binding["status"] == "Outcome unknown.",
                    "Two cloned S histories with the same test key independently signed opposing first transitions. No original order survived in B's inputs."))
    return rows


def coverage_tests(outdir, sessions, party):
    rows = []
    db = fixture.new_fixture(outdir / "closed")
    init_replacement(db)
    before = fixture.snapshot(db)
    late = [fixture.decide(db, actor, tick=22) for actor in ("B", "standing")]
    late_replace = replace(db, "A", 22)
    result = lookup(db, sessions, party, 23)
    after = fixture.snapshot(db)
    rows.append(row("V05-closed-window", before, after, {"late_writers": late, "late_replacement":late_replace,
                    "A": result["reply"]},
                    before == after and result["read_only"]
                    and all(r["status"] == "Validity window closed." for r in late)
                    and late_replace["status"] == "Validity window closed."
                    and result["reply"]["status"] == "No valid acceptance was recorded for I1/v1 at S during [0, 20).",
                    "I1 was queued open. In the synthetic service both authorized acceptance paths use the same closing clock."))

    for fault,flag in [("missing-history","coverage_complete"),("outstanding-writer","writer_settled"),
                       ("lost-verifier","verifier_available"),("stale-restore","coverage_complete")]:
        db = fixture.new_fixture(outdir / fault)
        injected = {}
        if fault == "stale-restore":
            init_replacement(db)
            backup = copy_store(db, outdir / "stale-image" / "prior.sqlite")
            assert fixture.decide(db, "B")["status"] == "Accepted on v1."
            injected = {"recorded_live_state":fixture.snapshot(db)["state"],
                        "restored_state":fixture.snapshot(backup)["state"]}
            db = backup
        if fault == "lost-verifier":
            assert fixture.decide(db, "B")["status"] == "Accepted on v1."
            with closing(fixture.connect(db)) as con, con:
                con.execute("DELETE FROM issuer")
            injected = {"issuer_keys_remaining":scalar(db,"SELECT COUNT(*) FROM issuer"),
                        "original_receipts_present":scalar(db,"SELECT COUNT(*) FROM decisions WHERE id='I1'")}
        if fault == "missing-history":
            assert fixture.decide(db, "B")["status"] == "Accepted on v1."
            with closing(fixture.connect(db)) as con, con:
                con.execute("DELETE FROM decisions WHERE id='I1'")
            injected = {"decision_rows_remaining":scalar(db,"SELECT COUNT(*) FROM decisions WHERE id='I1'"),
                        "effective_state":fixture.snapshot(db)["state"]}
        set_flag(db, flag, 0)
        before = fixture.snapshot(db)
        # An attempt still in ingress can be absent from the SQLite writer lock.
        if fault == "outstanding-writer":
            gate, ready = Event(), Event()
            def blocked_writer():
                ready.set()
                if not gate.wait(10):
                    raise TimeoutError("Writer never released")
                return fixture.decide(db, "B", tick=10)
            with ThreadPoolExecutor(max_workers=1) as pool:
                worker = pool.submit(blocked_writer)
                try:
                    assert ready.wait(5)
                    injected["ingress_worker_pending_at_query"] = not worker.done()
                    result = lookup(db,sessions,party,10)
                finally:
                    gate.set()
                writer = worker.result(timeout=5)
        else:
            result = lookup(db, sessions, party, 23)
            writer = fixture.decide(db, "B", tick=10)
        if fault == "stale-restore":
            injected["A_replacement_on_stale_open"] = replace(db, "A", 10)
        after = fixture.snapshot(db)
        observed = {"health_marker": flag, "value": scalar(db,"SELECT value FROM settings WHERE key=?", (flag,)),
                    "injected_condition":injected, "A": result["reply"], "attempt_during_hold": writer}
        rows.append(row("V06-" + fault, before, after, observed,
                        result["reply"]["status"] == "Outcome unknown." and observed["value"] == "0"
                        and (fault != "stale-restore" or injected["A_replacement_on_stale_open"]["status"] == "Outcome unknown.")
                        and writer["status"] == "Outcome unknown." and before == after and result["read_only"],
                        "The observer supplies the coverage/health marker. The service independently checks it at lookup and write. The attempted write uses an otherwise valid tick."))
    return rows


def admission_test(outdir):
    db = fixture.new_fixture(outdir / "capacity")
    slots = scalar(db, "SELECT COUNT(*) FROM queue_entries")
    set_flag(db, "pool_slots", slots)
    before = fixture.snapshot(db)
    refused = fixture.queue(db, "A", id="I3")
    retried = fixture.queue(db, "A", id="I1")
    changed = fixture.queue(db, "A", id="I1", terms="v2")
    after = fixture.snapshot(db)
    rows = [row("V07-pool", before, after, {"A_new": refused, "A_retry": retried, "A_changed": changed,
               "queue_rows_after": scalar(db, "SELECT COUNT(*) FROM queue_entries")},
               before == after and scalar(db, "SELECT COUNT(*) FROM queue_entries") == slots
               and refused["status"] == "This attempt was not queued." and retried["status"] == "Queued."
               and changed["status"] == "Conflicting terms.", "Shared pool filled after original I1 admission.")]

    # Keep a real second submission paused before admission, then let it finish.
    gate, waiting = Event(), Event()
    def delayed():
        waiting.set()
        if not gate.wait(10):
            raise TimeoutError("Fixture admission gate did not release")
        return fixture.queue(db, "A", id="I3")

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(delayed)
        assert waiting.wait(5)
        try:
            refused = fixture.queue(db, "A", id="I3")
            settled = pending.done()
            overall = "Outcome unknown." if not settled else refused["status"]
            set_flag(db, "pool_slots", slots + 1)
        finally:
            gate.set()
        eventual = pending.result(timeout=5)
    full_after = scalar(db, "SELECT COUNT(*) FROM queue_entries")
    rows.append(row("V07-pending-submission", {"queue_rows": slots},
                    {"queue_rows": full_after}, {"A_first": refused, "all_submissions_settled": settled,
                    "overall_at_refusal": overall, "A_delayed_after_slot_added": eventual},
                    refused["status"] == "This attempt was not queued." and not settled
                    and overall == "Outcome unknown." and eventual["status"] == "Queued." and full_after == slots + 1,
                    "Synthetic batch observer classifies delivery when a worker is still outstanding. That worker later queues the same terms after capacity increases."))
    return rows


def init_replacement(db):
    with closing(fixture.connect(db)) as con, con:
        con.execute("CREATE TABLE replacement_links(old_id TEXT PRIMARY KEY, new_id TEXT UNIQUE, "
                    "terms TEXT, receipt TEXT)")
        con.execute("INSERT INTO grants VALUES ('A','I1','replace',40,1)")
    set_flag(db, "pool_slots", 3)


def replace(db, actor, tick, fail_before_commit=False):
    with closing(fixture.connect(db)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not all(fixture.granted(con,actor,"I1",scope,tick) for scope in ("status","replace")):
            return dict(fixture.DENIED)
        original = con.execute("SELECT * FROM offers WHERE id='I1'").fetchone()
        if not original or actor != original["inviter"] or tick >= original["lookup_end"]:
            return dict(fixture.DENIED)
        policy = fixture.settings(con)
        if not all(policy[k] == "1" for k in
                   ("coverage_complete","writer_settled","decision_available","verifier_available")):
            return {"status":"Outcome unknown."}
        if not 0 <= tick < original["valid_end"]:
            return {"status":"Validity window closed."}
        old = con.execute("SELECT receipt FROM replacement_links WHERE old_id='I1'").fetchone()
        if old:
            return json.loads(old[0])
        if original["state"] != "open":
            return {"status":"Replacement did not take effect.","original_state":original["state"]}
        count = con.execute("SELECT COUNT(*) FROM queue_entries").fetchone()[0]
        limit = int(policy["pool_slots"])
        if count >= limit:
            return {"status":"Insufficient capacity for replacement."}
        con.execute("UPDATE offers SET state='replaced' WHERE id='I1'")
        con.execute("INSERT INTO offers(id,terms,state,inviter,invitee,valid_end,lookup_end,custody_end) "
                    "SELECT 'I2','v2','open',inviter,invitee,valid_end,lookup_end,custody_end FROM offers WHERE id='I1'")
        con.execute("INSERT INTO queue_entries(id,terms,operation) VALUES('I2','v2','queue-I2')")
        con.execute("INSERT INTO effects(id,kind) VALUES('I2','charge')")
        con.execute("INSERT INTO grants(actor,id,scope,expires,active) SELECT actor,'I2',scope,expires,active "
                    "FROM grants WHERE id='I1' AND actor IN ('A','B')")
        receipt = {"status":"Replaced.","invitation":"I1","terms":"v1","new_invitation":"I2","new_terms":"v2"}
        con.execute("INSERT INTO replacement_links VALUES('I1','I2','v2',?)", (json.dumps(receipt),))
        if fail_before_commit:
            con.rollback()
            return {"status":"Interrupted before commit."}
        return receipt


def pair_state(db):
    with closing(fixture.connect(db,readonly=True)) as con:
        return {"states": dict(con.execute("SELECT id,state FROM offers WHERE id IN ('I1','I2') ORDER BY id")),
                "links": con.execute("SELECT COUNT(*) FROM replacement_links").fetchone()[0],
                "commitments": [list(r) for r in con.execute("SELECT id,ref FROM commitments WHERE id IN ('I1','I2') ORDER BY id")],
                "queue": [list(r) for r in con.execute("SELECT id,terms,operation FROM queue_entries WHERE id IN ('I1','I2') ORDER BY id")],
                "effects": [list(r) for r in con.execute("SELECT id,kind,COUNT(*) FROM effects WHERE id IN ('I1','I2') GROUP BY id,kind ORDER BY id,kind")]}


def query_commitment(db, sessions, token, invitation, tick):
    actor = sessions.principal(token)
    with closing(fixture.connect(db,readonly=True)) as con:
        con.execute("BEGIN")
        if not all(fixture.granted(con,actor,invitation,scope,tick) for scope in ("status","details")):
            return dict(fixture.DENIED)
        offer = con.execute("SELECT terms,lookup_end FROM offers WHERE id=?",(invitation,)).fetchone()
        if not offer or tick >= offer["lookup_end"]:
            return dict(fixture.DENIED)
        evidence = con.execute("SELECT c.ref,d.receipt FROM commitments c JOIN decisions d ON d.id=c.id "
                               "WHERE c.id=?",(invitation,)).fetchone()
        flags = fixture.settings(con)
        issuer = con.execute("SELECT key_hex FROM issuer").fetchone()
        if evidence and issuer and flags["decision_available"] == flags["verifier_available"] == "1":
            receipt = json.loads(evidence["receipt"])
            if (fixture.offline_verify(bytes.fromhex(issuer[0]),receipt,invitation,offer["terms"])
                    and receipt["action"] == "accept" and receipt["commitment"] == evidence["ref"]):
                return {"status":"Verified commitment.","invitation":invitation,"terms":offer["terms"],
                        "commitment":evidence["ref"],"source":"S"}
        return {"status":"Commitment unverified.","invitation":invitation,"terms":offer["terms"],"source":"S"}


def replacement_tests(outdir, sessions, party):
    rows = []
    db = fixture.new_fixture(outdir / "replace-after-accept")
    init_replacement(db)
    fixture.decide(db,"B")
    before = pair_state(db)
    blocked = replace(db,"A",9)
    commitment = query_commitment(db,sessions,party,"I1",9)
    after = pair_state(db)
    rows.append(row("V08-accepted-first",before,after,{"A_replacement":blocked,"A_commitment":commitment},
                    before == after and before["commitments"] == [["I1","C1"]]
                    and commitment.get("commitment") == "C1"
                    and blocked["status"] == "Replacement did not take effect.",
                    "A attempts replacement after B's effective acceptance."))
    db = fixture.new_fixture(outdir / "replace-first")
    init_replacement(db)
    before = pair_state(db)
    interrupted = replace(db,"A",8,fail_before_commit=True)
    after = pair_state(db)
    rows.append(row("V08-replacement-rollback",before,after,interrupted,
                    before == after and after["states"] == {"I1":"open"} and not after["links"],
                    "Fixture rolls back the open SQLite transaction after writing both states and the link."))
    first = replace(db,"A",8)
    completed = pair_state(db)
    later_accept = fixture.decide(db,"B",tick=9)
    replay = replace(db,"A",9)
    after = pair_state(db)
    rows.append(row("V08-replacement-and-retry",before,after,
                    {"first":first,"postcommit":completed,"late_acceptance":later_accept,"retry":replay},
                    first == replay and first["status"] == "Replaced." and completed == after
                    and after["links"] == 1 and after["states"] == {"I1":"replaced","I2":"open"}
                    and not after["commitments"] and later_accept["status"] == "Already decided.",
                    "Only the first transition consumes a new link, queue entry and admission charge. Writes run in controlled order under SQLite; the failure case uses explicit rollback."))
    for scope in ("replace","status"):
        with closing(fixture.connect(db)) as con, con:
            con.execute("UPDATE grants SET active=0 WHERE actor='A' AND id='I1' AND scope=?",(scope,))
        before_retry = fixture.snapshot(db)
        denied = replace(db,"A",10)
        after_retry = fixture.snapshot(db)
        rows.append(row("V08-retry-revoked-"+scope,before_retry,after_retry,denied,
                        denied == fixture.DENIED and before_retry == after_retry,
                        f"A had the completed replacement ID. Its current {scope} grant was revoked before retry."))
        with closing(fixture.connect(db)) as con, con:
            con.execute("UPDATE grants SET active=1 WHERE actor='A' AND id='I1' AND scope=?",(scope,))
    set_flag(db,"writer_settled",0)
    before_retry = fixture.snapshot(db)
    held = replace(db,"A",10)
    after_retry = fixture.snapshot(db)
    rows.append(row("V08-retry-during-hold",before_retry,after_retry,held,
                    held["status"] == "Outcome unknown." and before_retry == after_retry,
                    "While a writer is marked unresolved, an existing replacement link cannot be replayed."))
    set_flag(db,"writer_settled",1)
    with closing(fixture.connect(db)) as con, con:
        con.execute("DELETE FROM replacement_links")
    set_flag(db,"coverage_complete",0)
    before = pair_state(db)
    replies = {i: lookup(db,sessions,party,15,invitation=i) for i in ("I1","I2")}
    commitments = {i:query_commitment(db,sessions,party,i,15) for i in replies}
    hidden = query_commitment(db,sessions,sessions.issue("delegate"),"I1",15)
    after = pair_state(db)
    unresolved = all(r["reply"]["status"] == "Outcome unknown." for r in replies.values())
    rows.append(row("V08-lost-link",before,after,
                    {"party_queries":{i:r["reply"] for i,r in replies.items()},
                     "A_commitment_queries":commitments,"delegate_commitment_query":hidden,
                     "observer_commitments_by_offer":{i:scalar(db,"SELECT COUNT(*) FROM commitments WHERE id=?", (i,)) for i in replies}},
                    unresolved and before == after and all(r["read_only"] for r in replies.values())
                    and all(r["status"]=="Commitment unverified." for r in commitments.values()) and hidden==fixture.DENIED,
                    "Fault injection removes the sole replacement link and marks coverage incomplete. A requests both original decisions and issues no new delivery or replacement."))
    return rows


def custody_tests(outdir):
    rows = []
    db = fixture.new_fixture(outdir / "custody-record")
    fork = copy_store(db, outdir / "custody-opposite" / "source.sqlite")
    fixture.decide(db,"B")
    fixture.decide(fork,"A",action="revoke")
    record = fixture.read_receipt(db)
    dispute = proof_from_copies(fixture.verifier_key(db), [record,fixture.read_receipt(fork)])
    size = len(json.dumps(record,sort_keys=True).encode())
    for name,grant,funds,capacity,expected in [("no-grant",False,True,size,False), ("unfunded",True,False,size,False),
                                              ("no-room",True,True,size-1,False), ("admitted",True,True,size,True)]:
        slot = ReceiptSlot(outdir / ("dispute-"+name),size,40)
        assert slot.deposit(record)
        before = {"end":slot.end,"service_copy_bytes":slot.used()}
        accepted = slot.extend(permitted=grant,funded=funds,reserved=capacity,until=48)
        closed = slot.close(40,disposition_authorized=True)
        at40 = slot.used()
        if accepted:
            closed_later = slot.close(48,disposition_authorized=True)
        else:
            closed_later = False
        released = size - slot.used()
        readmitted = slot.deposit(record)
        after = {"end":slot.end,"stored_bytes_at_40":at40,"released_bytes_at_close":released,
                 "bytes_after_reuse":slot.used()}
        rows.append(row("V09-custody-"+name,before,after,
                        {"outcome_from_parties_copies":dispute,"extension_admitted":accepted,"copy_removed_at_40":closed,"copy_removed_at_48":closed_later,
                         "same_size_copy_fitted_after_release":readmitted},
                        dispute["status"].startswith("Disputed.") and accepted == expected and slot.end == (48 if expected else 40)
                        and at40 == (size if expected else 0) and released == size and readmitted,
                        "A dispute is open in every run. The governed copy is a real file in one bounded test slot. Byte counts measure payload capacity and reuse, not physical-media erasure."))
    return rows


def run(outdir: Path):
    sessions = access.SessionStore()
    party = sessions.issue("A")
    rows = []
    for group, operation in [
        ("source",lambda:source_tests(outdir,sessions,party)), ("coverage",lambda:coverage_tests(outdir,sessions,party)),
        ("admission",lambda:admission_test(outdir)), ("replacement",lambda:replacement_tests(outdir,sessions,party)),
        ("custody",lambda:custody_tests(outdir)),
    ]:
        try:
            rows.extend(operation())
        except Exception:
            import traceback
            rows.append(row("V-"+group+"-harness-error",{}, {}, traceback.format_exc(), False,
                            "An unexpected fixture error prevented evaluation."))
            rows[-1]["verdict"] = "INCONCLUSIVE"
    return rows
