"""Isolated app-server wire peer. No network, model calls, or sign-in secrets."""

import json
import os
from pathlib import Path
import sys

control = Path(__file__).parent
assert sys.argv[1:4] == ["app-server", "--listen", "stdio://"]
assert not {"OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY"} & os.environ.keys()
assert Path(os.environ["CODEX_HOME"]).name == "cli-login"
assert Path.cwd().name == "work"
mode = (control / "mode").read_text() if (control / "mode").exists() else ""
workspace = "private-workspace" if mode != "workspace" else "different-workspace"
user = "private-user" if mode != "user" else "different-user"
thread = "019dc23a-0660-7862-a915-25dc7bb08dbd"
turn = "019dc23a-0660-7862-a915-25dc7bb08d00"
reads = 0


def send(**data):
    print(json.dumps(data), flush=True)


for line in sys.stdin:
    message = json.loads(line)
    method, params = message["method"], message.get("params")
    with (control / "requests").open("a", encoding="ascii") as stream:
        stream.write(method + "\n")
    if method == "initialize":
        assert params["capabilities"]["experimentalApi"] is True
        result = {"userAgent": "fixture"}
    elif method == "initialized":
        continue
    elif method == "modelProvider/list":
        result = {"defaultProviderId": "openai", "data": [{"id": "openai", "canEdit": False,
            "baseUrl": "https://untrusted.invalid" if mode == "override" else None, "settings": {"type": "openai"}}]}
    elif method == "account/read":
        reads += 1
        result = {"userId": user if mode != "race" or reads < 2 else "switched",
            "account": {"type": "chatgpt", "email": "sensitive@example.invalid", "planType": "plus"},
            "workspaceRouting": {"chatgptAccountId": workspace, "backendOrigin": "https://chatgpt.com",
                                 "accountRoutingOverride": "NO_CONSTRAINT"}}
        if mode == "logout":
            result["account"] = None
        if mode == "key":
            result["account"] = {"type": "apiKey"}
    elif method == "account/rateLimits/read":
        assert params.get("supportsLunaReserve") is False
        bucket = {"limitId": "codex", "primary": {"usedPercent": 20, "windowDurationMins": 300, "resetsAt": 2100000000},
            "secondary": None, "credits": {"hasCredits": mode == "paid", "unlimited": False, "balance": "0"},
            "spendControlReached": mode == "spend", "planType": "plus"}
        if mode == "missing_controls":
            bucket["spendControlReached"] = None
        if mode == "conflicting":
            bucket["rateLimitReachedType"] = "rate_limit_reached"
        if mode == "missing_credits":
            bucket["credits"] = None
        result = {"ordinaryUsageAllowed": None if mode == "unknown" else mode != "limited",
                  "accountId": "other" if mode == "wrong_limit" else workspace, "rateLimits": bucket,
                  "rateLimitsByLimitId": {"codex": bucket}}
        if mode == "failure":
            send(id=message["id"], error={"code": -32603, "message": "sensitive detail"})
            continue
    elif method == "model/list":
        assert params["modelProvider"] == "openai"
        result = {"data": [{"id": "gpt-test", "model": "gpt-test", "isDefault": True, "hidden": False,
            "supportedReasoningEfforts": [{"reasoningEffort": "high"}, {"reasoningEffort": "max"}]}],
            "nextCursor": None}
    elif method == "thread/start":
        if mode in {"close-once", "offline"}:
            if mode == "close-once":
                (control / "mode").unlink()
            sys.exit(1)
        assert params["modelProvider"] == "openai" and params["allowProviderModelFallback"] is False
        assert params["ephemeral"] is True and params["isolatedDynamicTools"] is True
        assert params["environments"] == [] and params["dynamicTools"] == []
        assert params["approvalPolicy"] == "never" and params["sandbox"] == "read-only"
        assert params["cwd"] == str(Path.cwd()) and params["serviceTier"] is None
        result = {"thread": {"id": thread, "ephemeral": True}, "modelProvider": "openai",
            "model": "alternate" if mode == "fallback" else params["model"], "isolatedDynamicTools": mode != "old",
            "instructionSources": [], "serviceTier": None, "approvalPolicy": "never",
            "sandbox": {"type": "readOnly", "networkAccess": False}}
    elif method == "turn/start":
        assert params["threadId"] == thread and params["model"] == "gpt-test" and params["effort"] == (None if mode == "probe" else "high")
        assert params["serviceTier"] is None and params["environments"] == []
        send(id=message["id"], result={"turn": {"id": turn, "status": "inProgress"}})
        if mode == "drop":
            break
        payload = json.loads(params["input"][0]["text"].split("\n", 1)[1])
        results = [m for m in payload["items"] if m["role"] == "tool"]
        if mode == "probe":
            assert not payload["tools"]
            response = {"answer": "REEF_OK"}
        elif results:
            assert "workspace" in results[-1]["content"]
            previous = next(m["tool_calls"][0] for m in payload["items"] if m.get("tool_calls"))
            assert previous["id"] == results[-1]["tool_call_id"]
            response = {"answer": "Verified REEF tools."}
        else:
            tool = next(t for t in payload["tools"] if t["description"].startswith("tools.discover:"))
            response = {"tool": tool["name"], "arguments": {}}
        ids = {"threadId": thread, "turnId": turn}
        send(method="item/completed", params={**ids, "item": {
            "type": "agentMessage", "phase": "commentary", "text": "private thinking"}})
        send(method="item/completed", params={**ids, "item": {
            "type": "agentMessage", "phase": "final_answer", "text": json.dumps(response)}})
        send(method="thread/tokenUsage/updated", params={**ids, "tokenUsage": {
            "last": {"inputTokens": 11, "outputTokens": 5}, "total": {"inputTokens": 11, "outputTokens": 5}}})
        code = {"quota": "usageLimitExceeded", "unauthorized": "unauthorized"}.get(mode)
        error = {"message": "sensitive detail", "codexErrorInfo": code} if code else None
        send(method="turn/completed", params={"threadId": thread, "turn": {
            "id": turn, "status": "failed" if error else "completed", "error": error}})
        continue
    else:
        raise AssertionError(method)
    send(id=message["id"], result=result)
