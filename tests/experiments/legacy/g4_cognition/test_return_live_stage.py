"""Check fresh-run binding and isolation refusal paths without starting a VM."""

import hashlib
import importlib._bootstrap_external
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import experiments.legacy.g4_cognition.return_live_stage as live


def binding():
    members = ("return_live_stage.py", "return_full_stage8.py", "return_stage.py", "return_guest.sh",
               "return_protocol.py", "return_store.py", "persistent_store.py", "accepted-design.md")
    return {"format": live.FORMAT, "run": "12" * 16, "invitation": "34" * 16,
            "reef_boot": "00000000-0000-4000-8000-000000000001", "hostname": "reef-core-01",
            "terms_sha256": "ab" * 32, "source_archive_sha256": "cd" * 32,
            "source_files": {"experiments/legacy/g4_cognition/" + name: {"bytes": 1, "sha256": "ef" * 32}
                             for name in members},
            "mounts": {name: {"source": "/staged-copy/" + name, "device": 1, "inode": 20 + index,
                              "mount_id": 40 + index} for index, name in enumerate(("B", "entry"))},
            "enrolled_identity": {name: {"device": 1, "inode": 60 + index}
                                  for index, name in enumerate(("B", "entry"))},
            "enrolled_head_sha256": "56" * 32, "enrolled_edition_sha256": "78" * 32,
            "images": {name: "9a" * 32 for name in ("kernel_sha256", "stock_initramfs_sha256", "qemu_sha256")}}


class LiveBindingTests(unittest.TestCase):
    def test_complete_binding_has_a_three_start_exact_stop_scope(self):
        row = binding()
        self.assertEqual(live.validate_binding(row), row)
        scope = live.stop_scope(row)
        self.assertEqual(scope["maximum_starts"], 3)
        self.assertEqual(scope["bootstrap_unit"], "reef-g4f-" + row["run"] + "-bootstrap-b.service")
        self.assertEqual(scope["scheduled_unit_prefix"], "reef-g4r-" + row["run"] + "-")
        self.assertTrue(scope["require_matching_invocation"])

    def test_same_run_and_invitation_are_refused(self):
        row = binding()
        row["invitation"] = row["run"]
        with self.assertRaisesRegex(RuntimeError, "distinct"):
            live.validate_binding(row)

    def test_source_paths_cannot_escape_the_frozen_tree(self):
        for name in ("../outside.py", "/outside.py", "prototypes\\outside.py"):
            with self.subTest(name=name):
                row = binding()
                row["source_files"][name] = {"bytes": 1, "sha256": "ef" * 32}
                with self.assertRaisesRegex(RuntimeError, "Unsafe"):
                    live.validate_binding(row)

    def test_required_guest_and_terms_cannot_be_omitted(self):
        for name in ("return_guest.sh", "return_protocol.py", "accepted-design.md"):
            with self.subTest(name=name):
                row = binding()
                del row["source_files"]["experiments/legacy/g4_cognition/" + name]
                with self.assertRaisesRegex(RuntimeError, "omits"):
                    live.validate_binding(row)

    def test_b_and_entry_must_both_have_bound_mount_ids(self):
        row = binding()
        del row["mounts"]["entry"]
        with self.assertRaisesRegex(RuntimeError, "Both"):
            live.validate_binding(row)
        row = binding()
        row["mounts"]["B"]["mount_id"] = 0
        with self.assertRaisesRegex(RuntimeError, "mount identity"):
            live.validate_binding(row)

    def test_service_manager_namespace_is_refused_before_files_are_read(self):
        with patch.object(live.os, "readlink", return_value="mnt:[4026531840]"):
            with self.assertRaisesRegex(RuntimeError, "service manager"):
                live.isolation(binding())

    def test_mountinfo_preserves_propagation_and_decodes_mount_paths(self):
        rows = live.mountinfo("41 20 8:1 /copy\\040B /registry/B rw,relatime shared:3 - ext4 /dev/root rw\n")
        self.assertEqual(rows[0]["mount_id"], 41)
        self.assertEqual(rows[0]["root"], "/copy B")
        self.assertEqual(rows[0]["optional_fields"], ["shared:3"])
        self.assertEqual(rows[0]["mount_point"], "/registry/B")

    def test_existing_driver_ids_are_found_without_importing_them(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "experiments" / "legacy" / "g4_cognition"
            source.mkdir(parents=True)
            (source / "return_full_stage8.py").write_text(
                "RUN='" + "ab" * 16 + "'\nINVITATION='" + "cd" * 16 + "'\nraise RuntimeError('must not import')\n")
            self.assertEqual(live.historical_ids(root), {"ab" * 16, "cd" * 16})

    def test_enrolled_snapshot_binds_bytes_metadata_and_directory_identity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            note = root / "head.json"
            note.write_bytes(b"old head")
            before = live.tree_snapshot(root)
            self.assertEqual(before, live.tree_snapshot(root))
            self.assertEqual(before["entries"]["head.json"]["sha256"], hashlib.sha256(b"old head").hexdigest())
            self.assertEqual(before["tree_sha256"], hashlib.sha256(live.canonical(before["entries"])).hexdigest())
            self.assertEqual(before["root_identity"], live.identity(root.stat()))
            note.write_bytes(b"new head")
            self.assertNotEqual(before, live.tree_snapshot(root))


class ScopedCleanupTests(unittest.TestCase):
    def instance(self, invocation, observed):
        class Launcher:
            def close(self):
                self.delegated = True

        guest = live.guarded_habitat(Launcher, lambda unit: observed)()
        guest.started = True
        guest.unit = "reef-g4f-" + "12" * 16 + "-bootstrap-b.service"
        guest.unit_id = invocation
        guest.instance = "original-instance"
        guest.delegated = False
        guest.closed = False
        guest.records = []
        guest.files = SimpleNamespace(close=lambda: setattr(guest, "closed", True))
        guest.log = lambda event, **fields: guest.records.append({"event": event, **fields})
        return guest

    def test_missing_original_invocation_cannot_authorize_stop(self):
        guest = self.instance(None, {"LoadState": "loaded", "InvocationID": "ab" * 16,
                                     "Transient": "yes", "User": "reef-g2c-b"})
        with self.assertRaisesRegex(RuntimeError, "original matching invocation"):
            guest.close()
        self.assertFalse(guest.delegated)
        self.assertTrue(guest.closed)
        self.assertEqual(guest.records[0]["event"], "refused_unbound_b_unit_cleanup")

    def test_changed_invocation_cannot_authorize_stop(self):
        guest = self.instance("ab" * 16, {"LoadState": "loaded", "InvocationID": "cd" * 16})
        with self.assertRaisesRegex(RuntimeError, "original matching invocation"):
            guest.close()
        self.assertFalse(guest.delegated)

    def test_matching_original_invocation_uses_existing_scoped_cleanup(self):
        guest = self.instance("ab" * 16, {"LoadState": "loaded", "InvocationID": "ab" * 16})
        guest.close()
        self.assertTrue(guest.delegated)
        self.assertEqual(guest.records[0]["invocation"], "ab" * 16)

    def test_disappeared_unit_needs_no_invocation_to_close_local_handles(self):
        guest = self.instance(None, {"LoadState": "not-found"})
        guest.close()
        self.assertTrue(guest.delegated)


class ImportAdmissionTests(unittest.TestCase):
    def test_real_filefinder_requires_listing_even_when_source_can_be_opened(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            module = root / "client.py"
            module.write_text("SENTINEL = 'imported-client'\n", encoding="utf-8")
            original = importlib._bootstrap_external._os.listdir

            def denied(path):
                if Path(path).resolve() == root:
                    raise PermissionError("Source directory is searchable but not listable")
                return original(path)

            loader = (importlib.machinery.SourceFileLoader, importlib.machinery.SOURCE_SUFFIXES)
            with patch.object(importlib._bootstrap_external._os, "listdir", side_effect=denied):
                self.assertIn("SENTINEL", module.read_text(encoding="utf-8"))
                self.assertIsNone(importlib.machinery.FileFinder(str(root), loader).find_spec("client"))
            spec = importlib.machinery.FileFinder(str(root), loader).find_spec("client")
            self.assertIsNotNone(spec)
            imported = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(imported)
            self.assertEqual(imported.SENTINEL, "imported-client")

    def test_failed_role_import_is_recorded_before_admission_is_refused(self):
        accounts = {role: SimpleNamespace(pw_uid=uid, pw_gid=uid)
                    for role, uid in (("A", 982), ("core", 980))}
        failed = subprocess.CompletedProcess([], 1, b"", b"ModuleNotFoundError: No module named 'client'\n")
        passed = subprocess.CompletedProcess([], 0, b"usage: g4_inbox.py --help\n", b"")
        with TemporaryDirectory() as temp, patch.object(live.subprocess, "run", side_effect=[failed, passed]) as runner:
            out = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "source import"):
                live.source_import_smoke(accounts, out)
            record = json.loads((out / "source-import-smoke.json").read_bytes())
            self.assertEqual(record["roles"]["A"]["returncode"], 1)
            self.assertIn("No module named 'client'", record["roles"]["A"]["stderr"])
            self.assertEqual(record["roles"]["core"]["returncode"], 0)
            self.assertEqual(runner.call_count, 2)
            self.assertEqual([call.kwargs["user"] for call in runner.call_args_list], [982, 980])
            self.assertTrue(all(call.kwargs["extra_groups"] == [] for call in runner.call_args_list))

    def test_both_successful_imports_are_required_and_recorded(self):
        accounts = {role: SimpleNamespace(pw_uid=uid, pw_gid=uid)
                    for role, uid in (("A", 982), ("core", 980))}
        passed = subprocess.CompletedProcess([], 0, b"usage: g4_inbox.py --help\n", b"")
        with TemporaryDirectory() as temp, patch.object(live.subprocess, "run", return_value=passed) as runner:
            result = live.source_import_smoke(accounts, Path(temp))
            self.assertEqual(result["verdict"], "pass")
            self.assertEqual(runner.call_count, 2)
            self.assertEqual(json.loads((Path(temp) / "source-import-smoke.json").read_bytes()), result)
            self.assertTrue(all(call.args[0][-1] == "--help" for call in runner.call_args_list))

    def test_process_launch_failure_and_timeout_remain_evidence(self):
        account = SimpleNamespace(pw_uid=980, pw_gid=980)
        with patch.object(live.subprocess, "run", side_effect=PermissionError("cannot traverse source")):
            denied = live.role_command(account, ["python3", "--help"])
        self.assertIsNone(denied["returncode"])
        self.assertIn("cannot traverse source", denied["error"])
        with patch.object(live.subprocess, "run", side_effect=subprocess.TimeoutExpired(
                ["python3"], 10, output=b"partial output", stderr=b"partial error")):
            timed_out = live.role_command(account, ["python3", "--help"])
        self.assertIsNone(timed_out["returncode"])
        self.assertEqual(timed_out["stdout"], "partial output")
        self.assertEqual(timed_out["stderr"], "partial error")


class InboxAdmissionTests(unittest.TestCase):
    def test_failed_start_keeps_the_raw_log_and_stops_only_its_process(self):
        instances = []

        class FailedInbox:
            def __init__(self, folder, accounts):
                self.folder = folder
                self.proc = SimpleNamespace(pid=123, poll=lambda: 1)
                self.stopped = False
                instances.append(self)

            def start(self, contact, source):
                (self.folder.parent / "inbox-service.log").write_bytes(b"ModuleNotFoundError: client\n")
                raise RuntimeError("Inbox namespace did not start")

            def stop(self):
                self.stopped = True
                return {"returncode": 1}

        with TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            out.mkdir()
            make_temp = lambda **kwargs: TemporaryDirectory(dir=temp, prefix=kwargs["prefix"])
            with patch.object(live, "TemporaryDirectory", side_effect=make_temp):
                with self.assertRaisesRegex(RuntimeError, "Inbox lifecycle"):
                    live.inbox_lifecycle_smoke(SimpleNamespace(Inbox=FailedInbox), {}, out)
            record = json.loads((out / "inbox-lifecycle-smoke.json").read_bytes())
            self.assertTrue(instances[0].stopped)
            self.assertFalse(instances[0].folder.parent.exists())
            self.assertEqual(record["stop"]["returncode"], 1)
            self.assertIn("Inbox namespace did not start", record["error"])
            self.assertEqual((out / "preflight-inbox-service.log").read_bytes(), b"ModuleNotFoundError: client\n")

    def test_raw_log_copy_preserves_bytes_and_refuses_excess_size(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.log"
            source.write_bytes(b"raw failure\r\n")
            record = live.copy_bounded_regular(source, root / "saved.log", 64)
            self.assertEqual((root / "saved.log").read_bytes(), source.read_bytes())
            self.assertEqual(record["sha256"], hashlib.sha256(b"raw failure\r\n").hexdigest())
            with self.assertRaisesRegex(RuntimeError, "bounded regular"):
                live.copy_bounded_regular(source, root / "too-small.log", 2)
            self.assertFalse((root / "too-small.log").exists())

    def test_retained_log_is_not_copied_without_recorded_process_exit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            retained, inner, out = (root / name for name in ("retained", "live", "out"))
            for path in (retained, inner, out):
                path.mkdir()
            (retained / "inbox-service.log").write_bytes(b"stopped process log\n")
            stop = inner / "inbox-stop.json"
            stop.write_text(json.dumps({"returncode": None}), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "recorded Inbox process exit"):
                live.archive_retained_log(retained, inner, out)
            self.assertFalse((out / "retained-inbox-service.log").exists())
            stop.write_text(json.dumps({"returncode": 1}), encoding="utf-8")
            record = live.archive_retained_log(retained, inner, out)
            self.assertEqual(record["stop"]["returncode"], 1)
            self.assertEqual((out / "retained-inbox-service.log").read_bytes(), b"stopped process log\n")


if __name__ == "__main__":
    unittest.main()
