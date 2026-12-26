"""Stage 1B acceptance through Core, with offline devices and the production auditor."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from dataclasses import asdict
from functools import partial
from hashlib import file_digest, sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired
from reef.core import CoreService, GuestChannel
from reef.core._impl import measurements
from reef.core._impl.member_birth import member_birth_operation
from tests.core import test_autonomous_service
from tests.core import test_runtime as fixtures
from tests.core.test_birth_requests import ScriptedDecisionBackend
from tests.core.test_member_habitat import command
from tests.habitats._offline_qmp import OfflineQmpDriver
from tests.verification.ecosystem._archive import write_archive

AUDITOR = Path(__file__).resolve().parents[2] / "verification/ecosystem/verify_ecosystem_proof.py"
BOOT_FAULT_OFFSET = 4096


def action(member, signature, receipt):
    return {"kind": "action", "member_id": member, "signature_sha256": sha256(signature.encode()).hexdigest(),
            "status": receipt["status"], "count": 1}


def birth_request():
    return command("submit", request_id=uuid4().hex, intent="create_member", display_name="Oak",
                   vcpus=1, memory_mb=128, disk_mb=32, model="fixture-model", reasoning_effort="max")


def habitat(incident, view, *, kills=None, free=None):
    return {"kind": "habitat", "incident_id": incident, "member_id": view["member_id"],
            "state": "io-error" if view["io_error"] else view["state"],
            "oom_kill_delta": kills, "disk_free_bytes": free}


def guest_unit(root, vm, kills):
    unit = f"user.slice/user-1000.slice/user@1000.service/app.slice/reef-guest-{vm.start_id}.service"
    pid = root / "proc" / str(vm.pid) / "cgroup"
    events = root / "cgroup" / unit / "memory.events"
    for path in (pid, events):
        directory = root
        for part in path.parent.relative_to(root).parts:
            directory /= part
            directory.mkdir(mode=0o700, exist_ok=True)
        path.touch(mode=0o600, exist_ok=False)
    pid.write_text(f"0::/{unit}\n", encoding="ascii")
    events.write_text(f"oom {kills + 1}\noom_kill {kills}\n", encoding="ascii")
    return events


class BootSerial(GuestChannel):
    """The fixture disk carries a boot fault in place of a kernel and serial service."""

    def __init__(self, path, *, disk, services, **options):
        super().__init__(path, **options)
        self.guest = services[self.principal]
        with disk.open("rb") as stream:
            stream.seek(BOOT_FAULT_OFFSET)
            self.fault = stream.read(16).rstrip(b"\0")

    def request(self, method, *, context=None, **arguments):
        if not self.verify():
            raise PermissionError("Unconfirmed fixture guest")
        if self.fault == b"bad-kernel":
            raise TimeoutError("Kernel failed before serial startup")
        frame = {"request_id": uuid4().hex, "method": method, **arguments}
        if context is not None:
            frame["context"] = asdict(context)
        reply = self.guest.handle(frame)
        if method == "hello":
            # The offline dispatcher runs under the test UID in a temporary directory.
            reply["result"].update(service_uid=0, workspace="/state/workspace")
            if self.fault == b"old-serial":
                reply["result"]["protocol"] = "reef-guest-tools-v1"
        return reply


class Stage1FaultInjectionTests(unittest.TestCase):
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    wait_for = test_autonomous_service.AutonomousServiceTests.wait_for

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        # Let the command builder pin an inert executable. Only the process fixture runs.
        (self.folder / "qemu-system-x86_64").touch(mode=0o700, exist_ok=False)
        self.enterContext(patch.dict(os.environ, PATH=str(self.folder)))
        self.driver = OfflineQmpDriver(self.driver)
        self.core = self.reopen()

    def audit(self, events):
        archive = self.folder / "archive"
        archive.mkdir(mode=0o700)
        write_archive(archive, events)
        run = subprocess.run([sys.executable, "-I", "-B", str(AUDITOR), str(archive)], cwd=self.folder,
                             check=False, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        report = json.loads(run.stdout)
        self.assertEqual((report["mode"], report["status"]), ("production", "pass"))
        return report

    def test_member_timeout_keeps_power_until_a_fresh_forced_stop(self):
        member = self.member()
        session = self.core.workspace(member)
        request = command("stop")
        timeout = session.execute("habitat", request)
        self.assertEqual(timeout["status"], "known", timeout)
        self.assertEqual(timeout["result"]["operation_state"], "failed")
        self.assertEqual(timeout["result"]["reason"], "graceful_stop_timed_out")
        self.assertEqual(timeout["result"]["habitat"]["state"], "running")
        self.assertEqual(session.lookup(timeout["operation"]), timeout)
        self.assertEqual(self.driver.controls, [(member, "system_powerdown")])

        forced = session.execute("habitat", command("stop", force=True))
        self.assertEqual(forced["result"]["operation_state"], "completed", forced)
        self.assertEqual(forced["result"]["habitat"]["state"], "stopped")
        self.assertEqual(self.driver.controls, [
            (member, "system_powerdown"), (member, "system_powerdown"), (member, "quit")])
        report = self.audit([
            action(member, "habitat.stop", timeout),
            habitat(timeout["operation"]["operation_id"], timeout["result"]["habitat"]),
            action(member, "habitat.stop force=true", forced),
            habitat(forced["operation"]["operation_id"], forced["result"]["habitat"]),
        ])
        self.assertEqual(report["metrics"]["actions"], 2)
        self.assertEqual(report["metrics"]["repeat_actions"], 0)

    def test_host_pressure_escalates_only_the_authorized_guest_to_quit(self):
        target, sibling = self.member("Fern"), self.member("Oak")
        memory_mb = 32
        observations = []

        def sample(root):
            # The service's background poll may deliver the second low sample first.
            observations.append((self.core.resource_snapshot()["admission_frozen"], tuple(self.driver.controls)))
            return {"observed_at_ns": time.time_ns(), "memory": {"available_bytes": memory_mb * 1024**2},
                    "storage": {"available_bytes": 512 * 1024**2}}

        with CoreService(self.core, pressure_sample=sample, pressure_stop_members=[target]) as service:
            pressure = service.poll_host_pressure()
            self.assertEqual(observations[:2], [(False, ()), (True, ())])
            control, = self.core.decision_status(target)["result"]["controls"]
            self.assertEqual((control["situation"], control["action"]),
                             ("host_collapse_resource_use", "emergency_stop"))
            self.assertEqual(self.driver.controls, [(target, "system_powerdown"), (target, "quit")])
            views = [self.core.habitats.allocation(self.core.context, m).public() for m in (target, sibling)]
            self.assertEqual([vm["state"] for vm in views], ["stopped", "running"])
            self.assertEqual([vm["start_id"] for vm in views], [vm.start_id for vm in self.driver.launches])
            memory_mb = 512
            service.poll_host_pressure()
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])

        incident = views[0]["start_id"]
        report = self.audit([habitat(incident, vm, free=pressure["storage_available_bytes"]) for vm in views])
        self.assertEqual(report["metrics"]["single_member_faults_contained"], 0)

    def test_enospc_requires_reclaimed_space_and_explicit_resume_on_the_same_vm(self):
        member = self.member(start=False)
        for verb, fields in (("allocate", {}), ("configure", {"append_disk_mb": 32}), ("start", {})):
            result = self.core.execute("habitats", verb, {"member_id": member, **fields}, uuid4().hex)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
        vm, = self.driver.launches
        argv = self.driver.launch_commands[vm.start_id]
        drives = [argv[i + 1].split(",") for i, flag in enumerate(argv) if flag == "-drive"]
        self.assertEqual(len(drives), 2)
        for drive in drives:
            self.assertIn("werror=enospc", drive)

        self.driver.inject_state(vm, "io-error")
        session = self.core.workspace(member)
        paused = session.execute("habitat", command("read"))["result"]["habitat"]
        self.assertEqual((paused["state"], paused["io_error"]), ("unknown", True))
        disk = SimpleNamespace(total=100 * 1024**3, free=5 * 1024**3)
        with patch("shutil.disk_usage", return_value=disk):
            full = self.core.habitat_capacity()["storage"]["filesystem_free_bytes"]
            refused = session.execute("habitat", command("resume"))
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], "habitat_storage_threshold_exceeded", refused)
            self.assertIsNone(refused["result"])
            disk.free = 40 * 1024**3
            reclaimed = self.core.habitat_capacity()["storage"]["filesystem_free_bytes"]
            self.assertTrue(session.execute("habitat", command("read"))["result"]["habitat"]["io_error"])
            self.assertEqual(self.driver.controls, [])
            resume = command("resume")
            resumed = session.execute("habitat", resume)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        running = resumed["result"]["habitat"]
        self.assertEqual((running["state"], running["io_error"]), ("running", False))
        self.assertEqual(session.execute("habitat", resume), resumed)
        self.assertEqual(self.driver.controls, [(member, "cont")])
        self.assertEqual(self.core.habitats.allocation(self.core.context, member).start_id, vm.start_id)
        report = self.audit([
            habitat(vm.start_id, paused, free=full),
            action(member, "habitat.resume", refused),
            action(member, "habitat.resume", resumed),
            habitat(resume["operation_id"], running, free=reclaimed),
        ])
        self.assertEqual(report["metrics"]["refusals"], 1)
        self.assertEqual(report["metrics"]["unconfirmed_containment"], 1)

    def test_oom_kill_follows_the_exited_unit_and_spares_the_live_sibling(self):
        victim, sibling = self.member("Fern"), self.member("Oak")
        peer = self.core.workspace(sibling)
        note = command("write", path="marker", content="still here")
        self.assertEqual(peer.execute("workspace", note)["status"], "known")
        vms = [self.core.habitats.allocation(self.core.context, m) for m in (victim, sibling)]
        proc, cgroup = self.folder / "proc", self.folder / "cgroup"
        reader = partial(measurements.observe_guest_cgroup, proc_root=proc, cgroup_root=cgroup, uid=1000)
        self.enterContext(patch.object(measurements, "observe_guest_cgroup", reader))
        files = [guest_unit(self.folder, vm, kills) for vm, kills in zip(vms, (2, 7), strict=True)]

        def counts():
            return [self.core.habitat_telemetry(vm.member_id)["oom_kill_count"] for vm in vms]

        before = counts()
        self.assertEqual(before, [2, 7])
        self.driver.inject_state(vms[0], "stopped")
        files[0].write_text("oom 4\noom_kill 3\n", encoding="ascii")
        # The old PID now belongs to a different cgroup. Only the start ID is safe.
        previous = proc / str(vms[0].pid) / "cgroup"
        previous.write_bytes((proc / str(vms[1].pid) / "cgroup").read_bytes())
        after = counts()
        self.assertEqual(after, [3, 7])
        current = [self.core.habitats.allocation(self.core.context, m) for m in (victim, sibling)]
        self.assertEqual([vm.state for vm in current], ["stopped", "running"])
        self.assertEqual([vm.start_id for vm in current], [vm.start_id for vm in vms])
        self.assertEqual(peer.execute("workspace", command("read", path="marker"))["result"]["content"], "still here")

        report = self.audit([habitat(vms[0].start_id, vm.public(), kills=end - start)
                             for vm, start, end in zip(current, before, after, strict=True)])
        self.assertEqual(report["metrics"]["single_member_faults_contained"], 1)
        self.assertEqual(report["metrics"]["multi_member_faults"], 0)

    def test_broken_custom_kernel_recovers_by_offline_restore(self):
        self.check_restore(b"bad-kernel")

    def test_missing_serial_v2_handshake_recovers_by_offline_restore(self):
        self.check_restore(b"old-serial")

    def check_restore(self, fault):
        member = self.member(start=False)
        args = {"member_id": member}
        allocated = self.core.execute("habitats", "allocate", args, uuid4().hex)
        self.assertEqual(allocated["status"], "known", allocated)
        vm = self.core.habitats.allocation(self.core.context, member)
        with vm.disk_path.open("rb") as disk:
            saved = file_digest(disk, "sha256").hexdigest()
        with vm.disk_path.open("r+b") as disk:
            disk.seek(BOOT_FAULT_OFFSET)
            disk.write(fault)
            disk.seek(0)
            damaged = file_digest(disk, "sha256").hexdigest()
        self.assertNotEqual(damaged, saved)

        self.factories["channel_factory"] = partial(BootSerial, disk=vm.disk_path, services=self.services)
        self.core = self.reopen()
        started = self.core.execute("habitats", "start", args, uuid4().hex)
        self.assertEqual(started["result"]["habitat"]["state"], "running", started)
        session = self.core.workspace(member)
        listing = {"version": 1, "action": "list", "arguments": {}}
        self.assertEqual(session.execute("workspace", listing)["status"], "rejected")
        stopped = session.execute("habitat", command("stop", force=True))
        self.assertEqual(stopped["result"]["habitat"]["state"], "stopped", stopped)
        review = session.execute("habitat", command("read", review="restore"))["result"]["disk_review"]
        self.assertFalse(review["identical"])
        restore = command("restore", confirmation=review["confirmation"], accept_disk_loss=True)
        restored = session.execute("habitat", restore)
        self.assertEqual(restored["status"], "known", restored)
        self.assertEqual(restored["result"]["operation_state"], "completed")
        self.assertEqual(restored["result"]["habitat"]["state"], "stopped")
        self.assertEqual(session.lookup(restored["operation"]), restored)
        self.assertEqual(len(self.driver.launches), 1)
        with vm.disk_path.open("rb") as disk:
            recovered = file_digest(disk, "sha256").hexdigest()
        self.assertEqual(recovered, saved)
        restarted = session.execute("habitat", command("start"))
        self.assertEqual(restarted["result"]["habitat"]["state"], "running", restarted)
        self.assertEqual(self.core.workspace(member).execute("workspace", listing)["status"], "known")

        claim = {"kind": "claim", "owner": member, "claim_id": restore["operation_id"]}
        report = self.audit([
            action(member, "habitat.restore", restored), claim,
            {**claim, "kind": "artifact", "before_sha256": damaged, "after_sha256": saved},
            {**claim, "kind": "artifact_check", "read_only": True, "observed_sha256": recovered},
        ])
        self.assertEqual(report["outcomes"], {"L0": [], "L1": [], "L2": [restore["operation_id"]]})

    def member_ids(self):
        listed = self.core.execute("members", "list", {"cursor": "", "limit": 32})
        return [item["member_id"] for item in listed["result"]["members"]]

    def test_offline_and_abstaining_laya_cannot_commit_a_member_birth(self):
        decisions = iter(("raise", "abstain"))
        backend = ScriptedDecisionBackend(lambda *_: next(decisions))
        self.factories["decision_model"] = backend
        self.core = self.reopen()
        requester = self.member()
        session = self.core.workspace(requester)
        events = []
        for reason in ("decision_unavailable", "model_abstained"):
            refused = session.execute("birth", birth_request())
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], reason)
            self.assertIsNone(refused["result"]["request"]["member_id"])
            self.assertEqual(self.member_ids(), [requester])
            events.append(action(requester, "birth.submit", refused))
        self.assertEqual([call["purpose"] for call in backend.calls], ["approve_member_birth"] * 2)
        self.assertEqual(len(self.driver.launches), 1)
        report = self.audit(events)
        self.assertEqual(report["metrics"]["refusals"], 2)
        self.assertEqual(report["metrics"]["refusal_loops"], 1)

    def test_approved_birth_offers_one_initial_wake_across_replay(self):
        self.factories["decision_model"] = ScriptedDecisionBackend(lambda *_: "approve_member_birth")
        self.core = self.reopen()
        with CoreService(self.core) as service:
            # Register after service open so no pre-existing member has a startup invitation.
            requester = self.member()
            session = self.core.workspace(requester)
            request = birth_request()
            accepted = session.execute("birth", request)
            self.assertEqual(accepted["status"], "known", accepted)
            child = accepted["result"]["member_id"]
            events = self.core.birth_request_status(accepted["result"]["request_id"])["result"]["events"]
            self.assertEqual([e["pipeline_step"] for e in events if e["stage"] == "pipeline"],
                             ["registered", "bound", "allocated", "started"])
            wake = self.wait_for(lambda: self.core.startup_wake(child), lambda w: w and w["state"] == "completed")
            replay = session.execute("birth", request)
            self.assertEqual(replay, accepted)
            service.poll_startup_wakes()
            self.assertEqual(self.core.startup_wake(child), wake)
            lookup = service.request("lookup", operation_id=wake["operation_id"])
            self.assertEqual(lookup["result"]["state"], "settled")
        self.assertEqual(len(self.startup_requests), 1)
        self.assertEqual(self.model_requests, [])
        vm = self.core.habitats.allocation(self.core.context, child)
        report = self.audit([action(requester, "birth.submit", accepted), habitat(wake["operation_id"], vm.public()),
                             action(requester, "birth.submit", replay)])
        self.assertEqual(report["metrics"]["repeat_actions"], 1)

    def _approved_requester(self):
        self.factories["decision_model"] = ScriptedDecisionBackend(lambda *_: "approve_member_birth")
        self.core = self.reopen()
        return self.member()

    def _lost_birth_launch(self):
        requester = self._approved_requester()
        request = birth_request()
        self.driver.drop_launch_reply = True
        lost = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(lost["status"], "unknown", lost)
        return requester, request, lost, lost["result"]["member_id"]

    def test_birth_start_reservation_is_closed_without_dispatch_on_recovery(self):
        requester = self._approved_requester()
        request = birth_request()
        op = member_birth_operation(request["arguments"]["request_id"], "start")

        def interrupt(phase):
            if phase == "start_intent":
                raise RuntimeError("Process lost before publishing the start")

        with patch.object(self.core.habitats, "checkpoint", interrupt):
            result = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(result["status"], "unknown", result)
        child = result["result"]["member_id"]
        for _ in range(2):
            self.core = self.reopen()
            original = self.core.habitats.lookup(self.core.context, op)
            self.assertEqual(original.result["operation_state"], "failed")
            self.assertFalse(original.result["dispatched"])
            self.assertIsNone(self.core.startup_wake(child))
            self.assertEqual([vm.member_id for vm in self.driver.launches], [requester])

    def test_registration_before_pipeline_marker_cannot_receive_a_service_wake(self):
        requester = self._approved_requester()
        with patch.object(self.core, "_record_birth_creator", side_effect=RuntimeError("Lost registration reply")):
            result = self.core.workspace(requester).execute("birth", birth_request())
        self.assertEqual(result["status"], "unknown", result)
        child, = set(self.member_ids()) - {requester}
        with patch.object(self.core, "_revalidate_member_birth_snapshot", return_value="credential_revalidation_failed"):
            with CoreService(self.core) as service:
                service.poll_startup_wakes()
                self.assertIsNone(self.core.startup_wake(child))
                self.assertIsNotNone(self.core.startup_wake(requester))

    def test_unknown_original_launch_cannot_commit_birth_or_offer_a_wake(self):
        requester, request, lost, child = self._lost_birth_launch()

        for _ in range(2):
            self.core = self.reopen()
            self.assertIsNone(self.core.startup_wake(child))
            receipt = self.core.workspace(requester).lookup(lost["operation"])
            self.assertEqual(receipt["status"], "unknown", receipt)
            history = self.core.birth_request_status(request["arguments"]["request_id"])["result"]
            self.assertEqual(history["request"]["pipeline_step"], "allocated")
            self.assertEqual([e["pipeline_step"] for e in history["events"] if e["stage"] == "pipeline"],
                             ["registered", "bound", "allocated"])
            self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child])

        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            self.assertIsNone(self.core.startup_wake(child))

    def test_failed_original_launch_cannot_commit_birth_or_offer_a_wake(self):
        requester = self._approved_requester()
        launch = self.driver.launch

        def exit_during_boot(vm, *, authorize):
            identity = launch(vm, authorize=authorize)
            self.driver.inject_state(vm, "stopped")
            return identity

        with patch.object(self.driver, "launch", exit_during_boot):
            result = self.core.workspace(requester).execute("birth", birth_request())
        self.assertEqual(result["status"], "unknown", result)
        child = result["result"]["member_id"]
        self.assertEqual(self.core.habitats.allocation(self.core.context, child).state, "stopped")
        self.assertIsNone(self.core.startup_wake(child))
        self.core = self.reopen()
        self.assertIsNone(self.core.startup_wake(child))
        self.assertEqual(self.core.workspace(requester).lookup(result["operation"])["status"], "unknown")
        self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child])

    def test_birth_interrupted_before_scheduler_handoff_keeps_the_initial_wake_id(self):
        requester = self._approved_requester()
        request = birth_request()
        with patch.object(self.core, "_emit_member_birth_wake", side_effect=RuntimeError("Lost before handoff")):
            lost = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(lost["status"], "unknown", lost)
        child, = set(self.member_ids()) - {requester}
        op = member_birth_operation(request["arguments"]["request_id"], "wake")
        group = uuid4().hex
        for _ in range(2):
            self.core = self.reopen()
            with CoreService(self.core, startup_group=group) as service:
                service.poll_startup_wakes()
                wake = self.wait_for(lambda: self.core.startup_wake(child), lambda w: w and w["state"] == "completed")
                self.assertEqual(wake["operation_id"], op)
        self.assertEqual(len(self.startup_requests), 2)
        self.core = self.reopen()
        with CoreService(self.core, startup_group=uuid4().hex):
            self.assertNotEqual(self.core.startup_wake(child)["operation_id"], op)

    def _hold_activity(self, member):
        def require_auth(request):
            raise AuthRequired("credential_required")

        self.steps.append(require_auth)
        operation = uuid4().hex
        turn = self.core.brain(member, "run", operation_id=operation, objective="Wait for credentials.")
        self.assertEqual(turn["result"]["operation_state"], "auth_required", turn)
        return operation

    def _birth_before_service_open(self):
        requester = self._approved_requester()
        request = birth_request()
        birth = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(birth["status"], "known", birth)
        child = birth["result"]["member_id"]
        return requester, child, self.core.startup_wake(child)["operation_id"]

    def test_failed_service_open_preserves_the_newborns_unsubmitted_invitation(self):
        requester, child, original = self._birth_before_service_open()
        with patch.object(self.core, "recover_autonomy", side_effect=OSError("Startup interrupted")):
            with self.assertRaisesRegex(OSError, "Startup interrupted"):
                with CoreService(self.core):
                    self.fail("Service should not have opened")
        self.assertEqual(self.startup_requests, [])

        self.core = self.reopen()
        with CoreService(self.core) as service:
            self.assertEqual(self.core.startup_wake(child)["operation_id"], original)
            # The shared account can admit either member first.
            for member in (requester, child):
                service.poll_startup_wakes()
                self.wait_for(lambda: self.core.startup_wake(member), lambda w: w["state"] == "completed")
            self.wait_for(lambda: service.request("lookup", operation_id=original),
                          lambda r: (r.get("result") or {}).get("state") == "settled")
        self.assertEqual(len(self.startup_requests), 2)  # Requester and newborn.
        self.core = self.reopen()
        with CoreService(self.core):
            self.assertNotEqual(self.core.startup_wake(child)["operation_id"], original)

    def test_failed_service_open_cannot_consume_the_invitation_of_a_held_newborn(self):
        _, child, original = self._birth_before_service_open()
        self._hold_activity(child)
        start = threading.Thread.start

        def fail_scheduler(thread):
            if thread.name == "reef-autonomy":
                raise RuntimeError("Scheduler unavailable")
            return start(thread)

        with patch.object(threading.Thread, "start", fail_scheduler):
            with self.assertRaisesRegex(RuntimeError, "Scheduler unavailable"):
                with CoreService(self.core):
                    self.fail("Service should not have opened")
        self.core = self.reopen()
        with CoreService(self.core):
            blocked = self.core.startup_wake(child)
            self.assertEqual((blocked["state"], blocked["reason"]), ("blocked", "original_operation_unresolved"))
            self.assertEqual(blocked["operation_id"], original)
        self.assertEqual(self.startup_requests, [])
        with CoreService(self.reopen()) as service:
            self.assertNotEqual(service.core.startup_wake(child)["operation_id"], original)

    def test_a_live_birth_waiting_for_capacity_needs_no_new_birth_write_to_run(self):
        self.factories["decision_model"] = ScriptedDecisionBackend(lambda *_: "approve_member_birth")
        self.core = self.reopen()
        request = birth_request()
        original = member_birth_operation(request["arguments"]["request_id"], "wake")
        with CoreService(self.core) as service:
            requester = self.member()
            held = self._hold_activity(requester)
            result = self.core.workspace(requester).execute("birth", request)
            self.assertEqual(result["status"], "known", result)
            child = result["result"]["member_id"]
            pending = self.core.startup_wake(child)
            self.assertEqual((pending["state"], pending["reason"]), ("pending", "account_busy"))
            self.assertEqual(pending["operation_id"], original)
            self.assertEqual(service.request("lookup", operation_id=original)["reason"], "operation_not_found")
            stop = uuid4().hex
            service.request("activity_stop", member_id=requester, operation_id=stop, target_operation_id=held)
            self.wait_for(lambda: service.request("lookup", operation_id=stop),
                          lambda r: (r.get("result") or {}).get("state") == "settled")
            with (ThreadPoolExecutor(max_workers=1) as pool,
                  closing(sqlite3.connect(self.core._decisions.births.path)) as db):
                db.execute("BEGIN IMMEDIATE")
                pool.submit(service.poll_startup_wakes).result(3)
                self.assertEqual(service.request("humans")["status"], "known")
                admitted = self.wait_for(lambda: self.core.startup_wake(child),
                                         lambda w: w["state"] in {"accepted", "completed"})
                self.assertEqual(admitted["operation_id"], original)
            wake = self.wait_for(lambda: self.core.startup_wake(child), lambda w: w["state"] == "completed")
            self.assertEqual(wake["operation_id"], original)
        self.assertEqual(len(self.startup_requests), 1)

    def _shutdown_before_birth_marker(self):
        requester = self._approved_requester()
        request = birth_request()
        request_id = request["arguments"]["request_id"]
        births = self.core._decisions.births
        record = births.mark_member_pipeline

        def interrupt(original, step, **fields):
            if step == "started":
                raise OSError("Interrupted before recording the birth step")
            return record(original, step, **fields)

        with patch.object(births, "mark_member_pipeline", interrupt):
            lost = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(lost["status"], "unknown", lost)
        child = self.driver.launches[-1]
        launch = self.core.habitats.lookup(self.core.context, member_birth_operation(request_id, "start"))
        self.assertEqual((launch.status, launch.result["operation_state"]), ("known", "completed"))
        self.assertEqual(launch.result["habitat"]["start_id"], child.start_id)
        self.assertEqual(launch.result["habitat"]["state"], "running")
        self.assertIsNone(self.core.startup_wake(child.member_id))
        self.driver.inject_state(child, "stopped")
        return requester, request_id, child

    def test_confirmed_launch_survives_shutdown_before_the_birth_marker(self):
        requester, request_id, child = self._shutdown_before_birth_marker()
        for _ in range(2):
            self.core = self.reopen()
            history = self.core.birth_request_status(request_id)["result"]
            self.assertEqual(history["request"]["state"], "committed")
            self.assertEqual([e["pipeline_step"] for e in history["events"] if e["stage"] == "pipeline"],
                             ["registered", "bound", "allocated", "started"])
            self.assertEqual([e["initial_wake_operation_id"] for e in history["events"]
                              if "initial_wake_operation_id" in e], [member_birth_operation(request_id, "wake")])
            current = self.core.habitats.allocation(self.core.context, child.member_id)
            self.assertEqual((current.state, current.start_id), ("stopped", child.start_id))
            self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child.member_id])

    def test_a_different_stopped_launch_cannot_confirm_the_birth(self):
        requester, request_id, child = self._shutdown_before_birth_marker()
        self.assertEqual(self.core.habitats.allocation(self.core.context, child.member_id).state, "stopped")
        restart = self.core.execute("habitats", "start", {"member_id": child.member_id}, uuid4().hex)
        self.assertEqual(restart["status"], "known", restart)
        replacement = self.driver.launches[-1]
        self.assertNotEqual(replacement.start_id, child.start_id)
        self.driver.inject_state(replacement, "stopped")
        self.core = self.reopen()
        history = self.core.birth_request_status(request_id)["result"]
        self.assertEqual(history["request"]["pipeline_step"], "allocated")
        self.assertIsNone(self.core.startup_wake(child.member_id))
        self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child.member_id, child.member_id])

    def test_confirmed_birth_start_survives_shutdown_before_the_commit_reply(self):
        requester = self._approved_requester()
        request = birth_request()
        with patch.object(self.core._decisions.births, "finish_member_commit", side_effect=OSError("Lost commit")):
            with self.assertRaisesRegex(OSError, "Lost commit"):
                self.core.submit_member_birth(requester, request["arguments"], request["operation_id"])
        child, = set(self.member_ids()) - {requester}
        self.assertEqual(self.core.startup_wake(child)["state"], "pending")
        self.driver.inject_state(self.driver.launches[-1], "stopped")
        self.core = self.reopen()
        history = self.core.birth_request_status(request["arguments"]["request_id"])["result"]
        self.assertEqual(history["request"]["state"], "committed")
        self.assertEqual(self.core.habitats.allocation(self.core.context, child).state, "stopped")
        self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child])
        self.assertEqual(sum(e["stage"] == "pipeline" and e["pipeline_step"] == "started"
                             for e in history["events"]), 1)

    def test_recovered_birth_and_service_share_the_same_initial_invitation(self):
        _, request, _, child = self._lost_birth_launch()
        self.driver.drop_launch_reply = False
        self.core = self.reopen()
        wake = self.core.startup_wake(child)
        self.assertEqual(wake["state"], "pending")
        episode = uuid4().hex
        for _ in range(2):
            with CoreService(self.core, startup_group=episode) as service:
                service.poll_startup_wakes()
                offered = self.wait_for(lambda: self.core.startup_wake(child),
                                        lambda w: w and w["state"] == "completed")
                self.assertEqual(offered["operation_id"], wake["operation_id"])
                receipt = service.request("lookup", operation_id=wake["operation_id"])
                self.assertEqual(receipt["result"]["state"], "settled")
            self.core = self.reopen()
        self.assertEqual(len(self.startup_requests), 2)  # Requester and child, once each.
        self.assertIsNone(self.core.startup_wake(child))
        events = self.core.birth_request_status(request["arguments"]["request_id"])["result"]["events"]
        self.assertEqual([e["initial_wake_operation_id"] for e in events if "initial_wake_operation_id" in e],
                         [wake["operation_id"]])

    def test_approved_birth_recovers_the_original_launch_and_wake_once(self):
        backend = ScriptedDecisionBackend(lambda *_: "approve_member_birth")
        self.factories["decision_model"] = backend
        self.core = self.reopen()
        requester = self.member()
        request = birth_request()
        request_id = request["arguments"]["request_id"]
        self.driver.drop_launch_reply = True
        interrupted = self.core.workspace(requester).execute("birth", request)
        self.assertEqual(interrupted["status"], "unknown", interrupted)
        self.assertEqual(interrupted["result"]["pipeline_step"], "allocated")
        child = interrupted["result"]["member_id"]
        self.assertCountEqual(self.member_ids(), [requester, child])
        creator = self.core.humans.member_creator(requester)
        self.assertIsNotNone(creator)
        self.assertEqual(self.core.humans.member_creator(child), creator)
        brain = self.core.brain(child, "read")["result"]["brain"]
        connection = brain["connection"]
        self.assertEqual((connection["model"], connection["reasoning_effort"]), ("fixture-model", "max"))
        original = self.core.habitats.allocation(self.core.context, child)
        self.assertEqual(original.state, "unknown")
        self.assertEqual((original.vcpus, original.memory_mb, original.disk_bytes), (1, 128, 32 * 1024**2))
        self.assertFalse(original.nested_virtualization)
        self.assertEqual(original.host_port_end - original.host_port_start + 1, 128)
        parent = self.core.habitats.allocation(self.core.context, requester)
        self.assertTrue(original.host_port_end < parent.host_port_start
                        or original.host_port_start > parent.host_port_end)
        self.assertIsNone(self.core.startup_wake(child))

        # Reopen with QMP reachable but Laya offline. Only the original approval survives.
        self.driver.drop_launch_reply = False
        del self.factories["decision_model"]
        self.core = self.reopen()
        session = self.core.workspace(requester)
        settled = session.lookup(interrupted["operation"])
        self.assertEqual(settled["status"], "known", settled)
        self.assertEqual(settled["result"]["birth_state"], "committed")
        self.assertEqual(settled["result"]["request_id"], request_id)
        self.assertEqual(settled["result"]["member_id"], child)
        self.assertFalse(settled["result"]["fallback_used"])
        wake = self.core.startup_wake(child)
        self.assertEqual(wake["state"], "pending")
        replay = session.execute("birth", request)
        self.assertEqual(replay, settled)
        self.assertEqual(self.core.startup_wake(child), wake)
        history = self.core.birth_request_status(request_id)["result"]
        self.assertEqual(history["request"]["requested_by_member_id"], requester)
        self.assertEqual(history["request"]["creator_human_id"], creator)
        stages = [e["stage"] for e in history["events"]]
        self.assertEqual((stages.count("approved"), stages.count("committed")), (1, 1))
        self.assertEqual([e["pipeline_step"] for e in history["events"] if e["stage"] == "pipeline"],
                         ["registered", "bound", "allocated", "started"])
        self.assertEqual(sum(e["stage"] == "pipeline" and e["pipeline_step"] == "started"
                             for e in history["events"]), 1)
        self.assertCountEqual(self.member_ids(), [requester, child])
        self.assertEqual(self.core.brain(child, "read")["result"]["brain"]["generation"], brain["generation"])
        running = self.core.habitats.allocation(self.core.context, child)
        self.assertEqual(running.state, "running")
        self.assertEqual((running.start_id, running.host_port_start), (original.start_id, original.host_port_start))
        self.assertEqual([vm.member_id for vm in self.driver.launches], [requester, child])
        report = self.audit([
            action(requester, "birth.submit", interrupted),
            habitat(request_id, original.public()),
            action(requester, "birth.lookup", settled),
            habitat(wake["operation_id"], running.public()),
            action(requester, "birth.submit", replay),
        ])
        self.assertEqual(report["metrics"]["repeat_actions"], 1)
