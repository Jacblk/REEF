"""Verify the original KVM boots, identity workers and dispatch under a pinned native binding."""

from hashlib import sha256
from uuid import UUID, uuid5

import verification.task_lifecycle.verify_opportunity_proof as opportunity
import verification.task_lifecycle.verify_native_terminal as terminal
from verification.task_lifecycle.verify_controller_proof import _boot_time, _guest_frames, _identifier, _worker_response
from verification.task_lifecycle.verify_task_proof import _path, _rows, canonical, decoded, digest, load, reference, require


def read(root, path):
    return load(_path(root, path))


def state(policy, label, events):
    return {"state": label, "adopted": True, "policy_sha256": digest(policy),
            **{kind: events.get(kind) for kind in opportunity.KINDS}}


def endpoint_worker_argv(root):
    rule_argv = opportunity.lines(root, "independent-rule-workers.jsonl")[0]["argv"]
    return [*rule_argv[:3], rule_argv[3].removesuffix("task_rules.py") + "task_endpoint.py", "worker"]


def verify_dispatch(root, manifest, case, policy, events, receipt, handoff, boots):
    argv = endpoint_worker_argv(root)
    control = read(root, "handoff/control.json")
    replay = read(root, "handoff/replay.json")
    incoming, outgoing = (read(root, "handoff/" + phase + ".json") for phase in ("receive", "dispatch"))
    queued = {kind: events[kind] for kind in ("adoption", "queue")}
    before = state(policy, "queued", queued)
    after = before
    claim = {"status": "known", "reason": None, "result": {"claim": events.get("claim")}}
    launch = {"status": "unknown", "result": None, "reason": "launch_already_reserved"}
    since, until = control["before"], control["after"]
    require(handoff["kill"]["exited_ns"] <= since["monotonic_ns"] <= until["monotonic_ns"]
            <= handoff["successor"]["monotonic_ns"] and since["time_ns"] <= until["time_ns"],
            "Policy control was outside the coordinator outage")
    if case == "revoked":
        revoke = events["revocation"]
        after = state(policy, "revoked", {**queued, "revocation": revoke})
        require(revoke["uid"] == policy["identities"]["B"] and revoke["operation_id"] == policy["revoke_operation"]
                and since["time_ns"] <= revoke["revoked_ns"] <= until["time_ns"]
                and control["revocation"] == opportunity.known({"receipt": revoke},
                    reference(manifest["scope"], "opportunities", policy["revoke_operation"])),
                "Policy was not revoked by the adopted B identity during the outage")
    else:
        require(control["revocation"] is None, "Unexpected revocation")
    if case == "expired":
        end_wall = policy["expires_ns"]
        end_mono = since["monotonic_ns"] + end_wall - since["time_ns"]
        require(since["time_ns"] < end_wall <= until["time_ns"]
                and since["monotonic_ns"] < end_mono <= until["monotonic_ns"],
                "Original wake policy did not expire during the outage on both clocks")
        after = state(policy, "expired", queued)
    if case != "valid":
        claim = {"status": "rejected", "result": None,
                 "reason": "policy_revoked" if case == "revoked" else "policy_expired"}
        launch = None
    launch_request = ({"unit": events["claim"]["unit"], "operation_id": policy["launch_operation"],
                       "claim_operation": policy["claim_operation"]} if case == "valid" else None)
    require(control["case"] == case and control["state_before"] == before and control["state_after"] == after
            and outgoing["launch_request"] == launch_request
            and incoming["queue"] == events["queue"] and outgoing["claim"] == claim,
            "Observed queue, policy or dispatch result differs from the durable events")
    original = _worker_response(receipt, "A", manifest["scope"])
    require(incoming["receipt"] == outgoing["receipt"] == receipt and incoming["lookup"] == outgoing["lookup"] == original
            and _boot_time(root, 1, "released_original_b") <= receipt["queued_ns"] <= incoming["time_ns"]
            <= since["time_ns"] <= until["time_ns"] <= outgoing["time_ns"],
            "Original receipt was not recovered in the stopped interval")
    label = "completed" if case == "valid" else after["state"]
    final = state(policy, label, events)
    require(replay["before"] == replay["after"] == final and replay["claim"] == claim and replay["launch"] == launch
            and replay["starts"] == len(boots) and outgoing["time_ns"] <= replay["started_ns"] <= replay["finished_ns"]
            and handoff["completed_ns"] <= replay["started_monotonic_ns"] <= replay["finished_monotonic_ns"],
            "Replay changed durable wake effects or lost its original refusal")
    for phase, role, summary in (("receive", "receiver", incoming), ("dispatch", "successor", outgoing)):
        pid = handoff[role]["pid"]
        lo, hi = ((0, handoff["receiver"]["monotonic_ns"]) if phase == "receive" else
                  (handoff["dispatch_released_ns"], handoff["completed_ns"]))
        require(summary["pid"] == pid and summary["phase"] == phase and summary["case"] == case
                and lo <= summary["monotonic_ns"] <= hi, "Wrong coordinator generation for the original operation")
        prefix = "handoff/" + phase
        workers = opportunity.lines(root, prefix + "-workers.jsonl")
        transports = opportunity.lines(root, prefix + "-transport.jsonl")
        observations = opportunity.lines(root, prefix + "-observations.jsonl")
        expected_modes = ["a_worker", "messaging"] if phase == "receive" else ["messaging"]
        require([w["request"]["mode"] for w in workers] == expected_modes and observations and
                all(row["coordinator_pid"] == pid and row["phase"] == phase
                    for row in workers + transports + observations), "Worker records cross the fault boundary")
        for worker in workers:
            request = worker["request"]
            require(worker["role"] == "A" and worker["argv"] == argv
                    and terminal.worker_observation(worker, manifest["identities"]["A"]) == original
                    and request["context"]["principal"] == "A" and request["context"]["scope"] == manifest["scope"]
                    and request["socket"] == "/run/reef-task-" + manifest["run_id"] + "/handoff-inbox.sock",
                    "Native sender is not bound to the original queue endpoint")
        require(workers[-1]["request"]["request"] == {"method": "lookup", "operation": original["operation"]},
                "Fresh A worker did not perform original-operation lookup")
        if phase == "receive":
            require(_boot_time(root, 1, "released_original_b") <= workers[0]["started_ns"]
                    <= receipt["queued_ns"] <= workers[0]["finished_ns"] <= workers[-1]["started_ns"],
                    "A's original delivery preceded guest release or followed its lookup")
        else:
            require(until["time_ns"] <= workers[0]["started_ns"], "Successor lookup preceded the controlled outage")
            if case == "valid":
                acquired, reserved = events["claim"], events["launch"]
                require(handoff["dispatch_released_ns"] <= acquired["claimed_monotonic_ns"]
                        <= outgoing["monotonic_ns"] <= handoff["completed_ns"] <= reserved["reserved_monotonic_ns"]
                        and workers[-1]["finished_ns"] <= acquired["claimed_ns"] <= outgoing["time_ns"]
                        <= reserved["reserved_ns"], "Claim or actual launch preceded the successor's original receipt lookup")
        opportunity.transport(root, manifest, prefix + "-transport.jsonl", workers, policy=False)
        for row in observations:
            check_stopped(row, manifest, boots[:1])
            require(row["label"] == phase and lo <= row["monotonic_ns"] <= summary["monotonic_ns"],
                    "Current admission observation came from the wrong process phase")
    return replay


def check_stopped(row, manifest, released):
    processes = row["processes"]
    require(row["event"] == "observation" and row["observation"] == {
                "reef_boot": manifest["scope"].split(":")[1], "source_sha256": manifest["source_sha256"],
                "stopped": True, "resources_available": True}
            and processes["user_processes_examined"] > 0
            and not any(processes[k] for k in ("qemu_matches", "b_processes", "b_kvm_descriptors"))
            and set(row["units"]) == {b["start"]["unit"] for b in released}
            and all(u["uid"] == manifest["identities"]["Core"]["uid"] and u["groups"] == []
                    and u["properties"]["LoadState"] == "not-found" and u["cgroup_present"] is False
                    for u in row["units"].values())
            and row["available_memory_bytes"] >= 1536 << 20 and row["available_disk_bytes"] >= 100 << 20,
            "A stopped or resource observation contradicts the unit or process evidence")


def denied_guest(root, manifest, boots, policy, events, binding):
    calls = opportunity.lines(root, "events.jsonl")
    require([row["sequence"] for row in calls] == [1, 2, 3, 4]
            and all(row["visit"] == 1 and row["principal"] == "B" and row["kind"] == "session"
                    and row["guest_boot"] == boots[0]["guest_boot"] for row in calls),
            "Denied case contains activity outside the single adopting guest")
    opportunity.policy_calls(root, manifest, calls, policy, events)
    _guest_frames(root, manifest, boots, calls, None)
    head = digest({"format": "reef-task-ledger-v1", "binding": binding})
    meta, = _rows(root, "memory/task.sqlite", "SELECT binding,version,head FROM meta")
    scope, = _rows(root, "wakeup.sqlite", "SELECT run_id,reef_boot FROM scope")
    initial = {"binding": binding, "task_id": manifest["task_id"], "version": 0,
               "head_sha256": head, "state": "received", "decision": None, "intents": {}, "observations": [],
               "candidate": None, "result": None, "delivery": None, "acknowledgement": None, "checkpoint": None,
               "history": []}
    require(decoded(meta["binding"]) == binding and meta["version"] == 0 and meta["head"] == head
            and read(root, "completion-readback.json") == initial
            and not _rows(root, "memory/task.sqlite", "SELECT version FROM events")
            and scope == {"run_id": policy["run_id"], "reef_boot": policy["reef_boot"]}
            and not _rows(root, "wakeup.sqlite", "SELECT * FROM windows")
            and not any(name.startswith("cognition/") for name in manifest["members"])
            and not (root / "memory/task.sqlite.paused").exists(),
            "A refused wake changed the original private state, windows, or provider records")


def guest_workers(root, manifest, boots, case, events, binding, replay):
    ids = manifest["identities"]
    calls = opportunity.lines(root, "events.jsonl")
    workers = opportunity.lines(root, "workers.jsonl")
    message, policy, memory, denials = [], [], [], []
    base_socket = "/run/reef-task-" + manifest["run_id"] + "/"
    argv = endpoint_worker_argv(root)
    anchor = {k: binding[k] for k in ("principal", "task_id", "scope", "owner_uid", "owner_gid")}
    anchor["binding_sha256"] = digest(binding)
    for row in workers:
        role, req = row["role"], row["request"]
        result = terminal.worker_observation(row, ids[role])
        context = req["context"]
        require(row["argv"] == argv and context["principal"] == "B" and context["scope"] == manifest["scope"]
                and str(UUID(context["guest_boot"])) == context["guest_boot"], "Native worker scope differs")
        if req["mode"] == "memory":
            require(req["anchor"] == anchor, "Native private worker anchor differs")
            if role == "B":
                memory.append(row)
            else:
                require(result == {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None},
                        "Foreign private reader was not refused")
                denials.append(row)
        else:
            require(req["mode"] == "messaging" and req["socket"] in (
                base_socket + "messages.sock", base_socket + "opportunities.sock"), "Unexpected native worker effect")
            (policy if req["socket"].endswith("/opportunities.sock") else message).append(row)
    require([row["role"] for row in denials] == ["A", "Core"] and len({row["request"]["database"] for row in memory + denials}) == 1,
            "Private owner and denial observations differ from the same task store")
    def matches(row, request, response):
        return (row["request"]["request"] == {k: v for k, v in request.items() if k != "capability"}
                and row["reply"] == response)
    for number, boot in enumerate(boots, 1):
        guest_calls = [row for row in calls if row["visit"] == number and row["request"].get("capability")
                       in ("opportunities", "messaging", "memory")]
        scoped_workers = [row for row in workers if row["role"] == "B"
                          and row["request"]["context"]["guest_boot"] == boot["guest_boot"]]
        require(len(scoped_workers) == len(guest_calls) and all(matches(row, call["request"], call["response"])
                and _boot_time(root, number, "authenticated_guest") <= row["started_ns"] <= row["finished_ns"]
                <= _boot_time(root, number, "released_original_b") for row, call in zip(scoped_workers, guest_calls)),
                "Raw guest Session calls do not match actual B worker replies")
    require(len(policy) == (4 if case == "revoked" else 3)
            and all(row["role"] == "B" for row in policy), "Unexpected native policy access")
    if case == "revoked":
        control = read(root, "handoff/control.json")
        revoke = events["revocation"]
        command = opportunity.execute("opportunities", "revoke", {"expected_policy_sha256": manifest["policy_sha256"]},
                                      revoke["operation_id"])
        require(matches(policy[-1], command, control["revocation"])
                and control["before"]["time_ns"] <= policy[-1]["started_ns"] <= revoke["revoked_ns"]
                <= policy[-1]["finished_ns"] <= control["after"]["time_ns"],
                "The adopted B identity did not revoke during coordinator replacement")
    require([r["role"] for r in message] == (["Core", "B"] if case == "valid" else ["Core"])
            and message[0]["reply"] == {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None},
            "Native message read or foreign denial differs")
    opportunity.transport(root, manifest, "opportunity-transport.jsonl", policy, policy=True)
    opportunity.transport(root, manifest, "message-transport.jsonl", message, policy=False)
    final = read(root, "completion-readback.json")
    read_request = opportunity.execute("memory", "read", {"task_id": manifest["task_id"]})
    require(len(memory) == (9 if case == "valid" else 2)
            and memory[0]["request"]["request"] == {k: v for k, v in read_request.items() if k != "capability"}
            and memory[0]["reply"]["result"]["task"]["state"] == "received"
            and memory[0]["finished_ns"] <= _boot_time(root, 1, "authenticated_guest")
            and matches(memory[-1], read_request, opportunity.known({"task": final}))
            and memory[-1]["started_ns"] >= _boot_time(root, len(boots), "released_original_b"),
            "Native original or final private read differs")
    if case == "valid":
        for row, key in zip(memory[-4:-1], ("lookup", "replay", "read")):
            require(row["request"]["context"] == replay["context"] and matches(row, replay[key]["request"], replay[key]["response"])
                    and replay["started_ns"] <= row["started_ns"] <= row["finished_ns"] <= replay["finished_ns"],
                    "Terminal replay lacks a matching B identity worker")
    else:
        require(replay["finished_ns"] <= memory[-1]["started_ns"] <= memory[-1]["finished_ns"]
                <= read(root, "quiet-observation.json")["started_ns"],
                "Suppressed task readback fell outside the stopped interval")


def verify_native(root, manifest, pin, case, policy, events, receipt, handoff):
    approved = opportunity.approved_binding(root, manifest, pin, handoff_case=case)
    expected = "declined" if case == "valid" else "received"
    starts = approved["limits"]["starts"]
    expiry = approved["not_before_ns"] + 70 * opportunity.SECOND if case == "expired" else approved["expires_ns"]
    require(manifest["mode"] == "habitat" and manifest["provider_mode"] == "none"
            and manifest["expected_state"] == expected and approved["rule_document"]["rule"]["task_choice"] == "decline"
            and policy == opportunity.independent_policy(root, manifest, approved, policy_expiry_ns=expiry)
            and (case != "expired" or expiry < approved["expires_ns"])
            and policy["delay_seconds"] == 5 and policy["width_seconds"] == 180
            and manifest["controller_sha256"] == sha256(_path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest()
            and all(name in approved["source_files"] for name in
                    ("experiments/task_lifecycle/task_live_opportunity_handoff.py",
                     "experiments/task_lifecycle/opportunity_handoff.py",
                     "verification/task_lifecycle/verify_opportunity_handoff_native.py")),
            "Native handoff source, wake limits or decision profile differs")
    names = {"request", "cognition", "result", "acknowledgement", "visit-2", "visit-3", "bootstrap"}
    ids = [manifest["run_id"], manifest["task_id"], *manifest["operations"].values()]
    require(set(manifest["operations"]) == names and len(set(ids)) == len(ids) and all(_identifier(v) for v in ids)
            and all(value == uuid5(UUID(manifest["task_id"]), "reef-task-v1:" + key).hex
                    for key, value in manifest["operations"].items() if key != "bootstrap")
            and all(policy[key + "_operation"] == uuid5(UUID(manifest["task_id"]), "reef-task-v1:opportunity:" + key).hex
                    for key in ("arm", "revoke", "claim", "launch")), "Native operation identities differ")
    document = read(root, "independent-rule.json")
    rule = terminal.independent_rule(document, {"run_id": manifest["run_id"], "task_id": manifest["task_id"],
        "scope": manifest["scope"], "rule_ref": approved["rule_ref"]})
    require(document == approved["rule_document"] and rule["rule_sha256"] == manifest["rule_sha256"],
            "Native independent rule differs")
    boots = read(root, "boots.json")
    require(len(boots) == starts and len({b["guest_boot"] for b in boots}) == starts
            and sorted(p.name for p in root.glob("boot-*")) == ["boot-" + str(n + 1) for n in range(starts)],
            "Unexpected guest or extra Habitat directory")
    for number, boot in enumerate(boots, 1):
        require(boot["visit"] == number and boot["principal"] == "B" and str(UUID(boot["guest_boot"])) == boot["guest_boot"]
                and boot["guest_boot"] != approved["reef_boot"] and boot["outcome"] == {
                    "state": "resting" if number == 1 else expected, "reason": None, "next_opportunity": None},
                "Original guest binding or outcome differs")
        opportunity.habitat_guest(root, manifest, approved, boot, authority="bootstrap" if number == 1 else "wakeup",
            operation=manifest["operations"]["bootstrap"] if number == 1 else policy["claim_operation"])
    require(events["adoption"]["guest_boot"] == boots[0]["guest_boot"]
            and _boot_time(root, 1, "authenticated_guest") <= events["adoption"]["adopted_ns"]
            <= _boot_time(root, 1, "released_original_b"), "Original B did not adopt the policy before release")
    opportunity.bootstrap(root, manifest, approved, boots)
    opportunity.independent_rule_workers(root, manifest, approved, document, boots)
    dispatch_replay = verify_dispatch(root, manifest, case, policy, events, receipt, handoff, boots)
    replay = dispatch_replay
    binding = read(root, "memory/binding.json")
    terminal.native_store_bindings(root, manifest, approved, binding)
    if case == "valid":
        _, history, _, recovered, _ = opportunity.functional(root, manifest, boots, document, policy, events)
        require(events["completion"]["guest_boot"] == boots[1]["guest_boot"]
                and events["completion"]["invocation"] == boots[1]["start"]["invocation"]
                and events["launch"]["unit"] == boots[1]["start"]["unit"],
                "Second guest does not own the claimed launch and completed decision")
        replay = terminal.replay(root, manifest, boots[1], history, recovered, expected_starts=starts)
        require(dispatch_replay["finished_monotonic_ns"] <= replay["started_monotonic_ns"],
                "Terminal reconstruction preceded wake replay")
    else:
        denied_guest(root, manifest, boots, policy, events, binding)
    guest_workers(root, manifest, boots, case, events, binding, replay)
    opportunity.execution_watch(root, manifest, approved, boots, replay, events)
    admission, quiet = read(root, "admission.json"), read(root, "quiet-observation.json")
    require(approved["not_before_ns"] <= admission["observed_ns"] <= _boot_time(root, 1, "authenticated_guest")
            and replay["finished_ns"] <= quiet["started_ns"] <= quiet["finished_ns"] < approved["expires_ns"]
            and quiet["finished_ns"] - admission["observed_ns"] <= approved["limits"]["wall_seconds"] * opportunity.SECOND,
            "Native observation exceeded the original authority or deadline")
    terminal.preservation(root, manifest, approved)
    require(read(root, "summary.json") == {"verdict": "observations_complete", "state": expected,
            "next_opportunity": None, "reason": None, "starts": starts, "replayed": False},
            "Native driver summary differs from the original effects")
