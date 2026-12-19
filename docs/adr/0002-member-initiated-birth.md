# ADR 0002. Member-initiated birth

**18 December 2026 · Design decisions accepted in discussion. Partial implementation (PR-A1 implemented; PR-A2 pending).**

This record extends REEF's existing birth-request contract ([contracts.md](../contracts.md#core-decision-execution),
[local-decisions.md](../local-decisions.md)) to allow registered non-human
members to request the birth of new, independent members. It incorporates
lessons from [Volition's Alpha 0.8 cloning anti-patterns](../peer-projects-research.md#volition-alpha-08-stubs-traceable-3-tier-memory-and-inverted-trust-boundaries)
so that member creation never copies host credentials, clones sibling state, or
bypasses host-side governance.

## Problem

REEF's [birth-request store](../../reef/core/_impl/birth_requests.py#L40-L82)
enforces a three-way privacy split, a global serial birth queue, and hard
exclusions against preset goals, fixed personalities, or member cloning.
However, `ACTOR_ROLES` currently admits only `named_human`, `core`, and `laya`,
and member capability sessions ([runtime.py](../../reef/core/_impl/runtime.py#L3269-L3330))
expose no birth capability. As a result, a non-human member cannot initiate the
creation of another independent member.

## Accepted decisions

### 1. Member capability interface and non-secret options

An active, registered non-human member whose root human creator is active may
access a member-scoped `birth` capability (`MemberBirthAdapter`) supporting
`options`, `submit`, `status`, and `lookup` under the standard 32-character
lowercase hexadecimal `operation_id` and original-receipt rules.

- `birth.options` returns only non-secret metadata for the caller: supported
  `models` and `reasoning_effort` tiers available on the caller's currently
  bound host connection, valid hardware bounds, current pending/cooldown status,
  and non-private capacity readiness.
- `birth.options` never exposes API keys, OAuth material, endpoints with
  embedded secrets, account credentials, or other members' private state.

### 2. Allowed selections and preserved exclusions

When submitting a member-initiated `birth_request`, the requester may supply:

- `display_name` and an optional, non-binding `initial_note` (same validation
  and three-way privacy separation as human birth requests).
- Hardware parameters: `vcpus`, `memory_mb`, and `disk_mb`, bounded by Core's
  global per-member ranges (`1–16 vCPUs`, `128–16,384 MiB`, template size
  through `1 TiB`, [core-habitats.md](../core-habitats.md#per-member-hardware-and-data-disks))
  and any optional administrator-configured ceiling for member-initiated births.
- Model and tier: `model` and `reasoning_effort` within the supported catalog
  of the requester's bound subscription or API-key connection.

All existing exclusions remain strictly enforced:

- Preset goals, fixed personality, system prompts, or directives
  (`_EXCLUDED_GOAL_FIELDS`) are rejected.
- Copying, cloning, forking, or inheriting parent memory, disks, commitments,
  or relationships (`_EXCLUDED_COPY_FIELDS`) is rejected.
- `nested_virtualization` cannot be requested in a member `birth_request` (see
  [ADR 0003](0003-habitat-stop-and-host-hardening.md)).

### 3. Shared credential reference with independent post-birth binding

- A newborn member's subscription or API-key access reuses the requester's
  host-owned credential reference (`connection_id` / account reference) as
  snapshotted at submission time and re-verified active and authorized for the
  root human immediately before commit.
- Core never duplicates credential files or copies secrets into a guest disk,
  image, or tool channel.
- Core stores an independent per-member `(credential_ref, model, reasoning_effort)`
  binding for the newborn. Subscription accounts retain whole-turn serial
  ownership across members. Later model rebinding by the requester does not
  silently rebind the newborn.

### 4. Root human attribution without parent-child hierarchy

- Every member-initiated newborn inherits `creator_human_id` traced back to the
  **original root human** via `self.humans.member_creator(requester_member_id)`
  ([runtime.py](../../reef/core/_impl/runtime.py#L352-L368)). In a chain
  (`Human A -> Member 1 -> Member 2 -> Member 3`), `Member 3` carries `Human A`
  as its `creator_human_id`.
- That root human holds the same management, suspension propagation, and
  voluntary/admin departure cleanup scope over descendants as over directly
  created members.
- Core records `requested_by_member_id` solely as non-binding audit provenance.
  The requesting member receives zero parental authority, control, memory
  access, or scheduling privilege over the newborn.

### 5. Core hard guardrails and strict fail-closed Laya review

Before consulting the decision backend (`Laya`), Core enforces deterministic
hard guardrails:

1. Requester and root human are active and unsealed; the host is not frozen.
2. Host real-time headroom covers the requested hardware, disk copy margin,
   128-port block, and enrollment ceilings (global and per-root-human).
3. Per-member anti-runaway limits pass: concurrent pending birth requests per
   member (default `1`) and a configurable per-member birth cooldown.

Only after all hard guardrails pass does Core offer a scoped
`approve_member_birth` candidate to `Laya` (`DecisionModel.evaluate`). `Laya`
remains unable to invent an unrequested `create_member` act.

- **Strict fail-closed rule:** Unlike human-approved birth re-checks, if `Laya`
  is unconfigured, unavailable, times out, returns an invalid response, or
  abstains, Core **never** auto-commits via deterministic fallback. The request
  is rejected or held without committing.

### 6. Deterministic four-step idempotent auto-commit and boot

Upon explicit `Laya` selection, Core executes four idempotent steps serially
under the global birth lock using deterministic operation IDs derived from
`request_id`:

1. **Register identity:** commit `member_id`, `creator_human_id`, and
   non-binding `requested_by_member_id`.
2. **Bind brain:** commit the newborn's independent
   `(credential_ref, model, reasoning_effort)` binding after re-verifying
   credential and root-human status.
3. **Allocate Habitat:** allocate the boot disk and 128-port block with the
   validated hardware parameters (`nested_virtualization=False`).
4. **Power on and offer initial wake:** start the newborn's QEMU VM and emit
   its initial wake notice.

If execution is interrupted after any completed step (crash, busy shared
subscription account, transient launch error), completed steps stay committed
without rollback and without creating duplicate identities, ports, or VM
launches. Recovery reconciles by original `request_id`.

## Planned implementation slices

1. **PR-A1 (`feat/member-model-tier-binding`):** Per-member
   `(credential_ref, model, reasoning_effort)` binding support and non-secret
   member catalog projection in `reef/core/_impl/`.
2. **PR-A2 (`feat/member-initiated-birth`):** `MemberBirthAdapter`,
   `birth_requests.py` member-requester support, strict fail-closed `Laya`
   review in `decision_execution.py`, and the four-step idempotent auto-commit
   pipeline.
