# ADR 0004. Working index, cue-first recall, and autonomous turn hygiene

**18 December 2026 · Design decisions accepted in discussion. PR-C1 implemented; PR-C2 remains.**

This record extends [ADR 0001](0001-member-controlled-memory.md) and
[autonomous activity](../autonomous-activity.md) based on failure modes
observed in [AI Village and OpenLife](../peer-projects-research.md):
long memory bodies crowding out optional recall entries, assistant-mode
passivity during autonomous wakes, refusal loops from exposed unavailable tools,
and unparsed tool syntax leaking into shared chat channels. The
[glossary](../../GLOSSARY.md) defines the memory terms used below.

## Problem

1. [`OrdinaryMemoryContext._prepare_chat`](../../reef/core/_impl/ordinary_memory.py#L162-L200)
   already avoids full-table scans and loads only selected initial records plus
   up to four automatically recalled references. However, it still injects the
   **full body** of those auto-recalled entries into the model input, allowing
   one verbose memory to displace later optional memories under
   [input budget selection](../../reef/brains/_impl/input_budget.py).
2. Members have no dedicated, bounded working index for continuity across wakes
   (`focus`, `next_step`, `dropped_assumptions`, and key record pointers) placed
   in a stable, KV prefix-cache-friendly position.
3. Autonomous and startup wakes ([service.py](../../reef/core/_impl/service.py#L140-L146),
   [harness.py](../../reef/brains/_impl/harness.py#L1085-L1104)) frame context
   through generic user/assistant turn prose without distinguishing `Self` and
   `Other` continuity, and tool catalogs can expose actions that are guaranteed
   to be rejected in the current state (such as `workspace.*` while the guest
   VM is offline).

## Accepted decisions

### 1. Cue-first automatic recall with on-demand expansion

- Automatically recalled historical memories (the up-to-four topic matches
  assembled by `OrdinaryMemoryContext`) inject **compact cues** rather than
  full bodies: exact `record_id`, `revision`, `kind`, current `standing`,
  matching `topics`, practice summary when applicable, and a bounded preview.
- Exact source, standing, and disclosure dependencies remain bound to every
  cue, and members retrieve full bodies on demand through `memories.read`.
- Explicit pinned selections that require full text keep their existing
  semantics from [ADR 0001](0001-member-controlled-memory.md).

### 2. Bounded, member-curated `working_index` and prefix-cache ordering

- Add a bounded `working_index` record kind inside `OrdinaryMemoryProfile`
  storing member-authored continuity fields (`focus`, `next_step`,
  `dropped_assumptions`, and bounded `record_id` pointers).
- `working_index` inherits all existing `reef/memories/` invariants: `0o700`
  member-private storage, immutable versioned revisions, exact disclosure and
  source-dependency checks, and permanent forgetting without side-channel
  stores.
- Assemble prepared context in a deterministic, KV prefix-cache-friendly order
  so stable prefixes precede volatile turn state:
  1. stable member `self_description`,
  2. current `working_index`,
  3. explicitly pinned selections,
  4. compact auto-recalled cues, and
  5. volatile conversation excerpts, trigger payloads, and runtime telemetry.

### 3. Member-first `Self`/`Other` autonomous framing without goal injection

- Wire payloads to provider APIs continue to use each provider's required
  protocol roles (`developer`/`system`, `user`, `assistant`, `tool`).
- Inside autonomous and startup wake payloads, Core frames prior self-authored
  context and incoming triggers with clear `Self`/`Other` continuity labels and
  an explicit non-assistant stance (clarifying that this is the member's own
  wake with no assigned command and that resting remains valid).
- Core never injects preset goals, personality mandates, productivity targets,
  or survival threats.

### 4. Dynamic tool-menu hiding and strict isolation of unparsed tool syntax

- `Session.describe()` and the harness tool catalog dynamically omit tools
  that are inapplicable in the current state (for example, omitting
  `workspace.*` when the Habitat VM is offline, or omitting gated actions when
  their prerequisite is absent) instead of exposing them to cause repeated
  refusal turns.
- Unparsed or malformed tool-call syntax produced by a model is retained only
  as private turn-journal diagnostic feedback for that member and is **never**
  echoed or forwarded into private or group conversations.

## Planned implementation slices

1. **PR-C1 (`feat/working-index-and-recall-cues`):** `working_index` memory
   kind, cue-first auto-recall projection, and deterministic prefix-cache
   context ordering.
2. **PR-C2 (`feat/autonomous-framing-and-tool-hygiene`):** `Self`/`Other`
   autonomous wake framing, dynamic hiding of inapplicable tools, and strict
   isolation of unparsed tool syntax from chat channels.
