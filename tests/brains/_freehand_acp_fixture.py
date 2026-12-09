"""FreeHand-compatible ACP v1 stdio fixture for REEF ACPBackend integration tests.

Mirrors the JSON-RPC v1 surface exposed by ``freehand acp``
(microsoft/FreeHand src/freehand/acp.py):
- ``initialize`` returning protocolVersion=1, loadSession=True, prompt/mcp capabilities
- ``session/new`` and ``session/load`` (with replay)
- ``session/prompt`` with streamed ``agent_message_chunk`` updates and ``session/cancel``
- Never invokes client filesystem or terminal RPCs.
"""

from __future__ import annotations

import json
import sys
import threading
import time


_LOCK = threading.Lock()
_SESSIONS: dict[str, dict] = {}
_NEXT_ID = 0
_INITIALIZED = False


def _send(payload: dict) -> None:
    with _LOCK:
        sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def _run_prompt(rid, sid: str, prompt_blocks: list) -> None:
    session = _SESSIONS[sid]
    cancel_event = session["cancel"]
    cancel_event.clear()
    text = "".join(b.get("text", "") for b in prompt_blocks if isinstance(b, dict) and b.get("type") == "text")
    session["history"].append(("user", text))

    if "slow" in text:
        for idx in range(40):
            if cancel_event.is_set():
                _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                return
            if idx == 0:
                _send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "working..."},
                        },
                    },
                })
            time.sleep(0.05)

    reply = f"freehand-acp:{text}"
    session["history"].append(("assistant", reply))
    for chunk in (reply[:13], reply[13:]):
        if chunk:
            _send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": chunk},
                    },
                },
            })
    _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})


def main() -> int:
    global _INITIALIZED, _NEXT_ID
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        msg = json.loads(raw)
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            _INITIALIZED = True
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocolVersion": 1,
                    "agentInfo": {"name": "freehand", "version": "0.1.3-fixture"},
                    "agentCapabilities": {
                        "loadSession": True,
                        "promptCapabilities": {"image": True, "embeddedContext": True},
                        "mcpCapabilities": {"http": True, "sse": False},
                    },
                    "authMethods": [],
                },
            })
        elif method == "session/new":
            _NEXT_ID += 1
            sid = f"fh-{_NEXT_ID}"
            _SESSIONS[sid] = {"cwd": params.get("cwd"), "history": [], "cancel": threading.Event()}
            _send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
        elif method == "session/load":
            sid = params.get("sessionId")
            if sid not in _SESSIONS:
                _SESSIONS[sid] = {"cwd": params.get("cwd"), "history": [], "cancel": threading.Event()}
            _send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/cancel":
            sid = params.get("sessionId")
            if sid in _SESSIONS:
                _SESSIONS[sid]["cancel"].set()
        elif method == "session/prompt":
            sid = params.get("sessionId")
            threading.Thread(
                target=_run_prompt,
                args=(rid, sid, params.get("prompt") or []),
                daemon=True,
            ).start()
        elif rid is not None:
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
