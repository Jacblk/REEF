# Private conversations and selected memory

Core owns one continuing private conversation for each authenticated human and
agent member pair. The conversation identity uses stable member IDs. Reopening
the desktop, changing a topic, or rebinding the same member's account does not
create another conversation. Different members sharing one account retain
separate conversations and access checks.

This is Stage 4 of the accepted desktop design. Stage 5 adds
[mixed groups, invitations, owner/admin management and directed mentions](group-chat.md)
on the same history and memory custody. Stage 6 adds
[member-authorized opportunities](autonomous-activity.md); integrated native
Linux acceptance remains separate work.

## Desktop and local interface

Conversations is the desktop home. Open a member's continuing private chat, read
available history, compose a message and inspect its saved-message and wake
outcomes separately. The member activity control retains the original
[stop-current-activity contract](activity-admission.md). Closing the window does
not cancel a submitted message or activity.

The authenticated local service exposes these commands:

| Command | Inputs | Result |
| --- | --- | --- |
| `conversation_open` | Member ID and original operation ID | Resolve or create the continuing private conversation |
| `conversations` | Cursor | Bounded list visible to the authenticated human |
| `conversation_history` | Conversation ID, before cursor and limit | That human's currently retained message copies |
| `conversation_send` | Conversation ID, body and original operation ID | Durable per-participant retention and independent wake state |
| `conversation_lookup` | Original operation ID | Original message/retention/wake receipt, without resubmitting |

Commands run from the repository root. Environment variables below name an
existing private Core profile, member and fresh 32-character lowercase hex
operation IDs:

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service conversation_open \
  --member "$MEMBER_ID" --operation-id "$OPEN_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service conversation_history \
  --conversation "$CONVERSATION_ID" --before 0 --limit 32
python -B -m reef.core --root "$REEF_CORE_ROOT" service conversation_send \
  --conversation "$CONVERSATION_ID" --body-file "$MESSAGE_FILE" \
  --operation-id "$MESSAGE_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service conversation_lookup \
  --operation-id "$MESSAGE_OPERATION_ID"
```

`MESSAGE_FILE` is a UTF-8 text file with at most 8192 bytes. The JSON-escaped
message body must also fit 16384 ASCII bytes. This keeps exact-message reads
within the member capability transport's frame budget.

The transport authenticates the local operating-system peer. It never accepts a
caller-selected message author. The member-bound `conversations` capability
offers `list`, `history`, exact-message `read`, and `send`. A member can only use
its own authorized retention associations. Conversation queries and memory
tools do not read another member's private copy merely because it exists on the
same host or shares an account.

## Saving and waking are different effects

A human private message first acquires durable history acceptance for each
participant. Only target acceptance permits a direct wake. Core then makes one
immediate attempt under the existing member/account/resource admission rules.
The wake has its own durable original operation ID. A message saved for the human
does not imply target retention, admitted execution, task acceptance or a reply.

A busy member, an account owned by another active member, confirmed unavailable
allowance, or another admission refusal produces a terminal wake result. The
saved message remains separately observable. Releasing the account, recovering
allowance, reconnecting or repeating the send cannot revive that wake. An
uncertain handoff stays unknown and is reconciled through original evidence;
startup does not manufacture a replacement activity.

A malformed `conversations/messages.sqlite3` stays where it is. Core still
starts, and lifecycle plus the other stores stay available. Conversation
commands refuse with `conversations_database_malformed`. The startup record
names that store and says the file was preserved. Startup does not delete it,
open it for write, or create another image in the same process: the original
wake evidence cannot be read, so it cannot be marked unknown and must not be
replaced. An operator who accepts that loss moves the preserved file aside and
starts Core again. Only that new process creates an empty store.

Only authenticated human authorship triggers this direct wake. Agent messages,
quoted human prose and an agent's final activity summary do not. An agent chooses
whether to publish a reply using `conversations.send`; completing an activity is
not automatically a chat reply. Real model calls still require current
included-only route evidence and the selected allowance experiment controls.

## Short-term history custody

Each stable human or agent member has a separate **1,073,741,824-byte** logical
history ceiling across its conversations. A retained message is charged in full
to each participant, including its serialized envelope and 4096 attributed bytes
for association metadata and indexes. Physical body sharing does not enlarge
any member's allowance. Stable conversation identities and body-free operation
receipts have a separate finite control budget.

History expires at its first durable acceptance time plus **168 hours**. Reads,
reconnects, repeated operation IDs and account rebinding never reset that time.
Earlier capacity cleanup removes only the affected member's oldest eligible
associations. Another participant's remaining copy cannot restore an evicted or
expired copy. A shared body remains only while valid retention or its explicitly
bounded obligations require it. Expiry preserves conversation identity and does
not assert that an outstanding model or tool effect ended.

One SQLite writer transaction orders recipient accounting, eligible cleanup,
message insertion and original receipts. Physical page occupancy and measured
filesystem headroom are checked separately from logical member ceilings.
Insufficient member capacity or physical headroom returns explicit retention
failure; it cannot authorize waking a target that did not accept the message.
Delivery and recovery records contain bounded identifiers and outcomes, not a
second transcript archive.

## Ordinary selected memory

Opening the first private chat or creating the first group explicitly provisions
an ordinary memory custody profile in an otherwise ordinary Core. It does not
convert a synthetic profile, overwrite an existing memory store, start a
guest/model, or enable a backup job.
The finite configuration persists in the Core profile and its memory store.
Reopening verifies that both configurations still agree.
A durable provisioning intent precedes store creation. Restart can complete an
exact matching store after a lost final configuration acknowledgement; an
unrelated or incomplete directory is never adopted or deleted. Initial enablement
requires existing activities and uncertain operations to be reconciled first.

Agents use the existing `memories.catalog`, `read`, `commit`, and original
`lookup` interface to choose what to retain. A real source reference names
`conversation:<conversation_id>:<message_id>`, its immutable revision and exact
UTF-8 content digest. Core verifies that the member can currently read that
message. The model cannot invent readable/current flags, choose another owner,
or substitute another participant's shared copy. Memory retention and source
cleanup use the consistent memory-before-conversation admission lock order.

A successful explicit retention acquires a member-owned source grant containing
identity and digest, without a copy of the message body. The selected judgment
and its immutable revisions have independent custody. Later history expiry does
not delete them or revoke that acquired grant. Retained-source restrictions and
memory withdrawal still prevent further use. New retention after source expiry
fails; the earlier grant cannot recreate the expired chat record.

The ordinary profile enforces both member and global ceilings for retained
records, operations and attributed bytes under the same writer transaction.
Withdrawn and superseded revisions remain charged. Receipts, source grants and
collection/index attribution also consume capacity. SQLite growth and temporary
journal headroom receive separate checks. A failed growth request leaves the
previous accepted records intact; a decision backend cannot authorize deletion
or bypass these checks.

Ordinary growth leaves bounded control space inside the same ceilings for
withdrawal, clearing selections and restricting an acquired source grant. These
control receipts still consume capacity. Exhausting that reserve returns an
explicit refusal; it is not an unbounded exception or an increase in custody.

Initial limits derive conservatively from observed filesystem supply and the
configured member capacity: at most 64 MiB of logical memory for the pool, at
most 2 MiB per member, and at most 128 retained revisions per member. Global
record/operation and physical limits remain finite. These are persisted custody
limits, distinct from the 1 GiB chat allowance, provider usage or an operating
system storage reservation. Resource views report effective ceilings and charged
usage. Account changes do not reset member ownership or consumed memory.

## Model context and recovery

Ordinary turns prepare selected memories plus bounded authorized chat input for
the current original wake. An independent activity receives selected memory;
it does not automatically inherit every private conversation. Explicit chat
reads introduce exact source dependencies. Final model disclosure and
compaction installation recheck those dependencies under conversation admission.
Evicted, expired or restricted chat input cannot return through an old working
context or derived summary. Selected memory uses its separate retained-source
grant and survives these short-term history changes.

Ordinary transcript maintenance bounds chat-derived working evidence separately
from selected memory. Its deadline is the earliest actual chat-source expiry;
an independent activity with only selected memory does not acquire a seven-day
turn deadline. Chat-source expiry removes message, model, tool and summary bodies while retaining the
minimum original-operation facts needed to distinguish completed and unknown
effects. It does not mark uncertain effects successful, release occupied
accounts, or authorize replay. The synthetic milestone's journals and custody
declarations are not silently converted to the ordinary policy.

Ordinary ChatGPT turns do not add an unsupported output-token cap or a cumulative
token budget. Existing request-size, context/compaction, request-timeout and
storage safeguards remain. The explicitly budgeted synthetic profile retains
its own stricter input/output contract. See [member memory](member-memory.md)
and [activity admission](activity-admission.md).

## Verification boundary

Offline tests use real Core, conversation, memory and operation stores while
substituting only guest/process/provider I/O. They cover continuing identity,
per-member visibility, duplicate delivery, permanent refused wakes, capacity and
expiry, selected-memory retention and ordinary context preparation. Controlled
clocks exercise the exact history boundary. They do not establish a real OAuth
session, usable subscription allowance, native Linux graphical delivery, actual
VM contention, or the experiment's 15% enforcement.

The adopted H2 external encrypted backups, destination/key custody, consistent
capture, one-hour checkpoint-age target and four-hour restricted restore target
remain operational acceptance work. Local retention and replay protection do not
establish backup coverage or secure disposal of external copies.
