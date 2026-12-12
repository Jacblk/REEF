# REEF | D01/H9 | Member continuity when model access lapses

**2026-12-12 (Asia/Shanghai).** Michael confirmed four rules during the review
of long-running members. They apply across model providers. He explained the
purpose of FreeHand in his own words, 「（还有，我是要接入多家模型才接入freehand的）」
and 「（不希望你过于偏向chatgpt）」. An available connection does not give Core
permission to move a member's requests to it.

## 1. Confirmed decisions

### D01-030 / B97. Remove the 31-day cutoff

> 嗯按自由原则，这个31天应直接取消

A member has no age deadline. Time since registration alone cannot prevent
a member from returning to activity. This applies to existing members as
well as new births. No renewal of membership is required after a rest.

The 31 days came from the implementation in
[Core at `a211652`](https://github.com/Jacblk/REEF/blob/a211652ba175fdb8aeca2ba57900012dc3ef26e2/reef/core/_impl/runtime.py#L2309).
The old check could prevent further work while the identity stayed registered.
No earlier baseline decision required that check.

### D01-031 / B98. Pause when model access is lost

> （授权失效/订阅过期/额度耗尽时，成员只能先处于挂起状态）

If authorization fails, a subscription expires or the provider allowance runs
out, suspend the affected member's model activity pending recovery. Preserve
the identity and existing work. The interruption alone cannot start termination,
seal data, authorize deletion or create a replacement member. There is no
countdown from this pause to termination.

### D01-032 / B99. Local models have no provider allowance

> 本地模型无额度限制，授权失效可尝试自动刷新（不行就人类来恢复）

The first clause excludes a provider usage quota for local inference.
A depleted remote subscription cannot block a member using a local model.
The host still needs enough capacity to run it. A local service that requires
authentication still needs valid credentials.

### D01-033 / B100. Let a human restore access if renewal fails

The second clause of the same statement, 「授权失效可尝试自动刷新（不行就人类来恢复）」,
permits an automatic refresh where the authorization supports it. If it
cannot be refreshed, the member waits for a human to restore access.
A successful token refresh establishes neither payment nor remaining quota.

## 2. How these decisions fit the lifecycle

- **Identity and custody.** B01, B06, B17 and B29 protect continuity, human
  authority over termination and freedom to rest. B22–B24 govern resource
  commitments and custody of specific objects. They still allow explicit
  terms for those objects. B36 still distinguishes conversation history,
  lasting memory and recovery records.
- **Independent holds.** A provider refusal adds no fifth emergency condition
  to B49. Restoring a connection cannot lift an independent stop or the
  [B55 suspension](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) after
  withdrawal of a Stage A termination. Only the named human can resolve B55.
  Terminated identities stay terminated.
- **Authority and capacity.** B18 still governs authorized disclosure. B70
  keeps model credentials in Core. The host pool and serialized admission in
  [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) still apply.
  These decisions grant no additional access to a member's private data.

## 3. Implementation proposal and evidence

[PR #64](https://github.com/Jacblk/REEF/pull/64) at
[`4f70506`](https://github.com/Jacblk/REEF/commit/4f7050607dc66cb35cf5c305bc624d9555fb6076)
proposes the following behavior against `main` at `a211652`. These details
describe the reviewed revision and do not add baseline requirements.

| Case | Behavior in the proposed revision |
| --- | --- |
| Core creation, approved birth or standalone agent | Omit the member deadline. Preserve old private bindings and operation digests. Old managed records with exactly 1 MiB and 31 days cannot distinguish a manual selection from the former default. Both get the same treatment. |
| Authorized Core request with an expired OAuth access token | Try one renewal before sending, checking authority and the original account. Reads never initiate renewal. A rejected API key needs human replacement. |
| Confirmed provider refusal during inference or compaction | Keep the original turn in `auth_required` or `held`. After recovery, explicitly resume that turn and preserve completed tools. A request refused before admission has no saved turn. |
| Missing or ambiguous response | Keep an uncertain inference outcome unresolved. Do not send a replacement automatically. A generic rate limit alone does not prove exhaustion. |

An offline upgrade check created a member on the old revision and reopened the
same profile at simulated day 365 on the proposed revision. The original
creation operation returned the same ID. Private state checks, Habitat startup,
a model turn and workspace access succeeded with substituted I/O. Another
test ran a local member while a remote subscription was out of allowance.
The product suite ran 1,361 tests on each of Python 3.11 and 3.14, with 30
skips and no failures on either. These checks used no live provider or native
guest and do not establish long-term deployment readiness.

## 4. Open scope and archive

No decision sets a refresh retry schedule, an automatic provider switch,
a new billing arrangement or a resource-ledger limit. The existing 12 MiB
ledger limit remains a separate discussion. Q05 and Q27 stay open beyond
the model-access rules above. No prior confirmed principle is withdrawn.

The [previous shared documents](../Historical_Archive/D01_H9_Previous_Shared_Documents.zip)
preserve guide H116, baseline H46, register H116 and integrated design H100 at
`a91b74236e3a150ad640ac8b354f4a8d408c07a0`. The new revisions are
[H117](../00_Design_Guide.md), [H47](../01_Shared_Baseline.md),
[H117](../02_Decision_Register.md) and [H101](../03_Integrated_Design.md).
