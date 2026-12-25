# Reef-owned agent execution

Reef can now own the complete agent loop. `ReefAgentBackend` calls an injected
one-step model, compiles the current member's capability catalog, executes the
model's selected calls through `Session`, records their outcomes, and continues.
The model can finish without tools, choose another tool after an ordinary error,
or discover additional capabilities while working. The catalog omits commands
that current state would refuse. Unparsed tool-call syntax in model text stays
in the private turn journal as diagnostic feedback and is not treated as a chat message. No task
workflow is built into the loop.

## Execution modes

| Backend | Protocol / execution kind | Responsibility |
| --- | --- | --- |
| `ReefAgentBackend` | `reef_agent/1/reef_loop` | Reef owns context, tool selection interface, dispatch, authorization, budgets, journal and recovery |
| `ChatCompletionsBackend` | `chat_completions/1/reef_loop` | One bounded text exchange; it remains a text adapter, not a complete harness |
| `ACPBackend` | Explicit ACP connection | An operator-configured external runtime owns its internal execution |

For core-managed
multi-provider API-key presets, local loopback (`auth_method="none"`) servers,
and client-managed subscription connections, see
[model connections and authentication](model-authentication.md) and
[core-managed QEMU mode](core-habitats.md). Core owns credentials, the agent
loop and model requests; each member's tools execute in its independently
allocated guest. The local operator described below remains a separate
filesystem-only profile.

## Authentication and model access

`ReefAgentBackend` works with any injected one-step adapter (`OpenAIResponsesModel`
with an API key, `CodexCLI` with a linked ChatGPT login, `AnthropicMessagesModel`,
`DeepSeekResponsesModel`, or `ChatToolsModel` for OpenAI-compatible remote HTTPS
or local loopback endpoints).

On Linux, `CodexCLI` runs the [official client](browser-signin.md#local-use)
for one model step. Core gives each registration its own Codex home. This
standalone operator uses `CODEX_HOME` when set, and `~/.codex` otherwise.
A check runs `codex login status` and `codex debug models`. A step runs
`codex exec` and stops when that process reports a local tool or a second
model turn. A returned tool proposal still requires ordinary Reef
authorization and dispatch. The client cannot select a different provider
or account. An incomplete exchange stays uncertain.

The standalone operator links the current Codex user and workspace with
`login` and retains a private identity digest. `status` shows the local link.
`models` rechecks identity and the model catalog. `logout` removes only this
profile's link, leaving the CLI signed in and the identity pinned. No member
receives the CLI login or its configuration. Keep the delegated workspace
separate from the agent root and the CLI home.

## Local operator

Commands run from the project root. Use separate existing parent directories for
the private runtime and delegated workspace. The following are ignored local
locations; the runtime directory must not exist before `init`.

```sh
python -B -m reef.brains.agent --root .reef-brains-local/my-agent init --workspace .reef-members-local/my-workspace --model gpt-6.1-sol --model-timeout-seconds 90 --max-elapsed-seconds 360
codex login
python -B -m reef.brains.agent --root .reef-brains-local/my-agent login
python -B -m reef.brains.agent --root .reef-brains-local/my-agent status
python -B -m reef.brains.agent --root .reef-brains-local/my-agent models
python -B -m reef.brains.agent --root .reef-brains-local/my-agent probe
python -B -m reef.brains.agent --root .reef-brains-local/my-agent run --operation-id <32-lowercase-hex-id> --objective "Inspect the input data and write a checked summary." --wait-seconds 360
python -B -m reef.brains.agent --root .reef-brains-local/my-agent read
python -B -m reef.brains.agent --root .reef-brains-local/my-agent events --cursor 0
python -B -m reef.brains.agent --root .reef-brains-local/my-agent resume --operation-id <new-control-operation-id>
```

The `probe`, `run` and `resume` commands may use real allowance. Only run them
with explicit authorization. Choose a model actually present in the selected account's catalog. The sample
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
pure inference only after a confirmed failure before handoff. The same
dispatch covers the original and its retries. See the
[timeout and retry rules](model-authentication.md#inference-timeouts-and-retry).
An interrupted stream with no terminal evidence stays unknown. A confirmed
token limit ends the turn as `failed` with `output_truncated`. The journal
keeps the partial assistant text, usage and original `stop_reason`. No tool
from that response is queued. A partial summary cannot replace context.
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
prevent a provider response from exceeding a local limit. A new standalone
turn with no explicit response budget uses the same
[automatic byte budgets](model-authentication.md#automatic-response-budgets)
as Core. Omission of `request_policy` keeps the original single-attempt
behavior. An explicit standalone `max_response_bytes` connection option
keeps the legacy body-only behavior. To override all three layers, pass
`ModelRequestPolicy(max_response_bytes=64 * 1024**2, max_event_bytes=12 * 1024**2, max_result_bytes=24 * 1024**2, max_retries=0)`
to `ReefAgentBackend` as `request_policy`. Model request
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

Standalone `max_context_bytes` can reach the same 32 MiB request ceiling
as Core. This limit is separate from the response budget.
`InputBudgetPolicy` charges one token per UTF-8 byte by default. A trusted
caller with measurements for its tokenizer can set `ascii_bytes_per_token`
to an integer from 1 to 4 for English and JSON-heavy input. Larger values
can underestimate tokens. Non-ASCII bytes, item framing, the response
reserve and the serialized request byte limit retain their original rules.
The estimate is saved with the turn. It does not change recorded usage.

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
Codex CLI route and DeepSeek Flash its core-owned API-key route. Reef does not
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
[Codex CLI tests](../tests/core/test_codex_cli.py),
[Responses tests](../tests/brains/test_responses_model.py),
[dynamic discovery tests](../tests/capabilities/test_dynamic_tools.py), and
[workspace tests](../tests/capabilities/test_workspace.py).

Fixtures cover model-selected recovery, revocation, newly connected tools,
script creation and actual execution through a delegated test runner, interruption,
pending completion evidence, budgets, login identity changes, incomplete SSE and process
death at durable checkpoints. These do not establish production sandbox security.

The design draws on the [Agents SDK run loop](https://openai.github.io/openai-agents-python/running_agents/),
[function-tool behavior](https://openai.github.io/openai-agents-python/tools/) and
[LangGraph's dynamic-agent examples](https://docs.langchain.com/oss/python/langgraph/workflows-agents).
The implementation adds no framework dependency.

Keep live-run inputs, transcripts, protected profiles and raw evidence in ignored
local directories. A successful live verification must independently inspect the
produced artifact and record selected model calls, Reef operation results and
the absence of unauthorized tool execution or provider changes. Do not equate an account catalog, successful
login or deterministic fixture with that evidence.

### Historical verification of the removed route

The following evidence predates the Codex CLI integration and cannot verify it.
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
