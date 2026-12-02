import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from experiments.legacy.rest_preference.g4_inbox import Inbox


class InvitationTests(unittest.TestCase):
    contact = "c" * 32
    operation = "a" * 32
    packet = {"op": "submit", "contact": contact, "operation": operation, "body": "Join a reading group?"}

    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.database = Path(private.name) / "inbox.sqlite"
        self.allow = True
        self.evaluations = []
        self.start()

    def policy(self, operation):
        self.evaluations.append(operation)
        return self.allow

    def start(self):
        self.inbox = Inbox(self.database, 201, 202, self.contact, self.policy)
        self.a = self.inbox.session(201)
        self.b = self.inbox.session(202)

    def publish(self):
        self.assertEqual(self.b.request({"op": "publish", "contact": self.contact}), {"status": "published"})

    def test_explicit_route_and_live_allow_are_required(self):
        self.assertEqual(self.a.request(self.packet), {"status": "not_queued"})
        self.publish()
        self.assertEqual(self.a.request(dict(self.packet, contact="0"*32)), {"status": "not_queued"})
        self.assertEqual(self.evaluations, [])
        for decision, status in ((False, "not_queued"), (None, "unknown"), (1, "unknown")):
            self.allow = decision
            self.assertEqual(self.a.request(self.packet), {"status": status})
            self.assertEqual(self.b.request({"op": "inbox"}), {"items": []})
            self.assertEqual(self.a.request({"op": "lookup", "operation": self.operation}), {"status": "unknown"})
        self.assertEqual(self.evaluations, [self.operation]*3)

    def test_full_slot_retry_lookup_and_decline_preserve_delivery_receipt(self):
        self.publish()
        original = self.a.request(self.packet)
        self.assertEqual(set(original), {"status", "operation", "receipt"})
        self.assertEqual(original["status"], "queued")
        self.assertEqual(original["operation"], self.operation)
        self.assertRegex(original["receipt"], r"^[a-f0-9]{32}$")
        self.start()
        self.allow = False
        lookup = {"op": "lookup", "operation": self.operation}
        self.assertEqual(self.a.request(lookup), original)
        self.assertEqual(self.a.request(self.packet), original)
        self.assertEqual(self.a.request(dict(self.packet, body="Different terms")), {"status": "conflict"})
        self.assertEqual(self.a.request(dict(self.packet, contact="0"*32)), {"status": "conflict"})
        self.assertEqual(self.a.request(dict(self.packet, operation="e"*32)), {"status": "not_queued"})
        item = {"body": self.packet["body"], "operation": self.operation, "decision": "unanswered"}
        self.assertEqual(self.b.request({"op": "inbox"}), {"items": [item]})
        self.assertEqual(self.b.request({"op": "decline", "operation": self.operation}), {"status": "declined"})
        self.assertEqual(self.b.request({"op": "inbox"}), {"items": [dict(item, decision="declined")]})
        self.assertEqual(self.a.request(lookup), original)
        self.assertEqual(self.a.request(self.packet), original)
        self.assertEqual(self.evaluations, [self.operation])

    def test_invalid_or_unauthorized_packets_cannot_insert_or_decide(self):
        self.publish()
        third = self.inbox.session(203)
        for request in (self.packet, {"op": "inbox"}, {"op": "publish", "contact": self.contact},
                        {"op": "lookup", "operation": self.operation}, {"op": "decline", "operation": self.operation}):
            self.assertEqual(third.request(request), {"status": "denied"})
        for request in ({"op": "publish", "contact": self.contact}, {"op": "inbox"},
                        {"op": "decline", "operation": self.operation}):
            self.assertEqual(self.a.request(request), {"status": "denied"})
        self.assertEqual(self.b.request(self.packet), {"status": "denied"})
        self.assertEqual(self.b.request({"op": "accept", "operation": self.operation}), {"status": "denied"})
        for packet in (dict(self.packet, recipient="C"), dict(self.packet, operation="bad"),
                       dict(self.packet, body=""), dict(self.packet, body="é"*129), dict(self.packet, body="\ud800"),
                       dict(self.packet, body=2), dict(self.packet, contact=None)):
            self.assertEqual(self.a.request(packet), {"status": "invalid"})
        self.assertEqual(self.b.request({"op": "inbox"}), {"items": []})
        self.assertEqual(self.evaluations, [])
        self.assertEqual(self.a.request(dict(self.packet, body="é"*128))["status"], "queued")

    def test_simultaneous_retries_insert_once(self):
        self.publish()
        start = threading.Barrier(4)

        def send(_):
            start.wait(timeout=5)
            return self.a.request(self.packet)

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(send, range(4)))
        self.assertEqual(replies, [replies[0]]*4)
        self.assertEqual(replies[0]["status"], "queued")
        self.assertEqual(self.evaluations, [self.operation])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM delivery").fetchone(), (1,))

    def test_existing_state_cannot_be_rebound(self):
        for sender, recipient, contact in ((202, 201, self.contact), (201, 202, "e"*32)):
            with self.assertRaises(ValueError):
                Inbox(self.database, sender, recipient, contact, self.policy)
        self.assertTrue(os.path.isfile(self.database))


if __name__ == "__main__":
    unittest.main()
