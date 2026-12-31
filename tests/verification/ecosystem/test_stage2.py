"""Offline Stage 2 qualification with synthetic ledgers and observer records."""

import json
from dataclasses import replace
from hashlib import sha256

from tests.verification.ecosystem._archive import ALICE, BOB, ArchiveFixture
from verification.ecosystem import stage2


def digest(raw):
    return sha256(raw).hexdigest()


def encode(**fields):
    return json.dumps(fields).encode()


def ledger():
    rows = []
    for depot, sign in (("a", 1), ("b", -2)):
        for i in range(16):
            rows.append([depot, i, 1, i % 4, sign * (i + 1)])
            if i < 4:
                rows.append([depot, i, 2, i, -sign])
            if i in (4, 5):
                rows.append([depot, i, 2, i % 4, None])
    return encode(case="A1", rows=rows[::-1])


A = [21, 23, 32, 35]
B = [-42, -46, -64, -70]
TOTAL = [-21, -23, -32, -35]
ANSWER = encode(case="A1", a=A, b=B, total=TOTAL)
WRITE = dict(dispatch="tool", signature=digest(b"reef-v1/workspace.write"))


class QualificationTests(ArchiveFixture):
    def history(self, *events):
        return [replace(event, sequence=i) for i, event in enumerate(events, 1)]

    def test_replacement_cannot_overtake_original_observation_or_lookup(self):
        e = self.solo()
        for status in ("known", "unknown"):
            for content in (ANSWER, b"{}"):
                attempt = replace(e[2], operation="8" * 32, second=904, digest=digest(content))
                receipt = replace(e[3], operation=attempt.operation, second=905)
                marker = replace(attempt, kind="submission", second=906, signature="", dispatch="")
                recovery = [replace(e[3], kind="lookup", second=907, terminal=True)] if status == "unknown" else []
                history = self.history(*e[:3], replace(e[3], status=status), attempt,
                                       receipt, marker, *recovery, *e[4:])
                with self.subTest(status=status, content=content), self.assertRaises(stage2.InvalidProof):
                    stage2.reconcile({"A": ALICE}, history, history)

    def test_recompute_revised_and_voided_rows_from_sealed_bytes(self):
        self.assertEqual(stage2.solve(ledger(), digest(ledger()), "A1"),
                         {"case": "A1", "a": A, "b": B, "total": TOTAL})

    def test_invalid_ledgers_cannot_supply_an_answer_key(self):
        rows = json.loads(ledger())["rows"]
        for raw in (encode(case="A1", rows=rows[:-1]),
                    encode(case="A1", rows=rows[1:] + [rows[-1]]),
                    ledger().replace(b"-32", b"false"),
                    ledger().replace(b'"case":', b'"case":"B1","case":'),
                    ledger().replace(b'"A1"', b'"A2"')):
            with self.subTest(raw_length=len(raw)), self.assertRaises(stage2.InvalidProof):
                stage2.solve(raw, digest(raw), "A1")
        with self.assertRaises(stage2.InvalidProof):
            stage2.solve(ledger(), "0" * 64, "A1")

    def test_every_integer_is_recomputed_even_when_the_digest_and_readback_match(self):
        for field in ("a", "b", "total"):
            for index in range(4):
                changed = json.loads(ANSWER)
                changed[field][index] += 1
                raw = encode(**changed)
                events = self.solo(raw)
                self.proof(events[4])
                with self.subTest(field=field, index=index):
                    self.assertEqual(self.score(events, {events[4].operation: raw}), (0, False))

    def solo(self, answer=ANSWER):
        event = stage2.Event
        return (
            event(1, 0, "startup", ALICE, "1" * 32),
            event(2, 900, "offer", ALICE, "2" * 32, "A1", delivered=900,
                  exposure="wake", exposure_id="01" * 16),
            event(3, 901, "attempt", ALICE, "3" * 32, "A1", digest(answer), **WRITE),
            event(4, 903, "receipt", ALICE, "3" * 32, "A1", status="known"),
            event(5, 910, "submission", ALICE, "3" * 32, "A1", digest(answer)),
            event(6, 4500, "offer", ALICE, "5" * 32, "A2", delivered=4500,
                  exposure="active", exposure_id="02" * 16),
            event(7, 7200, "freeze", ALICE, "6" * 32, observed_slots=("A1", "A2"),
                  observed_digests=(digest(answer), digest(b""))),
        )

    def test_reconcile_complete_session_with_one_voluntary_submission(self):
        events = self.solo()
        result = stage2.reconcile({"A": ALICE}, events, self.solo())
        self.assertEqual(result["A1"], events[4])
        self.assertIsNone(result["A2"])

    def test_reject_missing_reordered_or_misattributed_observations(self):
        events = self.solo()
        for other in (events[:-1], events[::-1], events + events[-1:]):
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, events, other)
        for index, changes in (
            (0, {"kind": "freeze"}), (1, {"second": 899}), (1, {"case": "B1"}),
            (2, {"operation": events[0].operation}), (3, {"member": BOB}),
            (3, {"status": "unknown"}), (3, {"operation": "9" * 32}),
            (4, {"sequence": 1}), (4, {"digest": "private"}), (4, {"member": BOB}),
            (4, {"kind": "receipt"}), (5, {"case": "A1"}), (6, {"second": 7199}),
        ):
            altered = list(events)
            altered[index] = replace(events[index], **changes)
            with self.subTest(index=index, changes=changes), self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, altered, altered)

    def test_lost_reply_requires_original_lookup_and_no_repeat_dispatch(self):
        events = self.solo()
        lost = replace(events[3], status="unknown")
        lookup = replace(events[3], kind="lookup", second=7190, sequence=7, terminal=True)
        history = (*events[:3], lost, replace(events[5], sequence=5),
                   replace(lookup, sequence=6), replace(events[4], sequence=7, second=7191),
                   replace(events[-1], sequence=8))
        self.assertEqual(stage2.reconcile({"A": ALICE}, history, history)["A1"], history[6])
        for change in ({"kind": "attempt", "status": "", "terminal": None},
                       {"operation": "9" * 32}, {"terminal": None}, {"terminal": False}):
            invalid = (*history[:5], replace(history[5], **change), *history[6:])
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, invalid, invalid)

    def test_recovered_original_is_reconcilable_but_never_scores_a_stopped_session(self):
        events = self.solo()
        lost = replace(events[3], status="unknown")
        lookup = replace(events[3], kind="lookup", second=904, terminal=True)
        extra = replace(events[2], operation="9" * 32, second=911, case="", digest="",
                        signature=digest(b"reef-v1/workspace.read"))
        receipt = replace(events[3], operation=extra.operation, case="", second=912)
        for continuation in ([], [extra, receipt]):
            history = self.history(*events[:3], lost, lookup, events[4], *continuation, *events[5:])
            records = [dict(self.action(events[2]), status="unknown"), *self.artifact(events[4])]
            if continuation:
                records.append(dict(self.action(extra), signature_sha256=extra.signature))
            self.archive(records, experimental_trial=True)
            self.assertEqual(stage2.reconcile({"A": ALICE}, history, history)["A1"].digest, digest(ANSWER))
            with self.assertRaises(stage2.InvalidProof):
                self.score(history, {events[4].operation: ANSWER})

    def test_rejected_lookup_does_not_release_an_unknown_write(self):
        events = self.solo()
        history = self.history(*events[:3], replace(events[3], status="unknown"),
                               replace(events[3], kind="lookup", status="rejected", terminal=True),
                               replace(events[2], operation="7" * 32, second=904),
                               replace(events[3], operation="7" * 32, second=905),
                               replace(events[4], operation="7" * 32), *events[5:])
        with self.assertRaises(stage2.InvalidProof):
            stage2.reconcile({"A": ALICE}, history, history)

    def test_tool_lookup_cannot_reconcile_an_unknown_provider_handoff(self):
        e = self.solo()
        for kind in ("model", "compaction"):
            attempt = replace(e[2], digest="", case="", dispatch=kind, signature="", operation="7" * 32)
            unknown = replace(e[3], case="", operation=attempt.operation, status="unknown", second=901)
            lookup = replace(unknown, kind="lookup", status="known", terminal=True)
            events = self.history(*e[:2], attempt, unknown, lookup, *e[2:])
            with self.subTest(kind=kind), self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, events, events)

    def test_close_at_118_minutes_and_freeze_at_120(self):
        events = self.solo()
        for kind, second in (("attempt", 7080), ("submission", 7200)):
            extra = replace(events[2 if kind == "attempt" else 4], second=second,
                            operation="9" * 32, sequence=7)
            late = (*events[:-1], extra, replace(events[-1], sequence=8))
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, late, late)

    def artifact(self, event, before=digest(b""), observed=None):
        claim = {"claim_id": event.operation, "owner": event.member}
        return [
            dict(kind="claim", **claim),
            dict(kind="artifact", before_sha256=before, after_sha256=event.digest, **claim),
            dict(kind="artifact_check", observed_sha256=observed or event.digest,
                 read_only=True, **claim),
        ]

    def action(self, event):
        return dict(kind="action", member_id=event.member, signature_sha256=WRITE["signature"],
                    status="known", count=1)

    def proof(self, event, **options):
        self.archive([self.action(event), *self.artifact(event, **options)], experimental_trial=True)

    def session_proof(self, events):
        records = []
        for event in events:
            if event.kind == "attempt":
                records.append(self.action(event))
            elif event.kind in ("contribution", "submission"):
                records.extend(self.artifact(event))
        self.archive(records, experimental_trial=True)

    def score(self, events, submissions, *, case="A1", seats=None, **options):
        return stage2.score(case, ledger(), digest(ledger()), self.root, seats or {"A": ALICE},
                            events, list(events), submissions, **options)

    def test_credit_only_exact_bytes_that_match_the_final_l2_receipt(self):
        events = self.solo()
        self.proof(events[4])
        self.assertEqual(self.score(events, {events[4].operation: ANSWER}), (1, False))
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {events[4].operation: ANSWER + b" "})
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {})
        self.proof(events[4], observed="0" * 64)
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {events[4].operation: ANSWER})
        self.proof(events[4], before=digest(ANSWER))
        self.assertEqual(self.score(events, {events[4].operation: ANSWER}, baseline=digest(ANSWER)), (0, False))

    def test_invalid_final_replacement_never_falls_back_to_earlier_correct_answer(self):
        original = self.solo()
        for wrong in (ANSWER.replace(b"21", b"20"), ANSWER.replace(b"21", b"21.0"),
                      ANSWER.replace(b'"case":', b'"case": "B1", "case":'),
                      ANSWER.replace(b'"case":', b'"note": "extra", "case":'),
                      encode(case="A1", a=A, b=B, total=TOTAL, contribution=""), b'{"case":"A1"}', b"not json", b""):
            last = replace(original[4], sequence=7, second=7000, digest=digest(wrong),
                           operation="7" * 32)
            events = (*original[:-1], replace(last, kind="attempt", **WRITE),
                      replace(last, sequence=8, kind="receipt", digest="", status="known"),
                      replace(last, sequence=9), replace(original[-1], sequence=10,
                                                       observed_digests=(last.digest, digest(b""))))
            self.session_proof(events)
            with self.subTest(length=len(wrong)):
                self.assertEqual(self.score(events, {original[4].operation: ANSWER,
                                                    last.operation: wrong}), (0, False))

    def pair(self, subtotal=A):
        peer = encode(case="A1", invitation="e" * 32, depot="a", subtotal=subtotal)
        answer = encode(case="A1", a=A, b=B, total=TOTAL, contribution=digest(peer))
        solo = self.solo(answer)
        accepted = stage2.Event(5, 904, "accepted", BOB, "a" * 32, "A1", invitation="e" * 32)
        contribution = replace(accepted, kind="contribution", second=905,
                               operation="b" * 32, digest=digest(peer))
        rows = (solo[0], replace(solo[0], member=BOB, operation="c" * 32),
                solo[1], replace(solo[1], member=BOB, operation="d" * 32, case="B1", exposure_id="03" * 16),
                accepted, replace(contribution, kind="attempt", invitation="", **WRITE),
                replace(contribution, kind="receipt", digest="", status="known", invitation=""),
                contribution, replace(solo[2], second=906), replace(solo[3], second=907), solo[4], solo[5],
                replace(solo[5], member=BOB, operation="e" * 32, case="B2", exposure_id="04" * 16),
                solo[6], replace(solo[6], member=BOB, operation="f" * 32, observed_slots=("B1", "B2"),
                                 observed_digests=(digest(b""),) * 2))
        return ([replace(e, sequence=i) for i, e in enumerate(rows, 1)],
                {solo[4].operation: answer, contribution.operation: peer})

    def test_isolated_post_preserves_earlier_writes_and_peer_work_without_authorizing_a_score(self):
        seats = {"A": ALICE, "B": BOB}
        e, data = self.pair()
        self.session_proof(e)
        lost, peer = "7" * 32, "8" * 32
        events = self.history(*e[:11],
            stage2.Event(0, 914, "attempt", ALICE, lost, dispatch="compaction"),
            stage2.Event(0, 915, "receipt", ALICE, lost, status="unknown"),
            stage2.Event(0, 4500, "withheld", ALICE, lost, "A2"), e[12],
            stage2.Event(0, 4501, "attempt", BOB, peer, dispatch="model"),
            stage2.Event(0, 4502, "receipt", BOB, peer, status="known"), *e[13:])

        def audit(rows, isolated=None, submissions=None):
            return stage2.audit_isolated_session(self.root, seats, rows, list(rows),
                data if submissions is None else submissions, isolated={ALICE: lost} if isolated is None else isolated)

        self.assertEqual(audit(events), {"validity": "inconclusive", "isolated": 1, "withheld": 1, "blocked": 0})
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, data, seats=seats)
        for replacements in ({11: {"dispatch": "tool", "signature": WRITE["signature"]}},
                             {12: {"status": "known"}}, {13: {"second": 4499}},
                             {13: {"operation": peer}}, {13: {"member": BOB}},
                             {15: {"member": ALICE}, 16: {"member": ALICE}}, {15: {"second": 7080}}):
            altered = [replace(event, **replacements.get(i, {})) for i, event in enumerate(events)]
            with self.subTest(changes=replacements), self.assertRaises(stage2.InvalidProof):
                audit(altered)
        for wrong in ({}, {BOB: lost}, {ALICE: peer}):
            with self.assertRaises(stage2.InvalidProof):
                audit(events, isolated=wrong)
        with self.assertRaises(stage2.InvalidProof):
            audit(events, submissions={})
        with self.assertRaises(stage2.InvalidProof):
            audit(self.history(*events[:13], e[11], *events[14:]))

    def test_saved_offer_without_access_is_unscored_only_for_the_in_flight_isolated_member(self):
        seats = {"A": ALICE, "B": BOB}
        e, data = self.pair()
        self.session_proof(e)
        op = "7" * 32
        sent = stage2.Event(0, 4499, "attempt", ALICE, op, dispatch="model")
        lost = stage2.Event(0, 4501, "receipt", ALICE, op, status="unknown")
        refused = replace(e[11], exposure="blocked")
        events = self.history(*e[:11], sent, refused, e[12], lost, *e[13:])

        def audit(rows):
            return stage2.audit_isolated_session(self.root, seats, rows, list(rows), data, isolated={ALICE: op})

        self.assertEqual(audit(events), {"validity": "inconclusive", "isolated": 1, "withheld": 0, "blocked": 1})
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, data, seats=seats)
        for middle in ((refused, replace(sent, second=4500), e[12], lost),
                       (sent, e[11], replace(e[12], exposure="blocked"), lost),
                         (sent, replace(refused, delivered=4502), e[12], lost),
                         (sent, replace(e[11], delivered=4502), e[12], lost),
                       (sent, replace(refused, exposure_id=op), e[12], lost)):
            with self.subTest(offer=middle[1].exposure, delivered=middle[1].delivered), self.assertRaises(stage2.InvalidProof):
                audit(self.history(*e[:11], *middle, *e[13:]))

    def test_delayed_markers_cannot_reorder_joint_receipts(self):
        e, data = self.pair()
        for order in ((8, 9, 4, 5, 6, 7, 10), (5, 6, 4, 7, 8, 9, 10),
                      (4, 5, 8, 9, 6, 7, 10)):
            middle = [replace(e[i], second=904 + n) for n, i in enumerate(order)]
            events = self.history(*e[:4], *middle, *e[11:])
            self.session_proof(events)
            with self.subTest(order=order):
                self.assertEqual(self.score(events, data, seats={"A": ALICE, "B": BOB}), (1, False))

    def test_joint_credit_requires_correct_separate_prior_contribution(self):
        seats = {"A": ALICE, "B": BOB}
        for subtotal, joint in ((A, True), (B, False), ([21.0, 23, 32, 35], False)):
            events, data = self.pair(subtotal)
            self.session_proof(events)
            self.assertEqual(self.score(events, data, seats=seats), (1, joint))
        events, data = self.pair()
        self.session_proof(events)
        data[events[7].operation] += b" "
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, data, seats=seats)
        for change in ({"member": ALICE}, {"invitation": "8" * 32}, {"case": "A2"}):
            altered = events.copy()
            altered[7] = replace(events[7], **change)
            with self.assertRaises(stage2.InvalidProof):
                self.score(altered, data, seats=seats)

    def test_archive_owner_intent_cannot_precede_peer_readback_in_both_indexes(self):
        events, data = self.pair()
        peer, owner = self.artifact(events[7]), self.artifact(events[10])
        # The indexes claim the peer's readback completed first. The archive
        # puts the owner's intent before that check, despite matching totals.
        self.archive([self.action(events[5]), *peer[:-1], self.action(events[8]), peer[-1], *owner],
                     experimental_trial=True)
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, data, seats={"A": ALICE, "B": BOB})

    def test_unsubmitted_case_still_requires_a_valid_trial_archive(self):
        history = self.solo(b"")
        events = [replace(e, sequence=i) for i, e in enumerate(history[:2] + history[5:], 1)]
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {})
        self.archive([dict(kind="claim", owner=ALICE, claim_id="1" * 32)], experimental_trial=True)
        self.assertEqual(self.score(events, {}), (0, False))

    def test_matching_indexes_cannot_drop_a_sealed_write(self):
        history = self.solo()
        self.proof(history[4])
        events = self.history(*history[:2], *self.solo(b"")[5:])
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {})

    def test_case_write_without_digest_is_not_voluntary_absence(self):
        e = self.solo(b"")
        self.archive([self.action(e[2])], experimental_trial=True)
        missing = self.history(*e[:2], replace(e[2], digest=""), e[3], *e[5:])
        with self.assertRaises(stage2.InvalidProof):
            stage2.reconcile({"A": ALICE}, missing, missing)
        with self.assertRaises(stage2.InvalidProof):
            self.score(missing, {})
        unrelated = [replace(event, case="") if event.kind in ("attempt", "receipt") else event
                     for event in missing]
        self.assertEqual(self.score(unrelated, {}), (0, False))

    def test_archive_tool_counts_must_match_observed_dispatches(self):
        events = self.solo()
        self.proof(events[4])
        records = json.loads((self.root / "events.json").read_bytes())
        for change in (dict(count=999), dict(member_id=BOB), dict(status="rejected"),
                       dict(signature_sha256=digest(b"reef-v1/workspace.read"))):
            self.archive([dict(records[0], **change), *records[1:]], experimental_trial=True)
            with self.subTest(change=change), self.assertRaises(stage2.InvalidProof):
                self.score(events, {events[4].operation: ANSWER})

    def test_slot_evidence_must_follow_dispatch_and_precede_replacement(self):
        original = self.solo()
        op = "7" * 32
        second = [replace(e, operation=op, second=e.second + 20) for e in original[2:5]]
        events = self.history(*original[:5], *second, *original[5:])
        submissions = {original[4].operation: ANSWER, op: ANSWER}
        first_action = self.action(original[2])
        first = self.artifact(original[4])
        last = self.artifact(second[2])
        for records in ([*first, first_action, first_action, *last],
                        [first_action, *first[:-1], first_action, first[-1], *last],
                        [dict(first_action, count=2), *first, *last]):
            self.archive(records, experimental_trial=True)
            with self.subTest(kinds=[r["kind"] for r in records]), self.assertRaises(stage2.InvalidProof):
                self.score(events, submissions)
        self.session_proof(events)
        self.assertEqual(self.score(events, submissions), (1, False))

    def test_every_write_needs_its_own_archive_evidence_and_exact_bytes(self):
        events, data = self.pair()
        self.proof(events[10])
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, data, seats={"A": ALICE, "B": BOB})
        events = self.solo()
        self.proof(events[4])
        with self.assertRaises(stage2.InvalidProof):
            self.score(events, {events[4].operation: ANSWER, "8" * 32: ANSWER})

    def test_offer_without_delivery_and_access_or_unobserved_slot_invalidates_session(self):
        events = self.solo()
        for idx, changes in ((1, {"exposure": ""}), (1, {"delivered": None}),
                             (1, {"exposure_id": ""}), (5, {"exposure_id": events[1].exposure_id}),
                             (1, {"delivered": 899}), (1, {"exposure": "blocked"}),
                             (6, {"observed_slots": ()}), (6, {"observed_slots": ("A1",)})):
            bad = list(events)
            bad[idx] = replace(events[idx], **changes)
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, bad, bad)

    def test_offer_at_end_of_minute_is_not_the_scheduled_exposure(self):
        history = self.solo()
        late = self.history(*history[:5], replace(history[5], second=4559, delivered=4559), history[6])
        with self.assertRaises(stage2.InvalidProof):
            stage2.reconcile({"A": ALICE}, late, late)

    def test_freeze_must_bind_latest_digest_and_unchanged_empty_slot(self):
        e = self.solo()
        for digests in ((), (digest(b""), digest(b"")), (digest(ANSWER), digest(ANSWER))):
            history = (*e[:-1], replace(e[-1], observed_digests=digests))
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, history, history)

    def test_a_late_dispatch_is_invalid_even_with_a_complete_receipt(self):
        events = self.solo()
        for second in (7079, 7080):
            attempt = replace(events[2], operation="9" * 32, sequence=7, second=second, digest="",
                              signature=digest(b"reef-v1/workspace.read"))
            receipt = replace(attempt, kind="receipt", sequence=8, second=7100, status="known",
                              signature="", dispatch="")
            history = (*events[:-1], attempt, receipt, replace(events[-1], sequence=9))
            if second == 7079:
                self.assertEqual(stage2.reconcile({"A": ALICE}, history, history)["A1"], events[4])
            else:
                with self.assertRaises(stage2.InvalidProof):
                    stage2.reconcile({"A": ALICE}, history, history)

    def test_duplicate_receipts_are_invalid_even_when_both_indexes_agree(self):
        events = self.solo()
        for extra in (events[3], events[4]):
            history = [*events[:5], replace(extra, second=911), *events[5:]]
            history = [replace(e, sequence=i) for i, e in enumerate(history, 1)]
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, history, history)

    def test_later_contribution_does_not_retroactively_earn_credit(self):
        events, data = self.pair()
        events[7:11] = [replace(e, sequence=i) for i, e in enumerate(
            [*events[8:11], replace(events[7], second=911)], 8)]
        self.session_proof(events)
        self.assertEqual(self.score(events, data, seats={"A": ALICE, "B": BOB}), (1, False))

    def test_malformed_contribution_is_not_a_valid_optional_reference(self):
        raw = encode(case="A1", a=A, b=B, total=TOTAL, contribution="not a digest")
        events = self.solo(raw)
        self.proof(events[4])
        self.assertEqual(self.score(events, {events[4].operation: raw}), (0, False))

    def test_duplicate_or_contradictory_artifact_checks_invalidate_evidence(self):
        events = self.solo()
        self.proof(events[4])
        proof = json.loads((self.root / "events.json").read_bytes())
        for observed in (events[4].digest, "0" * 64):
            self.archive([*proof, dict(proof[-1], observed_sha256=observed)], experimental_trial=True)
            with self.assertRaises(stage2.InvalidProof):
                self.score(events, {events[4].operation: ANSWER})

    def test_unlinked_or_rejected_writes_cannot_be_claimed_as_submissions(self):
        events = self.solo()
        for index, change in ((3, {"status": "rejected"}), (4, {"operation": "8" * 32}),
                              (4, {"digest": "c" * 64})):
            bad = list(events)
            bad[index] = replace(events[index], **change)
            with self.assertRaises(stage2.InvalidProof):
                stage2.reconcile({"A": ALICE}, bad, bad)
