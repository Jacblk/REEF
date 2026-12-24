# Ordinary long-term memory

This is the implemented scope of [item 14](adr/0001-member-controlled-memory.md).
The [research note](long-term-memory-research.md) describes the earlier baseline.
Synthetic profiles keep their separate fixture limits.

## Member actions

An ordinary Core provisions the store separately from chat. Each registered
member starts with an empty collection. A member can use the `memories`
capability without opening a conversation, running a guest or changing models.
The session supplies the member identity. A read uses the current authority.
A mutation also needs an original operation ID and a current generation.

A member who enjoyed building a program can keep the experience and a
tentative interpretation together. This example uses a fresh collection.

```json
{
  "version": 1,
  "action": "commit",
  "operation_id": "310e8c0036154cfa838e33047bdc75c1",
  "arguments": {
    "expected_head": 0,
    "records": [
      {
        "record_id": "aba25a756c5148c393a8762fc6ae225c",
        "event_id": "1982bed5f0ac4661ba673fa949054a5a",
        "kind": "experience",
        "body": "I fixed a bug by writing a small test.",
        "topics": ["programming", "testing"]
      },
      {
        "record_id": "737ea14d19b14cf294631355594d4a04",
        "event_id": "1982bed5f0ac4661ba673fa949054a5a",
        "kind": "judgment",
        "body": "I may enjoy programming.",
        "topics": ["programming"]
      }
    ]
  }
}
```

The transaction accepts the group together or refuses it together. Subsequent
writes can revise each record independently. The existing single `record`
form supports adoption and initial use. Members can save an `experience`,
`observation`, `feeling`, `wish`, `reflection` or `self_description` as
well as the views and practice records below. Only a self-description
can be the current identity.

A member can keep one continuity note as a `working_index`. The body is at
most 1,024 UTF-8 bytes. `influence.focus` is required and at most 256 bytes.
Optional `next_step` is also at most 256 bytes. `dropped_assumptions` holds
up to eight notes of 256 bytes each. `pointers` names one to eight exact
revisions the index depends on. A working index cannot carry topics.
`adopt: true` selects that revision for optional initial use and replaces
any earlier working-index selector. A later explicit `selection` can drop
or require it. Sealing or forgetting a pointer withholds the index.
Personal records may omit `source`. Supplying a conversation reference invokes
the [chat source checks](private-chat.md#ordinary-selected-memory).

For a lost reply, use the original operation lookup. An unknown result
does not justify a replacement operation. A confirmed refusal leaves the
prior head intact. Check the current head and available capacity before
choosing whether to retry.

## Influence on later choices

Members supply topics on revisions they want associated with future tasks.
`recall` takes one `topic` or up to 16 `topics` and returns exact references.
The result includes the minimum number of distinct events and the number
whose independence remains uncertain. A record without an event ID uses its
record ID. Editing a readable record inherits its event and possible-repeat
link if the event ID is omitted. An explicit event ID corrects the association.
Recall uses the newest eligible association per matching record. To describe
a separate occasion, create a new record with a distinct event ID. Linked
parts of one event count once. A `possible_repeat_of` link joins two eligible
events for the lower bound.
For each matching topic with n distinct events, its ranking contribution
is 1 + (1 − 1/n). Ties favor recently inserted matching revisions.
Only authorized matches count. The result limit bounds returned references.
The full candidate set is checked in batches. Reads never add event weight.

An ordinary member can correct a shared identifier without rewriting a
record. Save an `event_assignment` with a new record ID, an exact
`influence.target`, the intended `event_id` and a short explanation in
`body`. Optionally set `possible_repeat_of`. Reuse another event ID to link
the accounts, or assign a new ID to separate them. The latest eligible
assignment takes precedence for that record ID even if a later import
repeats the original label. Eligibility includes the exact target and
any other dependencies. Sealing or withdrawing the correction removes its
influence. Reading a revision still returns the original label. For
practice choices, edit the choice itself so trial accounting can check it.

To keep a deliberate recall, save a `recollection` under a separate record
ID with `influence.target` naming the exact revision. Use a new record ID
for each occasion. Plain reads, topic matches and automatic reminders create
no entry. Neither assignments nor recollections accept topics. Add
`history_limit` (1–32) to `read` for the eligible note count, recent
references and timestamps in reverse commit order, and the effective
assignment. Edits to one note count once for this target. The history
contains no note text. Read each exact reference separately when needed.
A changed head, source grant or inaccessible dependency invalidates a
previous history result before another disclosure. Admission checks
the count as well as the displayed references, including when an older
note lies outside the requested window. Recounts after forgetting
exclude inaccessible notes. They can still occupy space.

An activity uses at most 16 normalized cues from the first 2,048 characters
of its objective, including adjacent Chinese character pairs. A directed
private message or group mention uses its currently readable trigger
instead. Up to four
matching references can join the member's explicit selections as optional
context. Those automatic matches enter the request as compact cues: exact
`record_id`, `revision`, `kind`, current standing when the record is a view,
matching topics, a practice summary when applicable, and a bounded preview.
The preview is the member's `influence.cue` when present, otherwise the
first 256 UTF-8 bytes of the body. Exact language, source, standing and
disclosure dependencies stay bound to every cue. The member retrieves the
full body later through `memories.read`. Explicit pinned selections keep
their existing full-text or member-chosen cue presentation.

Prepared context keeps a stable prefix order: current self-description,
current working index, other explicit selections, automatic recall cues,
then conversation excerpts and the current trigger. On a startup or
autonomous wake, those excerpts also carry `continuity` `Self` or `Other`.
Exact language, source checks and availability travel through the usual final disclosure checks.
The member can use the example to decide whether to try another programming
project. Core makes no automatic adoption, behavior change or causal claim
about the member's judgment.

### How a member changes a view

A member can retain a `judgment`, `preference`, `habit`, `interest`, `value`,
`goal` or `explanation`. The default standing is `considering`. Use
`adopt: true` on a single save or supply up to 16 `views` in a later
`commit`. Each decision names an exact `reference` and its new `standing`.
Only an adopted view can become `historical`. The member may later adopt
it again. Several conflicting views may stay adopted. Reading, recalling,
pinning and saving newer versions leave earlier standings intact.
These decisions never replace the current self-description.

The next example starts with a fresh member session. The caller supplies a
member-bound `session`. Each call uses a fresh operation ID for a new intent.
In an application, keep the ID and arguments before dispatch so the same
operation can be checked after a lost reply.

```python
from uuid import uuid4


def commit(head, **fields):
    result = session.execute("memories", {
        "version": 1, "action": "commit", "operation_id": uuid4().hex,
        "arguments": {"expected_head": head, **fields}})
    assert result["status"] == "known", result
    return result["result"]


def save(head, kind, text, **fields):
    return commit(head, record={"record_id": uuid4().hex, "kind": kind,
                                "body": text, **fields})["record"]


event = uuid4().hex
save(0, "experience", "A handoff was late.", event_id=event)
save(1, "feeling", "I felt disappointed.", event_id=event)
old = save(2, "judgment", "I would decline another project.",
           event_id=event, topics=["delivery"])
commit(3, views=[{"reference": old, "standing": "adopted"}])
new = save(4, "preference", "I prefer a fallback agreement.",
           topics=["delivery"])
decision = commit(5, record={
    "record_id": uuid4().hex, "kind": "relationship",
    "body": "I am willing to try again.",
    "influence": {"earlier": old, "later": new, "relation": "replacement"}},
    views=[{"reference": old, "standing": "historical"},
           {"reference": new, "standing": "adopted"}])
save(6, "explanation", "Perhaps I appreciated the early warning.",
     influence={"target": decision["changes"][1], "origin": "member",
                "certainty": "possible"})
```

A `relationship` connects two views. The supported relations are
`correction`, `supplement`, `coexistence`, `replacement`, `qualification`
and `uncertainty`. Describe the intended meaning or qualification in the
body. A replacement requires the earlier view to be historical and the
later one adopted after the transaction. The other links leave standing
decisions to the member. An ordinary shared event can link accounts
without any of these claims. Use `depends_on` for material that cannot
be used accurately or privately on its own.

A decision returns an ordered `changes` list of exact revisions. Core
records the time, head, target and standing in each protected change.
A member may add `reason: {"body": "I appreciated the warning.", "certainty": "likely"}`
to an individual decision. The separate reason has timing `at_change`
and origin `member`. The receipt supplies its reference in `reasons`.
The change remains meaningful on its own if the reason is sealed.

An explanation added later has timing `retrospective`. Its origin is
`member`, `model` or `program` and its certainty is `unknown`, `possible`,
`likely` or `certain`. The origin is the member's attribution. Explicit
endorsement leaves the original attribution intact. Core creates no
explanation on its own, invokes no analysis model and requires no proof
of personal motivation. The member can retain an explanation as a
hypothesis without making it their own.

### Learning from actual choices

Continue the example with two routines. The member reports one choice
and starts a trial for subsequent solo work.

```python
plan = save(7, "habit", "Make an outline first.", topics=["writing"])
free = save(8, "habit", "Start writing immediately.", topics=["writing"])
commit(9, views=[{"reference": plan, "standing": "adopted"}])
save(10, "choice", "I chose to skip the outline today.", event_id=uuid4().hex,
     influence={"target": plan, "outcome": "departed", "alternative": free,
                "situation": ["solo"]})
trial = save(11, "trial", "Try free writing on seven solo practice days.",
             topics=["writing"], influence={"target": plan, "alternative": free,
                 "scope": ["solo"], "measure": "days", "limit": 7,
                 "utc_offset_minutes": 480})
```

- A `choice` targets an exact habit or preference and needs an `event_id`.
  Use `followed` or `departed` for a deliberate choice. A departure can
  also name the `alternative` followed. `blocked` and `unknown` add no weight.
  No choice is inferred from rest, guest uptime or failed operations.
- Use `influence.scope` on routines to require all listed topic cues for
  associative recall. Use `situation` on choices to limit their effect to
  matching tasks. A scoped routine requires a matching situation on a choice.
  An explicit pin requests initial use independently of topic matching.
- Only available, distinct events count. A possible repeat adds no
  automatic weight. Conflicting directions for one event add none.
  A routine with `learning: "confirm"` in its influence fields counts
  only choices marked `confirmed: true`.
- The default adjustment to topic ranking is (F − D) / (1 + F + D),
  where F counts eligible choices to follow the routine and D counts
  departures. This bounded heuristic affects accessibility. The member
  determines importance and whether to follow a routine on this occasion.
  Exact `read` returns totals for the routine. An automatic model reminder
  includes only counts matching its activity.

### Trying a new routine

A `trial` names the existing routine in `target` and may specify an
`alternative` and a `scope`. In a matching situation Core links real
choices involving these routines to the active trial. If an alternative
is specified, only attempts at that alternative advance practice.
The default `policy` is `hold`. Practice within the trial leaves both
associations steady. `evolve` allows ordinary learning. Hold takes
precedence in overlapping trials. A choice can link up to 16 active
trials. When that cannot be represented, the transaction is rejected.

| Measure | What to supply | What advances it |
| --- | --- | --- |
| `calendar` | Absolute Unix deadline in nanoseconds as `limit` | Wall time, including rest |
| `active_ns` | Duration in nanoseconds as `limit` | Union of qualifying practice intervals |
| `days` | Day count as `limit`, optional fixed `utc_offset_minutes` | Distinct local practice dates, UTC by default |
| `attempts` | Attempt count as `limit` | Distinct matching event IDs |
| `event` | A short `event` name | A matching member report |
| `open` | No limit | An explicit end |

For timed practice, submit `started_ns` with the choice when the
practice ends. Core uses its recording time as the end, clips the start
to trial onset and merges overlaps. A choice without a start can count
as an attempt or practice day and contributes no duration. A calendar
month is represented by a member-chosen deadline.

Read the trial's exact reference for `guidance.trial`. To extend a live
trial, save a `trial_update` with `influence` containing `target` set to
the trial reference, `action: "extend"` and a larger `limit`. An
`action: "event"` update requires the exact event name. Use
`action: "end"` to stop early. Separate a trial adjustment from a choice
in that trial. Once a recorded update or practice ends a trial, an
independent completion marker prevents a hidden or removed attempt from
restarting it. Ending a trial never adopts the new routine.

### Recall, disclosure and access changes

Each record may name up to 16 exact earlier revisions in
`influence.depends_on`. The links for relationships, changes, explanations,
trials, choices and working-index pointers also require their targets. Core checks dependencies
transitively. Sealing, withdrawal, loss of a required key, revoked source
use and forgetting withhold dependent text and its contributions. An
independent outcome can share the event without a dependency. A seal that
would leave a dependent pin in place requires the member to detach that
pin. Forgetting review binds the affected references and shows up to 16
readable dependents. Confirmed detachment covers affected pins. Withheld
derivatives remain charged until separately removed.

Automatic recall uses `perspectives: true` to make room for distinct
standings and kinds before filling remaining slots by rank. This cannot
recognize every disagreement in prose. A member can supply an optional
`influence.cue` up to 256 UTF-8 bytes on a view or account. When tools
and working context leave insufficient space, Core can substitute that
cue for optional detail. Required records stay verbatim unless the member
explicitly selected that exact revision's cue. An unavailable
latest decision cannot reinstate a previous one. The request and later
working context bind the standing and practice information to a fresh
projection. A stale reminder cannot be reused as the member's present view.

The [store tests](../tests/memories/test_influence.py) cover decisions,
supported practice clocks, withdrawal, sealing, forgetting, replay and
migration. The [Core tests](../tests/core/test_ordinary_chat_memory.py)
exercise the member tool through an offline model and inspect later
requests in solo and team situations. These tests establish what context
reaches a decision. They cannot establish why a member acted.

## Choosing what a wake requires

An ordinary `selection` can use the following exact entry. The revision must
already have a nonempty member-supplied `influence.cue`. Omitting
`presentation` requests the normal record. Reading the exact revision
separately still requires current authority.

```json
{
  "mode": "exact",
  "record_id": "1982bed5f0ac4661ba673fa949054a5a",
  "revision": "a40857881c5992868db27c813bb5168a6d0244dc644dd527f8bf69f854feec4c",
  "presentation": "cue",
  "requirement": "optional",
  "require_on": ["private", "mention"]
}
```

`require_on` tightens an optional entry, including a `current` selector,
for one or more sources. Choose `manual`, `startup`, `private`, `mention`,
`timer`, `message` (an autonomous group opportunity), `invitation` or
`resource`. A combined startup and scheduled turn must satisfy both.
The original projection records these sources independently of model text.
A resumed legacy turn without source evidence must satisfy every conditional
entry. Make the entry `required` and omit `require_on` to require it always.
A missing required revision or insufficient room holds the original
activity before inference. These options confer no exception during an
outage, grant no extra access and cannot authorize a new attempt.

## Capacity and expansion

Ordinary profiles have no cumulative revision or operation limits. A fresh
pool starts at one 128th of available filesystem bytes. New Core profiles
divide that initial pool into eight shares, or fewer when an explicit
enrollment ceiling is lower. This sets the initial per-member byte budget.
It imposes no limit on the number of identities. Changing enrollment later
leaves the saved memory budgets intact. A legacy profile keeps its existing
byte ceilings.
Reads and receipt replay leave a v3 store untouched. The first accepted
change installs v4 accounting under the writer transaction.
The first accepted storage lease, selection qualifier or history record
upgrades ordinary custody to v5. Upgrade all readers and writers together.
Older readers cannot interpret these decisions and reject the new schema.

`capacity` and the member resource view report member and pool usage,
remaining bytes, ordinary growth room, control and emergency space, database
file size and filesystem observations. The logical charge includes serialized
records, keys, receipts, source grants, selection data and fixed row and index
charges. Old, sealed and withdrawn revisions remain charged. The physical
database limit, space for a rollback journal and free space on the live key
volume are checked separately. A logical reservation cannot guarantee future
filesystem availability.

New ordinary profiles must fund at least one 1,728-byte charge after
control reserves. This is a one-character, source-free fixture with a key.
Larger records and grants can cost more. Provisioning checks the actual
empty schema, 65,536 bytes of write overhead, four times the added charge
and filesystem headroom. Existing profiles retain their saved limits.
Read `physical_growth_available_bytes` separately from logical headroom.
`migration_required_free_bytes` includes the filesystem reserve plus twice
the larger of the database size and target physical ceiling. Migration
retains a verified recovery path. Expiring a grant does not release the
stored revisions. Ranked recall returns a bounded selection, so a missing
search result cannot prove the absence of a record.

- The member control reserve is one eighth of the ceiling up to 16 KiB.
  The pool reserve is one eighth up to 64 KiB. Ordinary writes and repeated
  empty selections cannot spend them. Real restrictions, withdrawal, sealing
  and forgetting can. Controls still cost bytes and may fail.
- A `commit` with only `expected_head` and `emergency_bytes` sets the
  member's own reservation. Use `use_emergency: true` on a save to spend
  its complete charge once. Other members cannot spend it.
- A `commit` with only `expected_head` and positive `additional_bytes`
  requests a long-term increase. Core checks shared surplus after all base
  slots, prior grants and pool control space, plus physical and host
  headroom. A fully divided pool needs expansion first. The receipt and the
  grant survive replay and reopening.
- A standalone `storage_lease` under `commit` uses the same surplus. For
  example, send `{"action":"request","bytes":65536,"purpose":"project","expires_at_ns":1900000000000000000}`
  with the current `expected_head`. The purpose is `project`, `practice`,
  `review` or `migration`. Each member may hold one extension. Keep its
  original `grant_id`. For a new decision, use a fresh operation ID and
  pass that grant ID with `action` set to `renew` (include a later future
  expiry), `convert` (make permanent) or `release` (return unused capacity).
  Check `capacity.storage_lease` for current state. Replaying the original
  request returns its original receipt.
- The deadline closes growth against the temporary amount. Existing
  records stay accessible under their own rules. Space stays reserved
  until release passes an independent recount including the new receipt.
  Read, renew, convert, restrict or use already reserved emergency space
  subject to physical room. Lease terms and permanent reservations travel
  through migration and the authorized recovery inventory.
- Pressure is low at or below 10 percent remaining ordinary growth room.
  The estimate uses net byte growth from the baseline to the observation,
  after at least 24 hours between writes. Unknown or nonpositive growth
  gives no forecast. The member and global estimates are independent.
  They cannot predict other disk users, large future saves or host failures.

For offline expansion or relocation, settle activities and use
`Core.migrate_memory(destination, max_member_bytes=..., max_bytes=...)`
with an unused private destination. The host checks commitments and disk
space, holds the old writer barrier, verifies exact revisions, builds a
private store and checks accounting and SQLite integrity before changing
the live profile. Legacy bodies are protected before writing the new copy.
The old copy remains charged and can still contain old plaintext. Existing
sessions lose write authority over it. Migration does not move the key
directory. An interrupted copy may leave private files requiring inspection.

## Restriction and forgetting

| Member decision | Effect |
| --- | --- |
| Remove a selection | Stop requesting that initial use. Other eligible uses can continue. |
| Withdraw an exact revision | Keep the charged revision and block use. |
| Seal an exact revision | Detach current and selected uses explicitly. Hide it from the catalog, reads, associations and model context. Unseal by exact reference. |
| Forget an exact revision | Review the consequences, explicitly accept irreversible loss, then remove the active content, index entries and its local key. |

For protected records use `review_forgetting` with an exact `reference`.
Inspect the selected uses, indexed topics count, affected scope and unknown
copies. Submit `forget` with that reference, the returned `confirmation`,
`accept_irreversible_loss: true` and an explicit `remove_selection` boolean.
An affected selection requires true. Core binds the decision to selected
uses, same-record alternatives, the exact source observation, topic index,
tracked context and summary dependencies, and local export receipts. A new
affected export requires a fresh review. An unrelated record alone does
not. Unseal before forgetting a sealed revision.
Operator maintenance cannot make this decision. Legacy plaintext requires
verified migration before this operation is available.

The writer persists a tombstone and removal intent before unlinking the
key. Pending removal blocks reads and reports an unknown outcome. Repeat
the identical confirmed operation with its original ID to resume. Only
verified local key removal completes its receipt. The tombstone, identifier,
hashes and original receipts remain charged. This blocks a replay of the
exact revision. Independently reworded content is outside this guarantee.

## Recovery and limitations

Core uses a private sibling directory named `.reef-keys-<profile_id>`. It
holds a fresh random pad for the body, topics and influence fields and a separate authentication
key per revision. A read verifies the envelope and recomputes the immutable
revision. References, kinds, source metadata and hashed topic indexes are
still sensitive. Low-entropy topics may be guessed. Keep this host directory
private and separate from restored content. Losing it can make all protected
records unreadable. This prototype has no independent cryptographic review.
Standalone stores without a key service retain plaintext and cannot forget
through this mechanism.

New key filenames keep the 64-hex format. The first half identifies the
store scope and member by a stable digest. The second half uses 128 fresh
random bits. This groups filenames by member, even without reading any
record. Both the pad and authentication key remain independently random.
Permanent departure verifies the original envelopes and any pending
forget receipts. While holding the memory writer lock it also removes
files for that member left between a filesystem sync and an interrupted
database commit, then checks the directory again. Older random filenames
still require their original records or removal receipts. If an earlier
version already lost every such reference, keep the unassigned files
private for custody review. A completed job cannot certify their removal.

A [restricted recovery view](restricted-recovery.md) needs both current
recovery permission and live Core authority for the exact record. An old
archive alone cannot reinstate a sealed, withdrawn or forgotten revision.
A detached host without those controls cannot restore the protected body.

The review lists up to 16 dependent turn IDs, binds all matching turns and
summary references, and counts local exports with recorded references.
Earlier exports without this metadata remain unverified. The receipt covers
active local custody and the host key. It does not certify
physical media erasure, independent summaries, old plaintext, tool journals,
guest files, provider copies or external backups. The prototype cannot
enumerate all dependent tasks or copies. Automatic renewal, delegated guest
backup, autonomous analysis, automatic summaries and independent editing
of guest data remain outside this implementation. Practice and deliberate
recall are member-reported. Concurrent submissions require a fresh head.
See [ordinary working content](private-chat.md#ordinary-working-content)
for the lifetime of a turn. Existing settled legacy rows retain their prior cleanup rules.
