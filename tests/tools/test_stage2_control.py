"""Run the matched schedule with a virtual monotonic clock and no external I/O."""

from concurrent.futures import ThreadPoolExecutor
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import CredentialBroker, DeepSeekResponsesModel, ModelStepError
from tools.stage2_control import PilotGate


class PilotGateTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.profiles = [(uuid4().hex, {seat: uuid4().hex for seat in seats})
                         for seats in ("A", "AB", "B")]
        self.gate = PilotGate(self.profiles, clock=lambda: self.now)
        self.profile, seats = self.profiles[0]
        self.member = seats["A"]

    def open_pair(self):
        self.assertTrue(self.gate.open(self.profile))
        for case, when in (("A1", 900), ("A2", 4500)):
            self.now = when * 10**9
            offer = uuid4().hex
            self.assertTrue(self.gate.offer(self.profile, self.member, case, offer))
            self.assertTrue(self.gate.settle(offer, "known"))
        self.now = 7200 * 10**9
        self.assertTrue(self.gate.freeze(self.profile))
        self.assertTrue(self.gate.release(self.profile))
        pair, seats = self.profiles[1]
        self.now = self.gate.schedule(pair)["open_ns"]
        self.assertTrue(self.gate.open(pair))
        return pair, seats

    def test_observer_reads_follow_the_active_seat_and_stop_with_the_operator(self):
        solo = self.gate.bind(self.profile)
        self.assertFalse(solo.observe_read(self.member, "trial-A1.json"))
        pair, seats = self.open_pair()
        control = self.gate.bind(pair)
        self.assertFalse(solo.observe_read(self.member, "trial-A1.json"))
        for owner, peer in (("A", "B"), ("B", "A")):
            self.assertTrue(control.observe_read(seats[owner], f"trial-{owner}2.json"))
            self.assertTrue(control.observe_read(seats[peer], f"trial-{owner}1-peer.json"))
            self.assertFalse(control.observe_read(seats[owner], f"trial-{owner}1-peer.json"))
            self.assertFalse(control.observe_read(seats[peer], f"trial-{owner}2.json"))
        self.gate.stop()
        self.assertFalse(control.observe_read(seats["A"], "trial-A1.json"))

    def test_monotonic_plan_exposes_exact_windows_and_missed_handover_without_reanchoring(self):
        self.now = 123
        self.assertTrue(self.gate.open(self.profile))
        pair = self.profiles[1][0]
        plan = self.gate.schedule(pair)
        self.assertEqual(plan["open_ns"], 123 + 8100 * 10**9)
        self.assertEqual(plan["freeze_ns"], plan["open_ns"] + 7200 * 10**9)
        for n, when in enumerate(self.gate.schedule(self.profile)["offers_ns"], 1):
            self.now = when
            operation = uuid4().hex
            self.assertTrue(self.gate.offer(self.profile, self.member, f"A{n}", operation))
            self.assertTrue(self.gate.settle(operation, "known"))
        self.now = self.gate.schedule(self.profile)["freeze_ns"]
        self.assertTrue(self.gate.freeze(self.profile))
        self.assertTrue(self.gate.release(self.profile))
        self.assertFalse(self.gate.open(pair))
        self.assertIsNone(self.gate.status()["stop_reason"])
        self.now = plan["open_ns"] + 10**9
        self.assertFalse(self.gate.open(pair))
        self.assertEqual(self.gate.status()["stop_reason"], "handover_window_missed")

    def test_controlled_core_stops_at_unconfirmed_write_before_sibling_or_next_post(self):
        from tests.core import test_provider_routing as fixture

        case = fixture.ProviderRoutingTests()
        self.addCleanup(case.doCleanups)
        adapter = fixture.DeepSeekResponsesModel

        def controlled_model(broker, *, transport, **options):
            def handoff(endpoint, body, headers, settings, guard, arguments, **kwargs):
                if kwargs.get("method") != "GET":
                    settings["attempt"].handoff()
                return transport(endpoint, body, headers, settings, guard, arguments, **kwargs)
            handoff.supports_controlled_handoff = True
            return adapter(broker, transport=handoff, **options)

        with patch.object(fixture, "DeepSeekResponsesModel", controlled_model):
            case.setUp()
            case.core.register_deepseek(reasoning_effort="low")
            case.core.model_access("deepseek-flash").set_key("deepseek-fixture-key")
            case.core.configure_request("deepseek-flash", total_seconds=90, max_retries=0)
            member = case.create("Offline pilot", connection="deepseek-flash")
            case.start(member)
            profiles = [(self.profile, {"A": member}), *self.profiles[1:]]
            gate = PilotGate(profiles, clock=lambda: self.now)
            self.assertTrue(gate.open(self.profile))
            case.factories["dispatch_control"] = gate.bind(self.profile)
            case.core = case.reopen()
            guest = case.guest_sessions[member]
            execute = guest.execute
            writes = []

            def lose_reply(name, command):
                value = execute(name, command)
                if name == "workspace" and command["action"] == "write":
                    writes.append(value["operation"])
                    raise TimeoutError("Reply unavailable")
                return value

            def batch(payload):
                output = []
                for name in ("first", "sibling"):
                    raw = case.choose("workspace.write", {"path": name, "content": name}, name)(payload)
                    output.append(json.loads(raw[6:])["response"]["output"][-1])
                return fixture.completed(output)

            case.steps["DeepSeek"].extend([
                case.choose("tools.connect", {"capability": "workspace"}, "connect"), batch,
                case.final("Must not send")])
            with patch.object(guest, "execute", lose_reply):
                outcome = case.run_member(member, "One controlled batch.")
            self.assertEqual(len(writes), 1, outcome)
            self.assertEqual(len(case.requests), 2)
            self.assertFalse((case.guest_workspaces[member] / "sibling").exists())
            self.assertFalse(gate.can_dispatch(self.profile, member))
            self.assertEqual(guest.lookup(writes[0])["status"], "known")
            self.assertTrue(gate.settle(writes[0]["operation_id"], "known"))
            self.assertFalse(gate.can_dispatch(self.profile, member))
            self.assertFalse(gate.freeze(self.profile))

    def test_three_sessions_have_distinct_windows_and_exact_cutoffs(self):
        for (profile, seats), offset in zip(self.profiles, (0, 8100, 16200), strict=True):
            self.now = offset * 10**9
            self.assertTrue(self.gate.open(profile))
            self.assertFalse(self.gate.open(profile))
            member = next(iter(seats.values()))
            self.assertFalse(self.gate.admit(profile, uuid4().hex, "model", uuid4().hex))
            for rnd, second in enumerate((900, 4500), 1):
                self.now = (offset + second) * 10**9
                for seat, owner in seats.items():
                    case = seat + str(rnd)
                    offer = uuid4().hex
                    self.assertTrue(self.gate.offer(profile, owner, case, offer))
                    self.assertTrue(self.gate.settle(offer, "known"))
                    self.assertFalse(self.gate.offer(profile, owner, case, uuid4().hex))
            self.now = (offset + 7080) * 10**9 - 1
            operation = uuid4().hex
            self.assertTrue(self.gate.admit(profile, member, "tool", operation))
            self.now += 1
            for kind in ("model", "tool", "compaction"):
                self.assertFalse(self.gate.admit(profile, member, kind, uuid4().hex))
            self.assertTrue(self.gate.settle(operation, "known"))
            self.assertTrue(self.gate.can_submit(profile, member))
            self.assertFalse(self.gate.freeze(profile))
            self.now = (offset + 7200) * 10**9
            self.assertFalse(self.gate.can_submit(profile, member))
            self.assertTrue(self.gate.freeze(profile))
            self.assertFalse(self.gate.freeze(profile))
            self.assertTrue(self.gate.release(profile))

    def test_rejected_offer_and_missing_receipt_cannot_release_next_profile(self):
        for outcome in ("rejected", None):
            self.now = 0
            gate = PilotGate(self.profiles, clock=lambda: self.now)
            self.assertTrue(gate.open(self.profile))
            for case, when in (("A1", 900), ("A2", 4500)):
                self.now = when * 10**9
                op = uuid4().hex
                self.assertTrue(gate.offer(self.profile, self.member, case, op))
                if case == "A1":
                    self.assertTrue(gate.settle(op, "known"))
                elif outcome:
                    self.assertTrue(gate.settle(op, outcome))
            self.now = 7200 * 10**9
            self.assertFalse(gate.freeze(self.profile))
            self.assertFalse(gate.release(self.profile))
            self.now = 8100 * 10**9
            self.assertFalse(gate.open(self.profiles[1][0]))

    def test_uncertainty_stops_admission_and_never_reopens_after_lookup(self):
        self.assertTrue(self.gate.open(self.profile))
        op = uuid4().hex
        self.assertTrue(self.gate.admit(self.profile, self.member, "tool", op))
        self.assertTrue(self.gate.settle(op, "unknown"))
        self.assertEqual(self.gate.status()["unresolved"], 1)
        self.assertFalse(self.gate.settle(uuid4().hex, "known"))
        self.assertFalse(self.gate.settle(op, "rejected"))
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertEqual(self.gate.status()["unresolved"], 0)
        self.assertEqual(self.gate.status()["stop_reason"], "operation_unconfirmed")
        self.assertFalse(self.gate.admit(self.profile, self.member, "model", uuid4().hex))
        self.now = 8100 * 10**9
        self.assertFalse(self.gate.open(self.profiles[1][0]))

    def test_unconfirmed_provider_post_cannot_be_cleared_by_a_later_lookup(self):
        for kind in ("model", "compaction"):
            with self.subTest(kind=kind):
                gate = PilotGate(self.profiles, clock=lambda: self.now)
                self.assertTrue(gate.open(self.profile))
                op, pending = uuid4().hex, uuid4().hex
                gate.model_handoff(self.profile, self.member, kind, op)
                gate.model_handoff(self.profile, self.member, kind, pending)
                self.assertTrue(gate.settle(op, "unknown"))
                self.assertFalse(gate.settle(op, "known"))
                self.assertFalse(gate.settle(op, "rejected"))
                self.assertTrue(gate.settle(pending, "known"))
                self.assertEqual((gate.status()["pending"], gate.status()["unresolved"]), (1, 1))
                self.assertFalse(gate.can_dispatch(self.profile, self.member))

    def test_closed_pilot_still_records_late_evidence_without_releasing_output(self):
        for stop in ("unknown", "deadline", "operator"):
            with self.subTest(stop=stop):
                self.now = 0
                gate = PilotGate(self.profiles, clock=lambda: self.now)
                gate.open(self.profile)
                control = gate.bind(self.profile)
                op = uuid4().hex
                self.assertTrue(control.handoff(self.member, "model", op))
                self.assertFalse(control.check(self.member, "tool", op))
                if stop == "deadline":
                    self.now = 7200 * 10**9
                elif stop == "operator":
                    gate.stop()
                else:
                    other = uuid4().hex
                    self.assertTrue(control.handoff(self.member, "tool", other))
                    self.assertFalse(control.observe(other, "unknown"))
                self.assertFalse(control.observe(op, "known"))
                self.assertFalse(gate.settle(op, "known"))
                self.assertFalse(gate.can_dispatch(self.profile, self.member))

    def test_inconsistent_receipts_stop_new_dispatch_but_preserve_pending_lookups(self):
        for fault in ("duplicate", "wrong_profile", "missing_attempt", "invalid_status"):
            with self.subTest(fault=fault):
                gate = PilotGate(self.profiles, clock=lambda: self.now)
                self.assertTrue(gate.open(self.profile))
                op, other = uuid4().hex, uuid4().hex
                self.assertTrue(gate.admit(self.profile, self.member, "tool", op))
                self.assertTrue(gate.admit(self.profile, self.member, "tool", other))
                if fault == "duplicate":
                    self.assertTrue(gate.settle(op, "known"))
                profile = self.profiles[1][0] if fault == "wrong_profile" else self.profile
                status = "missing" if fault == "invalid_status" else "known"
                observed = uuid4().hex if fault == "missing_attempt" else op
                self.assertFalse(gate.settle(observed, status, profile=profile))
                self.assertFalse(gate.admit(self.profile, self.member, "model", uuid4().hex))
                self.assertEqual(gate.status()["stop_reason"], "invalid_observation")
                self.assertTrue(gate.settle(other, "known"))
                if fault != "duplicate":
                    self.assertTrue(gate.settle(op, "known"))
                self.assertEqual(gate.status()["pending"], 0)
                self.assertFalse(gate.can_dispatch(self.profile, self.member))

    def test_guest_send_rechecks_control_after_slow_verification_and_peer_identity(self):
        import os
        import socket
        import struct
        import tempfile
        from pathlib import Path
        from reef.capabilities import Context
        from reef.core import GuestChannel, GuestWorkspaceAdapter

        if not hasattr(socket, "SO_PEERCRED"):
            self.skipTest("Requires Linux peer credentials")
        ctx = Context(self.member, "guest", str(uuid4()))
        for stop in ("cutoff", "unknown"):
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as folder, \
                    socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                path = Path(folder) / "guest"
                listener.bind(str(path))
                self.now = 0
                gate = PilotGate(self.profiles, clock=lambda: self.now)
                self.assertTrue(gate.open(self.profile))
                control = gate.bind(self.profile)
                op, pending = uuid4().hex, uuid4().hex
                self.assertTrue(control.handoff(self.member, "tool", op))
                self.assertTrue(control.handoff(self.member, "model", pending))

                def connect(address):
                    if stop == "cutoff":
                        self.now = 7080 * 10**9
                    else:
                        control.observe(pending, "unknown")

                channel = GuestChannel(path, principal=self.member, scope=ctx.scope,
                                       verify=lambda: True, peer_pid=os.getpid())
                adapter = GuestWorkspaceAdapter(ctx, channel, dispatch_control=control)
                with patch.object(socket, "socket") as create:
                    peer = create.return_value.__enter__.return_value
                    peer.connect.side_effect = connect
                    peer.getsockopt.return_value = struct.pack("3i", os.getpid(), os.getuid(), os.getgid())
                    result = adapter.execute("write", {"path": "trial", "content": "late"}, op)
                peer.connect.assert_called_once()
                peer.sendall.assert_not_called()
                self.assertEqual((result.status, result.reason), ("rejected", "dispatch_admission_denied"))

    def test_http_handoff_rechecks_the_real_transport_after_connection_setup(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from reef.brains import BackendCall, BrainConnection, ChatToolsModel, ModelRequestPolicy, ReefAgentBackend
        from reef.capabilities import Context, Session

        self.gate.open(self.profile)
        control = self.gate.bind(self.profile)
        operation = uuid4().hex
        self.now = 7080 * 10**9 - 1
        endpoint = "http://127.0.0.1/fixture"
        context = Context(self.member, "pilot", str(uuid4()))
        connection = BrainConnection("local", 1, "fixture", "none", None, "reef_agent", "1",
                                     "reef_loop", "local", model="test/model", endpoint=endpoint)
        call = BackendCall(connection, self.member, 1, "session", operation, operation, context=context)
        session = Session(context, [], authorize=lambda *args: True)
        http = Mock()

        def after_connection(*args):
            self.assertTrue(self.gate.can_dispatch(self.profile, self.member))
            self.now += 1
            return http

        with TemporaryDirectory() as directory:
            root = Path(directory) / "harness"
            ReefAgentBackend.provision(root)
            backend = ReefAgentBackend(root, model=ChatToolsModel(None, endpoint=endpoint, auth_method="none"),
                sessions=lambda _: session, request_policy=ModelRequestPolicy(), dispatch_control=control)
            with patch("socket.socket.connect") as connect, patch("http.client.HTTPConnection", after_connection):
                result = backend.submit(call, "Fixture.", lambda event: None, lambda *args: True)
            connect.assert_called_once()
            http.request.assert_not_called()
            self.assertEqual(result.reason, "dispatch_admission_denied", result)
            self.assertEqual(backend.inspect(call)["steps"][-1]["phase"], "not_sent")

    def test_late_settlement_remains_observable_but_cannot_validate_the_freeze(self):
        self.gate.open(self.profile)
        for case, when in (("A1", 900), ("A2", 4500)):
            self.now = when * 10**9
            op = uuid4().hex
            self.assertTrue(self.gate.offer(self.profile, self.member, case, op))
            self.gate.settle(op, "known")
        op = uuid4().hex
        self.assertTrue(self.gate.admit(self.profile, self.member, "tool", op))
        self.now = 7200 * 10**9
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertFalse(self.gate.freeze(self.profile))

    def test_same_operation_has_only_one_admission_under_contention(self):
        self.assertTrue(self.gate.open(self.profile))
        op = uuid4().hex
        with ThreadPoolExecutor(max_workers=4) as pool:
            admitted = pool.map(lambda _: self.gate.admit(self.profile, self.member, "tool", op), range(20))
            self.assertEqual(sum(admitted), 1)
        self.gate.stop()
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertFalse(self.gate.admit(self.profile, self.member, "tool", uuid4().hex))

    def test_interrupted_pair_response_stops_peer_and_cannot_be_replayed_after_reopen(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from reef.brains import BackendCall, BrainConnection, ModelRequestPolicy, ReefAgentBackend
        from reef.capabilities import Context, Session

        pair, seats = self.open_pair()
        posts, output = [], []

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            settings["attempt"].handoff()
            posts.append(json.loads(body)["reasoning"]["effort"])
            options["response_info"].update(status=200, request_id="fixture-response")
            self.now += 12_930_000_000
            raise TimeoutError("Discard this transport detail")

        transport.supports_controlled_handoff = True
        broker = CredentialBroker()
        broker.register_api("fixture", lambda: "local-fixture-only")
        model = DeepSeekResponsesModel(broker, credential_ref="fixture", reasoning_effort="low", transport=transport)
        connection = BrainConnection("pilot", 1, "fixture", "api_credentials", "fixture", "reef_agent", "1",
                                     "reef_loop", "remote", model="deepseek-flash", endpoint=model.endpoint)
        root = Path(self.enterContext(TemporaryDirectory())) / "harness"
        ReefAgentBackend.provision(root)

        def backend():
            return ReefAgentBackend(root, model=model, sessions=lambda call: Session(
                call.context, [], authorize=lambda *args: True), dispatch_control=self.gate.bind(pair),
                request_policy=ModelRequestPolicy(total_seconds=90, max_retries=0))

        def turn(member):
            op = uuid4().hex
            return BackendCall(connection, member, 1, member, op, op, context=Context(member, pair, str(uuid4())))

        def guard(*args):
            return True

        original = turn(seats["B"])
        result = backend().submit(original, "Synthetic request.", output.append, guard)
        self.assertEqual((result.state, result.reason), ("unknown", "model_stream_unconfirmed"))
        step, = backend().inspect(original)["steps"]
        observation = step["stream_observation"]
        self.assertEqual((observation["delivery"], observation["http_status"]), ("response_received", 200))
        self.assertTrue(observation["usage_unknown"])
        self.assertNotIn("Discard this", str(observation))
        peer = backend().submit(turn(seats["A"]), "Peer.", output.append, guard)
        self.assertEqual(peer.reason, "dispatch_admission_denied")
        self.assertEqual(backend().resume(original, output.append, guard).state, "unknown")
        self.assertEqual(self.gate.status()["unresolved"], 1)
        self.assertEqual(self.gate.status()["stop_reason"], "operation_unconfirmed")
        self.assertEqual((posts, output), (["low"], []))
        self.now = self.gate.schedule(pair)["freeze_ns"]
        self.assertFalse(self.gate.freeze(pair))
        self.assertFalse(self.gate.release(pair))

    def test_slow_connection_setup_cannot_carry_permission_across_cutoff(self):
        self.assertTrue(self.gate.open(self.profile))
        self.now = 7080 * 10**9 - 1
        operation = uuid4().hex
        broker = CredentialBroker()
        broker.register_api("reef-core-deepseek-api-key", lambda: "fixture-only")
        sends = []
        checks = []

        def slow_transport(*args, **options):
            checks.append(self.gate.can_dispatch(self.profile, self.member))
            self.now += 1
            self.gate.model_handoff(self.profile, self.member, "model", operation)
            sends.append(operation)

        model = DeepSeekResponsesModel(broker, reasoning_effort="low", transport=slow_transport)
        with self.assertRaises(ModelStepError) as caught:
            model.step(model="deepseek-flash", input_items=[{"role": "user", "content": "Fixture"}],
                       tools=[], guard=lambda *args: True, timeout_seconds=90)
        self.assertEqual(checks, [True])
        self.assertEqual(sends, [])
        self.assertEqual(caught.exception.delivery, "not_sent")
        self.assertFalse(caught.exception.uncertain)

    def test_pilot_policy_allows_only_preflight_retries_before_the_original_cutoff(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from reef.brains import BackendCall, BrainConnection, ChatToolsModel, ReefAgentBackend
        from reef.capabilities import Context, Session
        from tests.brains._tls_peer import TLSPeer
        from tests.brains.test_inference import ANSWER
        from tools.stage2_control import PILOT_REQUEST_POLICY

        policy = PILOT_REQUEST_POLICY
        self.assertEqual((policy.total_seconds, policy.max_retries, policy.backoff_seconds), (90, 2, 1))
        pair, seats = self.open_pair()
        schedule = self.gate.schedule(pair)
        self.now = schedule["cutoff_ns"] - 10 * 10**9

        def drop(number):
            if seat == "B":
                self.now = schedule["cutoff_ns"]
            return number == 1

        for seat in ("A", "B"):
            peer = TLSPeer(self, lambda _: ANSWER, drops=drop)
            member, operation = seats[seat], uuid4().hex
            ctx = Context(member, pair, str(uuid4()))
            conn = BrainConnection("local", 1, "fixture", "none", None, "reef_agent", "1",
                                   "reef_loop", "local", model="test/model", endpoint=peer.endpoint)
            call = BackendCall(conn, member, 1, "session", operation, operation, context=ctx)
            root = Path(self.enterContext(TemporaryDirectory())) / "harness"
            ReefAgentBackend.provision(root)
            backend = ReefAgentBackend(root, model=ChatToolsModel(None, endpoint=peer.endpoint, auth_method="none"),
                sessions=lambda _: Session(ctx, [], authorize=lambda *args: True),
                request_policy=policy, dispatch_control=self.gate.bind(pair))
            result = backend.submit(call, "Fixture.", lambda _: None, lambda *args: True)
            if seat == "A":
                self.assertEqual(result.state, "completed", result)
                self.assertEqual((len(peer.connections), len(peer.posts)), (2, 1))
            else:
                self.assertEqual(result.reason, "dispatch_admission_denied")
                self.assertEqual((len(peer.connections), peer.posts), (1, []))
            self.assertEqual(self.gate.status()["pending"], 0)
            self.assertEqual(self.gate.schedule(pair), schedule)

    def test_witnessed_model_loss_blocks_only_its_seat_and_preserves_peer_drain(self):
        pair, seats = self.open_pair()
        control = self.gate.bind(pair)
        lost, peer = uuid4().hex, uuid4().hex
        self.assertTrue(control.handoff(seats["A"], "model", lost))
        self.assertTrue(control.handoff(seats["B"], "compaction", peer))
        schedule = self.gate.schedule(pair)
        self.now = schedule["cutoff_ns"] - 1
        self.assertTrue(self.gate.isolate_response(pair, seats["A"], "model", lost,
                                                   delivery="response_received", tool_side_effects=False))
        self.assertEqual((self.gate.status()["pending"], self.gate.status()["unresolved"]), (1, 1))
        self.assertEqual(self.gate.isolated_operation(pair, seats["A"]), lost)
        self.assertIsNone(self.gate.isolated_operation(pair, seats["B"]))
        self.assertFalse(self.gate.can_dispatch(pair, seats["A"]))
        self.assertFalse(self.gate.can_submit(pair, seats["A"]))
        self.assertFalse(control.guest_send(seats["A"], None))
        self.assertTrue(control.observe_read(seats["A"], "trial-A1.json"))
        for kind in ("model", "compaction", "tool"):
            self.assertFalse(control.check(seats["A"], kind, uuid4().hex))
            self.assertFalse(self.gate.admit(pair, seats["A"], kind, uuid4().hex))
            self.assertTrue(control.check(seats["B"], kind, uuid4().hex))
        self.now += 1
        self.assertFalse(self.gate.can_dispatch(pair, seats["B"]))
        self.assertTrue(control.check(seats["B"], "compaction", peer))
        self.assertTrue(control.observe(peer, "known"))
        self.assertFalse(self.gate.status()["stopped"])
        self.assertEqual(self.gate.schedule(pair), schedule)
        self.assertFalse(self.gate.settle(lost, "known"))
        self.assertEqual(self.gate.isolated_operation(pair, seats["A"]), lost)
        self.assertTrue(self.gate.status()["stopped"])

    def test_isolated_seat_slots_are_witnessed_without_offers_or_a_replacement_owner(self):
        pair, seats = self.open_pair()
        original = uuid4().hex
        self.gate.model_handoff(pair, seats["A"], "compaction", original)
        self.assertTrue(self.gate.isolate_response(pair, seats["A"], "compaction", original,
                                                   delivery="possibly_sent", tool_side_effects=False))
        clock = self.gate.schedule(pair)
        self.assertFalse(self.gate.withhold_offer(pair, seats["A"], "A1", original))
        for number, when in enumerate(clock["offers_ns"], 1):
            self.now = when
            a, b = f"A{number}", f"B{number}"
            self.assertFalse(self.gate.withhold_offer(pair, seats["B"], b, original))
            self.assertFalse(self.gate.withhold_offer(pair, seats["A"], a, uuid4().hex))
            self.assertFalse(self.gate.offer(pair, seats["A"], a, uuid4().hex))
            self.assertTrue(self.gate.withhold_offer(pair, seats["A"], a, original))
            self.assertFalse(self.gate.withhold_offer(pair, seats["A"], a, original))
            op = uuid4().hex
            self.assertTrue(self.gate.offer(pair, seats["B"], b, op))
            self.assertTrue(self.gate.settle(op, "known"))
        self.now = clock["freeze_ns"]
        self.assertFalse(self.gate.freeze(pair))
        self.assertTrue(self.gate.freeze(pair, observational=True))
        self.assertFalse(self.gate.release(pair))
        self.assertTrue(self.gate.release(pair, observational=True))
        final, members = self.profiles[2]
        self.now = 16200 * 10**9
        self.assertTrue(self.gate.open(final))
        self.assertTrue(self.gate.can_dispatch(final, members["B"]))
        self.assertFalse(self.gate.admit(final, members["B"], "model", original))
        self.assertEqual(self.gate.isolated_operation(pair, seats["A"]), original)
        self.assertEqual(self.gate.status()["unresolved"], 1)

    def test_unmatched_or_unsafe_observations_cannot_use_member_isolation(self):
        for variant in ("tool", "no_handoff", "different_member", "wrong_profile", "unsent", "another_effect",
                        "pending_offer", "uncertain_tools", "at_freeze", "operator_stop", "duplicate"):
            with self.subTest(variant=variant):
                self.now = 0
                gate = PilotGate(self.profiles, clock=lambda: self.now)
                self.assertTrue(gate.open(self.profile))
                op = uuid4().hex
                kind = "tool" if variant == "tool" else "model"
                if variant == "no_handoff":
                    self.assertTrue(gate.admit(self.profile, self.member, "model", op))
                else:
                    self.assertTrue(gate.bind(self.profile).handoff(self.member, kind, op))
                if variant == "another_effect":
                    self.assertTrue(gate.admit(self.profile, self.member, "tool", uuid4().hex))
                if variant == "pending_offer":
                    self.now = 900 * 10**9
                    self.assertTrue(gate.offer(self.profile, self.member, "A1", uuid4().hex))
                if variant == "at_freeze":
                    self.now = 7200 * 10**9
                if variant == "operator_stop":
                    gate.stop()
                if variant == "duplicate":
                    self.assertTrue(gate.isolate_response(self.profile, self.member, kind, op,
                                                          delivery="response_received", tool_side_effects=False))
                profile = self.profiles[-1][0] if variant == "wrong_profile" else self.profile
                member = uuid4().hex if variant == "different_member" else self.member
                self.assertFalse(gate.isolate_response(profile, member, kind, op,
                    delivery="not_sent" if variant == "unsent" else "response_received",
                    tool_side_effects=None if variant == "uncertain_tools" else False))
                self.assertTrue(gate.status()["stopped"])
                self.assertEqual(gate.status()["isolated"], int(variant == "duplicate"))
                self.assertFalse(gate.can_dispatch(self.profile, self.member))
