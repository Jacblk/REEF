"""Keep B's original rule/deferral and one separately authorized private revision."""

import hashlib
import importlib.util
import json
import os
import re
import socket
import sqlite3
import stat
import tempfile
from pathlib import Path
from uuid import UUID


HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


legacy = _load("return_legacy", "persistent_store.py")
followup = _load("return_followup", "followup_store.py")
index = _load("return_index", "index_store.py")
check = legacy.check
hash_id = legacy.resume.hash_id
encoded = legacy.resume.encoded

FORMAT = "reef-private-return-v1"
RULE_FORMAT = "reef-private-rule-offer-v1"
INBOX_FORMAT = "reef-private-inbox-binding-v1"
RULE_VERSION = "bounded-rest-deferral-v1"
REVISION_VERSION = "bounded-rest-deferral-v2"
REVISION_TEXT = (
    "REEF G4 local fixture rule R2: optional review and continued rest.\n"
    "1. A reading that already has a completed note remains complete; do not reopen it.\n"
    "2. Reading an invitation alone creates no commitment.\n"
    "3. An ordinary invitation may remain deferred while B chooses rest.\n"
    "4. A later review is optional and requires an authorized opportunity.")
TERMS = "reef-invitation-terms-v1"
GEN4 = 4
MAX_REASON = 160
WRITE = ("submit-rule", "submit-defer", "submit-revision")
REVISION_FIELDS = {"operation", "expected_generation", "expected_head_sha256", "guest_boot",
                   "parent_rule_version", "parent_rule_sha256", "rule_version", "rule_sha256",
                   "rule_text", "reason"}
PAUSE = {"format": "reef-private-return-pause-v1", "status": "unknown", "writes_paused": True}
STATE_ERRORS = (OSError, ValueError, KeyError, TypeError, sqlite3.Error, UnicodeError)


sync = legacy.sync_directory


def canonical(value):
    return (encoded(value) + "\n").encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def head_row(uid, generation, digest):
    return {"format": "reef-private-head-v1", "principal": "B", "uid": uid,
            "generation": generation, "sha256": digest}


def anchor(role, uid, gid):
    raw = index.sealed_bytes(role / "return" / "base-head.json", gid)
    row = json.loads(raw)
    check(raw == canonical(row) and set(row) == {"format", "principal", "uid", "generation", "sha256"}
          and row["format"] == "reef-private-head-v1" and row["principal"] == "B"
          and type(row["uid"]) is int and row["uid"] == uid and row["generation"] == GEN4
          and hash_id(row["sha256"]))
    return row


def offer(role, gid):
    raw = index.sealed_bytes(role / "return" / "rule-offer.json", gid)
    row = json.loads(raw)
    check(raw == canonical(row) and set(row) == {"format", "version", "sha256", "provenance", "text"}
          and row["format"] == RULE_FORMAT and row["version"] == RULE_VERSION
          and isinstance(row["text"], str) and 0 < len(row["text"]) <= 1024
          and all(32 <= ord(c) < 127 or c == "\n" for c in row["text"])
          and sha(row["text"].encode("ascii")) == row["sha256"]
          and isinstance(row["provenance"], str) and 0 < len(row["provenance"]) <= 200)
    return row


def inbox_binding(role, gid):
    raw = index.sealed_bytes(role / "return" / "inbox.json", gid)
    row = json.loads(raw)
    check(raw == canonical(row) and set(row) == {"format", "socket", "database", "sender_uid", "recipient_uid"}
          and row["format"] == INBOX_FORMAT and type(row["sender_uid"]) is int
          and type(row["recipient_uid"]) is int and row["sender_uid"] != row["recipient_uid"])
    return row


def followup_view(role, uid, gid, anchor_sha):
    """Validate the H36 index and H37 plan/note chain and return its generation-4 view."""
    head = legacy.read_head(role, uid, gid)
    current = head["generation"]
    check(type(current) is int and current in (2, 3, 4, 5, 6, 7))
    target = min(current, GEN4)
    target_sha = head["sha256"] if current == GEN4 else anchor_sha
    if current == GEN4:
        check(head["sha256"] == anchor_sha)
    folder = role / "followup"
    editions = folder / "editions"
    index.sealed_directory(folder, gid)
    index.sealed_directory(editions, gid)
    raw = index.sealed_bytes(folder / "base-head.json", gid)
    base = json.loads(raw)["sha256"]
    check(hash_id(base) and raw == canonical(head_row(uid, 2, base)))
    original, source = index.read_offer(role, uid, gid)
    index.sealed_directory(role / "editions", gid)
    check({p.name for p in (role / "editions").iterdir()} == {base + ".json"})
    old_index = index.from_edition(role, gid, original, base)
    history = legacy.decode(index.history_bytes(role, uid, gid, original["base_head_sha256"]))
    check(old_index["choice"] == "index" and original["operation"] != history["task"]["operation"])
    activity = {"operation": original["operation"], "kind": "page-index", "status": "complete",
                "source_sha256": original["source_sha256"], "source_text": source, "receipt": old_index}
    view = {"status": "ready", "generation": target, "head_sha256": target_sha, "history": history,
            "activity": activity, "plan": None, "note": None}
    parents = {1: original["base_head_sha256"], 2: base}
    if target > 2:
        parents[target] = target_sha
        for generation in range(target, 2, -1):
            digest = target_sha if generation == target else parents.get(generation)
            check(hash_id(digest))
            raw = index.sealed_bytes(editions / (digest + ".json"), gid)
            check(sha(raw) == digest)
            row = json.loads(raw)
            check(isinstance(row, dict) and row["format"] == followup.FORMAT
                  and type(row["previous_generation"]) is int and row["previous_generation"] == generation - 1
                  and hash_id(row["previous_head_sha256"]))
            parents[generation - 1] = row["previous_head_sha256"]
    check(parents.get(2) == base)
    if target > 2:
        for generation in range(3, target + 1):
            parent = generation - 1
            digest = parents[generation]
            raw = index.sealed_bytes(editions / (digest + ".json"), gid)
            row = json.loads(raw)
            saved = row["receipt"]
            check(isinstance(saved, dict) and set(saved).isdisjoint(followup.CONTROL))
            action = "submit-plan" if generation == 3 else "submit-note"
            data = {k: v for k, v in saved.items() if k != "generation"}
            receipt = followup.receipt_for(view, parents, {**data, "op": action,
                                                           "expected_generation": parent,
                                                           "expected_head_sha256": parents[parent]})
            check(raw == canonical(followup.edition(parent, parents[parent], receipt)))
            view[followup.KIND[action]] = receipt
    required = {parents[generation] + ".json" for generation in range(3, target + 1)}
    check(required == {p.name for p in editions.iterdir()})
    return view, head


def rule_receipt(parent, request, admitted_offer):
    keys = {"operation", "expected_generation", "expected_head_sha256", "guest_boot",
            "contact", "rule_version", "rule_sha256", "choice"}
    check(set(request) == keys and hash_id(request["operation"], 32)
          and request["expected_generation"] == GEN4 and request["expected_head_sha256"] == parent
          and request["rule_version"] == admitted_offer["version"]
          and request["rule_sha256"] == admitted_offer["sha256"] and request["choice"] == "adopt"
          and isinstance(request["contact"], str) and hash_id(request["contact"], 32)
          and str(UUID(request["guest_boot"])) == request["guest_boot"])
    return {"operation": request["operation"], "generation": 5, "choice": "adopt",
            "rule_version": admitted_offer["version"], "rule_sha256": admitted_offer["sha256"],
            "contact": request["contact"], "provenance": admitted_offer["provenance"],
            "guest_boot": request["guest_boot"]}


def defer_receipt(parent, request, rule):
    keys = {"operation", "expected_generation", "expected_head_sha256", "guest_boot",
            "invitation", "terms_sha256", "rule_version", "reason"}
    check(set(request) == keys and hash_id(request["operation"], 32)
          and request["expected_generation"] == 5 and request["expected_head_sha256"] == parent
          and request["rule_version"] == rule["rule_version"]
          and hash_id(request["invitation"], 32) and hash_id(request["terms_sha256"])
          and isinstance(request["reason"], str)
          and re.fullmatch(r"[ -~]{1,%d}" % MAX_REASON, request["reason"]) and request["reason"].strip()
          and str(UUID(request["guest_boot"])) == request["guest_boot"]
          and request["operation"] not in (rule["operation"], request["invitation"]))
    return {"operation": request["operation"], "generation": 6, "decision": "defer",
            "invitation": request["invitation"], "terms_sha256": request["terms_sha256"],
            "rule_version": rule["rule_version"], "rule_sha256": rule["rule_sha256"],
            "reason": request["reason"], "guest_boot": request["guest_boot"]}


def edition(parent, digest, receipt):
    return {"format": FORMAT, "previous_generation": parent, "previous_head_sha256": digest,
            "receipt": receipt}


def revision_receipt(view, request):
    """Bind a distinct revision to the existing head and original adopted rule."""
    adoption = view["adoption"]
    reserved = {view["activity"]["operation"], view["history"]["task"]["operation"],
                view["plan"]["operation"], view["plan"]["window_operation"], view["note"]["operation"],
                adoption["operation"], adoption["contact"], view["deferral"]["operation"],
                view["deferral"]["invitation"]}
    check(set(request) == REVISION_FIELDS and hash_id(request["operation"], 32)
          and request["operation"] not in reserved
          and type(request["expected_generation"]) is int and request["expected_generation"] == 6
          and request["expected_head_sha256"] == view["editions"][6]
          and request["parent_rule_version"] == adoption["rule_version"] == RULE_VERSION
          and request["parent_rule_sha256"] == adoption["rule_sha256"]
          and request["rule_version"] == REVISION_VERSION and request["rule_text"] == REVISION_TEXT
          and request["rule_sha256"] == sha(REVISION_TEXT.encode("ascii"))
          and isinstance(request["reason"], str)
          and re.fullmatch(r"[ -~]{1,%d}" % MAX_REASON, request["reason"]) and request["reason"].strip()
          and isinstance(request["guest_boot"], str)
          and str(UUID(request["guest_boot"])) == request["guest_boot"])
    return {**request, "generation": 7, "choice": "revise", "contact": adoption["contact"],
            "adoption_operation": adoption["operation"], "provenance": adoption["provenance"]}


def read_chain(role, uid, gid):
    anchor_row = anchor(role, uid, gid)
    view, head = followup_view(role, uid, gid, anchor_row["sha256"])
    current = head["generation"]
    folder = role / "return" / "editions"
    index.sealed_directory(folder, gid)
    parents = {GEN4: anchor_row["sha256"]}
    if current > GEN4:
        parents[current] = head["sha256"]
    rows = {}
    for generation in range(current, GEN4, -1):
        digest = parents.get(generation)
        check(hash_id(digest))
        raw = index.sealed_bytes(folder / (digest + ".json"), gid)
        check(sha(raw) == digest)
        row = json.loads(raw)
        check(set(row) == {"format", "previous_generation", "previous_head_sha256", "receipt"}
              and row["format"] == FORMAT and type(row["previous_generation"]) is int
              and row["previous_generation"] == generation - 1
              and hash_id(row["previous_head_sha256"]))
        parents[generation - 1] = row["previous_head_sha256"]
        rows[generation] = (raw, row["receipt"])
    check(parents[GEN4] == anchor_row["sha256"])
    check({p.name for p in folder.iterdir()} ==
          {parents[generation] + ".json" for generation in range(GEN4 + 1, current + 1)})
    view["generation"] = current
    view["head_sha256"] = head["sha256"]
    view["rule"] = None
    view["adoption"] = None
    view["revision"] = None
    view["deferral"] = None
    view["rule_offer"] = offer(role, gid)
    view["editions"] = {GEN4: anchor_row["sha256"]}
    if current >= 5:
        admitted_offer = view["rule_offer"]
        saved = rows[5][1]
        request = {"operation": saved["operation"], "expected_generation": GEN4,
                   "expected_head_sha256": anchor_row["sha256"], "guest_boot": saved["guest_boot"],
                   "contact": saved["contact"], "rule_version": saved["rule_version"],
                   "rule_sha256": saved["rule_sha256"], "choice": saved["choice"]}
        receipt = rule_receipt(anchor_row["sha256"], request, admitted_offer)
        check(receipt == saved and rows[5][0] == canonical(edition(GEN4, anchor_row["sha256"], receipt)))
        view["rule"] = receipt
        view["adoption"] = receipt
        view["editions"][5] = parents[5]
    if current >= 6:
        rule = view["rule"]
        saved = rows[6][1]
        request = {"operation": saved["operation"], "expected_generation": 5,
                   "expected_head_sha256": parents[5], "guest_boot": saved["guest_boot"],
                   "invitation": saved["invitation"], "terms_sha256": saved["terms_sha256"],
                   "rule_version": saved["rule_version"], "reason": saved["reason"]}
        receipt = defer_receipt(parents[5], request, rule)
        check(receipt == saved and rows[6][0] == canonical(edition(5, parents[5], receipt)))
        view["deferral"] = receipt
        view["editions"][6] = parents[6]
    if current == 7:
        saved = rows[7][1]
        request = {key: saved[key] for key in REVISION_FIELDS}
        receipt = revision_receipt(view, request)
        check(receipt == saved and rows[7][0] == canonical(edition(6, parents[6], receipt)))
        view["rule"] = receipt
        view["revision"] = receipt
        view["editions"][7] = parents[7]
    return view, head


def pause_file(role, uid, gid, create=False):
    """Latch uncertainty only inside the authenticated owner's existing private directory.

    The descriptor and no-follow opens prevent a B-controlled directory entry
    from redirecting the privileged publisher to another path. Repair/clearing
    this marker is deliberately outside the trial interface.
    """
    legacy.root_directory(role.parent)
    legacy.root_directory(role)
    directory = os.open(role / "private", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        check((info.st_uid, info.st_gid, info.st_mode) == (uid, gid, stat.S_IFDIR | 0o700))
        name = "return-paused.json"
        if create:
            try:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as stream:
                    if os.geteuid() == 0:
                        os.fchown(stream.fileno(), uid, gid)
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(canonical(PAUSE))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.fsync(directory)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        except FileNotFoundError:
            return False
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            check((info.st_uid, info.st_gid, info.st_mode) == (uid, gid, stat.S_IFREG | 0o600)
                  and info.st_nlink == 1 and info.st_size == len(canonical(PAUSE)))
            check(stream.read(256) == canonical(PAUSE))
        return True
    finally:
        os.close(directory)


def read_state(role, uid, gid):
    try:
        check(not pause_file(role, uid, gid))
        view, head = read_chain(role, uid, gid)
        check(head == legacy.read_head(role, uid, gid))
        return view
    except STATE_ERRORS:
        try:
            pause_file(role, uid, gid, create=True)
        except STATE_ERRORS:
            # An inaccessible/invalid private boundary must never be widened to
            # persist a marker. The original evidence still keeps this read closed.
            pass
        raise


def authorize(view, request):
    """Return (fresh, receipt) or (replay, stored receipt). Never writes."""
    action = request["op"]
    payload = {key: value for key, value in request.items() if key != "op"}
    if action == "submit-revision":
        receipt = revision_receipt(view, payload)
        if view["revision"] is not None:
            check(receipt == view["revision"])
            return False, view["revision"]
        check(view["generation"] == 6 and view["head_sha256"] == request["expected_head_sha256"])
        return True, receipt
    if action == "submit-rule":
        if view["rule"] is not None:
            saved = view.get("adoption", view["rule"])
            check(rule_receipt(view["editions"][GEN4], payload, view["rule_offer"]) == saved)
            return False, saved
        receipt = rule_receipt(view["head_sha256"], payload, view["rule_offer"])
        check(view["generation"] == GEN4)
        return True, receipt
    if action == "submit-defer":
        if view["deferral"] is not None:
            saved = view["deferral"]
            adoption = view.get("adoption", view["rule"])
            check(defer_receipt(view["editions"][5], payload, adoption) == saved)
            return False, saved
        receipt = defer_receipt(view["head_sha256"], payload, view["rule"])
        check(view["generation"] == 5)
        return True, receipt
    raise ValueError("Unexpected private publication")


def publish(role, uid, gid, request):
    """Publish one guest-authorized generation under the expected current head."""
    with index.publisher_lock(role):
        view = read_state(role, uid, gid)
        fresh, receipt = authorize(view, request)
        if not fresh:
            return receipt
        action = request["op"]
        if action == "submit-rule":
            parent, generation = GEN4, 5
        elif action == "submit-defer":
            check(view["rule"] is not None and view["deferral"] is None)
            # The B-run worker verified the live unanswered row and its exact terms
            # before returning the authorization; the root publisher applies only
            # that authorized request.
            parent, generation = 5, 6
        elif action == "submit-revision":
            parent, generation = 6, 7
        else:
            raise ValueError("Unexpected private publication")
        raw = canonical(edition(parent, view["head_sha256"], receipt))
        path = role / "return" / "editions" / (sha(raw) + ".json")
        with tempfile.TemporaryDirectory(prefix=".return-write-", dir=role) as tmp:
            staged = Path(tmp)
            if not os.path.lexists(path):
                index.sealed_file(staged / "edition", raw, gid)
                (staged / "edition").rename(path)
            check(index.sealed_bytes(path, gid) == raw)
            legacy.sync_directory(path.parent)
            index.sealed_file(staged / "head", canonical(head_row(uid, generation, sha(raw))), gid)
            os.replace(staged / "head", role / "head.json")
            legacy.sync_directory(role)
        return receipt


def inbox_request(role, uid, gid, request):
    binding = inbox_binding(role, gid)
    check(os.geteuid() == binding["recipient_uid"])

    def packet(value):
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        check(0 < len(data) <= 4096)
        return data

    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(4)
        conn.connect(binding["socket"])

        def exchange(value):
            data = packet(value)
            check(conn.send(data) == len(data))
            reply, _, flags, _ = conn.recvmsg(4096)
            check(reply and not flags & socket.MSG_TRUNC)
            return json.loads(reply)

        reply = exchange(request)
    return reply


def verified_deferral(role, uid, gid, request):
    """Bind a deferral to the live unanswered queue row and its exact terms."""
    inbox_binding(role, gid)
    rule = read_state(role, uid, gid)["rule"]
    check(rule is not None and request["rule_version"] == rule["rule_version"])
    reply = inbox_request(role, uid, gid, {"op": "inbox"})
    check(isinstance(reply, dict) and set(reply) == {"items"} and isinstance(reply["items"], list))
    matches = [item for item in reply["items"] if item.get("operation") == request["invitation"]]
    check(len(matches) == 1 and set(matches[0]) == {"operation", "body", "decision"}
          and matches[0]["decision"] == "unanswered")
    body = matches[0]["body"]
    check(isinstance(body, str) and 0 < len(body) <= 256 and "\n" not in body)
    terms = TERMS + "\n" + request["invitation"] + "\n" + rule["contact"] + "\n" + body
    check(sha(terms.encode("ascii")) == request["terms_sha256"])
    return True


def handle(role, request):
    uid, gid = os.geteuid(), os.getegid()
    check(uid > 0 and gid > 0 and not os.getgroups() and isinstance(request, dict))
    action = request.get("op")
    try:
        view = read_state(role, uid, gid)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, UnicodeError):
        return legacy.resume.UNKNOWN.copy()
    if action in ("open", "inspect") and set(request) == {"op"}:
        return view
    if action == "read-rule" and set(request) in ({"op"}, {"op", "version"}):
        if "version" in request:
            for saved in (view["adoption"], view["revision"]):
                if saved is not None and saved["rule_version"] == request["version"]:
                    return {"status": "ready", "rule": saved}
            raise ValueError("Unknown historical rule version")
        if view["rule"] is None:
            return {"status": "ready", "offer": view["rule_offer"]}
        return {"status": "ready", "rule": view["rule"]}
    if action == "query" and set(request) == {"op", "operation"}:
        operation = request["operation"]
        if operation == view["activity"]["operation"]:
            return view
        if operation == view["history"]["task"]["operation"]:
            return view["history"]
        for receipt in (view["plan"], view["note"], view["adoption"], view["deferral"], view["revision"]):
            if receipt is not None and operation == receipt["operation"]:
                return {"status": "ready", "receipt": receipt}
        raise ValueError("Unknown original operation")
    if action == "decide":
        historical = view["history"]
        expected = {"op": "decide", "operation": historical["task"]["operation"],
                    "revision_sha256": historical["task"]["revision_sha256"], **historical["disposition"]}
        if request == expected:
            return historical
        raise ValueError("Conflicting historical decision")
    if action == "inbox" and set(request) == {"op"}:
        reply = inbox_request(role, uid, gid, {"op": "inbox"})
        check(isinstance(reply, dict) and isinstance(reply.get("items"), list))
        return {"status": "ready", **reply}
    if action == "publish-contact" and set(request) == {"op", "contact"}:
        check(isinstance(request["contact"], str) and hash_id(request["contact"], 32))
        reply = inbox_request(role, uid, gid, {"op": "publish", "contact": request["contact"]})
        check(reply == {"status": "published"})
        return {"status": "published", "contact": request["contact"]}
    if action in WRITE:
        try:
            authorize(view, request)
            if action == "submit-defer" and view["deferral"] is None:
                verified_deferral(role, uid, gid, request)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, UnicodeError):
            return legacy.resume.UNKNOWN.copy()
        return {"status": "authorized", "request": request}
    raise ValueError("Unbound return-state request")


def enable(role, uid, gid, expected_head_sha256, rule_text, provenance, inbox):
    """Admit the trial anchor at generation 4 without changing the current head."""
    check(os.geteuid() == 0 and uid > 0 and gid > 0 and hash_id(expected_head_sha256))
    check(isinstance(rule_text, str) and 0 < len(rule_text) <= 1024
          and all(32 <= ord(c) < 127 or c == "\n" for c in rule_text))
    head = legacy.read_head(role, uid, gid)
    check(head["generation"] == GEN4 and head["sha256"] == expected_head_sha256)
    followup_view(role, uid, gid, expected_head_sha256)
    folder = role / "return"
    offer_row = {"format": RULE_FORMAT, "version": RULE_VERSION,
                 "sha256": sha(rule_text.encode("ascii")), "provenance": provenance, "text": rule_text}
    check(isinstance(inbox, dict) and set(inbox) == {"socket", "database", "sender_uid", "recipient_uid"})
    binding = {"format": INBOX_FORMAT, **inbox}
    if not os.path.lexists(folder):
        with tempfile.TemporaryDirectory(prefix=".return-admission-", dir=role) as tmp:
            staged = Path(tmp) / "return"
            index.group_directory(staged, gid)
            index.group_directory(staged / "editions", gid)
            index.sealed_file(staged / "base-head.json", canonical(head), gid)
            index.sealed_file(staged / "rule-offer.json", canonical(offer_row), gid)
            index.sealed_file(staged / "inbox.json", canonical(binding), gid)
            legacy.sync_directory(staged / "editions")
            legacy.sync_directory(staged)
            staged.rename(folder)
            legacy.sync_directory(role)
    index.sealed_directory(folder, gid)
    index.sealed_directory(folder / "editions", gid)
    check(index.sealed_bytes(folder / "base-head.json", gid) == canonical(head))
    check(index.sealed_bytes(folder / "rule-offer.json", gid) == canonical(offer_row))
    check(index.sealed_bytes(folder / "inbox.json", gid) == canonical(binding))
    check(not any((folder / "editions").iterdir()))
    check(legacy.read_head(role, uid, gid) == head)
    return {"head": head, "rule_offer": offer_row, "inbox": binding}


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "private":
        raise ValueError("Expected the authenticated private principal directory")
    data = sys.stdin.buffer.read(4097)
    check(0 < len(data) <= 4096)
    print(encoded(handle(Path(sys.argv[2]), json.loads(data))))
