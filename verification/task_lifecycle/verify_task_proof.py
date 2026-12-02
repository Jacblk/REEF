"""Independently reconstruct a bounded task from raw, sealed evidence.

Only the Python standard library is used. No implementation module, cached task
summary, model answer, or coordinator verdict supplies the acceptance decision.
The operator package is evidence, not a cryptographic authentication of its author.
"""

import argparse
import base64
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
from uuid import UUID
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"


try:
    from .source_layout import validate_source_layout
except ImportError:
    from source_layout import validate_source_layout


class InvalidProof(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidProof(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def unique(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, "Duplicate JSON key in evidence")
        value[key] = item
    return value


def decoded(raw):
    return json.loads(raw, object_pairs_hook=unique)


def load(path):
    return decoded(path.read_bytes())


def reference(scope, capability, operation, principal="B"):
    return {"principal": principal, "scope": scope, "capability": capability,
            "version": 1, "operation_id": operation}


def _path(root, name):
    pure = PurePosixPath(name)
    require(type(name) is str and "\\" not in name and not pure.is_absolute()
            and all(part not in ("", ".", "..") for part in pure.parts), "Unsafe proof member")
    path = root.joinpath(*pure.parts)
    require(path.is_file() and not path.is_symlink() and root in path.resolve().parents,
            "Missing or unsafe proof member")
    return path


def _sealed(root, manifest):
    members = manifest["members"]
    require(type(members) is dict and 1 <= len(members) <= 1000, "Unbounded proof membership")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
              and p != root / "manifest.json"}
    require(actual == set(members), "Proof membership differs from the sealed manifest")
    total = 0
    for name, expected in members.items():
        raw = _path(root, name).read_bytes()
        total += len(raw)
        require(expected == {"bytes": len(raw), "sha256": sha256(raw).hexdigest()},
                "Proof member bytes differ from the sealed manifest")
    require(total <= 64 * 1024 * 1024, "Proof exceeds its retained-byte ceiling")
    sources = load(_path(root, "source-manifest.json"))
    try:
        validate_source_layout(root, manifest, sources)
    except ValueError as error:
        require(False, str(error))
    require(digest(sources) == manifest["source_sha256"] and sources, "Frozen source binding differs")
    for name, expected in sources.items():
        raw = _path(root, "source/" + name).read_bytes()
        require(expected == {"bytes": len(raw), "sha256": sha256(raw).hexdigest()},
                "Captured source differs from the frozen source manifest")


def _rows(root, name, query):
    uri = _path(root, name).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite proof is corrupt")
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(query)]


def _memory(root, manifest):
    binding = load(_path(root, "memory/binding.json"))
    require(binding["task_id"] == manifest["task_id"] and binding["scope"] == manifest["scope"]
            and binding["principal"] == "B" and binding["source_sha256"] == manifest["source_sha256"]
            and binding["fixture"] == {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
            and binding["fixture_sha256"] == manifest["fixture_sha256"] == digest(binding["fixture"])
            and binding["rule_ref"]["generation"] == 7
            and binding["rule_ref"]["rule_sha256"] == manifest["rule_sha256"], "Private task binding differs")
    require(not (root / "memory/task.sqlite.paused").exists(), "Task retained its safety pause")
    meta, = _rows(root, "memory/task.sqlite", "SELECT binding,version,head FROM meta")
    require(decoded(meta["binding"]) == binding, "Private metadata binding differs")
    records = _rows(root, "memory/task.sqlite", "SELECT version,operation,request,receipt FROM events ORDER BY version")
    require(0 < len(records) == meta["version"] <= 64, "Task event history is incomplete")
    previous = digest({"format": "reef-task-ledger-v1", "binding": binding})
    history = []
    for version, row in enumerate(records, 1):
        request, receipt = decoded(row["request"]), decoded(row["receipt"])
        require(row["version"] == version and request["expected_version"] == version - 1
                and request["task_id"] == receipt["task_id"] == binding["task_id"]
                and receipt["version"] == version and receipt["operation_id"] == row["operation"]
                and receipt["previous_head_sha256"] == previous
                and receipt["request_sha256"] == digest(request)
                and receipt["event"] == request["event"] and receipt["data"] == request["data"]
                and receipt["head_sha256"] == digest({k: v for k, v in receipt.items() if k != "head_sha256"}),
                "Task append-only history or conditional version differs")
        require(canonical(request).decode() == row["request"] and canonical(receipt).decode() == row["receipt"],
                "Noncanonical task history")
        previous = receipt["head_sha256"]
        history.append(receipt)
    require(meta["head"] == previous, "Task head does not identify the retained history")
    kinds = [r["event"] for r in history]
    require(kinds[0] == "decision" and history[0]["data"]["choice"] == "perform"
            and kinds[-1] == "completion" and not set(kinds) - {
                "decision", "intent", "observation", "candidate", "result", "delivery",
                "acknowledgement", "checkpoint", "completion"}, "Positive task did not complete")
    single = {}
    for kind in ("decision", "candidate", "result", "delivery", "acknowledgement", "completion"):
        matching = [r for r in history if r["event"] == kind]
        require(len(matching) == 1, "Task contains missing or repeated semantic records")
        single[kind] = matching[0]
    require([single[k]["version"] for k in single] == sorted(single[k]["version"] for k in single),
            "Task semantic records are out of order")
    intent_rows = [r for r in history if r["event"] == "intent"]
    intents = {r["data"]["slot"]: r for r in intent_rows}
    require(len(intent_rows) == 4 and set(intents) == {"cognition", "result", "visit-2", "visit-3"},
            "Missing, replaced, or extra effect intent")
    for slot, row in intents.items():
        capability = {"cognition": "cognition", "result": "messaging", "visit-2": "wakeup", "visit-3": "wakeup"}[slot]
        require(row["data"]["operation"] == reference(manifest["scope"], capability,
                                                     manifest["operations"][slot]), "Effect operation binding differs")
    checkpoints = [r["data"] for r in history if r["event"] == "checkpoint"]
    require([(r["visit"], r["state"]) for r in checkpoints] == [(1, "recoverable"), (2, "waiting")],
            "Recoverable visit checkpoints differ")
    candidate, result = single["candidate"]["data"], single["result"]["data"]
    require(candidate["operation"] in ("compare", "sum")
            and candidate["candidate_sha256"] == digest({"operation": candidate["operation"]})
            and candidate["input_sha256"] == binding["fixture_sha256"]
            and candidate["provenance"] == intents["cognition"]["data"]["operation"], "Candidate provenance differs")
    projection = {"operation": candidate["operation"], "value": {"compare": -1, "sum": 46}[candidate["operation"]]}
    require(result == {**projection, "result_sha256": digest(projection),
                       "candidate_sha256": candidate["candidate_sha256"]}, "Deterministic result is incorrect")
    ack = single["acknowledgement"]["data"]
    require(ack["sender"] == "A" and ack["task_id"] == binding["task_id"]
            and ack["result_operation"] == intents["result"]["data"]["operation"]
            and ack["result_sha256"] == result["result_sha256"]
            and ack["message_operation"] == reference(manifest["scope"], "messaging",
                                                      manifest["operations"]["acknowledgement"], "A")
            and single["completion"]["data"] == {"acknowledgement_sha256": digest(ack),
                                                   "result_sha256": result["result_sha256"]},
            "Completion lacks the exact acknowledgement")
    return binding, history, single, intents, projection


def _messages(root, manifest, single, projection):
    binding, = _rows(root, "messaging/messages.sqlite", "SELECT value FROM binding")
    binding = decoded(binding["value"])
    require(binding["scope"] == manifest["scope"] and binding["task_id"] == manifest["task_id"]
            and binding["fixture_sha256"] == manifest["fixture_sha256"], "Message route binding differs")
    rows = _rows(root, "messaging/messages.sqlite", "SELECT kind,sender,operation,payload,receipt FROM messages")
    require(len(rows) == 3 and {r["kind"] for r in rows} == {"request", "result", "acknowledgement"},
            "The three bounded logical messages are missing or exceeded")
    receipts = {}
    for row in rows:
        kind = row["kind"]
        receipt, payload = decoded(row["receipt"]), decoded(row["payload"])
        sender, recipient = {"request": ("A", "B"), "result": ("B", "A"), "acknowledgement": ("A", "B")}[kind]
        require(receipt["kind"] == kind and row["sender"] == receipt["sender"] == sender
                and receipt["recipient"] == recipient and receipt["scope"] == manifest["scope"]
                and receipt["task_id"] == payload["task_id"] == manifest["task_id"]
                and receipt["operation_id"] == row["operation"] == manifest["operations"][kind]
                and receipt["payload"] == payload and receipt["payload_sha256"] == digest(payload)
                and binding["created_ns"] <= receipt["queued_ns"] < binding["expires_at_ns"],
                "Sender, recipient, original message, or receipt binding differs")
        receipts[kind] = receipt
    require(receipts["request"]["payload"] == {"task_id": manifest["task_id"],
            "fixture_sha256": manifest["fixture_sha256"], "non_binding": True}, "Request is binding or malformed")
    require(receipts["result"]["payload"] == {"task_id": manifest["task_id"],
            "fixture_sha256": manifest["fixture_sha256"], "result_digest": digest(projection), "result": projection},
            "Delivered result differs from independently checked arithmetic")
    require(receipts["acknowledgement"]["payload"] == {"task_id": manifest["task_id"],
            "result_operation": manifest["operations"]["result"], "result_digest": digest(projection),
            "acknowledged": True}, "A acknowledgement does not identify the delivered result")
    require(receipts["request"]["queued_ns"] <= receipts["result"]["queued_ns"] <= receipts["acknowledgement"]["queued_ns"],
            "Message chronology differs")
    require(single["delivery"]["data"] == {
        "message": reference(manifest["scope"], "messaging", manifest["operations"]["result"]),
        "result_sha256": digest(projection), "receipt_sha256": digest(receipts["result"])},
        "Durable delivery does not identify the original receipt")
    require(single["acknowledgement"]["data"]["receipt_sha256"] == digest(receipts["acknowledgement"]),
            "Private acknowledgement differs from recipient evidence")
    return receipts


def _provider_contract(grant):
    """Independent, explicit profiles; response content never selects a provider."""
    fields = {"format", "grant_id", "principal", "scope", "task_id", "fixture_sha256", "source_sha256",
              "rule_sha256", "projection", "provider", "host", "route", "model", "model_version",
              "authorized", "approval_ref", "request_sha256", "not_before", "expires_at", "retain_until",
              "max_calls", "input_token_limit", "output_token_limit", "spending_limit_nusd",
              "input_rate_nusd", "output_rate_nusd", "pricing_verified_at", "pricing_expires_at",
              "rights", "timeout_seconds", "response_byte_limit", "input_bound_basis"}
    require(type(grant) is dict and set(grant) == fields, "Provider grant fields differ")
    profiles = {
        "DeepSeek": {"host": "api.deepseek.com", "route": "/chat/completions", "model": "deepseek-flash",
                     "model_version": "DeepSeek-V4.1-Flash-1017", "input_rate_nusd": 300,
                     "output_rate_nusd": 1200, "spending_ceiling": 2_000_000,
                     "input_bound_basis": "exact-ascii-projection-with-reviewed-provider-template",
                     "response_models": ("deepseek-flash", "DeepSeek-V4.1-Flash-1017", "deepseek-v4.1-flash-1017")},
        "OpenAI": {"host": "api.openai.com", "route": "/v1/chat/completions", "model": "gpt-6-luna",
                   "model_version": "gpt-6-luna", "input_rate_nusd": 250, "output_rate_nusd": 500,
                   "spending_ceiling": 10_000_000,
                   "input_bound_basis": "exact-ascii-projection-with-conservative-chat-framing",
                   "response_models": ("gpt-6-luna",)},
    }
    require(type(grant["provider"]) is str and grant["provider"] in profiles, "Provider is not explicitly supported")
    profile = profiles[grant["provider"]]
    require(all(grant[key] == profile[key] for key in (
        "host", "route", "model", "model_version", "input_rate_nusd", "output_rate_nusd", "input_bound_basis")),
        "Provider grant profile differs")
    integers = ("not_before", "expires_at", "retain_until", "max_calls", "input_token_limit",
                "output_token_limit", "spending_limit_nusd", "input_rate_nusd", "output_rate_nusd",
                "pricing_verified_at", "pricing_expires_at", "timeout_seconds", "response_byte_limit")
    require(all(type(grant[key]) is int and grant[key] >= 0 for key in integers)
            and grant["format"] == "reef-task-cognition-grant-v1"
            and re.fullmatch("[0-9a-f]{32}", grant["grant_id"]) is not None
            and type(grant["approval_ref"]) is str and 0 < len(grant["approval_ref"]) <= 256
            and grant["approval_ref"].strip() not in ("", "pending")
            and grant["timeout_seconds"] == 35 and grant["response_byte_limit"] == 16384
            and grant["not_before"] < grant["expires_at"] <= grant["retain_until"]
            <= grant["not_before"] + 31 * 86400
            and grant["pricing_verified_at"] < grant["pricing_expires_at"]
            <= grant["pricing_verified_at"] + 86400, "Provider grant authority or bounds differ")
    projection = {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
    prompt = ('Choose one operation for the synthetic measurements. Return only JSON '
              'with exactly one field, for example {"operation":"compare"}. '
              'Supported operations are compare and sum. Do not return code or instructions. '
              'Synthetic input: ' + canonical(projection).decode("ascii"))
    request = {"model": profile["model"], "messages": [{"role": "user", "content": prompt}],
               "stream": False}
    if grant["provider"] == "DeepSeek":
        request.update(max_tokens=128, thinking={"type": "disabled"}, tool_choice="none")
    else:
        request.update(max_completion_tokens=128, reasoning_effort="none", store=False, service_tier="default")
    return profile, canonical(request)


def _openai_usage(provider, counts):
    require(provider.get("service_tier") == "default", "OpenAI service tier differs")
    schemas = {
        "prompt_tokens_details": ("prompt_tokens", {"cached_tokens", "cache_write_tokens", "audio_tokens", "image_tokens", "text_tokens"},
                                  {"audio_tokens", "image_tokens"}),
        "completion_tokens_details": ("completion_tokens", {"reasoning_tokens", "audio_tokens", "accepted_prediction_tokens",
                                                               "rejected_prediction_tokens", "text_tokens"},
                                      {"reasoning_tokens", "audio_tokens", "accepted_prediction_tokens", "rejected_prediction_tokens"}),
    }
    for name, (total, allowed, zero) in schemas.items():
        detail = provider["usage"].get(name, {})
        require(type(detail) is dict and not set(detail) - allowed
                and all(type(value) is int and 0 <= value <= counts[total] for value in detail.values())
                and all(detail.get(key, 0) == 0 for key in zero), "OpenAI usage details exceed the text-only grant")
        if name == "prompt_tokens_details":
            require(detail.get("cached_tokens", 0) + detail.get("cache_write_tokens", 0) <= counts[total],
                    "OpenAI prompt cache usage exceeds the total")


def _cognition(root, manifest, binding, single):
    folder = root / "cognition"
    grant, reservation, outcome = [load(_path(folder, name)) for name in ("grant.json", "reservation.json", "outcome.json")]
    body = _path(folder, "request-body.raw").read_bytes()
    provider_raw = _path(folder, "provider-response.json").read_bytes()
    provider = decoded(provider_raw)
    profile, reviewed_body = _provider_contract(grant)
    expected_members = {"grant.json", "reservation.json", "outcome.json", "request-body.raw", "provider-response.json"}
    if manifest["provider_mode"] == "live":
        expected_members |= {"response-body.raw", "send-enter.json", "send-return.json", "response-headers.json", "tls.json"}
        try:
            from verification.task_lifecycle.verify_provider_diagnostics import optional_diagnostics
        except ImportError:
            from verify_provider_diagnostics import optional_diagnostics
        expected_members |= optional_diagnostics(folder, grant, completed=True, require=require)
    require({path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()} == expected_members,
            "Cognition evidence contains missing or extra exchanges")
    require(grant["authorized"] is True and grant["principal"] == "B" and grant["scope"] == manifest["scope"]
            and grant["task_id"] == manifest["task_id"] and grant["fixture_sha256"] == manifest["fixture_sha256"]
            and grant["source_sha256"] == manifest["source_sha256"] and grant["rule_sha256"] == manifest["rule_sha256"]
            and grant["projection"] == binding["fixture"] and set(grant["rights"]) == {"read", "disclose", "execute", "spend", "retain"}
            and all(value is True for value in grant["rights"].values()), "Provider grant differs")
    require(reservation["operation_id"] == manifest["operations"]["cognition"]
            and reservation["grant_sha256"] == digest(grant)
            and reservation["request_sha256"] == grant["request_sha256"] == sha256(body).hexdigest()
            and reservation["calls"] == grant["max_calls"] == 1
            and reservation["input_tokens"] == grant["input_token_limit"] == 4096
            and reservation["output_tokens"] == grant["output_token_limit"] == 128
            and reservation["spending_nusd"] == 4096 * profile["input_rate_nusd"] + 128 * profile["output_rate_nusd"]
            <= grant["spending_limit_nusd"] <= profile["spending_ceiling"]
            and reservation["principal"] == grant["principal"] and reservation["scope"] == grant["scope"]
            and reservation["arguments_sha256"] == digest({key: grant[key] for key in (
                "task_id", "fixture_sha256", "source_sha256", "rule_sha256", "projection")})
            and grant["pricing_verified_at"] <= reservation["reserved_at"] < grant["pricing_expires_at"]
            and grant["not_before"] <= reservation["reserved_at"] < grant["expires_at"] <= grant["retain_until"],
            "Provider reservation, validity, or finite budget differs")
    require(body == reviewed_body and len(provider_raw) <= grant["response_byte_limit"],
            "Outgoing projection differs from the reviewed body")
    require(outcome["operation_id"] == reservation["operation_id"] and outcome["status"] == "known"
            and outcome["reservation_sha256"] == digest(reservation), "Original provider outcome is unavailable")
    result = outcome["result"]
    choice, = provider["choices"]
    require(choice["finish_reason"] == "stop" and choice["message"]["role"] == "assistant"
            and all(not choice["message"].get(key) for key in (
                "tool_calls", "server_tool_calls", "function_call", "reasoning_content"))
            and choice["message"].get("refusal") in (None, "")
            and type(choice["message"]["content"]) is str
            and 0 < len(choice["message"]["content"].encode("utf-8")) <= 1024
            and decoded(choice["message"]["content"]) == {"operation": single["candidate"]["data"]["operation"]}
            and result["candidate"] == choice["message"]["content"] and result["state"] == "candidate"
            and result["operation_id"] == reservation["operation_id"]
            and provider["model"] in profile["response_models"]
            and type(provider["id"]) is str and 0 < len(provider["id"]) <= 128
            and result["provenance"] == {"grant_id": grant["grant_id"], "request_sha256": grant["request_sha256"],
                "provider_id": provider["id"], "provider_model": provider["model"],
                "response_sha256": sha256(provider_raw).hexdigest()}, "Candidate was changed or lacks provenance")
    usage = result["usage"]
    require(set(usage) == {"prompt_tokens", "completion_tokens", "total_tokens"}
            and all(type(usage[k]) is int and usage[k] >= 0 for k in usage)
            and usage["prompt_tokens"] <= 4096 and usage["completion_tokens"] <= 128
            and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
            and all(type(provider["usage"][key]) is int and provider["usage"][key] == value for key, value in usage.items())
            and usage["prompt_tokens"] * profile["input_rate_nusd"] + usage["completion_tokens"] * profile["output_rate_nusd"]
            <= reservation["spending_nusd"], "Provider usage differs")
    if grant["provider"] == "OpenAI":
        _openai_usage(provider, usage)
    if manifest["provider_mode"] == "live":
        raw = _path(folder, "response-body.raw").read_bytes()
        require(len(raw) <= grant["response_byte_limit"] and decoded(raw) == provider,
                "Raw provider response differs from retained candidate source")
        entered = load(_path(folder, "send-enter.json"))
        returned = load(_path(folder, "send-return.json"))
        headers = load(_path(folder, "response-headers.json"))
        tls = load(_path(folder, "tls.json"))
        require(entered == {"method": "POST", "host": profile["host"], "route": profile["route"],
                            "body_sha256": sha256(body).hexdigest(), "body_bytes": len(body)}
                and returned == {"completed_tls_writes": 1} and headers["status"] == 200
                and tls["server_name"] == profile["host"] and tls["tls_version"] in ("TLSv1.2", "TLSv1.3")
                and re.fullmatch("[0-9a-f]{64}", tls["certificate_sha256"]) is not None,
                "One observed provider exchange was not established")
    return result


def _events(root, manifest, boots, history, intents, provider, receipts, binding):
    events = [decoded(line) for line in _path(root, "events.jsonl").read_bytes().splitlines()]
    require(events and [r["sequence"] for r in events] == list(range(1, len(events) + 1)), "Raw event sequence has gaps")
    calls = [r for r in events if r["request"]["method"] == "execute"]
    b_calls = [r for r in calls if r["principal"] == "B"]
    require({r["request"]["capability"] for r in b_calls} == {"memory", "cognition", "messaging", "rules", "wakeup"},
            "Not all five capabilities were reached through B Session calls")
    for event in events:
        if event["principal"] == "B":
            require(event["visit"] in (1, 2, 3) and event["guest_boot"] == boots[event["visit"] - 1]["guest_boot"],
                    "Session is not bound to its actual visit boot")
    for visit in (1, 2, 3):
        discovery = [r for r in events if r["principal"] == "B" and r["visit"] == visit
                     and r["request"]["method"] == "describe"]
        require(len(discovery) == 1 and {c["name"] for c in discovery[0]["response"]}
                == {"memory", "cognition", "messaging", "rules", "wakeup"}, "Fresh capability discovery is missing")
        rule_reads = [r for r in b_calls if r["visit"] == visit and r["request"]["capability"] == "rules"]
        require(rule_reads and all(r["request"]["command"]["action"] == "read" for r in rule_reads),
                "Current rules were not rechecked or a rule mutation occurred")
        for row in rule_reads:
            result = row["response"]["result"]
            require(row["response"]["status"] == "known" and result["generation"] == 7
                    and result["head_sha256"] == binding["rule_ref"]["head_sha256"]
                    and result["rule"]["rule_sha256"] == manifest["rule_sha256"], "Rule binding changed during a visit")
        require(any(r["visit"] == visit and r["request"]["capability"] == "memory"
                    and r["request"]["command"]["action"] == "discover" for r in b_calls),
                "Task was not rediscovered by authenticated identity")
    committed = {r["operation_id"]: r for r in history}
    memory_calls = [r for r in b_calls if r["request"]["capability"] == "memory"
                    and r["request"]["command"]["action"] == "transition"]
    require({r["request"]["command"]["operation_id"] for r in memory_calls} == set(committed),
            "Task history lacks original Session transition requests")
    for event in memory_calls:
        command = event["request"]["command"]
        receipt = committed[command["operation_id"]]
        require(digest(command["arguments"]) == receipt["request_sha256"]
                and event["guest_boot"] == receipt["guest_boot"], "Task receipt differs from its guest request")
        kind, data = receipt["event"], receipt["data"]
        expected_visit = (1 if kind == "decision" else 2 if kind in ("candidate", "result", "delivery")
                          else 3 if kind in ("acknowledgement", "completion")
                          else data["visit"] if kind == "checkpoint"
                          else 1 if data["slot"] in ("cognition", "visit-2") else 2)
        require(event["visit"] == expected_visit, "Task transition occurred in the wrong visit")
        if event["response"]["status"] == "known":
            require(event["response"]["result"] == {"receipt": receipt}, "Task reply differs from committed receipt")
    effects = [r for r in b_calls if r["request"]["capability"] in ("cognition", "wakeup")
               or (r["request"]["capability"] == "messaging" and r["request"]["command"]["action"] == "send_result")]
    require(len(effects) == 4, "Effect request ceiling was exceeded or incomplete")
    for effect in effects:
        command = effect["request"]["command"]
        matches = [row for row in intents.values() if row["data"]["operation"]["operation_id"] == command["operation_id"]]
        require(len(matches) == 1 and matches[0]["data"]["request_sha256"] == digest(command["arguments"]),
                "Effect payload differs from its durable intent")
        intent_call = next(r for r in memory_calls if r["request"]["command"]["operation_id"] == matches[0]["operation_id"])
        require(intent_call["sequence"] < effect["sequence"], "Effect preceded its durable intent")
        require(effect["response"]["operation"] == matches[0]["data"]["operation"], "Effect reference isolation differs")
    submission, = [r for r in effects if r["request"]["capability"] == "cognition"]
    require(submission["visit"] == 1 and submission["response"]["status"] == "unknown",
            "The injected lost cognition reply was not observed")
    recovered = [r for r in events if r["principal"] == "B" and r["visit"] == 2
                 and r["request"]["method"] == "lookup"
                 and r["request"]["operation"] == intents["cognition"]["data"]["operation"]]
    require(len(recovered) == 1 and recovered[0]["response"]["status"] == "known"
            and recovered[0]["response"]["result"] == provider
            and recovered[0]["sequence"] > submission["sequence"], "Original cognition did not recover across boots")
    candidate_call, = [r for r in memory_calls if r["request"]["command"]["arguments"]["event"] == "candidate"]
    require(candidate_call["sequence"] > recovered[0]["sequence"], "Candidate activated before original outcome recovery")
    request_reads = [r for r in b_calls if r["visit"] == 1 and r["request"]["capability"] == "messaging"
                     and r["request"]["command"] == {"version": 1, "action": "inbox", "arguments": {"kind": "request"}}]
    require(len(request_reads) == 1 and request_reads[0]["response"]["status"] == "known"
            and request_reads[0]["response"]["result"] == {"items": [receipts["request"]]},
            "Visit 1 did not read the original non-binding request")
    for event in b_calls:
        command = event["request"]["command"]
        if event["request"]["capability"] == "memory" and command["action"] == "read":
            task = event["response"]["result"]["task"]
            version = task["version"]
            require(type(version) is int and 0 <= version <= len(history) and task["binding"] == binding
                    and task["history"] == history[:version]
                    and task["head_sha256"] == (history[version - 1]["head_sha256"] if version else
                                                digest({"format": "reef-task-ledger-v1", "binding": binding})),
                    "Recovered private task content differs from authoritative history")
    ack_reads = [r for r in b_calls if r["visit"] == 3 and r["request"]["capability"] == "messaging"
                 and r["request"]["command"] == {"version": 1, "action": "inbox", "arguments": {"kind": "acknowledgement"}}]
    require(len(ack_reads) == 1 and ack_reads[0]["response"]["status"] == "known"
            and ack_reads[0]["response"]["result"] == {"items": [receipts["acknowledgement"]]},
            "Visit 3 did not read A acknowledgement through its recipient view")
    _guest_frames(root, manifest, boots, events, provider)


def _guest_frames(root, manifest, boots, events, provider):
    rows = [decoded(line) for line in _path(root, "guest-frames.jsonl").read_bytes().splitlines()]
    correlations, delivered, withheld = set(), [], 0
    for visit in (1, 2, 3):
        frames = [r for r in rows if r["visit"] == visit]
        index = 0
        def take():
            nonlocal index
            require(index < len(frames), "Guest transport evidence is incomplete")
            row = frames[index]
            index += 1
            return row
        def frame(sender, expected=None):
            row = take()
            require(row["event"] == "frame" and row["from"] == sender
                    and (expected is None or row["line"] == expected), "Raw guest/driver frame differs")
            return row["line"]
        def payload(label, correlation=None, echo=False):
            header = frame("driver")
            parts = header.split()
            require(len(parts) == 5 and parts[0] == label
                    and re.fullmatch("[0-9a-f]{32}", parts[1]) is not None
                    and (correlation is None or parts[1] == correlation), "Invalid bounded transport header")
            _, correlation, size, expected_sha, count = parts
            size, count = int(size), int(count)
            require(0 < size <= 32768 and 0 < count <= 57, "Unbounded guest transport frame")
            if echo:
                frame("guest", "G4 " + header)
            chunks = []
            for number in range(count):
                raw = frame("driver")
                prefix = f"DATA {correlation} {number} "
                require(raw.startswith(prefix) and len(raw) <= 1024, "Transport chunk correlation differs")
                chunks.append(raw[len(prefix):])
                if echo:
                    frame("guest", "G4 " + raw)
            frame("driver", "END " + correlation)
            raw = base64.b64decode("".join(chunks), validate=True)
            require(len(raw) == size and sha256(raw).hexdigest() == expected_sha, "Transport payload bytes differ")
            if echo:
                frame("guest", "G4 END " + correlation)
            else:
                frame("guest", f"G4 RECEIVED {correlation} {size} {expected_sha}")
            return correlation, decoded(raw), expected_sha
        while index < len(frames) and frames[index].get("line", "").startswith("RPC "):
            correlation, request, request_sha = payload("RPC", echo=True)
            require(correlation not in correlations and correlation not in set(manifest["operations"].values()),
                    "Transport correlation reused a capability operation or prior correlation")
            correlations.add(correlation)
            issued = take()
            require(issued["event"] == "guest-request" and issued["correlation_id"] == correlation
                    and issued["guest_boot"] == boots[visit - 1]["guest_boot"]
                    and issued["request_sha256"] == request_sha and issued["request"] == request,
                    "Guest request summary differs from raw echoed bytes")
            backend = take()
            require(backend["event"] == "backend-response" and backend["correlation_id"] == correlation,
                    "Backend response is missing after the guest request")
            expected_response = backend["response"]
            if index < len(frames) and frames[index]["event"] == "guest-reply-withheld":
                loss = take()
                withheld += 1
                require(visit == 1 and request["method"] == "execute" and request["capability"] == "cognition"
                        and request["command"]["action"] == "submit"
                        and expected_response["status"] == "known" and expected_response["result"] == provider
                        and loss["correlation_id"] == correlation
                        and loss["operation"] == expected_response["operation"],
                        "Cognition reply was not withheld after a durable original candidate")
                expected_response = {"status": "unknown", "reason": "guest_cognition_reply_withheld",
                                     "operation": loss["operation"], "result": None}
                require(loss["response"] == expected_response, "Lost reply is not an uncertain original operation")
            _, response, response_sha = payload("RES", correlation)
            require(response == expected_response, "Guest response differs from backend or deliberate lost reply")
            received = take()
            require(received["event"] == "guest-response" and received["correlation_id"] == correlation
                    and received["response"] == response and received["response_sha256"] == response_sha,
                    "Guest response summary differs from raw bytes")
            normalized = request if request["method"] != "lookup" else {
                "method": "lookup", "operation": request["reference"]}
            delivered.append((visit, normalized, response))
        state = {1: "recoverable", 2: "waiting", 3: "completed"}[visit]
        frame("driver", "FINISH " + state)
        frame("guest", f"G4 DONE {state} {boots[visit - 1]['guest_boot']}")
        finished = take()
        require(finished["event"] == "guest-finished" and finished["state"] == state
                and finished["guest_boot"] == boots[visit - 1]["guest_boot"] and index == len(frames),
                "Guest did not finish exactly its bounded visit")
    require(withheld == 1 and delivered == [(r["visit"], r["request"], r["response"])
                                           for r in events if r["principal"] == "B"],
            "Session observations do not match the authenticated guest transport")


def _windows(root, manifest, boots):
    scope, = _rows(root, "wakeup.sqlite", "SELECT run_id,reef_boot FROM scope")
    require(scope["run_id"] == manifest["run_id"] and manifest["scope"] == scope["run_id"] + ":" + scope["reef_boot"],
            "Wake-up run/outer-boot scope differs")
    windows = _rows(root, "wakeup.sqlite", "SELECT * FROM windows ORDER BY issued_ns")
    require(len(windows) == 2, "Expected exactly two original opportunities")
    for index, window in enumerate(windows, 2):
        require(window["purpose"] == "visit-" + str(index)
                and window["operation"] == manifest["operations"][window["purpose"]]
                and window["state"] == "completed" and window["issued_guest"] == boots[index - 2]["guest_boot"]
                and window["completed_guest"] == boots[index - 1]["guest_boot"]
                and window["due_ns"] <= window["claim_ns"] < window["expires_ns"]
                and window["completed_ns"] >= window["claim_ns"], "Original single-use wake-up lifecycle differs")
    return windows


def _native(root, manifest, boots, windows, receipts, expected_binding_sha256):
    workers = [decoded(line) for line in _path(root, "workers.jsonl").read_bytes().splitlines()]
    for worker in workers:
        require(worker["returncode"] == 0 and not worker.get("timed_out") and not worker["stderr"],
                "A failed/timed-out worker cannot establish permission denial")
        output = decoded(worker["stdout"])
        identity = output["identity"]
        expected = manifest["identities"][worker["role"]]
        require(identity["uid"] == expected["uid"] and identity["gid"] == expected["gid"]
                and identity["groups"] == expected["groups"], "Observed worker UID/GID/groups differ")
        if worker["purpose"] == "negative":
            require(output["response"] == worker["expected_response"]
                    and output["response"]["status"] == "rejected"
                    and output["response"]["reason"] in ("not_authorized", "identity_denied", "recipient_denied", "sender_denied"),
                    "Worker did not return its exact expected denial")
        elif worker["purpose"] in ("request", "acknowledge"):
            kind = "request" if worker["purpose"] == "request" else "acknowledgement"
            require(worker["role"] == "A" and output["response"]["status"] == "known"
                    and output["response"]["result"] == {"receipt": receipts[kind]}, "A worker receipt differs")
    require({r["role"] for r in workers if r["purpose"] == "negative"} >= {"A", "Core"}
            and {r["purpose"] for r in workers if r["role"] == "A"} >= {"request", "acknowledge"},
            "Actual A/Core controls or scoped A workers are missing")
    if manifest["mode"] != "habitat":
        return
    approval_raw = _path(root, "approved-binding.json").read_bytes()
    approval = decoded(approval_raw)
    require(expected_binding_sha256 is not None
            and expected_binding_sha256 == manifest["approved_binding_sha256"] == sha256(approval_raw).hexdigest()
            and approval["authorization"]["authorized"] is True
            and approval["authorization"]["scope"] == "bounded-three-visit-task"
            and approval["authorization"]["reference"] not in ("", "pending")
            and approval["source_sha256"] == manifest["source_sha256"]
            and approval["run_id"] == manifest["run_id"] and approval["task_id"] == manifest["task_id"]
            and approval["provider_grant"] == load(_path(root, "cognition/grant.json")),
            "Live authorization lacks the externally supplied approved binding digest")
    for role, approved_role in (("A", "A"), ("B", "B"), ("Core", "core")):
        require(all(manifest["identities"][role][key] == approval["identities"][approved_role][key] for key in ("uid", "gid"))
                and manifest["identities"][role]["groups"] == [], "Account identities differ from approved bindings")
    require(manifest["kvm_gid"] == approval["identities"]["kvm_gid"]
            and load(_path(root, "memory/binding.json"))["rule_ref"] == approval["rule_ref"],
            "KVM or enrolled rule binding differs from authorization")
    require(load(_path(root, "source-after.json")) == load(_path(root, "source-manifest.json")),
            "Frozen source changed during the captured run")
    admission = load(_path(root, "admission.json"))
    require(all(admission[key] == approval[key] for key in (
        "reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256", "entry_files",
        "enrolled_inventory_sha256", "head_file_sha256", "images")), "Actual native admission binding differs")
    require(approval["not_before_ns"] <= admission["observed_ns"] < approval["expires_ns"]
            < approval["retain_until_ns"] <= approval["not_before_ns"] + 86_400_000_000_000,
            "Native admission occurred outside the approved validity or retention bounds")
    require(load(_path(root, "enrolled-before.json")) == admission["enrolled_inventory"]
            and load(_path(root, "entry-before.json")) == admission["entry_inventory"],
            "Preservation inventories differ from actual admission")
    for name in ("enrolled-before.json", "enrolled-after.json", "entry-before.json", "entry-after.json"):
        inventory = load(_path(root, name))
        require(digest(inventory["entries"]) == inventory["tree_sha256"], "Preservation inventory digest differs")
    before_members = {name.removeprefix("enrolled-raw-before/"): row for name, row in manifest["members"].items()
                      if name.startswith("enrolled-raw-before/")}
    after_members = {name.removeprefix("enrolled-raw-after/"): row for name, row in manifest["members"].items()
                     if name.startswith("enrolled-raw-after/")}
    require(before_members and before_members == after_members, "Raw enrolled history changed or is missing")
    head_raw = _path(root, "enrolled-raw-before/head.json").read_bytes()
    head = decoded(head_raw)
    require(head["generation"] == 7 and head["sha256"] == approval["rule_ref"]["head_sha256"]
            and sha256(head_raw).hexdigest() == approval["head_file_sha256"], "Raw enrolled generation-7 head differs")
    consumed = load(_path(root, "bootstrap-consumed.json"))
    require(consumed["grant_id"] == manifest["operations"]["bootstrap"] == approval["bootstrap"]["grant_id"]
            and consumed["run_id"] == manifest["run_id"] and consumed["reef_boot"] == approval["reef_boot"]
            and consumed["maximum_starts"] == 1 and consumed["uid"] == manifest["identities"]["B"]["uid"]
            and consumed["not_before_ns"] <= consumed["consumed_ns"] < consumed["expires_ns"]
            and consumed["unit"] == boots[0]["start"]["unit"], "Original bootstrap was not durably consumed once")
    for index, boot in enumerate(boots, 1):
        start, release = boot["start"], boot["release"]
        raw_events = [decoded(line) for line in _path(root, f"boot-{index}/events.jsonl").read_bytes().splitlines()]
        registered, = [r for r in raw_events if r["event"] == "registered_b"]
        authenticated, = [r for r in raw_events if r["event"] == "authenticated_guest"]
        released, = [r for r in raw_events if r["event"] == "released_original_b"]
        cleanup, = [r for r in raw_events if r["event"] == "b_unit_cleanup"]
        requested, = [r for r in raw_events if r["event"] == "requested_normal_b_unit"]
        hello, = [r["line"] for r in raw_events if r["event"] == "from_guest" and r["line"].startswith("G4 READY ")]
        proc = load(_path(root, f"boot-{index}/proc-status.json"))
        require(start["authenticated"] is True and start["kvm"] is True and start["pid"] > 1
                and start["authority"] == ("bootstrap" if index == 1 else "wakeup")
                and start["operation_id"] == manifest["operations"]["bootstrap" if index == 1 else "visit-" + str(index)],
                "Habitat start lacks original bound authority")
        require(start["guest_hello"] == hello and start["outer_boot"] == approval["reef_boot"]
                and start["proc_status"] == proc["text"] and start["pid"] == proc["pid"] == registered["pid"]
                and start["unit"] == registered["unit"] == authenticated["unit"] == released["unit"]
                and start["invocation"] == registered["status"]["InvocationID"]
                and authenticated["guest_boot_id"] == released["guest_boot_id"] == boot["guest_boot"]
                and registered["instance"] == authenticated["instance"] == released["instance"]
                and registered["kvm"] == {"enabled": True, "present": True}
                and "/dev/kvm" in registered["descriptors"].values()
                and registered["limits"] == {"memory.max": "536870912", "memory.swap.max": "0",
                                              "pids.max": "32", "cpu.max": "100000 100000"}
                and registered["cgroup_members"] == [str(start["pid"])],
                "Raw process, KVM, guest authentication, or resource evidence differs")
        require(requested["kernel_sha256"] == start["kernel_sha256"] == approval["images"]["kernel_sha256"]
                and requested["image_sha256"] == start["image_sha256"] == approval["images"]["image_sha256"]
                and start["qemu_sha256"] == approval["images"]["qemu_sha256"]
                and "pc,accel=kvm" in requested["argv"]
                and requested["argv"][requested["argv"].index("-nic") + 1] == "none"
                and {"RuntimeMaxSec=100s", "Restart=no", "MemoryMax=512M", "MemorySwapMax=0", "TasksMax=32"}
                    <= set(requested["properties"]), "Actual launch image or finite resource limits differ")
        nonce = authenticated["nonce"]
        require(any(r["event"] == "to_guest" and r["line"] == "CHALLENGE " + nonce for r in raw_events)
                and any(r["event"] == "from_guest" and r["line"] == f"G4 CHALLENGE {nonce} {boot['guest_boot']}"
                        for r in raw_events), "Raw guest challenge is missing")
        if index == 1:
            require(consumed["instance"] == registered["instance"], "Bootstrap instance differs from actual launch")
        expected = manifest["identities"]["B"]
        status = dict(line.split(":", 1) for line in start["proc_status"].splitlines() if ":" in line)
        require([int(n) for n in status["Uid"].split()] == [expected["uid"]] * 4
                and [int(n) for n in status["Gid"].split()] == [expected["gid"]] * 4
                and sorted(int(n) for n in status["Groups"].split()) == sorted(start["groups"])
                and set(start["groups"]) - {expected["gid"]} == {manifest["kvm_gid"]}
                and boot["guest_boot"] in start["guest_hello"], "Actual QEMU/guest identity evidence differs")
        props = release["management"]
        raw_management = load(_path(root, f"boot-{index}/management-release.json"))
        require(props == raw_management["properties"]
                and raw_management["uid"] == manifest["identities"]["Core"]["uid"]
                and raw_management["groups"] == [], "Release projection differs from the authenticated Core query")
        require(release["normal"] is True and release["process_absent"] is True
                and release["unit_absent"] is True and release["runtime_absent"] is True
                and props["Result"] == "success" and props["SubState"] == "exited" and props["MainPID"] == "0"
                and props["ExecMainStatus"] == "0" and props["InvocationID"] == start["invocation"],
                "Normal release and scoped cleanup were not observed")
        require(released["pidfd_exit"] is True and released["state"]["InvocationID"] == start["invocation"]
                and released["state"]["ExecMainCode"] == "1" and released["state"]["ExecMainStatus"] == "0"
                and released["state"]["Result"] == "success"
                and any(r["event"] == "from_guest" and r["line"] == "G4 POWEROFF " + boot["guest_boot"]
                        for r in raw_events), "Original-process normal exit is not established")
        final_management = load(_path(root, f"boot-{index}/management-final.json"))
        require(cleanup["unit"] == start["unit"]
                and cleanup["state_before_stop"]["InvocationID"] == start["invocation"]
                and cleanup["state_before_stop"]["Transient"] == "yes"
                and cleanup["state_before_stop"]["User"] == approval["identities"]["B"]["name"]
                and final_management["uid"] == manifest["identities"]["Core"]["uid"]
                and final_management["groups"] == []
                and final_management["properties"]["LoadState"] == "not-found"
                and final_management["cgroup_present"] is False,
                "Scoped unit cleanup lacks raw final management evidence")
        if index > 1:
            window = windows[index - 2]
            require(start["unit"] == window["unit"] and start["invocation"] == window["invocation"],
                    "Habitat was not launched under the original claimed opportunity")
            claims = load(_path(root, f"claim-{index}.json"))
            require(claims["duplicate"] is None and claims["claim"]["state"] == "claimed"
                    and claims["claim"]["claim_ns"] == window["claim_ns"]
                    and all(claims["original"][key] == claims["claim"][key] == window[key] for key in (
                        "operation", "unit", "issued_ns", "due_ns", "expires_ns", "issued_guest",
                        "delay_seconds", "width_seconds", "purpose")), "Original wake-up claim or denial differs")
    watcher = load(_path(root, "execution.json"))
    controls = watcher["controls"]
    measured = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    calibration = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require(watcher["boot_id"] == approval["reef_boot"] and watcher["qemu_sha256"] == approval["images"]["qemu_sha256"]
            and [r["pid"] for r in measured] == [b["start"]["pid"] for b in boots]
            and [r["phase"] for r in controls] == ["before", "after"] and len(calibration) == 2
            and [r["pid"] for r in calibration] == [r["pid"] for r in controls]
            and all(r["exit_code"] == 0 and r["argv"][-1] == "--version" and r["supplementary_groups"] == [] for r in controls)
            and all(r["mask"] == 0x1000 and r["version"] == 3 and r["device"] == watcher["launcher_device"]
                    and r["inode"] == watcher["launcher_inode"] for r in watcher["events"])
            and calibration[0]["read"]["monotonic_ns"] < measured[0]["read"]["monotonic_ns"]
            and measured[-1]["read"]["monotonic_ns"] < calibration[-1]["read"]["monotonic_ns"],
            "Raw calibrated execution events do not prove exactly three starts")
    for checkpoint in watcher["checkpoints"]:
        require(not checkpoint["qemu_matches"] and not checkpoint["b_kvm_descriptors"]
                and all("populated 0" in lines for lines in checkpoint["b_leaves"].values())
                and all(len(row) >= 4 and row[2] in ("inactive", "failed") for row in checkpoint["systemd_units"]),
                "Stopped-process or cgroup evidence contains remaining execution")
    replays = load(_path(root, "wakeup-replays.json"))
    require(len(replays) == 2 and {row["operation_id"]: row["claim"] for row in replays}
            == {row["operation"]: None for row in windows}, "Consumed opportunities replayed")
    quiet = load(_path(root, "quiet-observation.json"))
    require(quiet["finished_monotonic_ns"] - quiet["started_monotonic_ns"] >= 5_000_000_000
            and quiet["started_monotonic_ns"] >= max(row["monotonic_ns"] for row in replays)
            and calibration[-1]["read"]["monotonic_ns"] >= quiet["finished_monotonic_ns"]
            and not any(quiet["started_monotonic_ns"] <= r["read"]["monotonic_ns"]
                        <= quiet["finished_monotonic_ns"] for r in watcher["events"]),
            "Quiet observation did not surround the completed replay controls")
    cleanup = load(_path(root, "runtime-cleanup.json"))
    require(cleanup["runtime"] == "/run/reef-task-" + manifest["run_id"] and cleanup["observed_exists"] is False
            and set(cleanup["units"]) == {b["start"]["unit"] for b in boots}
            and all(row["properties"]["LoadState"] == "not-found" and row["cgroup_exists"] is False
                    for row in cleanup["units"].values()), "Runtime cleanup is not a scoped observed result")


def audit(directory, *, require_live=False, expected_binding_sha256=None):
    """Return separate gates; a local pass can never be promoted to a live pass."""
    gates = {name: False for name in ("sealed_source", "functional", "native", "habitat", "provider")}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(root / "manifest.json")
        require(manifest["format"] == "reef-task-proof-v1" and manifest["mode"] in ("substituted", "native", "habitat")
                and manifest["provider_mode"] in ("substituted", "live"), "Unsupported proof scope")
        identifiers = [manifest["task_id"], manifest["run_id"], *manifest["operations"].values()]
        require(all(type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None for value in identifiers)
                and len(set(identifiers)) == len(identifiers), "Workflow, run, and capability IDs are not distinct")
        _sealed(root, manifest)
        gates["sealed_source"] = True
        boots = load(_path(root, "boots.json"))
        require(len(boots) == 3 and [b["visit"] for b in boots] == [1, 2, 3]
                and len({b["guest_boot"] for b in boots}) == 3 and all(b["principal"] == "B" for b in boots),
                "Exactly three distinct B guest boots are required")
        for boot in boots:
            require(str(UUID(boot["guest_boot"])) == boot["guest_boot"], "Noncanonical guest boot identity")
        binding, history, single, intents, projection = _memory(root, manifest)
        receipts = _messages(root, manifest, single, projection)
        provider = _cognition(root, manifest, binding, single)
        _events(root, manifest, boots, history, intents, provider, receipts, binding)
        windows = _windows(root, manifest, boots)
        before = load(_path(root, "enrolled-before.json"))
        after = load(_path(root, "enrolled-after.json"))
        entry_before = load(_path(root, "entry-before.json"))
        entry_after = load(_path(root, "entry-after.json"))
        require(before == after and before and entry_before == entry_after,
                "Enrolled generation-7 history or installed entry changed")
        if manifest["mode"] in ("native", "habitat"):
            require(entry_before, "Actual installed-entry inventory is missing")
        recovery = load(_path(root, "completion-readback.json"))
        require(recovery["state"] == "completed" and recovery["history"] == history
                and recovery["version"] == len(history) and recovery["head_sha256"] == history[-1]["head_sha256"],
                "Independent post-release recovery did not establish completion")
        gates["functional"] = True
        if manifest["mode"] in ("native", "habitat"):
            _native(root, manifest, boots, windows, receipts, expected_binding_sha256)
            gates["native"] = True
            gates["habitat"] = manifest["mode"] == "habitat"
        gates["provider"] = manifest["provider_mode"] == "live"
        complete = all(gates.values())
        return {"status": "incomplete" if require_live and not complete else "pass",
                "scope": "live" if complete else manifest["mode"], "gates": gates,
                "pending": [name for name, passed in gates.items() if not passed],
                "task_state": "completed", "errors": []}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        return {"status": "fail", "gates": gates, "errors": [str(error) if isinstance(error, InvalidProof)
                                                                else "Missing or malformed raw evidence"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument("--approved-binding-sha256")
    args = parser.parse_args()
    result = audit(args.directory, require_live=args.require_live,
                   expected_binding_sha256=args.approved_binding_sha256)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
