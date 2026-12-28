# Laya CPU deployment measurement

Captured on 2026-12-04 on the Reef Linux VM. This is a synthetic performance and
interface acceptance record, not a resource-allocation accuracy evaluation.
Host-specific paths, endpoint and process identifiers are omitted from this
sanitized summary; the original JSON records are retained as local evidence.

## Configuration

- Four virtual CPUs; the guest reports AMD Ryzen 7 9800X3D hardware.
- 7,734,972,416 bytes of guest RAM; Linux x86_64, Python 3.14.4.
- Laya 0.5.12, multilingual 322M encoder, revision
  `e4e9ddf21a7b1903b7acffd8814ad4307bf63a67`.
- PyTorch 2.15.0+cpu, Transformers 5.26.0; all 45 installed runtime package
  versions and wheel digests matched the [dependency lock](../tools/laya-cpu.requirements.txt).
- CPU float32 eager path, two intra-op threads, one inter-op thread, one active
  inference. The user service has a 200% CPU quota, 4 GiB memory limit and no swap.
- Local offline inference; the temporary provisioning network tunnel was closed
  before measurements. No member model credentials were involved.

## Latency

Each row has three warmups followed by 20 measured requests and four candidates.
The first three rows use [benchmark_laya.py](../tools/benchmark_laya.py). The
near-limit follow-up repeats the same synthetic note 49 times (4,017 characters)
using the same adapter and measurement functions. Token counts include the actual
encoded state and question; they are read from the model response. Percentiles
use nearest rank. All 80 measured requests returned protocol-valid candidates.

| Input | Input tokens | Selected | End-to-end p50 (ms) | End-to-end p95 (ms) | Service p50 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| short | 139 | 20/20 | 172.1 | 179.9 | 170.5 |
| medium | 221 | 20/20 | 255.1 | 266.6 | 253.7 |
| long | 371 | 20/20 | 425.0 | 437.4 | 423.8 |
| near limit | 881 | 20/20 | 1045.4 | 1065.7 | 1043.8 |

The first request before any warmup took 202.7 ms.
Initial artifact verification and model loading took 6.11 seconds. A subsequent
service restart loaded in 2.90 seconds, with the filesystem cache already warm;
these are not machine cold-boot measurements.

## Memory and acceptance

- RSS after the three standard workloads: 1,962,315,776 bytes
  (1.83 GiB).
- Maximum RSS observed during all benchmark requests, including warmups: 2,007,101,440 bytes
  (1.87 GiB), sampled every 10 ms.
- Kernel lifetime high-water mark: 2,498,707,456 bytes
  (2.33 GiB), including model loading.
- RSS after the near-limit and failure probes: 1,938,735,104 bytes
  (1.81 GiB).

RSS is process resident memory, including shared mappings. It is distinct from
host available memory, cgroup charged memory and the configured 4 GiB ceiling.
Polling can miss a transient peak; the kernel high-water mark covers the process
lifetime and can therefore exceed the largest sampled inference value.

A live `Core.evaluate_decision` call returned a validated candidate without
changing the isolated Core profile or journals. Its member-model dependency was
inert and no Habitat was started. A token-oversized request abstained before
inference. A 100 ms client deadline discarded the late result; an immediate
request was refused while the old forward was still active, and a later request
succeeded. Restart revalidated the original five model artifacts, confirming that
loading had not rewritten the pinned tokenizer configuration.

That benchmark exercised `Core.evaluate_decision` as a preview. It did not
allocate resources, schedule fairly, or calibrate decisions. Those limits
belong to this measurement. The current execution contract is
[local decisions](local-decisions.md). These measurements do not establish
throughput under saturation or latency while member VMs and other host
workloads compete for resources. The [26 December contention runs](linux-acceptance.md#laya-under-real-contention)
measured the three standard inputs with a busy KVM guest. Their cgroup
peaks and the process RSS figures here measure different quantities.

## Original evidence identities

The complete Windows offline suite ran 1,300 tests with no failures or errors;
36 Linux/POSIX permission and native-runtime cases were skipped. The focused
adapter, service and measurement suites also passed all 34 tests on Reef Linux.
These fixture checks are separate from the real CPU inference measurements and
live failure probes above. The repository's source, dependency-direction and
documentation checks passed. The service remained ready and enabled after the
operator removed the provisioning downloads from both machines.

Raw machine evidence is retained under `.reef-core-local/laya-deployment/` and
is intentionally excluded from version control. SHA-256 identities:

- `benchmark-initial.json`:
  `e3b2907852dc9ab3ac304a32bfe54d4a3d939cc30a1e47f5876c31f4971b15df`.
- `live-acceptance.json`:
  `fb0f669be933788b6b64d686439f5143ac4aa553ada3b1aa250a24d656d63d01`.

The latter includes the exact near-limit synthetic input, per-request timings,
process identity checks, usage and failure-probe outcomes. The accompanying
`live_acceptance.py` records the additional probe procedure. The main benchmark
records UTC source timestamps and monotonic elapsed durations.
