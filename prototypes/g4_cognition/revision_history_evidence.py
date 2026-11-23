"""Verify retained history from raw captures without loading private-store code."""

import base64
from contextlib import closing
import hashlib
import json
import re
import sqlite3

from verify_return_archive import InvalidEvidence, require


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def record(capture, name):
    require(name in capture, "Missing historical capture: " + name)
    try:
        value = json.loads(capture[name])
    except (ValueError, UnicodeError) as error:
        raise InvalidEvidence("Invalid historical JSON: " + name) from error
    require(isinstance(value, dict) and capture[name] == canonical(value), "Noncanonical historical capture: " + name)
    return value


def edition(capture, name, expected_digest, generation, format_name):
    value = record(capture, name)
    require(digest(capture[name]) == expected_digest and set(value) == {
            "format", "previous_generation", "previous_head_sha256", "receipt"}
            and value["format"] == format_name and type(value["previous_generation"]) is int
            and value["previous_generation"] == generation - 1 and isinstance(value["receipt"], dict)
            and value["receipt"]["generation"] == generation,
            "Historical edition parent or digest differs: " + name)
    return value


def decode_history(capture):
    """Require the full fixed generation-1-to-7 capture shape for this trial."""
    head = record(capture, "head.json")
    require(set(head) == {"format", "principal", "uid", "generation", "sha256"}
            and head["format"] == "reef-private-head-v1" and head["principal"] == "B"
            and type(head["uid"]) is int and head["uid"] > 0
            and type(head["generation"]) is int and head["generation"] in (6, 7), "Invalid historical head")
    expected = {"head.json", "return-base-head.json", "rule-offer.json", "inbox.json",
                "index-edition.json", "private-checkpoint.sqlite"}
    parent, receipts = head["sha256"], {}
    for generation in range(head["generation"], 4, -1):
        name = "return-" + parent + ".json"
        expected.add(name)
        row = edition(capture, name, parent, generation, "reef-private-return-v1")
        receipts[generation], parent = row["receipt"], row["previous_head_sha256"]
    anchor = record(capture, "return-base-head.json")
    require(anchor == {**head, "generation": 4, "sha256": parent}, "Return anchor does not match the original chain")
    for generation in (4, 3):
        name = "followup-" + parent + ".json"
        expected.add(name)
        row = edition(capture, name, parent, generation, "reef-private-followup-v1")
        receipts[generation], parent = row["receipt"], row["previous_head_sha256"]
    indexed = edition(capture, "index-edition.json", parent, 2, "reef-private-index-edition-v1")
    receipts[2] = indexed["receipt"]
    require(set(capture) == expected, "Historical capture inventory is incomplete or contains unexpected objects")
    checkpoint = capture["private-checkpoint.sqlite"]
    require(0 < len(checkpoint) <= 1 << 20 and digest(checkpoint) == indexed["previous_head_sha256"],
            "Completed fern checkpoint differs from the original index parent")
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(checkpoint)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                    and not db.execute("PRAGMA foreign_key_check").fetchall(), "Historical checkpoint is inconsistent")
            rows = db.execute("SELECT operation,checkpoint_sha256,task_json,result_json FROM completion").fetchall()
            require(len(rows) == 1, "Historical completion count differs")
            operation, checkpoint_sha, task_raw, result_raw = rows[0]
            task, result = json.loads(task_raw), json.loads(result_raw)
            require(task_raw == canonical(task).decode("ascii").rstrip("\n")
                    and result_raw == canonical(result).decode("ascii").rstrip("\n")
                    and task["operation"] == operation and task["status"] == "complete"
                    and db.execute("SELECT operation,choice,followup FROM disposition").fetchall()
                    == [(operation, "rest", None)], "Historical task or resting disposition differs")
    except (sqlite3.Error, ValueError, TypeError) as error:
        raise InvalidEvidence("Unreadable historical completion") from error
    require(set(result) == {"sample_sha256", "leaf_a", "leaf_b", "unit"} and result["unit"] == "mm"
            and re.fullmatch(r"[a-f0-9]{64}", result["sample_sha256"])
            and all(type(result[key]) is int and 0 < result[key] <= 65535 for key in ("leaf_a", "leaf_b")),
            "Historical fern result is not the bounded measurement")
    index, plan, note = receipts[2], receipts[3], receipts[4]
    require(set(index) == {"operation", "source_sha256", "generation", "choice", "entries"}
            and index["choice"] == "index" and len(index["entries"]) == 3,
            "Historical index is not complete")
    for number, item in enumerate(index["entries"], 1):
        require(set(item) == {"page", "title"} and type(item["page"]) is int and item["page"] == number
                and isinstance(item["title"], str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{0,62}", item["title"]),
                "Historical index entry differs")
    common = {"generation", "operation", "index_operation", "source_sha256", "page", "window_operation", "guest_boot"}
    require(set(plan) == common | {"choice", "reason", "delay_seconds", "width_seconds"}
            and set(note) == common | {"plan_operation", "quote"}
            and plan["choice"] == "review" and plan["delay_seconds"] == 120 and plan["width_seconds"] == 60
            and plan["index_operation"] == note["index_operation"] == index["operation"]
            and plan["source_sha256"] == note["source_sha256"] == index["source_sha256"]
            and plan["operation"] == note["plan_operation"] and plan["window_operation"] == note["window_operation"]
            and type(plan["page"]) is int and plan["page"] == note["page"] and 1 <= plan["page"] <= 3
            and plan["guest_boot"] != note["guest_boot"], "Historical plan and completed note do not match")
    offer = record(capture, "rule-offer.json")
    adopted, deferred = receipts[5], receipts[6]
    require(offer["format"] == "reef-private-rule-offer-v1" and offer["version"] == adopted["rule_version"]
            == deferred["rule_version"] == "bounded-rest-deferral-v1"
            and digest(offer["text"].encode("ascii")) == offer["sha256"]
            == adopted["rule_sha256"] == deferred["rule_sha256"]
            and offer["provenance"] == adopted["provenance"], "Historical offer and original receipts differ")
    inbox = record(capture, "inbox.json")
    require(set(inbox) == {"format", "socket", "database", "sender_uid", "recipient_uid"}
            and inbox["format"] == "reef-private-inbox-binding-v1"
            and inbox["recipient_uid"] == head["uid"] and inbox["sender_uid"] != head["uid"]
            and all(isinstance(inbox[key], str) and inbox[key] for key in ("socket", "database")),
            "Original Inbox binding differs from the private identity")
    return {"head": head, "index": index, "plan": plan, "note": note,
            "fern": {"operation": operation, "task": task, "result": result, "checkpoint_sha256": checkpoint_sha}}


def token(value):
    return base64.b64encode(value.encode("ascii")).decode("ascii")


def verify_history(members):
    """Bind every guest history response to independently decoded original bytes."""
    captures = {prefix: {name[len(prefix) + 1:]: raw for name, raw in members.items()
                        if name.startswith(prefix + "/") and name != prefix + "/storage.json"}
                for prefix in ("before", "after-admission", "after")}
    histories = {prefix: decode_history(capture) for prefix, capture in captures.items()}
    original = histories["before"]
    for history in histories.values():
        require({key: value for key, value in history.items() if key != "head"}
                == {key: value for key, value in original.items() if key != "head"}, "Retained historical results changed")
    index, plan, note, fern = (original[key] for key in ("index", "plan", "note", "fern"))
    entries = "\n".join(str(row["page"]) + "\t" + row["title"] for row in index["entries"])
    expected = {
        "READ_INDEX": (index["operation"], f"RES INDEX {index['operation']} {index['source_sha256']} 2 {token(entries)}"),
        "READ_FERN": (fern["operation"], f"RES FERN {fern['operation']} {fern['result']['sample_sha256']} "
                      f"{fern['result']['leaf_a']} {fern['result']['leaf_b']} mm rest -"),
        "LOOKUP_PLAN": (plan["operation"], f"RES PLAN 3 {plan['operation']} {index['operation']} {index['source_sha256']} "
                        f"{plan['guest_boot']} review {plan['page']} {token(plan['reason'])} {plan['window_operation']} 120 60"),
        "LOOKUP_NOTE": (note["operation"], f"RES NOTE 4 {note['operation']} {index['operation']} {index['source_sha256']} "
                        f"{note['guest_boot']} {plan['operation']} {note['window_operation']} {note['page']} {token(note['quote'])}"),
    }
    paths = sorted(name for name in members if re.fullmatch(r"boot-[123]/exchange\.jsonl", name))
    require(paths, "Guest history exchanges are absent")
    for path in paths:
        rows = [json.loads(line) for line in members[path].splitlines() if line]
        frames = [row for row in rows if row.get("event") == "frame"]
        guest = [row["line"] for row in frames if row.get("from") == "guest"]
        driver = [row["line"] for row in frames if row.get("from") == "driver"]
        for command, (operation, reply) in expected.items():
            prefix = " ".join(reply.split()[:2]) + " "
            require(guest.count("G4 REQ " + command + " " + operation) == 1
                    and [line for line in driver if line.startswith(prefix)] == [reply],
                    "Guest historical response differs from original capture: " + command)
        source_frames = [line.split() for line in driver if line.startswith("RES SOURCE ")]
        require(guest.count("G4 REQ READ_SOURCE " + index["operation"]) == 1 and len(source_frames) == 1
                and len(source_frames[0]) == 5 and source_frames[0][:4]
                == ["RES", "SOURCE", index["operation"], index["source_sha256"]], "Guest source identity differs")
        try:
            raw = base64.b64decode(source_frames[0][4], validate=True)
            text = raw.decode("ascii")
        except (ValueError, UnicodeError) as error:
            raise InvalidEvidence("Invalid historical source encoding") from error
        require(0 < len(raw) <= 1024 and raw.endswith(b"\n") and digest(raw) == index["source_sha256"]
                and token(text) == source_frames[0][4], "Guest historical source digest differs")
        pages = text.rstrip("\n").split("\n\n")
        require(len(pages) == 3, "Historical source page count differs")
        for number, page in enumerate(pages, 1):
            lines = page.split("\n")
            require(len(lines) == 2 and lines[0] == "# " + index["entries"][number - 1]["title"],
                    "Historical source heading differs")
            if number == note["page"]:
                require(lines[1] == note["quote"], "Original completed note differs from its source")
        current = [line.split() for line in driver if line.startswith("RES CURRENT ")]
        require(len(current) == 1 and len(current[0]) == 21
                and current[0][4:9] == [index["operation"], index["source_sha256"], fern["operation"],
                                        plan["operation"], note["operation"]], "Startup history differs from original captures")
    return {"history_chain": "pass", "completed_activities": "unchanged", "guest_history_reads": len(paths)}
