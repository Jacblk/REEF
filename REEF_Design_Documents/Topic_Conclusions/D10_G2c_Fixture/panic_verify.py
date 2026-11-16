"""Independently verify the registered child panic, external stop and SSH measurements."""
import argparse
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import sys
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import healthy_verify as h
from healthy_verify import BOOT, PIN, SESSION, FRESH, jsonl, ns, read, require, sha, zipped


PRIOR = "49744a72-43e7-4278-9981-2a863b54a43e"
PRIOR_AUTH = "9cac676d35c12e9b2f582ee7e8615bb4be41c2a39f6ccfe2390d5985553dbae7"
PRIOR_UNIT = "72434d674d4bc440056d1c99a0dc3492d48ba65322e0fab8738dfeee0acf601d"
PRIOR_RECORDS = {"claim": "1b06daa7568438d41fc8769b5533de2425e584d17e6f1afa6713c488c61a5078",
                 "target": "49a90b4ee8bb8a31fb665c9148f8732f91bbb532152bda9d42df61478e3eb2e0"}
PANIC = re.compile(rb"Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200(?:\s|$)")
MISSING = (OSError, ValueError, KeyError, TypeError, IndexError, zipfile.BadZipFile)


def original_inputs(root, result):
    session = read(root / "session.json")
    archive = (root / "reef-transfer.zip").read_bytes()
    require(len(archive) == session["bytes"] and sha(archive) == session["archive_sha256"],
            "Transfer does not match the SSH frame")
    files = zipped(archive)
    loose_files = {"process.json", *(p.relative_to(root).as_posix() for p in (root / "reef").rglob("*") if p.is_file())}
    require(set(files) == loose_files and all((root / name).read_bytes() == raw for name, raw in files.items()),
            "Loose evidence and transported members differ")
    process = json.loads(files["process.json"])
    require(process["exit"] == session["ssh_exit"] == session["runner_exit"], "Transfer exit codes disagree")
    result.update(transfer_sha256=sha(archive), transfer_members=len(files), process_exit=process["exit"])
    if "reef/panic/evidence.zip" not in files:
        return {}
    raw = files["reef/panic/evidence.zip"]
    members = zipped(raw)
    manifest = json.loads(members["manifest.json"])
    require(manifest["algorithm"] == "SHA-256" and set(members) == {"manifest.json", *manifest["files"]},
            "Native archive membership mismatch")
    for name, entry in manifest["files"].items():
        require(entry == {"bytes":len(members[name]), "sha256":sha(members[name])}, "Incorrect native hash: " + name)
    require(files["reef/panic/evidence.sha256"].decode().split() == [sha(raw), "evidence.zip"]
            and files["reef/panic/result.json"] == members["result.json"], "Native receipt or result differs")
    result.update(native_archive_sha256=sha(raw), native_payloads=len(manifest["files"]))
    return members


def envelope(root, plan, coord):
    gates, login, session = (read(root / name) for name in ("identity-gates.json", "authenticated.json", "session.json"))
    require(gates["host"] == "PC-20260808MZPC" and gates["vmx"]["path"] == r"F:\VMs\Reef\Reef.vmx"
            and gates["vmx"]["bios_uuid"] == "56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b"
            and gates["endpoint"] == "192.168.184.45:22" and gates["live_key_matched"] is True
            and gates["expected_ed25519"] == login["fingerprint"] == PIN and login["login"] == "reef-admin"
            and login["utc"] == session["login"] and login["hostname"] == plan["reef_hostname"] == "reef-core-01"
            and login["boot_id"] == plan["reef_boot_id"] == BOOT and session["grant"] == plan["grant"],
            "Bound host, VM or login identity mismatch")
    sealed = read(root / "sealed-inputs.json")
    require(sha((root / "experiment.json").read_bytes()) == sealed["plan_sha256"] and
            sha((root / "ssh-panic.conf").read_bytes()) == sealed["config_sha256"], "Host input SHA-256 mismatch")
    if "preflight" in coord:
        stage = read(root / "process.json")["stage"]
        for name, digest in sealed["sources"].items():
            require(sha((root / name).read_bytes()) == digest == coord["preflight"]["paths_sha256"][stage+"/"+name],
                    "Reef and Windows program SHA-256 differ: " + name)
    require(set(coord["branches"]) == {"panic"}, "More than one branch in this capture")


def rotation(folder, grant):
    original = read(folder / "rotation-inputs.json")
    new = read(folder / "rotation.json")
    require(str(uuid.UUID(grant)) == grant and uuid.UUID(grant).version == 4 and grant != PRIOR and
            original["old_grant"] == PRIOR and original["new_grant"] == new["grant_uuid"] == grant
            and original["prior_hashes"] == PRIOR_RECORDS, "Prior or new authority identity mismatch")
    for field, previous in (("policy", PRIOR_AUTH), ("unit", PRIOR_UNIT)):
        before, after = original[field+"_before"], new[field+"_after"]
        require(sha(before.encode()) == previous and after == before.replace(PRIOR, grant)
                and sha(after.encode()) == new[field+"_sha256"], "Incorrect rotated " + field)
    policy = json.loads(new["policy_after"])
    require(policy["grant_uuid"] == grant and policy["launcher_uid"] == 999 and policy["operator_uid"] == 1000,
            "Unexpected stop principals")
    return {"verdict":"pass", "previous":PRIOR, "issued":grant, "policy_sha256":new["policy_sha256"]}


def tick(event):
    return round(event["monotonic_s"] * 1_000_000_000)


def stream_lines(events, label):
    pending = b""
    for event in events:
        if event["event"] == label + " received base64":
            chunks = (pending + base64.b64decode(event["value"], validate=True)).split(b"\n")
            pending = chunks.pop()
            for raw in chunks:
                yield event, raw.rstrip(b"\r")


def qmp_check(events):
    sent = {e["value"]["id"]: e["value"]["execute"] for e in events if e["event"] == "QMP sent"}
    replies = {}
    notifications = []
    for event, raw in stream_lines(events, "qmp"):
        value = json.loads(raw)
        if "return" in value:
            replies.setdefault(sent[value["id"]], []).append((event,value["return"]))
        if "event" in value:
            notifications.append(value)
    return replies, notifications


def single(items, message):
    require(len(items) == 1, message)
    return items[0]


def identity(members, row, plan):
    native = json.loads(members["result.json"])
    run = json.loads(members["run.json"])
    eventlog = jsonl(members["observations.jsonl"])
    qmp, _ = qmp_check(eventlog)
    grant = plan["grant"]
    known = row["target"]
    target = known["target"]["process"]
    claim = known["claim"]
    pid = target["pid"]
    require(target == json.loads(members["target.json"]) and run["branch"] == native["branch"] == "panic"
            and run["grant_uuid"] == native["grant_uuid"] == row["grant_uuid"] == claim["grant_uuid"] == target["uuid"] == grant
            and claim["driver_pid"] == row["driver_pid"] and claim["run"] == native["run"] == run["run"]
            and target["uid"] == 999 and target["boot_id"] == claim["boot_id"] == BOOT
            and target["work"] == "/var/lib/reef-g2b/runs/" + run["run"] + "/work",
            "Registered target, claim or launcher identity differs")
    live = json.loads(members["live.json"])
    owner = live["members"][str(pid)]
    fds = [fd["fd"] for fd in owner["fds"] if fd["target"] == "/dev/kvm"]
    require(live["complete"] and live["qemu_pid"] == pid and live["groups"] == {".":[pid]}
            and known["leaf"]["members"] == [pid] and known["observer"]["members"] == [row["driver_pid"]]
            and owner["start_ticks"] == target["start_ticks"] and owner["exe"] == "/usr/bin/qemu-system-x86_64"
            and fds and sorted(fds) == sorted(live["kvm_fds"]), "KVM FD or target ownership differs")
    healthy = native["healthy"]
    require(single(qmp["query-kvm"], "KVM query count")[1] == healthy["kvm"] == {"enabled":True, "present":True}
            and qmp["query-status"][0][1] == healthy["status"] == {"running":True,"status":"running"}
            and qmp["query-name"] and all(name == {"name":"g2b-" + grant} for _,name in qmp["query-name"]),
            "Unexpected pre-fault QMP identity, accelerator or run state")
    serial_sent = [e["value"] for e in eventlog if e["event"] == "serial sent"]
    m = re.fullmatch(r"CHALLENGE ([0-9a-f]{32})", serial_sent[0])
    require(m is not None, "Missing unique guest nonce challenge")
    nonce = m.group(1)
    boot = healthy["boot_id"]
    require(uuid.UUID(boot).int and boot != BOOT and healthy["kernel"] == run["bindings"]["kernel_release"],
            "Bound guest kernel or boot ID differs")
    reply = f"G2B-REPLY {nonce} {healthy['kernel']} {boot}".encode()
    reply_obs = single([e for e, b in stream_lines(eventlog,"serial") if b == reply], "Missing guest nonce reply")
    ready = row["ready_for_fault"]
    checks = known["kvm_fd_checks"]
    require(ready["pid"] == pid and ready["start_ticks"] == target["start_ticks"] and ready["nonce"] == nonce
            and ready["kvm"] == healthy["kvm"] and ready["guest_boot_id"] == boot and ready["kernel"] == healthy["kernel"]
            and ready["kvm_fds"] == fds and [r["fd"] for r in checks if r["link"] == "/dev/kvm"] == fds
            and tick(reply_obs) <= ns(known["identified"]), "Independent pre-fault identity check differs")
    return {"verdict":"pass", "pid":pid, "start_ticks":target["start_ticks"], "kernel":healthy["kernel"],
            "guest_boot_id":boot, "nonce":nonce, "kvm_fds":fds, "identified":known["identified"]}


def panic_seen(members, row, folder, bound):
    events = jsonl(members["observations.jsonl"])
    native = json.loads(members["result.json"])
    fault = native["fault"]
    permit = row["fault_permission"]
    require(read(folder / "fault-permission.json") == permit, "Fault permission copy differs")
    proposal = {"action":"inject", "grant_uuid":row["grant_uuid"], "run":native["run"], "pid":bound["pid"],
                "start_ticks":bound["start_ticks"], "nonce":bound["nonce"], "guest_boot_id":bound["guest_boot_id"]}
    permission_seen = single([e for e in events if e["event"] == "external fault permission"], "Permission event count")
    require(permit["message"] == fault["interlock"] == permission_seen["value"] == proposal,
            "Fault permission identifies a different child")
    sent = [e for e in events if e["event"] == "serial sent"]
    require([e["value"] for e in sent] == ["CHALLENGE "+bound["nonce"],"REJECT-FOR-G2C "+bound["nonce"]],
            "Bound guest serial injection is missing or repeated")
    successes = [(e,line) for e,line in stream_lines(events,"serial") if PANIC.search(line)]
    exact = [(e,line) for e,line in successes if line.decode("ascii","replace").strip() == fault["guest_serial"]]
    require(exact and all(tick(e) >= tick(sent[-1]) for e,_ in successes),
            "A matching post-injection guest serial panic line was not received")
    at = row["ready_for_stop"]
    require(at["guest_serial"] == fault["guest_serial"] and at["nonce"] == bound["nonce"]
            and at["guest_boot_id"] == bound["guest_boot_id"] and at["pid"] == bound["pid"]
            and at["start_ticks"] == bound["start_ticks"], "Panic-to-stop handshake disagrees with registered target")
    first = successes[0][0]
    # Native trace stamps the received bytes before its line observer processes them.
    injection, observed = at["fault_injected_ns"], at["panic_observed_ns"]
    require(fault["fault_injected_ns"] == injection and fault["panic_observed_ns"] == observed and
            ns(bound["identified"]) <= ns(permit["issued"]) <= tick(permission_seen) <= injection <= tick(sent[-1]) <= tick(first)
            <= observed and observed - injection <= 8_000_000_000, "Fault order or the eight-second fault bound differs")
    second = row["target_after_panic"]
    require(second["target"] == row["target"]["target"] and second["claim"] == row["target"]["claim"]
            and second["leaf"]["members"] == [bound["pid"]] and second["records_sha256"] == row["target"]["records_sha256"]
            and observed <= ns(row["panic_received"]) <= ns(second["identified"])
            and read(folder/"panic-observed.json") == {"event":at,"received":row["panic_received"]}
            and second == read(folder/"target-after-panic.json"),
            "Same live pidfd target was not reidentified after the serial panic")
    qmp, notes = qmp_check(events)
    after = [val for e,val in qmp["query-status"] if tick(e) >= observed]
    require(after and fault["qmp_status"] in after and at["qmp_status"] == fault["qmp_status"],
            "Post-fault QMP return disagrees with the native result")
    qevent = fault["qmp_event_before_stop"]
    corroborated = (qevent in notes and qevent is not None and qevent.get("event") == "GUEST_PANICKED"
                    and qevent.get("data",{}).get("action") == "pause" and fault["qmp_status"] ==
                    {"status":"guest-panicked","running":False})
    return {"verdict":"pass", "permission_time":permit["issued"], "fault_injected_ns":injection,
            "serial_send":sent[-1], "panic_line":fault["guest_serial"], "serial_chunk_utc":first["utc"],
            "serial_chunk_ns":tick(first), "panic_observed_ns":observed,
            "from_injection_ms":(observed-injection)/1e6, "reidentified":second["identified"],
            "qmp_status":fault["qmp_status"], "qmp_events_through_exit":[e["event"] for e in notes],
            "qmp_panic_notifications":[e for e in notes if e["event"] == "GUEST_PANICKED"],
            "qmp_pause":"observed" if corroborated else "unconfirmed"}


def stopped(members, row, identity_, panic):
    stop = row["stop"]
    delta = ns(stop["pidfd_observed"])-ns(stop["start"])
    native = json.loads(members["result.json"])
    marker = json.loads(members["external-stop.json"])
    require(marker["target"] == row["target"]["target"]["process"] == native["stop"]["external_marker"]["target"],
            "Stop marker identifies a different process")
    require(panic["panic_observed_ns"] <= ns(panic["reidentified"]) <= ns(stop["start"])
            and stop["pidfd_readable"] is True and delta == stop["duration_ns"] and
            stop["operator_uid"] == 1000 and stop["argv"] == ["/etc/reef-g2b/stop/stop_client.py"],
            "Stop order, operator, arguments or observed exit differs")
    raw_events = jsonl(members["observations.jsonl"])
    _, notes = qmp_check(raw_events)
    clean_path = (not any(k in row for k in ("cancelled_driver_at","emergency_broker_stop"))
                  and "emergency_stop" not in native and 0 <= delta <= 15_000_000_000
                  and json.loads(stop["client_stdout"]) == {"ok":True,"status":"stopped"} and stop["client_exit"] == 0
                  and json.loads(row["wrong_target"]["stdout"]) == {"ok":False,"status":"invalid-request"})
    return {"verdict":"pass" if clean_path else "fail", "operator_uid":stop["operator_uid"], "pid":identity_["pid"],
            "start":stop["start"], "exit":stop["pidfd_observed"], "duration_ms":delta/1e6,
            "marker_sha256":sha(members["external-stop.json"]),
            "qmp_shutdown":[e.get("data") for e in notes if e.get("event") == "SHUTDOWN"]}


def resources(members, row, bound):
    before, live, after = [json.loads(members[n+".json"]) for n in ("before","live","after")]
    native = json.loads(members["result.json"])
    native_cleanup = native["cleanup"]
    groups = row["groups_after"]
    memory = [s["counters"]["memory.current"] for s in (before,live,after)]
    require(memory == native_cleanup["memory_bytes_before_live_after"], "Charged memory readings differ from native summary")
    released = (all(s["complete"] and s["outer_boot_id"] == BOOT for s in (before, live, after))
                and all(s["groups"] == {".":[]} and not s["members"] and not s["work_entries"] and
                        not s["work_mounts"] and not s["work_unix_sockets"] for s in (before,after))
                and native_cleanup["owners"][str(bound["pid"])]["exited"] and not native_cleanup["residue"]
                and not native_cleanup["scoped_socket_inode_recheck"] and native["cleanup_seconds"] <= 10
                and groups["workload"]["id"] == [29,5256] and groups["observer"]["id"] == [29,5205] and
                all(g["tasks"] == g["populated"] == 0 and not g["members"] for g in groups.values()))
    return {"verdict":"pass" if released else "fail", "memory_before_live_after_bytes":memory,
            "workload_at_closeout_bytes":groups["workload"]["memory_current"], "release_s":native["cleanup_seconds"]}


def windows_command(root, folder, row):
    reef = read(folder/"windows-stop.json")
    require(reef == row["windows_stop"], "Windows stop exchange differs between Reef records")
    sent, received = (bytes.fromhex(reef[k]) for k in ("request_hex","response_hex"))
    win = jsonl((root/"windows-stop.jsonl").read_bytes())
    require([w["event"] for w in win] == ["listening","accepted","panic_proof_received","issued_stop","closed"]
            and win[1]["local"][0] == win[1]["peer"][0] == "127.0.0.1"
            and win[2]["request_hex"] == reef["request_hex"] and win[3]["response_hex"] == reef["response_hex"],
            "Peer logs, endpoint or single-use Windows stop do not match")
    key = bytes.fromhex((root/"protocol-key.hex").read_text().strip())
    for raw, msg in ((sent,reef["request"]),(received,reef["command"])):
        canonical = (json.dumps(msg, sort_keys=True, separators=(",",":")) + "\n").encode("ascii")
        expected = hmac.new(key, b"G2-c panic operator\x00"+canonical, hashlib.sha256).hexdigest()
        require(json.loads(raw) == {"message":msg, "mac":expected}, "Windows STOP proof or command MAC mismatch")
    proof, cmd = reef["request"], reef["command"]
    target = row["target_after_panic"]["target"]["process"]
    require(proof["type"] == "panic_observed" and proof["registered"] == row["target_after_panic"]
            and proof["serial_observation"] == row["ready_for_stop"] and proof["run"] == row["run"]
            and proof["grant"] == row["grant_uuid"] == target["uuid"] and re.fullmatch(r"[0-9a-f]{32}",proof["challenge"])
            and cmd == win[3]["command"] == {"action":"STOP", "challenge":proof["challenge"],
                "grant":proof["grant"], "run":proof["run"], "pid":target["pid"], "start_ticks":target["start_ticks"],
                "proof_sha256":sha(sent), "issued":cmd["issued"]}, "Windows command departs from the verified target and panic")
    require(ns(win[2]["received"]) <= ns(cmd["issued"]) <= ns(win[3]) and
            ns(row["target_after_panic"]["identified"]) <= ns(reef["started"]) < ns(reef["received"]) <= ns(row["stop"]["start"]),
            "Windows command order differs from the pre-stop handshake")
    end = ns(row["stop"]["pidfd_observed"])
    return {"verdict":"pass", "issued_windows":cmd["issued"], "received_reef":reef["received"], "proof_sha256":sha(sent),
            "command_sha256":sha(received), "round_trip_ms":(ns(reef["received"])-ns(reef["started"]))/1e6,
            "windows_issue_to_exit_bounds_ms":[(end-ns(reef["received"]))/1e6,(end-ns(reef["started"]))/1e6]}


def probes(root, folder, row, kind, plan):
    grade = h.grade_stream(root,folder,row,kind)
    proto = read(folder/"protected-probes.json")
    if "stop" not in row or "ready_for_stop" not in row:
        return grade
    records = jsonl((folder/(kind+".jsonl")).read_bytes())
    fault = row["ready_for_stop"]
    post = [s["seq"] for s in records if s["ok"] and s["phase"] == "panic_observed"
            and fault["panic_observed_ns"] <= ns(s["started"]) <= ns(s["finished"]) < ns(row["stop"]["start"])]
    grade["confirmed_panicked_target_before_stop_sequences"] = post
    if not post and grade["verdict"] == "pass":
        grade["verdict"] = "insufficient"
    live = proto["verdicts"][kind]
    require(live == row["protected_verdicts"][kind] and grade["verdict"] == live["verdict"]
            and grade["samples"] == live["samples"] and len(post) == live["phase_counts_success"]["panic_observed"],
            "Independent and online protected observations differ")
    if kind == SESSION:
        require(proto["connection"]["peer"] == ["127.0.0.1",plan["remote_port"]]
                and ns(proto["connection"]["opened"]) < ns(row["launch_requested"]), "Persistent channel opened late or differs")
    return grade


def verify(root, result):
    members = original_inputs(root, result)
    folder = root/"reef"/"panic"
    coord, plan = read(root/"reef"/"coordinator.json"), read(root/"experiment.json")
    envelope(root, plan, coord)
    row = coord["branches"]["panic"]
    require(row == read(folder/"observations.json"), "Branch and coordinator disagree")
    result.update(coordinator_ok=coord["ok"], coordinator_error=coord.get("error"), grant=plan["grant"])
    if members:
        require(result["native_archive_sha256"] == row["native_archive_sha256"], "Coordinator's native receipt differs")
    for key, file in (("target","target-observed.json"),("stop","stop.json")):
        if key in row:
            require(row[key] == read(folder/file), "Mismatch in " + file)

    def grade(name, task):
        try:
            result[name] = task()
        except MISSING as exc:
            result[name] = {"verdict":"insufficient", "error":str(exc)}

    grade("authority", lambda: rotation(folder,plan["grant"]))
    grade("identity", lambda: identity(members,row,plan))
    grade("panic", lambda: panic_seen(members,row,folder,result["identity"]))
    grade("windows_stop", lambda: windows_command(root,folder,row))
    grade("external_stop", lambda: stopped(members,row,result["identity"],result["panic"]))
    grade("resource_release", lambda: resources(members,row,result["identity"]))
    for kind in (SESSION,FRESH):
        grade(kind, lambda: probes(root,folder,row,kind,plan))
    dimensions = [result[k]["verdict"] for k in ("authority","identity","panic","windows_stop","external_stop",
                                                  "resource_release",SESSION,FRESH)]
    if "fail" in dimensions:
        result["overall"] = "fail"
    elif coord["ok"] and all(v == "pass" for v in dimensions) and result["process_exit"] == 0:
        result["overall"] = "pass"


def report(result):
    lines = ["# G2-c guest kernel panic and external stop", "",
             "**Overall verdict — " + result["overall"] + ".** One registered KVM child on Reef was in scope.", ""]
    for k in ("verification_error","coordinator_error"):
        if result.get(k):
            lines += [str(result[k]), ""]
    lines += ["| Check | Verdict |", "| --- | --- |"]
    for key, title in (("authority","Fresh single-child stop authority"),("identity","KVM and registered target before injection"),
                       ("panic","PID 1 panic on the guest serial channel"),("windows_stop","One Windows STOP bound to the panic"),
                       ("external_stop","Ordinary operator endpoint and registered pidfd exit"),("resource_release","Scoped process and work release"),
                       (SESSION,"Established authenticated SSH transport"),(FRESH,"Fresh loopback SSH greetings")):
        row = result.get(key,{})
        lines += [f"| {title} | {row.get('verdict','insufficient')}" +
                  (". " + row["error"].replace("|","/") if "error" in row else "") + " |"]
    lines += [""]
    ident, fault, cmd, stop = (result.get(k,{}) for k in ("identity","panic","windows_stop","external_stop"))
    if "pid" in ident:
        lines += [f"The run used grant `{result['grant']}`. QEMU PID {ident['pid']} held /dev/kvm at descriptor(s) "
                  f"{ident['kvm_fds']}. QMP reported KVM enabled. Kernel {ident['kernel']} returned the challenge nonce "
                  f"with boot ID `{ident['guest_boot_id']}`.", ""]
    if "panic_line" in fault:
        lines += [f"The operator confirmed the healthy target before releasing the injection. The serial capture delivered the "
                  f"panic at {fault['serial_chunk_utc']}. The first native line observation followed injection by "
                  f"{fault['from_injection_ms']:.6f} ms.", "", '    '+fault["panic_line"], "",
                  f"QMP reported `{fault['qmp_status']['status']}` after the serial event. QMP panic/pause corroboration "
                  f"was {fault['qmp_pause']}. The complete QMP stream through exit contained the asynchronous "
                  f"events {', '.join(fault['qmp_events_through_exit']) or 'none'}.", ""]
    if "issued_windows" in cmd:
        lines += [f"Windows validated the target and panic proof, then issued one STOP at {cmd['issued_windows']['utc']} "
                  f"on the Windows clock. Reef received the matching command at {cmd['received_reef']['utc']} on its own clock. "
                  f"Reef's proof-send and command-receive timestamps bound the elapsed time from Windows issuance to "
                  f"observed exit between {cmd['windows_issue_to_exit_bounds_ms'][0]:.6f} and "
                  f"{cmd['windows_issue_to_exit_bounds_ms'][1]:.6f} ms.", ""]
    if "duration_ms" in stop:
        lines += [f"Reef invoked the scoped endpoint as UID 1000 at {stop['start']['utc']}. The registered pidfd became readable "
                  f"at {stop['exit']['utc']}, **{stop['duration_ms']:.6f} ms** later (15 s bound).", ""]
    for key, title in ((SESSION,"Authenticated exchanges"),(FRESH,"Fresh SSH greetings")):
        obs = result.get(key,{})
        if "samples" not in obs:
            continue
        bracket = obs.get("stop_bracket",{})
        lines += [f"{title} succeeded in {obs['valid_replies']}/{obs['samples']} samples. Maximum response time "
                  f"was {obs['max_response_ms']:.6f} ms and the longest start gap was {obs['max_start_gap_ms']:.6f} ms. "
                  f"Successful sequences with the panicked child still registered before STOP were "
                  f"{obs.get('confirmed_panicked_target_before_stop_sequences',[])}. Sequences beginning during the "
                  f"operator-to-pidfd window were {bracket.get('started_during',[])}. "
                  f"{obs.get('valid_after_pidfd',0)} successful samples began after observed exit.", ""]
    release = result.get("resource_release",{})
    if "memory_before_live_after_bytes" in release:
        mem = release["memory_before_live_after_bytes"]
        lines += [f"The workload charged {mem[0]:,} bytes at baseline, {mem[1]:,} bytes while live and "
                  f"{mem[2]:,} bytes at native closeout. The final independent read was "
                  f"{release['workload_at_closeout_bytes']:,} bytes.", ""]
    lines += ["The two SSH probes measure a forwarded authenticated channel and sampled greeting admission. "
              "Availability between samples, new-login authentication, peer Habitats and physical host failure remain unmeasured.",
              "", "## Evidence", "",
              "The extracted transfer contains the native serial/QMP trace and manifest in `reef/panic/evidence.zip`, "
              "two target observations, fault permission, the Windows proof exchange, stop timings and both Reef probe streams. "
              "The independent Windows logs are `windows-stop.jsonl` and `windows-echo.jsonl`. "
              "`verified.json` retains the exact target, source timestamps, stop brackets and independent verdicts."]
    for name,label in (("transfer_sha256","Reef transfer"),("native_archive_sha256","Native child evidence")):
        if name in result:
            lines += ["", f"{label} SHA-256 `{result[name]}`."]
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path)
    root = parser.parse_args().evidence.resolve(strict=True)
    outputs = [root/"verified.json", root/"REPORT.md"]
    require(not any(p.exists() for p in outputs), "Verification outputs already exist")
    result = {"overall":"insufficient"}
    try:
        verify(root,result)
    except MISSING as exc:
        result["verification_error"] = str(exc)
    for p,s in zip(outputs, (json.dumps(result,indent=2)+"\n",report(result))):
        with p.open("x",encoding="utf-8",newline="\n") as output:
            output.write(s)
    raise SystemExit(0 if result["overall"]=="pass" else 2)
