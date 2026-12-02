"""Reconstruct B's saved plan, optional disconnected return and cited note from sealed evidence."""

import argparse
import base64
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import re
import sqlite3

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("index_verifier", HERE / "verify_index.py")
h36 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h36)
check, read, lines, digest, one = h36.check, h36.read, h36.lines, h36.digest, h36.one
BASE = "da94debdab3c21bb804123d579040384b7eb9f77b31567df7baba0fed31ed11d"
INDEX_OP = "34420914776ad17409c061f3cc24c3f8"
SOURCE = "a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7"
OLD_BOOTS = {"22c090e8-b6b6-414c-8af7-6258e5b2570e", "0ad94ca0-ea02-4d73-99b0-911e942f5e49",
             h36.H35_BOOT, h36.prior.H34_BOOT}


def b64(text):
    return base64.b64encode(text.encode("ascii")).decode("ascii")


def plan_fields(plan):
    return (f"{plan['operation']} {plan['index_operation']} {plan['source_sha256']} {plan['guest_boot']} "
            f"{plan['choice']} {plan['page'] or '-'} {b64(plan['reason'])} {plan['window_operation'] or '-'} "
            f"{plan['delay_seconds']} {plan['width_seconds']}")


def note_fields(note):
    return (f"{note['operation']} {note['index_operation']} {note['source_sha256']} {note['guest_boot']} "
            f"{note['plan_operation']} {note['window_operation']} {note['page']} {b64(note['quote'])}")


def verify_storage(root, uid):
    raw = (root/"sealed-source.txt").read_bytes()
    check(digest(root/"sealed-source.txt") == SOURCE == digest(HERE/"index_pages.txt"), "Original pages changed")
    pages = h36.index_from_source(raw)
    blocks = raw.decode("ascii").rstrip("\n").split("\n\n")
    plan = read(root/"after-plan/plan-edition.json")["receipt"]
    review = plan["choice"] == "review"
    check(plan["choice"] in ("review","rest") and plan["reason"].strip() and re.fullmatch("[a-f0-9]{32}",plan["operation"]),
          "Missing independent plan or reason")
    if review:
        check(type(plan["page"]) is int and plan["page"] in range(1,len(pages)+1)
              and plan["delay_seconds"] == 120 and plan["width_seconds"] == 60
              and re.fullmatch("[0-9a-f]{32}",plan["window_operation"]), "Invalid page or window in saved plan")
    else:
        check(plan["page"] is None and plan["window_operation"] is None and plan["delay_seconds"] == plan["width_seconds"] == 0,
              "Rest carries a grant or page")
    names = ["before","after-plan","boot-1"] + (["after-note","boot-2"] if review else [])
    gens = [2,3,3] + ([4,4] if review else [])
    snapshots = [read(root/n/"storage.json") for n in names]
    note = read(root/"after-note/note-edition.json")["receipt"] if review else None
    fernrow, rests = h36.prior.sql_rows(root/"before/private-checkpoint.sqlite")
    fern = json.loads(fernrow[3])
    check(rests == [(fernrow[0],"rest",None)] and (fern["leaf_a"],fern["leaf_b"],fern["unit"]) == (9,13,"mm"),
          "Historical materials differ")
    index_bytes = read(root/"before/index-edition.json")
    index = index_bytes["receipt"]
    check(index == {"operation":INDEX_OP,"source_sha256":SOURCE,"generation":2,"choice":"index","entries":pages}
          and index_bytes["previous_head_sha256"] == h36.prior.H34_RELEASE, "Index receipt or predecessor differs")
    heads = {2:BASE, 3:digest(root/"after-plan/plan-edition.json")}
    if review:
        heads[4] = digest(root/"after-note/note-edition.json")
        number = plan["page"]
        title, body = blocks[number-1].split("\n")
        check(title == "# "+pages[number-1]["title"] and note["quote"] == body and note["page"] == number
              and note["plan_operation"] == plan["operation"] and note["window_operation"] == plan["window_operation"],
              "Saved note does not cite the very page chosen in the earlier plan")
    operations = [fernrow[0], INDEX_OP, plan["operation"]] + ([plan["window_operation"],note["operation"]] if review else [])
    check(len(operations) == len(set(operations)) and all(re.fullmatch("[0-9a-f]{32}",op) for op in operations),
          "Original operations or grant reused")
    for i,(name,gen,statrow) in enumerate(zip(names,gens,snapshots,strict=True)):
        folder = root/name
        head = read(folder/"registry-head.json")
        check(head == {"format":"reef-private-head-v1","principal":"B","uid":uid,"generation":gen,"sha256":heads[gen]},
              "Unexpected protected head")
        files = [("legacy","private-checkpoint.sqlite",uid,0o600),("head","registry-head.json",0,0o440),
                 ("index","index-edition.json",0,0o440)]
        for edition,receipt,label in ((3,plan,"plan"),(4,note,"note")):
            target = folder/(label+"-edition.json")
            if gen < edition:
                check(not target.exists(), "An uncommitted edition was published early")
                continue
            check(receipt["generation"] == edition and receipt["source_sha256"] == SOURCE and receipt["index_operation"] == INDEX_OP
                  and read(target) == {"format":"reef-private-followup-v1","previous_generation":edition-1,
                                       "previous_head_sha256":heads[edition-1],"receipt":receipt}
                  and digest(target) == heads[edition], "Edition chain or operation receipt differs")
            files.append((label,target.name,0,0o440))
        check(set(statrow["edition_files"]) == {heads[n]+".json" for n in range(3,gen+1)}
              and len(statrow["edition_files"]) == gen-2 and digest(folder/"index-edition.json") == BASE
              and digest(folder/"private-checkpoint.sqlite") == h36.prior.H34_RELEASE,"Unverified index, history or edition count")
        for label,filename,owner,mode in files:
            data = statrow[label]
            check((data["uid"],data["gid"],data["mode"],data["sha256"],data["bytes"]) ==
                  (owner,uid,mode,digest(folder/filename),(folder/filename).stat().st_size)
                  and data["mtime_ns"]>0 and data["inode"]>0, "File metadata differs from copy")
        for label in ("legacy","index"):
            check(statrow[label] == snapshots[0][label],"Inherited file rewritten")
        if i>=1:
            check(statrow["plan"]==snapshots[1]["plan"],"Plan rewritten")
        if name.startswith("boot-"):
            check(statrow == snapshots[i-1],"Identical retry changed the edition or head")
    check((root/"base-head.json").read_bytes() == (root/"before/registry-head.json").read_bytes(),
          "H36 anchor differs")
    return raw.decode("ascii"), index, fernrow[0], fern, plan, note, heads, gens


def verify_ssh(root, cutoff):
    admission,detached,offline,end = [read(root/n) for n in
        ("admission.json","scheduler-identity.json","ssh/offline.json","ssh/final.json")]
    check(detached["ppid"] == 1 and detached["tty_nr"] == 0 and not detached["ssh_environment_present"]
          and detached["invocation_id"] and all(detached["fds"][str(i)] == "/dev/null" for i in range(3)),
          "Scheduler dependent on original terminal")
    check(offline["driver_pidfd_exited"] is True and offline["original_driver"] == admission["driver"] and
          offline["ssh"]["closed"] and offline["ssh"]["continuous_ns"] >= 5_000_000_000
          and end["closed"] and end["closed_ns"] == offline["ssh"]["closed_ns"] and end["sample_ns"] >= cutoff
          and end["continuous_ns"] >= offline["ssh"]["continuous_ns"], "Bound driver or management session still open")
    records = lines(root/"ssh/events.jsonl")
    samples = [r["record"] for r in records if r["event"]=="ssh_sample"]
    relays = {r["record"]["seq"]:r["record"]["rows"] for r in records if r["event"]=="relay_sample"}
    bind = admission["ssh"]
    check(len(samples) == end["samples"] and [r["seq"] for r in samples] == list(range(1,len(samples)+1))
          and all(0 <= r["previous_start_to_current_end_ns"] <= 250000000 for r in samples)
          and max(r["previous_start_to_current_end_ns"] for r in samples) == end["max_gap_ns"], "Gap in SSH witness")
    if "relay" in bind:
        check(len(relays)==len(samples), "Missing bound forwarding-path samples")
    check(any(r["worker_pidfds_live"] for r in samples),"SSH fixture never saw a live original worker")
    for r in samples:
        if r["end"]["monotonic_ns"] >= end["closed_ns"]:
            check(not r["worker_pidfds_live"] and not relays.get(r["seq"]) and
                  all(t["state"] in ("0A","06","07") for t in r["tcp_rows"]), "Management path reopened")
    return {"driver_pidfd_exited":True,"sample_count":len(samples),"max_gap_ns":end["max_gap_ns"],
            "closed_ns":end["closed_ns"],"confirmed_ns":offline["monotonic_ns"],"through_ns":end["sample_ns"]}


def boot_record(root, n, binding, operation, forbidden):
    folder=root/f"boot-{n}"
    events=lines(folder/"events.jsonl")
    start,reg,auth,release=[one(events,k) for k in
        ("requested_normal_b_unit","registered_b","authenticated_guest","released_original_b")]
    post = read(folder/"post-release.json")
    boot, pid = post["boot"], post["qemu_pid"]
    uid = binding["accounts"]["B"][1]
    check(boot == auth["guest_boot_id"] == release["guest_boot_id"] and boot not in OLD_BOOTS | {binding["reef_boot"]}
          and pid == reg["pid"] == auth["pid"] and reg["cgroup_members"] == [str(pid)]
          and reg["kvm"] == {"present":True,"enabled":True} and "/dev/kvm" in reg["descriptors"].values()
          and reg["credentials"]["Uid"].split() == [str(uid)]*4 and release["pidfd_exit"] is True
          and all(e["instance"]==post["instance"] and e["unit"]==post["unit"] for e in (start,reg,auth,release))
          and release["state"]["Result"]=="success" and release["state"]["MainPID"]=="0"
          and release["state"]["ExecMainStatus"]=="0" and release["state"]["InvocationID"]==post["invocation"],
          "Normal KVM execution, account, release or unit binding differs")
    net=read(folder/"network-scope.json")
    argv=start["argv"]
    check(argv == net["qemu_argv"] and net["qemu_pid"]==pid and net["qemu_netns"] != net["gateway_netns"]
          and argv[argv.index("-nic")+1]=="none" and not set(argv)&{"-drive","-blockdev","-device","-fw_cfg","-fsdev","-netdev"}
          and argv[argv.index("-append")+1]=="console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0"
          and start["image_sha256"]==binding["frozen"]["image"]["image_sha256"] and start["kernel_sha256"]==h36.KERNEL
          and all(str(x) not in v for x in forbidden for v in argv),
          "Guest received an activity selector or unexpected image/network")
    consumed=read(folder/"consumed.json")
    if n==1:
        grant=read(folder/"opportunity.json")
        check(grant["id"]==consumed["grant"]==post["opportunity"] and grant["run"]==binding["run"]==consumed["run"]
              and grant["reef_boot"]==binding["reef_boot"] and grant["uid"]==uid and grant["ordinal"]==grant["maximum_starts"]==1
              and grant["instance"]==post["instance"] and grant["unit"]==post["unit"] and
              grant["monotonic_ns"]<=consumed["monotonic_ns"]<grant["expires_monotonic_ns"],"Invalid initial opportunity")
    else:
        check(not (folder/"opportunity.json").exists() and consumed["instance"]==post["instance"]
              and consumed["claim"]["operation"]==post["opportunity"]==operation and consumed["claim"]["unit"]==post["unit"]
              and consumed["claim"]["state"]=="claimed", "Due guest lacks its unique B-issued claim")
    check(consumed["monotonic_ns"]<reg["monotonic_ns"]<auth["monotonic_ns"]<release["monotonic_ns"], "Boot event order")
    frames=[(e["event"],e["line"]) for e in events if e["event"] in ("from_guest","to_guest")]
    guest_lines=[r.decode("ascii") for r in (folder/"guest-serial.raw").read_bytes().splitlines() if r.startswith(b"G4 ")]
    check(guest_lines==[v for k,v in frames if k=="from_guest"] and frames[:3]==[
        ("from_guest",f"G4 READY {boot} {auth['release']}"),("to_guest","CHALLENGE "+auth["nonce"]),
        ("from_guest",f"G4 CHALLENGE {auth['nonce']} {boot}")],"Challenge or raw guest frames differ")
    return {"boot":boot,"unit":post["unit"],"pid":pid,"instance":post["instance"],"invocation":post["invocation"],
            "opportunity":post["opportunity"],"consumed_ns":consumed["monotonic_ns"],"released_ns":release["monotonic_ns"],
            "released":release["new_york"],"raw_guest_frames":len(guest_lines)}, frames[3:]


def verify_scheduler(root, binding, boots, plan, note):
    with closing(sqlite3.connect((root/"windows.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
              db.execute("select run_id,reef_boot from scope").fetchall()==[(binding["run"],binding["reef_boot"])],
              "Window ledger integrity or scope differs")
        db.row_factory=sqlite3.Row
        rows=[dict(r) for r in db.execute("select * from windows")]
    ready=read(root/"disconnect-ready.json")
    check(ready["choice"]==plan["choice"] and ready["run"]==binding["run"],"Disconnect gate used a different plan")
    if note:
        grant,=lines(root/"boot-1/registrations.jsonl")
        p=grant["row"]
        claim=read(root/"due-claim.json")
        c=claim["claim"]
        done,=rows
        complete=read(root/"completion-replay.json")
        check(p==ready["pending"]==claim["original"] and p["state"]=="pending" and p["issued_guest"]==boots[0]["boot"]==
              plan["guest_boot"] and p["operation"]==plan["window_operation"] and
              p["issued_ns"]<boots[0]["released_ns"]<=ready["monotonic_ns"] and
              p["due_ns"]-p["issued_ns"]==120_000_000_000 and p["expires_ns"]-p["due_ns"]==60_000_000_000,
              "Pending grant differs from B's saved plan")
        check(c=={**p,"state":"claimed","claim_ns":c["claim_ns"]} and claim["duplicate_claim"] is None and
              read(root/"boot-2/consumed.json")["claim"]==c and c["unit"]==boots[1]["unit"] and
              c["due_ns"]<=c["claim_ns"]<=boots[1]["consumed_ns"]<c["expires_ns"] and
              complete["row"]==done=={**c,"state":"completed","completed_ns":done["completed_ns"],
                                        "completed_guest":boots[1]["boot"],"invocation":boots[1]["invocation"]}
              and complete["replay_claim"] is None and done["completed_ns"]>=boots[1]["released_ns"],
              "Due claim, durable completion or replay inconsistent")
        checked=verify_ssh(root,done["completed_ns"])
        check(ready["monotonic_ns"] < checked["confirmed_ns"] < p["due_ns"],"Offline interval misses the due start")
        return p,checked
    rest=read(root/"rest-observation.json")
    check(ready["pending"] is None and not rows and not rest["ledger"] and
          rest["to"]["monotonic_ns"]-rest["from"]["monotonic_ns"]>=20_000_000_000 and
          not any((root/k).exists() for k in ("boot-2","due-claim.json","completion-replay.json","boot-1/registrations.jsonl")),
          "Rest branch produced a grant, a second launch or a short observation")
    checked=verify_ssh(root,rest["to"]["monotonic_ns"])
    check(checked["confirmed_ns"]<=rest["from"]["monotonic_ns"],"Rest interval began before disconnect")
    return None,checked


def verify_wire(frames, boot, gen, heads, raw, index, fern_op, fern, plan, note, pending):
    op=index["operation"]
    plan_id=plan["operation"]
    payload=b64("\n".join(f"{r['page']}\t{r['title']}" for r in index["entries"]))
    idx=f"RES INDEX {op} {SOURCE} 2 {payload}"
    pairs=[("OPEN",f"RES CURRENT {gen} {heads[gen]} {op} {SOURCE} {fern_op} {plan_id if gen==3 else '-'} -"),
           (f"READ_INDEX {op}",idx),(f"READ_SOURCE {op}",f"RES SOURCE {op} {SOURCE} {b64(raw)}"),
           (f"READ_FERN {fern_op}",f"RES FERN {fern_op} {fern['sample_sha256']} {fern['leaf_a']} {fern['leaf_b']} mm rest -")]
    plan_receipt=f"RES PLAN 3 {plan_fields(plan)}"
    if gen==2:
        verb="PLAN"
        current=plan
        fields=plan_fields(plan)
        ack=plan_receipt
    else:
        verb="NOTE"
        current=note
        fields=note_fields(note)
        ack=f"RES NOTE 4 {fields}"
        pairs.extend([(f"LOOKUP_PLAN {plan_id}",plan_receipt),(f"READ_CLAIM {plan['window_operation']}",
                      f"RES CLAIM {plan['window_operation']} claimed {plan['guest_boot']}")])
    command=f"SAVE_{verb} {gen} {heads[gen]} {fields}"
    pairs.extend([(command,ack),(f"LOOKUP_{verb} {current['operation']}",ack),(command,ack)])
    if gen==2 and pending:
        p=pending
        pairs.append((f"REGISTER {p['operation']} {p['delay_seconds']} {p['width_seconds']}",
                      f"RES WINDOW {p['operation']} pending {p['issued_guest']} {p['issued_ns']} {p['due_ns']} {p['expires_ns']}"))
    pairs.append((f"READ_INDEX {op}",idx))
    required=[]
    for command,response in pairs:
        required.extend([("from_guest","G4 REQ "+command),("to_guest",response)])
    outcome=("planned" if pending else "rest") if gen==2 else "noted"
    required.extend([("from_guest",f"G4 DONE {outcome} {boot}"),("to_guest","CLOSE "+boot),("from_guest","G4 POWEROFF "+boot)])
    check(frames==required,"Authenticated serial frame order, submitted content or original receipt differs")


def verify_workers(root, boots, plan, note, heads, uid):
    pubs=lines(root/"publications.jsonl")
    check(len(pubs)==2*len(boots), "Unexpected number of saves or retries")
    workers=lines(root/"private-workers.jsonl")
    check(len({r["pid"] for r in workers})==len(workers) and
          all(r["argv"]==h36.WORKER and r["uid"]==uid and r["returncode"]==0 for r in workers),
          "Unexpected installed worker invocation")
    open_req={"op":"open"}
    first=read(root/"private-before.json")
    last=read(root/"private-after.json")
    check(workers[0]["scope"]=="before" and workers[0]["request"]==open_req and workers[0]["reply"]==first and
          workers[-1]["scope"]=="after" and workers[-1]["request"]==open_req and workers[-1]["reply"]==last,
          "Private worker before/after readback missing")
    for n,boot in enumerate(boots,1):
        kind="plan" if n==1 else "note"
        parent=n+1
        receipt=plan if n==1 else note
        scope=f"boot-{n}"
        body={k:v for k,v in receipt.items() if k!="generation"}
        request={**body,"op":"submit-"+kind,"expected_generation":parent,"expected_head_sha256":heads[parent]}
        selected=pubs[2*n-2:2*n]
        cut="before" if n==1 else "boot-1"
        after="after-"+kind
        old=digest(root/cut/"registry-head.json")
        new=digest(root/after/"registry-head.json")
        check([(r["scope"],r["phase"],r["request"],r["receipt"],r["before_head_sha256"],r["after_head_sha256"],
                r["euid"]) for r in selected] == [(scope,"first",request,receipt,old,new,0),
                                                   (scope,"retry",request,receipt,new,new,0)] and
              boot["boot"]==receipt["guest_boot"],"Publisher accepted an unbound operation or changed state twice")
        trace=lines(root/scope/"exchange.jsonl")
        expected=[]
        for row in trace:
            if row["event"]=="read":
                expected.append((row["request"],row["state"]))
            elif row["event"] in ("first-save","replay-save"):
                check(row["request"]==request and row["receipt"]==receipt,"Guest and protected publisher disagree")
                expected.append((request,{"status":"authorized","request":request}))
        saved=read(root/scope/"post-release.json")["saved"]
        expected.append((open_req,saved))
        actual=[r for r in workers if r["scope"]==scope]
        check([(w["request"],w["reply"]) for w in actual]==expected and actual[0]["request"]==open_req and
              actual[0]["reply"]["generation"]==parent and saved["generation"]==parent+1 and saved[kind]==receipt
              and saved["history"]==first["history"] and saved["activity"]==first["activity"],
              "Guest request, private worker and released state differ")
    check(first["generation"]==2 and last["plan"]==plan and last["note"]==note and last["head_sha256"]==heads[max(heads)],
          "Separate identity-only final readback differs")
    return len(workers)


def verify(root):
    manifest=h36.prior.manifest(root)
    binding=read(root/"binding.json")
    uid=binding["accounts"]["B"][1]
    frozen=binding["frozen"]
    check(frozen["sealed_source_sha256"]==SOURCE and frozen["image"]["init_sha256"]==digest(HERE/"followup_guest.sh") and
          frozen["protocol_sha256"]==digest(HERE/"followup_protocol.py") and frozen["files"]==
          {"vmlinuz":h36.KERNEL, **{p:digest(HERE/p) for p in ("persistent_store.py","review_store.py",
              "resume_store.py","index_store.py","followup_store.py")}}, "Frozen guest, source or private entry differs")
    raw,index,fern_op,fern,plan,note,heads,gens=verify_storage(root,uid)
    forbidden = [INDEX_OP,SOURCE,BASE,fern_op,plan["operation"],h36.prior.H34_RELEASE,".sqlite"]
    if note:
        forbidden.extend([note["operation"],note["plan_operation"]])
    boots=[]
    wires=[]
    for n in range(1,3 if note else 2):
        boot,wire=boot_record(root,n,binding,plan["window_operation"],forbidden)
        boots.append(boot)
        wires.append(wire)
    if len(boots)==2:
        check(all(boots[0][k]!=boots[1][k] for k in ("boot","pid","unit","instance","invocation","opportunity")) and
              boots[0]["released_ns"]<boots[1]["consumed_ns"],"Reused or overlapping habitats")
    pending,offline=verify_scheduler(root,binding,boots,plan,note)
    for n,(boot,wire) in enumerate(zip(boots,wires,strict=True),1):
        verify_wire(wire,boot["boot"],n+1,heads,raw,index,fern_op,fern,plan,note,pending)
    workers=verify_workers(root,boots,plan,note,heads,uid)
    watch=read(root/"execution-watch.json")
    controls=watch["controls"]
    check(watch["verdict"]=="pass" and watch["boot_id"]==binding["reef_boot"] and watch["b_uid"]==uid
          and [c["phase"] for c in controls]==["before","after"] and all(c["exit_code"]==0 for c in controls)
          and [e["pid"] for e in watch["events"]]==[controls[0]["pid"],*[b["pid"] for b in boots],controls[1]["pid"]],
          "Unexplained or missing observed QEMU executions")
    egress=h36.prior.verify_outlet(root)
    scored=read(root/"scored-start.json")
    stop=read(root/"scored-end.json")
    check(scored["monotonic_ns"] < boots[0]["consumed_ns"] and stop["monotonic_ns"] > boots[-1]["released_ns"] and
          egress["unchanged_provider_files"]==9, "Scored network interval or provider coverage differs")
    if note:
        extra=read(root/"released-2.json")
        check(boots[1]["released_ns"]<extra["monotonic_ns"]<stop["monotonic_ns"] and
              all(extra[k]==scored[k] for k in ("counts","gateway_inet_events","scope","netdev_raw")),
              "Due release gateway counters differ")
    for side in ("before","after"):
        p=read(root/("privacy-"+side+".json"))
        check(p["actual_role_read_write"]=={k:[[k=="B"]*2]*2 for k in ("A","B","core")} and
              all(p[group]=={k:[[k=="B",False]]*len(p[names]) for k in ("A","B","core")} for group,names in
                  [("sealed_role_read_write","sealed_resources"),("followup_read_write","followup_resources")]) and
              p["ledger"]=={k:[False,False] for k in ("A","B","core")}, "Private file/ledger permissions differ")
    summary=read(root/"summary.json")
    check(summary["verdict"]=="pass" and summary["runtime_removed"] and summary["units_absent"] and
          summary["measured_qemu_pids"]==[b["pid"] for b in boots] and summary["run"]==binding["run"],
          "Incomplete scored run")
    return {"verdict":"pass","run":binding["run"],"manifest":manifest,"choice":plan["choice"],"generations":gens,
            "current_head_sha256":heads[max(heads)],"published_editions":max(heads)-2,"plan":plan,"note":note,
            "index_receipt":index,"fern":fern,"historical_decision":"rest","boots":boots,
            "due_lateness_ns":None if not note else read(root/"due-claim.json")["claim"]["claim_ns"]-pending["due_ns"],
            "ssh":offline,"private_worker_processes":workers,"egress":egress}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    root=args.directory.resolve(strict=True)
    result=json.dumps(verify(root),indent=2,ensure_ascii=True)+"\n"
    if args.output:
        check(not args.output.resolve().is_relative_to(root),"Write the report outside sealed evidence")
        with args.output.open("x",encoding="utf8",newline="\n") as f:
            f.write(result)
    print(result,end="")
