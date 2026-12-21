# ADR 0006. Waiting, unknown outcomes, and member lifetime

**21 December 2026 · Accepted for implementation on `cursor/reliability-timeout-governance`.**

REEF members may exist for months. A client wait, a model request, a guest
command, a Core process, or an experiment session is not the member's lifetime.
This record fixes the reliability rules that follow from that separation.

## Problem

Control-plane waits, SQLite busy handlers, guest serial exchanges, habitat
stops, and model streams used independent clocks. On the dedicated Linux
VMware host, a requested 1 ms sleep commonly lasted about 15 ms, one hundred
such sleeps accumulated to about 1.52 s, and a 2.9 s SQLite busy timeout
lasted about 3.21 s. The default Core client waited 3 s. The server then
lost the race and the client reported `service_reply_unknown` instead of
`status_read_busy`.

A later Stage 2 pair request reached the provider and received HTTP headers.
About 12.93 s later the stream could not be confirmed. The stored reason
collapsed several transport failures into `model_stream_unconfirmed`. DeepSeek's
Responses API is documented as stateless: it does not store responses, does
not support `previous_response_id`, and does not offer idempotent replay.
An unconfirmed request therefore cannot be recovered by asking the provider
for the original result, and it cannot authorize a replacement POST.

A qualification `workspace.write` once returned `guest_operation_unconfirmed`.
Lookup of the original operation ID then found the completed write. The first
unknown reply still needed a cause: the guest adapter maps every transport
exception to that reason, the channel lock wait was outside the 75 s budget,
and the serial dispatcher previously sent no frame when handling failed.

## Decisions

1. **Member lifetime is independent of one wait.** Closing a desktop, losing
   SSH, restarting Core, or failing one model request does not by itself end
   the member, its workspace, memory, or original-operation journal. Explicit
   termination, safety isolation, and resource containment remain in force.

2. **A wait ending is not an operation ending.** Client timeout, lock timeout,
   idle timeout, and experiment windows are separate. `unknown` means the
   original effect is unconfirmed. It never authorizes a new `operation_id`
   or a second provider POST.

3. **Synchronous control waits use one monotonic deadline.** Nested reads
   consume remaining time. SQLite snapshot acquisition uses a zero busy
   timeout and retries only while the deadline remains, because the SQLite
   busy handler counts requested sleeps rather than elapsed time. Status
   reads leave the existing reply reserve. Database busy returns
   `status_read_busy` when that answer can still be delivered. Habitat stop
   and resume waits likewise pass remaining time into each QMP observation.

4. **Long guest work stays asynchronous.** Member `workspace.run` may omit
   `timeout_seconds`. The five-second foreground observation does not kill
   the guest job. Lookup uses the original operation ID.

5. **Graceful habitat stop timeout is not force authorization.** An omitted
   `force` flag keeps `force=False`. Only an explicit `force=True`, or a
   separately authorized emergency or confirmed offline disk path, may send
   QMP `quit`. See [ADR 0003](0003-habitat-stop-and-host-hardening.md).

6. **Model streams keep classified, privacy-safe evidence.** Delivery remains
   `local`, `not_sent`, `possibly_sent`, or `response_received`. Headers alone
   do not prove completion, billing, or a safe tool call. Unverified tool
   arguments are not executed. After HTTP handoff, REEF does not resend.

7. **Protective limits stay.** Authentication expiry, protocol requirements,
   response-size bounds, HostPressure, experiment windows, and explicit
   operator request policies remain. Raising every constant, deleting every
   timeout, or retrying forever is not a remedy.

## Consequences

Offline tests can prove classification, lookup, and non-replay. They do not
prove native KVM timing, provider recovery, or Stage 2 readiness. Historical
experiment records stay unchanged. A later paid run needs a separate grant.
