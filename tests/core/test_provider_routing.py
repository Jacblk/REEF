"""Real core routing keeps OAuth members separate from a new API-key member."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import BrainManager, ModelStepError, OpenAIResponsesModel, DeepSeekResponsesModel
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
                model_factory=lambda broker, **options: OpenAIResponsesModel(
                    broker, **options, transport=transport("OpenAI")))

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
            catalog = [function for tool in payload["tools"]
                       for function in (tool["tools"] if tool["type"] == "namespace" else [tool])]
            tool = next(tool for tool in catalog if tool["description"].startswith(action + ":"))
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

    def test_oauth_model_rotations_preserve_old_unknown_events_names_and_qemu_identity(self):
        members = [self.create("First original", legacy=True), self.create("Second original", legacy=True)]
        originals, events, habitats, sessions = {}, {}, {}, {}
        for member in members:
            self.start(member)
            self.steps["OpenAI"].append(self.final("Original generation evidence for " + member))
            self.assertEqual(self.run_member(member, "Retain this original output")["result"]["operation_state"],
                             "completed")
            original_id = uuid4().hex
            objective = "Uncertain original request " + member
            self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
            original = self.run_member(member, objective, original_id)
            self.assertEqual(original["result"]["operation_state"], "unknown")
            originals[member] = (original_id, objective, original)
            sessions[member] = self.read(member)["session_id"]
            events[member] = self.core.brain(member, "events", generation=1)
            self.assertTrue(events[member]["result"]["events"])
            habitats[member] = self.core.habitats.allocation(self.core.context, member)
        initial_routes = dict(self.core.profile.get("member_connections", {}))
        targets = (("astra-xhigh", "gpt-6-astra", "xhigh"), ("sol-max", "gpt-6.1-sol", "max"))
        for member, (connection, model, effort) in zip(members, targets):
            self.core.register_openai(connection, model=model, reasoning_effort=effort)
            renamed = self.core.rename_member(member, model, uuid4().hex)
            self.assertEqual(renamed["status"], "known")
            self.assertEqual(renamed["result"]["member"]["member_id"], member)
            self.assertEqual(renamed["result"]["member"]["name"], model)
            rotated = self.core.rotate_model(member, connection, expected_generation=1, operation_id=uuid4().hex)
            self.assertEqual(rotated["status"], "known", rotated)
            self.assertEqual(rotated["result"]["brain"]["generation"], 2)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.core.profile.get("member_connections", {}), initial_routes)
        self.core = self.reopen()
        for member, (connection, model, effort) in zip(members, targets):
            original_id, objective, original = originals[member]
            recovered = self.core.brain(member, "lookup", operation_id=original_id)
            self.assertEqual(recovered["result"], original["result"])
            self.assertEqual(self.core.brain(member, "events", generation=1), events[member])
            self.assertEqual(self.run_member(member, objective, original_id)["result"], original["result"])
            conflicting = self.run_member(member, "Different original parameters", original_id)
            self.assertEqual((conflicting["status"], conflicting["reason"]), ("rejected", "operation_conflict"))
            with self.assertRaises(PermissionError):
                self.core.bind_model(member, "reef-core")
            self.steps["OpenAI"].append(self.final("New generation completed"))
            result = self.run_member(member, "New task under the selected model")
            self.assertEqual(result["result"]["operation_state"], "completed", result)
            self.assertEqual(result["result"]["brain"]["generation"], 2)
            self.assertNotEqual(self.read(member)["session_id"], sessions[member])
            request = self.requests[-1]["payload"]
            self.assertEqual(request["model"], model)
            self.assertEqual(request["reasoning"], {"effort": effort})
            self.assertNotIn("Original generation evidence", json.dumps(request["input"]))
            self.assertEqual(self.core.habitats.allocation(self.core.context, member), habitats[member])
        self.assertEqual(len(self.driver.launches), 2)
        self.assertEqual(len(self.requests), 6)
        self.assertTrue(all("reasoning" not in request["payload"] for request in self.requests[:4]))

    def test_unsupported_openai_effort_is_rejected_without_a_saved_connection(self):
        connections = dict(self.core.profile.get("connections", {}))
        with self.assertRaises(ValueError):
            self.core.register_openai("sol-ultra", model="gpt-6.1-sol", reasoning_effort="ultra")
        self.core = self.reopen()
        self.assertEqual(self.core.profile.get("connections", {}), connections)
        self.assertEqual(self.requests, [])

    def test_original_rotation_replay_cannot_rewind_a_later_generation(self):
        member = self.create("Original rotation", legacy=True)
        self.start(member)
        self.core.register_openai("first-target", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_openai("second-target", model="gpt-6.1-sol", reasoning_effort="max")
        self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
        self.assertEqual(self.run_member(member, "Unknown generation one")["result"]["operation_state"], "unknown")
        operation = uuid4().hex
        original = self.core.rotate_model(member, "first-target", expected_generation=1, operation_id=operation)
        self.assertEqual(original["status"], "known", original)
        self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
        self.assertEqual(self.run_member(member, "Unknown generation two")["result"]["operation_state"], "unknown")
        latest = self.core.rotate_model(member, "second-target", expected_generation=2, operation_id=uuid4().hex)
        self.assertEqual(latest["status"], "known", latest)
        self.assertEqual(latest["result"]["brain"]["generation"], 3)
        self.core = self.reopen()
        replayed = self.core.rotate_model(member, "first-target", expected_generation=1, operation_id=operation)
        self.assertEqual(replayed["result"], original["result"])
        self.assertEqual(self.read(member)["generation"], 3)
        self.assertEqual(self.read(member)["connection"]["connection_id"], "second-target")
        conflict = self.core.rotate_model(member, "second-target", expected_generation=1, operation_id=operation)
        self.assertEqual((conflict["status"], conflict["reason"]), ("rejected", "operation_conflict"))
        stale = self.core.rotate_model(member, "first-target", expected_generation=1, operation_id=uuid4().hex)
        self.assertEqual((stale["status"], stale["reason"]), ("rejected", "stale_generation"))
        self.assertEqual(self.read(member)["generation"], 3)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.driver.launches), 1)

    def test_rotation_commit_survives_lost_ack_without_a_second_core_route_write(self):
        member = self.create("Interrupted rotation")
        self.start(member)
        self.core.register_openai("new-target", model="gpt-6-astra", reasoning_effort="xhigh")
        self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
        unknown = self.run_member(member, "Retain this uncertain turn")
        self.assertEqual(unknown["result"]["operation_state"], "unknown")
        operation = uuid4().hex
        execute = BrainManager.execute

        class Interrupted(BaseException):
            pass

        def lose_ack(manager, context, action, arguments, operation_id):
            result = execute(manager, context, action, arguments, operation_id)
            if action == "rotate" and result.status == "known":
                raise Interrupted()
            return result

        with patch.object(BrainManager, "execute", lose_ack):
            with self.assertRaises(Interrupted):
                self.core.rotate_model(member, "new-target", expected_generation=1, operation_id=operation)
        self.core = self.reopen()
        self.assertEqual(self.core.profile["member_connections"][member], "reef-core")
        self.assertEqual(self.read(member)["generation"], 2)
        self.assertEqual(self.read(member)["connection"]["connection_id"], "new-target")
        replayed = self.core.rotate_model(member, "new-target", expected_generation=1, operation_id=operation)
        self.assertEqual(replayed["status"], "known", replayed)
        self.assertEqual(replayed["result"]["brain"]["generation"], 2)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=unknown["operation"]["operation_id"])["result"],
                         unknown["result"])

    def test_member_scoped_lookup_cannot_return_another_members_operation(self):
        first, second = self.create("First lookup owner", legacy=True), self.create("Second lookup owner", legacy=True)
        self.start(first)
        operation = uuid4().hex
        self.steps["OpenAI"].append(self.final("First member private result"))
        completed = self.run_member(first, "First member private objective", operation)
        self.assertEqual(completed["result"]["operation_state"], "completed")
        wrong_member = self.core.brain(second, "lookup", operation_id=operation)
        self.assertEqual(wrong_member["status"], "rejected", wrong_member)
        self.assertIsNone(wrong_member.get("result"))
        self.assertEqual(self.core.brain(first, "lookup", operation_id=operation)["result"], completed["result"])
        self.assertEqual(len(self.requests), 1)

    def test_rotation_cannot_hide_an_unconfirmed_guest_tool_effect(self):
        member = self.create("Unconfirmed guest effect", legacy=True)
        self.start(member)
        self.core.register_openai("replacement", model="gpt-6-astra", reasoning_effort="xhigh")
        self.steps["OpenAI"].extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "once.txt", "content": "Original effect"}, "write")))
        guest = self.guest_sessions[member]
        execute = guest.execute

        def lose_ack(capability, command):
            result = execute(capability, command)
            if command["action"] == "write":
                raise TimeoutError("Fixture response loss after a guest effect")
            return result

        with patch.object(guest, "execute", side_effect=lose_ack):
            unknown = self.run_member(member, "Write once inside the assigned guest")
        self.assertEqual(unknown["result"]["operation_state"], "unknown", unknown)
        self.assertEqual(self.guest_workspaces[member].joinpath("once.txt").read_text(), "Original effect")
        rotated = self.core.rotate_model(member, "replacement", expected_generation=1, operation_id=uuid4().hex)
        self.assertEqual((rotated["status"], rotated["reason"]), ("rejected", "runtime_not_quiescent"))
        self.assertEqual(self.read(member)["generation"], 1)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=unknown["operation"]["operation_id"])["result"],
                         unknown["result"])
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(len(self.driver.launches), 1)

    def test_stopped_member_removal_keeps_unknown_audit_and_other_member_resources(self):
        creation_id, rename_id, remove_id = uuid4().hex, uuid4().hex, uuid4().hex
        member = self.create("Remove this member", operation_id=creation_id)
        other = self.create("Keep this member")
        self.start(member)
        self.start(other)
        self.assertEqual(self.core.rename_member(member, "Retired display name", rename_id)["status"], "known")
        self.steps["OpenAI"].append(self.final("Original evidence before removal"))
        self.assertEqual(self.run_member(member, "Record original output")["result"]["operation_state"], "completed")
        self.steps["OpenAI"].append(b'data: {"type":"response.in_progress"}\n\n')
        unknown = self.run_member(member, "Preserve this unknown outcome")
        self.assertEqual(unknown["result"]["operation_state"], "unknown")
        old_brain, old_events = self.read(member), self.core.brain(member, "events", generation=1)
        other_brain = self.read(other)
        other_habitat = self.core.habitats.allocation(self.core.context, other)
        own_habitat = self.core.habitats.allocation(self.core.context, member)
        own_disk = own_habitat.disk_path.read_bytes()
        old_session = self.core.workspace(member, discover=False)
        old_model = self.core.models.for_member(member, lambda *args: True)
        oauth = self.root / "oauth"
        oauth.mkdir(mode=0o700)
        credential = oauth / "operator-fixture"
        credential.write_bytes(b"synthetic-shared-credential-material")
        self.guest_workspaces[other].joinpath("keep.txt").write_text("Other member data")
        stopped = self.core.execute("habitats", "stop", {"member_id": member}, uuid4().hex)
        self.assertEqual(stopped["result"]["operation_state"], "completed")
        removed = self.core.remove_member(member, remove_id)
        self.assertEqual(removed["status"], "known", removed)
        self.assertEqual(removed["result"]["member"]["identity_state"], "removed")
        self.assertEqual(removed["result"]["member"]["member_id"], member)
        channel_count, model_count = len(self.channels), len(self.requests)
        self.core = self.reopen()
        self.assertEqual(self.core.remove_member(member, remove_id), removed)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"], old_brain)
        self.assertEqual(self.core.brain(member, "events", generation=1), old_events)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=unknown["operation"]["operation_id"])["result"],
                         unknown["result"])
        self.assertEqual(len(self.channels), channel_count)
        self.assertEqual(len(self.requests), model_count)
        self.assertEqual(self.core.create_member("Remove this member", "Private note", creation_id)["result"]
                         ["member"]["identity_state"], "removed")
        self.assertEqual(self.core.rename_member(member, "Retired display name", rename_id)["result"]
                         ["member"]["identity_state"], "removed")
        self.assertEqual(self.core.rename_member(member, "Attempt revival", uuid4().hex)["status"], "rejected")
        for action in ("allocate", "start"):
            self.assertEqual(self.core.execute("habitats", action, {"member_id": member}, uuid4().hex)["status"],
                             "rejected")
        for action in ("run", "resume", "interrupt"):
            with self.subTest(action=action), self.assertRaises(PermissionError):
                self.core.brain(member, action, operation_id=uuid4().hex, objective="Never dispatch")
        with self.assertRaises(PermissionError):
            self.core.workspace(member)
        with self.assertRaises(ModelStepError):
            old_model.step(model="oauth-fixture-model", input_items=[{"role": "user", "content": "No authority"}],
                           tools=[], guard=lambda *args: True)
        denied = old_session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "forbidden.txt", "content": "No authority"}, "operation_id": uuid4().hex})
        self.assertEqual(denied["reason"], "not_authorized")
        self.assertFalse(self.guest_workspaces[member].joinpath("forbidden.txt").exists())
        self.assertEqual(own_habitat.disk_path.read_bytes(), own_disk)
        self.assertEqual(credential.read_bytes(), b"synthetic-shared-credential-material")
        self.assertEqual(self.read(other), other_brain)
        self.assertEqual(self.core.habitats.allocation(self.core.context, other), other_habitat)
        self.assertEqual(self.guest_workspaces[other].joinpath("keep.txt").read_text(), "Other member data")
        self.assertEqual(self.core.create_member("Cannot reclaim audit reservation", "Private note", uuid4().hex)
                         ["reason"], "capacity_unavailable")
        self.assertEqual(len(self.requests), model_count)
        self.assertEqual(len(self.driver.launches), 2)

    def test_removal_rejects_running_or_unknown_habitat_even_through_generic_execute(self):
        member = self.create("Must stop first")
        self.start(member)
        allocation = self.core.habitats.allocation(self.core.context, member)
        for state in ("running", "unknown"):
            if state == "unknown":
                self.driver.instances[allocation.start_id] = {"state": "unknown"}
            with self.subTest(state=state):
                removed = self.core.remove_member(member, uuid4().hex)
                self.assertEqual((removed["status"], removed["reason"]),
                                 ("rejected", "member_habitat_not_stopped"))
                bypass = self.core.execute("members", "remove", {"member_id": member}, uuid4().hex)
                self.assertEqual((bypass["status"], bypass["reason"]),
                                 ("rejected", "member_habitat_not_stopped"))
                metadata = self.core.execute("members", "read", {"member_id": member})
                self.assertEqual(metadata["result"]["member"]["identity_state"], "registered")
        self.assertEqual(len(self.driver.launches), 1)
        self.assertEqual(self.requests, [])

    def test_stopped_check_and_removal_exclude_concurrent_vm_restart(self):
        member = self.create("Serialize removal")
        self.start(member)
        self.core.execute("habitats", "stop", {"member_id": member}, uuid4().hex)
        other = self.reopen()
        inspected, release = threading.Event(), threading.Event()
        observe = self.driver.observe

        def pause_after_observation(allocation):
            result = observe(allocation)
            if allocation.member_id == member and result["state"] == "stopped":
                inspected.set()
                if not release.wait(5):
                    raise AssertionError("Removal observation barrier expired")
            return result

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.driver, "observe", pause_after_observation):
            pending = pool.submit(self.core.remove_member, member, uuid4().hex)
            try:
                self.assertTrue(inspected.wait(2))
                with self.assertRaises(OSError):
                    other.execute("habitats", "start", {"member_id": member}, uuid4().hex)
                self.assertEqual(len(self.driver.launches), 1)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=5)["status"], "known")
        self.assertEqual(self.core.execute("members", "read", {"member_id": member})["result"]
                         ["member"]["identity_state"], "removed")
        self.assertEqual(other.execute("habitats", "start", {"member_id": member}, uuid4().hex)["status"], "rejected")

    def test_removal_commit_with_lost_reply_replays_only_the_original_tombstone(self):
        member = self.create("Lost removal reply")
        self.start(member)
        self.core.execute("habitats", "stop", {"member_id": member}, uuid4().hex)
        operation = uuid4().hex

        class Interrupted(BaseException):
            pass

        def lose_reply(event):
            if event == "remove_committed":
                raise Interrupted()

        with patch.object(self.core.members, "checkpoint", lose_reply), self.assertRaises(Interrupted):
            self.core.remove_member(member, operation)
        self.core = self.reopen()
        recovered = self.core.remove_member(member, operation)
        self.assertEqual(recovered["status"], "known", recovered)
        self.assertEqual(recovered["result"]["member"]["identity_state"], "removed")
        self.assertEqual(self.core.remove_member(member, operation), recovered)
        self.assertEqual(self.core.remove_member(member, uuid4().hex)["reason"], "member_removed")
        self.assertEqual(len(self.driver.launches), 1)
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
