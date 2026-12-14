# REEF | D09/H9 | Decision service availability at startup

Michael adopted the proposal for discussion item 30 on 2026-12-14
(Asia/Shanghai). The review used [main at b137984](https://github.com/Jacblk/REEF/tree/b13798485d2ba2b8368909f9cb1a5a2af54feaef)
and [design at b01489d](https://github.com/Jacblk/REEF/tree/b01489d6d5c53f9753eb303bfa796dcd7f0cdf56).

## B130. Distinguish refusal before admission from a judgment

Keep one active inference for the current optional local Laya deployment.
Measure the target host under representative load before changing
concurrency or input budgets. Expose readiness and occupancy separately.
A loaded model can still be busy after a caller timed out. Retain the
slot until computation actually ends. Reject excessive inputs explicitly.

For each eligible interrupted activity, seek at most one effective
judgment per Core service startup. Only an explicit busy refusal proving
that the exact request did not enter inference permits another question.

1. Wait for availability within a finite interval, outside the service
   lock. Health probes carry no activity data.
2. Read the original evidence again. Check the member, ownership, grant,
   brain, outstanding effects, host conditions and stop state. Abandon a
   stale or ineligible request.
3. Ask once more, with a fresh request identity and the same authorized
   decision. If it is refused again, stop asking. Recheck the evidence at
   submission. Only an explicit selection of `resume` may continue the
   original activity.

An answer, abstention, accepted timeout, ambiguous failure or unavailable
service cannot cause another automatic question. Preserve unresolved
custody. Routine polls and snapshot reads never retry a decision. No
model or tool effect is replayed. The response to a human stop must not
wait for this procedure. B47 and B64 and the separate fallback rules in
[D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) stand.

## Deployment and verification

The reviewed service's 1,024 total tokens, 256 question tokens, HTTP
connection count and timeout are deployment choices. A shared waiting
window protects startup from a separate long queue for each member.
None of these budgets limit member models, including FreeHand routes.
The [earlier model comparison](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)
does not establish throughput on a new host.

Test a forward that outlives its deadline, a bound refusal followed by
idle service, another refusal, human intervention while waiting, and a
mismatched or unbound reply. A fixture verifies the decision protocol.
Real model capacity and quality require separate measurement.

## Alternatives and open questions

A short wait can recover from contention without queuing a second
inference. Keep the deployment configurable. The useful input budget,
memory headroom and sustainable throughput on the target host remain
open measurement questions.

## Conflicts and coordination

No conflict with confirmed decisions was identified. D02 and D06 retain
the original turn and dispatch evidence. A refused request never entered
inference. The single effective judgment rule still applies.

## Rejected options

Do not retry an unbound error or a timeout after admission. Either can
hide an effective judgment. Do not treat a loaded model as an idle one
or silently reduce the input to force a selection. Neither provides a
sound basis for allocating resources.
