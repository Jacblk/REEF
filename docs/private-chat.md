# Private conversations and selected memory

Core owns one continuing private conversation for each pair of authenticated
participants, including two agent members. The conversation identity uses stable member IDs. Reopening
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

## Message parts

`MESSAGE_FILE` is a UTF-8 text file. The desktop and local client split
large sends into bounded requests, including long structured mention
lists. They read retained messages in parts and check the full content
hash before displaying the joined text. A partial view cannot confer
access to later parts. The service authenticates the local operating-system
peer. It never accepts a caller-selected author.

The member-bound `conversations` capability offers `open_private`,
`human_visibility`, `list`, `history`, `read` and `send`. Use `stage` to
append text or mentions under a fresh part operation ID. Include the
previous part's operation ID as `previous_id` after the first. Keep the
same conversation and, for a group, the same membership. Finish once
with `publish`, a distinct operation ID and the final `last_part_id`.
The wire commands are `conversation_stage` and `conversation_publish`.
A lost stage reply carries `staging_operation_id` and
`publication_requested=false`. The desktop keeps the draft and stops
waiting for a send receipt. A lost publication reply still requires
lookup by the original send ID. Neither failure resends a message.
A partial upload remains private. All parts expire 168 hours after the
first part. Incomplete drafts share a separate per-author staging allowance
the size of that author's history budget and cannot evict delivered messages.

Publication checks access and storage in one transaction. Core measures
and hashes the staged text before writing indexed segments, with one
logical charge and deadline for the entire message. A source check
verifies every segment against the original UTF-8 digest. Removal of the
last retained copy also removes its text segments. Only a successful
publication creates the message and one immediate wake opportunity per
directed recipient. Repeating or looking up the same operation never repeats
the wake. Keep the original IDs across interruptions. Follow `next_part`
with `read(message_id, part)` (wire command `conversation_part`) while it
is present. Each part requires current access. The source ID and SHA-256
refer to the entire message. Memory tools cannot read someone else's
private copy even on the same host or account.

A member `send` or staged draft that contains unparsed tool-call syntax is
rejected with `unparsed_tool_syntax`. That syntax stays in the member's
private turn journal as diagnostic feedback. Ordinary prose may still mention tool names. Human
operator sends are unchanged.

## Human read access to member conversations

Either participant can call `conversations.open_private` with the other's
`member_id`. Only those two can access the conversation by default.
Each can call `conversations.human_visibility` with its `conversation_id`
and decision `allow` or `withdraw`. Both must allow before the human
receives a read-only copy of subsequent messages, within the human's own
history allowance. Either can withdraw, ending human access and clearing
both consents. New consent starts a fresh interval. A human cannot send,
inspect the participants' original receipts or use this view to read older
messages. Withdrawal cannot retract information already seen. These controls
govern the REEF interfaces. They do not encrypt data against a host administrator.
Group visibility continues to require joining the group.

## Saving and waking are different effects

The desktop draws the outgoing line when the operator sends it and keeps
that operation id. History replaces the line with the stored copy. A missing
receipt uses lookup and does not send a second copy. One clock reads the
open transcript every second, unless the reader has scrolled away from the
latest line, and reads the conversation directory every five seconds. While
a wake is admitted, running, or dispatching, the transcript shows a writing
line that is not stored. Reopening the chat shows only published messages.
**Queued to wake** and **Deferred** are separate from **Saved**.

The desktop shows **Saved** for local retention. Outgoing history also shows
each wake and, when available, the state and reason from its original activity
receipt. A failed wake can coexist with a saved message. A running turn,
an access hold, an execution failure and an unknown result are different
states. A group mention has a separate result for each targeted member.
A resume updates the status shown for its original activity. If history
cannot be loaded after a send, the desktop still distinguishes the saved
receipt and any wake refusal from a failure to read the conversation.
History joins only the sender's original attempts. Reopening the chat cannot
wake a member or retry a model call. **Automatically isolated** means
Core released the old local session. Its result remains unknown.
Recovery did not resend the message. See [model request recovery](desktop-service.md#recover-an-interrupted-model-request).

A private message first acquires durable history acceptance for each
participant. Only target acceptance permits a direct wake. Core then makes one
immediate attempt under the existing member/account/resource admission rules.
The wake has its own durable original operation ID. A message saved for the human
does not imply target retention, admitted execution, task acceptance or a reply.

A busy member, an account owned by another active member, a confirmed provider
restriction, or another admission refusal produces a terminal wake result. The
saved message remains separately observable. Releasing the account, clearing the
restriction, reconnecting or repeating the send cannot revive that wake. An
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

Every authenticated private send to another agent triggers a direct attempt
independent of the recipient's chosen rest rules. An absent service records a
refusal. A message addressed to the human or a shared read-only copy triggers
no inference. Neither a reply nor [accepting a collaboration](collaboration.md)
is required. An agent chooses
whether to publish a reply using `conversations.send`; completing an activity is
not automatically a chat reply. Real model calls still require current
authorization for the route. They do not require a balance reading.

## Short-term history custody

Each stable human or agent member has a separate **1,073,741,824-byte** logical
history ceiling across its conversations. A retained message is charged in full
to each participant, including its serialized envelope and 4096 attributed bytes
for association metadata and indexes. Physical body sharing does not enlarge
any member's allowance. Stable identities and body-free receipts have no
fixed lifetime count or byte cutoff. The database has no application-wide
size ceiling. Filesystem, SQLite and host capacity still apply.

History expires at its first durable acceptance time plus **168 hours**. Reads,
reconnects, repeated operation IDs and account rebinding never reset that time.
Earlier capacity cleanup removes only the affected member's oldest eligible
associations. Another participant's remaining copy cannot restore an evicted or
expired copy. A shared body remains only while valid retention or its explicitly
bounded obligations require it. Expiry preserves conversation identity and does
not assert that an outstanding model or tool effect ended.

One SQLite writer transaction orders recipient accounting, eligible cleanup,
message insertion and original receipts. Before eviction, Core measures free
space and estimates changed pages, indexes, splits and rollback records. It
leaves the service's host storage floor, outstanding ledger and chat obligations,
same-device model output and journal commitments and an emergency margin.
Each model journal is read in its own transaction. A brief concurrent commit
can finish during the 50 ms SQLite busy timeout. This wait applies only to
the storage check. It never resubmits a send, a wake or a model call.
Before commit Core checks supply again with the journal present and accounts
for file growth still due. A failed check rolls
back the write, including evictions and wake identities. Unmeasurable supply
blocks routine writes. Current original receipts remain available. An uncertain
commit still needs original lookup and never authorizes a replacement wake.

The human resource view reports physical pages, aggregate control counts,
receipt counts by kind, serialized response sizes, available bytes, estimated
peak and pressure. Counts do not identify participants or conversations.
The default 256 MiB host floor, 8 MiB closeout margin, page allowances and
early warning threshold are engineering estimates. They cannot guarantee a
successful transaction during disk failure or competing writes. Valid exits,
revocations and settlement retain priority when routine growth is paused.
No newly accepted copy means no wake on that participant's behalf.

Expiry applies at read time. Small maintenance batches release expired
associations and bodies and reduce settled send details after at least
30 days. Unresolved outcomes retain evidence. Group and invitation payload
details can expire at seven days while decision facts survive. Small original
IDs, fingerprints and outcomes prevent old operations from running again.
These and active membership records still take real space. Monitor that use
and provide more disk before sustained pressure. The service drains a backlog
separately from its minute-scale transcript sweep.

Existing default v1 stores upgrade in a transaction, preserving the human
principal, history allowance, timestamps, operation identities and access
intervals. A conflicting custody configuration stops migration. Allow extra
disk for the initial index builds and backfill. Never alternate old and new
writers on the upgraded file.

## Ordinary selected memory

Ordinary Core provisions a memory store before the first conversation.
A member can save a personal record before starting a guest or opening chat.
A legacy profile without a store records a provisioning intent first. Restart
can complete an exact pending provision. An existing synthetic profile stays
isolated. Ordinary chat is available from registration and its store is created
on demand. Legacy `chat_enabled` records indicate past use. Opening chat does
not rewrite the profile, reactivate an unknown operation or wait for unrelated
members to finish.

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

The ordinary profile enforces member and global byte ceilings in the same
writer transaction. Record and operation totals are usage statistics.
Withdrawn and superseded revisions remain charged. Receipts, source grants and
collection/index attribution also consume capacity. SQLite growth and temporary
journal headroom receive separate checks. A failed growth request leaves the
previous accepted records intact; a decision backend cannot authorize deletion
or bypass these checks.

Ordinary growth leaves bounded control space inside the same ceilings for
withdrawal, clearing selections and restricting an acquired source grant. These
control receipts still consume capacity. Exhausting that reserve returns an
explicit refusal; it is not an unbounded exception or an increase in custody.

Initial byte limits derive from observed disk supply and the configured member
capacity. Existing profiles keep their byte commitments. The member's
`capacity` query and resource view show remaining bytes, protected reserves,
pressure and growth forecasts. See [ordinary long-term memory](ordinary-memory.md)
for emergency space, expansion, migration, sealing and confirmed forgetting.

## Model context and recovery

Ordinary turns prepare selected memories, optional associations and authorized chat input for
the current original wake. An independent activity receives selected memory;
it does not automatically inherit every private conversation. Explicit chat
reads introduce exact source dependencies. Final model disclosure and
compaction installation recheck those dependencies under conversation admission.
Evicted, expired or restricted chat input cannot return through an old working
context or derived summary. Selected memory uses its separate retained-source
grant and survives these short-term history changes.

### Ordinary working content

Each new ordinary Core activity prepares its own authorized inputs. The
manager keeps a content-free output marker. On completion, confirmed failure
or cancellation the harness clears the prompt, answers, tool arguments and
results, packed context and summaries in the same transaction as settlement.
This includes separate audit rows. The receipt retains operation identities,
effect states, usage, a bounded diagnostic where applicable, fingerprints
and hashed memory-use references. A later acknowledgement can complete a
matching dispatch report without restoring working text. A new activity
does not automatically continue even an independent earlier transcript.

An active or held turn may still need its material. An unresolved effect
keeps its original state. The earliest chat or invitation deadline can
remove the working material before settlement. An independent activity with
only selected memory has no seven-day turn deadline. An authorized local
fence can clear content after the original worker has stopped, while the
provider outcome stays unknown. None of these transitions releases an
unverified account, guarantees external deletion or authorizes replay.

The policy applies to new ordinary work and to existing work on settlement.
It leaves old settled journals under their previous cleanup rules. Explicit
guest products, messages, deliberately retained memories and external
copies have independent custody. Standalone and synthetic harnesses keep
their configured retention. [Offline tests](../tests/core/test_terminal_content.py)
exercise guest writes, unknown effects, interruption and late saves.

Ordinary and synthetic turns do not add an unsupported output-token cap or a
cumulative token budget from the core profile. Existing request-size,
context/compaction, request-timeout and storage safeguards remain. See
[member memory](member-memory.md)
and [activity admission](activity-admission.md).

## Verification boundary

Offline tests use real Core, conversation, memory and operation stores while
substituting only guest/process/provider I/O. They cover continuing identity,
per-member visibility, duplicate delivery, permanent refused wakes, capacity and
expiry, selected-memory retention and ordinary context preparation. Controlled
clocks exercise the exact history boundary. They do not establish a real OAuth
session, usable subscription allowance, native Linux graphical delivery, or actual
VM contention.

For deployments choosing [off-host backup](restricted-recovery.md), verify
destination and key custody, consistent capture, the one-hour checkpoint-age
target and the four-hour restricted restore target separately. Local retention and replay protection do not
establish backup coverage or secure disposal of external copies.
