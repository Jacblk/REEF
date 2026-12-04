"""Verify process identity and measurement interpretation without model inference."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools import benchmark_laya as benchmark


class BenchmarkMeasurementsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "sys/kernel/random").mkdir(parents=True)
        (self.root / "sys/kernel/random/boot_id").write_text("test-boot\n")
        self.directory = self.root / "1234"
        self.directory.mkdir()
        (self.directory / "status").write_text("Name:\ttest\nVmRSS:\t1200 kB\nVmHWM:\t1400 kB\n")
        self.write_stat()

    def write_stat(self, start=99):
        fields = ["S"] + ["0"] * 49
        fields[11], fields[12] = "123", "27"
        fields[13], fields[14] = "10000", "20000"  # Child CPU must not be charged.
        fields[19] = str(start)
        (self.directory / "stat").write_text("1234 (model worker) child) " + " ".join(fields))

    def test_process_times_exclude_children_and_memory_keeps_rss_distinct_from_hwm(self):
        probe = benchmark.ProcessProbe(1234, proc_root=self.root, ticks_per_second=100)
        sample = probe.sample()
        self.assertEqual(sample["identity"], {"pid": 1234, "start_ticks": 99, "boot_id": "test-boot"})
        self.assertEqual((sample["user_seconds"], sample["system_seconds"]), (1.23, .27))
        self.assertEqual((sample["rss_bytes"], sample["kernel_hwm_bytes"]), (1200 * 1024, 1400 * 1024))

    def test_pid_reuse_refuses_to_mix_observations(self):
        probe = benchmark.ProcessProbe(1234, proc_root=self.root, ticks_per_second=100)
        original = probe.sample()
        self.write_stat(start=101)
        with self.assertRaisesRegex(benchmark.MeasurementError, "identity_changed"):
            probe.sample()
        self.assertEqual(probe.identity, original["identity"])

    def test_service_exit_refuses_a_fabricated_zero_memory_sample(self):
        probe = benchmark.ProcessProbe(1234, proc_root=self.root, ticks_per_second=100)
        probe.sample()
        (self.directory / "status").unlink()
        with self.assertRaisesRegex(benchmark.MeasurementError, "observation_unavailable"):
            probe.sample()

    def test_fast_abstentions_do_not_improve_success_latency_and_percentiles_use_nearest_rank(self):
        records = [{"result": {"status": "selected", "reason": "model_selection"},
                    "end_to_end_seconds": seconds, "server_elapsed_seconds": seconds - .01,
                    "service_cpu_seconds": .1} for seconds in range(1, 21)]
        records.insert(0, {"result": {"status": "abstained", "reason": "local_service_unavailable"},
                           "end_to_end_seconds": .001, "server_elapsed_seconds": None,
                           "service_cpu_seconds": 0})
        summary = benchmark.summarize(records)
        self.assertEqual((summary["selected"], summary["abstained"]), (20, 1))
        self.assertEqual(summary["end_to_end_selected"],
                         {"count": 20, "p50_seconds": 10, "p95_seconds": 19, "max_seconds": 20})
        self.assertEqual(summary["server_elapsed_all"]["count"], 20)

    def test_health_endpoint_rejects_external_addresses_and_invalid_ports(self):
        for endpoint in ("http://example.com", "http://192.0.2.1", "http://127.0.0.1:0",
                         "http://127.0.0.1/redirect", "http://user@127.0.0.1", "http://127.0.0.1\n"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                benchmark.local_address(endpoint)
        self.assertEqual(benchmark.local_address("http://[::1]:2345/v1/decision"), ("::1", 2345))

    def test_health_preserves_startup_and_warmup_without_requiring_optional_fields(self):
        health = {"ready": True, "model": {"id": "fixture"}, "device": "cpu", "threads": 2, "pid": 1234}
        with mock.patch.object(benchmark.http.client, "HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(health).encode()
            observed = benchmark.read_health("http://127.0.0.1:8766", 1)
            self.assertIsNone(observed["startup_seconds"])
            self.assertIsNone(observed["warmed_up"])
            response.read.return_value = json.dumps({**health, "startup_seconds": 3.25, "warmed_up": False}).encode()
            observed = benchmark.read_health("http://127.0.0.1:8766", 1)
            self.assertEqual(observed["startup_seconds"], 3.25)
            self.assertIs(observed["warmed_up"], False)
            for field, value in (("startup_seconds", float("nan")), ("startup_seconds", float("inf")),
                                 ("startup_seconds", -1), ("startup_seconds", True),
                                 ("startup_seconds", None), ("warmed_up", 1), ("warmed_up", "false")):
                response.read.return_value = json.dumps({**health, field: value}).encode()
                with self.subTest(field=field, value=value), self.assertRaises(benchmark.MeasurementError):
                    benchmark.read_health("http://127.0.0.1:8766", 1)

    def test_warmup_transition_does_not_invalidate_benchmark_but_deployment_change_does(self):
        health = {"ready": True, "model": {"id": "fixture"}, "device": "cpu", "threads": 2,
                  "pid": 1234, "startup_seconds": 3.25, "warmed_up": False}
        probe = benchmark.ProcessProbe(1234, proc_root=self.root, ticks_per_second=100)

        def measured(adapter, process, projection, *, workload, phase, index):
            return {"workload": workload, "phase": phase, "index": index,
                    "result": {"status": "selected", "reason": "fixture"},
                    "end_to_end_seconds": .1, "server_elapsed_seconds": .09,
                    "service_cpu_seconds": 0, "observed_peak_rss_bytes": 1200 * 1024}

        with mock.patch.object(benchmark, "host_info", return_value={}), \
                mock.patch.object(benchmark, "ProcessProbe", return_value=probe), \
                mock.patch.object(benchmark, "measure", side_effect=measured), \
                mock.patch.object(benchmark.os, "sched_getaffinity", return_value={0, 1}, create=True), \
                mock.patch.object(benchmark, "read_health") as read:
            read.side_effect = [health, {**health, "warmed_up": True}]
            report = benchmark.run_benchmark("http://127.0.0.1:8766", 1, 1, None)
            self.assertEqual(report["status"], "complete", report.get("error"))
            self.assertIs(report["health_before"]["warmed_up"], False)
            self.assertIs(report["health_after"]["warmed_up"], True)
            read.side_effect = [health, {**health, "threads": 4, "warmed_up": True}]
            report = benchmark.run_benchmark("http://127.0.0.1:8766", 1, 1, None)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["error"]["message"], "deployment_health_changed")


if __name__ == "__main__":
    unittest.main()
