"""Stage 1B acceptance through Core, with offline devices and the production auditor."""

import json
import os
import subprocess
import sys
import time
import unittest
from dataclasses import asdict
from functools import partial
from hashlib import file_digest, sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService, GuestChannel
from reef.core._impl import measurements
from tests.core import test_runtime as fixtures
from tests.core.test_birth_requests import ScriptedDecisionBackend
from tests.core.test_member_habitat import command
from tests.habitats._offline_qmp import OfflineQmpDriver
from tests.verification.ecosystem._archive import write_archive

AUDITOR = Path(__file__).resolve().parents[2] / "verification/ecosystem/verify_ecosystem_proof.py"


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


def guest_unit(proc, cgroup, vm, kills):
    unit = f"user.slice/user-1000.slice/user@1000.service/app.slice/reef-guest-{vm.start_id}.service"
    pid = proc / str(vm.pid) / "cgroup"
    events = cgroup / unit / "memory.events"
    for path in (pid, events):
        for directory in reversed(path.parents):
            if not directory.exists():
                directory.mkdir(mode=0o700)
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
            stream.seek(4096)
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

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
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

        def sample(root):
            return {"observed_at_ns": time.time_ns(), "memory": {"available_bytes": memory_mb * 1024**2},
                    "storage": {"available_bytes": 512 * 1024**2}}

        with CoreService(self.core, pressure_sample=sample, pressure_stop_members=[target]) as service:
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(self.driver.controls, [])
            stop = service.poll_host_pressure()
            self.assertEqual((stop["state"], stop["member_id"]), ("stopping", target))
            self.assertEqual(self.driver.controls, [(target, "system_powerdown"), (target, "quit")])
            views = [self.core.habitats.allocation(self.core.context, m).public() for m in (target, sibling)]
            self.assertEqual([vm["state"] for vm in views], ["stopped", "running"])
            self.assertEqual(views[0]["start_id"], stop["start_id"])
            memory_mb = 512
            self.assertEqual(service.poll_host_pressure()["state"], "restored")

        report = self.audit([habitat(stop["stop_id"], vm, free=stop["storage_available_bytes"]) for vm in views])
        self.assertEqual(report["metrics"]["single_member_faults_contained"], 0)

    def test_enospc_requires_reclaimed_space_and_explicit_resume_on_the_same_vm(self):
        # Pin an inert file for the real QEMU command builder. Never execute it.
        (self.folder / "qemu-system-x86_64").touch(mode=0o700)
        self.enterContext(patch.dict(os.environ, PATH=str(self.folder)))
        self.core = self.reopen()
        member = self.member(start=False)
        for verb, fields in (("allocate", {}), ("configure", {"append_disk_mb": 32}), ("start", {})):
            result = self.core.execute("habitats", verb, {"member_id": member, **fields}, uuid4().hex)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
        vm, = self.driver.launches
        argv = self.driver.command(vm)
        drives = [argv[i + 1].split(",") for i, flag in enumerate(argv) if flag == "-drive"]
        self.assertEqual(len(drives), 2)
        for drive in drives:
            self.assertIn("werror=enospc", drive)

        self.driver.processes.runtimes[vm.start_id]["state"] = "io-error"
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
        files = [guest_unit(proc, cgroup, vm, kills) for vm, kills in zip(vms, (2, 7), strict=True)]

        def counts():
            return [self.core.habitat_telemetry(vm.member_id)["oom_kill_count"] for vm in vms]

        before = counts()
        self.assertEqual(before, [2, 7])
        self.driver.processes.runtimes[vms[0].start_id]["state"] = "stopped"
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
        with vm.disk_path.open("r+b") as disk:
            disk.seek(4096)
            disk.write(fault)
            disk.seek(0)
            damaged = file_digest(disk, "sha256").hexdigest()
        with (vm.runtime_dir / "snapshot.raw").open("rb") as slot:
            saved = file_digest(slot, "sha256").hexdigest()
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
            {**claim, "kind": "artifact", "before_sha256": damaged, "after_sha256": recovered},
            {**claim, "kind": "artifact_check", "read_only": True, "observed_sha256": saved},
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
        self.assertEqual(self.core.humans.member_creator(child), self.core.humans.member_creator(requester))
        brain = self.core.brain(child, "read")["result"]["brain"]
        connection = brain["connection"]
        self.assertEqual((connection["model"], connection["reasoning_effort"]), ("fixture-model", "max"))
        original = self.core.habitats.allocation(self.core.context, child)
        self.assertEqual(original.state, "unknown")
        self.assertEqual((original.vcpus, original.memory_mb, original.disk_bytes), (1, 128, 32 * 1024**2))
        self.assertFalse(original.nested_virtualization)
        self.assertEqual(original.host_port_end - original.host_port_start + 1, 128)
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
