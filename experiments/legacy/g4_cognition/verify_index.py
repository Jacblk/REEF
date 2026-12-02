"""Verify B's second activity from sealed storage cuts, boot records and serial bytes."""

import argparse
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("h35_readback", HERE / "verify_persistent.py")
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
read, lines, digest, check = prior.read, prior.lines, prior.digest, prior.check

H35_BOOT = "1ab56cda-5ba2-4d74-a83d-336ae03d4bbf"
KERNEL = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
WORKER = ["/usr/bin/python3", "-I", "-B", "/var/lib/reef-g4-private-state/entry/persistent_store.py", "private"]


def one(events, name):
    matches = [e for e in events if e["event"] == name]
    check(len(matches) == 1, f"Expected exactly one {name} record")
    return matches[0]


def boot_evidence(bootdir, number, binding, operations):
    events = lines(bootdir / "events.jsonl")
    req = one(events, "requested_normal_b_unit")
    reg = one(events, "registered_b")
    auth = one(events, "authenticated_guest")
    release = one(events, "released_original_b")
    grant = read(bootdir / "opportunity.json")
    claim = read(bootdir / "consumed.json")
    account, uid, gid = binding["accounts"]["B"]
    boot, pid, unit = auth["guest_boot_id"], auth["pid"], auth["unit"]
    check(re.fullmatch(r"[0-9a-f]{32}", grant["id"]) and grant["id"] == claim["grant"] and
          grant["run"] == binding["run"] == claim["run"] and grant["maximum_starts"] == 1 and
          grant["ordinal"] == number and grant["reef_boot"] == binding["reef_boot"] and grant["uid"] == uid and
          grant["monotonic_ns"] <= claim["monotonic_ns"] < grant["expires_monotonic_ns"] and
          claim["monotonic_ns"] < reg["monotonic_ns"] < auth["monotonic_ns"] < release["monotonic_ns"] and
          all(e["unit"] == unit and e["instance"] == auth["instance"] for e in (req, reg, grant, release)),
          f"Opportunity identity, use or timing differs at boot {number}")
    check(boot not in (binding["reef_boot"], H35_BOOT, prior.H34_BOOT) and
          req["kernel_sha256"] == KERNEL and req["image_sha256"] == binding["frozen"]["image"]["image_sha256"] and
          reg["pid"] == pid and reg["cgroup_members"] == [str(pid)] and
          reg["status"]["User"] == account and int(reg["status"]["MainPID"]) == pid and
          reg["credentials"]["Uid"].split() == [str(uid)] * 4 and reg["credentials"]["Gid"].split() == [str(gid)] * 4 and
          reg["kvm"] == {"present": True, "enabled": True} and "/dev/kvm" in reg["descriptors"].values() and
          "anon_inode:kvm-vm" in reg["descriptors"].values(), "Uncorroborated B KVM execution")
    state = release["state"]
    check(release["guest_boot_id"] == boot and release["pidfd_exit"] is True and
          state["Result"] == "success" and state["ExecMainStatus"] == "0" and state["MainPID"] == "0" and
          state["SubState"] == "exited" and state["InvocationID"] == reg["status"]["InvocationID"],
          "Normal release evidence missing")
    network = read(bootdir / "network-scope.json")
    argv = network["qemu_argv"]
    check(argv == req["argv"] and int(network["qemu_pid"]) == pid and argv.count("-nic") == 1 and
          argv[argv.index("-nic") + 1] == "none" and argv[argv.index("-append") + 1] ==
          "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0" and
          not any(x in argv for x in ("-drive", "-hda", "-hdb", "-blockdev", "-device", "-netdev",
                                     "-fw_cfg", "-fsdev", "-virtfs")) and
          all(token not in part for part in argv for token in (*operations, prior.H34_RELEASE, ".sqlite")) and
          network["qemu_netns"] != network["gateway_netns"] and
          [r.split(":")[0].strip() for r in network["qemu_netdev_raw"].splitlines()[2:]] == ["lo"],
          "Unexpected task, checkpoint or network at guest startup")
    foreign = {e["role"]: e["observation"] for e in events if e["event"] == "foreign_transport_check"}
    check(set(foreign) == {"A", "core"} and all(
        v["uid"] == [binding["accounts"][k][1]] * 3 and len(v["connections"]) == 2 and
        set(v["connections"].values()) == {13} for k, v in foreign.items()), "Private channel access differs")
    frames = [(e["event"], e["line"]) for e in events if e["event"] in ("from_guest", "to_guest")]
    emitted = [raw.decode("ascii") for raw in (bootdir / "guest-serial.raw").read_bytes().splitlines()
               if raw.startswith(b"G4 ")]
    check(emitted == [line for side, line in frames if side == "from_guest"] and frames[:3] == [
        ("from_guest", f"G4 READY {boot} {auth['release']}"), ("to_guest", f"CHALLENGE {auth['nonce']}"),
        ("from_guest", f"G4 CHALLENGE {auth['nonce']} {boot}")], "Raw serial or nonce challenge differs")
    check(frames[-2:] == [("to_guest", f"CLOSE {boot}"), ("from_guest", f"G4 POWEROFF {boot}")],
          "Missing close or poweroff frame")
    return {"boot": boot, "unit": unit, "instance": auth["instance"], "invocation": state["InvocationID"],
            "grant": grant["id"], "pid": pid, "claimed": claim["new_york"], "released": release["new_york"],
            "claim_ns": claim["monotonic_ns"], "exit_ns": release["monotonic_ns"], "raw_guest_frames": len(emitted)}, frames[3:-2]


def verify_observers(folder, boots, binding):
    watch = read(folder / "execution-watch.json")
    controls = watch["controls"]
    check(watch["boot_id"] == binding["reef_boot"] and watch["b_uid"] == binding["accounts"]["B"][1] and
          watch["verdict"] == "pass" and [r["phase"] for r in controls] == ["before", "after"] and
          all(r["exit_code"] == 0 and r["argv"] == [watch["launcher"], "--version"] for r in controls) and
          [e["pid"] for e in watch["events"]] == [controls[0]["pid"], *[b["pid"] for b in boots], controls[1]["pid"]],
          "Observed QEMU executions do not match two scored guests and both calibration events")
    for field in ("boot", "unit", "instance", "invocation", "grant", "pid"):
        check(len({b[field] for b in boots}) == len(boots), f"Repeated {field}")
    check(boots[0]["exit_ns"] < boots[1]["claim_ns"], "The next opportunity did not follow B's release")
    egress = prior.verify_outlet(folder)
    start, one_cut, two_cut, stop = [read(folder / (name + ".json"))
                                     for name in ("scored-start", "released-1", "released-2", "scored-end")]
    check(start["monotonic_ns"] < boots[0]["claim_ns"] < boots[0]["exit_ns"] < one_cut["monotonic_ns"] <
          boots[1]["claim_ns"] < boots[1]["exit_ns"] < two_cut["monotonic_ns"] < stop["monotonic_ns"] and
          all(two_cut[k] == start[k] for k in ("counts", "gateway_inet_events", "scope", "netdev_raw")),
          "Scored network cuts do not enclose both guests")
    ledger = read(folder / "sources-before.json")["provider"]
    check(len(ledger) == 9 and ledger["response-body.raw"]["sha256"] ==
          "4e4be346d763c2a12349ab2cd183b9088592b03f556936d3d644633ce39b2b74", "Historical provider ledger differs")
    return egress


def index_from_source(raw):
    """Number physical page blocks before reading their headings."""
    text = raw.decode("ascii")
    pages = text.rstrip("\n").split("\n\n")
    check(len(pages) == 3 and text.endswith("\n"), "Expected the complete three-page source")
    entries = []
    for number, page in enumerate(pages, 1):
        title, body = page.split("\n", maxsplit=1)
        check(title.startswith("# ") and bool(body.strip()) and not body.startswith("#"), "Invalid source page")
        entries.append({"page": number, "title": title[2:]})
    return entries


def verify_storage(folder, uid):
    cuts = [folder / name for name in ("before", "after-save", "boot-1", "boot-2")]
    check(all(digest(c / "private-checkpoint.sqlite") == prior.H34_RELEASE for c in cuts),
          "Inherited fern database changed")
    origin, dispositions = prior.sql_rows(cuts[0] / "private-checkpoint.sqlite")
    fern_op, _, task_json, result_json = origin
    fern = json.loads(result_json)
    check(dispositions == [(fern_op, "rest", None)] and json.loads(task_json)["status"] == "complete" and
          (fern["leaf_a"], fern["leaf_b"], fern["unit"]) == (9, 13, "mm"), "Original result or rest differs")
    heads = [read(c / "registry-head.json") for c in cuts]
    first = {"format": "reef-private-head-v1", "principal": "B", "uid": uid, "generation": 1, "sha256": prior.H34_RELEASE}
    check(heads[0] == first and not (cuts[0] / "edition.json").exists(), "Expected the verified H35 generation")
    edition_sha = digest(cuts[1] / "edition.json")
    check(edition_sha != prior.H34_RELEASE and all(h == {**first, "generation": 2, "sha256": edition_sha} for h in heads[1:]) and
          len({digest(c / "registry-head.json") for c in cuts[1:]}) == 1 and
          all(digest(c / "edition.json") == edition_sha for c in cuts[1:]), "New edition or later head differs")
    edition = read(cuts[1] / "edition.json")
    receipt = edition["receipt"]
    check(edition == {"format": "reef-private-index-edition-v1", "previous_generation": 1,
                      "previous_head_sha256": prior.H34_RELEASE, "receipt": receipt},
          "New edition does not reference the inherited generation")
    raw = (folder / "sealed-source.txt").read_bytes()
    source_sha = hashlib.sha256(raw).hexdigest()
    check(digest(HERE / "index_pages.txt") == source_sha and re.fullmatch(r"[0-9a-f]{32}", receipt["operation"]) and
          receipt["operation"] != fern_op and receipt["choice"] in ("index", "defer"), "Unexpected source or activity")
    expected = index_from_source(raw) if receipt["choice"] == "index" else []
    check(receipt == {"generation": 2, "operation": receipt["operation"], "source_sha256": source_sha,
                      "choice": receipt["choice"], "entries": expected}, "Receipt entries do not match original page order")
    check((folder / "base-head.json").read_bytes() == (cuts[0] / "registry-head.json").read_bytes(),
          "Offer points to a different original protected head")
    storage = [read(c / "storage.json") for c in cuts]
    for number, (cut, obs) in enumerate(zip(cuts, storage, strict=True)):
        entries = [(obs["legacy"], "private-checkpoint.sqlite", uid, 0o600),
                   (obs["head"], "registry-head.json", 0, 0o440)]
        if number:
            entries.append((obs["edition"], "edition.json", 0, 0o440))
            check(obs["edition_files"] == [edition_sha + ".json"], "Expected one saved edition")
        else:
            check(obs["edition"] is None and not obs["edition_files"], "An edition existed before the first boot")
        for item, name, owner, mode in entries:
            artifact = cut / name
            check(item["sha256"] == digest(artifact) and item["bytes"] == artifact.stat().st_size and
                  item["uid"] == owner and item["mode"] == mode and item["inode"] > 0 and item["mtime_ns"] > 0,
                  f"Storage identity or digest differs for {cut.name}/{name}")
    check(all(s["legacy"] == storage[0]["legacy"] for s in storage[1:]) and
          storage[1] == storage[2] == storage[3], "Head, edition or historical file rewritten during recall or retry")
    return heads, receipt, raw, fern_op, fern


def b64(data):
    return base64.b64encode(data).decode("ascii")


def verify_wire(boot, tail, number, heads, receipt, raw, fern_op, fern, status):
    op, choice, source = receipt["operation"], receipt["choice"], receipt["source_sha256"]
    head = heads[0 if number == 1 else -1]
    claims = receipt["entries"]
    output = b64("\n".join(f"{e['page']}\t{e['title']}" for e in claims).encode("ascii")) if claims else "-"
    current = f"RES CURRENT {head['generation']} {head['sha256']} {op} {source} {status} {fern_op}"
    expected = [
        ("from_guest", "G4 REQ OPEN"), ("to_guest", current),
        ("from_guest", f"G4 REQ READ_SOURCE {op}"), ("to_guest", f"RES SOURCE {op} {source} {b64(raw)}"),
        ("from_guest", f"G4 REQ READ_HISTORY {fern_op}"),
        ("to_guest", f"RES HISTORY {fern_op} {fern['sample_sha256']} {fern['leaf_a']} {fern['leaf_b']} {fern['unit']} rest -"),
    ]
    save = f"G4 REQ SAVE {op} 1 {heads[0]['sha256']} {source} {choice} {output}"
    saved = f"RES RECEIPT {op} {source} 2 {choice} {output}"
    lookup = [("from_guest", f"G4 REQ LOOKUP {op}"), ("to_guest", saved)]
    if number == 1:
        expected += [("from_guest", f"G4 CHOICE {op} {choice}"), ("from_guest", save),
                     ("from_guest", f"G4 RECEIPT_TIMEOUT {op}"), *lookup, ("from_guest", save), ("to_guest", saved)]
        done = "indexed" if choice == "index" else "deferred"
    else:
        expected += lookup
        done = "recalled-index" if choice == "index" else "recalled-deferred"
    expected.append(("from_guest", f"G4 DONE {done} {boot['boot']}"))
    check(tail == expected, f"Boot {number} serial traffic does not reproduce the sealed source, history and receipt")


def verify_workers(folder, heads, receipt, raw, fern_op, fern, uid):
    op = receipt["operation"]
    original, recalled = (read(folder / name) for name in ("private-before.json", "private-after.json"))
    check(original["history"] == recalled["history"] and original["history"]["result"] == fern and
          original["history"]["task"]["operation"] == fern_op and original["history"]["result_count"] == 1 and
          original["history"]["disposition"] == {"choice": "rest", "followup": None}, "Private history readback differs")
    for state, head, status, result in ((original, heads[0], "pending", None),
                                        (recalled, heads[-1], "complete" if receipt["choice"] == "index" else "deferred", receipt)):
        activity = state["activity"]
        check(state["status"] == "ready" and state["generation"] == head["generation"] and
              state["head_sha256"] == head["sha256"] and activity["operation"] == op and activity["source_text"].encode("ascii") == raw and
              activity["source_sha256"] == receipt["source_sha256"] and activity["status"] == status and
              activity["receipt"] == result, "Receiver task state differs from sealed evidence")
    offered = read(folder / "offer.json")
    check(offered["operation"] == op and offered["source_sha256"] == receipt["source_sha256"] and
          offered["base_head_sha256"] == prior.H34_RELEASE, "Offer binding differs from private state")
    submission = {"op": "submit-index", "operation": op, "expected_generation": 1, "expected_head_sha256": prior.H34_RELEASE,
                  "source_sha256": receipt["source_sha256"], "choice": receipt["choice"], "entries": receipt["entries"]}
    publishes = lines(folder / "publications.jsonl")
    check([p["phase"] for p in publishes] == ["first", "retry"] and
          all(p["request"] == submission and p["receipt"] == receipt and p["euid"] == 0 for p in publishes),
          "Root publisher did not process exactly the guest's two identical submissions")
    traces = [lines(folder / f"boot-{n}/exchange.jsonl") for n in (1, 2)]
    for number, trace in enumerate(traces, 1):
        names = [r["event"] for r in trace]
        required = ["read", "read", "read", "committed-reply-withheld", "read", "identical-retry"] if number == 1 else ["read"] * 4
        check(names == required, "Bounded operation trace or lost-receipt ordering differs")
        reads = [r for r in trace if r["event"] == "read"]
        entered = original if number == 1 else recalled
        check([r["command"] for r in reads] == ["OPEN", f"READ_SOURCE {op}", f"READ_HISTORY {fern_op}", f"LOOKUP {op}"] and
              [r["request"] for r in reads] == [{"op": "open"}, {"op": "query", "operation": op},
                                               {"op": "query", "operation": fern_op}, {"op": "query", "operation": op}] and
              [r["state"] for r in reads] == [entered, entered, entered["history"], recalled],
              "Read commands or original-operation results differ")
    check(all(r["request"] == submission and r["receipt"] == receipt for r in (traces[0][3], traces[0][5])),
          "Serial submission, root publication or retry receipt differs")
    workers = lines(folder / "private-workers.jsonl")
    check(len({r["pid"] for r in workers}) == len(workers) and
          all(r["argv"] == WORKER and r["uid"] == uid and r["returncode"] == 0 and
              r["started"]["monotonic_ns"] < r["monotonic_ns"] for r in workers), "Unbound private worker invocation")
    expected = [("before", {"op": "open"}, original)]
    for number, trace in enumerate(traces, 1):
        for record in trace:
            response = record["state"] if record["event"] == "read" else {"status": "authorized", "request": submission}
            expected.append((f"boot-{number}", record["request"], response))
    expected.append(("after", {"op": "open"}, recalled))
    check([(w["scope"], w["request"], w["reply"]) for w in workers] == expected,
          "Receiver access log differs from the guest commands, first save or replay")
    for worker, record in zip(workers[1:-1], traces[0] + traces[1], strict=True):
        check(worker["monotonic_ns"] <= record["recorded"]["monotonic_ns"], "Worker completed after its gateway readback")
    head_files = [digest(folder / name / "registry-head.json") for name in ("before", "after-save")]
    check([(p["before_head_sha256"], p["after_head_sha256"]) for p in publishes] ==
          [(head_files[0], head_files[1]), (head_files[1], head_files[1])], "Publisher advanced the protected head incorrectly")
    first_events = lines(folder / "boot-1/events.jsonl")
    saves = [e["monotonic_ns"] for e in first_events if e.get("line", "").startswith("G4 REQ SAVE ")]
    timeout, = [e["monotonic_ns"] for e in first_events if e.get("line", "").startswith("G4 RECEIPT_TIMEOUT ")]
    check(len(saves) == 2 and saves[0] < publishes[0]["started"]["monotonic_ns"] <= publishes[0]["finished"]["monotonic_ns"] <
          traces[0][3]["recorded"]["monotonic_ns"] <= timeout < traces[0][4]["recorded"]["monotonic_ns"] < saves[1] <
          publishes[1]["started"]["monotonic_ns"] <= publishes[1]["finished"]["monotonic_ns"] <=
          traces[0][5]["recorded"]["monotonic_ns"], "First publication, timeout, original lookup and retry are out of sequence")
    return original, recalled, workers, publishes


def verify(folder):
    manifest = prior.manifest(folder)
    binding = read(folder / "binding.json")
    uid = binding["accounts"]["B"][1]
    frozen = binding["frozen"]
    check(binding["role"] == "B" and binding["role_directory"] == "/var/lib/reef-g4-private-state/B" and
          frozen["sealed_source_sha256"] == digest(folder / "sealed-source.txt") and
          frozen["image"]["init_sha256"] == digest(HERE / "index_guest.sh") and
          frozen["protocol_sha256"] == digest(HERE / "index_protocol.py") and frozen["files"] ==
          {"vmlinuz": KERNEL, **{name: digest(HERE / name) for name in
                                 ("index_store.py", "persistent_store.py", "resume_store.py", "review_store.py")}},
          "Source, installed entry or guest program differs from its archived binding")
    heads, receipt, raw, fern_op, fern = verify_storage(folder, uid)
    sealed = ["index-offer", "editions", "head.json", "index-offer/source.txt",
              "index-offer/offer.json", "index-offer/base-head.json"]
    for side in ("before", "after"):
        privacy = read(folder / f"privacy-{side}.json")
        paths = sealed + ([f"editions/{heads[-1]['sha256']}.json"] if side == "after" else [])
        check(privacy["actual_role_read_write"] == {k: [[k == "B"] * 2] * 2 for k in ("A", "B", "core")},
              "Protected historical state access differs")
        check(privacy["sealed_resources"] == paths and privacy["sealed_role_read_write"] ==
              {k: [[k == "B", False]] * len(paths) for k in ("A", "B", "core")}, "Private source or edition access differs")
    _, recalled, workers, publishes = verify_workers(folder, heads, receipt, raw, fern_op, fern, uid)
    boots = []
    for n in (1, 2):
        bootdir = folder / f"boot-{n}"
        boot, wire = boot_evidence(bootdir, n, binding, (receipt["operation"], fern_op))
        status = "pending" if n == 1 else recalled["activity"]["status"]
        verify_wire(boot, wire, n, heads, receipt, raw, fern_op, fern, status)
        post = read(bootdir / "post-release.json")
        check((post["index"], post["opportunity"], post["unit"], post["boot"], post["qemu_pid"], post["invocation"],
               post["instance"], post["generation"], post["receipt"]) ==
              (n, boot["grant"], boot["unit"], boot["boot"], boot["pid"], boot["invocation"],
               boot["instance"], 2, receipt), "Post-release identity or saved receipt differs")
        boots.append(boot)
    egress = verify_observers(folder, boots, binding)
    summary = read(folder / "summary.json")
    check(summary["verdict"] == "pass" and summary["runtime_removed"] is True and summary["units_absent"] is True and
          summary["run"] == binding["run"] and summary["measured_qemu_pids"] == [b["pid"] for b in boots] and
          summary["new_scoped_model_requests"] == 0 and summary["new_private_indexes"] == int(receipt["choice"] == "index"),
          "Stage closeout missing or unsuccessful")
    return {"verdict": "pass", "run": binding["run"], "manifest": manifest, "boots": boots,
            "activity_choice": receipt["choice"], "positive_index_branch_observed": receipt["choice"] == "index",
            "source_sha256": receipt["source_sha256"], "original_operation": receipt["operation"], "entries": receipt["entries"],
            "generation_sequence": [h["generation"] for h in heads], "published_edition_sha256": heads[-1]["sha256"],
            "identical_save_attempts": len(publishes), "durable_editions": 1, "observed_receiver_processes": len(workers),
            "historical_database_sha256": prior.H34_RELEASE, "historical_result": fern, "historical_decision": "rest",
            "sealed_resources_probed_before_and_after": [len(sealed), len(sealed) + 1], "egress": egress}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    directory = args.directory.resolve(strict=True)
    result = json.dumps(verify(directory), indent=2, ensure_ascii=True) + "\n"
    if args.output:
        check(not args.output.resolve().is_relative_to(directory), "Store the verification report outside the sealed evidence")
        with args.output.open("x", encoding="utf8", newline="\n") as dest:
            dest.write(result)
    print(result, end="")
