# Model connections and authentication

REEF separates **model connections** (provider, wire protocol, endpoint, and
model ID) from **core-owned credentials** (saved API keys or optional subscription
accounts). A Core root initializes with no top-level `model` field in
`core.json`, no `default_model` field in `service snapshot`, and an empty
`accounts.json` (no implicit subscription account); each member binds to an
explicit connection.

## Authentication methods

| Method | `auth_method` | Where credentials live | Intended routes |
| --- | --- | --- | --- |
| Provider API key | `api_credentials` | Core-private `credentials/<connection_id>/api-key.json` (`0o600`, DPAPI on Windows); optional opt-in host env var via `--allow-env` | Official HTTPS presets (OpenAI, Anthropic, DeepSeek, OpenRouter, Gemini, Kimi, Qwen, GLM, MiniMax, xAI, Groq, Mistral) and Custom HTTPS/loopback endpoints |
| Local loopback server | `none` | None required | Loopback-only local servers (`localhost`, `127.0.0.1`, `::1`), including Ollama, LM Studio, and Custom loopback Chat Completions servers |
| OpenAI via Codex CLI | `oauth` | Each registration has a private `CODEX_HOME` on the Linux Core host. The official CLI owns that login. Reef pins a user and workspace digest | ChatGPT subscription via `register-openai` and a linked CLI account |
| GitHub Copilot (optional) | `oauth` | Per-registration SDK storage under the Core root, enabled by the host owner | GitHub device authorization with explicit file storage consent |
| Grok Build or Kimi Code (optional) | `oauth` | A private home per registration on the Linux Core host | Official CLI device authorization with explicit file storage consent |

Saved credentials remain on the Core host. They are never written to
`core.json`, guest images, guest disks, service snapshots, events, or receipts.
A member may bind an independent `(model, reasoning_effort)` route derived from
an existing host connection via a single-hop `credential_ref` (same owner,
provider, auth method, protocol, endpoint, and `allow_env`) without duplicating
API-key directories or OAuth profiles (`Core.member_model_options`,
`Core.snapshot_member_model_binding`, `Core.ensure_member_model_connection`,
`Core.bind_member_model_tier`). The non-secret catalog projection excludes
connection IDs, credential references, endpoints, account references, and
secret material. Member-initiated birth snapshots that same binding at
submission and re-verifies the credential reference and root human immediately
before the newborn is bound. Later rebinding by the requester does not
silently rebind the newborn.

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
- For a subscription, register in **Authorization center**. Link that registration's Codex CLI login, or use the device sign-in offered for the selected provider.
  Select a verified registration explicitly in **Members → Change model**.
  Switching to a direct connection releases the previous account binding.
  Verification alone does not establish subscription availability, spending
  permission or remaining quota. Core evaluates each dated observation and
  reports an `admission_reason` when its evidence blocks use, even if the last
  recorded availability was positive. See [activity admission](activity-admission.md).

The layout draws on [CC Switch's authorization center](https://github.com/farion1231/cc-switch/blob/v4.0.55/src/components/settings/AuthCenterPanel.tsx).
REEF uses its own Core-owned profiles and member bindings. It does not import
third-party CLI credentials or rewrite another application's configuration.

## Built-in direct service presets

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
- **Custom compatible service** accepts a full inference URL and an explicit model. Chat is the default protocol. Namespaced model IDs such as `org/toy` are accepted on all three Custom protocols.

| Custom protocol | API key | No authentication | Catalog path suffix required on the inference URL |
| --- | --- | --- | --- |
| `openai-chat` | HTTPS or loopback HTTP | Loopback only | `/chat/completions` |
| `openai-responses` | HTTPS only | Unsupported | `/responses` |
| `anthropic` | HTTPS or loopback HTTP | Unsupported | `/messages` |

The permanent administrator alone can register loopback routes. Connections
list `catalog_supported` for direct discovery. A supported adapter replaces
the indicated suffix with `/models` on the same origin. A gateway can still
decline the GET. For another inference path, `models` returns
`model_catalog_unsupported` before credential access. Retired or invalid
routes are listed separately in `unavailable_connections` and cannot be used.

For Chat Completions and Anthropic Messages, leaving the reasoning effort
unset uses the provider default. An explicit choice sends `reasoning_effort`
or `output_config.effort`, respectively. The service catalog lists the
encodings supported by each adapter. Chat presets include `minimal`, `medium`
and `xhigh` alongside `none`, `low`, `high` and `max`. An explicit preset
restriction takes precedence. Check the chosen model's documentation
before setting one. Some compatible services support only a subset. Existing
Chat and Messages profiles that stored an unused default continue to omit it,
and the connection list marks them with `legacy_effort_ignored`. Create a
new connection ID to opt into an explicit value. Responses protocols keep
their existing effort settings.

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
```

Ollama unloads a model after five minutes by default. Reef sends
`keep_alive` of `30m` on Chat Completions requests to loopback port `11434`,
which is the Ollama preset. That asks Ollama to keep the model loaded for
30 minutes after the request. Set `OLLAMA_KEEP_ALIVE` on the Ollama server
when every client, including a preload, should use another duration. A
negative value keeps the model loaded until Ollama exits. This request stays
on the Core host. It is not sent from the guest.

```sh
# Register a Custom HTTPS compatible endpoint
python -B -m reef.core --root "$CORE_ROOT" register-api-key \
  --provider Custom --connection my-gateway --protocol openai-chat \
  --endpoint https://gateway.example.com/v1/chat/completions --model my-model
python -B -m reef.core --root "$CORE_ROOT" set-api-key --connection my-gateway

# Inspect registered connections, presets, and non-secret readiness
python -B -m reef.core --root "$CORE_ROOT" connections

# Remove a saved API key or disconnect a specific subscription registration
python -B -m reef.core --root "$CORE_ROOT" logout --connection anthropic
python -B -m reef.core --root "$CORE_ROOT" logout --account "$ACCOUNT_ID"
```

Repeating `login` reuses the saved route. Omitted options keep their saved
values. An explicit conflict returns `connection_configuration_conflict`
and the saved settings before reading a key. Choose a new `--connection`
ID to change the route. Use `set-api-key` or explicit `login --stdin` to
replace a key on an already ready connection.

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
subscription credentials stay in their existing stores. Restoring the bootstrap alone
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

A full enrollment policy leaves no new binding slot. The v2 connection
database keeps a separate `creation_refusals` index keyed by original
operation ID, with the argument digest, original connection, owner and a
profile-bound checksum. It contains no note text. The same request can
retry after expansion. Changing the arguments or connection conflicts.
Keep the database with its bootstrap when backing up. Existing intents
and binding reservations migrate unchanged, including those for which
registration has no final receipt. Older versions cannot check the new
index or read every larger private seed. To downgrade, stop writers and
restore a consistent pre-upgrade backup of the whole profile. Reconcile
later operations before allowing new writes.

## Inference timeouts and retry

No manual configuration is required. The default total time is unlimited
for a single inference, subject to any existing turn deadline. For a slow
first answer, check the first-response wait. For a long stream with gaps,
check the idle wait. Leaving total time blank in Model settings removes
the optional total limit. A desktop connection timeout cannot change any
of these settings or cancel a running turn.

Use the offline operator CLI on one registered connection. Local servers,
subscription routes and API-key services can each have different waits
and byte budgets. The examples assume a local connection named
`local-ollama`. Changing these settings leaves the connection identity,
credentials and existing turn snapshots intact.

Check the current policy before changing it.

```sh
python -m reef.core --root "$CORE_ROOT" request-status --connection local-ollama
```

Read the final bound connection ID, including its reasoning effort.
`request-status` keeps the original request fields under `result` and adds
`policy`. The same view is available from `Core.effective_policy(id)` and
the service action `connection_policy`. Compare `sources`, `context`,
`effective` and `legacy_turn_limits`. This read uses no credentials.
A same-model effort variant can inherit the verified parent connection's
window. An explicit route setting or opt-out takes precedence. A different
model cannot inherit this window. Resuming an old turn uses its snapshot.

If the server regularly needs 95 seconds to load a model, allow more time
for the first response on that connection alone. This example keeps the
idle wait, retry policy and byte limits unchanged.

```sh
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --first-response-seconds 120
```

If a previously configured total deadline cuts off a progressing stream,
clear just that deadline. Skip this step when the total is already unset.

```sh
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --no-total-timeout
```

Omitted fields retain their values. `Core.request_policy(connection_id)`
and `Core.configure_request(connection_id, **changes)` expose the same fields
using underscores. Set `total_seconds=None` to clear the optional deadline.
Set `--max-response-bytes`, `--max-event-bytes` and `--max-result-bytes`
independently. Each unset field is `null` in the configured request.
Read `policy.effective` to see the byte counts for the next turn.

| Setting | Initial value | Meaning |
| --- | --- | --- |
| First response | Profile timeout, normally 90 s | One attempt from DNS through the first response data. Headers and SSE comment lines alone do not count. |
| Idle | Profile timeout, normally 90 s | Renewed by response data. A progressing stream can outlive the initial wait. |
| Total | Unset | One monotonic deadline for an inference across attempts and backoff. Existing turn deadlines still apply. |
| Request | 32 MiB | Enforced on the input envelope and serialized body. |
| Response | Automatic, 2–32 MiB | Counts the full HTTP response body including stream framing. |
| Event | Automatic, up to 8 MiB | Counts UTF-8 bytes in one SSE data payload, including newlines between data fields, or a Codex CLI JSON line including its newline. The body limit still applies. |
| Result | Automatic, up to 16 MiB plus 4,096 bytes | Bounds the serialized observation after protocol conversion. A result-size refusal retains verified usage and authorizes no tools. |
| Retries | 2 | Up to three attempts including the first. Zero disables automatic retries. |
| Initial backoff | 1 s | Doubles after each retry, to 60 s or the selected starting delay if greater. |

### Automatic response budgets

Core sizes a new turn from the trusted output allowance, then the adapter's
default. If neither sets an output limit, Core uses the saved catalog
maximum when available, otherwise 8,192 tokens. A catalog hint alone never
sets a provider token limit. When synthetic memory uses a window override
or the catalog maximum would leave fewer than 512 tokens for input, reserve
the smallest of the catalog maximum, 4,096 tokens and one quarter of the
window. Without a known maximum, use the smaller of the latter two values.

For sizing only, clamp the token count `T` to 4,096–65,536. Dense SSE
framing can repeat the output in a final event. Reserve 512 bytes per token
for the whole body and 256 per token for each payload budget. A single event
can use up to the smaller of the body limit and 8 MiB automatically.
The automatic result limit is `min(body_bytes, 256 × T) + 4096`. The extra
bytes cover wrappers, identifiers and usage. Limits stay fixed during a
stream and across restarts. Incoming content and usage cannot enlarge them.

| Output allowance or sizing hint | HTTP body | One SSE event | Normalized result |
| ---: | ---: | ---: | ---: |
| 4,096 tokens or fewer | 2 MiB | 1 MiB | 1 MiB + 4 KiB |
| 8,192 tokens | 4 MiB | 2 MiB | 2 MiB + 4 KiB |
| 16,384 tokens | 8 MiB | 4 MiB | 4 MiB + 4 KiB |
| 65,536 tokens or more | 32 MiB | 8 MiB | 16 MiB + 4 KiB |

Explicit values can exceed the automatic ranges. The body always bounds
event data. A manual result limit can be larger than the body to accommodate
protocol conversion. Raising only the body leaves the separate payload
protections in place. Higher budgets require memory and journal space
for every concurrent request. They cannot enlarge a provider window or
output allowance. For example, to allow a 64 MiB body, 12 MiB events and a
24 MiB result on a qualified route, run

```sh
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --max-response-bytes 67108864 --max-event-bytes 12582912 --max-result-bytes 25165824
```

A previously saved numeric body limit, including 1,048,576 bytes, stays
in force until cleared. Older profiles could save this number even when the
operator changed only a timeout. Check the route with `request-status`.
Clear just the body limit with `--clear-max-response-bytes`
or use the following command to return all three layers to automatic sizing.
In Python pass `None` for each field you want to reset. In Desktop clear the
corresponding field and save. These changes apply to future turns.
When Desktop connects to an older Core that requires a numeric body limit,
the body field stays mandatory. Blank event and result fields then mean
the body limit and the body limit plus 4,096 bytes, respectively. Changing
another field leaves those settings untouched.

```sh
python -m reef.core --root "$CORE_ROOT" configure-request --connection local-ollama \
  --clear-max-response-bytes --clear-max-event-bytes --clear-max-result-bytes
python -m reef.core --root "$CORE_ROOT" request-status --connection local-ollama
```

Direct HTTP adapter calls to `step()` use the same sizing rules from the
requested or default output tokens. They accept `max_response_bytes`,
`max_event_bytes` and `max_result_bytes` independently and keep a single
attempt. Laya, catalog lookups and authentication operations have separate
budgets.

### Transport progress

A direct attempt can try more than one resolved address before the first
TCP connection succeeds. They share the same time budget and loopback
routes accept only loopback addresses. This fallback ends before TLS or
HTTP handoff. For client processes the first-response and idle waits
track the observable protocol. Codex and Copilot recognize matching
output deltas, Grok observes result bytes and Kimi can report completion
before reading the result. Startup chatter cannot renew the idle wait.
The total deadline still caps a stream with continuous progress.

**Automatic retries require proof that no member input was sent.** Both
member steps and compaction summaries follow this rule. The direct transport
can retry temporary DNS failures, lost connections and unexpected TLS EOF
during connection setup. It must still be before both the controlled handoff
and the first HTTP send. Each attempt opens a fresh socket and checks current
authorization, disclosure, interruption and resource admission. The request
keeps its original total deadline when configured and its remaining turn
budget. Permanent DNS errors, certificate or hostname failures and other TLS
errors stop the step. Verification stays enabled on every connection.
See the [transport rules](reliability-timeouts.md#stage-2-pair-startup-on-29-december-2026).

DeepSeek Responses, OpenAI Responses, Anthropic Messages and Chat Tools
share this exchange. A custom HTTP wrapper must preserve the native
preflight evidence for that specific attempt. An exception from a client
process or a failure from a different connection cannot authorize a POST.
The standalone [text protocol](reef-agent.md) and bare adapter calls
keep their single-attempt contract.

Once the HTTP request starts, even a timeout before the first response byte
can represent billable work. Core never resends that POST automatically.
A received header proves only that a response started. The harness stores a
privacy-safe `stream_observation` with phase, delivery, status, sanitized
request ID, original operation ID, model, elapsed time, first-byte and last
progress times, byte count, event count, timeout policy, usage-unknown,
tool-side-effect flag, cancel source, and error type when those facts exist.
SSE comments contribute to the received byte count. A heartbeat by itself
does not count as model progress, including in a standalone adapter call.
The observation excludes bodies, prompts, reasoning text and credentials. DeepSeek
Responses is documented as stateless, so an unconfirmed request cannot be
fetched later by response ID.
An empty 408, 503 or 504, a `Retry-After` header, an SSE heartbeat or a closed
socket cannot authorize a replacement request. A generic 429 follows the access
hold path. Quota and subscription denials retain their own reasons.

For Codex CLI, Grok Build, Kimi Code and GitHub Copilot, a temporary
connection loss or timeout during client startup or preflight can restart
the client within the same retry and time budgets. Core must know that no
member input has been handed to the client. It repeats the identity,
permission and model checks for that route before sending anything. Losing
a client after handoff remains uncertain even if no output reached Core.
An expired login, explicit refusal or changed account cannot authorize retry.

The harness records the retry count, safe reason and most recent available
sanitized `retry_observation` under the original dispatch. A terminal
`stream_observation` describes the final attempt separately. Neither an
unsent attempt nor a nested copy of a compaction receipt adds token usage.
Core does not estimate unreported usage.
Tool effects are never repeated by this loop. If every attempt stopped
before handoff, Core records a resumable pause for temporary connection
failures and eligible client checks. The service can [continue that step
automatically](desktop-service.md#continue-a-paused-activity) on the original
turn. A zero retry limit prevents automatic inference retries. A restart,
lookup or explicit resume cannot replenish a turn budget or replay an
uncertain inference.
[Automatic session isolation](desktop-service.md#recover-an-interrupted-model-request)
can allow later, independent work while preserving the unknown outcome.

### DeepSeek terminal evidence

The [DeepSeek adapter](../reef/brains/_impl/deepseek_responses.py) uses
the same [terminal checks](../reef/brains/_impl/deepseek_stream.py) for
streamed and buffered responses, including compaction requests. A
trusted owner can pass a `response_observer` callable. It receives a
copy of the bounded terminal evidence after parsing. It cannot change
the result or authorize work. A failing observer withholds the result.
Transport failures before parsing have separate stream diagnostics.

* A [Responses terminal](https://api-docs.deepseek.com/api/create-response/)
  identifies completion, a provider failure or an incomplete response.
  An explicit output limit includes reasoning tokens. Partial assistant
  text can survive truncation. Pending function calls cannot. A content
  filter, an explicit server failure or an empty completed result releases
  no proposal. A quota, credential or access problem keeps its own handling.
* The observer receives a terminal category, an allowlisted reason when
  known, digests of validated response and model IDs, and reported counters.
  Validate the total, cached input, reasoning and safety counts against
  the input, output and request budget. Safety tokens are already included
  in output. Missing counters stay absent. A known rejection can carry
  verified usage. Contradictory counters leave the result unknown.
* This adapter offers local functions only. A hosted search action or
  unexpected `server_tool_use` prevents release and requires investigation
  of possible external effects and separate charges. Continue checking
  for authority, disclosure and hosted-tool signals in subsequent complete
  frames even after an earlier frame has made the result unusable.
* Where supplied, check typed SSE event names against their JSON type,
  response IDs for consistency and sequence numbers for increasing order.
  The bounded `stream_issue` field distinguishes those conflicts, data
  after a terminal and failed counter checks. Store neither the offending
  value nor free-form server error text in the diagnostic.
* A complete event in a short HTTP body, a conflicting suffix or a
  malformed terminal cannot settle the request. `terminal_seen` and
  `reason_seen` are hints only. Keep them separate from a verified
  `terminal_reason`. Progress counts measure reads with data. They cannot
  establish token or event totals. Never infer truncation from size or elapsed time.

The [Stage 2 policy](stage-2-experiment-plan.md#response-isolation)
places additional checks on isolated observations. It grants no automatic
replay to ordinary Core or to the experiment controller.

## Model access interruptions

Core keeps the member registered when a credential fails, a subscription ends
or the provider denies further usage. It preserves the assigned connection,
private state and existing retention rules. It never changes providers or
billing paths automatically.

- **Local loopback** connections with `auth_method="none"` have no provider
  allowance or key requirement. Host capacity, tool permissions and the local
  server's own availability still apply. Loopback alone does not isolate a
  host service from QEMU user networking. Use an authenticated service or
  isolate the network before running untrusted guests.
- **API keys** require a valid key for the selected connection. An operator
  replaces a rejected key or restores provider access.
- **OpenAI via Codex CLI** checks the signed-in user, workspace,
  model and reasoning effort in that registration's Codex home before dispatch.
  A member step stops when the CLI reports a local tool or a second model turn.
  The check does not request allowance windows. Plan labels are informational.
  Core accepts only the CLI's own dated evidence on this route. A failed
  check blocks the request. The CLI handles renewal.
- **Client-managed subscriptions** rely on the provider's SDK or CLI to
  maintain credentials. Grok Build and Kimi Code check the signed-in identity
  before each request. A Grok access restriction or an unavailable Kimi
  model holds the turn before dispatch. An unconfirmed CLI result after
  dispatch can represent billable work and remains uncertain.

Authenticated HTTP routes recognize explicit credential, subscription and billing
refusals both in HTTP errors and in complete terminal error events on HTTP 200
streams. A generic 429 indicates rate limiting and says nothing about the
remaining balance.

An existing turn waits in `auth_required` or `held` after a confirmed access
refusal. Restore credentials or entitlement, update independent provider
evidence where required, and explicitly resume the original turn. Already
settled tools are preserved. After any permitted live retry, an unresolved
model send remains `unknown` and cannot be resumed as a confirmed refusal. An activity refused before admission
has no saved turn to resume. Its original refusal stands.

## OpenAI via Codex CLI on Linux

Use the [setup and migration guide](browser-signin.md#local-use). Sign in
inside that registration's private Codex home on the Core host. Register an
account in the authorization center. Use the [protected commands](browser-signin.md#protected-command-interface)
while the service runs. For direct operator access with the service stopped
and an existing registration, an example is shown below.

```sh
python -B -m reef.core --root "$CORE_ROOT" login codex --account "$ACCOUNT_ID"
CODEX_HOME="$CORE_ROOT/accounts/$ACCOUNT_ID/codex" codex login
python -B -m reef.core --root "$CORE_ROOT" login codex --account "$ACCOUNT_ID"
python -B -m reef.core --root "$CORE_ROOT" register-openai --connection codex --model "$MODEL" --reasoning-effort "$EFFORT"
python -B -m reef.core --root "$CORE_ROOT" models --connection codex --account "$ACCOUNT_ID"
```

The first `login codex` creates that registration's home and reports
`codex_cli_login_required` until the official CLI has a ChatGPT login there.
A second registration repeats these commands with its own account ID.

The `codex` preset uses `codex-cli`. The stored `auth_method="oauth"` category
preserves connection fingerprints across upgrades. Only a linked CLI account
with a current, positive check can be assigned. `login openai` still configures
a separately billed API key. No automatic fallback connects the two routes.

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
   requires fresh [operator evidence](activity-admission.md#subscription-evidence-during-service)
   separately from this login. Inference verifies the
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

## Grok Build and Kimi Code on Linux

**Grok Build** and **Kimi Code** use the official clients for both device
sign-in and member requests. The separate **xAI**, **Kimi** and **Kimi-CN**
API-key presets keep their existing behavior. REEF never imports the user's
normal CLI login. Review the [subscription provider research](subscription-provider-research.md)
for the scope of the offline checks.

### Install on the Core host

Use the Linux account that runs Core. Set `REEF_CORE_ROOT` to its existing
absolute profile directory. Install either or both clients. These examples
use empty adapter directories, Node.js 24.15 or newer and the npm releases
tested with REEF. Separate prefixes and disabled install scripts keep this
setup apart from other global CLI installations.

```sh
umask 077
: "${REEF_CORE_ROOT:?Set the absolute path of the existing Core profile}"

# Grok Build. Let the npm launcher unpack one shared executable.
adapter="$REEF_CORE_ROOT/adapters/grok"
npm install --global --ignore-scripts --prefix "$adapter/npm" @xai-official/grok@1.0.112
GROK_HOME="$adapter" "$adapter/npm/bin/grok" --no-auto-update --version
test -x "$adapter/bin/grok"

# Kimi Code. Make Node available in the client's restricted search path.
adapter="$REEF_CORE_ROOT/adapters/kimi-code"
npm install --global --ignore-scripts --prefix "$adapter" @moonshot-ai/kimi-code@2.10.0
ln -s "$(command -v node)" "$adapter/bin/node"
```

Alternatively, supply an absolute executable path in the **Core service**
environment. The desktop cannot select a host executable.

| Account | Default path under the Core root | Environment override | Service provider ID | Protocol |
| --- | --- | --- | --- | --- |
| Grok Build | `adapters/grok/bin/grok` | `REEF_GROK_CLI` | `Grok` | `grok-cli` |
| Kimi Code | `adapters/kimi-code/bin/kimi` | `REEF_KIMI_CLI` | `Kimi-Code` | `kimi-code-cli` |

The entry point, its directory, linked executables and Node runtime must
be controlled by the Core user or root. Core starts the CLI with a private
home, a fresh work directory and a restricted environment. It searches the
entry point's directory and the system executable path for Node. Shell
profiles, ambient API keys, endpoint overrides and proxy variables are
excluded. Use the current TypeScript Kimi Code CLI with Kimi Agent Protocol
(KAP) 1.0.0. An older Python `kimi` executable cannot supply this service.

Restart Core after installation. **Add account** shows both providers
even when a client is missing. A disabled registration shows the installation
path. Startup checks the path without launching the program. The first
login checks the protocol. The Grok example shares the native executable
across accounts. Pointing `REEF_GROK_CLI` at the npm launcher instead may
unpack about 200 MiB in every private login home.

### Sign in and assign a model

1. In **Settings & System → Authorization center → Add account**, choose
   the provider and a label. Select **Sign in with device code**. Continue
   only if you trust this host to store **unencrypted** credentials in the
   private profile. Enter or confirm the code on the displayed provider page.
   Device login works across SSH without forwarding a port.
2. **Check session** inspects the local registration without starting a CLI.
   Use **Refresh session** for a live identity check and any required renewal.
   For Kimi Code this also lists the available K2 model IDs. An empty list
   keeps the registration and blocks inference. K3, automatic model
   selection and aliases with an unconfirmed family are unsupported.
3. In **Model providers → Add provider**, choose the matching subscription.
   Supply an explicit model ID, for example `grok-4.7` or `kimi-for-coding`.
   The latter must identify a K2 model in the official catalog and the
   private configuration. Core waits for a successful catalog refresh
   and checks the CLI's selected session before sending any member content.
   A provider can still change the model served behind an alias.
4. In **Members → Change model**, select the connection and verified account.
   Use **Check subscription** with a configured
   [subscription evidence source](activity-admission.md#subscription-evidence-during-service).
   Each registration requires independent evidence for admission. Login
   cannot certify plan coverage or prevent provider-side overage charges.
   Check the plan and disable paid fallback at the provider.

### Session and request boundaries

Core stages each login under `accounts/<account_id>/<provider-slug>/`.
It checks the provider subject before replacing the active home. Grok
identity includes the principal type, ID and team. Kimi Code identity
includes the user ID, region and current personal or business workspace.
Cancellation and rejected account changes preserve the previous login.
The CLI handles token renewal during authenticated checks. **Sign out**
clears a confirmed local session while retaining the member binding. Use
the provider's settings to revoke remote access.

Grok Build uses its device command, authenticated ACP account inspection and
single-turn JSON output. Kimi Code runs a temporary loopback-only KAP server
with a process-specific bearer token and an agent profile with no tools or
subagents. Both clients receive one member request at a time. Core applies
the byte budget to the serialized CLI input. Set `max_response_bytes` high
enough for the full reply. Kimi's turn record includes the echoed input,
reasoning and protocol metadata. The provider's internal wire format and
added system instructions are outside REEF's control.

The model proposes a single REEF tool call or returns a final answer. REEF
checks the declared tool and retains authority over execution. Core removes
local session history, logs and Kimi's session index after the process exits
and on the next profile open. A mandatory output-token cap blocks dispatch.
An incomplete or ambiguous response cannot authorize automatic replay.
These clients run as the Core user. Install trusted releases only and
recheck tool isolation and model selection before upgrading them.

## Local Core service RPC (`control.sock`)

Over the owner-private Unix domain socket (`SO_PEERCRED`-verified), `CoreService`
exposes non-secret connection management alongside subscription accounts.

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
| `account_status` | `account_id` | Returns local credential state without revealing the provider identity |
| `account_refresh` | `account_id`, `operation_id` | Checks and renews access through a background operation. A ready Kimi Code session reports up to 32 verified K2 IDs in `authorization.eligible_models` |
| `account_logout` | `account_id`, `operation_id` for background sign-out | Clears the selected session and attempts provider revocation where supported |
