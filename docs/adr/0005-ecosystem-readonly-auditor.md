# ADR 0005. Independent read-only ecosystem auditor and Stage 1 verification

**18 December 2026 · Implemented (PR-D1 and PR-D2). Stage 2 deferred.**

At adoption, the [offline checks](../validation.md#stage-1b-offline-fault-injection)
and [native procedures](../linux-acceptance.md#stage-1b-fault-injection-on-linux-kvm)
were in place. Native Linux KVM acceptance was **Not run**.

**Follow-up, 27 December 2026.** The [Stage 1 review](../stage-1-acceptance.md)
records a **Pass** for `84fdcbf` within the zero-spend scope below.
The [native birth follow-up](../stage-1-acceptance.md#birth-evidence)
resolved the earlier limited pass. The separate Stage 2 authorization
requirement stands.

This record defines the independent verification architecture for the four
empirical risks identified in [peer-projects-research.md](../peer-projects-research.md#mapping-the-four-operational-risks-to-reef-verification):

1. Autonomy does not guarantee meaningful behavior.
2. Long-term memory does not guarantee cumulative learning.
3. Communication does not guarantee effective collaboration.
4. Independent environments do not guarantee a real ecosystem.

## Problem

REEF's existing auditors under `verification/task_lifecycle/` (such as
[verify_task_proof.py](../../verification/task_lifecycle/verify_task_proof.py))
verify single-task transport, controller, opportunity, and recovery proofs,
but do not audit multi-turn autonomous stagnation, repeat/refusal loops,
acknowledgement ping-pong, cross-member memory leakage, or the gap between
chat announcements and independently verified outcomes. At the same time, any
ecosystem auditor must respect REEF's privacy boundaries (`B115` mutual-consent
private chat, default-private member memory) and its core principle that
member existence and scheduling never depend on productive output.

## Accepted decisions

### 1. Independent, stdlib-only, observer-neutral placement

- Place the auditor under `verification/ecosystem/` (with tests under
  `tests/verification/ecosystem/`).
- Enforce REEF's existing static repository rules in
  [verify_repository.py](../../tools/verify_repository.py#L342-L357):
  - `verification/` may import only the Python standard library and other
    `verification` modules — never `reef`, `experiments`, or `tests`.
  - `reef/` must **never** import `verification`.
- **Observer neutrality invariant:** Auditor metrics are strictly offline
  engineering and research diagnostics. They never feed back into member
  scheduling, resource allocation, enrollment quotas, budgets, or member
  survival.

### 2. Layered privacy and evidence boundary

The auditor enforces two explicit operating modes:

- **`mode="production"` (default):** Accepts only non-private structured
  receipts, operation IDs, normalized action/tool signatures, refusal and
  repeat counts, formal collaboration state transitions, Habitat/cgroup/disk
  telemetry, and external artifact hashes. If an input bundle contains private
  memory bodies or unauthorized private conversation text, the auditor fails
  closed and refuses to process it.
- **`mode="trial"`:** Permitted **only** on offline archive bundles explicitly
  marked `experimental_trial=true` from pre-declared experimental profiles,
  enabling extended offline checks (such as whether retained memory revisions
  altered subsequent choices and solo-vs-group behavioral divergence) while
  keeping production privacy boundaries intact.

### 3. Three-level outcome verification ladder (`L0` / `L1` / `L2`)

To separate chat assertions from durable reality (addressing AI Village's
`0/61` independently verified outcomes across 6,072 messages), the auditor
classifies observed outcomes into three non-overlapping levels:

- **`L0` (Verbal claim only):** Chat announcement, summary, or self-reported
  completion text with no corroborated state or artifact change.
- **`L1` (Observable durable change):** Verified receipt-backed state
  transition or durable workspace/artifact hash mutation.
- **`L2` (Independent non-self verification):** Reproduction or verification
  confirmed by an independent verifier (`verifier != owner`) or a read-only
  automated check against sealed artifact hashes.

Alongside the outcome ladder, the auditor reports repeat-action signature rate,
refusal-loop share, acknowledgement ping-pong loops, cross-member memory
leakage checks, working-index/cue-recall hit statistics, and single-member
fault containment counts.

### 4. Stage 1 zero-spend verification scope first

Verification proceeds in explicit stages; **only Stage 1 is approved in the
current plan** (zero paid model API spend):

- **Stage 1A — Offline synthetic-trace auditor acceptance:** Deterministic
  synthetic archives verifying that `verify_ecosystem_proof.py` accurately
  detects ack ping-pong, refusal loops, `L0`-only claims vs `L1`/`L2`
  outcomes, cross-member leakage violations, and privacy-mode enforcement.
- **Stage 1B — Zero-spend fault-injection and local KVM acceptance:** Offline
  substitute-driver suites (running in CI without KVM) plus local Linux KVM
  acceptance procedures (no paid provider calls) covering:
  1. `habitat.stop` graceful timeout refusal vs explicit `force: true`, and
     `HostPressure` automatic fallback to QMP `quit`;
  2. `werror=enospc` QMP `io-error` pause and clean continuation after freeing
     host space;
  3. per-VM cgroup v2 `oom_kill` attribution with sibling-member isolation;
  4. broken custom guest kernel / lost serial v2 handshake recovered offline
     via Core `habitat.restore`; and
  5. member-initiated birth strictly failing closed when `Laya` is offline or
     abstaining, and completing its four-step idempotent commit once approved.

Any future Stage 2 live multi-member trial using paid model providers remains
deferred and requires separate, explicit operator authorization after Stage 1
passes.

## Implementation slices

1. **PR-D1 (`feat/ecosystem-readonly-auditor`) implemented.**
   [Read-only auditor](../../verification/ecosystem/verify_ecosystem_proof.py),
   [synthetic traces](../../tests/verification/ecosystem/test_verify_ecosystem_proof.py)
   and [archive format](../validation.md#offline-ecosystem-audit).
2. **PR-D2 (`test/stage1-fault-injection-acceptance`) implemented.**
   [Zero-spend fault injection](../../tests/core/test_stage1_fault_injection.py)
   with an end-to-end audit of each offline archive and a separate native checklist.
