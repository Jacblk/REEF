# Bounded provider network diagnostics

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/PROVIDER_DIAGNOSTICS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

The shared provider sender records network-phase diagnostics for both current
profiles, OpenAI and DeepSeek. The change adds no provider profile, model
request, fallback, HTTP retry, or replenishment of a consumed reservation.
The historical TLS EOF remains an unexplained external/path failure; the local
controls below exercise diagnostic behavior, not its external root cause.

## Retained observations

Each sender attempt may write one `network-diagnostics.json` alongside the
original grant, reservation, request, and outcome evidence. It contains:

- The provider, exact grant ID/digest, and original request-body digest.
- An opaque local request ID derived from the grant ID and request digest.
- The configured client request header name, or `null` when no such header is
  sent for that provider.
- An ordered prefix of the six phases below. Each record has monotonic start,
  finish, and elapsed nanoseconds, a status, and optional bounded error fields.

| Phase | Measured work |
| --- | --- |
| `dns` | One `getaddrinfo` call for the fixed profile host |
| `tcp` | Connection establishment in the resolver's existing address order |
| `tls` | TLS handshake through the existing verifying client context |
| `send` | The single TLS `sendall` call |
| `response_headers` | HTTP response construction, header reception, and selection |
| `response_body` | Bounded body reception, validation, and retained raw-body write |

The TCP phase preserves the standard connection helper's behavior of trying
resolved addresses before establishing a connection. There is no second DNS
resolution, TLS handshake attempt, or HTTP send after the first successful TCP
connection. The existing overall sender deadline remains in force. The
diagnostics do not change the TLS version, certificate verification, route,
request body, provider choice, or reservation rules.

The total sender timer raises an internal deadline signal that cannot be
mistaken for an ordinary address-level timeout. Expiry closes the current TCP
socket and stops before trying another resolved address. The public outcome
and diagnostic type remain `provider_TimeoutError` and `TimeoutError`;
the original reservation remains consumed. This prevents a one-shot timer from
being swallowed by connection address fallback.

Error records permit only a fixed exception type and numeric `errno`, `winerror`,
or `verify_code`, plus bounded uppercase OpenSSL `library` and `reason`
mnemonics. Exception text, socket addresses, credentials, and request headers
are excluded. Existing TLS, send-enter, send-return, response-header, and raw
response artifacts retain their meanings. Python documents the OpenSSL error
fields and describes `SSLEOFError` as abrupt TLS termination; it does not identify
which external component caused the termination.
[Python SSL exceptions](https://docs.python.org/3.14/library/ssl.html#exceptions)

## Request correlation across providers

The sender preserves any existing `x-request-id` response header and the
provider's completion `id` in its original response and provenance.

For OpenAI, the opaque local ID is also sent as `X-Client-Request-Id`. Its fixed
69-character ASCII representation stays within OpenAI's documented 512-character
limit. OpenAI documents support for this header on chat completions and its use
when a response request ID was not received.
[OpenAI request debugging](https://developers.openai.com/api/reference/overview#debugging-requests)

DeepSeek receives the same phase instrumentation and local correlation ID.
Its current chat-completion documentation identifies the completion `id`, but
does not establish support for OpenAI's custom correlation header. The sender
therefore does not add that header to DeepSeek requests. No unverified
provider-specific request-ID behavior is assumed.
[DeepSeek chat-completion contract](https://api-docs.deepseek.com/api/create-chat-completion/)

The local ID and configured header name do not establish that the request
reached the provider. An unknown outcome still consumes its original reservation
and can only be queried through that original operation. Correlation IDs are
diagnostic information, not an idempotency or retry contract.

## Independent checking and limits

The independent diagnostic checker imports no sender, Session, or backend code.
When a diagnostic member is present, it checks exact grant/request/ID bindings,
bounded fields, phase order, elapsed-time arithmetic, and failure termination.
Completed provider proofs require all six phases to succeed. An unresolved
F2U proof with a completed TLS-write artifact requires exactly the first four
successful phases; a failed or missing send phase cannot contradict that write.
Unknown extra provider evidence remains rejected where the existing auditor
requires exact membership.

Legacy evidence without the new member remains readable. The diagnostic record
is written once in the sender's `finally` block. An uncatchable process kill,
power loss, failure before network setup, or a failed evidence write can leave
it absent. Absence does not prove that no network phase occurred. TLS context
creation and default-certificate loading remain outside the measured handshake
phase. These diagnostics do not extend the experiment's crash or host-loss
acceptance scope.

## Local verification

`test_provider_diagnostics.py` uses the real Session and consumed-reservation
path with substituted DNS, sockets, TLS, HTTP responses, and the POSIX timer.
It covers both providers, errors at every measured phase, preserved response
IDs, OpenAI-only custom headers, redaction, interrupted sends, original-operation
replay without another send, connection address order, and independent rejection
of altered diagnostics. A separate regression invokes the actual saved timer
handler during the first TCP connection when a second address would succeed;
it verifies no second connection, no HTTP send, and unchanged original-operation
replay. No real provider request or credential is used.

Run from the project root:

```text
python -m unittest prototypes.capabilities.test_provider_diagnostics prototypes.capabilities.test_task_cognition prototypes.capabilities.test_verify_task_proof prototypes.capabilities.test_verify_live_recovery prototypes.capabilities.test_verify_live_negative -q
```

Current verification results are recorded with the surrounding implementation
in [native terminal results](NATIVE_TERMINAL_RESULTS.md). This diagnostic change
does not turn the earlier failed/partial native experiment into a passing one.
