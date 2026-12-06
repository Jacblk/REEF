# Core local decisions

Core can request a bounded, read-only judgment from a local Laya process. The
model has no member identity, guest tool catalog, credential broker or allocation
authority. Core supplies an authorized projection and an already permitted set
of candidates. A selected candidate is a suggestion; it does not reserve a slot,
change a budget or dispatch a brain turn.

This is the first implementation slice of the
[D09/H5 design](https://github.com/Jacblk/REEF/blob/7ada2fc15d03d27bf1fa986904cf6dd09d3732f3/REEF_Design_Documents/Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md).
The separate [activity admission implementation](activity-admission.md) now
supplies whole-turn account ownership, local worker permits, feasible candidate
selection, final resource rechecks and unresolved-effect accounting. The
`evaluate_decision` operation below remains read-only. The separate
[autonomous scheduler](autonomous-activity.md) requires member-owned wake rules;
configuring a decision dependency alone does not wake a resting member.

## Operator interface

`LocalDecisionAdapter` is exported from `reef.core`. It uses only the standard
library; importing Core never imports PyTorch or downloads a model. The trusted
embedding application explicitly injects the adapter:

```python
import os
from reef.core import Core, LocalDecisionAdapter

adapter = LocalDecisionAdapter(os.environ["DECISION_ENDPOINT"], timeout_seconds=30)
core = Core(os.environ["CORE_ROOT"], decision_model=adapter)
judgment = core.evaluate_decision(
    {"available_slots": 1, "oldest_eligible_request": "request_a"},
    [
        {"id": "admit_a", "description": "Admit request_a using the available slot."},
        {"id": "wait", "description": "Keep requests queued without allocating a slot."},
    ],
    purpose="resource_admission_preview",
    snapshot_revision="snapshot_1",
    policy_revision="policy_1",
)
```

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
raises `ValueError`; using Core without an injected decision model raises
`RuntimeError`. Transport or service faults return an abstention with a stable
reason. A local fault's `model` field is the expected configuration, not evidence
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
