"""Core integration uses real journals and policies with external I/O fixtures."""

from collections import deque
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from reef.brains import ModelStepError, RefreshUnknown
from reef.capabilities import Context
from reef.core import Core
from tests.core._subscription_access import SyntheticSubscriptionAccess
from reef.core._impl.guest_runtime import GuestService
from reef.habitats import QemuManager
from tests.habitats._image import raw_image


class QemuIO:
    """Replace QEMU process I/O while retaining real disk allocation."""

    def __init__(self):
        self.runtimes, self.launches = {}, []

    def launch(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Habitat authority revoked")
        self.on_launch(allocation)
        self.launches.append(allocation)
        identity = {"pid": 2000 + len(self.launches), "process_start": str(len(self.launches)),
                    "host_boot": "fixture-host-boot"}
        self.runtimes[allocation.start_id] = {"state": "running", **identity}
        return identity

    def observe(self, allocation):
        return self.runtimes.get(allocation.start_id, {"state": "unknown"})

    def stop(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Habitat authority revoked")
        self.runtimes[allocation.start_id] = {"state": "stopped"}


class CoreRuntimeTests(unittest.TestCase):
    def setUp(self):
        from tests.core._resource_fixture import offline_host
        self.enterContext(offline_host())
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-core-runtime-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        self.principal, self.host_boot = "core-operator", str(uuid4())
        Core.provision(self.root, image=image, disk_mb=32, max_members=2, principal=self.principal)
        self.driver = QemuIO()
        self.services, self.images, self.channels, self.executions = {}, [], [], []
        self.model_requests, self.startup_requests, self.model_constructions, self.credential_binds = [], [], [], []
        self.consume_startup_steps = False
        self.oauth_constructions, self.oauth_busy = [], False
        self.steps = deque()
        self.route_override = {}
        self.after_model = lambda request: None
        self.before_model = lambda request: None
        owner = self

        class OAuthIO:
            def __init__(self, root, *, host_id=None):
                owner.oauth_constructions.append(root)
                if owner.oauth_busy:
                    raise RefreshUnknown("oauth_profile_busy")
                self.root = root

            def host_identity(self):
                return "urn:uuid:00000000-0000-4000-8000-000000000001"

            def bind(self, broker, reference):
                owner.credential_binds.append(reference)
                record = {"subject": "core-account", "access_token": "private-core-credential",
                    "refresh_token": "private-core-refresh", "expires_ns": time.time_ns() + 3_600_000_000_000}
                broker.register_oauth(reference, load=lambda: record, save=lambda value: None,
                    refresh=lambda value: owner.fail("Unexpected refresh"), expected_subject="core-account")

        class ModelIO:
            def __init__(self, broker, *, reasoning_effort=None):
                owner.model_constructions.append(True)
                self.broker = broker

            def step(self, **request):
                standalone = "This is your one-time wake notice" in str(request.get("input_items"))
                if standalone and not owner.consume_startup_steps:
                    # Work tests keep members that already exist at service open.
                    # Answer that independent notice here so it cannot consume a
                    # queued fixture reply or change the work-request count.
                    if request["guard"]("model_request", {"model": request["model"]}) is not True:
                        raise ModelStepError("model_permission_revoked")
                    self.broker.acquire(request["credential_ref"], "oauth")
                    owner.startup_requests.append(request)
                    return owner.final("Rest")
                owner.before_model(request)
                if request["guard"]("model_request", {"model": request["model"]}) is not True:
                    raise ModelStepError("model_permission_revoked")
                self.broker.acquire(request["credential_ref"], "oauth")
                if standalone:
                    owner.startup_requests.append(request)
                owner.model_requests.append(request)
                if not owner.steps:
                    raise AssertionError("Unexpected model iteration")
                selected = owner.steps.popleft()
                result = selected(request) if callable(selected) else selected
                owner.after_model(request)
                return result

        def models(root, **configuration):
            result = SyntheticSubscriptionAccess(root, **configuration, oauth_factory=OAuthIO, model_factory=ModelIO)
            result.identity = lambda: {"provider": "codex", "account_identity": "a" * 64}
            result.host_identity = lambda: "urn:uuid:00000000-0000-4000-8000-000000000001"
            return result

        def habitats(root, **configuration):
            return QemuManager(root, **configuration, driver=self.driver)

        def on_launch(allocation):
            output = allocation.runtime_dir / "member.json"
            binding = json.loads(output.read_text(encoding="ascii"))
            principal, scope = binding["principal"], binding["scope"]
            if principal in self.services:
                return
            self.images.append({"principal": principal, "scope": scope, "path": output})
            home = self.folder / ("guest-" + principal)
            home.mkdir(mode=0o700)
            workspace, journal = home / "workspace", home / "journal"
            workspace.mkdir(mode=0o700)
            journal.mkdir(mode=0o700)
            context = Context(principal, scope, str(uuid4()))

            def runner(command, *, cwd, timeout_seconds):
                self.executions.append({"member": principal, "command": command, "cwd": cwd})
                # The only process fixture is this test-created script. This
                # executes no VM or arbitrary provider-selected host command.
                if command != ["/usr/bin/python3", "calculate.py"]:
                    raise ValueError("Unexpected process fixture")
                result = subprocess.run([sys.executable, "-I", "-B", "calculate.py"], cwd=cwd,
                    timeout=timeout_seconds, capture_output=True, text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}

            self.services[principal] = GuestService(context, workspace, journal, runner=runner)

        self.driver.on_launch = on_launch

        def channel(path, *, principal, scope, peer_pid, verify):
            allocation = next(value for value in self.driver.launches if value.control_path == path)
            service = self.services[self.route_override.get(principal, allocation.member_id)]
            record = {"principal": principal, "scope": scope, "peer_pid": peer_pid,
                      "path": path, "methods": []}
            self.channels.append(record)

            class ChannelIO:
                member_commands = True

                def __init__(self):
                    self.principal, self.scope = principal, scope

                def hello(self):
                    if verify() is not True:
                        raise PermissionError("Original VM binding unavailable")
                    record["methods"].append("hello")
                    return service.context

                def request(self, method, *, context, **arguments):
                    if verify() is not True:
                        raise PermissionError("Original VM binding unavailable")
                    record["methods"].append(method)
                    return service.handle({"request_id": uuid4().hex, "method": method,
                        "context": asdict(context), **arguments})

            return ChannelIO()

        self.factories = {"model_access_factory": models, "habitat_factory": habitats,
                          "channel_factory": channel}
        self.core = self.reopen()

    def reopen(self):
        from tests.core._resource_fixture import prepare
        core = Core(self.root, principal=self.principal, host_boot=self.host_boot, **self.factories)
        if not core.profile.get("connections") and core.profile.get("default_connection") is None:
            core.register_openai("reef-core", model="fixture-model", reasoning_effort="max")
            core.set_default_connection("reef-core")
        return prepare(core)

    def member(self, name="Fern", *, start=True, bind_account=True):
        from tests.core._resource_fixture import bind_default_account
        created = self.core.execute("members", "create", {"name": name, "initial_note": "Private member note",
            "storage_bytes": 1048576, "retention_seconds": 3600}, uuid4().hex)
        self.assertEqual(created["status"], "known", created)
        member_id = created["result"]["member"]["member_id"]
        if bind_account and self.core.accounts_snapshot()["accounts"]:
            bind_default_account(self.core, member_id)
        if start:
            for action in ("allocate", "start"):
                result = self.core.execute("habitats", action, {"member_id": member_id}, uuid4().hex)
                self.assertEqual(result["status"], "known", result)
                self.assertEqual(result["result"]["operation_state"], "completed", result)
        return member_id

    def discover(self, session):
        discovered = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertEqual([item["name"] for item in discovered["result"]["capabilities"]],
                         ["autonomy", "birth", "collaboration", "containment", "conversations", "habitat", "memories",
                          "resources", "workspace"])
        connected = session.execute("tools", {"version": 1, "action": "connect",
                                               "arguments": {"capability": "workspace"}})
        self.assertEqual(connected["status"], "known")

    @staticmethod
    def choose(action, arguments, call_id):
        def selected(request):
            definition = next(item for item in request["tools"] if item["description"].startswith(action + ":"))
            return {"output": [{"type": "function_call", "namespace": "reef", "name": definition["name"],
                "call_id": call_id, "arguments": json.dumps(arguments)}],
                "usage": {"input_tokens": 4, "output_tokens": 2}}
        return selected

    @staticmethod
    def final(text):
        return {"output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": text}]}], "usage": {"input_tokens": 4, "output_tokens": 2}}

    def revoke(self):
        path = self.root / "core.json"
        value = json.loads(path.read_text(encoding="ascii"))
        value["enabled"] = False
        path.write_text(json.dumps(value), encoding="ascii")

    def test_two_members_have_distinct_guest_routes_workspaces_and_no_core_tools(self):
        first, second = self.member("First"), self.member("Second")
        for member_id, content in ((first, "first-private"), (second, "second-private")):
            session = self.core.workspace(member_id)
            self.assertEqual([item["name"] for item in session.describe()], ["tools"])
            self.discover(session)
            self.assertEqual({item["name"] for item in session.describe()}, {"tools", "workspace"})
            result = session.execute("workspace", {"version": 1, "action": "write",
                "arguments": {"path": "private.txt", "content": content}, "operation_id": uuid4().hex})
            self.assertEqual(result["status"], "known", result)
            self.assertTrue(session.operation_complete(result["operation"], result))
            for capability in ("habitats", "oauth", "models", "brains"):
                denied = session.execute(capability, {"version": 1, "action": "read", "arguments": {}})
                self.assertEqual(denied["status"], "rejected")
        self.assertNotEqual(self.channels[0]["path"], self.channels[1]["path"])
        self.assertNotEqual(self.channels[0]["peer_pid"], self.channels[1]["peer_pid"])
        self.assertEqual((self.services[first].workspace / "private.txt").read_text(), "first-private")
        self.assertEqual((self.services[second].workspace / "private.txt").read_text(), "second-private")
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.credential_binds, [])
        for image in self.images:
            self.assertNotIn(b"credential", image["path"].read_bytes())

    def test_workspace_discovery_checks_each_grant_once_and_observes_profile_revocation(self):
        from unittest.mock import patch

        session = self.core.workspace(self.member())
        with patch.object(self.core._profiles, "read", wraps=self.core._profiles.read) as read:
            tools, = session.describe()
            self.assertEqual(tools["name"], "tools")
            self.assertEqual(read.call_count, len(tools["commands"]) + 1)  # Include lookup.
        self.revoke()
        self.assertEqual(session.describe(), [])

    def test_profile_revocation_blocks_existing_guest_session_and_new_brain_work(self):
        member_id = self.member()
        session = self.core.workspace(member_id)
        self.discover(session)
        methods = list(self.channels[-1]["methods"])
        self.revoke()
        result = session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "forbidden.txt", "content": "not delegated"}, "operation_id": uuid4().hex})
        self.assertEqual(result["reason"], "not_authorized")
        self.assertEqual(self.channels[-1]["methods"], methods)
        self.assertFalse((self.services[member_id].workspace / "forbidden.txt").exists())
        with self.assertRaises(PermissionError):
            self.core.brain(member_id, "run", operation_id=uuid4().hex, objective="No authority")
        self.assertEqual(self.model_requests, [])
        with self.assertRaises(PermissionError):
            self.reopen()

    def test_foreign_member_channel_is_rejected_before_any_tool_dispatch(self):
        first, second = self.member("First"), self.member("Second")
        self.route_override[first] = second
        with self.assertRaisesRegex(PermissionError, "Assigned guest identity differs"):
            self.core.workspace(first)
        self.assertEqual(self.channels[-1]["methods"], ["hello"])
        self.assertEqual(self.executions, [])
        self.assertEqual(list(self.services[first].workspace.iterdir()), [])
        self.assertEqual(list(self.services[second].workspace.iterdir()), [])

    def test_read_and_events_need_neither_model_access_nor_guest_connection(self):
        member_id = self.member(start=False)
        result = self.core.brain(member_id, "read")
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["brain"]["state"], "unbound")
        events = self.core.brain(member_id, "events")
        self.assertEqual(events["status"], "rejected", events)
        self.assertEqual(events["reason"], "brain_unbound")
        self.assertEqual(self.images, [])
        self.assertEqual(self.channels, [])
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.model_constructions, [])
        self.assertEqual(self.credential_binds, [])
        self.assertEqual(self.driver.launches, [])

    def test_purging_completed_turns_preserves_another_members_shared_receipt(self):
        from contextlib import closing
        import sqlite3
        from reef.brains import BrainManager

        first, second = self.member("First", start=False), self.member("Second", start=False)
        for member in (first, second):
            operation = uuid4().hex
            self.steps.append(self.final("An independent answer."))
            reply = self.core.brain(member, "run", operation_id=operation,
                                    objective="Work privately.", wait_seconds=10)
            self.assertEqual(reply["result"]["operation_state"], "completed", reply)
        expected = self.core.brain(second, "lookup", operation_id=operation)
        self.assertEqual(expected["status"], "known", expected)
        BrainManager.purge_member(self.root / "brains", self.root / "harness", first)
        self.assertEqual(self.reopen().brain(second, "lookup", operation_id=operation), expected)
        with closing(sqlite3.connect(self.root / "harness" / "harness.sqlite")) as db:
            owners = {json.loads(row[0])[2] for row in db.execute("SELECT identity FROM turns")}
            self.assertEqual(owners, {second})

    def test_member_model_context_never_inherits_another_members_turn(self):
        first, second = self.member("First"), self.member("Second")
        self.steps.extend((self.final("First confidential answer"), self.final("Second independent answer")))
        for member_id, objective in ((first, "First confidential objective"), (second, "Second independent objective")):
            result = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                     objective=objective, wait_seconds=10)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
        second_input = json.dumps(self.model_requests[1]["input_items"])
        self.assertIn("Second independent objective", second_input)
        self.assertNotIn("First confidential", second_input)

    def test_busy_oauth_login_cannot_block_core_reads_or_assigned_guest_tools(self):
        self.oauth_busy = True
        self.core = self.reopen()
        member_id = self.member()
        observed = self.core.brain(member_id, "read")
        self.assertEqual(observed["status"], "known", observed)
        session = self.core.workspace(member_id)
        self.discover(session)
        result = session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "while-login.txt", "content": "No OAuth lock needed"},
            "operation_id": uuid4().hex})
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.oauth_constructions, [])
        self.assertEqual(self.credential_binds, [])
        with self.assertRaisesRegex(RefreshUnknown, "oauth_profile_busy"):
            self.core.models.status()

    def test_new_profiles_cannot_select_an_external_oauth_store(self):
        self.assertNotIn("oauth_profile", self.core.profile)
        self.assertFalse((self.root / "oauth").exists())
        with self.assertRaises(TypeError):
            Core.provision(self.folder / "new", image=self.folder / "trixie.raw", disk_mb=32,
                           principal=self.principal, oauth_profile=self.folder / "old")

    def test_member_tool_routes_a_peer_stop_through_review_and_a_self_stop_releases_its_worker(self):
        reviews = []

        class Reviewer:
            def evaluate(self, projection, candidates, *, purpose, **binding):
                if purpose == "member_control":
                    reviews.append(projection)
                    return {"status": "selected", "candidate_id": "approve", "reason": "eligible"}
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "eligible"}

        requester, target = self.member(), self.member("Basil")
        self.factories["decision_model"] = Reviewer()
        self.core = self.reopen()
        for subject in (target, requester):
            request = {"control": "suspend", "scope": "member_execution", "reason": "pause the activity",
                       "expires_at_ns": time.time_ns() + 60_000_000_000}
            if subject != requester:
                request["member_id"] = subject
            self.steps.extend((self.choose("tools.discover", {}, "discover"),
                               self.choose("tools.connect", {"capability": "containment"}, "connect"),
                               self.choose("containment.request", request, "control")))
            if subject != requester:
                self.steps.append(self.final("Checked the decision."))
            result = self.core.brain(requester, "run", operation_id=uuid4().hex, objective="Request a pause.",
                                     wait_seconds=10)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["operation_state"],
                             "cancelled" if subject == requester else "completed", result)
            self.assertIsNone(self.core._resources.owner(requester))
            self.assertFalse(self.steps)
            self.assertTrue(self.core.decision_status(subject)["result"]["admissions_closed"])
        self.assertEqual([item["subject_member_id"] for item in reviews], [target, requester])
        self.assertTrue(all(item["requester_member_id"] == requester for item in reviews))

    def test_model_discovers_connects_creates_and_runs_script_through_real_harness(self):
        member_id = self.member()
        script = "from pathlib import Path\nassert 19 + 23 == 42\nPath('result.txt').write_text(str(19 + 23))\nprint(42)\n"
        self.steps.extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "calculate.py", "content": script}, "write"),
            self.choose("workspace.run", {"command": ["/usr/bin/python3", "calculate.py"],
                                           "timeout_seconds": 5}, "run"),
            self.final("Created and checked the result: 42.")))
        operation_id = uuid4().hex
        objective = "Create a sum tool, test it and save the result."
        result = self.core.brain(member_id, "run", operation_id=operation_id, objective=objective, wait_seconds=10)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual((self.services[member_id].workspace / "result.txt").read_text(), "42")
        self.assertEqual(len(self.executions), 1)
        self.assertEqual(self.executions[0]["member"], member_id)
        self.assertEqual(self.executions[0]["cwd"], self.services[member_id].workspace)
        self.assertEqual(len(self.model_requests), 5)
        self.assertFalse(any(tool["description"].startswith("workspace.") for tool in self.model_requests[0]["tools"]))
        self.assertTrue(any(tool["description"].startswith("workspace.run:") for tool in self.model_requests[2]["tools"]))
        for request in self.model_requests:
            self.assertFalse(any(tool["description"].startswith(("habitats.", "oauth.")) for tool in request["tools"]))
        observed = self.core.brain(member_id, "events")
        event, = observed["result"]["events"]
        self.assertEqual(event["kind"], "output")
        self.assertTrue(event["content_cleared"])
        self.assertNotIn("text", event)
        self.core = self.reopen()
        replay = self.core.brain(member_id, "run", operation_id=operation_id, objective=objective, wait_seconds=10)
        self.assertEqual(replay["result"]["operation_state"], "completed")
        self.assertEqual(len(self.model_requests), 5)
        self.assertEqual(len(self.executions), 1)

    def test_status_can_observe_a_completed_run_while_another_facade_owns_execution(self):
        member = self.member()
        session = self.reopen().workspace(member, discover=False)
        write = {"version": 1, "action": "write", "operation_id": uuid4().hex,
                 "arguments": {"path": "calculate.py", "content": "print(42)"}}
        self.assertEqual(session.execute("workspace", write)["status"], "known")
        run = {"version": 1, "action": "run", "operation_id": uuid4().hex,
               "arguments": {"command": ["/usr/bin/python3", "calculate.py"]}}
        receipt = session.execute("workspace", run)
        self.assertEqual(receipt["status"], "known", receipt)
        with self.core.execution_owner():
            status = session.execute("workspace", {"version": 1, "action": "status",
                "arguments": {"run_id": run["operation_id"]}})
            self.assertEqual(status["result"], {"state": "completed", "result": receipt["result"]})
            for command in (write, run):
                with self.assertRaises(PermissionError):
                    session.execute("workspace", {**command, "operation_id": uuid4().hex})
        self.assertEqual(len(self.executions), 1)

    def test_member_can_inspect_the_original_run_and_read_a_large_guest_log_by_page(self):
        member = self.member()
        seen = []

        def observe(request):
            last = next(item for item in reversed(request["input_items"]) if item.get("type") == "function_call_output")
            item = json.loads(last["output"])
            seen.append(item)
            return item

        def inspect_run(request):
            reference = observe(request)["operation"]
            return self.choose("workspace.status", {"run_id": reference["operation_id"]}, "status")(request)

        def read_tail(request):
            receipt = observe(request)["result"]["result"]
            return self.choose("workspace.read", {"path": receipt["stdout_path"], "offset_bytes": -4},
                               "tail")(request)

        def finish(request):
            return self.final(observe(request)["result"]["content"])

        self.steps.extend((self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "calculate.py",
                "content": "print('x' * 50000 + 'done', end='')"}, "write"),
            self.choose("workspace.run", {"command": ["/usr/bin/python3", "calculate.py"]}, "run"),
            inspect_run, read_tail, finish))
        response = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Read the last four bytes of the output.", wait_seconds=10)
        self.assertEqual(response["result"]["operation_state"], "completed", response)
        original, status, page = seen
        self.assertTrue(original["result"]["output_truncated"])
        self.assertEqual(status["result"], {"state": "completed", "result": original["result"]})
        self.assertEqual(page["result"]["content"], "done")
        self.assertEqual(page["result"]["file_bytes"], 50004)
        self.assertEqual(len(self.executions), 1)

    def test_provision_warns_instead_of_installing_a_deprecated_tool_cap(self):
        self.assertIsNone(self.core.profile["budgets"]["max_tool_calls"])
        self.assertNotIn("max_total_tokens", self.core.profile["budgets"])
        self.root = self.folder / "legacy-option"
        with self.assertWarnsRegex(FutureWarning, "max_tool_calls"):
            Core.provision(self.root, image=self.folder / "trixie.raw", disk_mb=32,
                           max_tool_calls=1, principal=self.principal)
        self.assertIsNone(self.reopen().profile["budgets"]["max_tool_calls"])

    def test_legacy_connection_budget_does_not_cap_new_core_tool_batches(self):
        path = self.root / "core.json"
        profile = json.loads(path.read_text(encoding="ascii"))
        profile["budgets"]["max_tool_calls"] = 32
        path.write_text(json.dumps(profile), encoding="ascii")
        self.core = self.reopen()
        member_id = self.member()

        def write_batch(request):
            return {"output": [self.choose("workspace.write",
                {"path": f"{i}.txt", "content": str(i)}, f"write-{i}")(request)["output"][0]
                for i in range(33)]}

        self.steps.extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            write_batch, self.final("Finished.")))
        options = {"operation_id": uuid4().hex, "objective": "Write the batch.", "wait_seconds": 30}
        result = self.core.brain(member_id, "run", **options)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        workspace = self.services[member_id].workspace
        self.assertEqual(sorted(int(path.read_text()) for path in workspace.iterdir()), list(range(33)))
        restored = self.reopen()
        self.assertEqual(restored.profile["budgets"]["max_tool_calls"], 32)
        view = restored.workspace(member_id, discover=False).execute("resources",
            {"version": 1, "action": "read", "arguments": {}})
        self.assertIsNone(view["result"]["turn_policy"]["max_tool_calls"])
        replay = restored.brain(member_id, "run", **options)
        self.assertEqual(replay["result"]["operation_state"], "completed", replay)
        self.assertEqual(len(self.model_requests), 4)
        self.assertEqual(sum(record["methods"].count("execute") for record in self.channels), 33)

    def test_revocation_after_model_reply_prevents_queued_guest_effect(self):
        member_id = self.member()
        self.steps.extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "forbidden.txt", "content": "revoked"}, "write")))
        self.after_model = lambda request: self.revoke() if len(self.model_requests) == 3 else None
        result = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                 objective="Observe revocation before a write.", wait_seconds=10)
        self.assertFalse((self.services[member_id].workspace / "forbidden.txt").exists())
        self.assertNotEqual((result.get("result") or {}).get("operation_state"), "completed")
        self.assertEqual(self.executions, [])

    def enable_memories(self):
        from reef.memories import SyntheticMemoryProfile
        self.root = self.folder / "memory-core"
        Core.provision(self.root, image=self.folder / "trixie.raw", disk_mb=32,
            max_members=2, principal=self.principal,
            memory_profile=SyntheticMemoryProfile(expires_ns=time.time_ns() + 3_600_000_000_000,
                                                   cleanup_owner="test-runtime-fixture"))
        self.disclosures = []
        self.disclosure_allowed = True

        def disclose(context, recipient, payload, manifest):
            self.disclosures.append({"context": context, "recipient": recipient,
                                     "payload": payload, "manifest": manifest})
            return self.disclosure_allowed

        self.factories["memory_disclosure"] = disclose
        self.core = self.reopen()

    def allow_source(self, member_id, source, **overrides):
        context = Context(member_id, self.core.context.scope, self.core.context.guest_boot)
        snapshot = self.core.memories.source_snapshot(context, [])
        self.assertEqual(snapshot.status, "known", snapshot)
        observation = {"revision": source["revision"], "content_sha256": source["content_sha256"],
                       "readable": True, "use_allowed": True, "current": True,
                       "recipients": [self.core.memory_recipient("reef-core")], **overrides}
        result = self.core.update_memory_source(member_id, source["source_id"], observation,
                                              expected_epoch=snapshot.result["epoch"])
        self.assertEqual(result.status, "known", result)
        return result

    def test_memory_saved_through_harness_is_loaded_independently_after_restart(self):
        self.enable_memories()
        member_id = self.member()
        record = {"record_id": "1" * 32, "kind": "self_description",
                  "body": "Synthetic member prefers explicit evidence.",
                  "source": {"source_id": "synthetic:fixture-observation", "revision": "v1",
                             "content_sha256": "a" * 64}}
        self.allow_source(member_id, record["source"])
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.commit", {"expected_head": 0, "record": record,
                                           "adopt": True, "initial": "required"}, "save-memory"),
            self.final("Saved explicitly.")))
        saved = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                               objective="Save the synthetic fixture memory.", wait_seconds=10)
        self.assertEqual(saved["result"]["operation_state"], "completed", saved)
        receipt = json.loads(next(item["output"] for item in self.model_requests[-1]["input_items"]
                                  if item.get("call_id") == "save-memory" and "output" in item))
        reference = receipt["result"]["record"]
        self.assertNotIn(record["body"], json.dumps(receipt))
        self.core = self.reopen()
        session = self.core.workspace(member_id)
        read = session.execute("memories", {"version": 1, "action": "read", "arguments": reference})
        self.assertEqual(read["result"]["record"]["body"], record["body"])
        self.steps.append(self.final("Continued from retained memory."))
        continued = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                   objective="Continue with a fresh request.", wait_seconds=10)
        self.assertEqual(continued["result"]["operation_state"], "completed", continued)
        inputs = self.model_requests[-1]["input_items"]
        self.assertEqual(len(inputs), 2)
        self.assertEqual(inputs[0]["role"], "user")
        block = json.loads(inputs[0]["content"])
        self.assertEqual(block["type"], "member_memory")
        self.assertEqual(block["record"]["revision"], reference["revision"])
        self.assertEqual(block["record"]["body"], record["body"])
        self.assertEqual(block["record"]["member_id"], member_id)
        self.assertNotIn("Saved explicitly.", json.dumps(inputs))
        gate = self.disclosures[-1]
        self.assertEqual(gate["payload"]["input_items"], inputs)
        self.assertEqual(gate["recipient"]["connection_id"], "reef-core")
        self.assertEqual(gate["manifest"]["records"][0]["revision"], reference["revision"])

    def seed_memory(self, member_id, *, adopt=True, initial="required"):
        self.allow_source(member_id, {"source_id": "synthetic:evidence", "revision": "v1",
                                      "content_sha256": "b" * 64})
        return self.core.workspace(member_id).execute("memories", {
            "version": 1, "action": "commit", "operation_id": uuid4().hex,
            "arguments": {"expected_head": 0, "adopt": adopt, "initial": initial,
                "record": {"record_id": "2" * 32, "kind": "experience", "body": "Synthetic restricted evidence.",
                    "source": {"source_id": "synthetic:evidence", "revision": "v1", "content_sha256": "b" * 64}}}})

    def test_model_authority_does_not_grant_memory_disclosure(self):
        self.enable_memories()
        member_id = self.member()
        saved = self.seed_memory(member_id)
        self.assertEqual(saved["status"], "known", saved)
        self.disclosure_allowed = False
        denied = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                objective="Read the selected evidence.", wait_seconds=10)
        self.assertEqual(denied["result"]["brain"]["reason"], "memory_disclosure_denied", denied)
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.credential_binds, [])
        read = self.core.workspace(member_id).execute("memories", {
            "version": 1, "action": "read", "arguments": saved["result"]["record"]})
        self.assertEqual(read["result"]["record"]["body"], "Synthetic restricted evidence.")

    def test_memory_foreign_member_isolation_and_turn_does_not_adopt_draft(self):
        self.enable_memories()
        first, second = self.member("First"), self.member("Second")
        draft = self.seed_memory(first, adopt=False, initial="none")
        self.assertEqual(draft["status"], "known", draft)
        foreign = self.core.workspace(second).execute("memories", {
            "version": 1, "action": "read", "arguments": draft["result"]["record"]})
        self.assertNotEqual(foreign["status"], "known", foreign)
        self.assertNotIn("Synthetic restricted evidence.", json.dumps(foreign))
        self.steps.append(self.final("Ordinary output is not an adopted memory."))
        self.core.brain(first, "run", operation_id=uuid4().hex, objective="Complete a turn.", wait_seconds=10)
        self.assertEqual(self.model_requests[-1]["input_items"], [{"role": "user", "content": "Complete a turn."}])
        self.core = self.reopen()
        catalog = self.core.workspace(first).execute("memories", {"version": 1, "action": "catalog", "arguments": {}})
        self.assertEqual(catalog["result"]["head"], 1)
        self.assertIsNone(catalog["result"]["current"])
        self.assertEqual(catalog["result"]["initial"], [])

    def test_memory_profile_needs_disclosure_policy_on_reopen(self):
        self.enable_memories()
        del self.factories["memory_disclosure"]
        with self.assertRaisesRegex(ValueError, "disclosure policy"):
            self.reopen()

    def test_memory_disclosure_is_checked_again_at_the_provider_send_guard(self):
        self.enable_memories()
        member_id = self.member()
        self.assertEqual(self.seed_memory(member_id)["status"], "known")
        self.before_model = lambda request: setattr(self, "disclosure_allowed", False)
        result = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                objective="Check authority at final send.", wait_seconds=10)
        self.assertNotEqual(result["result"]["operation_state"], "completed")
        self.assertEqual(self.model_requests, [])
        self.assertTrue(self.disclosures)

    def test_memory_compaction_configuration_preserves_required_selection(self):
        from reef.brains import ContextCompactionPolicy
        self.enable_memories()
        member_id = self.member()
        self.assertEqual(self.seed_memory(member_id)["status"], "known")
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=4096))
        self.steps.append(self.final("Preserved the required original."))
        result = self.core.brain(member_id, "run", operation_id=uuid4().hex,
                                objective="Keep required memory intact.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertIn("Synthetic restricted evidence.", json.dumps(self.model_requests[-1]["input_items"]))

    def test_harness_recovers_lost_memory_commit_reply_by_original_lookup(self):
        self.enable_memories()
        member_id = self.member()
        record = {"record_id": "3" * 32, "kind": "experience", "body": "Synthetic committed-once fact.",
                  "source": {"source_id": "synthetic:lost-reply", "revision": "v1", "content_sha256": "c" * 64}}
        self.allow_source(member_id, record["source"])
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.commit", {"expected_head": 0, "record": record,
                                           "adopt": True, "initial": "required"}, "save-memory"),
            self.final("Recovered the original commit.")))
        committed = []

        def lose_reply(event):
            if event == "memory_committed":
                committed.append(event)
                raise TimeoutError("Injected loss after the durable memory commit")

        self.core.memories.checkpoint = lose_reply
        original = uuid4().hex
        result = self.core.brain(member_id, "run", operation_id=original,
                                objective="Save once despite a lost reply.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "unknown", result)
        self.assertEqual(len(self.model_requests), 2)
        self.assertEqual(committed, ["memory_committed"])
        self.core = self.reopen()
        resumed = self.core.brain(member_id, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(len(self.model_requests), 3)
        receipt = json.loads(next(item["output"] for item in self.model_requests[-1]["input_items"]
                                  if item.get("call_id") == "save-memory" and "output" in item))
        self.assertEqual(receipt["result"]["committed_head"], 1)
        self.assertEqual(receipt["result"]["operation_state"], "completed")
        self.assertNotIn(record["body"], json.dumps(receipt))
        catalog = self.core.workspace(member_id).execute("memories", {"version": 1, "action": "catalog", "arguments": {}})
        self.assertEqual(catalog["result"]["head"], 1)
        self.assertEqual(catalog["result"]["records"], [receipt["result"]["record"]])


def settle_startup_notices(case, service, *members):
    """A poll can yield to background selection or a shared account owner."""
    original = {member: service.core.startup_wake(member)["operation_id"] for member in members}
    for member, operation in original.items():
        service.poll_startup_wakes()
        receipt = case.completed(service, operation)["result"]
        case.assertEqual(receipt["state"], "settled", receipt)
        wake = service.core.startup_wake(member)
        case.assertEqual((wake["operation_id"], wake["state"]), (operation, "completed"), wake)


def dispatched_work(requests):
    """Return model calls other than Core's one-time startup notice."""
    return [request for request in requests
            if "one-time wake notice" not in str(request.get("input_items"))]


if __name__ == "__main__":
    unittest.main()
