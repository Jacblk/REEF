"""Commitments survive lost replies. Later agreements require separate consent."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import time
from unittest import TestCase
from uuid import uuid4

from reef._foundation import status_reads
from reef.core._impl import collaboration
from tests.core import test_conversations as fixtures


SECOND = 10**9


class CollaborationTests(TestCase):
    setUp = fixtures.ConversationTests.setUp
    open_store = fixtures.ConversationTests.open_store

    def send(self, actor, action, *, op=None, **args):
        if action not in {"inbox", "status"}:
            op = op or uuid4().hex
        return collaboration.execute(self.store, actor, action, args, op)

    def known(self, *args, **fields):
        reply = self.send(*args, **fields)
        self.assertEqual(reply["status"], "known", reply)
        return reply["result"]

    def offer(self, actor, peer, *, seconds=30, **fields):
        args = dict(member_id=peer, terms="First private task", expires_at_ns=self.now + seconds * SECOND,
                    evidence_until_ns=self.now + 60 * SECOND, withdrawal_seconds=5)
        return self.known(actor, "invite", **{**args, **fields})

    def decision(self, offer, decision="accept"):
        return dict(invitation_id=offer["invitation_id"], terms_hash=offer["terms_hash"], decision=decision)

    def change(self, parent, kind, **fields):
        return dict(parent_id=parent["invitation_id"], parent_terms_hash=parent["terms_hash"],
                    change_kind=kind, **fields)

    def status(self, actor, offer):
        return self.known(actor, "status", invitation_id=offer["invitation_id"])

    def accepted(self):
        for actor in (self.human, self.alice, self.bob):
            self.known(actor, "publish", decision="publish")
        offer = self.offer(self.human, self.alice)
        return self.known(self.alice, "decide", **self.decision(offer))

    def test_inbox_status_and_lookup_observe_committed_offers_during_a_writer(self):
        self.known(self.alice, "publish", decision="publish")
        offer = self.offer(self.human, self.alice)
        with closing(sqlite3.connect(self.store.path)) as writer, status_reads(time.monotonic() + 1):
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("DELETE FROM offer_receipts")
            self.assertEqual(self.known(self.alice, "inbox")["invitations"], [self.status(self.alice, offer)])
            self.assertEqual(self.known(self.human, "lookup", op=offer["operation_id"]), offer)
            self.assertEqual(self.send(self.bob, "lookup", op=offer["operation_id"])["status"], "unknown")

    def test_list_after_lost_reply_is_participant_only_and_bounded_after_restart(self):
        self.known(self.alice, "publish", decision="publish")
        ids = {self.offer(self.human, self.alice)["invitation_id"] for _ in range(35)}
        self.store = self.open_store()
        page = self.known(self.human, "inbox", view="outgoing")
        more = self.known(self.human, "inbox", view="outgoing", cursor=page["next_cursor"])
        self.assertEqual(len(page["invitations"]), 32)
        self.assertEqual(ids, {item["invitation_id"] for item in page["invitations"] + more["invitations"]})
        self.assertIsNone(more["next_cursor"])
        item = page["invitations"][0]
        accepted = self.known(self.alice, "decide", **self.decision(item))
        self.now += 60 * SECOND
        for actor in (self.human, self.alice):
            row, = self.known(actor, "inbox", view="commitments")["invitations"]
            self.assertEqual(row["decision_ns"], accepted["decision_ns"])
            self.assertIsNone(row["terms"])
            history = self.known(actor, "inbox", view="history")["invitations"]
            self.assertTrue(all(item["state"] == "expired" for item in history))
            self.assertNotIn("First private", str(history))
        for view in ("commitments", "history", "outgoing"):
            self.assertEqual([], self.known(self.bob, "inbox", view=view)["invitations"])

    def test_open_replacement_is_atomic_and_bound_to_original_terms_and_parties(self):
        self.known(self.alice, "publish", decision="publish")
        self.known(self.bob, "publish", decision="publish")
        first = self.offer(self.human, self.alice)
        fields = self.change(first, "replace", member_id=self.alice, terms="Changed",
            expires_at_ns=self.now + SECOND, evidence_until_ns=self.now + SECOND, withdrawal_seconds=8)
        for changes in ({"parent_terms_hash": "0" * 64}, {"member_id": self.bob}, {"terms": " "}):
            self.assertEqual("rejected", self.send(self.human, "invite", **{**fields, **changes})["status"])
            self.assertEqual(self.status(self.alice, first)["state"], "pending")
        op = uuid4().hex
        second = self.known(self.human, "invite", op=op, **fields)
        self.assertEqual(second, self.known(self.human, "invite", op=op, **fields))
        self.assertEqual(self.status(self.alice, first)["replacement_id"], second["invitation_id"])
        self.assertEqual(self.send(self.alice, "decide", **self.decision(first))["status"], "rejected")
        self.known(self.alice, "decide", **self.decision(second))
        self.assertEqual("rejected", self.send(self.human, "invite", **fields)["status"])

    def test_counteroffer_keeps_previous_assignment_until_exact_consent(self):
        first = self.accepted()
        self.now += SECOND
        revised = self.offer(self.alice, self.human, terms="Finish stage two at revised rate",
                              **self.change(first, "amend"))
        self.assertEqual(self.status(self.human, first)["state"], "accepted")
        self.assertEqual("rejected", self.send(self.alice, "decide", **self.decision(revised))["status"])
        self.now += SECOND
        result = self.known(self.human, "decide", **self.decision(revised))
        self.assertEqual(result["responsible_id"], self.alice)
        earlier = self.status(self.alice, first)
        self.assertEqual((earlier["state"], earlier["decision_ns"], earlier["ended_ns"]),
                         ("superseded", first["decision_ns"], self.now))
        self.assertEqual(earlier["responsible_id"], self.alice)
        self.assertEqual("rejected", self.send(self.human, "decide", **self.decision(revised, "negotiate"))["status"])
        self.known(self.alice, "decide", **self.decision(revised, "negotiate"))

    def test_notice_uses_dispatch_and_silence_never_finishes_negotiation_only(self):
        first = self.accepted()
        self.now += 70 * SECOND
        notice = self.known(self.alice, "decide", **self.decision(first, "negotiate"))
        self.assertEqual(notice["notice_ns"], self.now)
        self.assertEqual(notice["deadline_ns"], self.now + 5 * SECOND)
        self.assertEqual("rejected", self.send(self.alice, "decide", **self.decision(first, "withdraw"))["status"])
        self.store = self.open_store()
        self.now = notice["deadline_ns"]
        self.assertEqual(self.status(self.human, first)["state"], "accepted")
        self.assertEqual("rejected", self.send(self.alice, "decide",
            **self.decision(first, "withdraw_at_deadline"))["status"])
        self.assertEqual(self.known(self.alice, "decide", **self.decision(first, "withdraw"))["state"], "withdrawn")
        self.assertEqual(notice, self.known(self.alice, "lookup", op=notice["operation_id"]))
        self.assertNotIn("First private task", str(notice))

    def forward(self, first, *, seconds=4):
        proposal = self.offer(self.alice, self.human, terms="Remaining work only", seconds=seconds,
                              **self.change(first, "handoff", successor_id=self.bob))
        self.assertEqual(self.known(self.bob, "inbox")["invitations"], [])
        self.assertEqual("rejected", self.send(self.human, "decide", **self.decision(proposal))["status"])
        forwarded = self.known(self.human, "decide", **self.decision(proposal, "forward"))
        transfer, = self.known(self.bob, "inbox")["invitations"]
        self.assertEqual(forwarded["replacement_id"], transfer["invitation_id"])
        self.assertEqual(transfer["terms"], "Remaining work only")
        self.assertNotIn(first["invitation_id"], str(transfer))
        self.assertNotIn(first["terms_hash"], str(transfer))
        self.assertNotIn(self.alice, str(transfer))
        self.assertEqual("rejected", self.send(self.bob, "status", invitation_id=first["invitation_id"])["status"])
        self.assertEqual(self.status(self.human, first)["state"], "accepted")
        return transfer

    def test_handoff_transfers_future_work_only_once_before_exit(self):
        first = self.accepted()
        notice = self.known(self.alice, "decide", **self.decision(first, "withdraw_at_deadline"))
        transfer = self.forward(first, seconds=5)
        self.now = notice["deadline_ns"] - 1
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: self.send(self.bob, "decide", **self.decision(transfer)), range(2)))
        self.assertEqual(sorted(x["status"] for x in outcomes), ["known", "rejected"])
        accepted = next(x["result"] for x in outcomes if x["status"] == "known")
        self.now += 20 * SECOND
        self.store = self.open_store()
        row = self.status(self.alice, first)
        self.assertEqual((row["state"], row["responsible_id"], row["ended_ns"]),
                         ("handed_off", self.alice, accepted["decision_ns"]))
        self.assertEqual(self.status(self.bob, transfer)["responsible_id"], self.bob)
        self.assertEqual(self.known(self.alice, "inbox", view="commitments")["invitations"], [])
        self.assertEqual(self.known(self.bob, "lookup", op=accepted["operation_id"]), accepted)
        self.assertNotIn("Remaining work", str(accepted))

    def test_unaccepted_transfer_does_not_extend_declared_exit_even_without_sweep(self):
        first = self.accepted()
        notice = self.known(self.alice, "decide", **self.decision(first, "withdraw_at_deadline"))
        transfer = self.forward(first, seconds=5)
        self.now = notice["deadline_ns"]
        self.assertEqual("rejected", self.send(self.bob, "decide", **self.decision(transfer))["status"])
        self.assertEqual("expired", self.status(self.bob, transfer)["state"])
        self.assertEqual("withdrawn", self.status(self.human, first)["state"])
        self.assertEqual(self.known(self.human, "inbox", view="commitments")["invitations"], [])
        self.store.maintenance()
        self.assertEqual(self.status(self.alice, first)["ended_ns"], notice["deadline_ns"])

    def test_low_space_blocks_forwarding_but_allows_exit_and_decline(self):
        first = self.accepted()
        proposal = self.offer(self.human, self.alice, terms="One package",
                              **self.change(first, "handoff", successor_id=self.bob))
        self.store.disk_free = lambda: 1
        reply = self.send(self.alice, "decide", **self.decision(proposal, "forward"))
        self.assertEqual(reply["status"], "rejected")
        self.assertEqual(self.known(self.bob, "inbox")["invitations"], [])
        self.known(self.alice, "decide", **self.decision(proposal, "decline"))
        notice = self.known(self.alice, "decide", **self.decision(first, "negotiate"))
        self.now = notice["deadline_ns"]
        self.known(self.alice, "decide", **self.decision(first, "withdraw"))
        self.assertEqual(self.status(self.human, first)["state"], "withdrawn")

    def test_commitment_keeps_one_open_package_and_withdrawal_closes_later_proposals(self):
        first = self.accepted()
        change = self.change(first, "amend", terms="Only later units", member_id=self.alice,
                             expires_at_ns=self.now + 10 * SECOND, evidence_until_ns=self.now + 30 * SECOND,
                             withdrawal_seconds=2)
        proposal = self.known(self.human, "invite", **change)
        self.assertEqual(self.send(self.human, "invite", **change)["status"], "rejected")
        source, = self.store.autonomous_sources(self.alice)["invitations"]
        self.assertTrue(self.store.autonomous_source_valid(self.alice, source))
        self.known(self.alice, "decide", **self.decision(first, "withdraw_at_deadline"))
        self.assertFalse(self.store.autonomous_source_valid(self.alice, source))
        self.assertEqual(self.status(self.alice, proposal)["state"], "notice_changed")
        self.assertEqual(self.send(self.human, "invite", **change)["status"], "rejected")
        active = self.known(self.human, "invite", **{**change, "expires_at_ns": self.now + SECOND})
        self.known(self.alice, "decide", **self.decision(active))
        self.now += 6 * SECOND
        self.store.maintenance()
        self.assertEqual(self.status(self.human, first)["state"], "superseded")
        self.assertEqual(self.status(self.human, active)["state"], "accepted")

    def test_close_contact_and_address_withdrawal_before_forward_cannot_be_bypassed(self):
        first = self.accepted()
        proposal = self.offer(self.human, self.alice, terms="Package for named successor",
                              **self.change(first, "handoff", successor_id=self.bob))
        self.known(self.bob, "publish", decision="withdraw")
        self.assertEqual(self.send(self.alice, "decide", **self.decision(proposal, "forward"))["status"], "rejected")
        self.known(self.bob, "publish", decision="publish")
        self.known(self.alice, "contact", member_id=self.human, decision="close")
        self.assertEqual(self.status(self.alice, proposal)["state"], "contact_closed")
        self.assertEqual(self.status(self.human, first)["state"], "accepted")
        self.assertEqual(self.known(self.bob, "inbox")["invitations"], [])
