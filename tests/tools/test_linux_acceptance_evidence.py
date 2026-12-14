"""Parsing and reporting for the read-only Linux acceptance evidence collector.

These tests run offline. A passing result is not native VM acceptance.
"""

import json
import os
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace
import unittest
from unittest import mock

from tools import linux_acceptance_evidence as evidence


GENERATED_AT = "2026-12-05T13:02:00Z"
BOOT_ID = "11111111-2222-3333-4444-555555555555"
SHOW_PROPERTIES = (
    "Id", "LoadState", "ActiveState", "SubState", "UnitFileState", "User", "Group",
    "FragmentPath", "NRestarts", "ExecMainPID", "ExecMainStartTimestamp",
    "ExecMainStartTimestampMonotonic", "ActiveEnterTimestamp",
    "ActiveEnterTimestampMonotonic", "Result", "WantedBy", "After", "Requires",
    "MemoryCurrent", "MemoryPeak", "MemoryMax", "MemorySwapCurrent", "MemorySwapMax",
    "CPUQuotaPerSecUSec",
)


def show(**properties):
    return "".join(key + "=" + value + "\n" for key, value in properties.items())


CORE_SHOW = show(**{
    "Id": "reef-core.service",
    "LoadState": "loaded",
    "ActiveState": "active",
    "SubState": "running",
    "UnitFileState": "enabled",
    "User": "reef-admin",
    "NRestarts": "0",
    "ExecMainPID": "432",
    "ActiveEnterTimestampMonotonic": "3512000",
    "WantedBy": "multi-user.target",
    "After": "local-fs.target system.slice",
    "Requires": "sysinit.target",
    "MemoryCurrent": "100",
    "MemoryPeak": "314572800",
    "MemoryMax": "infinity",
    "MemorySwapCurrent": "0",
    "Result": "success",
    "ExecStart": "/usr/bin/curl https://provider.example/secret",
})
LAYA_SHOW = show(**{
    "Id": "reef-laya.service",
    "LoadState": "loaded",
    "ActiveState": "active",
    "MemoryCurrent": "1962315776",
    "MemoryPeak": "2498707456",
    "MemoryMax": "4294967296",
    "MemorySwapCurrent": "0",
    "MemorySwapMax": "0",
    "CPUQuotaPerSecUSec": "2s",
})
SESSION_SHOW = show(**{
    "Id": "1",
    "Name": "reef-admin",
    "TimestampMonotonic": "3003512000",
    "Remote": "no",
    "Service": "login",
    "TTY": "tty1",
})
MEMINFO = (
    "MemTotal:        8000000 kB\n"
    "MemFree:         1000000 kB\n"
    "MemAvailable:    3000000 kB\n"
    "SwapTotal:             0 kB\n"
    "SwapFree:              0 kB\n"
)
DF = (
    "Filesystem     1B-blocks         Used    Available Use% Mounted on\n"
    "/dev/vdb      10737418240            1         1000  10% /var/lib/reef data\n"
    "/dev/vda1    107374182400   21474836480  80530636800  21% /\n"
)
PROCESSES = (
    "  432 204800 400 python -B -m reef.core --root /var/lib/reef serve\n"
    "  433 100 10 python -B -m reef.core --root /var/lib/reef service snapshot\n"
    "  900 1916314 90 /opt/reef-laya/venv/bin/python -B tools/laya_service.py --port 8766\n"
    "  901 10 3 python -B not_laya_service.py\n"
    "  12 34 incomplete\n"
)
PROC_STAT = "cpu 1 2 3\nbtime 1764936001\n"


def write_fixture(root):
    (root / "boot_id").write_text(BOOT_ID + "\n", encoding="utf-8")
    (root / "proc_stat").write_text(PROC_STAT, encoding="utf-8")
    (root / "meminfo").write_text(MEMINFO, encoding="utf-8")
    (root / "df").write_text(DF, encoding="utf-8")
    (root / "processes").write_text(PROCESSES, encoding="utf-8")
    (root / "du.tsv").write_text("core\t12345\nrecovery\t67890\n", encoding="utf-8")
    units = root / "units"
    units.mkdir()
    (units / "reef-core.service").write_text(CORE_SHOW, encoding="utf-8")
    (units / "reef-laya.service").write_text(LAYA_SHOW, encoding="utf-8")
    sessions = root / "sessions"
    sessions.mkdir()
    (sessions / "list").write_text("1 1000 reef-admin seat0 tty1\n", encoding="utf-8")
    (sessions / "1").write_text(SESSION_SHOW, encoding="utf-8")


class CommandPlanTests(unittest.TestCase):
    def test_dry_run_plan_is_a_fixed_read_only_command_list(self):
        commands = evidence.planned_commands("reef-core.service", "reef-laya.service")
        self.assertEqual(len(commands), 5)
        self.assertEqual(commands[0][:4], ["systemctl", "show", "reef-core.service", "--no-pager"])
        self.assertEqual(commands[0][4:], ["--property=" + name for name in SHOW_PROPERTIES])
        self.assertEqual(commands[1][:5], ["systemctl", "--user", "show", "reef-laya.service", "--no-pager"])
        self.assertEqual(commands[2], ["loginctl", "list-sessions", "--no-legend", "--no-pager"])
        self.assertEqual(commands[3], ["ps", "-eo", "pid=,rss=,etimes=,args="])
        self.assertEqual(commands[4], ["df", "-P", "-B1"])
        forbidden = {"restart", "start", "stop", "enable", "disable", "kill", "curl", "wget",
                     "ssh", "reef.core"}
        for command in commands:
            self.assertTrue(evidence.command_allowed(command))
            self.assertFalse(set(command) & forbidden)
            self.assertFalse(any("http" in part or "reef.core" in part for part in command))

    def test_optional_laya_sessions_and_disk_paths_extend_the_same_allowlist(self):
        without_laya = evidence.planned_commands("reef-core.service", "reef-laya.service", include_laya=False)
        self.assertEqual([command[0] for command in without_laya], ["systemctl", "loginctl", "ps", "df"])
        commands = evidence.planned_commands(
            "reef-core.service", "reef-laya.service", session_ids=["7"], disk_paths=["/var/lib/reef data"])
        self.assertEqual(commands[-2], evidence.loginctl_show_command("7"))
        self.assertEqual(commands[-1], ["du", "-s", "-B1", "-x", "--", "/var/lib/reef data"])
        self.assertTrue(all(evidence.command_allowed(command) for command in commands))
        for bad in (["systemctl", "restart", "reef-core.service"],
                    ["systemctl", "show", "reef-core.service", "--no-pager", "--property=Id"],
                    ["loginctl", "show-session", "7;rm", "--no-pager"],
                    ["du", "-s", "-B1", "-x", "--", "/"],
                    ["du", "-s", "-B1", "-x", "--", "/var/lib/../etc"],
                    ["ps", "-eo", "pid=,args="],
                    ["curl", "https://provider.example"]):
            self.assertFalse(evidence.command_allowed(bad))
        with self.assertRaises(ValueError):
            evidence.planned_commands("reef-core.service", "not a unit")

    def test_execute_runs_only_an_allowlisted_command_and_keeps_a_bounded_capture(self):
        seen = {}

        def run(argv, **kwargs):
            seen["argv"] = argv
            seen["kwargs"] = kwargs
            return SimpleNamespace(returncode=0, stdout=b"Id=reef-core.service\n")

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-secret", "PATH": "/usr/bin"}):
            text = evidence.execute(evidence.systemctl_show_command("reef-core.service", user=False), run)
        self.assertEqual(text, "Id=reef-core.service\n")
        self.assertEqual(seen["kwargs"]["timeout"], 5)
        self.assertEqual(seen["kwargs"]["env"]["LC_ALL"], "C")
        self.assertEqual(seen["kwargs"]["env"]["PATH"], "/usr/bin")
        self.assertNotIn("OPENAI_API_KEY", seen["kwargs"]["env"])
        self.assertNotIn("sk-test-secret", seen["kwargs"]["env"].values())
        self.assertFalse(seen["kwargs"].get("shell", False))
        self.assertIsNone(evidence.execute(
            evidence.systemctl_show_command("reef-core.service", user=False),
            lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=b"active\n")))
        self.assertIsNone(evidence.execute(
            evidence.systemctl_show_command("reef-core.service", user=False),
            lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=b"\xff")))
        self.assertIsNone(evidence.execute(
            evidence.systemctl_show_command("reef-core.service", user=False),
            lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=b"x" * (evidence.CAPTURE_LIMIT + 1))))

        def fail(*args, **kwargs):
            raise AssertionError("mutation was executed")

        with self.assertRaises(ValueError):
            evidence.execute(["systemctl", "restart", "reef-core.service"], fail)
        with self.assertRaises(ValueError):
            evidence.execute(["rm", "-rf", "/"], fail)
        def time_out(*args, **kwargs):
            raise subprocess.TimeoutExpired("df", 5)

        def missing(*args, **kwargs):
            raise OSError("missing")

        self.assertIsNone(evidence.execute(["df", "-P", "-B1"], time_out))
        self.assertIsNone(evidence.execute(["df", "-P", "-B1"], missing))


class ParserTests(unittest.TestCase):
    def test_systemctl_show_keeps_allowlisted_facts_and_drops_other_lines(self):
        parsed = evidence.parse_systemctl_show(CORE_SHOW)
        self.assertFalse(parsed["ambiguous"])
        self.assertEqual(parsed["properties"]["User"], "reef-admin")
        self.assertEqual(parsed["properties"]["ActiveEnterTimestampMonotonic"], "3512000")
        self.assertNotIn("ExecStart", parsed["properties"])
        self.assertNotIn("https://provider.example/secret", json.dumps(parsed))
        self.assertTrue(evidence.parse_systemctl_show("ActiveState=active\nActiveState=failed\n")["ambiguous"])
        self.assertTrue(evidence.parse_systemctl_show("ActiveState=active\nnot a property\n")["ambiguous"])
        self.assertEqual(evidence.parse_systemctl_show("Ignored=value\nUser=reef-admin\n")["properties"],
                         {"User": "reef-admin"})

    def test_meminfo_and_df_use_independent_byte_values(self):
        memory = evidence.parse_meminfo(MEMINFO)
        self.assertEqual(memory, {"source": "proc_meminfo", "total_bytes": 8192000000,
                                  "available_bytes": 3072000000, "swap_total_bytes": 0, "swap_free_bytes": 0})
        self.assertEqual(evidence.parse_meminfo("MemTotal: 1 kB\nMemTotal: 2 kB\n")["source"], "unavailable")
        self.assertEqual(evidence.parse_meminfo("MemTotal: 8000000 kB\n")["source"], "unavailable")
        self.assertIsNone(evidence.parse_meminfo("MemTotal: 8000000 kB\n")["total_bytes"])
        rows = evidence.parse_df(DF)
        self.assertEqual(rows[0]["mount"], "/var/lib/reef data")
        self.assertEqual(rows[0]["available_bytes"], 1000)
        self.assertEqual(rows[0]["used_bytes"], 1)
        self.assertEqual(rows[0]["use_percent"], "10%")
        self.assertEqual(rows[1]["mount"], "/")
        self.assertEqual(rows[1]["available_bytes"], 80530636800)
        self.assertIsNone(evidence.parse_df("Filesystem 1B-blocks\n/dev/vda1 not-a-number\n"))
        self.assertEqual(evidence.parse_df("Filesystem 1B-blocks Used Available Use% Mounted on\n"), [])

    def test_process_classification_counts_core_serve_and_laya_only(self):
        classified = evidence.classify_processes(PROCESSES)
        self.assertEqual(classified["core_serve_count"], 1)
        self.assertEqual(classified["laya_service_count"], 1)
        self.assertEqual(classified["unparsed_lines"], 1)
        self.assertEqual([(row["pid"], row["kind"], row["rss_kib"]) for row in classified["rows"]],
                         [(432, "core_serve", 204800), (900, "laya_service", 1916314)])
        doubled = PROCESSES + "500 1 1 python -m reef.core serve\n"
        self.assertEqual(evidence.classify_processes(doubled)["core_serve_count"], 2)
        self.assertEqual(evidence.classify_processes("")["core_serve_count"], 0)
        self.assertIsNone(evidence.classify_processes(None)["core_serve_count"])

    def test_boot_ordering_compares_monotonic_timestamps_without_filling_a_result(self):
        core = evidence.parse_systemctl_show(CORE_SHOW)
        session = evidence.parse_systemctl_show(SESSION_SHOW)
        ordered = evidence.boot_ordering(core, [session], session_list_observed=True)
        self.assertEqual(ordered["user"], "reef-admin")
        self.assertEqual(ordered["active_state"], "active")
        self.assertEqual(ordered["n_restarts"], 0)
        self.assertEqual(ordered["exec_main_pid"], 432)
        self.assertEqual(ordered["active_enter_monotonic_us"], 3512000)
        self.assertEqual(ordered["wanted_by"], ["multi-user.target"])
        self.assertFalse(ordered["graphical_target_in_after"])
        self.assertFalse(ordered["graphical_target_in_requires"])
        self.assertEqual(ordered["user_session_count"], 1)
        self.assertFalse(ordered["active_while_no_user_session"])
        self.assertTrue(ordered["core_entered_before_observed_user_sessions"])
        self.assertEqual(ordered["earliest_user_session_monotonic_us"], 3003512000)
        earlier = evidence.parse_systemctl_show(show(TimestampMonotonic="1000"))
        self.assertFalse(evidence.boot_ordering(core, [earlier, session], session_list_observed=True)
                         ["core_entered_before_observed_user_sessions"])
        empty = evidence.boot_ordering(core, [], session_list_observed=True)
        self.assertTrue(empty["active_while_no_user_session"])
        self.assertIsNone(empty["core_entered_before_observed_user_sessions"])
        self.assertEqual(empty["user_session_count"], 0)
        unknown = evidence.boot_ordering(core, [], session_list_observed=False)
        self.assertIsNone(unknown["active_while_no_user_session"])
        self.assertIsNone(unknown["user_session_count"])
        omitted = evidence.parse_systemctl_show("ActiveState=active\n")
        self.assertIsNone(evidence.boot_ordering(omitted, [], session_list_observed=True)["graphical_target_in_after"])
        ambiguous = evidence.boot_ordering(
            evidence.parse_systemctl_show("ActiveState=active\nActiveState=inactive\n"), [], session_list_observed=True)
        self.assertIsNone(ambiguous["active_state"])
        self.assertIsNone(ambiguous["core_entered_before_observed_user_sessions"])

    def test_headroom_keeps_os_core_laya_and_recovery_figures_separate(self):
        memory = evidence.parse_meminfo(MEMINFO)
        core = evidence.parse_systemctl_show(CORE_SHOW)["properties"]
        laya = evidence.parse_systemctl_show(LAYA_SHOW)["properties"]
        filesystems = evidence.parse_df(DF)
        headroom = evidence.resource_headroom(memory, core, laya, filesystems)
        self.assertEqual(headroom["acceptance"], "not_assessed")
        self.assertEqual(headroom["os_total_bytes"], 8192000000)
        self.assertEqual(headroom["os_available_bytes"], 3072000000)
        self.assertEqual(headroom["swap_total_bytes"], 0)
        self.assertEqual(headroom["core_memory_current_bytes"], 100)
        self.assertEqual(headroom["core_memory_peak_bytes"], 314572800)
        self.assertIsNone(headroom["core_memory_max_bytes"])
        self.assertEqual(headroom["laya_memory_current_bytes"], 1962315776)
        self.assertEqual(headroom["laya_memory_peak_bytes"], 2498707456)
        self.assertEqual(headroom["laya_memory_max_bytes"], 4294967296)
        self.assertEqual(headroom["laya_memory_headroom_bytes"], 2332651520)
        self.assertEqual(headroom["laya_memory_peak_headroom_bytes"], 1796259840)
        self.assertEqual(headroom["laya_swap_current_bytes"], 0)
        self.assertEqual(headroom["laya_cpu_quota_per_sec_usec"], 2000000)
        self.assertEqual(headroom["filesystem_available_bytes"], 80530636800)
        self.assertEqual(headroom["filesystem_available_minus_base_staging_bytes"], 80530636800 - (9 << 20))
        tight = evidence.resource_headroom(
            {"source": "unavailable"}, {}, {}, [{"mount": "/", "available_bytes": 1000}])
        self.assertIsNone(tight["os_available_bytes"])
        self.assertIsNone(tight["laya_memory_headroom_bytes"])
        self.assertEqual(tight["filesystem_available_minus_base_staging_bytes"], 1000 - (9 << 20))
        unlimited = evidence.resource_headroom(
            memory, {}, {"MemoryCurrent": "10", "MemoryMax": "infinity", "MemorySwapCurrent": "0"}, None)
        self.assertIsNone(unlimited["laya_memory_max_bytes"])
        self.assertIsNone(unlimited["laya_memory_headroom_bytes"])
        self.assertEqual(unlimited["laya_swap_current_bytes"], 0)
        self.assertIsNone(unlimited["filesystem_available_bytes"])

    def test_cpu_quota_accepts_systemd_timespans_and_keeps_byte_fields_numeric(self):
        # Expected microseconds follow systemd parse_sec (time-util.c): a bare
        # integer is already usec, and a suffixed span converts to usec.
        cases = {
            "2s": 2000000,
            "1.500000s": 1500000,
            "1.234567s": 1234567,
            "500ms": 500000,
            "500.5ms": 500500,
            "100us": 100,
            "100usec": 100,
            "100µs": 100,
            "100μs": 100,
            "2000000": 2000000,
            "2 h": 7200000000,
            "2h 30min": 9000000000,
            "55s500ms": 55500000,
            "1M": 2629800000000,
        }
        for text, usec in cases.items():
            with self.subTest(text=text):
                headroom = evidence.resource_headroom(
                    {"source": "unavailable"}, {}, {"CPUQuotaPerSecUSec": text}, None)
                self.assertEqual(headroom["laya_cpu_quota_per_sec_usec"], usec)
        for text in ("infinity", "Infinity", "", "2sfoo", "2.", ".5s", "-2s"):
            with self.subTest(text=text):
                headroom = evidence.resource_headroom(
                    {"source": "unavailable"}, {}, {"CPUQuotaPerSecUSec": text}, None)
                self.assertIsNone(headroom["laya_cpu_quota_per_sec_usec"])
        bytes_stay_numeric = evidence.resource_headroom(
            {"source": "unavailable"}, {},
            {"MemoryMax": "2s", "CPUQuotaPerSecUSec": "2s", "MemoryCurrent": "10"}, None)
        self.assertIsNone(bytes_stay_numeric["laya_memory_max_bytes"])
        self.assertEqual(bytes_stay_numeric["laya_memory_current_bytes"], 10)
        self.assertEqual(bytes_stay_numeric["laya_cpu_quota_per_sec_usec"], 2000000)

    def test_boot_comparison_reports_identity_changes_without_an_acceptance_result(self):
        before = {"boot": {"boot_id": BOOT_ID}, "ordering": {"exec_main_pid": 432},
                  "processes": {"core_serve_count": 1}}
        after = {"boot": {"boot_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"},
                 "ordering": {"exec_main_pid": 900}, "processes": {"core_serve_count": 1}}
        compared = evidence.boot_comparison(before, after)
        self.assertEqual(compared["acceptance"], "not_assessed")
        self.assertTrue(compared["boot_id_changed"])
        self.assertEqual(compared["prior_exec_main_pid"], 432)
        self.assertEqual(compared["exec_main_pid"], 900)
        self.assertEqual(compared["core_serve_count"], 1)
        same = evidence.boot_comparison(before, before)
        self.assertFalse(same["boot_id_changed"])
        self.assertIsNone(evidence.boot_comparison({}, after)["boot_id_changed"])

    def test_btime_and_boot_id_reject_ambiguous_captures(self):
        self.assertEqual(evidence.parse_btime(PROC_STAT), 1764936001)
        self.assertIsNone(evidence.parse_btime(PROC_STAT + "btime 2\n"))
        self.assertEqual(evidence.parse_boot_id(BOOT_ID + "\n"), BOOT_ID)
        self.assertIsNone(evidence.parse_boot_id("not-a-boot-id"))
        self.assertEqual(evidence.parse_du_tsv("core\t12345\nrecovery\t67890\n"),
                         [{"label": "core", "bytes": 12345}, {"label": "recovery", "bytes": 67890}])
        with self.assertRaises(ValueError):
            evidence.parse_du_tsv("core\t12345\ncore\t1\n")
        self.assertEqual(evidence.parse_du_stdout("12345\t/var/lib/reef\n"), 12345)
        self.assertIsNone(evidence.parse_du_stdout("nope\n"))


class ReportTests(unittest.TestCase):
    def test_offline_fixture_report_preserves_measurements_and_refuses_a_verdict(self):
        with mock.patch.object(evidence.subprocess, "run", side_effect=AssertionError("host command")):
            root = Path(self._fixture_directory())
            write_fixture(root)
            report = evidence.report_from_offline(root, generated_at=GENERATED_AT)
        self.assertEqual(report["format"], "reef-linux-acceptance-evidence-v1")
        self.assertEqual(report["generated_at"], GENERATED_AT)
        self.assertEqual(report["mode"], "offline")
        self.assertFalse(report["native_acceptance"])
        self.assertEqual(report["statement"],
                         "Passing quota fixtures or offline tests is not native acceptance.")
        self.assertEqual(report["provider_calls"], "none")
        self.assertEqual(report["reef_mutation"], "none")
        self.assertFalse(report["reef_database_opened"])
        self.assertEqual(report["acceptance"], "not_assessed")
        self.assertEqual(set(report["checklist"]), set(evidence.CHECKLIST_ITEMS))
        self.assertEqual(report["checklist"]["ssh_x11_manual_entry"], "not_assessed")
        self.assertEqual(report["checklist"]["remote_desktop_reconnect"], "not_assessed")
        self.assertTrue(all(value == "not_assessed" for value in report["checklist"].values()))
        self.assertEqual(report["boot"], {"boot_id": BOOT_ID, "btime_unix": 1764936001})
        self.assertEqual(report["ordering"]["exec_main_pid"], 432)
        self.assertTrue(report["ordering"]["core_entered_before_observed_user_sessions"])
        self.assertEqual(report["processes"]["core_serve_count"], 1)
        self.assertEqual(report["processes"]["rows"][0]["rss_kib"], 204800)
        self.assertEqual(report["headroom"]["core_memory_current_bytes"], 100)
        self.assertEqual(report["headroom"]["laya_memory_headroom_bytes"], 2332651520)
        self.assertEqual(report["headroom"]["laya_cpu_quota_per_sec_usec"], 2000000)
        self.assertEqual(report["headroom"]["laya_unit_load_state"], "loaded")
        self.assertEqual(report["units"]["reef-laya.service"]["load_state"], "loaded")
        self.assertFalse(report["units"]["reef-laya.service"]["unavailable"])
        self.assertEqual(report["headroom"]["filesystem_available_minus_base_staging_bytes"], 80530636800 - (9 << 20))
        self.assertEqual(report["contract"]["history_logical_bytes_per_member"], 1073741824)
        self.assertEqual(report["contract"]["history_maximum_age_seconds"], 604800)
        contract = report["contract"]
        self.assertIsNone(contract["conversation_physical_ceiling_bytes"])
        self.assertIsNone(contract["conversation_filesystem_headroom_bytes"])
        self.assertEqual(contract["conversation_admission"], "transaction_and_host_reserves")
        self.assertEqual(contract["conversation_default_host_reserve_bytes"], 268435456)
        self.assertEqual(contract["conversation_closeout_reserve_bytes"], 8388608)
        self.assertIsNone(contract["recovery_plaintext_payload_limit_bytes"])
        self.assertEqual(contract["recovery_critical_payload_limit_bytes"], 1048576)
        self.assertEqual(contract["recovery_part_limit_bytes"], 1048576)
        self.assertEqual(contract["recovery_chat_part_limit_bytes"], 1048576)
        self.assertEqual(contract["recovery_free_headroom_bytes"], 8388608)
        self.assertIsNone(contract["recovery_staging_free_for_maximum_plaintext_bytes"])
        self.assertEqual(contract["recovery_staging_base_bytes"], 9 << 20)

        self.assertIsNone(contract["external_checkpoint_cap"])
        self.assertEqual(contract["external_rotation"], "prospective_preauthorization_required")
        self.assertIs(report["contract"]["external_backup_required"], False)
        self.assertEqual(report["contract"]["external_coverage_points"], {"hourly": 24, "daily": 7, "weekly": 4})
        self.assertEqual(report["contract"]["custody_window_seconds"], 2592000)
        self.assertFalse(report["contract"]["handoff_frees_capacity"])
        self.assertFalse(report["contract"]["retention_frees_capacity"])
        self.assertEqual(report["contract"]["physical_disposal"], "uncovered")
        self.assertEqual(report["contract"]["published_laya_memory_max_bytes"], 4294967296)
        self.assertEqual(report["contract"]["published_laya_cpu_quota_per_sec_usec"], 2000000)
        self.assertEqual(report["contract"]["published_laya_swap_max_bytes"], 0)
        self.assertIsNone(report["history"]["observed_member_usage_bytes"])
        self.assertEqual(report["history"]["usage_source"], "not_read")
        self.assertEqual(report["disk_usage"], [
            {"label": "core", "bytes": 12345, "path": None},
            {"label": "recovery", "bytes": 67890, "path": None}])
        self.assertEqual(report["commands"], [])
        self.assertNotIn("https://provider.example/secret", json.dumps(report))
        rendered = evidence.render_report(report)
        self.assertEqual(json.loads(rendered), report)
        self.assertTrue(rendered.endswith("\n"))

    def test_missing_fixture_files_stay_unknown_instead_of_looking_idle(self):
        root = Path(self._fixture_directory())
        report = evidence.report_from_offline(root, generated_at=GENERATED_AT)
        self.assertIsNone(report["boot"]["boot_id"])
        self.assertIsNone(report["processes"]["core_serve_count"])
        self.assertIsNone(report["ordering"]["active_while_no_user_session"])
        self.assertEqual(report["headroom"]["os_source"], "unavailable")
        self.assertEqual(report["headroom"]["laya_unit_load_state"], "unavailable")
        self.assertTrue(report["units"]["reef-laya.service"]["unavailable"])
        self.assertIsNone(report["headroom"]["laya_cpu_quota_per_sec_usec"])
        self.assertEqual(report["acceptance"], "not_assessed")

    def test_laya_unit_that_systemd_cannot_find_is_marked_not_found(self):
        root = Path(self._fixture_directory())
        units = root / "units"
        units.mkdir()
        (units / "reef-laya.service").write_text(
            "LoadState=not-found\nActiveState=inactive\n"
            "CPUQuotaPerSecUSec=\nMemoryMax=[not set]\n",
            encoding="utf-8")
        report = evidence.report_from_offline(root, generated_at=GENERATED_AT)
        self.assertEqual(report["headroom"]["laya_unit_load_state"], "not-found")
        self.assertEqual(report["units"]["reef-laya.service"]["load_state"], "not-found")
        self.assertTrue(report["units"]["reef-laya.service"]["unavailable"])
        self.assertIsNone(report["headroom"]["laya_cpu_quota_per_sec_usec"])
        self.assertIsNone(report["headroom"]["laya_memory_max_bytes"])
        self.assertIsNone(report["headroom"]["laya_memory_current_bytes"])

    def test_live_capture_reads_proc_and_follow_up_sessions_without_a_bad_id(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[:3] == ["loginctl", "list-sessions", "--no-legend"]:
                return SimpleNamespace(returncode=0, stdout=b"7 1000 reef-admin\nnot-an-id\n")
            return SimpleNamespace(returncode=0, stdout=b"")

        def read_file(path):
            calls.append(path)
            if path == "/proc/meminfo":
                return MEMINFO
            return None

        refused = evidence.capture_live(run=run, read_file=read_file, generated_at=GENERATED_AT)
        self.assertIn("/proc/meminfo", calls)
        self.assertNotIn("/etc/passwd", calls)
        self.assertTrue(refused["sessions"]["ambiguous"])
        self.assertIsNone(refused["sessions"]["ids"])
        self.assertFalse(any(isinstance(command, list) and command[:2] == ["loginctl", "show-session"]
                             for command in calls))

        calls.clear()

        def clean(argv, **kwargs):
            calls.append(argv)
            if argv[:3] == ["loginctl", "list-sessions", "--no-legend"]:
                return SimpleNamespace(returncode=0, stdout=b"7 1000 reef-admin seat0 tty1\n")
            if argv[:3] == ["loginctl", "show-session", "7"]:
                return SimpleNamespace(returncode=0, stdout=SESSION_SHOW.replace("Id=1", "Id=7").encode())
            if argv[:2] == ["systemctl", "show"]:
                return SimpleNamespace(returncode=0, stdout=CORE_SHOW.encode())
            if argv[:3] == ["systemctl", "--user", "show"]:
                return SimpleNamespace(returncode=0, stdout=LAYA_SHOW.encode())
            if argv[0] == "ps":
                return SimpleNamespace(returncode=0, stdout=PROCESSES.encode())
            if argv[0] == "df":
                return SimpleNamespace(returncode=0, stdout=DF.encode())
            if argv[0] == "du":
                return SimpleNamespace(returncode=0, stdout=b"12345\t/var/lib/reef\n")
            raise AssertionError(argv)

        report = evidence.capture_live(
            run=clean, read_file=lambda path: BOOT_ID + "\n" if path.endswith("boot_id") else (
                PROC_STAT if path.endswith("stat") else MEMINFO),
            disk=[("core", "/var/lib/reef")], generated_at=GENERATED_AT)
        self.assertEqual(report["mode"], "live")
        self.assertFalse(report["native_acceptance"])
        self.assertEqual(report["commands"], evidence.planned_commands(
            "reef-core.service", "reef-laya.service", session_ids=["7"], disk_paths=["/var/lib/reef"]))
        self.assertEqual(report["sessions"]["ids"], ["7"])
        self.assertEqual(report["disk_usage"], [{"label": "core", "bytes": 12345, "path": "/var/lib/reef"}])
        self.assertEqual(report["headroom"]["os_available_bytes"], 3072000000)
        self.assertTrue(all(evidence.command_allowed(command) for command in report["commands"]))
        with self.assertRaises(ValueError):
            evidence.read_host_file("/etc/passwd")
        self.assertEqual(evidence.host_file_key("/proc/meminfo"), "meminfo")

    def _fixture_directory(self):
        import tempfile
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name


class MainTests(unittest.TestCase):
    def test_offline_main_writes_a_private_report_and_ignores_provider_environment(self):
        import tempfile
        fixture = tempfile.TemporaryDirectory()
        output_parent = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.addCleanup(output_parent.cleanup)
        root = Path(fixture.name)
        write_fixture(root)
        output = Path(output_parent.name) / "report.json"
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-secret"}), \
                mock.patch.object(evidence.subprocess, "run", side_effect=AssertionError("host command")):
            status = evidence.main(["--offline", str(root), "--output", str(output), "--generated-at", GENERATED_AT])
        self.assertEqual(status, 0)
        text = output.read_text(encoding="utf-8")
        self.assertNotIn("sk-test-secret", text)
        self.assertNotIn("OPENAI_API_KEY", text)
        self.assertEqual(json.loads(text)["generated_at"], GENERATED_AT)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(evidence.main(["--offline", str(root), "--output", str(output), "--generated-at", GENERATED_AT]), 2)
        inside = root / "inside.json"
        self.assertEqual(evidence.main(["--offline", str(root), "--output", str(inside), "--generated-at", GENERATED_AT]), 2)
        self.assertFalse(inside.exists())

    def test_dry_run_lists_commands_without_reading_the_host(self):
        import tempfile
        output_parent = tempfile.TemporaryDirectory()
        self.addCleanup(output_parent.cleanup)
        output = Path(output_parent.name) / "plan.json"
        with mock.patch.object(evidence.subprocess, "run", side_effect=AssertionError("host command")):
            status = evidence.main(["--dry-run", "--output", str(output), "--generated-at", GENERATED_AT])
        self.assertEqual(status, 0)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["mode"], "dry-run")
        self.assertFalse(report["native_acceptance"])
        self.assertEqual(len(report["commands"]), 5)
        self.assertEqual(report["commands"][1][:5],
                         ["systemctl", "--user", "show", "reef-laya.service", "--no-pager"])
        self.assertNotIn("headroom", report)
        self.assertTrue(all(value == "not_assessed" for value in report["checklist"].values()))
        with self.assertRaises(SystemExit) as caught:
            evidence.main(["--output", str(output)])
        self.assertEqual(caught.exception.code, 2)
        disk_plan = Path(output_parent.name) / "disk-plan.json"
        with mock.patch.object(evidence.subprocess, "run", side_effect=AssertionError("host command")):
            status = evidence.main(["--dry-run", "--disk-path", "core=/var/lib/reef data",
                                    "--output", str(disk_plan), "--generated-at", GENERATED_AT])
        self.assertEqual(status, 0)
        preview = json.loads(disk_plan.read_text(encoding="utf-8"))
        self.assertEqual(preview["commands"][-1], ["du", "-s", "-B1", "-x", "--", "/var/lib/reef data"])
        self.assertNotIn("headroom", preview)
        with self.assertRaises(SystemExit) as caught:
            evidence.main(["--dry-run", "--confirm-live", "--output", str(output)])
        self.assertEqual(caught.exception.code, 2)

    def test_redirected_or_oversized_captures_are_refused(self):
        import tempfile
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        root = Path(fixture.name)
        (root / "meminfo").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):
            evidence.report_from_offline(root, generated_at=GENERATED_AT)
        (root / "meminfo").unlink()
        (root / "meminfo").write_text("x" * (evidence.CAPTURE_LIMIT + 1), encoding="utf-8")
        with self.assertRaises(ValueError):
            evidence.report_from_offline(root, generated_at=GENERATED_AT)

    def test_prior_report_comparison_is_attached_and_a_foreign_file_is_refused(self):
        import tempfile
        fixture = tempfile.TemporaryDirectory()
        output_parent = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.addCleanup(output_parent.cleanup)
        root = Path(fixture.name)
        write_fixture(root)
        prior = Path(output_parent.name) / "prior.json"
        output = Path(output_parent.name) / "after.json"
        evidence.main(["--offline", str(root), "--output", str(prior), "--generated-at", "2026-12-05T13:00:00Z"])
        prior_report = json.loads(prior.read_text(encoding="utf-8"))
        prior_report["boot"]["boot_id"] = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        prior.write_text(json.dumps(prior_report), encoding="utf-8")
        status = evidence.main(["--offline", str(root), "--prior", str(prior), "--output", str(output),
                                "--generated-at", GENERATED_AT])
        self.assertEqual(status, 0)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertTrue(report["boot_comparison"]["boot_id_changed"])
        self.assertEqual(report["boot_comparison"]["acceptance"], "not_assessed")
        foreign = Path(output_parent.name) / "foreign.json"
        foreign.write_text('{"format":"other"}\n', encoding="utf-8")
        self.assertEqual(evidence.main(["--offline", str(root), "--prior", str(foreign), "--output",
                                        str(Path(output_parent.name) / "rejected.json"),
                                        "--generated-at", GENERATED_AT]), 2)

    def test_host_meminfo_allowlist_reads_proc_when_present(self):
        if not Path("/proc/meminfo").is_file():
            self.skipTest("proc meminfo is unavailable")
        text = evidence.read_host_file("/proc/meminfo")
        self.assertIn("MemTotal", text)


if __name__ == "__main__":
    unittest.main()
