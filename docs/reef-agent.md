# Reef-owned agent execution

Reef can now own the complete agent loop. `ReefAgentBackend` calls an injected
one-step model, compiles the current member's capability catalog, executes the
model's selected calls through `Session`, records their outcomes, and continues.
The model can finish without tools, choose another tool after an ordinary error,
or discover additional capabilities while working. No task workflow is built
into the loop.

## Execution modes

| Backend | Protocol / execution kind | Responsibility |
| --- | --- | --- |
| `ReefAgentBackend` | `reef_agent/1/reef_loop` | Reef owns context, tool selection interface, dispatch, authorization, budgets, journal and recovery |
| `ChatCompletionsBackend` | `chat_completions/1/reef_loop` | One bounded text exchange; it remains a text adapter, not a complete harness |
| `ACPBackend` | Explicit ACP connection | An operator-configured external runtime owns its internal execution |

The legacy Codex app-server adapter has been retired. For core-managed
multi-provider API-key presets, local loopback (`auth_method="none"`) servers,
and optional OpenAI OAuth connections, see
[model connections and authentication](model-authentication.md) and
[core-managed QEMU mode](core-habitats.md). Core owns credentials, the agent
loop and model requests; each member's tools execute in its independently
allocated guest. The local operator described below remains a separate
filesystem-only profile.

## Authentication and model access

`ReefAgentBackend` works with any injected one-step adapter (`OpenAIResponsesModel`
with API key or optional OpenAI OAuth, `AnthropicMessagesModel`,
`DeepSeekResponsesModel`, or `ChatToolsModel` for OpenAI-compatible remote HTTPS
or local loopback endpoints).

When using the optional OpenAI OAuth flow, `OpenAIPlanOAuth` implements the
documented direct OpenAI OAuth registration for the application **Reef**. First
registration uses the dynamic client entrypoint, a stable host identifier, PKCE,
random state and OIDC nonce. It starts the loopback listener before presenting
the login link. A browser preconnection cannot block another callback connection.
Returning sign-in reuses the issued client and validates the original account
identity.

The ID token's RS256 signature, issuer, audience, expiry and nonce are verified
against OpenAI's published signing keys. Unsupported algorithms fail closed.
Credentials are written atomically, encrypted with user-bound DPAPI on Windows
and protected by owner-only permissions on POSIX. No tokens are emitted in
status, exceptions or logs. The displayed local login link contains no ID-token
hint.

Use a separate OAuth profile for each account/workspace registration. A runtime
profile can explicitly reference an existing Reef OAuth profile with
`--oauth-profile`; this shares a registration without copying credentials.
The selected profile's status identifies the active account. There is no implicit
account switching.

The standalone agent uses explicit refresh and sign-out. Core also supports
[renewal at dispatch](model-authentication.md#model-access-interruptions).
Reading credential status never triggers renewal. A cross-process lock covers the pending
marker, rotating exchange and atomic replacement. A failed exchange with an
uncertain outcome stays pending; do not retry it blindly. A confirmed invalid
grant requires sign-in again. Running `logout` attempts OAuth refresh-token
revocation via OpenAI's discovery document and clears locally stored tokens
while preserving `client_id` and `ext_agent_host_id`.

`OpenAIResponsesModel` supports both `auth_method="oauth"` and
`auth_method="api_credentials"` against the public Responses API.
It sends `store: false`, `stream: true`, the current input context and function tools
inside the `reef` namespace. It preserves reasoning items, including encrypted
continuation content. It releases output only after a valid terminal completion
event; it does not execute partial streamed tool arguments. A completed stream
does not need to wait for the server to close the connection.

The implementation deliberately omits unsupported fields such as server token
and tool-call limits, previous-response references and sampling parameters. It
does not use hosted MCP, Responses tool search, Code Interpreter or undocumented
ChatGPT backend endpoints. There is no fallback to API-key billing or app-server.
Model catalog access is separate from an actual inference probe.

Official route references:

- [Overview and application identity](https://developers.openai.com/siwc/token-sharing-open-source)
- [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Accounts, sessions and refresh](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Errors and recovery](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)

## Local operator

Commands run from the project root. Use separate existing parent directories for
the private runtime and delegated workspace. The following are ignored local
locations; the runtime directory must not exist before `init`.

```sh
python -B -m reef.brains.agent --root .reef-brains-local/my-agent init --workspace .reef-members-local/my-workspace --model gpt-6.1-sol --model-timeout-seconds 90 --max-elapsed-seconds 360
python -B -m reef.brains.agent --root .reef-brains-local/my-agent login --open-browser
python -B -m reef.brains.agent --root .reef-brains-local/my-agent status
python -B -m reef.brains.agent --root .reef-brains-local/my-agent models
python -B -m reef.brains.agent --root .reef-brains-local/my-agent probe
python -B -m reef.brains.agent --root .reef-brains-local/my-agent run --operation-id <32-lowercase-hex-id> --objective "Inspect the input data and write a checked summary." --wait-seconds 360
python -B -m reef.brains.agent --root .reef-brains-local/my-agent read
python -B -m reef.brains.agent --root .reef-brains-local/my-agent events --cursor 0
python -B -m reef.brains.agent --root .reef-brains-local/my-agent refresh
python -B -m reef.brains.agent --root .reef-brains-local/my-agent resume --operation-id <new-control-operation-id>
```

Choose a model actually present in the selected account's catalog. The sample
slug is not a promise of entitlement. Configuration is pinned when a brain is
bound; changing an active profile must not silently change a running task.
Initialization creates a normal `MemberRegistry` identity, not a second identity
system. It does not activate the unrelated fixed bootstrap activity.

`run` accepts an objective, binds/opens the configured member once and submits a
durable turn. Repeating an operation requires exactly the same objective.
`resume` has its own control-operation ID but refers to the original active turn.
`interrupt` uses the same command shape as `resume`. Ctrl+C and a CLI wait deadline
request interruption before waiting for the worker to stop. An interrupt request
is not proof that an in-flight effect was cancelled.

## Member autonomy and authorization

The trusted embedding supplies `ReefAgentBackend(root, model=..., sessions=...)`.
`sessions(call)` must return a `Session` whose principal is that member and whose
scope matches the trusted `BackendCall`. Model text cannot set either identity.
`BrainManager` rechecks the active generation and authority; `Session` separately
validates the selected action, arguments and current tool permission.

`Session(..., discover=...)` accepts a trusted supplier of capability adapters.
It exposes normal `tools.discover` and `tools.connect` commands. The supplier can
reflect runtime availability; it is not limited to a startup catalog. Connection
selects a supplied adapter by name and grants no authority. Suppliers must return
facades in the same Context and must not load model-chosen privileged code or
perform untracked external installation. After restart, the supplier can rebuild
the facade needed to look up an original operation.

`WorkspaceAdapter` supplies bounded file listing, reading and writing. With an
explicit injected runner it also supplies `run(command, timeout_seconds)`, so a
member can write a script, test it and use it without changing the harness.
The runner receives an argument vector, workspace and timeout; it must enforce
the delegated filesystem, process, network, installation and resource permissions.
No runner or host shell is enabled by default. The operator CLI currently grants
only file tools in its selected workspace; it does not claim arbitrary process,
network or installation autonomy.

File commands reject traversal, redirected paths, hard links, special files and
Windows path aliases. The journal and credentials must be outside the writable
workspace. This local prototype trusts the OS account. It is not per-member OS
isolation and does not defend against a hostile process under the same account
concurrently replacing filesystem paths. Use an actual isolated runner for that
threat model. Actions within a supplied grant execute without per-call human
approval; revoking the operator profile stops new authorized actions.

## Durability and limits

The private harness journal persists complete model context, tool schemas and
bindings, raw arguments, model call IDs, stable child operation IDs, results and
step phases. The existing member/brain operation stores remain authoritative.
New turns inherit the previous completed turn's current model context. Without
an enabled compaction policy, this is the full conversation history. Connection revision,
generation, caller, scope and member fence journal access. Output items have
stable IDs so a crash after emission cannot duplicate BrainManager history.

Intent is durable before model or tool dispatch. After a crash, the harness
can look up the original mutation through `Session.lookup`. The adapter's
`operation_complete(operation_id, outcome)` hook tells the harness whether a
`known` observation reports a terminal result. The default policy waits for
that evidence before continuing past a possibly dispatched mutation.

Core sets `guest_workspace=True` for the member's QEMU. A missing reply or a
nonterminal workspace result gives the model an explicit `unknown` observation
with the original operation reference when present. The host records that its
dispatch has ended and may continue the turn. A missing guest journal on resume
has the same effect. Interrupting a turn can leave the guest operation unknown.
The guest's journal is under the member's control and gives only the guest's
account of the operation. These rules leave host tools and model calls unchanged.

An unresolved effect stays `unknown` and never receives a replacement ID.
The stateless HTTP route offers no persistent lookup for a lost response.
An operator-provided `ModelRequestPolicy` allows bounded live retries of
pure inference after the local attempt ends with no output. The same
dispatch covers the original and its retries. The harness records retry
intent, reason and possible duplicate billing. See the
[timeout and retry rules](model-authentication.md#inference-timeouts-and-retry).
A partial or unresolved result stays unknown after the live call ends.
Read, events and inspect never resume work or refresh credentials.

Initial credential expiry can report `auth_required` before task effects.
Confirmed credential, subscription and usage refusals between steps leave the
original turn `held` for explicit resume after access is restored. This applies
to summary requests as well as normal inference. Rejected tools and validation
errors become observations for the model to choose its own recovery. Malformed
output and repeated call IDs fail
closed. Process locks prevent concurrent workers from replaying a turn and are
released by the OS after process death.

### Member tool calls (B128)

New Core turns have no tool count ceiling. A member can continue, split work
or stop on any model connection. One model response can propose more than
32 calls. The harness still counts each dispatch, requires a unique call ID
and checks authority, disclosure, storage and admission for each action.
After a hold, recovery checks outstanding effects before it takes the next
queued action. It never repeats an already dispatched tool.

An older Core profile can still contain a numeric tool count in a connection
fingerprint. Core resolves the new policy separately. A saved turn keeps its
original limits and a terminal failure stays terminal. The deprecated
`Core.provision(max_tool_calls=...)` argument produces a warning. New profiles
store no limit. A trusted standalone embedding can still supply an explicit
budget. The separate operator CLI for host filesystem tools keeps its own
`--max-tool-calls` setting (default 24) outside Core.

Embeddings can bound model steps, context bytes, response bytes, elapsed
time and observed token usage. Checking usage before the next action cannot
prevent a provider response from exceeding a local limit. Model request
deadlines and [member-managed guest commands](core-habitats.md#guest-execution)
have separate lifetimes. Automatic compaction is opt-in.

## Context compaction

A trusted embedding can supply `ContextCompactionPolicy` through the
`ReefAgentBackend` constructor's `compaction_policy` argument. It requires
`context_window_tokens` for the selected model. The optional fields are
`auto_compact_token_limit`, `effective_context_window_percent` (default 95),
`max_input_tokens` and `retained_history_tokens` (default 20,000). Core obtains the
window and any separate input limit from each model's catalog and saves their
source. An explicit per-model window selection is stored independently of the
resolved policy and reapplied during catalog refresh or disable/re-enable. Core
validates that selection against the current provider maximum, retains both
provider metadata and operator provenance, and rejects an incompatible refresh
without changing the saved configuration. Without a selection, the current
catalog window remains the default; a larger advertised maximum is not selected
automatically. Model names and transport bytes do not determine the window.

For model window `C`, the automatic trigger is the minimum of `floor(0.90 * C)`,
an explicit auto-compaction threshold when supplied, and `floor(0.95 * I)` when
the provider also declares a separate maximum input size `I`; it cannot exceed
the usable window. The usable input
window is `floor(C * effective_context_window_percent / 100)`, capped by `I` when
present. The default five percent headroom accounts for instructions, tools and
model output. There is no fixed byte trigger, fixed replacement size or separate
per-turn compaction-count limit. [Core configuration](core-habitats.md#configure-context-compaction)
explicitly enables the policy for new turns.

Current context usage is distinct from cumulative task usage. Reef uses the last
confirmed provider input-plus-output count for the corresponding history prefix,
then estimates newly added user input and tool results. Without a usable provider
count it estimates model-visible content. These estimates are not an exact model
tokenizer. Input tokens charged on successive requests remain in the cumulative
usage ledger; adding those repeated charges is not a context-window measurement.
Installing a compressed context resets the active-context measurement baseline,
not the cumulative usage record.

Each new turn snapshots its trusted policy. A turn created without one retains
its original behavior, even if the operator later enables compaction. Resuming a
turn uses its saved policy rather than current settings. A new turn may compact
history inherited from a completed turn; this does not rewrite that completed
turn or reuse an uncertain turn's context. Connection revisions, fingerprints,
model selection and reasoning effort remain unchanged.
Each registered connection keeps its own window. Core can refresh one,
independently refresh available catalogs or request an atomic all-route
update. Changes affect subsequent turns. See the
[core window-selection commands](core-habitats.md#configure-context-compaction).

For new Core-managed turns, trusted `execution_limits` replace the
legacy 256 KiB input ceiling with a configurable transport budget that
starts at 32 MiB. Ordinary turns also remove the legacy 32,768-token
cumulative input/output budget. These resolved
settings are also snapshotted. Existing turns without policy or resolved settings
retain their original limits. New Core turns explicitly use no total elapsed-time,
model-step or tool-count ceiling. Individual request timeouts, tool safeguards, bounded
context and physical storage checks remain separate. New journals default
to `max_journal_bytes=None`. A trusted finite limit or an existing saved
limit still applies. Summary calls retain their original identities and
usage accounting. For physical limits and upgrade requirements, see
[activity admission and migration](activity-admission.md).

When the threshold is reached, Reef asks the same configured provider and model
for a concise task handoff through the existing one-step model interface. The
summary request uses the member's existing reasoning effort, credential binding,
authorization guard and timeout, with `tools=[]`. GPT-6-Astra therefore uses its
OpenAI OAuth route and DeepSeek Flash its core-owned API-key route. Reef does not
start another runtime, switch models, request native server-side compaction or
pass one provider's opaque checkpoint to another. DeepSeek's
[Responses compatibility table](https://api-docs.deepseek.com/guides/responses_api/#top-level-request-parameters)
lists `context_management` as unsupported; sending that field is not a portable
compression strategy.

The replacement keeps the latest user message and trusted system/developer
messages verbatim. It retains recent user messages and complete tool groups
within the 20,000-token history budget, reducing that allowance for small model
windows. Retained tool calls and outputs remain paired.
Older context is summarized in bounded chunks into the objective, constraints,
completed work, relevant evidence and remaining actions. Only completed assistant
output text supplies the summary; reasoning content is not used as its substitute.
The summary is model-generated assistant memory, not a new user instruction or
permission grant. Current authorization and tool discovery still run through
their original trusted interfaces. Compaction requires a paired output for each
tool call. An explicit `unknown` guest observation satisfies the pairing rule.
A summary cannot establish completion or cancellation of the underlying operation.

The journal retains the original context snapshots, model steps, tool arguments,
results and operation identities separately from the replacement context. It
records compaction intent before inference, then the validated result and its
installation. A saved result can be installed after a crash without calling the
model again. An intent with no confirmed result remains `unknown`; recovery does
not replay the summary request. Successful installation is durable before normal
inference continues. A rejected or incomplete summary leaves the prior context
intact. Summary requests count toward the normal model-step and elapsed-time
budgets and are included in usage accounting, without an additional fixed
compaction-count cap.

Compression is bounded and lossy. The latest user message, required instructions,
retained tool groups and each summary request must fit the configured limits. A
single oversized input or inseparable tool group fails explicitly when neither
compaction nor the normal request fits the applicable limits. A proposed
replacement must be smaller than its source and below the automatic trigger;
otherwise it fails explicitly, preventing repeated compression without progress.
Empty summaries and attempted tool calls are rejected. This policy does
not provide a tokenizer, retrieval over archived history, guaranteed factual
retention, unlimited task duration or automatic recovery of lost model replies.
Critical facts must still be checked against the original artifacts.

This implementation adapts the local summarization approach in Codex at
`40f961b069b0a64df138a55ab393fc4803b76778`: its
[summary request and checkpoint installation](https://github.com/openai/codex/blob/40f961b069b0a64df138a55ab393fc4803b76778/codex-rs/core/src/compact.rs),
[handoff prompt](https://github.com/openai/codex/blob/40f961b069b0a64df138a55ab393fc4803b76778/codex-rs/prompts/templates/compact/prompt.md)
and [history-pairing invariants](https://github.com/openai/codex/blob/40f961b069b0a64df138a55ab393fc4803b76778/codex-rs/core/src/context_manager/history.rs#L1316).
The 90 percent trigger and 95 percent usable-window default follow
[Codex's model-window calculations](https://github.com/openai/codex/blob/40f961b069b0a64df138a55ab393fc4803b76778/codex-rs/protocol/src/openai_models.rs#L564).
Its local compaction uses a
[20,000-token user-message retention budget](https://github.com/openai/codex/blob/40f961b069b0a64df138a55ab393fc4803b76778/codex-rs/core/src/compact.rs#L70),
not a fixed total replacement size. Reef also retains complete recent tool groups
and keeps its own original-operation recovery rules; it does
not import Codex's remote compaction protocol or synthesize successful tool
outcomes for missing results.

## Verification

Run the [repository checks](development.md#current-commands), including the full
offline suite. Focused behavior tests live in
[harness tests](../tests/brains/test_harness.py),
[missing guest evidence](../tests/brains/test_guest_evidence.py),
[Core guest response loss](../tests/core/test_guest_evidence.py),
[context compaction](../tests/brains/test_compaction.py),
[both provider protocols](../tests/brains/test_compaction_providers.py),
[compaction process recovery](../tests/brains/test_compaction_recovery.py),
[manager integration](../tests/brains/test_manager.py),
[operator integration](../tests/brains/test_agent_cli.py),
[OAuth tests](../tests/brains/test_openai_oauth.py),
[Responses tests](../tests/brains/test_responses_model.py),
[dynamic discovery tests](../tests/capabilities/test_dynamic_tools.py), and
[workspace tests](../tests/capabilities/test_workspace.py).

Fixtures cover model-selected recovery, revocation, newly connected tools,
script creation and actual execution through a delegated test runner, interruption,
pending completion evidence, budgets, OAuth rotation, incomplete SSE and process
death at durable checkpoints. These do not establish production sandbox security.

The design draws on the [Agents SDK run loop](https://openai.github.io/openai-agents-python/running_agents/),
[function-tool behavior](https://openai.github.io/openai-agents-python/tools/) and
[LangGraph's dynamic-agent examples](https://docs.langchain.com/oss/python/langgraph/workflows-agents).
The implementation adds no framework dependency.

Keep live-run inputs, transcripts, protected profiles and raw evidence in ignored
local directories. A successful live verification must independently inspect the
produced artifact and record selected model calls, Reef operation results and
the absence of an app-server launch. Do not equate an account catalog, successful
login or deterministic fixture with that evidence.

The implementation-session live check established direct OAuth inference with a
completed bounded `REEF_OK` probe. A separate member then received only an order
summarization objective and a delegated directory. It selected seven model steps
and six tool calls: discovery, connection, listing, reading, writing and readback.
An independent CSV calculation verified all output fields, including six rows,
23 items and a total of 14,526 cents. All subprocess creation was forbidden during
the harness run, and zero launch attempts occurred. The private journal records
Reef's tool operations and the model's choices; no raw transcript or account
identifier is included in the repository.

An earlier bounded task stopped with an unconfirmed third model response after
successful discovery and connection. It remains `unknown`; no file mutation was
dispatched and the original operation was not retried. The successful check used
a distinct member, scope and workspace with a longer request timeout. The earlier
timeout's precise cause was not established. A separate deterministic transport
test verified the fix for waiting on EOF after an already complete SSE response.

The live check exercised file-tool selection and runtime capability integration.
Script creation, self-testing and execution were verified with deterministic
model fixtures and an injected test runner, not with live OAuth inference. No live
network/installation tool grant, production sandbox isolation, multi-host recovery
or remote OAuth revocation ceremony was verified.
