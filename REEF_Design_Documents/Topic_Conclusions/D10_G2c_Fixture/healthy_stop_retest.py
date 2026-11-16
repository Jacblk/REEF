"""Run one healthy child using the consumed G2-c grant as the rotation input."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import traceback
import uuid


HERE = Path(__file__).resolve().parent
COORDINATOR_SHA = "e50bab1f6504c65ceae09b4707b81e77fb53a44e8fa5efc97f9fd0a743b7b727"
if hashlib.sha256((HERE / "coordinator.py").read_bytes()).hexdigest() != COORDINATOR_SHA:
    raise ValueError("The shared G2-c coordinator source changed.")
sys.path.insert(0, str(HERE))
import coordinator as c
from healthy_ssh_probes import Health


PRIOR = "6c282f4f-b1a0-4e49-9b1d-9737a1cc877a"
PRIOR_POLICY = "512ad2ff1e8001927415bcc0b906f3e716e544d0bc14a374f0ed88b953e8d46e"
PRIOR_UNIT = "eecbc55924b79abf88e33afd5b2c0effcace85cfe5c0c4ecbfa3297455fb1eb5"
PRIOR_RECORDS = {
    "claim": "f77be749e2283e3aaff96dbc54951fab4de444dec8d3fab162350c08d908a84c",
    "target": "b4cc06bb436efd06ac786540382a5815ce4a147a402f5e3eccfec9b1212db1cf",
}


def preflight(driver):
    # Bind the archived helper to the specifically identified, already consumed grant.
    c.OLD = PRIOR
    c.EXPECTED = {**c.EXPECTED, c.AUTH: PRIOR_POLICY, c.UNIT: PRIOR_UNIT}
    result = c.preflight(driver)
    result["prior_records"] = {key: c.sha(data) for key, data in c.records(PRIOR).items()}
    c.require(result["prior_records"] == PRIOR_RECORDS, "Previous healthy grant records changed")
    for name in ("coordinator.py", "driver.py", "healthy_ssh_probes.py", Path(__file__).name):
        source = HERE / name
        result["paths_sha256"][str(source)] = c.sha(c.data_at(source))
    return result


def stop_or_rescue(proc, row, grant):
    if proc.poll() is not None:
        return
    row["cancelled_driver_at"] = c.stamp()
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=33)
    except subprocess.TimeoutExpired:
        row["driver_watchdog"] = "Restricted cancellation deadline expired"
        with ExitStack() as stack:
            c.identify(stack, grant, row["run"], proc)
            row["emergency_broker_stop"] = c.command([str(c.CLIENT)], operator=True)
        proc.wait(timeout=15)


def collect(directory, proc, grant, row):
    records = c.records(grant)
    row["final_records_sha256"] = {k: c.sha(v) for k, v in records.items()}
    claim = json.loads(records["claim"])
    c.require(claim["boot_id"] == c.BOOT and claim["grant_uuid"] == grant and
              claim["driver_pid"] == proc.pid, "Unrelated native evidence")
    digest, native = c.collect_native(directory, claim["run"], claim)
    row["native_archive_sha256"] = digest
    row["driver_messages"] = c.messages(directory / "driver.stdout")
    final = row["driver_messages"][-1]
    c.require(final["archive_sha256"] == digest and final["run"] == claim["run"] and
              final["branch"] == "benign" and final["grant_uuid"] == grant and
              final["native_pass"] == native["native_pass"], "Native receipt mismatch")
    row["native_pass"] = native["native_pass"]
    row["native_verdicts"] = native["verdicts"]


def healthy_child(directory, driver, grant, health, row):
    initial = c.status_or_invalid("STATUS")
    row["unclaimed_status"] = initial
    c.require(initial["returncode"] == 0 and json.loads(initial["stdout"]) ==
              {"ok": True, "status": "unclaimed"}, "New grant is not unclaimed")
    row["prelaunch"] = c.idle()
    health.check()
    log = directory / "driver.stdout"
    with log.open("xb") as out, (directory / "driver.stderr").open("xb") as err:
        health.phase = "driver_active"
        row["launch_requested"] = c.stamp()
        proc = c.enter_restricted_driver(driver, "benign", grant, out, err)
        row["driver_pid"] = proc.pid
        try:
            run = c.wait_ready(log, proc, health, grant, "benign", row)
            with ExitStack() as stack:
                poll, target = c.identify(stack, grant, run, proc)
                row["target"] = target
                c.save(directory / "target-observed.json", target)
                health.phase = "healthy_child"
                health.pre_stop()
                rejected = c.status_or_invalid("STOP other-child")
                row["wrong_target"] = rejected
                c.require(rejected["returncode"] == 0 and json.loads(rejected["stdout"]) ==
                          {"ok": False, "status": "invalid-request"} and not poll.poll(0),
                          "Named-target negative control failed")
                try:
                    c.stop_measured(directory, health, poll, row)
                finally:
                    if row.get("stop", {}).get("pidfd_readable"):
                        proc.wait(timeout=30)
        finally:
            try:
                stop_or_rescue(proc, row, grant)
            finally:
                row["driver_returncode"] = proc.poll()
                if row.get("stop", {}).get("pidfd_readable"):
                    try:
                        health.trailing()
                    except Exception as error:
                        row["trailing_error"] = repr(error)
                try:
                    collect(directory, proc, grant, row)
                except Exception as error:
                    row["native_collection_error"] = repr(error)
        c.require(proc.returncode == 0 and row.get("native_pass") is True and
                  "cancelled_driver_at" not in row and "native_collection_error" not in row,
                  "Native stop, resource checks or evidence verification failed")


def coordinate(args):
    directory = args.output_dir / "benign"
    driver = HERE / "healthy_stop_retest_driver.py"
    c.require(args.output_dir.parent == c.STORE and args.output_dir.name.startswith("g2c-healthy-"),
              "Expected fresh private evidence directory under the G2-b store")
    grant = args.grant
    c.require(str(uuid.UUID(grant)) == grant and uuid.UUID(grant).version == 4 and
              grant != PRIOR, "Expected a fresh UUID4 grant")
    c.check_path(c.STORE, True)
    c.same_host()
    os.umask(0o077)
    args.output_dir.mkdir(mode=0o700)
    directory.mkdir(mode=0o700)
    row = {"branch": "benign", "grant_uuid": grant, "start": c.stamp()}
    result = {"ok": False, "output_dir": str(args.output_dir), "branches": {"benign": row}}
    rotation = health = None
    try:
        result["preflight"] = preflight(driver)
        health = Health(directory, args.remote_port, args.token)
        health.start()
        health.baseline()
        row["baseline_completed"] = c.stamp()
        rotation = c.rotate(PRIOR, grant, PRIOR_RECORDS, PRIOR_POLICY, PRIOR_UNIT, directory)
        row["grant_installed"] = {key: rotation[key] for key in ("policy_sha256", "unit_sha256")}
        c.save(args.output_dir / "coordinator.json", result)
        healthy_child(directory, driver, grant, health, row)
    except Exception as error:
        result.update(error=repr(error), traceback=traceback.format_exc(limit=8))
    finally:
        if health:
            try:
                health.close()
                row["protected_verdicts"] = health.verdicts
                row["protected_pass"] = health.passed
            except Exception as error:
                row["health_close_error"] = repr(error)
        if rotation:
            row["grant_closeout"] = c.close_unused(directory, grant, PRIOR, rotation, PRIOR_RECORDS)
        try:
            row["outer_identity_after"] = c.same_host()
            row["groups_after"] = {p.name: c.group(p) for p in (c.LEAF, c.OBSERVER)}
            expected_ids = {"workload": [29, 5256], "observer": [29, 5205]}
            row["empty_groups_after"] = all(
                group["id"] == expected_ids[name] and not group["members"] and
                group["tasks"] == group["populated"] == 0
                for name, group in row["groups_after"].items())
            c.require({k: c.sha(v) for k, v in c.records(PRIOR).items()} == PRIOR_RECORDS,
                      "Prior authority records changed")
            if row.get("native_pass"):
                c.require(c.sha(c.data_at(c.AUTH)) == rotation["policy_sha256"] and
                          c.sha(c.data_at(c.UNIT)) == rotation["unit_sha256"] and
                          {k: c.sha(v) for k, v in c.records(grant).items()} == row["final_records_sha256"],
                          "Consumed authority or registered evidence changed")
                row["effective_gate_after"] = c.service(grant)
        except Exception as error:
            row["closeout_error"] = repr(error)
        result["ok"] = bool("error" not in result and row.get("protected_pass") and
                            row.get("native_pass") and row.get("empty_groups_after") and
                            row.get("grant_closeout", {}).get("status") == "Consumed grant retained" and
                            not any(k.endswith("_error") for k in row))
        row["finish"] = c.stamp()
        c.save(directory / "observations.json", row)
        c.save(args.output_dir / "coordinator.json", result)
    print(json.dumps({k: result[k] for k in ("ok", "output_dir", "error") if k in result}), flush=True)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--grant", required=True)
    parser.add_argument("--remote-port", type=int, required=True)
    parser.add_argument("--token", required=True)
    sys.exit(coordinate(parser.parse_args()))
