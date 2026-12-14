# REEF | D02/H9 | Members decide when to divide a turn

Michael decided discussion item 27 on 2026-12-14 (Asia/Shanghai).
The review used [main at b137984](https://github.com/Jacblk/REEF/tree/b13798485d2ba2b8368909f9cb1a5a2af54feaef)
and [design at b01489d](https://github.com/Jacblk/REEF/tree/b01489d6d5c53f9753eb303bfa796dcd7f0cdf56).

## D02-011 / B128. Remove the per-turn tool count ceiling

Core must let the member choose whether to continue, divide the work or
finish. The number of tool calls already made is never by itself a reason
to stop a new member turn. This applies to calls in one reply and across
successive replies, on every member model connection, including local
models and those reached through FreeHand. No mandatory pause, progress
report or request for more calls replaces the old ceiling.

Keep the cumulative count and the outcome of each dispatch. Recheck
authority, current resource admission and any applicable provider
conditions before continuing. A real stop, unavailable storage or loss
of authorization still matters. Recovery checks the original operation
before continuing at a queued call. It cannot replay a dispatched tool,
replenish an allowance or change the member's model. The limited pure
inference retry in [D02/H8](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H8.md)
never applies to a tool.

## Upgrade and verification

The old default of 32 calls and the provisioning range were implementation
choices. Apply the new policy to new Core turns even on an older profile.
Keep the established connection identity and the policy already recorded
for an existing turn. An earlier terminal failure stays terminal.
An independent operator embedding can still supply its own explicit
budget. It cannot impose a count on a new Core member turn.

Verify that a single batch can cross 32, a refusal just before the next
dispatch holds the original work, and an authorized resume performs only
the remaining calls. Check an older profile, original operation lookup and
the independent resource limits from [D02/H7](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H7.md).

## Alternatives and open questions

The member can plan a sequence of commands, run a script or check progress
inside QEMU. A count of tool dispatches cannot estimate the work a command
will do. There is no pending decision on the number of calls. The exact
retention cost of a long turn depends on its tools and output.

## Conflicts and coordination

No conflict with confirmed decisions was identified. D06 keeps the
original operation. D09 can deny admission on current evidence. Neither
needs a fixed count of tools to enforce those rules.

## Rejected options

Do not keep 32 as a mandatory checkpoint or require permission to cross
that count. Doing so would transfer the choice of when to divide a turn
from the member to Core. A standalone host operator's file tools are
outside this decision.
