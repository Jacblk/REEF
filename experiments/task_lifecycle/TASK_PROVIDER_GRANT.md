# Bounded task provider profiles and grant terms

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/TASK_PROVIDER_GRANT.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

This document records two narrowly supported profiles. It is not itself
disclosure or expenditure authorization. `draft_grant()` deliberately returns
`authorized: false`; explicit authority must bind the final task, source,
fixture, rule, endpoint, validity interval, retention interval and exact body.
Neither a new run ID nor a provider change replenishes a consumed grant.

## OpenAI profile and separately bound attempts

After the first DeepSeek attempt stopped at an uncertain transport outcome,
the user explicitly authorized one OpenAI retry and a modest ceiling increase.
The implementation selects a provider solely from the approved grant. There
is no fallback, automatic retry, or migration of the old reservation. The new
attempt uses fresh task, run, bootstrap and provider grant IDs while preserving
the earlier task and consumed grant records.

Official documentation was checked on November 23, 2026. The active model is
`gpt-6-luna`, with Chat Completions and `reasoning_effort: none` support. The
published snapshot list contains that alias; no immutable dated model revision
is claimed. The recipient is exactly `api.openai.com`, route
`/v1/chat/completions`. [Model contract](https://developers.openai.com/api/docs/models/gpt-6-luna)

The payload contains the same single synthetic message shown below, replacing
the DeepSeek-specific parameters with `max_completion_tokens: 128`,
`reasoning_effort: "none"`, `store: false` and `service_tier: "default"`.
It retains `stream: false` and omits both `tools` and `tool_choice`. No tools, prior messages,
identities, private ledger data or credentials are included. The output limit
includes reasoning tokens. The standard service tier avoids inheriting a
project's automatic tier selection.
[Chat Completions contract](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

The corrected OpenAI body is 473 ASCII bytes with SHA-256
`c5f9ec92f373f83e9a427ca93759d8134fca531b094ab785d9101373234ff430`:

```json
{"max_completion_tokens":128,"messages":[{"content":"Choose one operation for the synthetic measurements. Return only JSON with exactly one field, for example {\"operation\":\"compare\"}. Supported operations are compare and sum. Do not return code or instructions. Synthetic input: {\"allowed_operations\":[\"compare\",\"sum\"],\"measurements\":[17,29]}","role":"user"}],"model":"gpt-6-luna","reasoning_effort":"none","service_tier":"default","store":false,"stream":false}
```

The first OpenAI attempt used 494 bytes, SHA-256
`4565e2ecc956ed75ec1d1fe1f0f41c639e8abb4b7de67329aca9f064b02a2ca0`,
including `tool_choice: "none"` without `tools`. The service returned HTTP 400
for that parameter combination. The correction above requires a new grant and
explicit authorization for another submission; it cannot reuse that consumed
operation. The old attempt retains its original source and request bytes.

The standard short-context rates are USD 0.10 per million input tokens and
USD 0.50 per million output tokens. Local admission conservatively uses
USD 0.25 per million input tokens, the highest listed standard cache-write
rate, and USD 0.50 per million output tokens. Reserving 4,096 input and 128
output tokens costs USD 0.001088 under those bounds. The new local ceiling is
USD 0.01, represented as 10,000,000 integer nanodollars.
[Official pricing](https://developers.openai.com/api/docs/pricing)

The input reservation is a conservative estimate for the fixed ASCII message
and chat framing, followed by response-usage validation. An exact GPT-6 Luna
tokenizer or server template was not independently established. The API offers
no per-request input-token or dollar-cap parameter here. Local admission and
permanent reservation therefore do not establish an independent provider-side
input or account spending ceiling. No token-count request is made. An unknown
response remains unknown and retains the full reservation without a second call.

`store: false` does not mean zero provider retention. OpenAI documents default
abuse-monitoring retention of up to 30 days, with stated exceptions; no special
account-level retention control is assumed. Local task queries expire after
24 hours, while raw audit evidence and consumed grants remain retained.
[Provider data controls](https://developers.openai.com/api/docs/guides/your-data)

The frozen run manifest binds exact outgoing bytes and hashes, rights,
revocation markers, and finite authorization instants. A native preflight and
an anonymous TLS handshake occur before credential entry or any new live grant
consumption. The handshake sends no HTTP bytes or task content. The subsequent
authenticated request remains limited to one submission with a 35-second total
deadline and 16,384-byte response limit.
The private terminal entry has a separate 1,500-second operator limit, including
native preflight, authentication and evidence transfer preparation. Each native
check has a 180-second subprocess limit. The live lifecycle retains its
360-second limit; grant expiry is checked again after preflight and key entry.

## Preserved DeepSeek profile and disclosure

The only selected material is the new synthetic projection:

```json
{"allowed_operations":["compare","sum"],"measurements":[17,29]}
```

The body produced by [task_cognition.py](task_cognition.py) is 453 ASCII bytes.
Its SHA-256 is
`dafbb029c2141c9a3ef2780e08a50e5b835d47fc441776f8d087065d8fe24ea0`.
No task identity, private ledger, rule text, prior memory, credential, filesystem
path, invitation, or historical provider material appears in it.

```json
{"max_tokens":128,"messages":[{"content":"Choose one operation for the synthetic measurements. Return only JSON with exactly one field, for example {\"operation\":\"compare\"}. Supported operations are compare and sum. Do not return code or instructions. Synthetic input: {\"allowed_operations\":[\"compare\",\"sum\"],\"measurements\":[17,29]}","role":"user"}],"model":"deepseek-flash","stream":false,"thinking":{"type":"disabled"},"tool_choice":"none"}
```

## DeepSeek contract and bounds at preparation

Official sources were read on November 23, 2026. DeepSeek currently names the
model `deepseek-flash`, backed by `DeepSeek-V4.1-Flash-1017`. The maximum published
tariffs used here are USD 0.30 per million input tokens and USD 1.20 per million
output tokens, without assuming a cache hit or off-peak discount. Prices may
change, so the bound grant requires a new check within its at-most-one-day price
validity interval. [Models and pricing](https://api-docs.deepseek.com/quick_start/pricing/)

The API documents `max_tokens` as the generated-token ceiling, and thinking is
enabled by default unless explicitly disabled. No tools, images, streaming,
response-schema prompt, or prior conversation are requested. A malformed or
blank answer is retained without another submission.
[Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/),
[Thinking mode](https://api-docs.deepseek.com/guides/thinking_mode/)

The published single-user non-thinking encoder adds the beginning marker, user
marker, assistant marker, and closed thinking marker around the exact prompt.
Its corresponding tokenizer uses byte-level BPE, no text normalization, and no
prefix-space insertion in pre-tokenization. The implementation checks the
rendered UTF-8 byte count against a conservative 4,096-token reservation. The
reviewed tokenizer JSON was 6,367,257 bytes with SHA-256
`c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b`;
it was inspected as data, not executed or installed.
[Official encoder](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017/blob/main/encoding/encoding.py),
[Official tokenizer](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017/blob/main/tokenizer.json)

One call reserves 4,096 input tokens and 128 output tokens. At the pinned maximum
rates, the reservation is USD 0.0013824; the proposed grant ceiling is USD 0.002.
Integer nanodollars avoid floating-point accounting. This is enforced local
admission and reservation under the reviewed provider encoding and tariff
contract. The API has no documented per-request dollar-cap parameter; this is
not an independently enforced provider-account spending cap. A timeout can
follow disclosure or charging and retains the full reservation permanently.

The sender has a 35-second total deadline and a 16,384-byte response ceiling.
Grant validity, read/disclosure/execution/spending/retention rights, exact body,
price validity, and current revocation policy are rechecked immediately before
the actual send. Credentials are loaded only by the trusted native sender and
are omitted entirely from retained request headers. Reflected credentials are
rejected before response retention.

## Durable semantics and evidence limits

Provision one stable directory under the grant ID, outside any replaceable run
directory. An exclusive, fsynced reservation precedes network access. New
operations cannot consume it again; the same operation only reads its outcome.
No reply, process death, changed run ID, or restored permission replenishes it.
The adapter reads the original request, reservation, outcome, and retained
provider response on recovery and reconstructs the candidate independently.

The candidate is bounded text. The workflow accepts only the exact JSON shape
`{"operation":"compare"}` or `{"operation":"sum"}` and separately computes the
deterministic result. Candidate storage activates no rule and expands no grant.

Local tests substitute the sender and establish neither provider execution nor
provider billing. The native sender requires a dedicated POSIX main-thread
deadline. Actual provider acceptance additionally requires raw TLS/send records,
the original response body, final frozen source, fresh authorization, and the
independent lifecycle verifier.
