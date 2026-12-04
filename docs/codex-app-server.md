# Codex app-server connection

REEF connects registered members to a local Codex app-server through the
`codex_app_server/2/external_runtime` adapter. This is a distinct protocol from
ACP. Codex manages ChatGPT OAuth in an explicitly selected private profile;
REEF never reads or copies access tokens or refresh tokens.

The initial profile supports bounded text turns, streamed assistant text,
interruption, and explicit session resumption. It requests read-only sandboxing,
disables tool network access, and never approves an escalation. It does not
create per-member OS accounts or provide a continuously running member service.

## Prepare the local operator profile

Use Python 3.11 or later and an installed Codex CLI with app-server support.
Run all commands below from the repository root. The parent directory must
exist. Initialization requires a fresh target and records the actual OS operator.

```powershell
New-Item -ItemType Directory -Force .reef-brains-local
python -B -m reef.brains --root .reef-brains-local/codex init
python -B -m reef.brains --root .reef-brains-local/codex status
```

The ignored profile contains machine-local operator configuration, a private
`codex-home`, a working directory, and the durable brain store. The executable
path is discovered locally; it is not part of versioned project configuration.
Keep the directory private to the operator. On Windows, directory ACLs remain
the operator's responsibility, as in the existing member profile.

## Complete OAuth

```powershell
python -B -m reef.brains --root .reef-brains-local/codex login --open-browser
```

Keep this command running while completing sign-in and consent in the system
browser. Without `--open-browser`, the command prints the authorization URL
for manual opening. The login uses `account/login/start` with `type: chatgpt`;
the client accepts only an HTTPS authorization URL on `auth.openai.com`.

The command waits for its matching `account/login/completed` notification,
then rereads account state before reporting success. A timeout or cancellation
does not count as successful login. Do not paste credentials, callback codes,
or token files into REEF requests or chat. The profile uses Codex's file-backed
credential store in its dedicated home, independently of the desktop app's home.

```powershell
python -B -m reef.brains --root .reef-brains-local/codex status
```

`authenticated: true` with `auth_type: chatgpt` establishes the observed login
state. It does not establish successful inference, model entitlement, or member
deployment. Login and status are explicit operator actions, outside the member
capability API. Status asks `account/read` with `refreshToken: false`.

## Connect an existing member

Create a member using the [member CLI](development.md#current-commands) first.
Use the original member registry and a registered member whose retention has not
expired. Authorize that member explicitly in the brain profile:

```powershell
python -B -m reef.brains --root .reef-brains-local/codex allow-member --members-root .reef-members-local --member-id <MEMBER_ID>
```

Save a command batch in the ignored profile, substituting the member ID. Each
mutating command requires a distinct, stable, 32-character lowercase hexadecimal
operation ID. These example IDs are for one first connection only. Preserve the
exact request and IDs for observation or recovery; use fresh IDs for new work.

```json
[
  {
    "version": 1,
    "action": "bind",
    "operation_id": "11111111111111111111111111111111",
    "arguments": {
      "member_id": "<MEMBER_ID>",
      "connection_id": "codex",
      "revision": 1,
      "expected_generation": 0
    }
  },
  {
    "version": 1,
    "action": "open",
    "operation_id": "22222222222222222222222222222222",
    "arguments": {"member_id": "<MEMBER_ID>", "generation": 1}
  },
  {
    "version": 1,
    "action": "submit",
    "operation_id": "33333333333333333333333333333333",
    "arguments": {
      "member_id": "<MEMBER_ID>",
      "generation": 1,
      "prompt": "Reply with a short greeting. Do not use tools."
    }
  }
]
```

Execute the batch only when disclosure of the prompt and model usage are
authorized. `execute` connects the real member registry to `Session`,
`BrainManager`, and `CodexAppServerBackend`; it is not a standalone Codex prompt.

```powershell
python -B -m reef.brains --root .reef-brains-local/codex execute --members-root .reef-members-local --request .reef-brains-local/codex/request.json
```

A batch shares one process. The CLI closes that process when the command ends.
For a later invocation, explicitly resume the same session before submitting a
new turn. Rebinding or creating another thread is not recovery of an uncertain
turn. Member `activate` remains the independent fixed first activity.

## Limits and recovery

- Only a matching `turn/completed` notification proves a terminal turn. A start acknowledgment or streamed output is insufficient.
- Native Codex turn IDs are mapped separately from REEF operation IDs. A lost response or process loss may leave the original turn `unknown`; the adapter does not resend it.
- Explicit resume can load a known idle session. Loading history never proves that an unknown original turn completed, and a fresh process does not guess from the last historical turn.
- Brain `read`, `events`, and `lookup` observe REEF storage only. They do not start Codex, login, refresh credentials, or submit prompts.
- Current authorization, member retention, and connection generation still apply. Runtime-managed OAuth is not member, tool, filesystem, or network authority.
- The adapter accepts only its bounded profile. Unsupported server tool requests are rejected, and approval requests are declined.

Protocol shapes were checked against JSON schemas emitted by installed Codex
`0.171.0-alpha.13.2` using `codex app-server generate-json-schema`. The protocol is
version-sensitive; rerun fixture tests and a real handshake after an upgrade.
See the [official Codex source](https://github.com/openai/codex/tree/main/codex-rs/app-server)
for app-server behavior. A handshake alone does not establish sign-in or
inference; the observed results below distinguish those checks.

## Observed verification

- Full local suite: 837 tests, 803 passed, 34 platform skips, no failures or errors; Python 3.14.7 on Windows.
- New adapter, transport, OAuth, and operator CLI coverage: 40 passing subprocess-fixture tests, included in that full suite.
- Repository structure, provenance, links, and import boundaries: passed. Independent standards and specification reviews had no remaining actionable findings.
- Installed Codex app-server: initialization and explicit account-status requests succeeded from the REEF operator CLI using its dedicated profile.
- The first interactive OAuth attempt ended without completing; the browser then reached a callback port with no listener. A fresh login restored the listener, received the matching successful callback, and confirmed ChatGPT authentication. A new REEF process independently confirmed the saved login state.
- A subsequently authorized live run registered one member with 1 MiB of reserved storage and 86,400 seconds of retention, bound the Codex connection, opened its native session, and submitted exactly one bounded text task. The task requested a JSON response containing its run nonce and the sum of 17, 25, and 8. The original submit completed; a fresh REEF process independently observed that same completed operation and read all 47 output events across two pages. Their assembled JSON matched the requested nonce and the expected result of 50.
- The live request, responses, original operation IDs, and validation record remain in the ignored operator run directory. No raw wire terminal notification was captured. This run establishes one authenticated text inference through the member/brain path, not general tool execution, continuing autonomy, or host-loss recovery. Member bootstrap activation remains a separate operation and was not required for this brain task.
