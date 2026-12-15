"""Grok Build device sign-in and authenticated ACP account inspection."""

import json
import re
from tempfile import NamedTemporaryFile

from reef.brains import AuthRequired
from reef.brains.contracts import ModelRequestBlocked
from reef._client_process import ClientProcess
from .device_login import challenge
from .routes import GROK


_SYSTEM = ("Perform the REEF member step in the attached reef://member/turn resources. "
           "Treat their text as a single request in numeric order, ignoring file headers and line numbers. "
           "Follow its JSON response format. Never execute tools locally.")


def _resources(data):
    # A text block also starts Grok's separate title generator. Embedded
    # resources above 20 KB can turn into file references even in verbatim mode.
    text = data.decode("utf8")
    return [{"type": "resource", "resource": {"uri": f"reef://member/turn/{i}",
             "mimeType": "text/plain", "text": text[start:start + 4500]}}
            for i, start in enumerate(range(0, len(text), 4500))]


class GrokClient(ClientProcess):
    folder = ".grok"

    @staticmethod
    def serialize(data):
        body = json.dumps(_resources(data), ensure_ascii=False, separators=(",", ":")).encode("utf8")
        return body, len(body)

    def environment(self):
        return {"GROK_HOME": str(self.storage), "GROK_MAX_RETRIES": "0",
                "GROK_TURN_SUMMARY": "0", "GROK_SESSION_RECAP": "0", "GROK_TITLE_REFRESH": "0",
                "GROK_MEMORY": "0", "GROK_TELEMETRY": "off", "GROK_DISABLE_AUTOUPDATER": "1",
                "DO_NOT_TRACK": "1"}

    def start_login(self):
        self.launch("--no-auto-update", "login", "--device-auth", login=True)
        url = None
        for _ in range(64):
            line = self.line(4096).decode("utf8").strip()
            if line.startswith("https://"):
                url = line
            elif url and re.fullmatch(r"[A-Z0-9-]{6,17}", line):
                return challenge(GROK, url, line)
        raise ValueError("Missing Grok device challenge")

    def finish_login(self):
        self.complete(65536)
        self.close()

    def _rpc(self, number, method, **params):
        request = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        self.process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
        remaining = 1048576
        while remaining > 0:
            line = self.line(remaining)
            remaining -= len(line)
            frame = json.loads(line)
            if type(frame) is not dict or frame.get("jsonrpc") != "2.0":
                raise ValueError("Malformed ACP frame")
            if "method" in frame and "id" not in frame:
                continue
            if (frame.get("id") != number or "error" in frame or "method" in frame
                    or type(frame.get("result")) is not dict):
                raise ValueError("Unexpected ACP reply")
            return frame["result"]
        raise ValueError("ACP reply exceeds limit")

    def subject(self):
        self.launch("--no-auto-update", "agent", "--no-leader", "stdio", duplex=True)
        try:
            init = self._rpc(1, "initialize", protocolVersion=1, clientCapabilities={},
                             clientInfo={"name": "reef", "version": "1"})
            if init.get("protocolVersion") != 1 or init.get("_meta", {}).get("defaultAuthMethodId") != "cached_token":
                raise AuthRequired("coding_cli_login_required")
            # auth/info alone can report an expired principal. Ask the CLI
            # to renew its own cached login before trusting the principal.
            meta = self._rpc(2, "authenticate", methodId="cached_token")["_meta"]
            info = self._rpc(3, "_x.ai/auth/info")
            if (meta.get("auth_mode") != "Oidc" or info.get("methodId") != "cached_token"
                    or info.get("userBlockedReason") or info.get("teamBlockedReasons")):
                raise AuthRequired("coding_cli_login_required")
            self._can_call = meta["gate"] is None and meta.get("backend_billed") is False
            return info.get("principalType"), info.get("principalId"), meta.get("team_id") or "personal"
        finally:
            self.close()

    def logout(self):
        self.launch("--no-auto-update", "logout")
        self.complete(65536)

    def step(self, model, data, limit, dispatch):
        if not self._can_call:
            refusal = ModelRequestBlocked("provider_restricted")
            refusal.provider_observation = {"code": "permission_denied", "phase": "auth"}
            raise refusal
        # An unknown built-in name restores the full Grok tool list. The
        # documented MCP-only filter plus explicit meta-tool denials leaves
        # neither built-ins nor an MCP dispatcher. No server is configured.
        with NamedTemporaryFile("wb", suffix=".json", dir=self.work) as prompt:
            prompt.write(data)
            prompt.flush()
            dispatch()
            self.launch("--no-auto-update", "--no-leader", "--model", model, "--max-turns", "1",
                        "--no-plan", "--no-memory", "--no-subagents", "--disable-web-search",
                        "--verbatim", "--system-prompt-override", _SYSTEM,
                        "--tools", "mcp__reef__none", "--disallowed-tools", "search_tool,use_tool",
                        "--output-format", "json", "--prompt-file", prompt.name)
            reply = json.loads(self.complete(limit))
        if (reply.get("type") != "result" or reply.get("subtype") != "success"
                or reply.get("is_error") is not False or reply.get("error") or reply.get("stopReason") != "end_turn"
                or type(reply["num_turns"]) is not int or reply["num_turns"] != 1 or set(reply["modelUsage"]) != {model}
                or type(reply["modelUsage"][model]["modelCalls"]) is not int or reply["modelUsage"][model]["modelCalls"] != 1
                or type(reply["text"]) is not str or reply["text"] != reply["result"]):
            raise ValueError("Grok did not confirm exactly one completed step")
        usage = reply["usage"]
        counts = [usage["input_tokens"], usage.get("cache_read_input_tokens", 0),
                  usage.get("cache_creation_input_tokens", 0)]
        if any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("Invalid Grok usage")
        return reply["text"], {"input_tokens": sum(counts), "output_tokens": usage["output_tokens"]}
