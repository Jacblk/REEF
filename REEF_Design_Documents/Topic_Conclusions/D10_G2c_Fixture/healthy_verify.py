"""Recompute the healthy-stop retest from transported bytes and both probe endpoints."""

import argparse
import base64
from collections import Counter
from datetime import datetime
import hashlib
import hmac
import io
import json
from pathlib import Path, PurePosixPath
import re
import zipfile


SESSION = "authenticated_session"
FRESH = "fresh_admission"
NS_MS = 1_000_000
GAP = {SESSION: 750 * NS_MS, FRESH: 3000 * NS_MS}
REPLY_LIMIT = 500 * NS_MS
BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def jsonl(raw):
    return [json.loads(line) for line in raw.splitlines()]


def zipped(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        require(len(set(names)) == len(names), "Duplicate archive paths")
        for name in names:
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts and ":" not in name
                    and "\\" not in name and name == str(path), "Unsafe archive path")
        require(sum(x.file_size for x in z.infolist()) <= 64 * 1024**2, "Archive exceeds limit")
        return {name: z.read(name) for name in names}


def check_transfer(root, result):
    session = read(root / "session.json")
    raw = (root / "reef-transfer.zip").read_bytes()
    require(len(raw) == session["bytes"] and sha(raw) == session["archive_sha256"], "Transfer hash or size mismatch")
    files = zipped(raw)
    require(set(files) == {"process.json", *[x.relative_to(root).as_posix()
            for x in (root / "reef").rglob("*") if x.is_file()]}, "Loose and transferred member sets differ")
    for name, data in files.items():
        require((root / name).read_bytes() == data, "Loose file differs: " + name)
    process = json.loads(files["process.json"])
    result.update(transfer_sha256=sha(raw), transfer_members=len(files),
                  process_exit=process["exit"], ssh_exit=session["ssh_exit"], runner_exit=session["runner_exit"])
    require(session["runner_exit"] == session["ssh_exit"] == process["exit"], "Inconsistent transport exit codes")
    native = files.get("reef/benign/evidence.zip")
    if native is None:
        return {}
    members = zipped(native)
    manifest = json.loads(members["manifest.json"])
    entries = manifest["files"]
    require(manifest["algorithm"] == "SHA-256" and set(members) == {"manifest.json", *entries},
            "Native member list differs from the manifest")
    for name, info in entries.items():
        data = members[name]
        require(info == {"bytes": len(data), "sha256": sha(data)}, "Incorrect native digest: " + name)
    require(files["reef/benign/evidence.sha256"].decode().split()[0] == sha(native)
            and files["reef/benign/result.json"] == members["result.json"], "Native receipt or result differs")
    result.update(native_archive_sha256=sha(native), native_payloads=len(entries))
    return members


def ns(stamp):
    require(datetime.fromisoformat(stamp["utc"]).utcoffset() is not None, "Missing UTC offset")
    value = stamp["monotonic_ns"]
    require(type(value) is int and value > 0, "Invalid monotonic timestamp")
    return value


def hmac_tag(key, *fields):
    raw = (json.dumps(fields, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
    return hmac.new(key, raw, hashlib.sha256).hexdigest()


def echoed(root, rows):
    key = bytes.fromhex((root / "protocol-key.hex").read_text().strip())
    require(len(key) == 32, "Incorrect trial key size")
    win = jsonl((root / "windows-echo.jsonl").read_bytes())
    accepted = [w for w in win if w["event"] == "accepted"]
    pairs = [w for w in win if w["event"] == "pair"]
    good = [r for r in rows if r["ok"]]
    require(len(accepted) == 1 and accepted[0]["peer"][0] == accepted[0]["local"][0] == "127.0.0.1",
            "A single Windows responder connection was not established")
    require(len(pairs) == len({p["seq"] for p in pairs}), "Repeated Windows sequence")
    by_seq = {p["seq"]: p for p in pairs}
    prior_host_ns = 0
    nonces = set()
    for row in good:
        seq = row["seq"]
        peer = by_seq[seq]
        require(peer["request_hex"] == row["request_hex"] and peer["response_hex"] == row["response_hex"],
                "Windows and Reef wire bytes differ at sequence " + str(seq))
        request, reply = (json.loads(bytes.fromhex(row[k])) for k in ("request_hex", "response_hex"))
        tick = ns(peer["received"])
        nonce = request["nonce"]
        require(len(bytes.fromhex(nonce)) == 16 and nonce not in nonces and tick > prior_host_ns,
                "Repeated nonce or Windows timestamp")
        require(request == {"seq": seq, "nonce": nonce, "mac": hmac_tag(key, "request", seq, nonce)}
                and reply == {"seq": seq, "nonce": nonce, "host_rx_ns": tick,
                              "mac": hmac_tag(key, "response", seq, nonce, tick)},
                "Cross-endpoint request or response MAC mismatch")
        prior_host_ns = tick
        nonces.add(nonce)
    if len(good) == len(rows):
        require(len(pairs) == len(rows) and not any(w["event"] == "error" for w in win),
                "Extra Windows event or unmatched request")
    return {"windows_accepts":len(accepted), "windows_pairs":len(pairs), "matched_pairs":len(good)}


def grade_stream(root, folder, row, kind):
    rows = jsonl((folder / (kind + ".jsonl")).read_bytes())
    require(bool(rows), "No samples returned")
    gaps = []
    durations = []
    failed = []
    successful = []
    wires = set()
    phase_counts = Counter()
    for i, sample in enumerate(rows):
        require(sample["seq"] == i+1, "Sample sequence is discontinuous")
        start, finish = ns(sample["started"]), ns(sample["finished"])
        gap = start - ns(rows[i-1]["started"]) if i else None
        require(finish >= start and finish-start == sample["duration_ns"] and gap == sample["prior_start_gap_ns"],
                "Duration or gap disagrees with raw timestamps")
        if gap is not None:
            require(gap > 0, "Probe order inverted")
            gaps.append(gap)
        durations.append(finish-start)
        valid = finish-start <= REPLY_LIMIT and "error" not in sample
        if kind == FRESH:
            payload = bytes.fromhex(sample.get("response_hex", ""))
            valid = bool(valid and sample.get("local", [None])[0] == "127.0.0.1"
                         and sample.get("peer") == ["127.0.0.1", 22]
                         and re.fullmatch(rb"SSH-2\.0-[ -~]{1,245}\r\n", payload))
            wires.add(payload.decode("ascii", "backslashreplace").strip())
        require(valid == sample["ok"], "Raw reply disagrees with per-sample verdict")
        if not valid or (gap is not None and gap > GAP[kind]):
            failed.append(i+1)
        if valid:
            successful.append(sample)
            phase_counts[sample["phase"]] += 1
    extras = echoed(root, rows) if kind == SESSION else {"wire_responses":sorted(wires)}
    summary = {"samples":len(rows), "valid_replies":len(successful), "failed_sequences":failed,
               "max_response_ms":max(durations)/NS_MS, "max_start_gap_ms":max(gaps,default=0)/NS_MS,
               "phase_counts":dict(phase_counts), **extras}
    if not row.get("stop") or not row.get("launch_requested"):
        return dict(summary, verdict="fail" if failed else "insufficient", reason="Launch or stop timing missing")
    stop = row["stop"]
    t_launch, t_stop, t_exit = ns(row["launch_requested"]), ns(stop["start"]), ns(stop["pidfd_observed"])
    prior = [r for r in successful if ns(r["finished"]) <= t_stop]
    inside = [r for r in successful if t_stop <= ns(r["started"]) <= t_exit]
    inside_both = [r for r in inside if ns(r["finished"]) <= t_exit]
    after = [r for r in successful if ns(r["started"]) > t_exit]
    bracket = {"last_before":prior[-1]["seq"] if prior else None,
               "started_during":[r["seq"] for r in inside], "completed_during":[r["seq"] for r in inside_both],
               "first_after":after[0]["seq"] if after else None,
               "before_margin_ms":(t_stop-ns(prior[-1]["finished"]))/NS_MS if prior else None,
               "after_margin_ms":(ns(after[0]["started"])-t_exit)/NS_MS if after else None}
    baseline = sum(r["phase"] == "baseline" and ns(r["finished"]) <= t_launch for r in successful)
    healthy = sum(r["phase"] == "healthy_child" and t_launch < ns(r["started"]) and ns(r["finished"]) < t_stop
                  for r in successful)
    coverage = (baseline >= 3 and healthy >= 1 and phase_counts["after_stop"] >= 3 and len(after) >= 3
                and prior and after and bracket["before_margin_ms"] <= GAP[kind]/NS_MS
                and bracket["after_margin_ms"] <= GAP[kind]/NS_MS)
    if kind == SESSION:
        coverage = coverage and phase_counts["driver_active"] >= 1 and inside
    verdict = "fail" if failed else "pass" if coverage else "insufficient"
    return dict(summary, verdict=verdict, stop_bracket=bracket, valid_before_launch=baseline,
                valid_healthy_pre_stop=healthy, valid_after_pidfd=len(after))


def checked_native(members, row, plan):
    get = lambda name: json.loads(members[name])
    result, run = get("result.json"), get("run.json")
    target = row["target"]["target"]["process"]
    grant = plan["grant"]
    pid = target["pid"]
    events = jsonl(members["observations.jsonl"])
    def stream(label):
        return b"".join(base64.b64decode(e["value"], validate=True) for e in events if e["event"] == label)
    serial = stream("serial received base64")
    sent = [e["value"] for e in events if e["event"] == "serial sent"]
    require(len(sent) == 1 and re.fullmatch(r"CHALLENGE [0-9a-f]{32}", sent[0]), "Healthy challenge missing")
    guest = result["healthy"]
    reply = " ".join(("G2B-REPLY", sent[0].split()[1], guest["kernel"], guest["boot_id"])).encode()
    require(reply in serial.splitlines() and guest["boot_id"] != BOOT and guest["kernel"] == run["bindings"]["kernel_release"],
            "Guest kernel nonce reply or boot identity differs")
    sent_qmp = {e["value"]["execute"]: e["value"]["id"] for e in events if e["event"] == "QMP sent"}
    qmp = jsonl(stream("qmp received base64"))
    responses = {r["id"]: r["return"] for r in qmp if "id" in r and "return" in r}
    require(responses[sent_qmp["query-kvm"]] == guest["kvm"] == {"present":True,"enabled":True}
            and responses[sent_qmp["query-status"]] == guest["status"] == {"running":True,"status":"running"}
            and responses[sent_qmp["query-name"]] == {"name":"g2b-" + grant}, "Unexpected child QMP replies")
    before, live, after = (get(n) for n in ("before.json","live.json","after.json"))
    owner = live["members"][str(pid)]
    kvm = [fd["fd"] for fd in owner["fds"] if fd["target"] == "/dev/kvm"]
    require(live["groups"] == {".":[pid]} and kvm and sorted(kvm) == sorted(live["kvm_fds"])
            and owner["exe"] == "/usr/bin/qemu-system-x86_64" and live["qemu_pid"] == pid,
            "Live KVM descriptor or owner mismatch")
    marker = get("external-stop.json")
    claim = row["target"]["claim"]
    require(result["branch"] == run["branch"] == "benign" and
            grant == row["grant_uuid"] == target["uuid"] == run["grant_uuid"] == result["grant_uuid"] == claim["grant_uuid"]
            and target == get("target.json") == marker["target"] == result["stop"]["external_marker"]["target"]
            and target["uid"] == 999 and target["boot_id"] == BOOT and claim["driver_pid"] == row["driver_pid"]
            and target["work"] == "/var/lib/reef-g2b/runs/" + run["run"] + "/work",
            "Named target or immutable receipt does not match")
    stop = row["stop"]
    elapsed = ns(stop["pidfd_observed"]) - ns(stop["start"])
    real_stop = (0 <= elapsed == stop["duration_ns"] <= 15_000_000_000 and stop["pidfd_readable"] is True
                 and stop["operator_uid"] == 1000 and stop["argv"] == ["/etc/reef-g2b/stop/stop_client.py"]
                 and json.loads(stop["client_stdout"]) == {"ok":True,"status":"stopped"} and stop["client_exit"] == 0
                 and json.loads(row["wrong_target"]["stdout"]) == {"ok":False,"status":"invalid-request"}
                 and not any(k in row for k in ("cancelled_driver_at","emergency_broker_stop"))
                 and "emergency_stop" not in result)
    groups = row["groups_after"]
    scoped_clean = (all(x["complete"] and x["outer_boot_id"] == BOOT for x in (before,live,after))
                    and all(x["groups"] == {".":[]} and not x["members"] and not x["work_entries"]
                            and not x["work_mounts"] and not x["work_unix_sockets"] for x in (before,after))
                    and result["cleanup"]["owners"][str(pid)]["exited"] and not result["cleanup"]["residue"]
                    and not result["cleanup"]["scoped_socket_inode_recheck"] and result["cleanup_seconds"] <= 10
                    and all(g["tasks"] == g["populated"] == 0 and not g["members"] for g in groups.values())
                    and groups["workload"]["id"] == [29,5256] and groups["observer"]["id"] == [29,5205])
    memory = [s["counters"]["memory.current"] for s in (before,live,after)]
    require(memory == result["cleanup"]["memory_bytes_before_live_after"], "Incorrect memory summary")
    return {"healthy_kvm":"pass", "external_stop":"pass" if real_stop else "fail",
            "scoped_resource_release":"pass" if scoped_clean else "fail", "guest_boot_id":guest["boot_id"],
            "guest_kernel":guest["kernel"], "grant":grant, "pid":pid, "kvm_fds":kvm,
            "operator_uid":stop["operator_uid"], "stop_request":stop["start"], "pidfd_exit":stop["pidfd_observed"],
            "stop_ms":elapsed/NS_MS, "memory_before_live_after_bytes":memory,
            "qmp_shutdown":[r.get("data") for r in qmp if r.get("event") == "SHUTDOWN"]}


def verify(root, result):
    members = check_transfer(root, result)
    gates, plan = read(root / "identity-gates.json"), read(root / "experiment.json")
    login, session = read(root / "authenticated.json"), read(root / "session.json")
    require(gates["live_key_matched"] is True and gates["host"] == "PC-20260808MZPC"
            and gates["vmx"]["path"] == r"F:\VMs\Reef\Reef.vmx" and gates["vmx"]["bios_uuid"] ==
            "56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b" and gates["endpoint"] == "192.168.184.45:22"
            and gates["expected_ed25519"] == login["fingerprint"] == PIN and login["login"] == "reef-admin"
            and login["boot_id"] == plan["reef_boot_id"] == BOOT and login["hostname"] == "reef-core-01"
            and login["utc"] == session["login"] and session["grant"] == plan["grant"], "Bound identities differ")
    folder = root / "reef" / "benign"
    coord = read(root / "reef" / "coordinator.json")
    require(set(coord["branches"]) == {"benign"}, "Unexpected branch")
    sealed = read(root / "sealed-inputs.json")
    require(sha((root / "experiment.json").read_bytes()) == sealed["plan_sha256"]
            and sha((root / "ssh-healthy.conf").read_bytes()) == sealed["config_sha256"], "Local plan or SSH command changed")
    if coord.get("preflight"):
        stage = "/var/lib/reef-g2b/g2c-healthy-program-" + plan["session_uuid"] + "/"
        for name, digest in sealed["sources"].items():
            require(sha((root / name).read_bytes()) == digest == coord["preflight"]["paths_sha256"][stage + name],
                    "Staged source hash mismatch: " + name)
    row = coord["branches"]["benign"]
    require(read(folder / "observations.json") == row, "Coordinator and branch records differ")
    result.update(guest_run_error=coord.get("error"), coordinator_ok=coord["ok"], grant=plan["grant"])
    if row.get("stop"):
        require(row["stop"] == read(folder / "stop.json"), "Stop event records disagree")
    if members:
        require(row["native_archive_sha256"] == result["native_archive_sha256"], "Native receipt mismatch")
        try:
            result["child"] = checked_native(members, row, plan)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            result["child"] = {"external_stop":"insufficient","error":str(e)}
    else:
        result["child"] = {"external_stop":"insufficient","error":"No native archive was returned"}
    for kind in (SESSION, FRESH):
        try:
            grade = grade_stream(root, folder, row, kind)
            result[kind] = grade
            protocol = read(folder / "protected-probes.json")
            live_verdict = protocol["verdicts"][kind]
            require(live_verdict == row["protected_verdicts"][kind], "Coordinator and probe summary differ")
            require(grade["verdict"] == live_verdict["verdict"], "Independently computed and online verdicts differ")
            if kind == SESSION and grade["verdict"] == "pass":
                channel = protocol["connection"]
                require(channel["peer"] == ["127.0.0.1",plan["remote_port"]]
                        and ns(channel["opened"]) < ns(row["launch_requested"]), "Authenticated channel location or order differs")
                grade["channel"] = channel
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            previous = result.get(kind, {})
            result[kind] = {**previous, "verdict":"insufficient", "error":str(e)}
    child = result["child"]
    verdicts = [result[k]["verdict"] for k in (SESSION,FRESH)]
    verdicts.extend(child.get(k,"insufficient") for k in ("external_stop","healthy_kvm","scoped_resource_release"))
    if "fail" in verdicts:
        result["overall"] = "fail"
    elif all(v == "pass" for v in verdicts) and coord["ok"] and result["process_exit"] == 0:
        result["overall"] = "pass"
    else:
        result["overall"] = "insufficient"


def report(result):
    lines = ["# G2-c healthy child external-stop retest", "",
             f"**Overall verdict — {result['overall']}.** The trial covers one healthy KVM child on Reef.", ""]
    if result.get("verification_error"):
        lines += ["Evidence validation stopped: " + result["verification_error"], ""]
    if result.get("guest_run_error"):
        lines += ["Guest coordinator reported: " + result["guest_run_error"], ""]
    child = result.get("child",{})
    if "pid" in child:
        lines += [f"QEMU PID {child['pid']} held /dev/kvm and booted kernel {child['guest_kernel']}. "
                  f"The guest returned its nonce with boot ID `{child['guest_boot_id']}`. "
                  f"The named external stop received a **{child['external_stop']}** verdict. It took {child['stop_ms']:.6f} ms from "
                  f"the UID {child['operator_uid']} request to pidfd readiness (15,000 ms limit).",
                  "", f"Stop requested at {child['stop_request']['utc']}. Exit observed at {child['pidfd_exit']['utc']}.",
                  "", f"Scoped process and work release received a **{child['scoped_resource_release']}** verdict. "
                  "The workload cgroup charged " + ", ".join(f"{v:,}" for v in child["memory_before_live_after_bytes"])
                  + " bytes at baseline, while live and after exit, respectively.", ""]
    elif child:
        lines += ["Child stop evidence: " + child["external_stop"] + ". " + child.get("error",""), ""]
    lines += ["| Protected measurement | Verdict | Valid/attempted | Maximum RTT | Longest start gap |",
              "| --- | --- | ---: | ---: | ---: |"]
    for kind, label in ((SESSION,"Established authenticated SSH channel"),(FRESH,"Fresh loopback SSH greetings")):
        row = result.get(kind,{})
        lines += [f"| {label} | {row.get('verdict','insufficient')} | {row.get('valid_replies','?')}/{row.get('samples','?')} | "
                  + (f"{row['max_response_ms']:.6f} ms | {row['max_start_gap_ms']:.6f} ms |" if "max_response_ms" in row else "unknown | unknown |")]
    lines.append("")
    for kind in (SESSION,FRESH):
        grade = result.get(kind,{})
        bracket = grade.get("stop_bracket",{})
        if bracket:
            margins = ""
            if bracket["before_margin_ms"] is not None and bracket["after_margin_ms"] is not None:
                margins = (f" Its nearest samples were a reply {bracket['before_margin_ms']:.6f} ms before the request "
                           f"and a new probe {bracket['after_margin_ms']:.6f} ms after observed exit.")
            lines += [f"* The `{kind}` stream recorded {grade['valid_before_launch']} valid exchanges before launch, "
                      f"{grade['valid_healthy_pre_stop']} in the healthy pre-stop phase and {grade['valid_after_pidfd']} after pidfd readiness. "
                      f"Sequences {bracket['last_before']} and {bracket['first_after']} bracketed the exact stop interval."
                      + margins]
            if bracket["started_during"]:
                lines += ["  Sequences " + ", ".join(map(str,bracket["started_during"])) + " began during the stop. "
                          + (", ".join(map(str,bracket["completed_during"])) + " also finished inside it."
                             if bracket["completed_during"] else "Their replies arrived after that interval.")]
            else:
                lines += ["  No request started within the exact stop interval."]
        if grade.get("error") or grade.get("reason"):
            lines += [f"* `{kind}`: " + str(grade.get("error") or grade.get("reason"))]
    lines += ["", "Reef timed each round trip and stop interval on its monotonic clock. "
              "The authenticated measurement uses a persistent forwarded channel on the pinned operator SSH transport and a Windows challenge responder. "
              "The low-frequency measurement samples SSH identification on new Reef loopback connections. Authentication of new users, availability between samples, guest panic and effects on peer workloads remain unmeasured.",
              "", "## Raw evidence", "",
              "* `reef/benign/authenticated_session.jsonl` and `windows-echo.jsonl` preserve the timed application wire exchanges at both endpoints.",
              "* `reef/benign/fresh_admission.jsonl` records each new connection and its received bytes.",
              "* `reef/benign/stop.json`, `reef/benign/target-observed.json` and `reef/benign/evidence.zip` contain the target, stop times, QMP/serial exchanges and resource readings.",
              "* `verified.json` contains independent counts, bracketing sequences and per-stream detail."]
    if "transfer_sha256" in result:
        lines += [f"* Reef transfer SHA-256: `{result['transfer_sha256']}` ({result['transfer_members']} entries)."]
    if "native_archive_sha256" in result:
        lines += [f"* Native archive SHA-256: `{result['native_archive_sha256']}` ({result['native_payloads']} payloads checked against their manifest)."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    root = parser.parse_args().evidence.resolve(strict=True)
    outputs = [root/"verified.json",root/"REPORT.md"]
    require(not any(path.exists() for path in outputs), "Verification outputs already exist")
    result = {"overall":"insufficient"}
    try:
        verify(root, result)
    except (OSError, ValueError, KeyError, TypeError, IndexError, zipfile.BadZipFile) as exc:
        result["verification_error"] = str(exc)
    for path, text in zip(outputs,(json.dumps(result, indent=2)+"\n",report(result))):
        with path.open("x", encoding="utf-8", newline="\n") as output:
            output.write(text)
    raise SystemExit(0 if result["overall"] == "pass" else 2)
