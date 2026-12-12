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
settled tools are preserved. An uncertain model send remains `unknown` and
cannot be retried as a confirmed refusal. An activity refused before admission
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
