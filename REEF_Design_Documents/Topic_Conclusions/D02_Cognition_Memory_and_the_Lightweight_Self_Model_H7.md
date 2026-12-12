# REEF | D02/H7 | Member planning and Brain journal storage

**2026-12-12 (Asia/Shanghai).** Michael accepted the joint proposal for
items 03, 06 and 28 with one change. In his words, 「第2条让成员自己想办法或负责，其他采纳」.
The second point concerned arranging space for the next model response,
tool result and related recovery material.

## 1. Confirmed decisions

### D02-007 / B108. Use available storage and honor commitments

Remove the fixed cumulative limits on the shared execution journal (03),
the Brain management store (06) and a single turn's journal (28). Apply
the same rules to every model connection. Enabling ordinary conversations
must not by itself restrict unrelated members to one or two simultaneous
activities. An idle or safely paused member releases any unnecessary
allowance. Check available storage and existing obligations again before
continuing.

When capacity is insufficient, pause new work first. Protect settlement of
dispatched actions, interruption, permission replies and recovery under
[B106 and B107](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H6.md).
A pause is safe to the extent that work is known to have stopped. An
unconfirmed effect retains its original identity and required evidence.
No one may repeat it to manufacture an answer.

### D02-008 / B109. Members plan their own next steps

Each member decides how to fit its work in available space. It can choose
smaller outputs, divide a task, save work inside its Habitat or wait.
The decision imposes no particular strategy or advance declaration.
Core can report observed headroom. It does not plan or promise space for
the member's next step. An observation may change before a write.

Core remains responsible for the integrity of the journals it controls.
It checks known writes, protects outstanding commitments and records
uncertainty if a result cannot be confirmed. Members need no access to
other members' records or to the host filesystem to make their choices.
This decision grants no new deletion rights or authority to switch a
member to another provider.

## 2. Scope and evidence

At [main 3db7f82](https://github.com/Jacblk/REEF/commit/3db7f82d7f0a8433f55b108a4f378bdfc88d2943),
the [execution journal](https://github.com/Jacblk/REEF/blob/3db7f82d7f0a8433f55b108a4f378bdfc88d2943/reef/brains/_impl/harness.py#L748-L765)
charged an unfinished ordinary turn its entire default 128 MiB against
256 MiB, even with no chat input. A separate
[management check](https://github.com/Jacblk/REEF/blob/3db7f82d7f0a8433f55b108a4f378bdfc88d2943/reef/brains/_impl/manager.py#L346-L364)
applied a shared 16 MiB budget to retention-scoped submissions. The
[per-turn calculation](https://github.com/Jacblk/REEF/blob/3db7f82d7f0a8433f55b108a4f378bdfc88d2943/reef/brains/_impl/harness.py#L292-L299)
left 59.875 MiB for existing evidence and the immediate increment under
Core defaults. Those figures identify the engineering choices under review.

Conversation deadlines, invitations, member-selected memory, protected
audit evidence and QEMU files keep their own rules. B103 concerns only
the resource ledger. Provider authorization, transport and context
constraints remain independent. Storage is finite. Nothing here guarantees
a write on a full device or uninterrupted service.

Verify independent work on different model routes while one member is
paused, resumption after storage recovers, expiry of historical segments,
and inspection after reopening without repeating a tool. Journal layout,
storage estimates, the resource view and old checkpoint handling are
implementation choices. This decision neither deploys a service nor
certifies a particular concurrency level.
