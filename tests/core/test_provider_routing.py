"""Real core routing keeps OAuth members separate from a new API-key member."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import BrainManager, ModelStepError, OpenAIResponsesModel, DeepSeekResponsesModel
from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.core import Core, CoreApiKeyAccess
from tests.core._subscription_access import SyntheticSubscriptionAccess
from reef.habitats import QemuManager
from tests.habitats._image import raw_image


def completed(output, *, input_tokens=6, output_tokens=3):
    response = {"id": "resp_fixture", "status": "completed", "output": output,
                "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens}}
    return ("data: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n").encode()


class QemuIO:
    """Replace OS process effects while retaining the disks and journal."""

    def __init__(self):
        self.instances, self.launches = {}, []

    def launch(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Habitat launch unavailable")
        self.on_launch(allocation)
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
        from tests.core._resource_fixture import offline_host
        self.enterContext(offline_host())
        temporary = tempfile.TemporaryDirectory(prefix="reef-provider-routing-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        self.principal, self.boot = "core-operator", str(uuid4())
        Core.provision(self.root, image=image, disk_mb=32, max_members=2,
                       principal=self.principal)
        self.driver = QemuIO()
        self.steps = {"OpenAI": deque(), "DeepSeek": deque()}
        self.requests, self.channels, self.images, self.oauth_bindings = [], [], [], []
        self.catalog_requests = []
        self.request_limits = []
        self.catalogs = {
            "OpenAI": {"models": [
                {"slug": "oauth-fixture-model", "display_name": "Fixture OAuth", "visibility": "list",
                 "context_window": 272000},
                {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list",
                 "context_window": 272000, "max_context_window": 872000}]},
            "DeepSeek": {"data": [{"id": "deepseek-flash", "context_window": 1048576,
                                     "max_output_tokens": 393216}]}}
        self.guest_sessions, self.guest_workspaces = {}, {}
        self.account_identities = {}
        owner = self

        class OAuthIO:
            def __init__(self, root, *, host_id=None):
                pass

            def bind(self, broker, reference):
                owner.oauth_bindings.append(reference)
                broker.register_api(reference, lambda: "oauth-fixture-key")

        def transport(provider):
            def send(endpoint, body, headers, settings, guard, arguments, **options):
                self.assertTrue(guard("model_request", arguments))
                expected_key = "oauth-fixture-key" if provider == "OpenAI" else "deepseek-fixture-key"
                self.assertEqual(headers["Authorization"], "Bearer " + expected_key)
                if options.get("method") == "GET":
                    self.assertIsNone(body)
                    self.catalog_requests.append({"provider": provider, "endpoint": endpoint.geturl()})
                    selected = self.catalogs[provider]
                    return 200, json.dumps(selected() if callable(selected) else selected).encode()
                payload = json.loads(body)
                self.request_limits.append((provider, settings))
                self.requests.append({"provider": provider, "endpoint": endpoint.geturl(), "payload": payload})
                if not self.steps[provider]:
                    self.fail("Unplanned model request")
                selected = self.steps[provider].popleft()
                return 200, selected(payload) if callable(selected) else selected
            return send

        def oauth_access(root, **configuration):
            result = SyntheticSubscriptionAccess(root, **configuration, oauth_factory=OAuthIO,
                model_factory=lambda broker, **options: OpenAIResponsesModel(
                    broker, **options, transport=transport("OpenAI")))
            result.identity = lambda: {"provider": "codex",
                "account_identity": self.account_identities.get(Path(root).name, "a" * 64)}
            result.host_identity = lambda: "urn:uuid:00000000-0000-4000-8000-000000000001"
            return result

        def api_access(root, **configuration):
            return CoreApiKeyAccess(root, **configuration,
                model_factory=lambda broker, **options: DeepSeekResponsesModel(
                    broker, **options, transport=transport("DeepSeek")))

        def habitats(root, **configuration):
            return QemuManager(root, **configuration, driver=self.driver)

        def on_launch(allocation):
            output = allocation.runtime_dir / "member.json"
            binding = json.loads(output.read_text(encoding="ascii"))
            principal, scope = binding["principal"], binding["scope"]
            if principal in self.guest_sessions:
                return
            self.images.append(binding)
            home = self.folder / principal
            home.mkdir(mode=0o700)
            workspace, journal = home / "workspace", home / "journal"
            workspace.mkdir(mode=0o700)
            journal.mkdir(mode=0o700)
            context = Context(principal, scope, str(uuid4()))
            self.guest_sessions[principal] = Session(context,
                [WorkspaceAdapter(context, workspace, journal_root=journal)], authorize=lambda *args: True)
            self.guest_workspaces[principal] = workspace

        self.driver.on_launch = on_launch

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
                          "habitat_factory": habitats, "channel_factory": channel}
        self.core = self.reopen()

    def test_automatic_response_budgets_match_the_reopened_route_and_survive_a_timeout_edit(self):
        route = "deepseek-flash"
        self.core.register_deepseek()
        self.core.model_access(route).set_key("deepseek-fixture-key")
        self.core.configure_request(route, idle_seconds=75)
        self.core = self.reopen()
        report = self.core.effective_policy(route)
        self.assertIsNone(report["request"]["max_response_bytes"])
        self.assertEqual(report["effective"]["max_output_tokens"], 8192)
        self.assertEqual(report["effective"]["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(report["effective"]["max_event_bytes"], 2 * 1024**2)
        self.assertEqual(report["effective"]["max_result_bytes"], 2 * 1024**2 + 4096)
        member = self.create("Local fixture", connection=route)
        self.start(member)
        self.steps["DeepSeek"].append(self.final("Short answer."))
        result = self.run_member(member, "Provide a short answer.")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        (_, settings), = self.request_limits
        self.assertEqual(settings["max_response_bytes"], report["effective"]["max_response_bytes"])
        self.assertEqual(settings["attempt"].policy.idle_seconds, 75)
        for field in ("max_response_bytes", "max_event_bytes", "max_result_bytes"):
            self.assertEqual(getattr(settings["attempt"].policy, field), report["effective"][field])

    def test_direct_member_calls_honor_explicit_layers_without_opting_into_retries(self):
        route = "deepseek-flash"
        self.core.register_deepseek()
        self.core.model_access(route).set_key("deepseek-fixture-key")
        member = self.create("Direct model", connection=route)
        for event, result, reason in ((1024, 8192, "model_event_too_large"), (8192, 1024, "model_result_too_large")):
            with self.subTest(reason=reason):
                self.core.configure_request(route, max_response_bytes=48 * 1024**2,
                                            max_event_bytes=event, max_result_bytes=result)
                proxy = self.reopen().model_access(route).for_member(member, lambda *args: True)
                self.steps["DeepSeek"].append(self.final("x" * 2048))
                with self.assertRaisesRegex(ModelStepError, reason):
                    proxy.step(model=route, input_items=[{"role": "user", "content": "Test."}],
                               tools=[], guard=lambda *args: True)
                self.assertEqual(self.request_limits[-1][1]["max_response_bytes"], 48 * 1024**2)
                self.assertNotIn("attempt", self.request_limits[-1][1])
        self.assertEqual(len(self.requests), 2)

    def test_reopened_core_honors_request_policies_above_eight_mib(self):
        route = "deepseek-flash"
        self.core.register_deepseek()
        self.core.model_access(route).set_key("deepseek-fixture-key")
        comment = b":" + b"x" * 65533 + b"\n\n"
        reply = comment * 128 + self.final("Short answer.")
        self.assertGreater(len(reply), 8 * 1024**2)
        for index, (request, response) in enumerate(((16, 16), (48, 12), (48, 64))):
            self.core.configure_request(route, max_request_bytes=request * 1024**2,
                                        max_response_bytes=response * 1024**2)
            self.core = self.reopen()
            if index == 0:
                member = self.create("Offline route", connection=route)
                self.start(member)
            self.steps["DeepSeek"].append(reply)
            result = self.run_member(member, "Provide a short answer.")
            self.assertEqual(result["result"]["operation_state"], "completed", result)
            self.assertEqual(len(self.request_limits), index + 1)
            settings = self.request_limits[-1][1]
            self.assertEqual(settings["attempt"].policy.max_request_bytes, request * 1024**2)
            self.assertEqual(settings["max_response_bytes"], response * 1024**2)
            if index == 0:
                generation = self.read(member)["generation"]
            self.assertEqual(self.read(member)["generation"], generation)

    def reopen(self):
        from tests.core._resource_fixture import prepare
        core = Core(self.root, principal=self.principal, host_boot=self.boot, **self.factories)
        if not core.profile.get("connections") and core.profile.get("default_connection") is None:
            core.register_openai("reef-core", model="oauth-fixture-model", reasoning_effort="max")
            core.set_default_connection("reef-core")
        return prepare(core)

    def account(self, alias, identity):
        from tests.core._resource_fixture import observe

        registered = self.core.register_account(alias, uuid4().hex)
        self.assertEqual(registered["status"], "known", registered)
        account = registered["result"]["account"]
        self.account_identities[account["account_id"]] = identity
        verified = self.core.verify_account(account["account_id"])
        self.assertEqual(verified["state"], "verified", verified)
        self.assertEqual(observe(self.core, account["account_id"])["status"], "known")
        return verified

    def create(self, name, *, connection="reef-core", operation_id=None, legacy=False, bind_account=True):
        from tests.core._resource_fixture import bind_default_account
        operation_id = operation_id or uuid4().hex
        if legacy:
            value = self.core.execute("members", "create", {"name": name, "initial_note": "Private note",
                "storage_bytes": 1048576, "retention_seconds": 2678400}, operation_id)
        else:
            value = self.core.create_member(name, "Private note", operation_id, connection_id=connection)
        self.assertEqual(value["status"], "known", value)
        member_id = value["result"]["member"]["member_id"]
        if bind_account and (legacy or self.core.connection(connection)["auth_method"] == "oauth"):
            bind_default_account(self.core, member_id)
        return member_id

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
    def final(text, *, output_tokens=3):
        return completed([{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": text}]}], output_tokens=output_tokens)

    @staticmethod
    def choose(action, arguments, call_id, *, input_tokens=6, observation=""):
        def response(payload):
            catalog = [function for tool in payload["tools"]
                       for function in (tool["tools"] if tool["type"] == "namespace" else [tool])]
            tool = next(tool for tool in catalog if tool["description"].startswith(action + ":"))
            output = [{"type": "reasoning", "content": [
                {"type": "reasoning_text", "text": "Fixture reasoning for delegated work."}]},
                {"type": "function_call", "call_id": call_id, "name": tool["name"],
                 "arguments": json.dumps(arguments), "status": "completed"}]
            if observation:
                output.append({"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": observation}]})
            return completed(output, input_tokens=input_tokens, output_tokens=len(observation) // 4 or 3)
        return response

    def large_observation(self, text, *, input_tokens=6):
        """Drive compaction with work that belongs to this activity."""
        return self.choose("tools.discover", {}, "observation", input_tokens=input_tokens, observation=text)

    def run_member(self, member, objective, operation_id=None):
        return self.core.brain(member, "run", objective=objective,
                               operation_id=operation_id or uuid4().hex, wait_seconds=10)

    def test_pre_policy_harness_calls_keep_original_limits_after_an_operator_changes_the_route(self):
        from reef.core._impl.activity import ObservedModel

        self.core.register_deepseek()
        route = "deepseek-flash"
        self.core.model_access(route).set_key("deepseek-fixture-key")
        member = self.create("Original", connection=route)
        self.core.configure_request(route, first_response_seconds=12, max_response_bytes=8192)
        self.core = self.reopen()
        member_access = self.core.model_access(route).for_member(member, lambda *args: True)
        # Pre-upgrade harnesses supply the saved limits without a retry policy.
        legacy = ObservedModel(member_access, self.core, None, None)
        for model in (legacy, member_access):
            self.steps["DeepSeek"].append(self.final("Complete"))
            model.step(model=route, input_items=[{"role": "user", "content": "Continue"}], tools=[],
                       guard=lambda *args: True, timeout_seconds=90, max_response_bytes=1048576)
        self.assertEqual(self.request_limits, [
            ("DeepSeek", {"timeout_seconds": 90, "max_response_bytes": 1048576}),
            ("DeepSeek", {"timeout_seconds": 12, "max_response_bytes": 8192})])

    def test_credentialed_routes_pin_different_request_policies_without_rebinding(self):
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        for route, provider in (("reef-core", "OpenAI"), ("deepseek-flash", "DeepSeek")):
            member = self.create(provider, connection=route)
            self.start(member)
            self.steps[provider].append(self.final("Before"))
            self.assertEqual(self.run_member(member, "First")["result"]["operation_state"], "completed")
            before = self.read(member)
            self.core.configure_request(route, first_response_seconds=400, idle_seconds=60,
                total_seconds=700, max_response_bytes=12 * 1024**2, max_retries=0)
            self.core = self.reopen()
            self.steps[provider].append(self.final("After"))
            self.assertEqual(self.run_member(member, "Second")["result"]["operation_state"], "completed")
            after = self.read(member)
            self.assertEqual(before["generation"], after["generation"])
            self.assertEqual(before["connection"], after["connection"])
            first, changed = self.request_limits[-2:]
            self.assertEqual(first[1]["timeout_seconds"], 90)
            self.assertEqual(changed[0], provider)
            self.assertEqual(changed[1]["timeout_seconds"], 400)
            self.assertEqual(changed[1]["max_response_bytes"], 12 * 1024**2)
            self.assertEqual(changed[1]["attempt"].policy.idle_seconds, 60)
            self.assertEqual(changed[1]["attempt"].policy.max_retries, 0)

    def test_member_age_does_not_prevent_new_turns_or_workspace_access_after_reopen(self):
        self.core.register_deepseek()
        member = self.create("Long lived", connection="deepseek-flash")
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        self.start(member)
        self.steps["DeepSeek"].append(self.final("First answer"))
        self.assertEqual(self.run_member(member, "First turn")["result"]["operation_state"], "completed")
        args = {"member_id": member}
        created = self.core.execute("members", "read", args)["result"]["member"]
        for days in (31, 365):
            with self.subTest(days=days), patch("time.time_ns", return_value=created["created_at_ns"] + days * 86400 * 10**9):
                self.core = self.reopen()
                self.steps["DeepSeek"].append(self.final("Another answer"))
                result = self.run_member(member, "Continue")
                self.assertEqual(result["result"]["operation_state"], "completed", result)
                self.assertEqual(self.core.workspace(member).context.principal, member)
                self.assertIsNone(self.core.execute("members", "read", args)["result"]["member"]["retention_until_ns"])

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
        self.assertEqual(self.requests[0]["payload"]["reasoning"], {"effort": "max"})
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

    def test_subscription_refusal_holds_original_turn_until_fresh_evidence_and_resume(self):
        self.core.configure_request("reef-core", first_response_seconds=240, max_response_bytes=10 * 1024**2)
        member = self.create("Waiting")
        self.start(member)
        operation = uuid4().hex
        def refusal(payload):
            failure = ModelStepError("model_quota_exhausted")
            failure.provider_observation = {"code": failure.reason, "phase": "response"}
            raise failure

        self.steps["OpenAI"].append(refusal)
        result = self.run_member(member, "Wait for renewed allowance", operation)
        self.assertEqual(result["result"]["operation_state"], "held", result)
        self.assertEqual(result["result"]["brain"]["reason"], "model_quota_exhausted")
        self.core.configure_request("reef-core", first_response_seconds=30, max_response_bytes=8192,
                                    max_event_bytes=4096, max_result_bytes=16384)
        self.core = self.reopen()
        evidence = self.core.resource_snapshot(member)
        self.assertEqual(evidence["observations"][0]["availability"], "available")
        self.assertEqual(evidence["occupancy"]["workers"], 0)
        self.assertEqual(len(self.requests), 1)
        self.steps["OpenAI"].append(self.final("Continued"))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, target_operation_id=operation)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(self.core.resource_snapshot(member)["activities"][0]["state"], "ended")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.request_limits[-1][1]["timeout_seconds"], 240)
        self.assertEqual(self.request_limits[-1][1]["max_response_bytes"], 10 * 1024**2)
        self.assertEqual(self.request_limits[-1][1]["attempt"].policy, self.request_limits[0][1]["attempt"].policy)
        self.steps["OpenAI"].append(self.final("New turn"))
        self.assertEqual(self.run_member(member, "Next")["result"]["operation_state"], "completed")
        self.assertEqual(self.request_limits[-1][1]["timeout_seconds"], 30)
        self.assertEqual(self.request_limits[-1][1]["max_response_bytes"], 8192)
        self.assertEqual(self.request_limits[-1][1]["attempt"].policy.max_event_bytes, 4096)
        self.assertEqual(self.request_limits[-1][1]["attempt"].policy.max_result_bytes, 16384)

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
        original_access, entered = self.core._member_model_access, []

        def assign_during_model_selection(target_member, connection_id):
            access = original_access(target_member, connection_id)
            if not entered:
                entered.append(connection_id)
                self.core.bind_model(member, "deepseek-flash")
            return access

        with patch.object(self.core, "_member_model_access", side_effect=assign_during_model_selection):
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

    def test_legacy_member_and_creation_intent_outlive_the_original_deadline(self):
        from reef._foundation import digest
        operation = uuid4().hex
        self.core.register_deepseek()
        legacy = {"name": "Old member", "initial_note": "Private note",
                  "storage_bytes": 1048576, "retention_seconds": 2678400}
        original = self.core.execute("members", "create", legacy, operation)["result"]["member"]
        member = original["member_id"]
        path = self.root / "core.json"
        profile = dict(self.core.profile)
        profile.pop("connection_store", None)
        profile["format"] = "reef-core-v1"
        profile["creation_intents"] = {operation: {
            "arguments_hash": digest(legacy), "connection_id": "deepseek-flash"}}
        path.write_text(json.dumps(profile), encoding="ascii")
        after = original["created_at_ns"] + 32 * 86400 * 10**9
        with patch("time.time_ns", return_value=after):
            self.core = self.reopen()
            wrong = self.core.create_member("Old member", "Changed", operation, connection_id="deepseek-flash")
            self.assertEqual(wrong["reason"], "operation_conflict")
            self.assertEqual(self.create("Old member", connection="deepseek-flash", operation_id=operation), member)
            self.assertIsNone(self.core.execute("members", "read", {"member_id": member})["result"]["member"]["retention_until_ns"])
            self.assertEqual(self.core.rename_member(member, "Same person", uuid4().hex)["status"], "known")
            self.start(member)
            self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
            self.steps["DeepSeek"].append(self.final("Still here"))
            self.assertEqual(self.run_member(member, "Continue")["result"]["operation_state"], "completed")
            self.assertFalse(self.core.inspect_private_state(member)["result"]["loss_detected"])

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
        members = [self.create("First original", legacy=True),
                   self.create("Second original", legacy=True, bind_account=False)]
        independent = self.account("Independent second account", "b" * 64)
        self.assertEqual(self.core.bind_account(members[1], independent["account_id"], 0, uuid4().hex)[
            "status"], "known")
        self.assertNotEqual(self.core.member_account(members[0])["account_ref"],
                            self.core.member_account(members[1])["account_ref"])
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
            result = self.run_member(member, "New task under the selected model")
            self.assertEqual((result["status"], result["reason"]), ("rejected", "member_busy"), result)
            self.assertEqual(self.read(member)["generation"], 2)
            self.assertEqual(self.read(member)["connection"]["connection_id"], connection)
            self.assertNotEqual(self.read(member)["session_id"], sessions[member])
            self.assertEqual(self.core.habitats.allocation(self.core.context, member), habitats[member])
            owner = next(item for item in self.core.resource_snapshot(member)["activities"]
                         if item["operation_id"] == original_id)
            self.assertEqual(owner["state"], "unknown")
        self.assertEqual(len(self.driver.launches), 2)
        self.assertEqual(len(self.requests), 4)
        self.assertTrue(all(request["payload"].get("reasoning") == {"effort": "max"} for request in self.requests[:4]))

    def test_completed_member_rebind_sends_selected_model_and_reasoning_in_a_fresh_generation(self):
        targets = (("astra-xhigh", "gpt-6-astra", "xhigh"), ("sol-max", "gpt-6.1-sol", "max"))
        for connection, model, effort in targets:
            with self.subTest(model=model):
                member = self.create(model, legacy=True)
                self.start(member)
                self.steps["OpenAI"].append(self.final("Original generation evidence"))
                original = self.run_member(member, "Complete this original task")
                self.assertEqual(original["result"]["operation_state"], "completed", original)
                original_session = self.read(member)["session_id"]
                original_events = self.core.brain(member, "events", generation=1)
                habitat = self.core.habitats.allocation(self.core.context, member)
                self.core.register_openai(connection, model=model, reasoning_effort=effort)
                rebound = self.core.rebind_model(member, connection, 1, uuid4().hex)
                self.assertEqual(rebound["status"], "known", rebound)
                self.steps["OpenAI"].append(self.final("New generation completed"))
                result = self.run_member(member, "New task under the selected model")
                self.assertEqual(result["result"]["operation_state"], "completed", result)
                self.assertEqual(result["result"]["brain"]["generation"], 2)
                self.assertNotEqual(self.read(member)["session_id"], original_session)
                request = self.requests[-1]["payload"]
                self.assertEqual(request["model"], model)
                self.assertEqual(request["reasoning"], {"effort": effort})
                self.assertNotIn("Original generation evidence", json.dumps(request["input"]))
                self.assertEqual(self.core.brain(member, "events", generation=1), original_events)
                self.assertEqual(self.core.habitats.allocation(self.core.context, member), habitat)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(len(self.driver.launches), 2)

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
        refused = self.run_member(member, "Do not replace the unknown operation")
        self.assertEqual((refused["status"], refused["reason"]), ("rejected", "member_busy"))
        latest = self.core.rebind_model(member, "second-target", expected_generation=2, operation_id=uuid4().hex)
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
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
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

    def test_rotation_after_unknown_guest_and_model_results_preserves_both(self):
        member = self.create("Unconfirmed guest effect", legacy=True)
        self.start(member)
        self.core.register_openai("replacement", model="gpt-6-astra", reasoning_effort="xhigh")
        self.steps["OpenAI"].extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "once.txt", "content": "Original effect"}, "write"),
            b'data: {"type":"response.in_progress"}\n\n'))
        guest = self.guest_sessions[member]
        execute = guest.execute

        def lose_ack(capability, command):
            result = execute(capability, command)
            if command["action"] == "write":
                raise TimeoutError("Fixture response loss after a guest effect")
            return result

        with patch.object(guest, "execute", side_effect=lose_ack) as sent:
            unknown = self.run_member(member, "Write once inside the assigned guest")
        self.assertEqual(unknown["result"]["operation_state"], "unknown", unknown)
        self.assertEqual(self.guest_workspaces[member].joinpath("once.txt").read_text(), "Original effect")
        sent.assert_called_once()
        observation = json.loads(next(item["output"] for item in self.requests[-1]["payload"]["input"]
                                      if item.get("call_id") == "write" and "output" in item))
        self.assertEqual(observation["status"], "unknown")
        self.assertEqual(observation["operation"]["operation_id"], sent.call_args.args[1]["operation_id"])
        rotated = self.core.rotate_model(member, "replacement", expected_generation=1, operation_id=uuid4().hex)
        self.assertEqual(rotated["status"], "known", rotated)
        self.assertEqual(self.read(member)["generation"], 2)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=unknown["operation"]["operation_id"])["result"],
                         unknown["result"])
        self.assertEqual(self.core.resource_snapshot(member)["activities"][0]["state"], "unknown")
        self.assertEqual(len(self.requests), 4)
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
        # Outstanding foreground ownership survives the worker. Isolate the
        # exact lost model send before retirement, preserving that unknown ID.
        self.assertEqual(self.core.remove_member(member, remove_id)["reason"], "member_activity_unresolved")
        self.steps["OpenAI"].append(self.final("Independent final task"))
        fresh = self.run_member(member, "A separate last activity")
        self.assertEqual(fresh["result"]["operation_state"], "completed", fresh)
        self.assertEqual(self.read(member)["generation"], old_brain["generation"] + 1)
        old_brain = self.read(member)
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
        successor = self.create("Independent new member", bind_account=False)
        self.assertNotIn(successor, {member, other})
        self.assertEqual(own_habitat.disk_path.read_bytes(), own_disk)
        self.assertEqual(self.core.create_member("At live limit", "Private note", uuid4().hex)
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
                denied = other.execute("habitats", "start", {"member_id": member}, uuid4().hex)
                self.assertEqual((denied["status"], denied["reason"]), ("rejected", "configuration_busy"))
                self.assertEqual(len(self.driver.launches), 1)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=5)["status"], "known")
        self.assertEqual(self.core.execute("members", "read", {"member_id": member})["result"]
                         ["member"]["identity_state"], "removed")
        self.assertEqual(other.execute("habitats", "start", {"member_id": member}, uuid4().hex)["status"], "rejected")

    def test_compaction_configuration_preserves_both_existing_unknown_bindings(self):
        from reef.brains import ContextCompactionPolicy

        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        baselines = []
        for provider, connection in (("OpenAI", "astra-xhigh"), ("DeepSeek", "deepseek-flash")):
            member = self.create(provider, connection=connection)
            self.start(member)
            operation = uuid4().hex
            self.steps[provider].append(b'data: {"type":"response.in_progress"}\n\n')
            original = self.run_member(member, "Keep this uncertain original", operation)
            self.assertEqual(original["result"]["operation_state"], "unknown")
            baselines.append((member, operation, original, self.read(member),
                self.core.brain(member, "events"), self.core.habitats.allocation(self.core.context, member)))
        budgets = dict(self.core.profile["budgets"])
        requests, bindings = len(self.requests), len(self.oauth_bindings)
        self.assertEqual(self.core.compaction_status(), {"enabled": False})
        configured = self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=272000))
        self.assertTrue(configured["enabled"])
        self.assertEqual(configured["version"], 2)
        self.assertEqual(set(configured["models"]), {"oauth-fixture-model", "gpt-6-astra", "deepseek-flash"})
        for selected in configured["models"].values():
            self.assertEqual((selected["context_window_tokens"], selected["trigger_tokens"], selected["usable_tokens"]),
                             (272000, 244800, 258400))
            self.assertEqual(selected["metadata"]["source"], "trusted_operator")
        self.core = self.reopen()
        self.assertEqual(self.core.compaction_status(), configured)
        self.assertEqual(self.core.profile["budgets"], budgets)
        for member, operation, original, brain, events, habitat in baselines:
            self.assertEqual(self.read(member), brain)
            self.assertEqual(self.core.brain(member, "events"), events)
            self.assertEqual(self.core.brain(member, "lookup", operation_id=operation)["result"], original["result"])
            self.assertEqual(self.run_member(member, "Keep this uncertain original", operation)["result"],
                             original["result"])
            self.assertEqual(self.core.habitats.allocation(self.core.context, member), habitat)
        self.assertEqual(self.core.configure_compaction(policy=None), {"enabled": False})
        self.assertEqual(self.reopen().compaction_status(), {"enabled": False})
        self.assertEqual((len(self.requests), len(self.oauth_bindings)), (requests, bindings))
        self.assertEqual(len(self.driver.launches), 2)

    def test_compaction_configuration_and_status_do_not_access_credentials(self):
        from reef.brains import ContextCompactionPolicy

        before = (self.root / "core.json").read_bytes()
        for invalid in ({"context_window_tokens": 8192}, True, 272000):
            with self.subTest(policy=invalid), self.assertRaises(ValueError):
                self.core.configure_compaction(policy=invalid)
            self.assertEqual((self.root / "core.json").read_bytes(), before)
        self.assertEqual(self.core.compaction_status(), {"enabled": False})
        selected = self.core.configure_compaction(policy=ContextCompactionPolicy(
            context_window_tokens=4096, retained_history_tokens=512))
        self.assertEqual(self.reopen().compaction_status(), selected)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.oauth_bindings, [])
        self.assertEqual(self.channels, [])
        self.assertFalse((self.root / "credentials").exists())

    def test_core_cli_discovers_context_policy_then_reads_it_without_authentication(self):
        def invoke(*arguments, expected_code=0):
            output = io.StringIO()
            with (patch("reef.core._impl.runtime.Core", lambda root: self.reopen()),
                  patch("sys.argv", ["reef.core", "--root", str(self.root), *arguments]),
                  redirect_stdout(output)):
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_module("reef.core", run_name="__main__")
            self.assertEqual(stopped.exception.code, expected_code)
            return json.loads(output.getvalue())

        self.assertEqual(invoke("compaction-status"), {"status": "known", "result": {"enabled": False}})
        selected = invoke("configure-compaction")
        self.assertEqual(selected["status"], "known")
        configured = selected["result"]["models"]["oauth-fixture-model"]
        self.assertEqual((configured["context_window_tokens"], configured["trigger_tokens"]), (272000, 244800))
        self.assertEqual(configured["metadata"]["source"], "provider_catalog")
        catalogs, bindings = len(self.catalog_requests), len(self.oauth_bindings)
        self.assertEqual(invoke("compaction-status"), selected)
        self.assertEqual(invoke("configure-compaction", "--disable"),
                         {"status": "known", "result": {"enabled": False}})
        self.assertEqual(self.requests, [])
        self.assertEqual((len(self.catalog_requests), len(self.oauth_bindings)), (catalogs, bindings))
        self.assertEqual(self.channels, [])

    def test_automatic_compaction_uses_each_catalog_window_and_retains_metadata(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        selected = self.core.configure_compaction()
        self.assertEqual((selected["enabled"], selected["version"]), (True, 2))
        astra = selected["models"]["gpt-6-astra"]
        deepseek = selected["models"]["deepseek-flash"]
        self.assertEqual((astra["context_window_tokens"], astra["trigger_tokens"], astra["usable_tokens"]),
                         (272000, 244800, 258400))
        self.assertEqual(astra["metadata"]["max_context_window_tokens"], 872000)
        self.assertEqual((deepseek["context_window_tokens"], deepseek["trigger_tokens"], deepseek["usable_tokens"]),
                         (1048576, 943718, 996147))
        self.assertEqual(deepseek["max_input_tokens"], 1040384)
        self.assertEqual(astra["metadata"]["source"], "provider_catalog")
        self.assertEqual(deepseek["metadata"]["source"], "provider_catalog")
        catalogs, bindings = len(self.catalog_requests), len(self.oauth_bindings)
        self.assertEqual(catalogs, 3)
        self.assertEqual(self.reopen().compaction_status(), selected)
        self.assertEqual((len(self.catalog_requests), len(self.oauth_bindings)), (catalogs, bindings))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.channels, [])

    def test_context_window_override_survives_refresh_reopen_and_disable(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        original = self.core.configure_compaction()
        override = {"gpt-6-astra": 872000}
        selected = self.core.configure_compaction(context_window_overrides=override)
        self.assertEqual(selected["context_window_overrides"], override)
        astra = selected["models"]["gpt-6-astra"]
        self.assertEqual((astra["context_window_tokens"], astra["trigger_tokens"], astra["usable_tokens"]),
                         (872000, 784800, 828400))
        for model in ("oauth-fixture-model", "deepseek-flash"):
            self.assertEqual(selected["models"][model], original["models"][model])
        for _ in range(2):
            self.core = self.reopen()
            self.assertEqual(self.core.compaction_status(), selected)
            self.assertEqual(self.core.configure_compaction(), selected)
        disabled = {"enabled": False, "context_window_overrides": override}
        self.assertEqual(self.core.configure_compaction(policy=None), disabled)
        self.core = self.reopen()
        self.assertEqual(self.core.compaction_status(), disabled)
        self.assertEqual(self.core.configure_compaction(), selected)
        self.assertEqual(self.core.connection("astra-xhigh")["reasoning_effort"], "xhigh")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.driver.launches, [])

    def test_context_window_override_patch_and_clear_are_model_scoped(self):
        from reef.brains import ContextCompactionPolicy

        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.configure_compaction(context_window_overrides={"gpt-6-astra": 872000})
        selected = self.core.configure_compaction(context_window_overrides={"oauth-fixture-model": 200000})
        self.assertEqual(selected["context_window_overrides"],
                         {"gpt-6-astra": 872000, "oauth-fixture-model": 200000})
        selected = self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=100000))
        self.assertEqual(selected["models"]["gpt-6-astra"]["context_window_tokens"], 872000)
        self.assertEqual(selected["models"]["oauth-fixture-model"]["context_window_tokens"], 200000)
        selected = self.core.configure_compaction(context_window_overrides={"gpt-6-astra": None})
        self.assertEqual(selected["context_window_overrides"], {"oauth-fixture-model": 200000})
        self.assertEqual(selected["models"]["gpt-6-astra"]["context_window_tokens"], 272000)
        self.assertEqual(selected["models"]["oauth-fixture-model"]["context_window_tokens"], 200000)
        selected = self.core.configure_compaction(context_window_overrides={"oauth-fixture-model": None})
        self.assertNotIn("context_window_overrides", selected)
        self.assertEqual(selected["models"]["oauth-fixture-model"]["context_window_tokens"], 272000)
        self.assertEqual(self.reopen().configure_compaction(), selected)

    def test_invalid_context_window_override_leaves_all_configuration_unchanged(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        selected = self.core.configure_compaction(context_window_overrides={"gpt-6-astra": 872000})
        before = (self.root / "core.json").read_bytes()
        invalid = [True, [], {"unknown-model": 872000}, {"unknown-model": None},
                   {"gpt-6-astra": True}, {"gpt-6-astra": "872000"}, {"gpt-6-astra": 872000.0},
                   {"gpt-6-astra": 511}, {"gpt-6-astra": 100000001}, {"gpt-6-astra": 872001},
                   {"gpt-6-astra": None, "oauth-fixture-model": 272001}]
        for override in invalid:
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.core.configure_compaction(context_window_overrides=override)
            self.assertEqual((self.root / "core.json").read_bytes(), before)
            self.assertEqual(self.reopen().compaction_status(), selected)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.channels, [])

    def test_catalog_limit_reduction_rejects_refresh_without_losing_saved_override(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        selected = self.core.configure_compaction(context_window_overrides={"gpt-6-astra": 872000})
        before = (self.root / "core.json").read_bytes()
        self.catalogs["OpenAI"]["models"][1]["max_context_window"] = 500000
        with self.assertRaises(ValueError):
            self.reopen().configure_compaction()
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        self.assertEqual(self.reopen().compaction_status(), selected)
        cleared = self.reopen().configure_compaction(context_window_overrides={"gpt-6-astra": None})
        self.assertEqual(cleared["models"]["gpt-6-astra"]["context_window_tokens"], 272000)
        self.assertNotIn("context_window_overrides", cleared)

    def test_concurrent_refresh_on_same_core_cannot_erase_a_new_window_override(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.configure_compaction()
        catalog = self.catalogs["OpenAI"]
        entered, release = threading.Event(), threading.Event()
        first_request = threading.Lock()

        def pause_first_catalog():
            with first_request:
                should_pause = not entered.is_set()
                if should_pause:
                    entered.set()
            if should_pause and not release.wait(10):
                raise RuntimeError("Catalog response was not released")
            return catalog

        self.catalogs["OpenAI"] = pause_first_catalog
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.core.configure_compaction,
                                  context_window_overrides={"gpt-6-astra": 872000})
            try:
                self.assertTrue(entered.wait(5), "The first refresh did not reach the catalog")
                published = self.core.configure_compaction(
                    context_window_overrides={"oauth-fixture-model": 200000})
                self.assertEqual(published["context_window_overrides"], {"oauth-fixture-model": 200000})
                committed = (self.root / "core.json").read_bytes()
            finally:
                release.set()
            with self.assertRaises(PermissionError):
                pending.result(timeout=5)
        self.assertEqual((self.root / "core.json").read_bytes(), committed)
        self.assertEqual(self.reopen().compaction_status(), published)
        self.assertEqual(published["models"]["gpt-6-astra"]["context_window_tokens"], 272000)
        self.assertEqual(published["models"]["oauth-fixture-model"]["context_window_tokens"], 200000)
        self.assertEqual(self.requests, [])

    def test_cli_persists_and_explicitly_clears_model_window_override(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")

        def invoke(*arguments, expected_code=0):
            output, errors = io.StringIO(), io.StringIO()
            with (patch("reef.core._impl.runtime.Core", lambda root: self.reopen()),
                  patch("sys.argv", ["reef.core", "--root", str(self.root), *arguments]),
                  redirect_stdout(output), redirect_stderr(errors)):
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_module("reef.core", run_name="__main__")
            self.assertEqual(stopped.exception.code, expected_code)
            return json.loads(output.getvalue()) if output.getvalue().strip() else None

        selected = invoke("configure-compaction", "--model", "gpt-6-astra", "--context-window-tokens", "872000")
        self.assertEqual(selected["result"]["models"]["gpt-6-astra"]["context_window_tokens"], 872000)
        self.assertEqual(selected["result"]["context_window_overrides"], {"gpt-6-astra": 872000})
        self.assertEqual(invoke("configure-compaction"), selected)
        before = (self.root / "core.json").read_bytes()
        for arguments in (("--model", "gpt-6-astra"), ("--context-window-tokens", "872000"),
                          ("--clear-context-window",),
                          ("--model", "gpt-6-astra", "--context-window-tokens", "872000", "--clear-context-window"),
                          ("--disable", "--model", "gpt-6-astra", "--context-window-tokens", "872000"),
                          ("--disable", "--model", "gpt-6-astra", "--clear-context-window")):
            with self.subTest(arguments=arguments):
                invoke("configure-compaction", *arguments, expected_code=2)
            self.assertEqual((self.root / "core.json").read_bytes(), before)
        cleared = invoke("configure-compaction", "--model", "gpt-6-astra", "--clear-context-window")
        self.assertEqual(cleared["result"]["models"]["gpt-6-astra"]["context_window_tokens"], 272000)
        self.assertNotIn("context_window_overrides", cleared["result"])
        self.assertEqual(invoke("configure-compaction"), cleared)
        self.assertEqual(self.requests, [])

    def test_context_window_override_preserves_active_turn_and_changes_later_turn(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.configure_compaction()
        member = self.create("Astra", connection="astra-xhigh")
        self.start(member)
        self.steps["OpenAI"].append(self.final("Previously completed observations. " * 2000))
        seeded = self.run_member(member, "Record initial observations for a later task.")
        self.assertEqual(seeded["result"]["operation_state"], "completed", seeded)
        request_start = len(self.requests)

        def expand_window(payload):
            self.reopen().configure_compaction(context_window_overrides={"gpt-6-astra": 872000})
            return self.large_observation("Current observations. " * 3000, input_tokens=300000)(payload)

        self.steps["OpenAI"].extend((expand_window, self.final("The user requested a capability listing."),
                                    self.final("Original task completed")))
        original = self.run_member(member, "List available capabilities, then report completion.")
        self.assertEqual(original["result"]["operation_state"], "completed", original)
        first_requests = [item["payload"] for item in self.requests][request_start:]
        self.assertEqual(len(first_requests), 3)
        self.assertFalse(first_requests[1].get("tools"))
        self.assertTrue(first_requests[2].get("tools"))
        configured = (self.root / "core.json").read_bytes()
        with self.assertRaises(PermissionError):
            self.core.configure_compaction(context_window_overrides={"gpt-6-astra": None})
        self.assertEqual((self.root / "core.json").read_bytes(), configured)
        self.steps["OpenAI"].extend((self.choose("tools.discover", {}, "later-discover", input_tokens=300000),
                                    self.final("Later task completed")))
        later = self.run_member(member, "List available capabilities again.")
        self.assertEqual(later["result"]["operation_state"], "completed", later)
        later_requests = [item["payload"] for item in self.requests][request_start + 3:]
        self.assertEqual(len(later_requests), 2)
        self.assertTrue(all(item.get("tools") for item in later_requests))
        self.assertFalse(self.steps["OpenAI"])
        self.assertEqual(self.core.compaction_status()["context_window_overrides"], {"gpt-6-astra": 872000})
        self.assertEqual(len(self.driver.launches), 1)

    def test_catalog_context_discovery_is_operator_only_and_rejects_foreign_models_before_auth(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        member = self.create("Astra", connection="astra-xhigh")
        access = self.core.model_access("astra-xhigh")
        proxy = access.for_member(member, lambda *args: True)
        self.assertFalse(hasattr(proxy, "context_limits"))
        with self.assertRaises(ModelStepError) as rejected:
            access.context_limits("different-model")
        self.assertEqual(rejected.exception.reason, "core_model_request_rejected")
        self.assertEqual(self.catalog_requests, [])
        self.assertEqual(self.oauth_bindings, [])

    def test_model_catalog_failure_leaves_previous_compaction_configuration_unchanged(self):
        from reef.brains import ContextCompactionPolicy

        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        selected = self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=272000))
        before = (self.root / "core.json").read_bytes()
        self.catalogs["DeepSeek"] = {"data": []}
        with self.assertRaises(ModelStepError):
            self.core.configure_compaction()
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        self.assertEqual(self.core.compaction_status(), selected)
        self.assertEqual(self.requests, [])

    def test_large_observed_input_usage_does_not_consume_a_hidden_context_budget(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        self.core.configure_compaction()
        for provider, connection in (("OpenAI", "astra-xhigh"), ("DeepSeek", "deepseek-flash")):
            member = self.create(provider, connection=connection)
            self.start(member)
            self.steps[provider].extend((self.choose("tools.discover", {}, "discover", input_tokens=40000),
                self.choose("tools.connect", {"capability": "workspace"}, "connect", input_tokens=40000),
                self.choose("workspace.write", {"path": "large-context.txt", "content": "Completed"},
                            "write", input_tokens=40000), self.final("Finished")))
            outcome = self.run_member(member, "Write the delegated result after reading a large context.")
            self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
            self.assertEqual(self.guest_workspaces[member].joinpath("large-context.txt").read_text(), "Completed")
            self.assertGreater(self.read(member)["usage"]["input_tokens"], 32768)
            self.assertFalse(self.steps[provider])

    def test_core_model_proxies_send_multi_megabyte_context_through_both_provider_adapters(self):
        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        material = "A retained context item. " * 150000
        for provider, connection, model in (("OpenAI", "astra-xhigh", "gpt-6-astra"),
                                             ("DeepSeek", "deepseek-flash", "deepseek-flash")):
            member = self.create(provider, connection=connection)
            access = self.core.model_access(connection).for_member(member, lambda *args: True)
            self.steps[provider].append(self.final("Received the context"))
            result = access.step(model=model, input_items=[{"role": "user", "content": material}],
                tools=[], guard=lambda *args: True)
            self.assertEqual(result["output"][0]["content"][0]["text"], "Received the context")
            payload = self.requests[-1]["payload"]
            self.assertEqual(payload["input"][0]["content"], material)
            self.assertGreater(len(json.dumps(payload).encode()), 3 * 1048576)
            self.assertFalse(self.steps[provider])
        self.assertEqual(self.channels, [])

    def test_stale_compaction_operator_cannot_overwrite_new_provider_configuration(self):
        from reef.brains import ContextCompactionPolicy

        stale = self.reopen()
        configured = self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        before = (self.root / "core.json").read_bytes()
        with self.assertRaises(PermissionError):
            stale.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=272000))
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        current = self.reopen()
        self.assertEqual(current.connection("astra-xhigh"), configured)
        self.assertEqual(current.compaction_status(), {"enabled": False})
        self.assertEqual(self.requests, [])
        self.assertEqual(self.oauth_bindings, [])

    def test_policy_change_rejects_stale_capacity_growth_before_any_reservation(self):
        from reef.brains import ContextCompactionPolicy

        stale = self.core
        self.reopen().configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=272000))
        before = (self.root / "core.json").read_bytes()
        operation = uuid4().hex
        with self.assertRaises(PermissionError):
            stale.expand_capacity(3, operation)
        self.assertEqual((self.root / "core.json").read_bytes(), before)
        for core in (stale, self.reopen()):
            capacity = core.members.inspect_capacity(core.context)
            self.assertEqual(capacity.status, "known")
            self.assertEqual(capacity.result["capacity"]["max_members"], 2)
            self.assertEqual(core.profile["max_members"], 2)
            self.assertIsNone(core.habitats.max_habitats)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.driver.launches, [])

    def test_both_providers_compact_current_work_and_continue_in_the_same_generation(self):
        from reef.brains import ContextCompactionPolicy

        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        members = []
        filler = "Unimportant old details. " * 1000
        for provider, connection, model, effort in (
                ("OpenAI", "astra-xhigh", "gpt-6-astra", "xhigh"),
                ("DeepSeek", "deepseek-flash", "deepseek-flash", "max")):
            member = self.create(provider, connection=connection)
            self.start(member)
            self.steps[provider].append(self.final("Unrelated last answer 522."))
            original = self.run_member(member, "An unrelated task.")
            self.assertEqual(original["result"]["operation_state"], "completed", original)
            members.append((member, provider, model, effort, self.read(member)))
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32768,
            auto_compact_token_limit=4096, retained_history_tokens=512))
        self.core = self.reopen()
        for member, provider, model, effort, original in members:
            self.steps[provider].extend((self.large_observation("New task key BLUEBIRD-73. " + filler),
                                        self.final("The user asked to retain the check word BLUEBIRD-73."),
                                        self.final("BLUEBIRD-73")))
            outcome = self.run_member(member, "Give the retained check word now.")
            self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
            current = self.read(member)
            self.assertEqual((current["generation"], current["session_id"], current["connection"]),
                             (original["generation"], original["session_id"], original["connection"]))
            compact, continued = [item["payload"] for item in self.requests if item["provider"] == provider][-2:]
            self.assertFalse(compact.get("tools"))
            self.assertTrue(continued.get("tools"))
            self.assertIn("BLUEBIRD-73", json.dumps(continued["input"]))
            self.assertIn("Give the retained check word now.", json.dumps(continued["input"]))
            self.assertNotIn(filler, json.dumps(continued["input"]))
            self.assertNotIn("Unrelated last answer 522.", json.dumps([compact, continued]))
            for payload in (compact, continued):
                self.assertEqual(payload["model"], model)
                self.assertEqual(payload["reasoning"], {"effort": effort})
            self.assertFalse(self.steps[provider])
        for name in ("harness/harness.sqlite", "brains/brains.sqlite"):
            self.assertFalse(b"BLUEBIRD-73" in (self.root / name).read_bytes(), name)
        self.assertEqual(len(self.requests), 8)
        self.assertEqual(len(self.driver.launches), 2)

    def test_compaction_updates_do_not_revoke_running_turns_and_apply_to_later_turns(self):
        from reef.brains import ContextCompactionPolicy

        self.core.register_openai("astra-xhigh", model="gpt-6-astra", reasoning_effort="xhigh")
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
        policy = ContextCompactionPolicy(context_window_tokens=32768,
            auto_compact_token_limit=4096, retained_history_tokens=512)
        filler = "Completed original tool work. " * 1000
        for provider, connection in (("OpenAI", "astra-xhigh"), ("DeepSeek", "deepseek-flash")):
            self.core = self.reopen()
            self.core.configure_compaction(policy=None)
            member = self.create(provider, connection=connection)
            self.start(member)

            def reconfigure(payload):
                self.reopen().configure_compaction(policy=policy)
                return self.choose("tools.discover", {}, "discover")(payload)

            self.steps[provider].extend((reconfigure,
                self.choose("tools.connect", {"capability": "workspace"}, "connect"),
                self.choose("workspace.write", {"path": "continued.txt", "content": "Original work completed"}, "write"),
                self.final(filler, output_tokens=len(filler) // 4)))
            original = self.run_member(member, "Write the delegated file and retain check word BLUEBIRD-73.")
            self.assertEqual(original["status"], "known", original)
            self.assertEqual(original["result"]["operation_state"], "completed", original)
            self.assertEqual(self.guest_workspaces[member].joinpath("continued.txt").read_text(),
                             "Original work completed")
            self.assertTrue(self.core.compaction_status()["enabled"])
            for selected in self.core.compaction_status()["models"].values():
                self.assertEqual((selected["context_window_tokens"], selected["trigger_tokens"]), (32768, 4096))
            configured = (self.root / "core.json").read_bytes()
            with self.assertRaises(PermissionError):
                self.core.configure_compaction(policy=None)
            self.assertEqual((self.root / "core.json").read_bytes(), configured)
            for fresh in (False, True):
                if fresh:
                    self.core = self.reopen()
                self.steps[provider].extend((self.large_observation("New work, BLUEBIRD-73. " + filler),
                                            self.final("The check word is BLUEBIRD-73 and the file was written."),
                                            self.final(filler, output_tokens=len(filler) // 4)))
                outcome = self.run_member(member, "Retain the check word and report the completed work.")
                self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
                compact, continued = [item["payload"] for item in self.requests
                                      if item["provider"] == provider][-2:]
                self.assertFalse(compact.get("tools"))
                self.assertTrue(continued.get("tools"))
                self.assertIn("BLUEBIRD-73", json.dumps(continued["input"]))
                self.assertFalse(self.steps[provider])
        self.assertEqual(len(self.requests), 20)
        self.assertEqual(len(self.driver.launches), 2)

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
