"""Independent rules are verified before the existing Session exposes a choice."""

import copy
import os
import shutil
import tempfile
from pathlib import Path
import unittest

from experiments.task_lifecycle.rules import RulesAdapter
from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_rules import FrozenTaskRule, NativeTaskRule, build_rule, canonical, rule_reference
import tests.experiments.task_lifecycle.test_task_controller as controller
from experiments.task_lifecycle.task_memory import TaskLedger


RUN = "a" * 32
TASK = "b" * 32
SCOPE = RUN + ":11111111-1111-4111-8111-111111111111"
BOOT = "22222222-2222-4222-8222-222222222222"


class IndependentRuleTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-independent-rule-")
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name) / "rule.json"

    def provision(self, choice="defer"):
        document = build_rule(choice, run_id=RUN, task_id=TASK, scope=SCOPE)
        self.path.write_bytes(canonical(document))
        binding = {"run_id": RUN, "task_id": TASK, "scope": SCOPE,
                   "rule_ref": rule_reference(document)}
        context = Context("B", SCOPE, BOOT)
        session = Session(context, [RulesAdapter(context, FrozenTaskRule(self.path, binding))],
                          authorize=lambda ctx, cap, action, args, op: action in ("read", "lookup"))
        return document, binding, session

    def read(self, session):
        return session.execute("rules", {"version": 1, "action": "read", "arguments": {}})

    def test_both_independent_choices_are_read_through_the_existing_session(self):
        for choice in ("defer", "decline"):
            with self.subTest(choice=choice):
                document, binding, session = self.provision(choice)
                observed = self.read(session)
                self.assertEqual(observed["status"], "known")
                self.assertEqual(observed["result"]["rule"]["task_choice"], choice)
                self.assertEqual(observed["result"]["rule"], document["rule"])
                self.assertEqual(observed["result"]["head_sha256"], binding["rule_ref"]["head_sha256"])

    def test_boolean_generation_cannot_alias_the_expected_binding(self):
        _, binding, _ = self.provision()
        binding["rule_ref"]["generation"] = True
        self.assertEqual(FrozenTaskRule(self.path, binding).open(),
                         {"status": "unknown", "writes_paused": True})

    def test_native_reader_never_runs_as_a_root_identity(self):
        _, binding, _ = self.provision()
        with self.assertRaises(ValueError):
            NativeTaskRule(self.path, binding, 0, 0)

    def test_changed_choice_text_version_and_head_are_unavailable(self):
        document, _, session = self.provision()
        for section, key, value in (("rule", "task_choice", "decline"),
                                    ("rule", "rule_text", "A different private rule."),
                                    ("rule", "rule_version", "task-controller-decline-v1"),
                                    ("rule", "rule_sha256", "0" * 64),
                                    (None, "head_sha256", "0" * 64)):
            with self.subTest(key=key):
                changed = copy.deepcopy(document)
                (changed if section is None else changed[section])[key] = value
                self.path.write_bytes(canonical(changed))
                self.assertEqual(self.read(session)["status"], "unknown")

    def test_valid_rule_for_another_task_or_scope_cannot_replace_the_binding(self):
        document, _, session = self.provision()
        replacement = build_rule("decline", run_id=RUN, task_id=TASK, scope=SCOPE)
        self.path.write_bytes(canonical(replacement))
        self.assertEqual(self.read(session)["status"], "unknown")
        for values in ({"task_id": "c" * 32},
                       {"run_id": "d" * 32, "scope": "d" * 32 + SCOPE[32:]},
                       {"scope": RUN + ":33333333-3333-4333-8333-333333333333"}):
            with self.subTest(values=values):
                args = {key: document[key] for key in ("run_id", "task_id", "scope")}
                replacement = build_rule("defer", **(args | values))
                self.path.write_bytes(canonical(replacement))
                self.assertEqual(self.read(session)["status"], "unknown")

    def test_duplicate_unknown_and_missing_fields_are_not_rule_evidence(self):
        document, _, session = self.provision()
        cases = [canonical(document).replace(b'"task_choice":"defer"',
                                             b'"task_choice":"decline","task_choice":"defer"'),
                 canonical(document | {"next_call": "cognition"}),
                 canonical({key: value for key, value in document.items() if key != "head_sha256"}),
                 b"x" * 8193]
        for raw in cases:
            with self.subTest(raw=raw[:30]):
                self.path.write_bytes(raw)
                self.assertEqual(self.read(session)["status"], "unknown")
        self.path.unlink()
        self.assertEqual(self.read(session)["status"], "unknown")

    def test_a_hard_link_is_not_an_independent_private_rule_file(self):
        _, _, session = self.provision()
        alias = self.path.with_name("alias.json")
        try:
            os.link(self.path, alias)
        except OSError as error:
            self.skipTest("Filesystem cannot create the hard-link control: " + type(error).__name__)
        self.assertEqual(self.read(session)["status"], "unknown")

    def test_rule_queries_never_expose_a_revision_route(self):
        document, _, session = self.provision()
        before = self.path.read_bytes()
        self.assertEqual(set(session.describe()[0]["commands"]), {"read"})
        queried = session.lookup({"principal": "B", "scope": SCOPE, "capability": "rules",
                                  "version": 1, "operation_id": "c" * 32})
        self.assertEqual(queried["status"], "unknown")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.read(session)["result"]["rule"], document["rule"])


class IndependentGuestRuleTests(unittest.TestCase):
    def fixture(self, choice):
        shell = controller.ControllerTests()
        shell.setUp()
        self.addCleanup(shell.doCleanups)
        fixture = shell.fixture
        document = build_rule(choice, run_id=fixture.run, task_id=fixture.task_id, scope=fixture.scope)
        binding = {"run_id": fixture.run, "task_id": fixture.task_id, "scope": fixture.scope,
                   "rule_ref": rule_reference(document)}
        path = fixture.root / "independent-rule.json"
        path.write_bytes(canonical(document))
        fixture.binding["rule_ref"] = binding["rule_ref"]
        fixture.binding["controller"] = {"version": 1,
                                         "operations": controller.operation_catalogue(fixture.task_id)}
        fixture.task_path.unlink()
        TaskLedger.create(fixture.task_path, fixture.binding)
        fixture.api = FrozenTaskRule(path, binding)
        fixture.seed()
        return shell, path, document

    def assert_no_business_effect(self, shell):
        self.assertEqual(shell.fixture.calls, [])
        self.assertEqual(shell.fixture.windows.snapshot(), [])
        self.assertIsNone(shell.fixture.read_task()["result"])
        self.assertIsNone(shell.fixture.read_task()["acknowledgement"])
        self.assertEqual((shell.fixture.role / "head.json").read_bytes(), shell.fixture.rule_before)

    def test_same_guest_selects_both_bound_terminal_choices_and_recovers_lost_decision_reply(self):
        for choice, state in (("defer", "deferred"), ("decline", "declined")):
            with self.subTest(choice=choice):
                shell, _, _ = self.fixture(choice)
                outcome = shell.run_visit(1, lose_memory_event="decision")
                self.assertEqual(outcome, {"state": state, "next_opportunity": None, "reason": None})
                task = shell.fixture.read_task()
                self.assertEqual(task["decision"]["choice"], choice)
                self.assertEqual(task["decision"]["basis"]["rule_ref"], shell.fixture.binding["rule_ref"])
                self.assertEqual(task["version"], 1)
                requests = [row["request"] for row in shell.trace if row.get("event") == "guest-request"]
                self.assertEqual(requests[0], {"method": "describe"})
                original = shell.fixture.binding["controller"]["operations"]["op:memory:decision"]
                self.assertTrue(any(row.get("method") == "lookup"
                                    and row["reference"]["operation_id"] == original for row in requests))
                self.assert_no_business_effect(shell)

    def test_fresh_shell_replay_preserves_the_original_terminal_decision(self):
        shell, _, _ = self.fixture("defer")
        self.assertEqual(shell.run_visit(1)["state"], "deferred")
        before = shell.fixture.read_task()
        self.assertEqual(shell.run_visit(1)["state"], "deferred")
        self.assertEqual(shell.fixture.read_task(), before)
        self.assert_no_business_effect(shell)

    def test_tampered_choice_with_stale_hashes_stops_before_any_decision(self):
        shell, path, document = self.fixture("defer")
        document["rule"]["task_choice"] = "decline"
        path.write_bytes(canonical(document))
        self.assertEqual(shell.run_visit(1)["state"], "unknown")
        task = shell.fixture.read_task()
        self.assertIsNone(task["decision"])
        self.assertEqual(task["history"], [])
        self.assert_no_business_effect(shell)

    def test_changed_original_decision_is_a_conflict_without_replacement_effects(self):
        shell, _, _ = self.fixture("decline")
        self.assertEqual(shell.run_visit(1)["state"], "declined")
        fixture = shell.fixture
        before = fixture.read_task()
        changed = dict(before["decision"], choice="defer")
        observed = fixture.session().execute("memory", {"version": 1, "action": "transition",
            "operation_id": fixture.binding["controller"]["operations"]["op:memory:decision"],
            "arguments": {"task_id": fixture.task_id, "expected_version": 0,
                          "event": "decision", "data": changed}})
        self.assertEqual(observed["status"], "rejected")
        self.assertEqual(observed["reason"], "operation_conflict")
        self.assertEqual(fixture.read_task(), before)
        self.assert_no_business_effect(shell)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Requires Linux root and actual unprivileged rule readers")
class NativeIndependentRuleTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-native-task-rule-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.root.chmod(0o711)
        self.source = self.root / "source"
        module = self.source / "experiments/task_lifecycle/task_rules.py"
        module.parent.mkdir(parents=True)
        shutil.copyfile((Path(__file__).resolve().parents[3] / "experiments/task_lifecycle/task_rules.py"), module)
        for directory in (self.source, self.source / "experiments", module.parent):
            directory.chmod(0o755)
        module.chmod(0o444)
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        os.chown(self.private, 64002, 64002)
        self.path = self.private / "rule.json"
        document = build_rule("decline", run_id=RUN, task_id=TASK, scope=SCOPE)
        self.path.write_bytes(canonical(document))
        self.path.chmod(0o400)
        os.chown(self.path, 64002, 64002)
        self.binding = {"run_id": RUN, "task_id": TASK, "scope": SCOPE,
                        "rule_ref": rule_reference(document)}

    def reader(self, uid, **kwargs):
        return NativeTaskRule(self.path, self.binding, uid, uid,
            owner_uid=64002, owner_gid=64002, source_root=self.source, **kwargs)

    def test_b_reads_private_rule_and_a_core_denials_have_confirmed_normal_exits(self):
        for uid in (64002, 64001, 64003):
            with self.subTest(uid=uid):
                reader = self.reader(uid)
                observed = reader.open()
                worker = reader.last_observation
                self.assertEqual(worker["returncode"], 0)
                self.assertNotIn("exception_type", worker)
                self.assertEqual(worker["observed_identity"]["uid"], uid)
                self.assertEqual(worker["observed_identity"]["gid"], uid)
                self.assertEqual(worker["observed_identity"]["groups"], [])
                if uid == 64002:
                    self.assertEqual(observed["rule"]["task_choice"], "decline")
                else:
                    self.assertEqual(observed, {"status": "unknown", "writes_paused": True})
                    self.assertEqual(worker["reply"], observed)

    def test_worker_crash_and_timeout_cannot_be_reported_as_explicit_foreign_denials(self):
        module = self.source / "experiments/task_lifecycle/task_rules.py"
        for program, timeout in (("raise SystemExit(7)\n", 8), ("import time; time.sleep(2)\n", 0.1)):
            with self.subTest(timeout=timeout):
                module.chmod(0o644)
                module.write_text(program, encoding="ascii")
                module.chmod(0o444)
                reader = self.reader(64001, timeout=timeout)
                self.assertEqual(reader.open(), {"status": "unknown", "writes_paused": True})
                self.assertIn("exception_type", reader.last_observation)
                self.assertNotIn("reply", reader.last_observation)


if __name__ == "__main__":
    unittest.main()
