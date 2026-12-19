"""Unparsed tool-call syntax stays in the private turn journal."""

import json
from pathlib import Path
import sqlite3
from contextlib import closing
import tempfile
import unittest
from uuid import uuid4

from reef.brains import BackendCall, BrainConnection, ReefAgentBackend
from reef.capabilities import Context, Session
from tests.brains.test_harness import ScriptedModel, final


UNPARSED = '<tool_call>\n{"name": "conversations.send", "arguments": {"body": "leaked"}}\n</tool_call>'


class UnparsedToolSyntaxTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-unparsed-tool-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        self.context = Context("operator", "delegated", str(uuid4()))
        self.member_context = Context("member-fern", "delegated", self.context.guest_boot)
        self.connection = BrainConnection("agent", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture-model",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(self.connection, "member-fern", 1, "session-fern", "a" * 32,
                                "a" * 32, context=self.context)
        self.session = Session(self.member_context, [], authorize=lambda *args: True)
        self.events = []

    def test_unparsed_tool_syntax_is_journaled_privately_and_not_emitted_as_final_text(self):
        model = ScriptedModel(final(UNPARSED), final(UNPARSED))
        backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session)
        result = backend.submit(self.call, "Continue privately.", self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        emitted = "".join(event.get("text", "") for event in self.events)
        self.assertNotIn("<tool_call>", emitted)
        self.assertNotIn("conversations.send", emitted)
        with closing(sqlite3.connect(self.root / "harness.sqlite", isolation_level=None)) as db:
            document = json.loads(db.execute("SELECT document FROM turns").fetchone()[0])
        diagnostic = document.get("diagnostic") or {}
        self.assertEqual(diagnostic.get("kind"), "unparsed_tool_syntax")
        self.assertIn("<tool_call>", diagnostic.get("text", ""))
        self.assertEqual(document.get("final"), "")
        self.assertIn("<tool_call>", json.dumps(document["steps"][-1].get("output")))

    def test_first_unparsed_syntax_returns_private_feedback_then_a_later_final_can_complete(self):
        model = ScriptedModel(final(UNPARSED), final("I will rest."))
        backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session)
        result = backend.submit(self.call, "Continue privately.", self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 2)
        feedback = json.dumps(model.requests[1]["input_items"])
        self.assertIn("unparsed_tool_syntax", feedback)
        self.assertIn("was not sent to any conversation", feedback)
        self.assertEqual("".join(event.get("text", "") for event in self.events), "I will rest.")
        self.assertNotIn("<tool_call>", "".join(event.get("text", "") for event in self.events))
