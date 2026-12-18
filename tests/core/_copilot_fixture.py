"""One local, credential-free stand-in for the optional FreeHand SDK process."""

import json
import os
from pathlib import Path
import sys
import time


def emit(value):
    print(json.dumps(value), flush=True)


def main():
    state = Path(os.environ["FREEHAND_HOME"])
    if any(key in os.environ for key in ("GITHUB_TOKEN", "GH_TOKEN", "COPILOT_GITHUB_TOKEN", "OPENAI_API_KEY")):
        raise RuntimeError("Unexpected ambient credentials")
    if state != Path.cwd() or Path.home() != state or not sys.flags.isolated:
        raise RuntimeError("Unexpected process environment")
    identity = state / "fixture-login"
    control = state.parent if state.name.startswith("session-") else state
    for line in sys.stdin:
        request = json.loads(line)
        operation = request["operation"]
        if operation == "login":
            if request.get("allow_plaintext") is not True:
                raise RuntimeError("Missing storage consent")
            emit({"login": {"url": "https://github.com/login/device", "code": "TEST-ABCD"}})
            approval = control / "approve"
            while not approval.exists():
                time.sleep(.02)
            identity.write_text(approval.read_text(encoding="ascii") or "offline-fixture-identity", encoding="ascii")
            approval.unlink()
            while (control / "delay-reply").exists():
                time.sleep(.02)
        elif operation == "logout":
            identity.unlink(missing_ok=True)
        elif operation == "call":
            if not identity.exists():
                raise RuntimeError("Expected an authenticated request")
            for parent in state.parents:
                if not (parent / "copilot-overlap").is_file():
                    continue
                live = parent / "copilot-live"
                live.mkdir(exist_ok=True)
                (live / state.parents[1].name).write_text("1", encoding="ascii")
                deadline = time.time() + 8
                while time.time() < deadline and len(list(live.iterdir())) < 2:
                    time.sleep(.02)
                if len(list(live.iterdir())) < 2:
                    raise SystemExit(1)
                break
            if request["model"] == "timeout":
                time.sleep(2)
            if request["model"] == "malformed":
                emit({"error": "private diagnostic"})
                continue
            if request["model"] == "oversized":
                print("x" * 50000, flush=True)
                continue
            emit({"event": "response.output_text.delta", "data": {"delta": "never projected"}})
            if request["model"] in {"progress", "idle", "total"}:
                # Keep emitting beyond the progress and total test deadlines.
                for _ in range(12):
                    time.sleep(.25)
                    emit({"event": "response.reasoning_summary_text.delta",
                          "data": {"delta": "" if request["model"] == "idle" else "data"}})
            emit({"result": {"model": request["model"], "status": "completed",
                             "output": {"role": "assistant", "content": "offline answer"},
                             "usage": {"input_tokens": 15, "output_tokens": 7}}})
            continue
        elif operation == "status" and (control / "close-once").exists():
            (control / "close-once").unlink()
            return
        elif operation != "status":
            raise RuntimeError("Unsupported request")
        emit({"result": {"authenticated": identity.exists(),
                         "login": identity.read_text(encoding="ascii") if identity.exists() else ""}})


if __name__ == "__main__":
    main()
