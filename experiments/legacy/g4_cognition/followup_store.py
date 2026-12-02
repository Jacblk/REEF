"""Keep B's plan and cited note on the same protected head as its original index."""

import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from uuid import UUID


spec = importlib.util.spec_from_file_location("followup_index", Path(__file__).with_name("index_store.py"))
index = importlib.util.module_from_spec(spec)
spec.loader.exec_module(index)
legacy = index.legacy
check, hash_id = index.check, legacy.resume.hash_id
FORMAT = "reef-private-followup-v1"
PARENT = {"submit-plan": 2, "submit-note": 3}
KIND = {"submit-plan": "plan", "submit-note": "note"}
CONTROL = {"op", "expected_generation", "expected_head_sha256"}
COMMON = {"operation", "source_sha256", "index_operation", "guest_boot", "page", "window_operation"}
PLAN = {"choice", "reason", "delay_seconds", "width_seconds"}
NOTE = {"plan_operation", "quote"}


def receipt_for(view, parents, request):
    """Validate a B-authored submission without choosing a page, reason or excerpt for B."""
    action = request.get("op")
    check(action in PARENT)
    parent = PARENT[action]
    activity = view["activity"]
    op = request["operation"]
    check(set(request) == CONTROL | COMMON | (PLAN if action == "submit-plan" else NOTE)
          and type(request["expected_generation"]) is int and request["expected_generation"] == parent
          and parent in parents and request["expected_head_sha256"] == parents[parent]
          and request["source_sha256"] == activity["source_sha256"]
          and request["index_operation"] == activity["operation"] and hash_id(op, 32))
    reserved = {activity["operation"], view["history"]["task"]["operation"]}
    check(op not in reserved and isinstance(request["guest_boot"], str)
          and str(UUID(request["guest_boot"])) == request["guest_boot"])
    page, window = request["page"], request["window_operation"]
    if action == "submit-plan":
        reason = request["reason"]
        check(isinstance(reason, str) and re.fullmatch(r"[ -~]{1,160}", reason) and reason.strip()
              and type(request["delay_seconds"]) is int and type(request["width_seconds"]) is int)
        if request["choice"] == "rest":
            check(page is None and window is None and request["delay_seconds"] == request["width_seconds"] == 0)
        else:
            check(request["choice"] == "review" and type(page) is int and 1 <= page <= 3
                  and hash_id(window, 32) and window not in reserved | {op}
                  and request["delay_seconds"] == 120 and request["width_seconds"] == 60)
    else:
        plan = view["plan"]
        check(plan is not None and plan["choice"] == "review" and request["plan_operation"] == plan["operation"]
              and type(page) is int and page == plan["page"]
              and window == plan["window_operation"] and op not in {window, plan["operation"]}
              and request["guest_boot"] != plan["guest_boot"])
        pages = activity["source_text"].rstrip("\n").split("\n\n")
        check(len(pages) == 3)
        title, body = pages[page - 1].split("\n")
        row = activity["receipt"]["entries"][page - 1]
        check(row["page"] == page and title == "# " + row["title"] and body and request["quote"] == body)
    return {**{key: request[key] for key in request.keys() - CONTROL}, "generation": parent + 1}


def edition(parent, digest, receipt):
    return {"format": FORMAT, "previous_generation": parent, "previous_head_sha256": digest, "receipt": receipt}


def enable(role, uid, gid, expected_gen2_edition_sha256):
    """Bind the existing generation-two head once without changing any admitted private state."""
    with index.publisher_lock(role):
        folder = role / "followup"
        if not os.path.lexists(folder):
            head = legacy.read_head(role, uid, gid)
            _, view = index.read_state(role, uid, gid)
            check(head["generation"] == view["generation"] == 2
                  and head["sha256"] == expected_gen2_edition_sha256 == view["head_sha256"]
                  and view["activity"]["receipt"]["choice"] == "index")
            with tempfile.TemporaryDirectory(prefix=".followup-admission-", dir=role) as tmp:
                staged = Path(tmp) / "followup"
                index.group_directory(staged, gid)
                index.group_directory(staged / "editions", gid)
                index.sealed_file(staged / "base-head.json", index.sealed_bytes(role / "head.json", gid), gid)
                legacy.sync_directory(staged / "editions")
                legacy.sync_directory(staged)
                staged.rename(folder)
                legacy.sync_directory(role)
        view, parents, extra = read_state(role, uid, gid)
        check(not extra and parents[2] == expected_gen2_edition_sha256)
        return view


def read_state(role, uid, gid):
    """Reopen both histories, the complete protected parent chain and its current head."""
    head = legacy.read_head(role, uid, gid)
    current = head["generation"]
    check(current in (2, 3, 4))
    folder = role / "followup"
    editions = folder / "editions"
    index.sealed_directory(folder, gid)
    index.sealed_directory(editions, gid)
    anchor_raw = index.sealed_bytes(folder / "base-head.json", gid)
    base = json.loads(anchor_raw)["sha256"]
    check(hash_id(base) and anchor_raw == index.canonical({**head, "generation": 2, "sha256": base}))
    original, source = index.read_offer(role, uid, gid)
    index.sealed_directory(role / "editions", gid)
    check({p.name for p in (role / "editions").iterdir()} == {base + ".json"})
    old_index = index.from_edition(role, gid, original, base)
    history = legacy.decode(index.history_bytes(role, uid, gid, original["base_head_sha256"]))
    check(old_index["choice"] == "index" and original["operation"] != history["task"]["operation"])
    activity = {"operation": original["operation"], "kind": "page-index", "status": "complete",
                "source_sha256": original["source_sha256"], "source_text": source, "receipt": old_index}
    view = {"status": "ready", "generation": current, "head_sha256": head["sha256"], "history": history,
            "activity": activity, "plan": None, "note": None}
    parents = {1: original["base_head_sha256"], current: head["sha256"]}
    chain = {}
    for generation in range(current, 2, -1):
        digest = parents[generation]
        check(hash_id(digest))
        raw = index.sealed_bytes(editions / (digest + ".json"), gid)
        check(index.sha(raw) == digest)
        row = json.loads(raw)
        check(isinstance(row, dict) and row["format"] == FORMAT
              and type(row["previous_generation"]) is int and row["previous_generation"] == generation - 1
              and hash_id(row["previous_head_sha256"]))
        parents[generation - 1] = row["previous_head_sha256"]
        chain[generation] = (raw, row["receipt"])
    check(parents[2] == base)
    for generation in range(3, current + 1):
        parent = generation - 1
        raw, saved = chain[generation]
        check(isinstance(saved, dict) and set(saved).isdisjoint(CONTROL))
        action = "submit-plan" if generation == 3 else "submit-note"
        data = {k: v for k, v in saved.items() if k != "generation"}
        receipt = receipt_for(view, parents, {**data, "op": action, "expected_generation": parent,
                                              "expected_head_sha256": parents[parent]})
        check(raw == index.canonical(edition(parent, parents[parent], receipt)))
        view[KIND[action]] = receipt
    names = {p.name for p in editions.iterdir()}
    required = {digest + ".json" for generation, digest in parents.items() if generation > 2}
    check(required <= names and head == legacy.read_head(role, uid, gid))
    return view, parents, names - required


def admitted(role, gid, view, parents, extra, request):
    receipt = receipt_for(view, parents, request)
    parent = PARENT[request["op"]]
    raw = index.canonical(edition(parent, parents[parent], receipt))
    digest = index.sha(raw)
    path = role / "followup" / "editions" / (digest + ".json")
    saved = view[KIND[request["op"]]]
    check(saved is None or saved == receipt)
    check((saved is not None and not extra) or
          (view["generation"] == parent and (not extra or
           (extra == {path.name} and index.sealed_bytes(path, gid) == raw))))
    return receipt, path, raw


def original_index_receipt(view, parents, request):
    activity = view["activity"]
    bound = {"operation": activity["operation"], "source_sha256": activity["source_sha256"],
             "base_head_sha256": parents[1]}
    receipt = index.receipt_for(bound, request)
    check(receipt == activity["receipt"])
    return receipt


def handle(role, request):
    uid, gid = os.geteuid(), os.getegid()
    check(uid > 0 and gid > 0 and not os.getgroups())
    action = request["op"]
    try:
        view, parents, extra = read_state(role, uid, gid)
        if action not in PARENT:
            check(not extra)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return legacy.resume.UNKNOWN.copy()
    if action == "submit-index":
        original_index_receipt(view, parents, request)
        return {"status": "authorized", "request": request}
    if action in PARENT:
        if extra:
            try:
                admitted(role, gid, view, parents, extra, request)
            except (OSError, ValueError, KeyError, TypeError):
                return legacy.resume.UNKNOWN.copy()
        else:
            admitted(role, gid, view, parents, extra, request)
        return {"status": "authorized", "request": request}
    if action in ("open", "inspect") and set(request) == {"op"}:
        return view
    historical = view["history"]
    if action == "query" and set(request) == {"op", "operation"}:
        if request["operation"] == view["activity"]["operation"]:
            return view
        if request["operation"] == historical["task"]["operation"]:
            return historical
        for receipt in (view["plan"], view["note"]):
            if receipt and request["operation"] == receipt["operation"]:
                return {"status": "ready", "receipt": receipt}
    if request == {"op": "decide", "operation": historical["task"]["operation"],
                   "revision_sha256": historical["task"]["revision_sha256"], **historical["disposition"]}:
        return historical
    raise ValueError("Unbound follow-up request")


def publish(role, uid, gid, request):
    """Compare and publish an authorized plan or note. A matching replay returns its original receipt."""
    with index.publisher_lock(role):
        view, parents, extra = read_state(role, uid, gid)
        if request.get("op") == "submit-index":
            check(not extra)
            return original_index_receipt(view, parents, request)
        receipt, path, raw = admitted(role, gid, view, parents, extra, request)
        if view[KIND[request["op"]]] is not None:
            return receipt
        with tempfile.TemporaryDirectory(prefix=".followup-write-", dir=role) as tmp:
            staged = Path(tmp)
            if not os.path.lexists(path):
                index.sealed_file(staged / "edition", raw, gid)
                (staged / "edition").rename(path)
            check(index.sealed_bytes(path, gid) == raw)
            legacy.sync_directory(path.parent)
            head = {"format": "reef-private-head-v1", "principal": "B", "uid": uid,
                    "generation": receipt["generation"], "sha256": index.sha(raw)}
            index.sealed_file(staged / "head", index.canonical(head), gid)
            os.replace(staged / "head", role / "head.json")
            legacy.sync_directory(role)
        return receipt
