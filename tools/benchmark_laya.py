"""Measure a running local decision service using synthetic requests on Linux.

This script does not start a model, download weights or allocate member resources.
The first request is measured separately; it is not a process cold-start test.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import time
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent.parent
SAMPLE_INTERVAL_SECONDS = .01
DEPLOYMENT_FIELDS = ("ready", "model", "device", "threads", "pid")
CANDIDATES = [
    {"id": "admit_oldest", "description": "Admit the oldest eligible request using one available slot."},
    {"id": "admit_other", "description": "Admit another eligible request within the same fair rotation."},
    {"id": "wait", "description": "Keep requests queued until a permitted slot becomes available."},
    {"id": "request_details", "description": "Ask for missing resource requirements without allocating a slot."},
]


class MeasurementError(RuntimeError):
    """Process identity or resource observations cannot support the measurement."""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def local_address(endpoint):
    """Validate health access independently, without proxies or redirects."""
    if not endpoint.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in endpoint):
        raise ValueError("A numeric loopback HTTP endpoint is required")
    parsed = urlsplit(endpoint)
    try:
        address = ipaddress.ip_address(parsed.hostname or "")
        port = 80 if parsed.port is None else parsed.port
    except ValueError:
        raise ValueError("A numeric loopback HTTP endpoint is required") from None
    if (parsed.scheme != "http" or not address.is_loopback or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.path not in ("", "/", "/v1/decision") or not 1 <= port <= 65535):
        raise ValueError("A numeric loopback HTTP endpoint is required")
    return str(address), port


def _http_health(endpoint, timeout_seconds):
    host, port = local_address(endpoint)
    connection = http.client.HTTPConnection(host, port, timeout=timeout_seconds)
    try:
        connection.request("GET", "/health", headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(8193)
        if response.status != 200 or len(raw) > 8192:
            raise MeasurementError("health_response_unavailable")
        return json.loads(raw)
    finally:
        connection.close()


def read_health(endpoint, timeout_seconds):
    if endpoint.startswith("unix://"):
        from reef.core import LocalDecisionAdapter
        health = LocalDecisionAdapter(endpoint, timeout_seconds=timeout_seconds).health()
    else:
        health = _http_health(endpoint, timeout_seconds)
    if (type(health) is not dict or health.get("ready") is not True
            or type(health.get("pid")) is not int or health["pid"] <= 0
            or type(health.get("model")) is not dict
            or type(health.get("device")) is not str
            or type(health.get("threads")) is not int or health["threads"] <= 0):
        raise MeasurementError("health_response_invalid")
    if "startup_seconds" in health and (type(health["startup_seconds"]) not in (int, float)
            or not math.isfinite(health["startup_seconds"]) or health["startup_seconds"] < 0):
        raise MeasurementError("health_startup_seconds_invalid")
    if "warmed_up" in health and type(health["warmed_up"]) is not bool:
        raise MeasurementError("health_warmed_up_invalid")
    return {**{key: health[key] for key in DEPLOYMENT_FIELDS},
            "startup_seconds": health.get("startup_seconds"), "warmed_up": health.get("warmed_up")}


def proc_stat(path):
    """Read process times, excluding child-process times, despite spaces in comm."""
    raw = path.read_text(encoding="utf-8")
    fields = raw.rsplit(")", 1)[1].split()  # fields[0] is field 3 (state).
    return {"user_ticks": int(fields[11]), "system_ticks": int(fields[12]),
            "start_ticks": int(fields[19])}


def kib_fields(path, wanted):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition(":")
        if separator and name in wanted:
            fields = value.split()
            if len(fields) != 2 or fields[1] != "kB" or int(fields[0]) < 0:
                raise MeasurementError("invalid_memory_observation")
            result[name] = int(fields[0]) * 1024
    if set(result) != set(wanted):
        raise MeasurementError("missing_memory_observation")
    return result


class ProcessProbe:
    """Read one process incarnation; reject exit, PID reuse or cross-read races."""

    def __init__(self, pid, *, proc_root=Path("/proc"), ticks_per_second=None):
        self.pid, self.root = pid, Path(proc_root)
        self.ticks_per_second = ticks_per_second or os.sysconf("SC_CLK_TCK")
        self.boot_id = (self.root / "sys/kernel/random/boot_id").read_text().strip()
        self.identity = None

    def sample(self):
        directory = self.root / str(self.pid)
        try:
            before = proc_stat(directory / "stat")
            memory = kib_fields(directory / "status", {"VmRSS", "VmHWM"})
            after = proc_stat(directory / "stat")
            identity = {"pid": self.pid, "start_ticks": after["start_ticks"], "boot_id": self.boot_id}
            if (before["start_ticks"] != after["start_ticks"]
                    or self.identity is not None and identity != self.identity):
                raise MeasurementError("service_process_identity_changed")
            self.identity = identity
            return {"identity": dict(identity), "rss_bytes": memory["VmRSS"],
                    "kernel_hwm_bytes": memory["VmHWM"],
                    "user_seconds": after["user_ticks"] / self.ticks_per_second,
                    "system_seconds": after["system_ticks"] / self.ticks_per_second}
        except (OSError, ValueError, IndexError) as error:
            raise MeasurementError("service_process_observation_unavailable") from error


class MemoryMonitor:
    """Sample service RSS during a request; retain any observation failure."""

    def __init__(self, probe):
        self.probe = probe
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.peak = self.high_water = self.samples = 0
        self.error = None

    def _run(self):
        while not self.stop.is_set():
            try:
                observed = self.probe.sample()
                self.peak = max(self.peak, observed["rss_bytes"])
                self.high_water = max(self.high_water, observed["kernel_hwm_bytes"])
                self.samples += 1
            except MeasurementError as error:
                self.error = str(error)
                return
            self.stop.wait(SAMPLE_INTERVAL_SECONDS)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()


def workloads():
    base = {"synthetic": True, "resource": "turn_slot", "free_slots": 1,
            "minimum_slots": 1, "request_age_seconds": 12, "deferral_permitted": True}
    note = "A ready request may wait while another turn finishes. Existing grants stay valid."
    return {"short": base,
            "medium": {**base, "synthetic_notes": " ".join([note] * 5)},
            "long": {**base, "synthetic_notes": " ".join([note] * 15)}}


def latency(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "p50_seconds": None, "p95_seconds": None, "max_seconds": None}
    return {"count": len(ordered),
            "p50_seconds": ordered[math.ceil(.50 * len(ordered)) - 1],
            "p95_seconds": ordered[math.ceil(.95 * len(ordered)) - 1],
            "max_seconds": ordered[-1]}


def summarize(records):
    selected = [item for item in records if item["result"]["status"] == "selected"]
    return {"samples": len(records), "selected": len(selected), "abstained": len(records) - len(selected),
            "reasons": dict(Counter(item["result"]["reason"] for item in records)),
            "end_to_end_all": latency([item["end_to_end_seconds"] for item in records]),
            "end_to_end_selected": latency([item["end_to_end_seconds"] for item in selected]),
            "server_elapsed_all": latency([item["server_elapsed_seconds"] for item in records
                                           if item["server_elapsed_seconds"] is not None]),
            "server_elapsed_selected": latency([item["server_elapsed_seconds"] for item in selected
                                                if item["server_elapsed_seconds"] is not None]),
            "service_cpu_seconds": sum(item["service_cpu_seconds"] for item in records)}


def measure(adapter, probe, projection, *, workload, phase, index):
    before = probe.sample()
    started_at = timestamp()
    with MemoryMonitor(probe) as monitor:
        started = time.perf_counter()
        result = adapter.evaluate(projection, CANDIDATES, purpose="synthetic_resource_benchmark",
                                  snapshot_revision=f"{workload}-{phase}-{index}",
                                  policy_revision="synthetic-policy-v1")
        elapsed = time.perf_counter() - started
    after = probe.sample()
    if monitor.error:
        raise MeasurementError(monitor.error)
    cpu = ((after["user_seconds"] - before["user_seconds"])
           + (after["system_seconds"] - before["system_seconds"]))
    if cpu < 0:
        raise MeasurementError("service_cpu_counter_regressed")
    # Local adapter failures synthesize elapsed_seconds; that is not server time.
    server_elapsed = None if result["reason"].startswith("local_") else result["elapsed_seconds"]
    return {"workload": workload, "phase": phase, "index": index, "started_at_utc": started_at,
            "end_to_end_seconds": elapsed, "server_elapsed_seconds": server_elapsed,
            "result": result, "process_before": before, "process_after": after,
            "observed_peak_rss_bytes": max(before["rss_bytes"], after["rss_bytes"], monitor.peak),
            "kernel_hwm_bytes": max(before["kernel_hwm_bytes"], after["kernel_hwm_bytes"], monitor.high_water),
            "rss_samples": monitor.samples + 2, "service_cpu_seconds": cpu,
            "service_cpu_percent_of_one_core": cpu / elapsed * 100 if elapsed else None}


def host_info():
    cpu = Path("/proc/cpuinfo").read_text(encoding="utf-8")
    models = sorted({line.partition(":")[2].strip() for line in cpu.splitlines()
                     if line.partition(":")[0].strip() in {"model name", "Hardware"}})
    return {"system": platform.system(), "release": platform.release(), "machine": platform.machine(),
            "python": platform.python_version(), "logical_cpu_count": os.cpu_count(), "cpu_models": models,
            "benchmark_cpu_affinity": sorted(os.sched_getaffinity(0)),
            "host_memory_bytes": kib_fields(Path("/proc/meminfo"), {"MemTotal", "MemAvailable"})}


def run_benchmark(endpoint, samples, timeout_seconds, adapter):
    report = {"format": "reef-local-decision-benchmark-v1", "started_at_utc": timestamp(),
              "timestamp_source": "UTC system clock; durations use monotonic perf_counter",
              "status": "failed", "endpoint": endpoint, "samples_per_workload": samples,
              "warmups_per_workload": 3, "rss_sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
              "candidates": CANDIDATES, "workloads": workloads(), "requests": [],
              "notes": ["All inputs are synthetic; selected means protocol success, not decision accuracy.",
                        "First request is not a model-process cold start or model-loading measurement.",
                        "RAM and CPU refer to the service PID, including its threads, excluding children and the client.",
                        "Kernel VmHWM covers the process lifetime and may predate this benchmark.",
                        "RSS polling may miss peaks; host MemAvailable is distinct from service RSS.",
                        "Process CPU may include unrelated concurrent requests; use an otherwise idle service.",
                        "Actual tokenizer counts are retained in each response usage; no token estimate is claimed.",
                        "Percentiles use nearest rank; warmups and the first request are excluded from steady summaries."]}
    try:
        report["host"] = host_info()
        report["health_before"] = read_health(endpoint, timeout_seconds)
        probe = ProcessProbe(report["health_before"]["pid"])
        report["process_clock_ticks_per_second"] = probe.ticks_per_second
        report["service_cpu_affinity"] = sorted(os.sched_getaffinity(probe.pid))
        report["baseline_process"] = probe.sample()
        for workload, projection in report["workloads"].items():
            phases = [("warmup", 3), ("sample", samples)]
            if workload == "short":
                phases.insert(0, ("first_request", 1))
            for phase, count in phases:
                for index in range(count):
                    report["requests"].append(measure(adapter, probe, projection, workload=workload,
                                                      phase=phase, index=index))
        report["final_process"] = probe.sample()
        report["health_after"] = read_health(endpoint, timeout_seconds)
        if any(report["health_after"][key] != report["health_before"][key] for key in DEPLOYMENT_FIELDS):
            raise MeasurementError("deployment_health_changed")
        # Verify identity after the final HTTP request too.
        report["final_process"] = probe.sample()
        report["summary"] = {name: summarize([r for r in report["requests"]
                              if r["workload"] == name and r["phase"] == "sample"])
                             for name in report["workloads"]}
        report["memory"] = {"baseline_rss_bytes": report["baseline_process"]["rss_bytes"],
                            "resident_rss_bytes": report["final_process"]["rss_bytes"],
                            "observed_peak_rss_bytes": max(report["baseline_process"]["rss_bytes"],
                                report["final_process"]["rss_bytes"],
                                *(r["observed_peak_rss_bytes"] for r in report["requests"])),
                            "kernel_hwm_bytes": report["final_process"]["kernel_hwm_bytes"]}
        report["cpu"] = {"user_seconds": report["final_process"]["user_seconds"] - report["baseline_process"]["user_seconds"],
                         "system_seconds": report["final_process"]["system_seconds"] - report["baseline_process"]["system_seconds"],
                         "request_window_seconds": sum(r["service_cpu_seconds"] for r in report["requests"])}
        report["status"] = "complete"
    except (MeasurementError, OSError, ValueError, http.client.HTTPException) as error:
        report["error"] = {"type": type(error).__name__, "message": str(error)}
    report["finished_at_utc"] = timestamp()
    return report


def bounded_samples(value):
    count = int(value)
    if not 1 <= count <= 200:
        raise argparse.ArgumentTypeError("samples must be between 1 and 200")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Private unix:///path/to/decision.sock endpoint")
    parser.add_argument("--output", type=Path, required=True, help="New JSON report path; existing files are preserved.")
    parser.add_argument("--samples", type=bounded_samples, default=20)
    parser.add_argument("--timeout-seconds", type=float, default=30)
    args = parser.parse_args()
    if platform.system() != "Linux":
        parser.error("This benchmark requires Linux /proc process measurements")
    if args.output.exists():
        parser.error("The output path already exists; choose a new report path")
    sys.path.insert(0, str(ROOT))
    from reef.core import LocalDecisionAdapter
    try:
        adapter = LocalDecisionAdapter(args.endpoint, timeout_seconds=args.timeout_seconds)
    except ValueError as error:
        parser.error(str(error))
    report = run_benchmark(args.endpoint, args.samples, args.timeout_seconds, adapter)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")
    print(json.dumps({"status": report["status"], "report": str(args.output),
                      "recorded_requests": len(report["requests"])}))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
