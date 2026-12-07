# Core decision model

Core executes an in-scope decision directly after the configured decision
backend approves it. There is no further human approval step. The backend
judges. It does not create members, terminate members, delete member data,
authorize a copy, or write Core state itself.

`DecisionModel` is that port. Its only method is `evaluate`. `LocalDecisionAdapter`
is the local Laya implementation. A later closed-source API is another class
with the same method, injected as `decision_model`. Core's approve-and-execute
path calls `evaluate` and does not mention a particular backend, so adding that
API does not rewrite execution.

`evaluate_decision` is a non-executing preview of an operator-supplied
projection. `execute_decision` applies an in-scope approval. Resource admission
uses the same port: when more than one feasible candidate remains, the backend
selects one and Core commits the grant if the ledger is still current. An
absent, abstaining, or invalid backend leaves resource allocation and human
birth precheck/re-check on Core's deterministic rule-based fallback
(`fallback_used: true`). That fallback does not perform a hard exclusion, does
not create a member without explicit named-human approval, does not treat a
missing termination Stage-B re-check as a pass, and does not approve a member's
emergency stop.

This allocation behavior started as the
[D09/H5 design](https://github.com/Jacblk/REEF/blob/7ada2fc15d03d27bf1fa986904cf6dd09d3732f3/REEF_Design_Documents/Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md).
The separate [activity admission implementation](activity-admission.md) supplies
whole-turn account ownership, local worker permits, feasible candidate
selection, final resource rechecks and unresolved-effect accounting. The
separate [autonomous scheduler](autonomous-activity.md) requires member-owned
wake rules; configuring a decision dependency alone does not wake a resting
member.

## What the backend may decide

Core offers the backend a closed candidate list for each request. A selection
outside that list is not executed. The backend is never offered, and cannot
cause, creating a member, terminating a member, deleting member data, or
copying or forking a member.

| Request | Who decides | What Core does |
| --- | --- | --- |
| Submit or precheck a birth (`submit_birth`, `queue_birth`, `precheck_birth`) | Named human submits; backend (or deterministic fallback) prechecks `queue` / `defer` | Records the `request_id`-bound request and places admitted items in the global birth queue without creating a member |
| Reorder the birth queue (`reorder_birth_queue`) | Named human selects an item, or backend promotes a queued item | Reorders non-terminal queued items without creating a member |
| Commit a birth (`commit_birth` / `approve_birth_request`) | Named human approves `request_id`, then commit re-check (backend or deterministic fallback) | Runs serial final birth commit (`member_id`, minimum starting state, creator rights ended) only after human approval and passing re-check |
| Withdraw or reject a birth (`withdraw_birth`, `reject_birth`) | Named human (or 7-day reminder timeout when mailbox is configured) | Moves uncommitted request to `withdrawn` / `rejected` and immediately wipes attached private notes |
| Termination Stage A | Named human operator | Closes new wakes. The backend is not asked |
| Termination Stage B | Human already decided; backend re-checks | Writes the seal only when the re-check selects `pass`. A failure blocks or defers |
| Withdraw termination | Named human operator, before Stage B | Reopens admission |
| Emergency stop, suspension, or isolation requested by a member | Backend must select `approve` | Executes that control and interrupts a current activity. No human review before or after. Refusal does not execute |
| The same control issued by the named human operator | Human | Executes immediately, including interrupting a current activity. The backend is not asked |
| The same control from the automatic catalog | Core | Executes immediately for exactly `serious_policy_violation`, `unrecoverable_failure`, `host_collapse_resource_use`, or `isolation_breach_endangers_host`. Each control has a reason, a scope, and an expiry |
| Schedule a deletion | Backend, only after a human authorization | Records the schedule. Does not delete bytes |
| Order non-terminal work | Backend selects `order` | Records the order. Does not dispatch a brain turn |

Only a human actor can submit, withdraw, reject, or commit a birth or move a
termination. A member cannot apply to end itself, or to end another member.
`commit_birth` (and `Core.approve_birth_request`) is the re-checked human
commit bound to an existing `queued` `request_id`: when the backend is absent,
unavailable, invalid, or abstaining, Core runs deterministic rule-based
precheck and commit re-check fallbacks (`fallback_used: true`) without ever
creating a member without human approval. After a passing re-check, Core commits
through the member registry without requiring an external model provider or OAuth
credential; the backend is never that caller. Final birth commits execute
globally serially under one birth queue lock, lifecycle operations for one
member are serialized on that Core, and retries of the same operation or
`request_id` with identical inputs are idempotent. A sealed member stays sealed.
The record reports termination decided separately from execution confirmed
stopped, and it does not claim an off-host stop. Sealing is not deletion and
does not remove the registry identity. The first version does not copy or fork a
member.

The named human operator is the principal of the Core profile. The automatic
catalog does not limit a member's request or a stop that principal issues.

## Birth request contract

First-version human birth follows D01/H7 (`B56`-`B60`) and D01/H8 (`B61`):

- **Structured fields and exclusions:** Every request requires a unique
  32-character hex `request_id`, system-bound human `requester`, and explicit
  `intent: "create_member"` (ordinary chat text is never accepted). Optional
  fields are `display_name` (may be omitted or `""`, leaving only the assigned
  `member_id`), `initial_note` (brief non-binding background), and
  submission-only `reviewer_note`. Fixed personality or lifelong-goal fields,
  model/brain/API credential selections, copy/fork/private-state seeds, manual
  byte or duration quotas, and unknown extra fields are rejected. Valid requests
  disclose Core's default baseline envelope (`core_default_baseline_v1`) with
  finite resources and no promise of unlimited growth or permanent free
  storage.
- **Zero implicit inheritance (`B61`):** A newly born member inherits no
  identity, governance role, external credential, brain binding, ordinary
  conversation, group membership, memory, or autonomy rule from the creator,
  host, or existing members. When an optional `initial_note` is attached, atomic
  birth commit stores it in the new member's private store with explicit
  non-binding provenance (`source: "creator_initial_note"`,
  `personal_experience: false`, `binding: "non_binding"`,
  `implicit_inheritance: "none"`).
- **Three-way privacy split and retention:** Outer-VM storage under
  `decisions/` separates (1) non-private management metadata and append-only
  `birth_events` in `lifecycle.sqlite3` (holding `initial_note` and
  `reviewer_note` presence and SHA-256 digests only, never bodies), (2)
  uncommitted `initial_note` drafts under `decisions/initial_notes/` (moved into
  member private state only at atomic `committed` and zero-wiped on commit,
  withdrawal, or rejection), and (3) human-only `reviewer_note` files under
  `decisions/reviewer_notes/`. Only the named human reads or (at submission)
  writes `reviewer_note`; it never enters backend projections, stage logs,
  reminders, or member private stores. Completed non-private records remain
  indefinitely until `Core.delete_birth_record`; post-commit `reviewer_note`
  files remain until `Core.delete_birth_reviewer_note`; uncommitted notes are
  zero-wiped immediately on `withdrawn` or `rejected`.
- **Five states, immutability, and global queue:** Requests transition through
  `submitted`, `queued`, `committed`, `withdrawn`, and `rejected`. Replaying
  identical `request_id` inputs returns current state idempotently; reusing the
  same `request_id` with modified inputs rejects with `request_conflict`. In-place
  edits (including post-submission `reviewer_note` additions on approve/reject)
  are rejected (`birth_edit_not_permitted`); updates require `withdraw_birth_request`
  (`human_cancelled`) and resubmission with a fresh `request_id`. Final commits
  drain one global queue (`queued_births`) serially.
- **24-hour reminder readiness, paused mailbox, and stage log:** Core records
  when a queued request becomes ready (`ready_since_ns`). After 24 hours without
  approval or withdrawal, reminder evaluation reports readiness and, when a
  reminder sender is configured, emits a non-private payload
  (`reef-birth-reminder-v1`) and starts the 7-day timeout clock. While mailbox
  setup remains unconfigured (`birth_reminder_sender=None`), Core sends no
  email, starts no 7-day clock, and never silently withdraws waiting requests.
  `stop_birth_clock` (`in_reef` or `email_reply`) stops the 7-day clock without
  triggering commit and restarts a fresh 24-hour cycle. Every lifecycle transition
  appends to `birth_events` with `request_id`, `stage`, `timestamp_ns`,
  `actor_role` (`named_human`, `core`, or `laya`), and distinct `requester` and
  `approver` disclosures.

## Operator interface

`DecisionModel` and `LocalDecisionAdapter` are exported from `reef.core`. The
adapter uses only the standard library; importing Core never imports PyTorch
or downloads a model. Select the local Laya backend by injecting it. Select a
different backend by injecting another object with `evaluate`:

```python
import os
from reef.core import Core, DecisionModel, LocalDecisionAdapter

adapter = LocalDecisionAdapter(os.environ["DECISION_ENDPOINT"], timeout_seconds=30)
core = Core(os.environ["CORE_ROOT"], decision_model=adapter)
preview = core.evaluate_decision(
    {"available_slots": 1, "oldest_eligible_request": "request_a"},
    [
        {"id": "admit_a", "description": "Admit request_a using the available slot."},
        {"id": "wait", "description": "Keep requests queued without allocating a slot."},
    ],
    purpose="resource_admission_preview",
    snapshot_revision="snapshot_1",
    policy_revision="policy_1",
)

class VendorDecisionModel(DecisionModel):
    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        chosen = candidates[0]["id"]
        return {"status": "selected", "candidate_id": chosen, "reason": "vendor_selection"}

# The same execute_decision path runs for either backend.
vendor = Core(os.environ["CORE_ROOT"], decision_model=VendorDecisionModel())
```

`serve --decision-endpoint` and `REEF_DECISION_ENDPOINT` construct
`LocalDecisionAdapter` and pass it as `decision_model`. An absent endpoint
leaves resource allocation and human birth precheck/re-check on Core's
deterministic rule-based fallback (`fallback_used: true`). It never creates a
member without explicit human approval, does not approve member stop requests,
and does not pass a missing termination Stage-B re-check.

`CORE_ROOT` refers to an existing operator-owned Core profile. Set
`DECISION_ENDPOINT` to the model service's numeric loopback HTTP endpoint on that
same host. The adapter appends `/v1/decision`; it accepts no remote host, proxy,
redirect, credential or automatic retry. The service is configured independently
of the member `BrainConnection` provider routes.

The operator remains responsible for the projection's disclosure authority and
for deriving candidates from current hard constraints. Neither interface reads
private member state automatically. Core checks its exact profile before and
after the call. Snapshot and policy revisions on this preview are caller-supplied
bindings, not proof that the underlying resource state is still current. The
active allocator uses its own authoritative revision and checks that state again
before committing an allocation. It admits only supported local worker packages
for independently authorized work; it cannot enlarge provider allowance or bypass
a stopped turn.

## Request and result contract

The `reef-decision-v1` envelope binds a fresh request ID, purpose, snapshot
revision, policy revision and digest of the exact candidate list. There must be
2 to 8 unique candidates with short ASCII IDs and descriptions of at most 160
characters. Requests are at most 16 KiB; responses at most 32 KiB.

The response is either `selected` with one submitted candidate ID, or `abstained`
with no candidate. The adapter checks the full binding, pinned model identity,
finite numeric values and bounded usage. Malformed, mismatched, truncated,
unavailable or late responses cannot become selections. Invalid caller input
raises `ValueError`. `evaluate_decision` without an injected decision model
raises `RuntimeError`. Transport or service faults return an abstention with
a stable reason. A local fault's `model` field is the expected configuration, not evidence
that the model ran.

The service validates token budgets before inference, including candidate option
text and the fixed question. It refuses state truncation and option collisions.
The fixed model uses a 1,024-token total input limit and 256-token question/head
limit. Character limits alone do not establish token fit. Probabilities are not
treated as calibrated REEF resource-allocation confidence.

Only one inference may be active. An overlapping request receives HTTP 503.
Deadlines bound waiting for a result, but cannot interrupt an already running
PyTorch forward pass. A timed-out forward keeps the service occupied until it
finishes; its late result is discarded. A process restart is an operator action,
not an implicit retry. Requests and projections are not logged.

## Model and deployment

The optional service in [laya_service.py](../tools/laya_service.py) uses:

- Laya runtime `0.5.12`, with the classic encoder path and `vegaml=False`.
- `convaiinnovations/laya-multilingual`, revision
  `e4e9ddf21a7b1903b7acffd8814ad4307bf63a67`.
- CPU float32 eager inference, one resident model, and two inference threads by
  default. No automatic router or cloud fallback is configured.

The protocol translation and loading behavior were checked against the
[Laya 0.5.12 source](https://github.com/NandhaKishorM/laya/tree/a105ae3e720666d8b75907ce2e77576344829718)
and the [pinned model files](https://huggingface.co/convaiinnovations/laya-multilingual/tree/e4e9ddf21a7b1903b7acffd8814ad4307bf63a67).

The service checks the size and digest of all five required model files before
loading them. Runtime packages belong in an isolated environment on the Core
host. Keep the deployment directory private to its operator. Weights, package
caches, host endpoints and raw machine evidence do not belong in Git.

Set `LAYA_DEPLOY_ROOT` to a private deployment directory and `REEF_CHECKOUT` to the
implementation checkout. Commands below run from the project root. Prepare the
environment with a working pip. For the verified CPython 3.14 / Linux x86_64
deployment, install the complete hash-locked CPU environment:

```sh
"$LAYA_DEPLOY_ROOT/venv/bin/python" -m pip install --only-binary=:all: \
  --require-hashes -r tools/laya-cpu.requirements.txt
```

This lock stays separate from the `reef` package. It is not an optional extra in
[`pyproject.toml`](../pyproject.toml). An extra cannot apply `--require-hashes`,
and this file pins one CPython 3.14 Linux x86_64 torch wheel. Installing `reef`
itself stays standard-library only. See
[installing the reef package](development.md#installing-the-reef-package).

Other Python versions and platforms need their own compatible lock and runtime
verification. Obtain only the pinned files with the installed Hugging Face client:

```sh
export LAYA_DEPLOY_ROOT REEF_CHECKOUT
"$LAYA_DEPLOY_ROOT/venv/bin/python" - <<'PY'
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["REEF_CHECKOUT"]) / "tools"))
from laya_service import MODEL_ID, MODEL_REVISION, PINNED_FILES
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id=MODEL_ID,
    revision=MODEL_REVISION,
    allow_patterns=list(PINNED_FILES),
    local_dir=Path(os.environ["LAYA_DEPLOY_ROOT"]) / "model",
)
PY
```

Model download is a provisioning step. Normal startup and inference run offline:

```sh
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$LAYA_DEPLOY_ROOT/venv/bin/python" -B tools/laya_service.py \
  --model-path "$LAYA_DEPLOY_ROOT/model" --port "$DECISION_PORT" --threads 2
```

[reef-laya.service.example](../tools/reef-laya.service.example) is the user
unit `reef-laya.service` for the portable default layout
`%h/.local/share/reef-laya/{venv,source,model}`. It allows two CPU cores, caps
the service at 4 GiB with no swap, and bounds restart attempts. Adjust the
layout and limits explicitly for another host. Enable the user's lingering
service manager when the service must survive logout and start at boot. This
process budget does not create a shared REEF admission ledger.

`GET /health` reports readiness, the verified model, CPU device, inference
threads, process ID, startup duration and whether a forward has completed. A
loaded service is distinct from a successful inference probe. Check both during
deployment; retain the actual observed model identity in evidence.

## CPU measurements

Run the benchmark on the same Linux host as the service, using a new output path:

```sh
python -B tools/benchmark_laya.py \
  --endpoint "$DECISION_ENDPOINT" --output "$BENCHMARK_REPORT" --samples 20
```

The benchmark sends synthetic projections through the public Core adapter. It
records the first request separately, then three warmups and twenty measured
requests for each of three input lengths. Reported token usage comes from the
actual model response. Selected and abstained requests are counted and timed
separately so fast rejection cannot be mistaken for faster inference.

Latency includes request-end-to-end time and service evaluation time. RSS is
sampled every 10 ms; Linux `VmHWM` supplies the service's lifetime high-water mark,
which also includes model loading. Process CPU times exclude the client and child
processes. The report checks process identity before and after measurements and
records host memory separately. A first HTTP request is not a machine cold-start
measurement. These synthetic samples do not establish scheduling accuracy,
calibration, saturated concurrency or performance while member VMs compete for
the same CPU and memory.

The [Reef CPU measurement](local-decisions-benchmark.md) records the verified
deployment, observed latency and memory, live failure probes and evidence hashes.
