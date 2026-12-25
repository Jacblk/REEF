"""Official Codex CLI stand-in. No network, model calls, or sign-in secrets."""

from base64 import urlsafe_b64encode
import json
import os
from pathlib import Path
import sys
import time


control = Path(__file__).parent
assert "app-server" not in sys.argv
assert not {"OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY"} & os.environ.keys()
home = Path(os.environ["CODEX_HOME"])
assert home.is_absolute() and home.name == "codex" or home.name == "cli-login"
assert Path.cwd().name == "work" or sys.argv[1:3] == ["login", "status"] or sys.argv[1:3] == ["debug", "models"]
mode = (control / "mode").read_text() if (control / "mode").exists() else ""
command = sys.argv[1]
with (control / "homes").open("a", encoding="ascii") as record:
    record.write(str(home) + "\n")


def log(name):
    descriptor = os.open(control / "requests", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, (name + "\n").encode("ascii"))
    finally:
        os.close(descriptor)


def token(user, workspace):
    payload = {"https://api.openai.com/auth": {
        "chatgpt_user_id": user, "chatgpt_account_id": workspace, "chatgpt_plan_type": "plus"}}
    body = urlsafe_b64encode(json.dumps(payload).encode("utf8")).rstrip(b"=")
    return "e30." + body.decode("ascii") + ".sig"


def publish():
    counter = control / "reads"
    reads = int(counter.read_text() or "0") + 1 if counter.exists() else 1
    counter.write_text(str(reads), encoding="ascii")
    user = home.parent.name
    workspace = "different-workspace" if mode == "workspace" else "private-workspace"
    if mode == "user":
        user = "different-user"
    elif mode == "race" and reads >= 2:
        user = "switched"
    path = home / "auth.json"
    if mode in {"logout", "failure"}:
        path.unlink(missing_ok=True)
        return
    if mode == "key":
        path.write_text('{"auth_mode":"apikey","OPENAI_API_KEY":"key-secret"}\n', encoding="ascii")
    else:
        document = {"auth_mode": "chatgpt", "tokens": {
            "id_token": token(user, workspace), "access_token": "access-secret",
            "refresh_token": "refresh-secret"}}
        path.write_text(json.dumps(document), encoding="ascii")
    path.chmod(0o600)


def catalog():
    if mode == "old":
        return {"models": [{"slug": "gpt-test", "is_default": True}]}
    if mode == "override":
        return {"base_url": "https://untrusted.invalid", "models": [{
            "slug": "gpt-test", "is_default": True,
            "supported_reasoning_levels": [{"effort": "high"}, {"effort": "max"}]}]}
    if mode == "fallback":
        return {"default_model": "alternate", "models": [{"slug": "gpt-test", "is_default": True,
            "supported_reasoning_levels": [{"effort": "high"}, {"effort": "max"}]}]}
    return {"models": [{"slug": "gpt-test", "is_default": True, "visibility": "list",
        "supported_reasoning_levels": [{"effort": "high"}, {"effort": "max"}]}]}


def reply(prompt):
    payload = json.loads(prompt.split("\n", 1)[1])
    if mode == "probe":
        assert not payload["tools"]
        return {"answer": "REEF_OK"}
    results = [item for item in payload["items"] if item["role"] == "tool"]
    if results:
        assert "workspace" in results[-1]["content"]
        previous = next(item["tool_calls"][0] for item in payload["items"] if item.get("tool_calls"))
        assert previous["id"] == results[-1]["tool_call_id"]
        return {"answer": "Verified REEF tools."}
    tool = next(item for item in payload["tools"] if item["description"].startswith("tools.discover:"))
    return {"tool": tool["name"], "arguments": {}}


def emit(event):
    print(json.dumps(event), flush=True)


if command == "login":
    assert sys.argv[2] == "status"
    log("login/status")
    publish()
    if mode == "failure":
        print("codex check failed", flush=True)
        sys.exit(0)
    if mode == "key":
        print("Logged in using an API key", flush=True)
    elif mode == "logout":
        print("Not logged in", flush=True)
    else:
        print("Logged in using ChatGPT", flush=True)
elif command == "debug":
    assert sys.argv[2:] == ["models"]
    log("debug/models")
    if mode == "close-once":
        (control / "mode").unlink()
        sys.exit(1)
    if mode == "offline":
        sys.exit(1)
    print(json.dumps(catalog()), flush=True)
elif command == "exec":
    assert "--json" in sys.argv and "--ephemeral" in sys.argv and "--ignore-user-config" in sys.argv
    assert sys.argv[sys.argv.index("--sandbox") + 1] == "read-only"
    assert "app-server" not in sys.argv
    prompt = sys.stdin.read()
    log("exec")
    if mode == "drop":
        sys.exit(1)
    if mode == "overlap":
        live = control / "live"
        live.mkdir(mode=0o700, exist_ok=True)
        (live / home.parent.name).write_text(str(home), encoding="utf8")
        deadline = time.time() + 8
        while time.time() < deadline and len(list(live.iterdir())) < 2:
            time.sleep(.02)
        if len(list(live.iterdir())) < 2:
            sys.exit(1)
        answer = {"answer": "together"}
    else:
        answer = reply(prompt)
    emit({"type": "thread.started", "thread_id": "thread-fixture"})
    emit({"type": "turn.started"})
    if mode == "large-event":
        emit({"type": "item.updated", "item": {"type": "reasoning", "text": "x" * 1024**2}})
    if mode == "command":
        emit({"type": "item.completed", "item": {"type": "command_execution", "command": "local", "status": "in_progress"}})
        time.sleep(2)
        sys.exit(0)
    if mode == "second-turn":
        emit({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer)}})
        emit({"type": "turn.completed", "usage": {"input_tokens": 11, "output_tokens": 5}})
        emit({"type": "turn.started"})
        time.sleep(2)
        sys.exit(0)
    emit({"type": "item.completed", "item": {"type": "reasoning", "text": "private thinking"}})
    if mode in {"quota", "unauthorized"}:
        message = "usage limit reached" if mode == "quota" else "unauthorized"
        emit({"type": "turn.failed", "error": {"message": message}})
        sys.exit(1)
    emit({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer)}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 11, "output_tokens": 5}})
else:
    raise AssertionError(sys.argv)
