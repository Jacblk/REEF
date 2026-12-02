"""Real core routing keeps OAuth members separate from a new API-key member."""

from collections import deque
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import OpenAIResponsesModel, DeepSeekResponsesModel
from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.core import Core, CoreApiKeyAccess, CoreModelAccess
from reef.habitats import QemuManager


def completed(output):
    response = {"id": "resp_fixture", "status": "completed", "output": output,
                "usage": {"input_tokens": 6, "output_tokens": 3}}
    return ("data: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n").encode()


class QemuIO:
    """Replace disk formatting and OS process effects while retaining the journal."""

    def __init__(self):
        self.instances, self.launches = {}, []

    def create_disk(self, path, size):
        path.write_bytes(b"fixture-private-disk")
        path.chmod(0o600)

    def launch(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Habitat launch unavailable")
        self.launches.append(allocation)
        identity = {"pid": 3000 + len(self.launches), "process_start": str(len(self.launches)),
                    "host_boot": "host-fixture"}
        self.instances[allocation.start_id] = {"state": "running", **identity}
        return identity

    def observe(self, allocation):
        return self.instances.get(allocation.start_id, {"state": "unknown"})

    def stop(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Habitat stop unavailable")
        self.instances[allocation.start_id] = {"state": "stopped"}


class ProviderRoutingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-provider-routing-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        kernel = self.folder / "kernel"
        kernel.write_bytes(b"trusted-fixture-kernel")
        kernel.chmod(0o600)
        self.principal, self.boot = "core-operator", str(uuid4())
        Core.provision(self.root, kernel=kernel, model="oauth-fixture-model", max_members=2,
                       principal=self.principal)
        self.driver = QemuIO()
        self.steps = {"OpenAI": deque(), "DeepSeek": deque()}
        self.requests, self.channels, self.images, self.oauth_bindings = [], [], [], []
        self.guest_sessions, self.guest_workspaces = {}, {}
        owner = self

        class OAuthIO:
            def __init__(self, root):
                pass

            def bind(self, broker, reference):
                owner.oauth_bindings.append(reference)
                record = {"subject": "oauth-owner", "access_token": "oauth-fixture-key",
                    "refresh_token": "oauth-fixture-refresh", "expires_ns": time.time_ns() + 3_600_000_000_000}
                broker.register_oauth(reference, load=lambda: record, save=lambda value: None,
                    refresh=lambda value: owner.fail("Unexpected credential refresh"), expected_subject="oauth-owner")

        def transport(provider):
            def send(endpoint, body, headers, settings, guard, arguments, **options):
                self.assertTrue(guard("model_request", arguments))
                expected_key = "oauth-fixture-key" if provider == "OpenAI" else "deepseek-fixture-key"
                self.assertEqual(headers["Authorization"], "Bearer " + expected_key)
                payload = json.loads(body)
                self.requests.append({"provider": provider, "endpoint": endpoint.geturl(), "payload": payload})
                if not self.steps[provider]:
                    self.fail("Unplanned model request")
                selected = self.steps[provider].popleft()
                return 200, selected(payload) if callable(selected) else selected
            return send

        def oauth_access(root, **configuration):
            return CoreModelAccess(root, **configuration, oauth_factory=OAuthIO,
                model_factory=lambda broker: OpenAIResponsesModel(broker, transport=transport("OpenAI")))

        def api_access(root, **configuration):
            return CoreApiKeyAccess(root, **configuration,
                model_factory=lambda broker, **options: DeepSeekResponsesModel(
                    broker, **options, transport=transport("DeepSeek")))

        def habitats(root, **configuration):
            return QemuManager(root, **configuration, driver=self.driver)

        def image(output, *, principal, scope):
            binding = {"principal": principal, "scope": scope}
            self.images.append(binding)
            output.write_text(json.dumps(binding), encoding="ascii")
            output.chmod(0o400)
            home = self.folder / principal
            home.mkdir(mode=0o700)
            workspace, journal = home / "workspace", home / "journal"
            workspace.mkdir(mode=0o700)
            journal.mkdir(mode=0o700)
            context = Context(principal, scope, str(uuid4()))
            self.guest_sessions[principal] = Session(context,
                [WorkspaceAdapter(context, workspace, journal_root=journal)], authorize=lambda *args: True)
            self.guest_workspaces[principal] = workspace
            return output

        def channel(path, *, principal, scope, peer_pid, verify):
            session = self.guest_sessions[principal]
            self.channels.append({"principal": principal, "scope": scope, "pid": peer_pid, "path": path})
            class ChannelIO:
                def __init__(self):
                    self.principal, self.scope = principal, scope

                def hello(self):
                    if verify() is not True:
                        raise PermissionError("Original guest unavailable")
                    return session.context

                def request(self, method, *, context, **arguments):
                    if context != session.context or verify() is not True:
                        raise PermissionError("Guest binding unavailable")
                    if method == "execute":
                        result = session.execute("workspace", arguments["command"])
                    elif method == "lookup":
                        result = session.lookup(arguments["operation"])
                    else:
                        raise ValueError("Unplanned guest method")
                    return {"result": result, "operation_complete": bool(result.get("operation")
                        and session.operation_complete(result["operation"], result))}
            return ChannelIO()

        self.factories = {"model_access_factory": oauth_access, "api_model_access_factory": api_access,
                          "habitat_factory": habitats, "image_builder": image, "channel_factory": channel}
        self.core = self.reopen()

    def reopen(self):
        return Core(self.root, principal=self.principal, host_boot=self.boot, **self.factories)

    def create(self, name, *, connection="reef-core", operation_id=None, legacy=False):
        operation_id = operation_id or uuid4().hex
        if legacy:
            value = self.core.execute("members", "create", {"name": name, "initial_note": "Private note",
                "storage_bytes": 1048576, "retention_seconds": 2678400}, operation_id)
        else:
            value = self.core.create_member(name, "Private note", operation_id, connection_id=connection)
        self.assertEqual(value["status"], "known", value)
        return value["result"]["member"]["member_id"]

    def start(self, member):
        for action in ("allocate", "start"):
            value = self.core.execute("habitats", action, {"member_id": member}, uuid4().hex)
            self.assertEqual(value["status"], "known", value)
            self.assertEqual(value["result"]["operation_state"], "completed", value)

    def read(self, member):
        value = self.core.brain(member, "read")
        self.assertEqual(value["status"], "known", value)
        return value["result"]["brain"]

    @staticmethod
    def final(text):
        return completed([{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": text}]}])

    @staticmethod
    def choose(action, arguments, call_id):
        def response(payload):
            tool = next(tool for tool in payload["tools"] if tool["description"].startswith(action + ":"))
            return completed([{"type": "reasoning", "content": [
                {"type": "reasoning_text", "text": "Fixture reasoning for delegated work."}]},
                {"type": "function_call", "call_id": call_id, "name": tool["name"],
                 "arguments": json.dumps(arguments), "status": "completed"}])
        return response

    def run_member(self, member, objective, operation_id=None):
        return self.core.brain(member, "run", objective=objective,
                               operation_id=operation_id or uuid4().hex, wait_seconds=10)

    def test_existing_oauth_member_and_new_deepseek_member_keep_independent_routes(self):
        original = self.create("Original OAuth", legacy=True)
        self.start(original)
        self.steps["OpenAI"].append(self.final("Original OAuth answer"))
        self.assertEqual(self.run_member(original, "Original private objective")["result"]["operation_state"], "completed")
        baseline, oauth_owner = self.read(original), self.core.models
        configured = self.core.register_deepseek()
        self.assertEqual(configured["reasoning_effort"], "max")
        self.assertIs(self.core.models, oauth_owner)
        added = self.create("New DeepSeek", connection="deepseek-flash")
        self.start(added)
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        self.steps["DeepSeek"].extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "result.txt", "content": "DeepSeek result"}, "write"),
            self.final("New DeepSeek answer")))
        outcome = self.run_member(added, "New independent objective")
        self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
        self.assertEqual(self.guest_workspaces[added].joinpath("result.txt").read_text(), "DeepSeek result")
        self.assertFalse(self.guest_workspaces[original].joinpath("result.txt").exists())
        self.assertNotEqual(self.driver.launches[0].disk_path, self.driver.launches[1].disk_path)
        self.assertNotEqual(self.driver.launches[0].control_path, self.driver.launches[1].control_path)
        self.assertEqual(self.read(original), baseline)
        routed = self.read(added)["connection"]
        self.assertEqual((routed["provider"], routed["auth_method"], routed["model"]),
                         ("DeepSeek", "api_credentials", "deepseek-flash"))
        self.assertEqual(baseline["connection"]["auth_method"], "oauth")
        self.assertEqual(len(self.oauth_bindings), 1)
        deepseek = [item for item in self.requests if item["provider"] == "DeepSeek"]
        self.assertEqual(len(deepseek), 4)
        for request in deepseek:
            self.assertEqual(request["endpoint"], "https://api.deepseek.com/responses")
            self.assertEqual(request["payload"]["reasoning"], {"effort": "max"})
            self.assertEqual(request["payload"]["max_output_tokens"], 8192)
            self.assertEqual(request["payload"]["model"], "deepseek-flash")
            self.assertTrue(all(tool["type"] == "function" for tool in request["payload"]["tools"]))
            self.assertNotIn("Original private", json.dumps(request["payload"]))
            self.assertNotIn("oauth-fixture-key", json.dumps(request["payload"]))
        self.assertNotIn("reasoning", self.requests[0]["payload"])
        self.core = self.reopen()
        self.assertEqual(self.read(original), baseline)
        self.assertEqual(self.read(added)["connection"], routed)

    def test_missing_key_allows_member_habitat_and_reads_but_inference_requires_authentication(self):
        self.core.register_deepseek()
        member = self.create("Waiting for key", connection="deepseek-flash")
        self.start(member)
        self.assertEqual(self.read(member)["state"], "unbound")
        self.assertEqual(self.core.model_access("deepseek-flash").status(), {"state": "auth_required"})
        self.assertEqual(self.requests, [])
        outcome = self.run_member(member, "This requires a model credential")
        self.assertEqual(outcome["result"]["operation_state"], "auth_required", outcome)
        self.assertEqual(self.read(member)["state"], "auth_required")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.oauth_bindings, [])
        self.assertEqual(len(self.driver.launches), 1)

    def test_existing_brain_or_explicit_member_assignment_cannot_change_provider(self):
        original = self.create("Already bound", legacy=True)
        self.start(original)
        self.steps["OpenAI"].append(self.final("Completed original task"))
        self.assertEqual(self.run_member(original, "Original task")["result"]["operation_state"], "completed")
        baseline = self.read(original)
        self.core.register_deepseek()
        with self.assertRaises(PermissionError):
            self.core.bind_model(original, "deepseek-flash")
        added = self.create("Assigned only", connection="deepseek-flash")
        self.assertEqual(self.read(added)["state"], "unbound")
        with self.assertRaises(PermissionError):
            self.core.bind_model(added, "reef-core")
        self.assertEqual(self.core.bind_model(added, "deepseek-flash")["model"], "deepseek-flash")
        self.assertEqual(self.read(original), baseline)
        with self.assertRaises(PermissionError):
            self.core.register_deepseek(reasoning_effort="low")

    def test_create_operation_replay_reuses_original_member_and_provider_after_reopen(self):
        self.core.register_deepseek()
        operation = uuid4().hex
        original = self.create("Same creation", connection="deepseek-flash", operation_id=operation)
        self.core = self.reopen()
        replayed = self.create("Same creation", connection="deepseek-flash", operation_id=operation)
        self.assertEqual(replayed, original)
        self.assertNotEqual(self.create("Second member"), original)
        full = self.core.create_member("Third forbidden", "Private note", uuid4().hex)
        self.assertEqual(full["reason"], "capacity_unavailable")
        changed = self.core.create_member("Same creation", "Private note", operation, connection_id="reef-core")
        self.assertEqual((changed["status"], changed["reason"]), ("rejected", "operation_conflict"))
        self.assertEqual(self.requests, [])

    def test_creation_crash_retains_provider_and_arguments_until_original_member_is_bound(self):
        self.core.register_deepseek()
        operation = uuid4().hex
        with patch.object(self.core, "bind_model", side_effect=RuntimeError("Fixture interruption before binding")):
            with self.assertRaisesRegex(RuntimeError, "Fixture interruption"):
                self.core.create_member("Interrupted creation", "Private note", operation,
                                        connection_id="deepseek-flash")
        original = self.core.members.lookup(self.core.context, operation)
        self.assertEqual(original.status, "known")
        member = original.result["member"]["member_id"]
        self.core = self.reopen()
        intended = dict(self.core.profile["creation_intents"][operation])
        for name, note, connection in (("Interrupted creation", "Private note", "reef-core"),
                                       ("Changed name", "Private note", "deepseek-flash"),
                                       ("Interrupted creation", "Changed note", "deepseek-flash")):
            changed = self.core.create_member(name, note, operation, connection_id=connection)
            self.assertEqual((changed["status"], changed["reason"]), ("rejected", "operation_conflict"))
            self.assertEqual(self.core.profile["creation_intents"][operation], intended)
        with self.assertRaises(PermissionError):
            self.core.bind_model(member, "reef-core")
        self.start(member)
        missing = self.run_member(member, "Use the originally selected provider")
        self.assertEqual(missing["result"]["operation_state"], "auth_required", missing)
        self.assertEqual(self.read(member)["connection"]["provider"], "DeepSeek")
        restored = self.core.create_member("Interrupted creation", "Private note", operation,
                                          connection_id="deepseek-flash")
        self.assertEqual(restored["status"], "known", restored)
        self.assertEqual(restored["result"]["member"]["member_id"], member)
        self.assertEqual(restored["result"]["model_connection"]["connection_id"], "deepseek-flash")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.oauth_bindings, [])

    def test_first_brain_binding_rejects_same_core_reentrant_provider_assignment(self):
        member = self.create("Unassigned legacy member", legacy=True)
        self.core.register_deepseek()
        self.start(member)
        original_access, entered = self.core.model_access, []

        def assign_during_model_selection(connection_id="reef-core"):
            access = original_access(connection_id)
            if not entered:
                entered.append(connection_id)
                self.core.bind_model(member, "deepseek-flash")
            return access

        with patch.object(self.core, "model_access", side_effect=assign_during_model_selection):
            with self.assertRaises(PermissionError):
                self.run_member(member, "A stale provider selection must not execute")
        self.assertEqual(entered, ["reef-core"])
        self.assertEqual(self.read(member)["state"], "unbound")
        self.assertEqual(self.core.bind_model(member, "deepseek-flash")["provider"], "DeepSeek")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.oauth_bindings, [])

    def test_legacy_creation_bad_arguments_do_not_prevent_correct_original_replay(self):
        operation = uuid4().hex
        member = self.create("Legacy original", operation_id=operation, legacy=True)
        self.start(member)
        self.steps["OpenAI"].append(self.final("Legacy original answer"))
        self.assertEqual(self.run_member(member, "Keep the existing brain")["result"]["operation_state"], "completed")
        before = self.read(member)
        for name, note in (("Wrong legacy name", "Private note"), ("Legacy original", "Wrong legacy note")):
            changed = self.core.create_member(name, note, operation)
            self.assertEqual((changed["status"], changed["reason"]), ("rejected", "operation_conflict"))
            self.assertNotIn(operation, self.core.profile.get("creation_intents", {}))
        self.core = self.reopen()
        replayed = self.core.create_member("Legacy original", "Private note", operation)
        self.assertEqual(replayed["status"], "known", replayed)
        self.assertEqual(replayed["result"]["member"]["member_id"], member)
        self.assertEqual(replayed["result"]["model_connection"]["connection_id"], "reef-core")
        self.assertNotIn(operation, self.core.profile.get("creation_intents", {}))
        self.assertEqual(self.read(member), before)
        self.assertEqual(len(self.requests), 1)

    def test_capacity_growth_keeps_original_members_and_unknown_turn_without_replay(self):
        first, second = self.create("Original unknown", legacy=True), self.create("Original idle", legacy=True)
        self.start(first)
        self.start(second)
        turn = uuid4().hex
        self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
        original = self.run_member(first, "Keep this uncertain operation", turn)
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        before_first, before_second = self.read(first), self.read(second)
        habitats = [self.core.execute("habitats", "read", {"member_id": member}) for member in (first, second)]
        expansion = uuid4().hex
        grown = self.core.expand_capacity(3, expansion)
        self.assertEqual(grown["status"], "known", grown)
        self.assertEqual(grown["result"]["capacity"]["max_members"], 3)
        self.assertEqual(self.core.expand_capacity(3, expansion)["status"], "known")
        self.core.register_deepseek()
        third = self.create("Additional DeepSeek", connection="deepseek-flash")
        self.start(third)
        self.assertEqual(len(self.driver.launches), 3)
        self.assertEqual(len({item.member_id for item in self.driver.launches}), 3)
        rejected = self.core.create_member("Fourth forbidden", "Private note", uuid4().hex)
        self.assertEqual(rejected["reason"], "capacity_unavailable")
        self.core = self.reopen()
        self.assertEqual(self.read(first), before_first)
        self.assertEqual(self.read(second), before_second)
        self.assertEqual([self.core.execute("habitats", "read", {"member_id": member})
                          for member in (first, second)], habitats)
        replayed = self.run_member(first, "Keep this uncertain operation", turn)
        self.assertEqual(replayed["result"]["operation_state"], "unknown")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.oauth_bindings), 1)


if __name__ == "__main__":
    unittest.main()
