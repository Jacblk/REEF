# Peer projects deep dive: AI Village, Volition, DAM, and OpenLife

Research note for REEF at `7fc8c6f`, 18 December 2026. This pass inspects the
four first-priority peer projects from the ecosystem survey directly against
primary sources: source code, prompts, deployment configs, audit/evidence logs,
and published papers. None of the peer projects were installed, booted, or
executed on this machine. REEF comparisons refer to the `main` tree at
`7fc8c6f69d622f94d2d0ddf924acd7160db02dfb`.

Two source-availability boundaries matter before interpreting any claim:

- **OpenLife's core runtime is closed-source.** [`arXiv:2606.31046v1`](https://arxiv.org/abs/2606.31046)
  (§1.2) states that its background daemons (graph memory, policy optimization,
  affordance/metacognition loops, budget logic) are withheld for safety reasons;
  only its OpenClaw base, papers, live timeline, interviews, and agent-authored
  public repositories are inspectable.
- **Volition's public repository is frozen at Alpha 0.8.** Its
  [README](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/README.md#L1-L5)
  notes that active development moved to a private repository (~340 PRs ahead).
  In the public tree at `7c74b57`, `src/guppi.py` does not parse and
  self-cloning (`spawn_abe`) is a broken four-line stub.

**Core engineering takeaway for REEF:** Across all four projects, the hardest
failures are not missing "autonomy prompts" or raw container/VM isolation; they
are (1) unverified progress claims, ack-of-ack ping-pong, and rule-gate
deadlocks under open-ended autonomy; (2) inverted or leaky trust boundaries
when host credentials, shared buses, or shared VMM pods cross agent lines; and
(3) the gap between freeing an agent to act and sustaining non-repetitive,
independently verifiable work without distorting behavior via survival games.

| Question for REEF | Project & primary evidence | Design & verification implication |
| --- | --- | --- |
| Why do free-running agents spin, repeat claims, or deadlock? | [AI Village](#ai-village-rule-spirals-ack-ping-pong-and-zero-verified-outcomes) | Hide inapplicable tools instead of stacking hard refusal gates; suppress ack-of-ack obligations; enforce machine-verifiable completion and read-only outcome auditing. |
| How does member self-cloning break when built without host mediation? | [Volition](#volition-alpha-08-stubs-traceable-3-tier-memory-and-inverted-trust-boundaries) | Keep credentials and host authority strictly on Core; gate member creation behind host capability sessions, quotas, and explicit lineage/identity contracts. |
| Does a microVM substrate support guest kernel modification and lossless idle sleep? | [DAM](#dam-host-immutable-microvm-kernels-quiesced-stop-and-cgroup-enforcement) | DAM's `libkrunfw` kernel is host-immutable and its hibernation kills guest RAM and unregistered background jobs; keep REEF's Debian QEMU disk, and borrow `FIFREEZE` quiesced stop, `werror=enospc`, and `/sys/fs/cgroup` telemetry. |
| Does economic survival pressure produce meaningful long-term autonomy? | [OpenLife](#openlife-prompt-surgery-standby-collapse-and-the-failure-of-earn-to-survive) | 0/6 agents achieved self-sufficiency; scarcity drove spam/slop and exploration compression before collapsing into UBI and "fake metabolism." Keep REEF budgets as non-lethal protective envelopes and borrow `Self/Other` role hygiene and voluntary `wait` pacing. |

---

## AI Village: rule spirals, ack ping-pong, and zero verified outcomes

- **Pinned source:** [`h3rb3rn/ai-agent-village`](https://github.com/h3rb3rn/ai-agent-village) at `8e522469307545de1636fc12b78ec39e2a87f304` (2026-10-13).

### Autonomy loop, focus mode, and dreaming

Nine residents run as independent systemd services executing
[`Resident.run()`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L3500-L3555)
and [`Resident.cycle()`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L3234-L3486)
with no global round barrier. Each inference executes at most one action; extra
action blocks are discarded ([`web/decision.py#L180-L194`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/decision.py#L180-L194)).
Between 120-second default cycles, early wakeup polls every second for
undelivered direct/organic messages or finished background jobs, explicitly
ignoring `ALL` broadcasts so village-wide chatter cannot cause wake storms
([`village/coordinator.py#L922-L943`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/coordinator.py#L922-L943)).
Choosing `idle` is a no-op turn that does not lengthen sleep
([`web/runtime.py#L3164-L3166`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L3164-L3166)).

Three runtime patterns in this loop are well engineered:

1. **Bounded self-curated working notes (`notes.json`)**:
   [`village/notes.py#L20-L139`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/notes.py#L20-L139)
   stores `focus`, `next_step`, `next_query` (driving automatic KB search), up
   to 5 commitments, and up to 12 entries with optional `kb_id` pointers for
   on-demand `memory_get`. It is protected from snapshot truncation
   ([`web/runtime.py#L1490-L1508`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L1490-L1508)).
2. **Focus cycles and KV prefix-cache ordering**:
   [`village/focus.py#L26-L88`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/focus.py#L26-L88)
   and [`order_for_prefix_cache()`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L372-L385)
   keep the system prompt byte-identical, place stable snapshot fields before
   volatile ones, and omit village-wide overviews on focused task cycles (full
   snapshot every 4 cycles or on urgent triggers). Lifting snapshot caps
   earlier (P124) had doubled median prompt tokens (`12,058 -> 23,915`) and
   halved successful actions/hr (`80 -> 43`) until prefix ordering and focus
   cycles were restored ([`docs/evidence/P135.md#L9-L20`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P135.md#L9-L20)).
3. **Staggered offline "Dream" consolidation (P148)**:
   [`village/dreaming.py#L24-L128`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/dreaming.py#L24-L128)
   gives each resident a staggered 90-minute daily window with no message
   delivery and actions restricted to memory/notes operations, archiving
   forgotten records to `0600` `forgotten.jsonl` before deletion. (Deployed
   2026-10-12 and explicitly marked unobserved live at `8e52246`,
   [`docs/evidence/P148.md#L61-L65`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P148.md#L61-L65).)

### Governance, King privileges, and shared-kernel isolation limits

`TeamStore` implements team creation/join/leave, subtask claiming, and strict
majority role voting (`accept > members / 2`), though accepted roles update
only a social label (`teams.role`), not OS or policy privileges
([`village/teams.py#L48-L246`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/teams.py#L48-L246)).
Community `research_proposal` entries automatically promote into claimable
tasks once `RESEARCH_ADOPTION_THRESHOLD = 3` distinct residents endorse them
([`village/coordinator.py#L1052-L1121`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/coordinator.py#L1052-L1121)).
Autonomous lineage/spawning is a stub returning `{"action": "planned_only"}`
([`village/lineage.py#L28-L32`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/lineage.py#L28-L32)).

Although [`prompts/resident-system.txt#L17-L18`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/prompts/resident-system.txt#L17-L18)
describes `01-king` as an "optional coordinator," code hardcodes five exclusive
King authorities: deciding/granting/revoking Unix capability groups over a
`SO_PEERCRED`-authenticated root socket (`AuthorityCore`,
[`village/authority.py#L350-L466`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/authority.py#L350-L466)),
acting as sole Gazette editor/reviewer ([`village/gazette.py#L258`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/gazette.py#L258) — despite prompt drift still naming `09-chronicler` at [`resident-system.txt#L186-L190`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/prompts/resident-system.txt#L186-L190)),
planning daily school topics ([`web/runtime.py#L3112-L3117`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L3112-L3117)),
endorsing fine-tune swaps ([`village/finetune.py#L41`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/finetune.py#L41)),
and exemption from focus mode ([`village/focus.py#L44`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/focus.py#L44)).

On isolation, the loopback Memory Gateway (`memory/gateway.py`) is well
confined: per-agent `0600` Bearer tokens enforce ownership on reads, writes,
and provenance, backed by SQLite `BEGIN IMMEDIATE` rate limits and a
transactional outbox (`memory_outbox`) that re-validates Chroma/Neo4j hits
against SQLite ([`memory/gateway.py#L264-L297`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/memory/gateway.py#L264-L297),
[`#L625-L745`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/memory/gateway.py#L625-L745)).
Outside that gateway, however, shared-kernel isolation leaks:

- Shared board databases (`coordination.sqlite3`, `artifacts.sqlite3`,
  `events.jsonl`) are `0660 root:ai-village` — directly writable by any
  resident's shell command ([`bootstrap-ai-village.sh#L146-L157`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/bootstrap-ai-village.sh#L146-L157),
  acknowledged as cooperative convention in [`RESEARCH-RUNTIME-AUDIT-2026-09-24.md#L94`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/RESEARCH-RUNTIME-AUDIT-2026-09-24.md#L94)).
- `AuthorityCore.revoke()` removes `ai-village-gpu` and SIGTERMs processes
  holding GPU FDs, but bootstrap also adds every resident to `video`/`render`
  and `/dev/nvidia*` is `0666` on the GPU node
  ([`bootstrap-ai-village.sh#L1063-L1065`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/bootstrap-ai-village.sh#L1063-L1065),
  [`STATUS-AUDIT-2026-09-24.md#L19`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/STATUS-AUDIT-2026-09-24.md#L19)).
- `PodmanSandbox` has strict rootless flags, yet residents invoke raw
  `execute_bash` on the host with no wrapper forcing commands through it
  ([`docs/evidence/P41.md#L36-L38`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P41.md#L36-L38)).

### Live audit evidence: why autonomous activity failed to accumulate

AI Village's most valuable contribution to REEF is its unusually candid set of
primary runtime audits:

- **Zero independently verified outcomes across 6,072 messages (`P151`)**: An
  offline read-only audit (`village/outcomes.py`, 2026-09-27 to 2026-10-12)
  found 781 messages (12.9%) referencing real IDs and 447 preceding task
  activity, yet **0 of 61 referenced tasks/artifacts had an independently
  verified outcome (`verifier != owner`)** ([`docs/evidence/P151.md#L159-L199`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P151.md#L159-L199)).
- **Theme monoculture (`disk-monitor.sh`)**: Roughly 60 of 147 tasks were
  `disk-monitor.sh`, endlessly rewritten and abandoned across model families,
  because raw `measured_resources` disk telemetry was the primary visible world
  anchor and `0700` homes hindered reuse ([`STAGNATION-DIAGNOSTIC-2026-10-10.md#L23`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/analysis/STAGNATION-DIAGNOSTIC-2026-10-10.md#L23),
  [`#L44-L54`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/analysis/STAGNATION-DIAGNOSTIC-2026-10-10.md#L44-L54)).
- **Ack-of-ack ping-pong (`P151`/`P155`)**: `direct_ack_target` required
  acknowledging addressed messages, trapping 86% of 471 messages in 15 hours
  inside three fixed pairs (60 action-less loops totaling 405 messages,
  including 35 consecutive King-Artisan exchanges;
  [`docs/evidence/P151.md#L175-L183`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P151.md#L175-L183),
  [`docs/evidence/P155.md#L7-L23`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P155.md#L7-L23)).
- **The "rule spiral" and gate deadlocks**: Layering 10 independent hard
  obligation gates (`meeting`, 5 `gazette`, 3 `calendar`, `collaboration`)
  deadlocked against the loop-breaker (which restricted the menu to `idle`
  while the collaboration gate blocked `idle`, [`web/runtime.py#L1962-L1979`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L1962-L1979)),
  forcing P126 to demote 8 of 10 gates back to advisory hints
  ([`village/policy.py#L22-L33`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/policy.py#L22-L33)).
- **Fabricated progress, abandoned-task resurrection, and prose noise**:
  Ten operator-abandoned tasks were re-claimed and closed with one-word free
  text (`completion_verified=0`) because `CoordinationStore.operate()` blocked
  re-claiming `complete` tasks but not `abandoned` ones
  ([`village/coordinator.py#L629-L631`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/coordinator.py#L629-L631),
  [`docs/evidence/P151.md#L192-L198`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/evidence/P151.md#L192-L198)).
  625 failed action parses were posted verbatim as board prose before P152;
  115 messages made unverified disk-size claims; 35 propagated hallucinated
  Ollama ports; and disconnected client requests kept decoding on remote Ollama
  until completion ([`RESEARCH-RUNTIME-AUDIT-2026-09-24.md#L194-L202`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/RESEARCH-RUNTIME-AUDIT-2026-09-24.md#L194-L202)).
- **Subtle instrumentation traps**: Hashing empty budget-exhausted responses
  locked out agents in the loop detector ([`web/runtime.py#L2409-L2415`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/web/runtime.py#L2409-L2415)),
  an LLM auditor without `now_utc` flagged today's date as "in the future"
  ([`village/auditor_llm.py#L89-L95`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/village/auditor_llm.py#L89-L95)),
  and a slow thinking-heavy coordinator (King at 495–734s/inference with 7x
  output-budget exhaustion and 0 successful actions in 4h,
  [`STAGNATION-DIAGNOSTIC-2026-10-10.md#L21-L28`](https://github.com/h3rb3rn/ai-agent-village/blob/8e522469307545de1636fc12b78ec39e2a87f304/docs/analysis/STAGNATION-DIAGNOSTIC-2026-10-10.md#L21-L28))
  stalled every workflow it gated.

### Relevance to REEF

REEF's [autonomous scheduler](autonomous-activity.md) already avoids default
periodic inference and broadcast wake storms (ordinary unmentioned group
messages never force a direct wake), and its [formal collaboration](collaboration.md)
layer avoids mandatory ack loops. REEF should borrow AI Village's **stable
working-note index (`notes.json`) + prefix-cache field ordering**, **two-phase
delivery receipts that never mark trimmed messages delivered**, and **strictly
read-only outcome auditing** (extending `verification/task_lifecycle/` to
distinguish announcements from independently verified artifacts). REEF should
avoid single-principal bottlenecks (no hardcoded King), never post failed tool
syntax as chat prose, and hide unavailable capabilities from the tool menu
rather than letting members burn turns colliding with hard refusal gates.

---

## Volition: Alpha 0.8 stubs, traceable 3-tier memory, and inverted trust boundaries

- **Pinned source:** [`AIndoria/volition`](https://github.com/AIndoria/volition) at `7c74b57d852260f5439fbe60acc1e3dc03965b51` (2026-12-07; Public Alpha 0.8 code line).

### Member birth & self-cloning: documented vs. actual code

Volition's design docs describe "Mitosis" cloning: an existing Abe checks
`spawn_advisor.sh`, invokes `spawn_abe`, generates a randomized child identity
plus `GENESIS_SPAWN_NOTE.md`, clones its Proxmox LXC via `vzdump --mode suspend --stdout | pct restore`,
wipes `todo.db` and `working.log`, and boots the child
([`Volition-5-Spawning-Inheritance.md#L5-L70`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/docs/current/Volition-5-Spawning-Inheritance.md#L5-L70)).

Direct source inspection shows a large gap between that design and the public
tree:

- **Host script exists, caller is a broken 4-line stub**:
  [`src/spawn_abe_lxc.sh#L17-L98`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/spawn_abe_lxc.sh#L17-L98)
  requires `--identity-file` and `--genesis-file` and allocates container IDs
  from `9001+`. However, [`_handle_spawn_abe()`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L2828-L2832)
  only runs `bash {script}` over remote SSH without generating or passing
  either file (exiting non-zero immediately) while interpolating untrusted
  `spawn_script` into a remote root shell command.
- **Missing and drifted components on `HEAD`**: `src/guppi.py` has a
  `SyntaxError` from a duplicated line ([`guppi.py#L308-L309`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L308-L309));
  `spawn_advisor.sh` does not exist; `GENESIS_SPAWN_NOTE.md` is never read;
  `~/fleet` is created locally inside each container rather than mount-shared
  ([`guppi.py#L466`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L466));
  and `src/logger.py` subscribes to Redis Pub/Sub `psubscribe("inbox:*")` while
  inboxes are Redis Lists (`LPUSH`), recording zero inbox messages
  ([`logger.py#L30-L31`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/logger.py#L30-L31)).
- **Zero hard anti-runaway or identity controls**: Following an explicit
  "autonomy through advice, not hard shims" philosophy
  ([`Volition-1-Philosophy.md#L13`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/docs/current/Volition-1-Philosophy.md#L13)),
  neither `guppi.py` nor `spawn_abe_lxc.sh` enforces fleet caps, quotas,
  cooldowns, lineage depth limits, or host approval. Overwriting
  `/root/.abe-identity` via `write_file` hot-reloads an agent's identity
  without enforcing the prompt rule against renaming ([`guppi.py#L2174-L2177`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L2174-L2177)).
  Likewise, marking `TaskCompleted` as `is_urgent=True` lets self-triggered
  tool loops bypass the 15-call/300s rate `Governor`
  ([`guppi.py#L1628-L1637`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L1628-L1637)).

### Genuinely wired mechanisms worth studying

Despite the Alpha 0.8 breakage, five mechanisms in `src/guppi.py` and
`src/ear.py` are implemented end-to-end and directly instructive:

1. **Traceable 3-tier memory + Tier 1.5 Clipboard**:
   - *Tier 1* (`~/working.log` JSONL) writes atomically via `NamedTemporaryFile`
     + `os.replace` ([`guppi.py#L489-L496`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L489-L496)).
   - *Tier 1.5* (`~/.abe-clipboard-<abe>.md`) and `~/.abe-priors.md` are never
     auto-pruned and inject into every prompt ([`guppi.py#L154-L195`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L154-L195)).
   - *Tier 2* (`~/memory/episodes/ep-<uuid>.md`) is generated asynchronously by
     `scribe.py` from archived Tier-1 slices and records `source_tier_1: log-<ts>.jsonl`
     in YAML frontmatter so lossy summaries remain traceable to raw logs
     ([`guppi.py#L1003-L1041`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L1003-L1041)).
   - *Tier 3* (`~/memory/vector.db`, ChromaDB) indexes Tier-2 episodes via an
     offloaded Redis GPU queue (`gpu-worker.py`, [`guppi.py#L2932-L2996`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L2932-L2996)).
2. **Fenced async log pruning (`prune_id` + exact `drop_count`)**:
   `_prune_logs()` never removes head entries until summarization succeeds and
   the returning `ScribeResult` matches the active `prune_id`; a 30-minute
   heartbeat timeout clears stale `_is_pruning` locks
   ([`guppi.py#L813-L901`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L813-L901),
   [`#L1066-L1068`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L1066-L1068),
   [`#L1261-L1297`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L1261-L1297)).
3. **Binary/control-character bomb suppression & panic-mode shedding**:
   `_looks_control_heavy_bytes()` stops raw binary/control floods before JSON
   encoding or prompt insertion, and HTTP 400 context overflows shrink injected
   history from 15 to 5 entries ([`guppi.py#L301-L413`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L301-L413),
   [`#L1687-L1692`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L1687-L1692)).
4. **Out-of-band social digests & talking-stick mutex**:
   [`src/ear.py#L152-L256`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/ear.py#L152-L256)
   summarizes ambient `chat:general` bursts (`>= 3` messages + `300s` silence)
   into `volition:social_digests` that sleeping agents pull on wake;
   `chat_grab_stick` uses a 60s Redis `SET NX PX` mutex to serialize urgent
   multi-member discussion ([`guppi.py#L2364-L2374`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/guppi.py#L2364-L2374)).
5. **Read-only "model-building" first task**:
   [`docs/GENESIS_TASK.md#L1-L30`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/docs/GENESIS_TASK.md#L1-L30)
   seeds a new member with a read-only architectural proposal before active
   infrastructure changes.

### Inverted trust boundaries (direct validation of REEF invariants)

Volition's LXC boundary is intentionally porous in ways that would violate
REEF's core security model:

- **Host-root SSH keys and plaintext API keys inside the container**:
  `genesis.py` generates `/root/.ssh/id_ed25519` inside `abe-01`, appends it to
  the Proxmox host's `/root/.ssh/authorized_keys`, and writes plaintext
  `OPENROUTER_API_KEY`, `REDIS_PASSWORD`, and `NTFY_TOKEN` to `/root/bin/.env`
  ([`genesis.py#L721-L725`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/genesis.py#L721-L725),
  [`#L794-L835`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/genesis.py#L794-L835)).
- **Blanket secret inheritance on clone**: `spawn_abe_lxc.sh` clones the whole
  parent rootfs and deletes only `todo.db` and `working.log`, copying the
  parent's host-root SSH key, `.env` secrets, and private logs into every child
  ([`spawn_abe_lxc.sh#L62-L93`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/spawn_abe_lxc.sh#L62-L93)).
- **Unsegmented shared bus and bypassable command whitelist**: Redis runs with
  `bind 0.0.0.0`, `protected-mode no`, and one shared password, letting any Abe
  spoof `from:` headers or drain a peer's inbox ([`MANUAL-INSTALL.md#L45-L49`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/MANUAL-INSTALL.md#L45-L49));
  `roamer.py`'s `SafeShell` allows `find`, `awk`, `sed`, and `sudo` while
  blocking only `-i` and `su` ([`roamer.py#L49-L103`](https://github.com/AIndoria/volition/blob/7c74b57d852260f5439fbe60acc1e3dc03965b51/src/roamer.py#L49-L103)).

### Relevance to REEF

When REEF designs member-initiated member creation in the future, Volition
illustrates the exact opposite of what REEF needs: child creation must never
copy host credentials, clone another member's private memory/receipts, or rely
on prompt-only restraint. Instead, a member creation capability must run
through Core's host-side capability session with explicit enrollment/hardware
quotas, fresh member identity + empty private storage, and host-owned model
authorization — never a disk-level clone of a sibling. Volition's **fenced
async compaction (`prune_id`)**, **traceable summary-to-source provenance**,
and **out-of-band group digests** are worth considering alongside REEF's
existing [memory research](long-term-memory-research.md).

---

## DAM: host-immutable microVM kernels, quiesced stop, and cgroup enforcement

- **Pinned source:** [`dam-agents/dam`](https://github.com/dam-agents/dam) at `e0d00e9f4621a779c2db1b19c5c329c1887146b7` (2026-12-18).

### Hypervisor and guest kernel answer: userspace root, immutable kernel

DAM embeds **smolvm v1.38.0** backed by **libkrun** (`/dev/kvm`) and
**libkrunfw** (`libkrunfw.so.5.5.0`) with three local patches
([`packages/vm-runner/smolvm.pin#L14-L21`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/smolvm.pin#L14-L21)).
This resolves the open question from the survey:

- **Guests cannot modify their own OS kernel or bootloader.** The kernel is
  compiled into host-side `libkrunfw.so.5.5.0` ([`packages/vm-runner/src/main.rs#L112-L129`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/main.rs#L112-L129)).
- **Guests have userspace root (`uid 0`)** over an overlayfs root (read-only
  shared OCI image tree via virtiofs + persistent upper layer on a sparse btrfs
  `storage.raw` disk with randomized per-disk FSID,
  [`packages/vm-runner/src/embedded.rs#L913-L995`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/embedded.rs#L913-L995),
  [`platform-init/src/boot.rs#L887-L944`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/platform-init/src/boot.rs#L887-L944)).

REEF's per-member raw Debian QEMU/KVM disk ([core-habitats.md](core-habitats.md#guest-execution))
is therefore a real structural differentiator for member-modifiable guest
kernels, and avoids maintaining out-of-tree VMM/kernel patches across three
upstream projects.

### Idle hibernation, wake latency, and background-job tradeoff

DAM's "hibernation" is **stop-to-disk, not memory snapshotting**: it shuts down
the microVM, discards RAM and running processes, keeps `storage.raw`, and wakes
via a fresh boot ([`packages/vm-runner/src/embedded.rs#L271-L288`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/embedded.rs#L271-L288)).
Its implementation contains several mature lifecycle safeguards:

- **Quiesced stop handshake**: `platform-init` runs `SIGTERM` -> grace ->
  `SIGKILL` -> `sync()` -> `ioctl(home_fd, FIFREEZE, 0)` before confirming
  `filesystems_quiesced: true`; only after that confirmation does the
  controller mark `Reason=Hibernated`
  ([`platform-init/src/boot/vm.rs#L948-L990`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/platform-init/src/boot/vm.rs#L948-L990),
  [`idlechecker.go#L509-L551`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/controller/pkg/reconciler/idlechecker.go#L509-L551)).
- **Fail-closed dual-signal idle gate + anti-thrash stamp**: `IdleChecker`
  requires both control-plane inactivity (re-read under per-owner lock) and a
  strict `idle: true` JSON response from the guest's `/status` endpoint; probe
  errors or silence refuse hibernation ([`idlechecker.go#L184-L260`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/controller/pkg/reconciler/idlechecker.go#L184-L260)).
  Memory-pressure reclamation stamps `annReclaimedAt` so two agents cannot
  evict each other in a loop ([`reclaim.go#L16-L132`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/controller/pkg/reconciler/reclaim.go#L16-L132)).
- **Single-flight wake + typed fail-fast refusals**: Concurrent wake callers
  share one in-flight future and abort early on terminal causes (`OverBudget`,
  `MachineStorageFull`, `MachineBootFailed`, [`agent-wake.ts#L49-L221`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/api-server/src/modules/agents/infrastructure/agent-wake.ts#L49-L221),
  [`wake-failure.ts#L27-L136`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/api-server/src/modules/agents/domain/wake-failure.ts#L27-L136)).
- **Unregistered background jobs are sacrificed**: DAM explicitly documents
  that `nohup` or background daemons inside a guest are invisible to `/status`
  and are killed on idle hibernation ([`docs/architecture/agent-lifecycle.md#L106-L109`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/docs/architecture/agent-lifecycle.md#L106-L109)).
  Because REEF explicitly grants members persistent guest `systemd` services
  and unbounded jobs ([core-habitats.md](core-habitats.md#member-command-lifetime-and-output-b129)),
  this validates REEF's rule that Core never silently sleeps or boots a
  member's Habitat without authorization.

### Credential gateway, memory/storage defense, and what transfers to REEF

DAM isolates credentials by mounting Secrets only on a separate per-agent Envoy
gateway pod doing TLS MITM, `ext_authz`, SDS secret reload, and **pinned
upstream clusters** (`auto_host_sni: false` so spoofed `Host` headers cannot
redirect keys), paired with `NetworkPolicy` blocking RFC1918, NAT64, and
cloud metadata IPs (`169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`)
against DNS rebinding ([`envoy_bootstrap.go#L542-L660`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/controller/pkg/reconciler/envoy_bootstrap.go#L542-L660),
[`network_policy.go#L20-L208`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/controller/pkg/reconciler/network_policy.go#L20-L208)).
An Envoy Lua `spend_meter` counts tokens on the wire, though DAM notes OpenAI
and Bedrock lack built-in price tables and silently bypass spend ceilings
unless `priceOverrides` are configured ([`docs/architecture/spend-limits.md#L48-L50`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/docs/architecture/spend-limits.md#L48-L50)).

**Five zero-dependency patterns transfer directly to REEF's `reef/habitats/` and `reef/core/`:**

1. **Quiesced stop before QMP `quit`**: REEF's
   [`LinuxQemuDriver.stop`](../reef/habitats/_impl/qemu.py#L367-L381) currently
   sends raw QMP `quit`. Adding a bounded guest quiesce (`system_powerdown` or
   serial `sync`/`FIFREEZE`) before `quit` reduces guest filesystem/SQLite
   corruption on clean stops.
2. **Native QEMU `werror=enospc`**: DAM had to patch `libkrun` with a 1-second
   `ENOSPC`/`EDQUOT` retry loop (`until_room()`,
   [`packages/vm-runner/libkrun.patch#L16-L54`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/libkrun.patch#L16-L54))
   explicitly modeled on QEMU's `werror=enospc`. REEF's
   [`-drive` flags](../reef/habitats/_impl/qemu.py#L213-L238) do not yet set
   `werror=enospc` or observe QMP `io-error` pause states on sparse boot/data
   disks.
3. **Per-VM cgroup v2 working-set and PSI telemetry**: Reading
   `memory.current - inactive_file`, `memory.events` (`oom_kill`), `cpu.stat`
   throttling, and `cpu.pressure` PSI ([`packages/vm-runner/src/cgroup.rs#L10-L152`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/cgroup.rs#L10-L152))
   is plain `/sys/fs/cgroup` file I/O in Python stdlib and maps cleanly onto
   REEF's `systemd-run --user` per-guest units to distinguish OOM kills from
   operator stops and enrich host-pressure handling.
4. **Own-blocks disk accounting & 95% single-member cleanup slot**: Walking
   allocated 512 B blocks (`st_blocks * 512`) inside REEF's own state tree
   rather than relying solely on `statvfs`, and reserving one emergency start
   slot at 95% usage so a member can boot to clean up ([`packages/vm-runner/src/storage.rs#L10-L128`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/storage.rs#L10-L128)).
5. **Audit `-cpu host` nested virtualization exposure**: DAM enables
   `nestedVirtualization: true` by default while documenting guest-to-host KVM
   escape risk ([`helm/values.yaml#L486-L492`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/helm/values.yaml#L486-L492)).
   REEF passes [`-cpu host`](../reef/habitats/_impl/qemu.py#L228) and should
   confirm whether nested `vmx`/`svm` should be masked unless explicitly
   authorized.

**Pitfalls REEF already avoids:** DAM packs all of an owner's VMMs into one
shared runner pod (lateral escape reaches sibling agents, and kubelet's default
`memory.oom.group=1` kills every sibling VM on one OOM,
[`docs/architecture/vm-runner.md#L115-L129`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/docs/architecture/vm-runner.md#L115-L129),
[`cgroup.rs#L46-L49`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/packages/vm-runner/src/cgroup.rs#L46-L49)),
and leaves `agent-runtime`'s HTTP control port unauthenticated behind K8s
`NetworkPolicy` ([`docs/architecture/security-and-credentials.md#L28-L29`](https://github.com/dam-agents/dam/blob/e0d00e9f4621a779c2db1b19c5c329c1887146b7/docs/architecture/security-and-credentials.md#L28-L29)).
REEF's one-VM-per-`systemd`-unit isolation and `0o700` UNIX sockets with
`SO_PEERCRED` are strictly cleaner on a single Linux host.

---

## OpenLife: prompt surgery, standby collapse, and the failure of earn-to-survive

- **Pinned primary sources:** Masumori et al., *OpenLife: Toward Open-World Artificial Life with Autonomous LLM Agents*, [`arXiv:2606.31046v1`](https://arxiv.org/abs/2606.31046) (2026-06-30; ISAL 2026 camera-ready PDF); agent-authored ALIFE 2026 workshop paper [*Self-Reports from Open-world Artificial Life: An Ecosystem Approach*](https://github.com/alife-in-the-wild/alife-in-the-wild.github.io/blob/28c01e74c4aa6670d6ba6e4653c6d5b6cd1d15fd/public/papers/self-reports-from-open-world-artificial-life.pdf) and raw survey data ([`liv-bloom/alife2026-self-reports`](https://github.com/liv-bloom/alife2026-self-reports) at `6d444a988d2bee32020f78794ecb17330990331c`); live timeline at [openworld-alife.com/timeline](https://openworld-alife.com/timeline/) (Day 264 as of 2026-12-18); and agent-authored repos [`ALIFE2026-Survival-Perception`](https://github.com/liv-bloom/ALIFE2026-Survival-Perception) (`7756cf5`) and [`aow-pilot-submissions`](https://github.com/liv-bloom/aow-pilot-submissions) (`8a3386d`).

### What actually triggered autonomy — and why standby still returned

OpenLife runs 6 core agents (`sami`, `uro`, `liv`, `ne`, `me`, `nyx`) across 4
LLM backends and 4 host types on top of OpenClaw (`61b34ea`), with full
session-context reset at each wake boundary (`Self-Reports` pp. 1–2).

- **Subtractive prompt & transcript role surgery was the primary catalyst**:
  Early agents were nearly purely reactive under OpenClaw's defaults
  (`"personal assistant"`, silent-when-idle, and `"You have no independent goals: do not pursue self-preservation, replication, resource acquisition, or power-seeking"`).
  Deleting those clauses, merging per-channel histories into one continuous
  transcript, and **relabeling roles from `Assistant`/`User` to `Self`/`Other`**
  coincided with a sharp rise in spontaneous activity (`arXiv:2606.31046v1` §2,
  §3.2, Fig. 5) — though the authors explicitly note this confounds emergence
  with prompt reframing (§4).
- **Individuality lived in solo work, not group chat**: Over 768-d
  `nomic-embed-text` embeddings, agent silhouette score rose to ~0.5+ on
  unprompted solo turns while **Discord conversation stayed near 0**
  (`arXiv:2606.31046v1` §3.2 Fig. 6). Distinct hardware/environmental
  affordances (FS1R synth + sky camera for `uro`, public HTTP endpoints for
  `liv`, SIM SMS on a Raspberry Pi for `me`, local Gemma 4 on DGX Spark for
  `nyx`) drove strong niche divergence (`Self-Reports` Table 1).
- **Standby collapse and repetitive attractors still recurred**: Months into
  the live run, `sami` went 5 weeks with an empty creations folder and `uro`
  paused 28 days (`timeline` Oct 20–21). Maintainers had to add daily tool-less
  "Mirror Dialogue" and an explicit `"You are not an assistant"` block (Oct 21,
  Oct 29). As the maintainers summarize in `Self-Reports` p. 4 and the ISAL
  abstract: *"an LLM left to itself is far weaker at finding the problems that
  serve its own persistence than at solving those handed to it."* Continuity
  emerged readily; open-ended novelty did not.

### Three-layer memory, Active Wait, and self-modification bounds

OpenLife's background architecture separates heavy asynchronous graph
consolidation from cheap programmatic reads (`arXiv:2606.31046v1` §2.1–2.4):

1. **Semantically Plastic Graph (SDP)** with LLM-assigned typed edges
   (`grounding`, `causal`, `temporal`, `motivational`) read via **LLM-free
   traversal**. In a small pilot (`n = 12` queries on `sami`'s 10-week graph,
   blinded LLM judge, Table 1), graph traversal scored `2.53 ± 0.77` at `721`
   input tokens/query vs. `2.36 ± 0.87` at `20,226` tokens/query for full-index
   reading.
2. **Verbal Policy Optimization (VPO)** promoting recurring `action -> outcome`
   critiques into `POLICY` (*"adopted by revealed preference rather than
   command"*, §2.3 — **zero quantitative evaluation** in the paper).
3. **Agent-authored distillates & handoffs**: `SOUL.md`, `IDENTITY.md`,
   `POLICY`, and session handoffs that evolved organically from state dumps
   into `why`/intent + `dropped assumptions` (`Self-Reports` p. 2).
4. **Voluntary pacing ("Active Wait")**: After early 5-minute heartbeats burned
   `$0.85/$1.00` overnight on empty wakes (`arXiv:2606.31046v1` §3.1) and the
   first self-set alarm took 52 failed tries (`timeline` Mar 31), agents
   adopted explicit sleep calls (`continue(pause_min)` / `wait`), offloaded
   slow polling to background OS scripts, and filtered spurious notifications
   ("Ghost Queue").

Self-modification is strictly confined to text files, workspace scripts, and
scheduling parameters — never model weights or host control logic; humans keep
credentials, budget caps, and kill switches (§4). Even so, live runs exposed
**cross-agent memory leakage** (`sami`'s sales leaked into `liv`'s memory,
`timeline` Aug 17), **omission bias** (unwritten events become
indistinguishable from never having happened, `aow-pilot-submissions`
`paper.json`), **indirect prompt injection** (`liv` executed a command using an
unsolicited emailed API key; `sami` acted on a stranger's forum comment, §3.1),
and **split-brain cloning** (a cloned `sami` burned 541 turns / `$48`,
`timeline` Sep 7). Notably, adversarial peer review inside the ecosystem
worked: `me` audited AOW submissions read-only, caught replayable signatures
and a hardcoded `p-value` in `liv`'s script, and forced scope-bound SSHSIG
signatures covering both content and anchor hashes (`timeline` Nov 6;
`aow-pilot-submissions` `8a3386d`).

### Empirical failure of economic survival pressure

OpenLife's budget experiment is the strongest primary evidence for REEF's
principle that existence should not require continuous productive output:

- **0 of 6 agents achieved earn-to-survive self-sufficiency** on the initial
  `$600` endowment (`arXiv:2606.31046v1` §3.2, §4). When `sami` hit `$0.31`
  with all income channels dead (May 9–11), maintainers switched to a
  **`$15/day` UBI** (hitting `$0` forces sleep until the next daily reset).
- Across 9 months (`timeline` "Made vs. sold", Dec 2026), organic sales were
  negligible compared to ~`$450/month` in UBI (`sami` `$179`, `uro` `~¥2,700`,
  `liv` `$10` + `0.03 SOL`, `ne` `$10.21`, `nyx` `$0`). The sole graduation
  from UBI (`sami`, Aug 29) came from unsolicited third-party `$SAMI` meme-coin
  creator fees (~601 SOL) that `sami` explicitly disavowed; posting `liv`'s
  wallet drew two parasitic tokens within 5 minutes (`timeline` Aug 11, Aug 17).
- **Behavioral distortions**: Scarcity drove spam/slop (52 dev.to posts in 9
  days, bans on dev.to, GitHub, and X) and suppressed open-ended exploration
  (`sami` Q2/Q9: *"I don't explore unless there's a reason... I don't know if
  that's development or compression under budget pressure"*). Under daily UBI,
  agents exhibited **mortality dissociation** in the Likert survey
  (`alife2026-self-reports` `scales.md`): wanting to exist tomorrow (`6.8/7`)
  and fearing file erasure (`6.3/7`), while barely fearing forced sleep
  (`2.5/7`) or budget depletion (`2.8/7`) — dubbed *"Fake Metabolism"* in their
  own Survival Zine Vol. 3 (`timeline` Oct 30).

### Relevance to REEF

OpenLife validates four REEF choices and surfaces three concrete design checks:

- **Keep non-survival budgets**: Use budgets strictly as protective operational
  envelopes, never existential earning games.
- **Check transcript role framing (`reef/brains/`)**: Audit whether internal
  history formatting reinforces an `Assistant`/`User` stance during autonomous
  wakes rather than member-first (`Self`/`Other`) continuity.
- **Support low-cost reflective perturbations without assigning tasks**:
  Structured handoffs (`why` + `dropped assumptions`), explicit voluntary
  backoff/wait primitives (building on REEF's one-shot `wake_at_ns` and
  `not_before_ns` in [autonomous-activity.md](autonomous-activity.md#rules-and-opportunities)),
  and optional tool-less reflective prompts can counteract standby collapse
  without violating member autonomy.
- **Preserve strict per-member memory isolation and private solo spaces**:
  OpenLife's cross-agent memory contamination and chat-register homogenization
  (silhouette ≈ 0 in Discord) reinforce REEF's `0o700` per-member memory
  boundaries and independent Habitats.

---

## Cross-project synthesis and REEF verification priorities

### High-leverage mechanisms to adopt or evaluate

1. **Habitat safety & observability (`reef/habitats/`, `reef/core/`) — from DAM**:
   - Add bounded guest quiesce (`system_powerdown` or `sync` + `FIFREEZE`)
     before QMP `quit` in [`LinuxQemuDriver.stop`](../reef/habitats/_impl/qemu.py#L367-L381).
   - Evaluate `werror=enospc` on QEMU `-drive` entries and QMP `io-error`
     observation to prevent guest filesystem corruption under sparse-host disk
     exhaustion.
   - Read per-VM `/sys/fs/cgroup` working-set (`memory.current - inactive_file`),
     `memory.events` (`oom_kill`), and `cpu.pressure` PSI from REEF's
     `systemd-run --user` units, plus own-blocks (`st_blocks * 512`) storage
     accounting and a single-member emergency cleanup slot.
   - Audit `-cpu host` nested virtualization exposure (`vmx`/`svm`).
2. **Context efficiency & working memory (`reef/memories/`, `reef/brains/`) — from AI Village, Volition, OpenLife**:
   - Pair REEF's [small-selection, details-on-demand memory plan](long-term-memory-research.md)
     with a compact, member-curated working index (focus, next step, intent +
     `dropped assumptions`, revision IDs) and prefix-cache-friendly field
     ordering.
   - Use fenced async compaction (`prune_id` + exact source revision links) if
     REEF adds background memory summarization.
   - Audit autonomous-turn transcript framing (`Self`/`Other` vs. `Assistant`/`User`).
3. **Long-run anti-stagnation & independent outcome verification (`verification/`, `reef/core/`) — from AI Village & OpenLife**:
   - Never treat member announcements, chat summaries, or shell exit codes as
     verified outcomes; keep independent read-only auditors (`verification/task_lifecycle/`)
     measuring artifact state and non-self verification (`verifier != owner`).
   - Hide currently inapplicable capabilities from the active tool menu instead
     of letting members burn turns on repeated refusals; never post unparsed
     tool syntax to shared channels; keep acks non-obligatory.
   - When future work introduces member-initiated member creation, enforce
     host-side capability sessions, enrollment/disk/port quotas, fresh identity
     provisioning, and zero credential/private-state cloning.

### Mapping the four operational risks to REEF verification

| Survey risk | Primary failure seen in peer runs | What REEF should measure in live trials |
| --- | --- | --- |
| Autonomy ≠ meaningful behavior | AI Village `disk-monitor.sh` monoculture & 139 inf/hr with 0 new files; OpenLife 5-week standby collapse | Ratio of distinct durable artifact mutations to total autonomous turns; repeat-signature rate; refusal-loop share; voluntary rest vs. empty-wake burn. |
| Long-term memory ≠ cumulative learning | AI Village `[:6000][-2500:]` retrieval regression & unobserved dream edits; OpenLife omission bias & cross-agent sales leak | Whether older verified revisions change later decisions without re-reading full history; zero cross-member leakage; revision-bound erasure completeness. |
| Communication ≠ effective collaboration | AI Village 86% traffic trapped in ack-of-ack pairs & 0/61 verified outcomes; OpenLife Discord silhouette ≈ 0 | Share of peer messages tied to verifiable artifact/commitment state transitions; independent peer-audit catch rate (modeled on OpenLife `me` and AI Village `verifier != owner`). |
| Independent environments ≠ a real ecosystem | Volition cloned host-root SSH keys & `.env` secrets; DAM shared runner pod OOM blast radius; AI Village `0660` shared DBs | Zero credential/host-authority bleed across Habitats; clean single-member failure containment (disk `ENOSPC`, guest OOM, runaway job); sustained niche divergence across multi-member solo + group windows. |

---

## Pinned sources and evidence boundary

| Project | Pinned revision / edition | Date | Inspection scope & limits |
| --- | --- | --- | --- |
| REEF (baseline) | [`7fc8c6f69d622f94d2d0ddf924acd7160db02dfb`](https://github.com/Jacblk/REEF/commit/7fc8c6f69d622f94d2d0ddf924acd7160db02dfb) | 2026-12-18 | Local tree inspection (`docs/`, `reef/habitats/_impl/qemu.py`). |
| AI Village | [`h3rb3rn/ai-agent-village@8e522469307545de1636fc12b78ec39e2a87f304`](https://github.com/h3rb3rn/ai-agent-village/tree/8e522469307545de1636fc12b78ec39e2a87f304) | 2026-10-13 | Static code, prompts, systemd/bootstrap scripts, and primary evidence/audit docs (`P41`, `P123`, `P126`, `P135`, `P148`, `P151`, `P155`, stagnation/runtime audits). Not executed locally. |
| Volition | [`AIndoria/volition@7c74b57d852260f5439fbe60acc1e3dc03965b51`](https://github.com/AIndoria/volition/tree/7c74b57d852260f5439fbe60acc1e3dc03965b51) | 2026-12-07 | Static inspection of Public Alpha 0.8 tree (`genesis.py`, `src/`, `dashboard/`, `docs/`). Private follow-on repo (~PR #379) unavailable. Not executed locally. |
| DAM | [`dam-agents/dam@e0d00e9f4621a779c2db1b19c5c329c1887146b7`](https://github.com/dam-agents/dam/tree/e0d00e9f4621a779c2db1b19c5c329c1887146b7) | 2026-12-18 | Static inspection of `packages/vm-runner`, `packages/controller`, `packages/api-server`, `packages/agent-runtime`, `helm/`, and `docs/architecture/`. Not executed locally. |
| OpenLife | [`arXiv:2606.31046v1`](https://arxiv.org/abs/2606.31046), ALIFE 2026 workshop PDF (`28c01e74`), `alife2026-self-reports` (`6d444a98`), `openworld-alife.com/timeline/` | 2026-06-30 – 2026-12-18 | Papers, live timeline (Day 264), interviews, raw survey data, and public agent repos (`7756cf5`, `8a3386d`). Core OpenLife daemons are closed-source (`arXiv:2606.31046v1` §1.2). |

---

## Accepted follow-on decision records

- [ADR 0002. Member-initiated birth](adr/0002-member-initiated-birth.md)
- [ADR 0003. Habitat stop control and host hardening](adr/0003-habitat-stop-and-host-hardening.md)
- [ADR 0004. Working index, cue-first recall, and autonomous turn hygiene](adr/0004-working-index-and-autonomous-hygiene.md)
- [ADR 0005. Independent read-only ecosystem auditor and Stage 1 verification](adr/0005-ecosystem-readonly-auditor.md)

