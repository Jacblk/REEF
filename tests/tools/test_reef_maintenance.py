"""The Linux console must expose every direct command without a command shell."""

import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

from tools import reef_maintenance as console


@unittest.skipUnless(sys.platform == "linux" and os.getuid() != 0, "non-root Linux operator")
class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.profile = Path(workspace.name) / "profile"

    def test_all_direct_commands_and_no_service_dispatch(self):
        from reef.core import operator_parser
        commands = next(a.choices for a in operator_parser()._actions if a.dest == "action")
        self.assertEqual({k for k in console.COMMANDS if "." not in k}, set(commands) - {"service"})
        for name, command in console.COMMANDS.items():
            if "." in name:
                continue
            self.assertTrue(command.label)
            self.assertEqual({f.dest for f in command.fields},
                             {a.dest for a in commands[name]._actions if a.dest not in {"help", "stdin"}})
        for name in ("service", "sh", "--help"):
            with self.assertRaises(ValueError):
                console.build_arguments(self.profile, name, {}, "")

    def test_profile_repair_is_an_explicit_preview_or_digest_bound_change(self):
        build = console.build_arguments
        with self.assertRaises(ValueError):
            build(self.profile, "profile-repair", {}, "")
        options = {"clear_compaction": True}
        self.assertEqual(build(self.profile, "profile-repair", options, "")[1:],
                         ["profile-repair", "--clear-compaction"])
        options.update(apply=True, confirm="a" * 64)
        self.assertEqual(build(self.profile, "profile-repair", options, "")[1:],
                         ["profile-repair", "--clear-compaction", "--apply", "--confirm=" + "a" * 64])
        self.assertIn("profile-doctor", console.READS)
        self.assertTrue(console.PROFILE_CHANGES.isdisjoint(console.READS))

    def test_standalone_profiles_use_their_own_parsers_and_fixed_workers(self):
        from reef import brains, members
        workspace = self.profile.parent / "workspace"
        workspace.mkdir(mode=0o700)
        for kind, family in [("registry", members), ("agent", brains)]:
            commands = next(a.choices for a in family.operator_parser()._actions if a.dest == "action")
            names = {kind + "." + key for key in commands}
            self.assertEqual(names, {key for key in console.COMMANDS if key.startswith(kind + ".")})
            for key in names:
                self.assertEqual({f.dest for f in console.COMMANDS[key].fields},
                                 {f.dest for f in commands[key.split(".")[1]]._actions if f.dest != "help"})
            root = self.profile.parent / kind
            values = {} if kind == "registry" else {"workspace": str(workspace), "model": "fixture"}
            action = kind + ".init"
            args = console.build_arguments(root, action, values, "")
            self.assertEqual(args[1], "init")
            child = console.start_worker(args, "", action=action)
            self.addCleanup(child.kill)
            stdout, _ = child.communicate(timeout=15)
            self.assertEqual(json.loads(stdout)["status"], "known")
            self.assertTrue((root / ("authority.json" if kind == "registry" else "operator.json")).is_file())
        self.assertFalse(self.profile.exists())
        with self.assertRaises(ValueError):
            console.build_arguments(self.profile, "agent.login", {}, "private")
        with self.assertRaises(ValueError):
            console.build_arguments(self.profile, "agent.serve", {}, "")

    def test_repeat_and_required_and_typed_choice(self):
        build = console.build_arguments
        args = build(self.profile, "delete-resource-history",
                     {"activity_id": "abc\nxyz", "confirm": "preview-token"}, "")
        self.assertEqual(args[-3:], ["--activity-id=abc", "--activity-id=xyz", "--confirm=preview-token"])
        for action, values in [("rename", {"name": "test"}), ("serve", {"socket_mode": "0777"}),
                               ("serve", {"pressure_storage_mb": "1x"}), ("init", {"shell": "bash"})]:
            with self.assertRaises(ValueError):
                build(self.profile, action, values, "")
        with self.assertRaises(ValueError):
            build(self.profile, "login", {"service": "--other"}, "")

    def test_secret_and_objective_stay_out_of_process_arguments(self):
        args = console.build_arguments(self.profile, "login", {"service": "openai"}, "key-is-secret")
        self.assertIn("--stdin", args)
        self.assertNotIn("key-is-secret", " ".join(args))
        with self.assertRaises(ValueError):
            console.build_arguments(self.profile, "set-api-key", {}, "")
        with self.assertRaises(ValueError):
            console.build_arguments(self.profile, "login", {"service": "codex"}, "secret")
        body = "--operation-id=arbitrary argument\n--help; $(ignored)"
        args = console.build_arguments(self.profile, "run",
            {"member": "member", "operation_id": "a" * 32, "objective": body}, "")
        self.assertIn("--objective=" + body, args)
        self.assertNotIn(body, " ".join(console.worker_command()))

    def test_refuses_symlink_profile(self):
        self.profile.symlink_to(self.profile.parent)
        with self.assertRaises(ValueError):
            console.build_arguments(self.profile, "status", {}, "")

    def test_core_argv_from_an_open_console_still_reaches_the_isolated_worker(self):
        args = console.build_arguments(self.profile, "recovery-view", {}, "")
        worker = subprocess.run(console.worker_command(), input=json.dumps(args) + "\n",
                                text=True, capture_output=True, timeout=12)
        self.assertEqual(worker.returncode, 2)
        self.assertEqual(json.loads(worker.stdout)["status"], "rejected")

    def test_isolated_child_reaches_the_core_parser_without_opening_a_live_profile(self):
        args = console.build_arguments(self.profile, "recovery-view", {}, "")
        process = console.start_worker(args, "")
        self.addCleanup(process.kill)
        stdout, _ = process.communicate(timeout=12)
        self.assertEqual(json.loads(stdout)["status"], "rejected")
        self.assertFalse(self.profile.exists())

    @unittest.skipUnless(os.environ.get("DISPLAY"), "optional Tk smoke test")
    def test_each_form_can_be_opened_and_shared_settings_selected(self):
        import tkinter as tk
        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = console.Maintenance(root, self.profile)
        for command in console.COMMANDS:
            app.select(command)
            root.update_idletasks()
            self.assertEqual(app.action, command)
            self.assertEqual(set(app.values), {f.dest for f in console.COMMANDS[command].fields})
        app.select("registry.init")
        self.assertEqual(app.profile.get(), "")
        app.profile.set("/example/registry")
        app.select("agent.status")
        self.assertEqual(app.profile.get(), "")
        app.select("registry.lookup")
        self.assertEqual(app.profile.get(), "/example/registry")
        app.select("serve")
        self.assertEqual(app.profile.get(), str(self.profile))
        app.shared()
        self.assertEqual(app.values["socket_mode"].get(), "0660")
        self.assertEqual(app.values["account_socket"].get(), "/run/reef-access/accounts.sock")
        app.select("login")
        app.secret.set("clear me")
        app.select("status")
        self.assertEqual(app.secret.get(), "")
