# REEF | D02/H8 | Per-connection context and live inference retries

Michael accepted discussion items 25 and 26 on 2026-12-14 (Asia/Shanghai)
and specified the retry sequence and the possibility of duplicate charges.
The review used [main at 3db94fe](https://github.com/Jacblk/REEF/tree/3db94feafc70e5d3c8a5bd8ae034d47580878a1c)
and [design at 8d14ae9](https://github.com/Jacblk/REEF/tree/8d14ae9c7f807d574284de902ce2812672b2e572).

## D02-009 / B126. Keep context windows with the selected connection

Use the same model-name rules at registration, policy selection, manual
override, validation and restart. Preserve supported names containing a
slash. Remove the two historical 129-entry limits. Check candidate policies
through the startup reader before replacing current choices. Provide an
offline path for recoverable old configurations under
[D09/H8](D09_Core_Control_Storage_H8.md).

A connection identifies its provider, endpoint, authentication mode and
model. Two connections can name the same model and have different usable
windows. Refresh each independently. A failure leaves the last verified
choice on that connection intact. Without one, allow a human to supply a
window explicitly or leave it unset. Never copy another endpoint's window
or contact another provider to fill a gap. Preserve ambiguous legacy
values for inspection without applying them to any of the possible routes.
Keep the policy used for an active turn stable.

## D02-010 / B127. Cancel, decide and back off

For local, subscription and API connections, configure the first-response
wait, idle timeout, optional total time and request and response byte
budgets independently. Progress can extend a stream within the total.
Keep human interruption, host protection and applicable provider limits.
A local connection has no provider allowance to exhaust. Laya retains
its separate decision request budget under B47.

When a timeout condition is reached, stop the local request and close
the transport. Then check whether another attempt is justified. Use
bounded exponential backoff for a temporary failure before transmission
or an explicit temporary refusal. An already sent request may also be
retried a limited number of times **only for pure inference with no
output**. Michael accepts possible duplicate charges if the provider
continues inference after the client closes. A closed socket does not
confirm provider cancellation. Preserve that uncertainty in the evidence.

Only the live request may use this exception. Retain the same member,
turn, dispatch, payload and connection. Check current authorization,
disclosure, interruption, resource admission and applicable allowance
again before sending. Any total deadline spans attempts and waits.
An ordinary step and a summary can both be pure inference. A client-side
tool description permits a model to propose a call. It never authorizes
the harness to repeat tool execution.

Stop after partial output, including an incomplete tool call. Do not
retry a human interruption, revoked permission, provider restriction,
expired subscription, exhausted allowance, malformed request or budget
violation. Credential renewal still follows its own rules. Do not switch
providers, replay a tool or use a restart to repeat an uncertain dispatch.
After exhaustion, keep unresolved work available by original lookup.
A confirmed refusal retains the existing suspension or recovery path.

## Verification and implementation choices

Exercise same-name endpoints, unavailable metadata, slash-qualified names,
large policy sets and legacy recovery. Check a slow progressing stream,
a stalled response without output, a partial tool call, cancellation
during backoff, a stopped grant, an exhausted retry budget, a summary and
restart after an uncertain attempt. Keep credentials out of receipts.
Retain [D02/H7](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H7.md)
for storage commitments and the member's own planning.

Concrete waits, retry counts, byte defaults, progress detection and the
choice of temporary HTTP statuses are engineering settings. They do not
establish a universal provider limit, a guarantee of remote cancellation
or any amount actually billed.
