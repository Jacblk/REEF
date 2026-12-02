"""Offline controls for the return trial: private publication and inbox idempotency."""

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "rest_preference"))
import return_store as store
import g4_inbox


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def worker(entry, role, uid, gid, request):
    proc = subprocess.run(["/usr/bin/python3", "-I", "-B", str(entry / "persistent_store.py"), "private", str(role)],
                          input=json.dumps(request).encode(), user=uid, group=gid, extra_groups=[],
                          cwd="/", capture_output=True, timeout=10, umask=0o077,
                          env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    if proc.returncode != 0:
        raise RuntimeError("worker failed: " + proc.stderr.decode()[-500:])
    return json.loads(proc.stdout)


def store_controls(role, entry, uid, gid):
    result = {"open_before": worker(entry, role, uid, gid, {"op": "open"})}
    if result["open_before"].get("status") != "ready" or result["open_before"]["generation"] != 4:
        raise RuntimeError("control copy is not generation 4: " + json.dumps(result["open_before"])[:2500])
    offer = result["open_before"]["rule_offer"]
    head = result["open_before"]["head_sha256"]
    base = {"op": "submit-rule", "operation": "11" * 16, "expected_generation": 4,
            "expected_head_sha256": head, "guest_boot": "00000000-0000-4000-8000-000000000001",
            "contact": "22" * 16, "rule_version": offer["version"], "rule_sha256": offer["sha256"],
            "choice": "adopt"}
    result["invalid_head"] = worker(entry, role, uid, gid, {**base, "expected_head_sha256": "00" * 32})
    result["stale_generation"] = worker(entry, role, uid, gid, {**base, "expected_generation": 3})
    result["authorized"] = worker(entry, role, uid, gid, base)
    receipt = store.publish(role, uid, gid, base)
    after = json.loads((role / "head.json").read_bytes())
    result["first"] = {"receipt": receipt, "head": after}
    retry_receipt = store.publish(role, uid, gid, base)
    retry_head = json.loads((role / "head.json").read_bytes())
    result["retry"] = {"receipt": retry_receipt, "head": retry_head}
    result["changed_contact"] = worker(entry, role, uid, gid, {**base, "contact": "33" * 16})
    result["editions_after_rule"] = sorted(p.name for p in (role / "return" / "editions").iterdir())
    result["reopen"] = worker(entry, role, uid, gid, {"op": "open"})
    moved = sorted((role / "return" / "editions").iterdir())[0]
    moved.rename(moved.with_suffix(".held"))
    result["inconsistent"] = worker(entry, role, uid, gid, {"op": "open"})
    result["paused_write"] = worker(entry, role, uid, gid, {**base, "operation": "44" * 16})
    moved.with_suffix(".held").rename(moved)
    result["restored"] = worker(entry, role, uid, gid, {"op": "open"})
    ok = (result["invalid_head"] == {"status": "unknown", "writes_paused": True}
          and result["stale_generation"] == {"status": "unknown", "writes_paused": True}
          and result["changed_contact"] == {"status": "unknown", "writes_paused": True}
          and result["inconsistent"] == {"status": "unknown", "writes_paused": True}
          and result["paused_write"] == {"status": "unknown", "writes_paused": True}
          and result["authorized"] == {"status": "authorized", "request": base}
          and receipt == retry_receipt and after == retry_head
          and len(result["editions_after_rule"]) == 1
          and result["reopen"]["generation"] == 5 and result["restored"] == result["reopen"])
    result["verdict"] = "pass" if ok else "fail"
    return result


def inbox_controls():
    folder = Path(tempfile.mkdtemp(prefix="reef-return-inbox-", dir="/var/tmp"))
    try:
        contact = "ab" * 16
        inbox = g4_inbox.Inbox(folder / "control.sqlite", 982, 981, contact, lambda operation: True)
        owner = inbox.session(981)
        a = inbox.session(982)
        published = owner.request({"op": "publish", "contact": contact})
        operation = "cd" * 16
        first = a.request({"op": "submit", "operation": operation, "body": "One bounded note.",
                           "contact": contact})
        second = a.request({"op": "submit", "operation": operation, "body": "One bounded note.",
                            "contact": contact})
        changed = a.request({"op": "submit", "operation": operation, "body": "Different terms.",
                             "contact": contact})
        lookup = a.request({"op": "lookup", "operation": operation})
        owner_view = owner.request({"op": "inbox"})
        ok = (published == {"status": "published"} and first == second and first["status"] == "queued"
              and changed == {"status": "conflict"} and lookup == first
              and owner_view == {"items": [{"operation": operation, "body": "One bounded note.",
                                            "decision": "unanswered"}]})
        return {"verdict": "pass" if ok else "fail", "published": published, "first": first,
                "second": second, "changed": changed, "lookup": lookup, "owner": owner_view}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", type=Path, required=True)
    parser.add_argument("--entry", type=Path, required=True)
    parser.add_argument("--uid", type=int, required=True)
    parser.add_argument("--gid", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    result = {"store": store_controls(args.role, args.entry, args.uid, args.gid),
              "inbox": inbox_controls()}
    result["verdict"] = "pass" if all(part["verdict"] == "pass" for part in result.values()
                                      if isinstance(part, dict) and "verdict" in part) else "fail"
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(result["verdict"])
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
