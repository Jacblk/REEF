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
form supports adoption and initial use. The ordinary kinds are `experience`,
`observation`, `feeling`, `judgment`, `wish`, `habit`, `reflection` and
`self_description`. Only a self-description can be the current identity.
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
record ID. All revisions and linked parts of one event count once. A
`possible_repeat_of` link joins two eligible events for the lower bound.
For each matching topic with n distinct events, its ranking contribution
is 1 + (1 − 1/n). Ties favor recently inserted matching revisions.
Only authorized matches count. The result limit bounds returned references.
The full candidate set is checked in batches. Reads never add event weight.

An activity uses at most 16 normalized cues from the first 2,048 characters
of its objective, including adjacent Chinese character pairs. Up to four
matching references can join the member's explicit selections as optional
context. Exact language, source checks and availability travel through the
usual final disclosure checks. The member can use the example to decide
whether to try another programming project. Core makes no automatic adoption,
behavior change or causal claim about the member's judgment.

## Capacity and expansion

Ordinary profiles have no cumulative revision or operation limits. A fresh
pool starts at one 128th of available filesystem bytes, divided across the
configured member slots. These are initial engineering defaults. Profiles
persist across restarts. A legacy profile keeps its existing byte ceilings.
Reads and receipt replay leave a v3 store untouched. The first accepted
change installs v4 accounting under the writer transaction.

`capacity` and the member resource view report member and pool usage,
remaining bytes, ordinary growth room, control and emergency space, database
file size and filesystem observations. The logical charge includes serialized
records, keys, receipts, source grants, selection data and fixed row and index
charges. Old, sealed and withdrawn revisions remain charged. The physical
database limit, space for a rollback journal and free space on the live key
volume are checked separately. A logical reservation cannot guarantee future
filesystem availability.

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
holds a fresh random pad for the body and topics and a separate authentication
key per revision. A read verifies the envelope and recomputes the immutable
revision. References, kinds, source metadata and hashed topic indexes are
still sensitive. Low-entropy topics may be guessed. Keep this host directory
private and separate from restored content. Losing it can make all protected
records unreadable. This prototype has no independent cryptographic review.
Standalone stores without a key service retain plaintext and cannot forget
through this mechanism.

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
enumerate all dependent tasks or copies. Temporary grants and renewal,
automatic retry policies, delegated guest backup, trial and habit lifecycle
policies, and automatic summaries remain outside this implementation.
