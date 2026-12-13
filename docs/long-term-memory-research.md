# Long-term memory in six open-source agents and libraries

Research note for REEF item 14, 13 December 2026. The six comparisons below
use pinned source revisions. Only REEF was exercised locally. The observations
cover the named code paths and do not establish the behavior of hosted products.

**The baseline at `645939d` loaded unnecessary data during preparation.**
In a local fixture, increasing retained records from 32 to 128 increased record
decoding sixteenfold. The prepared input contained one selected memory in both cases.

| Question for REEF | Implementation worth inspecting | Design implication |
| --- | --- | --- |
| What must the agent see every time? | [Letta Code](#letta-code-uses-a-small-index-to-open-detailed-notes-on-demand) | Keep the member's selected entries small and open details on demand. |
| What if two judgments conflict? | [Graphiti](#graphiti-tracks-when-a-fact-changed-and-which-sources-support-it) | Distinguish a changed belief from a request to erase the previous one. |
| How can an agent organize many sessions? | [Codex](#codex-separates-extraction-from-consolidation) | Generate suggestions incrementally and record their sources. |
| How can it find a related experience? | [Mem0](#mem0-combines-semantic-retrieval-with-keywords-and-entities) | Rank authorized candidates and check the history store when deleting. |
| What happens when a write does not fit? | [Hermes Agent](#hermes-agent-checks-the-final-size-of-a-batch) | Show the shortfall and preview a batch of changes. |
| Can deleted data come back? | [OpenClaw](#openclaw-prevents-reimport-before-cleanup) | Record the exclusion before purging derived copies. |

## Letta Code uses a small index to open detailed notes on demand

[Letta points to Letta Code for its current implementation](https://github.com/letta-ai/letta/blob/8816d3a8516893bfdc0fa14bfb1235226012e295/README.md#L5). Its local
MemFS v2 compiler [reads a committed Git revision](https://github.com/letta-ai/letta-code/blob/9c2ad1a5d9c3a3a91f9e2dc91c1239cfa71dcabb/src/backend/local/system-prompt-compilation.ts#L103-L146)
and [builds the prompt from root Markdown files, the root index and paths to child indexes](https://github.com/letta-ai/letta-code/blob/9c2ad1a5d9c3a3a91f9e2dc91c1239cfa71dcabb/src/backend/local/system-prompt-compilation.ts#L175-L219).
The compiler lists the file tree, but skips reading most nested bodies. When a
topic comes up, the agent can [open a directory index or a bounded preview of a specific file](https://github.com/letta-ai/letta-code/blob/9c2ad1a5d9c3a3a91f9e2dc91c1239cfa71dcabb/src/tools/impl/memory.ts#L253-L296).

Letta's [maintenance guidance](https://github.com/letta-ai/letta-code/blob/9c2ad1a5d9c3a3a91f9e2dc91c1239cfa71dcabb/src/skills/builtin/letta/maintaining-deferred-memory/SKILL.md#L80-L104) tells the agent to revise
a subject's existing note and cite evidence in its commit message. [Git retains earlier wording](https://github.com/letta-ai/letta-code/blob/9c2ad1a5d9c3a3a91f9e2dc91c1239cfa71dcabb/src/skills/builtin/letta/maintaining-core-memory/SKILL.md#L61-L64). A shorter prompt can therefore coexist
with a growing history. For REEF, a member could pin a compact guide to past
work and open only relevant revisions. Any erasure policy would also need to
account for historical text and commit messages.

## Graphiti tracks when a fact changed and which sources support it

Graphiti [stores facts as edges with supporting episode IDs](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/edges.py#L76-L104).
When a later conflicting fact overlaps an earlier one, the resolver can
[close the earlier interval and record when the system learned of the change](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/utils/maintenance/edge_operations.py#L804-L839).
For example, a move in March reported in April has two distinct dates. The
[write path saves both resolved and invalidated edges](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/graphiti.py#L1604-L1648).
[Hybrid search](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/graphiti.py#L2046-L2084) accepts
[optional time filters](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/search/search_filters.py#L44-L55) for historical queries.

[Removing a source episode](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/graphiti.py#L2353-L2408) preserves facts that
other episodes still support and removes facts that lose their last source.
Graphiti [rebuilds surviving entities' summaries from remaining episodes](https://github.com/getzep/graphiti/blob/d34b01a4c3931ee320ced9ac72756075f970d3d1/graphiti_core/graphiti.py#L2410-L2451).
If rebuilding fails, the handler restores the old summary in memory and logs
the failure. REEF should withhold affected summaries until it can verify their
remaining sources.

## Codex separates extraction from consolidation

The open-source Codex agent [checks whether memory is enabled and skips ephemeral and non-root sessions](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/start.rs#L24-L37).
Its [startup task](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/start.rs#L83-L100) runs two phases. The first
[extracts a summary per eligible thread and allows an empty result](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/phase1.rs#L195-L254).
The second [takes a shared lock and selects a bounded set of inputs](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/phase2.rs#L81-L125).
It [checks the workspace diff and the resulting artifacts](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/phase2.rs#L137-L180)
before deciding whether to run a consolidation agent.

The [documented selection rules](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/README.md#L85-L99) use frequency and recency.
Codex also [prunes stale first-stage outputs](https://github.com/openai/codex/blob/dcfcefa444c1da386e6ee367998d8abe710750b3/codex-rs/memories/write/src/phase1.rs#L95-L112). For REEF, frequency could
help a member find material to review. It would be a poor basis for automatically
deleting an infrequently needed commitment.

## Mem0 combines semantic retrieval with keywords and entities

The Python library can [accept explicit text](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L881-L911) or
[ask a model to extract facts using nearby memories](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L925-L962).
It [checks for matching text hashes](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L1007-L1041) among retrieved and new candidates.
The [search implementation](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L1642-L1701) starts with semantic candidates.
Where supported, keyword scores and entity matches help rank them.
A project identifier and a paraphrase of a past decision benefit from different signals.

[Updating a record](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L2076-L2113) replaces the vector and records its prior text.
The [single-record delete path](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/main.py#L2116-L2143) removes the vector, then writes the
previous text into a deletion event. The [SQLite history reader](https://github.com/mem0ai/mem0/blob/50d6f4435b39a94fcc410fc25b45e237849d3bc5/mem0/memory/storage.py#L227-L254)
can still return that text. A successful search miss gives no evidence about
what remains in history.

## Hermes Agent checks the final size of a batch

The built-in store [keeps two character budgets](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L176-L194) and
[loads a prompt snapshot from MEMORY.md and USER.md](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L222-L252).
[The snapshot stays fixed during the session](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L657-L660).
When an addition exceeds its budget, the [error reports the shortfall](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L334-L342).
In REEF the member could decide what to shorten before trying again.

Hermes can [preview and apply an atomic batch](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L570-L582) and
[check the final size after all edits](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L614-L639).
[Unattended background review stages destructive changes for approval](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool.py#L179-L211).
The [staged edit must still match the reviewed entry](https://github.com/NousResearch/hermes-agent/blob/f4affc580d2df8a28cb18286d6f5abf7e00dcec9/tools/memory_tool_store.py#L478-L486).
REEF already has exact revision identifiers that could bind a member's confirmation.
Its byte calculation would still need to include receipts and temporary disk use.

## OpenClaw prevents reimport before cleanup

The built-in memory plugin [separates profile notes, durable decisions and dated notes](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/docs/concepts/memory.md#L26-L62).
Its [hybrid search](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/extensions/memory-core/src/memory/hybrid.ts#L113-L165) merges keyword and vector hits and scores the candidates.
The [forget command offers a dry run](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/docs/concepts/memory-provenance.md#L32-L63). The preview does not bind
the next command to the same state.

The [cleanup coordinator](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/extensions/memory-core/src/memory-forget.ts#L403-L454) commits a forgotten-session marker
before a separate [index and embedding-cache purge](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/extensions/memory-core/src/memory-forget-kernel.ts#L35-L88).
[Backfill and reindexing consult that marker](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/docs/concepts/memory-provenance.md#L216-L244).
The unit is a session. [One matching source can remove a whole mixed-source entry](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/docs/concepts/memory-provenance.md#L189-L209).
[Transcripts, untracked paraphrases and external backups can remain](https://github.com/openclaw/openclaw/blob/68f6e6afc9ccf9823647723833544f83004aa54e/docs/concepts/memory-provenance.md#L247-L274).
For REEF, marking a single revision would avoid blocking every independent
memory derived from the same conversation.

## REEF decodes the same records repeatedly

The local run used [REEF at 645939d](https://github.com/Jacblk/REEF/commit/645939d6b61a274a06ab69453e007e517abc7aa6)
and Python 3.12.14. The [ordinary context fixture](../tests/core/test_ordinary_memory.py#L16-L48)
uses a temporary SQLite store and simulated authorization. Each saved entry
has a distinct ID, identical short text and the same source. Each write selects
only its own new entry. Transient chat was excluded. No VM or model was used.

| Retained entries | Selected items in the input | Calls that load all records | Record decodes per preparation |
| ---: | ---: | ---: | ---: |
| 8 | 1 | 9 | 72 |
| 32 | 1 | 36 | 1,152 |
| 64 | 1 | 72 | 4,608 |
| 128 | 1 | 144 | 18,432 |

The [ordinary preparation path](../reef/core/_impl/ordinary_memory.py#L117-L125)
calls a [shared projector](../reef/core/_impl/memory_context.py#L31-L107).
It pages through eight entries at a time and requests every readable record
before projecting the selection. Each [catalog page and exact read](../reef/memories/_impl/store.py#L589-L618)
calls [a helper that decodes every retained record for the member](../reef/memories/_impl/store.py#L345-L351).
At 128 entries, 16 pages plus 128 reads each decode 128 records.
With all entries readable, the work grows quadratically in this path.

These counts cover one preparation. They exclude writes and the
[pre-disclosure recheck](../reef/core/_impl/ordinary_memory.py#L162-L182).
They measure repeated JSON decodes in the process. The model input still
contains one memory. The next write hit the [128-revision limit](../reef/memories/contracts.py#L35-L64)
with 254,900 of 2,097,152 member bytes used in this fixture.

<details>
<summary>Reproduce from the REEF repository root with Python</summary>

Run the following with `python -B` at the revision above. The four columns
match the table. Only the temporary test database receives writes.

```python
from collections import Counter
from unittest.mock import patch
from tests.core.test_ordinary_memory import OrdinaryContextTests
from reef.memories import MemoryStore

case = OrdinaryContextTests()
try:
    case.setUp()
    case.readable = False  # No transient chat in the input.
    read_records = MemoryStore._records
    counts = Counter()

    def counted(db, member):
        rows = read_records(db, member)
        counts["calls"] += 1
        counts["decoded"] += len(rows)
        return rows

    for n in range(1, 129):
        case.assertEqual(case.retain(n - 1).status, "known")
        if n in (8, 32, 64, 128):
            counts.clear()
            with patch.object(MemoryStore, "_records", staticmethod(counted)):
                result = case.projector.prepare(case.call, case.session)
            print(n, len(result["items"]), counts["calls"], counts["decoded"])
    print(case.retain(128).reason)
finally:
    case.doCleanups()
```

</details>

## What to test before changing item 14

1. **Read only the selected memories.** Resolve the member's explicit
   [current and exact selectors](../reef/core/_impl/memory_context.py#L87-L107).
   Offer a scoped search over older entries and let the member open an exact
   revision. Verify all active dependencies
   again before disclosure, including prior tool results and summaries. Measure
   decodes, preparation time and manifest size as unrelated records accumulate.
2. **Make a change of mind observable.** For a member who switches a preferred
   language from Python to Rust, use Rust for current work. An authorized
   historical query may still find the old preference. Test a separate explicit
   withdrawal and verify that earlier derived text stops appearing.
3. **Test deletion across copies.** Bind the member's confirmation to the
   exact revisions reviewed. Interrupt cleanup after recording the exclusion.
   Try an old operation, an index rebuild, a saved summary and an
   [archived read](../reef/core/_impl/recovery.py#L477-L519). Report which
   copies remain and how much capacity was actually reclaimed. Keep the
   [original receipt](../reef/memories/_impl/store.py#L625-L635) free of
   the deleted body.

## Two decisions for REEF

- **Recall.** When a current task relates to older experiences, should REEF
  offer authorized candidate titles automatically or wait for the member to
  search? Compare missed relevant memories, unwanted disclosures and added
  request cost using the same tasks.
- **Scope of forgetting.** Suppose two notes from independent conversations
  support the same judgment. Deleting one revision could leave the other
  available, as in Graphiti's source removal. A request to forget the
  judgment itself would need a separate review of the other note and derived
  summaries. The member should see this distinction before confirming.
