"""Produce offline, synthetic public bridge replies for desktop contract tests."""

import json

from tests.core.test_service_lifecycle import CoreServiceLifecycleTests, _ScriptedDecisionModel
from tests.core.test_service_accounts import ServiceAccountTests
from tests.core.test_sign_in import _Access
from tools.reef_desktop_bridge import DesktopBridge


def receipts():
    test = CoreServiceLifecycleTests()
    test.setUp()
    try:
        model = _ScriptedDecisionModel()
        root, core = test.make_core(decision_model=model)
        access = _Access()
        begin = access.begin_login
        access.begin_login = lambda **_: begin()
        core._copilot_python = "test-only"
        account = core.register_account("Device", test.op(), provider="GitHub-Copilot")["result"]["account"]["account_id"]
        original_access = core.account_access
        core.account_access = lambda route: access if route == account else original_access(route)
        cases = []
        with test.serving(core) as (_, client):
            bridge = DesktopBridge(root, client_factory=lambda *_: client)
            call = bridge.dispatch_one
            initial = call("snapshot_bundle", {})["result"]
            human = initial["current_human"]["human_id"]

            def send(name, kind, target, lookup="lookup", **args):
                op = test.op()
                sent = call(name, {"operation_id": op, **args})
                draft = {"operationId": op, "targetId": target, "kind": kind, "action": name}
                if name == "lifecycle_control":
                    draft["controlAction"] = args["action"]
                if name == "login_cancel":
                    draft["recoveryTarget"] = args["target_operation_id"]
                cases.append({"draft": draft, "sent": sent, "lookup": lookup})
                return sent["result"]

            attempt = test.op()
            started = call("login_start", {"account_id": account, "operation_id": attempt, "allow_plaintext": True})
            test.assertEqual(started["status"], "known")
            ServiceAccountTests().wait(client, "login_status", attempt, "waiting")
            cancelled = send("login_cancel", "account", account, target_operation_id=attempt)
            test.assertEqual(cancelled["state"], "cancelled")
            test.assertEqual(len(access.attempts), 1)
            for index in range(2):
                request = test.op()
                submitted = call("birth_submit", {"request_id": request, "intent": "create_member",
                                                    "display_name": f"Example {index}"})
                test.assertEqual(submitted["status"], "known")
            send("birth_reorder", "decision", request, request_id=request)
            send("birth_precheck", "decision", request, request_id=request)
            send("collaboration_publish", "collaboration", human, "collaboration_lookup", decision="publish")
            group = send("group_create", "group", "new", "conversation_lookup", title="Example")["conversation_id"]
            send("group_manage", "group", group, "conversation_lookup", conversation_id=group,
                 expected_version=1, command="rename", title="Updated")
            send("group_manage", "group", group, "conversation_lookup", conversation_id=group,
                 expected_version=1, command="rename", title="Stale")
            member = send("birth_approve", "decision", request, request_id=request)["member_id"]
            for action in ("suspend", "emergency_stop"):
                send("lifecycle_control", "decision", member, action=action, member_id=member,
                     reason="Member requested a pause", scope="member_execution", expires_at_ns=test.now+60_000_000_000)
            model.choose = lambda purpose, projection, candidates: (
                "defer" if purpose in {"termination_recheck", "birth_precheck"} else candidates[0]["id"])
            stage = send("termination_stage_a", "decision", member, member_id=member, intent="terminate")
            send("termination_stage_b", "decision", member, member_id=member, intent="terminate",
                 stage_a_id=stage["stage_a_id"])
            pending = test.op()
            call("birth_submit", {"request_id": pending, "intent": "create_member", "display_name": "Deferred"})
            send("birth_approve", "decision", pending, request_id=pending)
        _, reopened = test.make_core(decision_model=_ScriptedDecisionModel())
        with test.serving(reopened) as (_, client):
            call = DesktopBridge(root, client_factory=lambda *_: client).dispatch_one
            for case in cases:
                case["checked"] = call(case["lookup"], {"operation_id": case["draft"]["operationId"]})
            detail = call("group_read", {"conversation_id": group})["result"]
            return {"human": human, "cases": cases, "group": detail,
                    "controls": call("lifecycle_status", {"member_id": member})["result"]["controls"],
                    "snapshot": call("snapshot_bundle", {})["result"]}
    finally:
        test.doCleanups()


if __name__ == "__main__":
    print(json.dumps(receipts()))
