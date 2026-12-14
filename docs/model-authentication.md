# Model connections and authentication

REEF separates **model connections** (provider, wire protocol, endpoint, and
model ID) from **core-owned credentials** (saved API keys or optional OpenAI
OAuth tokens). A Core root initializes with no top-level `model` field in
`core.json`, no `default_model` field in `service snapshot`, and an empty
`accounts.json` (no implicit all-zero OAuth account); each member binds to an
explicit connection.

## Authentication methods

| Method | `auth_method` | Where credentials live | Intended routes |
| --- | --- | --- | --- |
| Provider API key | `api_credentials` | Core-private `credentials/<connection_id>/api-key.json` (`0o600`, DPAPI on Windows); optional opt-in host env var via `--allow-env` | Official HTTPS presets (OpenAI, Anthropic, DeepSeek, OpenRouter, Gemini, Kimi, Qwen, GLM, MiniMax, xAI, Groq, Mistral) and Custom HTTPS/loopback endpoints |
| Local loopback server | `none` | None required | Loopback-only local servers (`localhost`, `127.0.0.1`, `::1`), including Ollama, LM Studio, and Custom loopback Chat Completions servers |
| OpenAI OAuth (optional) | `oauth` | Core-private OAuth profile (`0o700`/`0o600`, DPAPI on Windows) | Optional OpenAI OAuth subscription route (`register-openai`, browser sign-in, explicit refresh, and `logout` revocation) |

Credentials remain strictly on the Core host. They are never written to
`core.json`, guest images, guest disks, service snapshots, events, or receipts.

## Built-in service presets

Presets live in [`reef/core/_impl/api_providers.py`](../reef/core/_impl/api_providers.py)
and map each vendor to its wire protocol (`openai-responses`, `anthropic`,
`deepseek-responses`, or `openai-chat`) and endpoint. `default_model` is
optional on presets; presets without one (such as `openai`, `ollama`, and
`lmstudio`) require an explicit `--model`.

- **OpenAI API key**: `openai` (`openai-responses`, `OPENAI_API_KEY`)
- **Anthropic**: `anthropic` (`anthropic`, `ANTHROPIC_API_KEY`)
- **DeepSeek**: `deepseek` (`deepseek-responses`) and `deepseek-chat` (`openai-chat`, `DEEPSEEK_API_KEY`)
- **OpenAI-compatible HTTPS presets**: `openrouter`, `gemini`, `kimi`, `kimi-cn`, `qwen`, `qwen-cn`, `zai`, `zhipu`, `minimax`, `minimax-cn`, `xai`, `groq`, `mistral`
- **Local loopback (`auth_method="none"`)**: `ollama` (`http://localhost:11434/v1/chat/completions`), `lmstudio` (`http://localhost:1234/v1/chat/completions`)
- **Custom compatible service**: `custom` with explicit `--protocol` (`openai-chat`, `anthropic`, or `openai-responses`), `--endpoint` (HTTPS or loopback; loopback-only when `--auth-method none`), and `--model`

## Unified CLI commands

Run from the repository root against a private Core root. For a new profile,
set `DEBIAN_IMAGE` to the [bootable Debian 13 amd64 disk](debian-guest.md).

```sh
# Initialize without a global default model
python -B -m reef.core --root "$CORE_ROOT" init --image "$DEBIAN_IMAGE"

# Register and store a key for an API-key preset (hidden prompt or --stdin)
python -B -m reef.core --root "$CORE_ROOT" login anthropic --model claude-opus-5-5
python -B -m reef.core --root "$CORE_ROOT" login openai --model gpt-6.1-sol

# Register a local loopback server with auth_method=none (no key required)
python -B -m reef.core --root "$CORE_ROOT" register-local --connection local-ollama --provider Ollama --model llama3.2

# Register a Custom HTTPS compatible endpoint
python -B -m reef.core --root "$CORE_ROOT" register-api-key \
  --provider Custom --connection my-gateway --protocol openai-chat \
  --endpoint https://gateway.example.com/v1/chat/completions --model my-model
python -B -m reef.core --root "$CORE_ROOT" set-api-key --connection my-gateway

# Inspect registered connections, presets, and non-secret readiness
python -B -m reef.core --root "$CORE_ROOT" connections

# Remove a saved API key (or revoke and clear optional OpenAI OAuth tokens)
python -B -m reef.core --root "$CORE_ROOT" logout --connection anthropic
python -B -m reef.core --root "$CORE_ROOT" logout
```

By default, API-key connections read only Core's private `api-key.json`. Pass
`--allow-env` at registration time to opt a specific connection into reading its
preset's host environment variable on the Core host (host environment variables
are still never forwarded into member guests).

## Connection records and upgrades

A new profile can start without any model. On its first connection write
Core moves the growing records out of `core.json`. The small version 2
bootstrap selects an owner-private `connections-<id>.sqlite` store.
Keep it with its matching profile. Connection IDs, creation intents, member
bindings, context windows and request policies live there. API keys and
OAuth tokens stay in their existing stores. Restoring the bootstrap alone
cannot restore those records.

To verify and migrate an existing installation explicitly, stop other Core
owners and use the operator account on the original host.

```sh
python -m reef.core --root "$CORE_ROOT" migrate-connections
python -m reef.core --root "$CORE_ROOT" connections
python -m reef.core --root "$CORE_ROOT" compaction-status
```

The migration reads legacy inline records, including formerly rejected
slash-qualified model names and more than 129 policies or overrides. It
requires no provider access. It reads back the staged data before switching
the bootstrap. If interrupted, reopen the profile and check the published
reference. Never attach an unreferenced file, overwrite a missing store
or create a substitute connection. A legacy window shared by several
connections stays visible under `legacy_windows`. The model appears in
`unresolved_legacy_models` until each connection has its own policy. Resolve
the choices using the [connection-specific commands](core-habitats.md#configure-context-compaction).
Custom Responses routes query only a sibling `/models` path on the same
origin. If the configured path does not end in `/responses`, discovery stops
before credential acquisition. Enter a manual window if needed.

Core records the original request and reserves a binding before registering
a new member. If registration succeeds and binding is interrupted, repeat
`create` with the original operation ID and original arguments. The same
identity keeps the original model even after a default change. A newly
generated ID would represent another creation.

## Inference timeouts and retry

Use the offline operator CLI on one registered connection. Local servers,
subscription routes and API-key services can each have different waits
and byte budgets. The examples assume a local connection named
`local-ollama`. Changing these settings leaves the connection identity,
credentials and existing turn snapshots intact.

```sh
python -m reef.core --root "$CORE_ROOT" request-status --connection local-ollama
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --first-response-seconds 300 --idle-seconds 90 --total-seconds 900 \
  --max-request-bytes 41943040 --max-response-bytes 12582912 \
  --max-retries 2 --backoff-seconds 1
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --no-total-timeout --max-retries 0
```

Omitted fields retain their values. `Core.request_policy(connection_id)`
and `Core.configure_request(connection_id, **changes)` expose the same fields
using underscores. Set `total_seconds=None` to clear the optional deadline.

| Setting | Initial value | Meaning |
| --- | --- | --- |
| First response | Profile timeout, normally 90 s | One attempt from DNS through the first response data. Headers and SSE comment lines alone do not count. |
| Idle | Profile timeout, normally 90 s | Renewed by response data. A progressing stream can outlive the initial wait. |
| Total | Unset | One monotonic deadline for an inference across attempts and backoff. Existing turn deadlines still apply. |
| Request | 32 MiB | Enforced on the input envelope and serialized body. |
| Response | 1 MiB | Counts the entire stream, including framing, and bounds the returned observation. |
| Retries | 2 | Up to three attempts including the first. Zero disables automatic retries. |
| Initial backoff | 1 s | Doubles after each retry, to 60 s or the selected starting delay if greater. |

These are operator settings. Higher byte budgets need real memory and
journal space. They cannot enlarge a provider's window or output allowance.
Laya has its own request budgets. Catalog queries, authentication operations
and standalone adapters do not acquire this inference retry policy.

**A second attempt can be billed again.** Closing the local socket does
not confirm cancellation at the service. Only a live, pure inference can
retry without cancellation confirmation and only while no output has
arrived. This applies to both a member step and a compaction summary.
Any content, partial frame or tool-call fragment stops automatic resends.
SSE comment lines and blank separators do not constitute output.

After closing the attempt, Core checks for a temporary condition and
rechecks authorization, disclosure, interruption and resource admission
before resending on the same connection. Examples include a transient
resolver failure, a refused connection, a first-response timeout and
empty HTTP 408 or 504 replies. An empty 503 needs an explicit short
`Retry-After`. Honor a numeric delay of up to 60 seconds and decline
automatic retry if the header is too long or cannot be interpreted. A
gateway timeout can still be billable. A generic 429 follows the access
hold path. Human interruption, quota or subscription denial, invalid
input, a byte-limit failure and uncertain partial output do not retry.

The harness records retry intent, the safe reason and possible duplicate
billing under the original dispatch. It does not estimate unreported usage.
Tool effects are never repeated by this loop. A restart, lookup or explicit
resume cannot replenish an exhausted or uncertain inference. Check the
original outcome before making another decision.

## Model access interruptions

Core keeps the member registered when a credential fails, a subscription ends
or the provider denies further usage. It preserves the assigned connection,
private state and existing retention rules. It never changes providers or
billing paths automatically.

- **Local loopback** connections with `auth_method="none"` have no provider
  allowance or key requirement. Host capacity, tool permissions and the local
  server's own availability still apply.
- **API keys** require a valid key for the selected connection. An operator
  replaces a rejected key or restores provider access.
- **OAuth** can renew an expired access token once while acquiring credentials
  for an already authorized model request. The broker verifies the original
  subject, serializes rotation and records a pending marker before exchange.
  A failed or uncertain exchange requires human intervention. Reads never
  initiate renewal. A 401 after sending does not trigger an automatic resend.
  Renewal cannot restore a subscription or certify available allowance.

Authenticated routes recognize explicit credential, subscription and billing
refusals both in HTTP errors and in complete terminal error events on HTTP 200
streams. A generic 429 indicates rate limiting and says nothing about the
remaining balance.

An existing turn waits in `auth_required` or `held` after a confirmed access
refusal. Restore credentials or entitlement, update independent provider
evidence where required, and explicitly resume the original turn. Already
settled tools are preserved. After any permitted live retry, an unresolved
model send remains `unknown` and cannot be resumed as a confirmed refusal. An activity refused before admission
has no saved turn to resume. Its original refusal stands.

## Optional OpenAI OAuth sign-in

When using an OpenAI OAuth connection (`register-openai`), browser sign-in,
explicit refresh, and revocation remain opt-in operator actions:

```sh
python -B -m reef.core --root "$CORE_ROOT" login openai-oauth
python -B -m reef.core --root "$CORE_ROOT" refresh
python -B -m reef.core --root "$CORE_ROOT" logout
```

`logout` queries OpenAI's OIDC discovery document to revoke the stored refresh
token when possible and clears local tokens while keeping the registered
`client_id` and `ext_agent_host_id`. See [browser-signin.md](browser-signin.md)
for desktop-managed OAuth account registration and member binding.

## Local Core service RPC (`control.sock`)

Over the owner-private Unix domain socket (`SO_PEERCRED`-verified), `CoreService`
exposes non-secret connection management alongside OAuth accounts:

| Action | Arguments | Behavior |
| --- | --- | --- |
| `connections` | none | Returns registered connections, non-secret `credential` readiness, optional `default_connection`, and `presets` |
| `connection_register` | `connection_id`, `provider`, optional `model`, `reasoning_effort`, `endpoint`, `protocol`, `auth_method`, `allow_env` | Registers an immutable connection profile without reading keys |
| `connection_set_key` | `connection_id`, `api_key` | Saves a key in Core's private store; never written to receipts, events, or snapshots |
| `connection_remove_key` | `connection_id` | Removes the saved key from Core's private store |
| `connection_bind_member` | `member_id`, `connection_id` | Assigns a connection before the member's first brain binding |
| `account_logout` | optional `account_id` | Revokes and clears OAuth tokens for the selected registration |
