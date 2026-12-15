# Model connections and authentication

REEF separates **model connections** (provider, wire protocol, endpoint, and
model ID) from **core-owned credentials** (saved API keys or optional subscription
accounts). A Core root initializes with no top-level `model` field in
`core.json`, no `default_model` field in `service snapshot`, and an empty
`accounts.json` (no implicit all-zero OAuth account); each member binds to an
explicit connection.

## Authentication methods

| Method | `auth_method` | Where credentials live | Intended routes |
| --- | --- | --- | --- |
| Provider API key | `api_credentials` | Core-private `credentials/<connection_id>/api-key.json` (`0o600`, DPAPI on Windows); optional opt-in host env var via `--allow-env` | Official HTTPS presets (OpenAI, Anthropic, DeepSeek, OpenRouter, Gemini, Kimi, Qwen, GLM, MiniMax, xAI, Groq, Mistral) and Custom HTTPS/loopback endpoints |
| Local loopback server | `none` | None required | Loopback-only local servers (`localhost`, `127.0.0.1`, `::1`), including Ollama, LM Studio, and Custom loopback Chat Completions servers |
| OpenAI OAuth (optional) | `oauth` | Core-private OAuth profile (`0o700`/`0o600`, DPAPI on Windows) | Optional OpenAI OAuth subscription route (`register-openai`, browser sign-in, explicit refresh, and `logout` revocation) |
| GitHub Copilot (optional) | `oauth` | Per-registration SDK storage under the Core root, enabled by the host owner | GitHub device authorization with explicit file storage consent |

Saved credentials remain on the Core host. They are never written to
`core.json`, guest images, guest disks, service snapshots, events, or receipts.

## Desktop workflow

In **Settings & System → Model providers**, choose **Add provider**. Pick a
preset from the connected Core and supply a unique connection ID. A connection
fixes the provider, model and protocol. To change those values, add another
connection and select it in the member overview. The optional global default
does not rewrite member selections.

- For an API key, save the key separately from the profile. If key storage
  fails the connection remains available for repair through **Authorization
  center**. Check the origin before saving a key for a custom endpoint.
  Environment lookup is opt-in and uses the Core service environment.
- For a local server, loopback means the Core host, including over SSH.
- For a subscription, register and sign in through **Authorization center**.
  Select a verified registration explicitly in **Members → Change model**.
  Switching to a direct connection releases the previous account binding.
  Verification alone does not establish subscription availability, spending
  permission or remaining quota. Core evaluates each dated observation and
  reports an `admission_reason` when its evidence blocks use, even if the last
  recorded availability was positive. See [activity admission](activity-admission.md).

The layout draws on [CC Switch's authorization center](https://github.com/farion1231/cc-switch/blob/v4.0.55/src/components/settings/AuthCenterPanel.tsx).
REEF uses its own Core-owned profiles and member bindings. It does not import
third-party CLI credentials or rewrite another application's configuration.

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

## Optional GitHub Copilot adapter on Linux

The desktop offers this preset when Core detects an operator-installed adapter
interpreter at startup. REEF itself retains its standard-library-only install.
Use a dedicated, trusted virtual environment with Python 3.11 or later on a
host supported by the SDK. The following example requires network access and
installs code only in the separate environment.

```sh
umask 077
adapter="$REEF_CORE_ROOT/adapters/copilot"
python3 -m venv "$adapter"
"$adapter/bin/python" -m pip install 'freehand-ai[copilot] @ git+https://github.com/microsoft/FreeHand.git@a5e3ebefb17393649549ff855551e4fd74bccadc'
```

Alternatively set `REEF_COPILOT_PYTHON` to an absolute path to the dedicated
interpreter in the service environment. Restart Core after installation.
The desktop cannot specify an executable. Core checks the interpreter path
at startup. Each use requires `microsoft-copilot-sdk==2.0.6` and the exact
[FreeHand bridge](https://github.com/microsoft/FreeHand/blob/a5e3ebefb17393649549ff855551e4fd74bccadc/src/freehand/copilot_bridge.py).
The SDK may fetch its native runtime on first use. Catalog visibility alone
does not confirm a working SDK or a supported model.

1. Register the **GitHub Copilot** connection with a model ID available to
   your subscription. Register a matching account in **Authorization center**.
2. Device login requires explicit consent to save an **unencrypted** sign-in
   in the private SDK directory. With consent, enter the displayed code only
   at [GitHub device login](https://github.com/login/device). The code is
   available only on the live attempt while waiting. No SSH forward is needed.
3. Choose the verified account when changing a member's model. Core still
   requires the usual admission and provider evidence. Inference verifies the
   normalized GitHub login again in the same SDK process before sending input.
   A changed login needs a new registration. An SDK login name can be renamed
   or reused and is not an immutable GitHub user ID.

Each registration gets its own `accounts/<account_id>/copilot/` directory. Core stages
each login in a fresh `session-<id>/` home with private `copilot-sdk/` state.
It checks identity before switching the active home. A refusal, timeout or
successful cancellation leaves the previous session intact. The child receives no inherited GitHub tokens and runs
with a private umask. The SDK manages refresh. Sign-out clears the local SDK
session. To revoke a grant, use GitHub's application settings. The bridge
runs a single model step with tool declarations only. REEF retains authority
to execute tools. A required output-token cap that the adapter cannot express
blocks the request. An uncertain reply cannot authorize automatic replay.
Offline tests use a synthetic bridge and never exercise a real subscription.

## Local Core service RPC (`control.sock`)

Over the owner-private Unix domain socket (`SO_PEERCRED`-verified), `CoreService`
exposes non-secret connection management alongside OAuth accounts:

| Action | Arguments | Behavior |
| --- | --- | --- |
| `connections` | none | Returns registered connections, non-secret `credential` readiness, optional `default_connection`, and `presets` |
| `connection_register` | `connection_id`, `provider`, optional `model`, `reasoning_effort`, `endpoint`, `protocol`, `auth_method`, `allow_env`, `create_only` | Registers an immutable connection profile without reading keys |
| `connection_set_key` | `connection_id`, `api_key`, optional `create_only` | Saves a key privately. Create-only writes reject an existing key |
| `connection_remove_key` | `connection_id` | Removes the saved key from Core's private store |
| `connection_bind_member` | `member_id`, `connection_id` | Assigns a connection before the member's first brain binding |
| `connection_origin` | `connection_id` | Returns only the scheme and authority of a custom endpoint for confirmation |
| `connection_set_default` | `expected_default` and either `connection_id` or `clear=true` | Checks the current default before changing it |
| `connection_assign` | `member_id`, `connection_id`, `expected_generation`, `expected_version`, `operation_id`, plus `account_id` for subscriptions | Changes the member route and account together with stale-state and work guards |
| `account_status` | `account_id` | Returns credential state without revealing the provider identity |
| `account_logout` | `account_id`, `operation_id` for background sign-out | Clears the selected session and attempts provider revocation where supported |
