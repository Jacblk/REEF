# Speed and ease of use

Research note for REEF at `f6fb49f`, 18 December 2026. This pass records
tags, comparable open-source software, and a proposed order of work. The
desktop and Ollama request changes that followed are listed in
[What changed](#what-changed). Habitat, disk cache, NAT, and the Codex
process policy are unchanged. Public documents were read for the named
projects. Those projects were not installed or timed on this machine. REEF
observations are from the tree at this commit.

**The delay a person notices is mostly the gap between a finished model step
and the next desktop refresh, plus everything that runs before the first
token.** Habitat boot, disk copies, and the local decision model sit on
other paths. Replacing the Debian guest with a microVM would change the
product and would not shorten an ordinary reply.

| Question for REEF | Implementation worth inspecting | Design implication |
| --- | --- | --- |
| Why does a sent message sit still? | [Open WebUI](#open-webui-streams-tokens-and-warns-when-a-proxy-holds-them) and [Zulip](#zulip-uses-one-filtered-long-poll) | Show the outgoing line at once, and push later text on one watch. |
| What should the first hour look like? | [Ollama](#ollama-anythingllm-and-librechat-start-at-the-first-message), [AnythingLLM](#ollama-anythingllm-and-librechat-start-at-the-first-message), [LibreChat](#ollama-anythingllm-and-librechat-start-at-the-first-message) | One next action: a model, a member, a message. Leave the other controls where they are. |
| Must every reply wait for a machine? | [OpenHands](#openhands-keeps-the-sandbox-off-the-ordinary-path) | Chat and credentials stay on the host. Start the guest when a tool needs it. |
| Is a faster VMM the chat fix? | [Firecracker](#firecracker-e2b-and-qemu-microvm-solve-a-shorter-job), [E2B](#firecracker-e2b-and-qemu-microvm-solve-a-shorter-job), [QEMU microvm](#firecracker-e2b-and-qemu-microvm-solve-a-shorter-job) | Keep the durable Debian disk. Measure boot-to-dispatcher before changing the machine type. |
| What actually slows the guest? | [QEMU cache modes](#qemu-documents-the-disk-cache-and-the-user-network) and [passt](#qemu-documents-the-disk-cache-and-the-user-network) | Disk cache and user-mode NAT affect guest work, not the host model call. |
| How do local models avoid a cold load? | [Ollama keep-alive](#ollama-keeps-a-model-resident-and-reef-does-not-ask-it-to) | The server default is five minutes. This tree sends `keep_alive` of `30m` on loopback port 11434. |
| What must the member reread? | [Long-term memory note](long-term-memory-research.md) | Keep the already chosen rule: a small selection, details on demand. |

## Tags

The same tree supports several labels. Each label is a search key, not a
proposal to split the repository.

| Angle | Tag | Where it shows up in this tree | Mature software read for this note |
| --- | --- | --- | --- |
| Product | Local-first member runtime | [Architecture](architecture.md): identity, memory, credentials, and a private machine | AnythingLLM Desktop, Ollama |
| Conversation | Durable private and group chat | [Private conversations](private-chat.md); desktop home is Conversations | Open WebUI, Zulip, LibreChat |
| First hour | Operator console with a preview | [Desktop access](desktop-entry-points.md) routes 97 Core commands; preview uses sample data | Ollama, AnythingLLM, LibreChat |
| Authority | Idempotent operations and receipts | 32-hex operation IDs; `known` does not mean the work finished | Zulip's queue cursor is the live-update analogue, not a receipt store |
| Isolation | Per-member KVM guest | [QEMU command](../reef/habitats/_impl/qemu.py): `q35`, virtio, user NAT, `cache=none` | OpenHands, Firecracker, E2B, QEMU |
| Guest lifetime | Persistent Debian disk, not a session sandbox | [Guest image](debian-guest.md): GRUB, systemd, root in the guest, keys left on the host | E2B pause/resume, Firecracker snapshots |
| Guest I/O | Raw boot disk and user-mode NAT | [Snapshots](../reef/habitats/_impl/snapshots.py) try a reflink, then a sparse copy; [capacity](habitat-operations.md) still reserves a full extra disk | QEMU block cache, QEMU passt |
| Models | Host-side multi-provider calls | API keys, loopback, and per-account subscription CLIs in [model connections](model-authentication.md) | Ollama, Open WebUI |
| Agent loop | One model step, then Reef tools | [Reef-owned execution](reef-agent.md); Codex `exec` is closed at the end of the step | OpenHands |
| Memory | Immutable revisions and disclosure | [Memory research](long-term-memory-research.md) | Letta, Graphiti, Codex, Mem0, Hermes, OpenClaw |
| Approvals | Separate local decision model | [Laya measurements](local-decisions-benchmark.md): about 172 ms to 1.0 s, one active inference | Ollama's warm-process idea, applied only to this service |
| Clients | Electron over a local socket or SSH | One clock: history every 1 second, directory every 5 seconds; the service snapshot stays at 5 seconds | Zulip long-poll |

## What the path did at f6fb49f

The notes in this section describe `f6fb49f`, before the desktop and Ollama
changes in [What changed](#what-changed).

A chat send does not draw the new line until Core returns a saved receipt
and the desktop reloads history. The draft stays up while that request is
in flight. See `handleSend` and `showReceipt` in
[ChatView.tsx](../desktop/src/features/chat/ChatView.tsx).

Three timers then run while a conversation is open:

| Timer | Interval | File |
| --- | --- | --- |
| Service snapshot | 5 s | [AppContext.tsx](../desktop/src/state/AppContext.tsx) |
| Conversation list, invitations, and group detail | 5 s | [ChatView.tsx](../desktop/src/features/chat/ChatView.tsx) |
| Open transcript, unless the reader has scrolled up or a send is in progress | 5 s | [ChatView.tsx](../desktop/src/features/chat/ChatView.tsx) |

Over SSH, each timer is another remote call. A reply that is already stored
can still wait until the next history tick.

The model adapters already read streams. `ChatToolsModel` sets `"stream": true`
and appends deltas, then returns one completed observation
([chat_tools_model.py](../reef/brains/_impl/chat_tools_model.py)). `CodexCLI`
starts `codex exec --ephemeral` for that step, keeps text from
`item.completed`, and closes the process in `finally`
([codex_cli.py](../reef/brains/_impl/codex_cli.py)). `item.updated` is accepted
and not shown. Nothing in the desktop listens for those deltas.

Ollama is registered as OpenAI-compatible chat at
`http://localhost:11434/v1/chat/completions`
([api_providers.py](../reef/core/_impl/api_providers.py)). At `f6fb49f` that
payload has no `keep_alive` field.

The guest is a full Debian 13 disk on `q35` with KVM, virtio-blk
(`cache=none`), virtio-net, and QEMU user NAT. QMP can report a running VM
before systemd and the guest dispatcher are ready
([debian-guest.md](debian-guest.md)). Saving a disk may reflink, but a failed
clone copies allocated extents, and publication hashes the logical image,
including generated zeros for holes
([snapshots.py](../reef/habitats/_impl/snapshots.py)). A 20 GiB disk plus a
snapshot can therefore need another 20 GiB temporarily
([habitat-operations.md](habitat-operations.md)).

The Laya decision service is not on this chat path. Its recorded CPU latency
is 172 ms p50 for a short note and 1045 ms p50 near its input limit, with
one active inference ([local-decisions-benchmark.md](local-decisions-benchmark.md)).

## Open WebUI streams tokens and warns when a proxy holds them

Open WebUI's Ollama route accepts `stream` and returns a streaming response
with content type `application/x-ndjson`. The same form carries a top-level
`keep_alive` for Ollama's native `/api/chat`
([ollama.py](https://github.com/open-webui/open-webui/blob/main/backend/open_webui/routers/ollama.py)).

Its proxy notes say the browser receives chat tokens on the Socket.IO
connection, while API clients read SSE or NDJSON from the HTTP APIs. If
nginx buffering stays on, those API streams arrive in bursts or only at the
end. The same page treats `tcp_nodelay` as the setting that avoids an extra
delay on small writes
([nginx.md](https://github.com/open-webui/docs/blob/main/docs/reference/https/nginx.md)).

REEF already merges deltas inside the brain process and then waits for a
durable message plus a poll. The useful piece is the split Open WebUI makes:
provisional text can move as it arrives, and the stored message is still the
record that later reloads must match. A local Unix socket does not need
Socket.IO. It does need one push path. Buffering that path until the turn
commits recreates the delay the nginx note describes.

## Zulip uses one filtered long-poll

Zulip's web and mobile clients share one event queue. `POST /api/v1/register`
returns a queue id and a cursor. `GET /api/v1/events` blocks until an event
or a heartbeat. After the server drops an idle queue, the client reloads
instead of guessing
([register](https://zulip.com/api/register-queue),
[events](https://zulip.com/api/get-events),
[overview](https://zulip.com/api/real-time-events)).

The register documentation says that choosing `event_types` before
production use often saves about 90% of the bandwidth of an unfiltered
queue. Heartbeats make a missed connection visible without a second poller.

REEF's three 5-second loops are the unfiltered version of this problem: the
transcript, the directory, and the whole snapshot refresh on their own
clocks. One watch for the open conversation, plus a slow safety poll or a
heartbeat, matches the desktop's existing rule that a lost reply is resolved
by lookup rather than by sending again.

## Ollama, AnythingLLM, and LibreChat start at the first message

Ollama's quickstart is: install, pull a model, run it, or send one HTTP
chat request. No key is required for a local model
([quickstart](https://docs.ollama.com/quickstart)).

AnythingLLM Desktop is documented as a one-click single-player app for local
models, documents, and agents. Multi-user accounts, invites, and a shared
web UI belong to the Docker edition, not the desktop edition
([desktop overview](https://docs.anythingllm.com/installation-desktop/overview)).
Connecting Ollama is a base URL, `http://127.0.0.1:11434`
([Ollama LLM](https://docs.anythingllm.com/setup/llm-configuration/local/ollama)).

LibreChat's recommended local install is Docker Compose, then a browser
login. In an unscoped single-tenant deployment the first account becomes
admin. The documented next step is to add a model key and send a message
([Docker](https://www.librechat.ai/docs/local/docker)).

REEF already has the right outer shape on a packaged Linux desktop: create
a local Reef, then request a member, with no guest boot during install
([desktop release](desktop-release.md)). The source path is still image,
KVM, init, a model command, `serve`, and a socket or SSH profile
([README](../README.md)). Preview mode is a separate sample dataset
([desktop entry points](desktop-entry-points.md)).

The ease change is the sequence after the window opens, not another client.
AnythingLLM can omit accounts because it is single-player. REEF cannot: the
SSH client, people, and member identities are the product. Those screens can
stay one action away from the first conversation instead of sitting in front
of it.

## OpenHands keeps the sandbox off the ordinary path

OpenHands V1's design note says V0 ran every tool call in a Docker sandbox.
The agent and the sandbox were separate processes, their state diverged, and
the mandatory container fought local MCP use. V1's rule is that isolation is
opt-in: the same agent runs locally or inside `DockerWorkspace` / a remote
workspace. Applications talk to the agent server; they do not embed the
sandbox
([design](https://docs.openhands.dev/sdk/arch/design)).

The current README still offers a direct process, one shared Docker sandbox,
or a new container per conversation. A container is started when isolation
is selected, not before the first prompt
([OpenHands README](https://github.com/OpenHands/OpenHands/blob/main/README.md)).

REEF's promise is stronger than that default. Each member can own a Debian
machine with root, and credentials stay on the host
([architecture](architecture.md)). The OpenHands lesson still applies to the
chat path: a reply that only needs the member model should not wait for
QEMU, systemd, or the dispatcher. The guest remains the place tools run.
Reporting "QMP is up" and "the dispatcher answered" as separate facts
matches the boot note already in [debian-guest.md](debian-guest.md).

## Firecracker, E2B, and QEMU microvm solve a shorter job

Firecracker's specification says that, on the cited metal hosts and with a
minimal kernel and root filesystem, the interval from `InstanceStart` to
`/sbin/init` is at most 125 ms. The VMM itself is typically about 12 ms to
its API socket, with a wide wall-clock range
([SPECIFICATION.md](https://github.com/firecracker-microvm/firecracker/blob/main/SPECIFICATION.md)).
The project summary repeats the 125 ms boot figure
([firecracker-microvm.github.io](https://firecracker-microvm.github.io/)).

Snapshot restore maps the memory file with `MAP_PRIVATE` and loads pages on
fault. The memory file must live as long as the resumed VM. Restore does not
promise that network connections or vsock sessions survive. The docs advise
taking the snapshot after the guest has booted, and they warn that cgroup v1
makes restore slow
([snapshot support](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/snapshot-support.md)).

E2B's open-source runtime uses the same idea for agent sessions: a sandbox
is a restored snapshot, memory is faulted in, and the root disk is a
copy-on-write overlay. Pause writes a memory and disk diff; resume prefers a
node that still has the cache. Idle sandboxes auto-pause
([runtime README](https://github.com/e2b-dev/runtime)). The product docs
define running, paused, and killed states, and a filesystem-only pause that
reboots on resume instead of restoring RAM
([persistence](https://docs.e2b.dev/sandbox/persistence)).

QEMU's `microvm` type is the Firecracker-shaped machine inside QEMU: no PCI,
no ACPI, no hotplug, `qboot` by default, and a direct kernel boot because
firmware cannot boot a virtio-mmio disk
([microvm](https://www.qemu.org/docs/master/system/i386/microvm.html)).

REEF's guest is the opposite shape: a 20 GiB BIOS Debian disk, `q35`,
virtio-pci, virtio-scsi for extra volumes, user NAT, firmware config, and a
member who may replace the kernel
([qemu.py](../reef/habitats/_impl/qemu.py),
[debian-guest.md](debian-guest.md)). A microVM snapshot also drops the
network sessions the current port map is for. Those systems are the right
reference if a future short-lived tool runner is added beside the habitat.
They are not a substitute for the member's disk.

Published microVM timings use tiny guests. They do not predict a Debian
boot on this command line. The number worth collecting is the local interval
from authorized start until the dispatcher answers.

## QEMU documents the disk cache and the user network

QEMU's default block cache is `writeback`: writes complete when they reach
the host page cache, which is safe when the guest flushes. `cache=none`
turns on `cache.direct` and bypasses that page cache. `cache=unsafe` ignores
guest flushes. The manual says a guest that does not flush can corrupt data
with writeback if the host loses power
([qemu-manpage](https://www.qemu.org/docs/master/system/qemu-manpage.html)).

REEF pins `cache=none` on the member disk. That choice avoids depending on
the host page cache for a disk the member can treat as its machine. It is
also a likely cost for package installs and other guest I/O. Changing it is
a crash-behavior decision, not a chat-latency patch. `cache=unsafe` does not
fit a durable member disk.

The same manual's network chapter says the built-in user stack needs no
privileges and is slower than alternatives. `passt` is documented as an
unprivileged replacement with better performance, run outside the QEMU
process
([network emulation](https://www.qemu.org/docs/master/system/devices/net.html)).
REEF's tool channel is the serial port, not this NIC. passt would matter for
work the member does on the network, including APT. It also changes how port
forwards and IPv6 behave, so it belongs with the guest-network measurements,
not with the transcript.

## Ollama keeps a model resident, and REEF does not ask it to

Ollama keeps a model loaded for five minutes by default. `keep_alive` on
`/api/generate` and `/api/chat` overrides that for one request: a duration,
seconds, a negative number to stay loaded, or `0` to unload.
`OLLAMA_KEEP_ALIVE` sets the server default. An empty prompt with
`keep_alive: -1` is the documented preload
([FAQ](https://docs.ollama.com/faq),
[API](https://github.com/ollama/ollama/blob/main/docs/api.md)).

The server variable applies no matter which endpoint the client uses. The
per-request field is specified for the native generate and chat APIs. REEF
calls `/v1/chat/completions` and, at `f6fb49f`, does not send `keep_alive`,
so a quiet member falls off the default five-minute timer between turns.
[Model connections](model-authentication.md) now record `OLLAMA_KEEP_ALIVE`,
and Chat Completions calls to loopback port 11434 send `keep_alive` of `30m`.

Subscription steps have the same cold-start shape for a different reason.
Each Codex step launches `exec --ephemeral` and closes it. Homes are already
per registration
([model connections](model-authentication.md)). A reused process would have
to stay inside one home. Sharing one CLI process across accounts would undo
that isolation. Measure process startup before building a supervisor.

## Plan

The order below is the one that was followed. The result is in
[What changed](#what-changed).

### Speed

Do these in this order. Each item is visible without a new guest or a new
model provider.

1. **Draw the outgoing message when the user sends it.** Keep the operation
   id, and replace the local line with the stored copy when the receipt
   arrives. If the receipt is missing, keep today's lookup instead of
   sending a second copy. This removes the blank wait that `showReceipt`
   currently covers by reloading history.
2. **Replace the three chat timers with one watch** for the open
   conversation: new messages, wake state, and a heartbeat. Leave the full
   snapshot on a slower tick, or refresh it when the user opens Members or
   Settings. Zulip's filter note is the reason not to push every Core
   section down the SSH session.
3. **Forward provisional text from the deltas the brain already parses.**
   Publish the member message once, as today. A reconnect shows only the
   published text. Open WebUI's buffering warning is the constraint: the
   watch must not hold tokens until the turn commits.
4. **Warm the local model without putting that logic in the guest.** Document
   `OLLAMA_KEEP_ALIVE` for loopback connections. A preload request belongs
   on the host, aimed at the already configured endpoint.
5. **Leave the habitat, disk cache, NAT, and Codex process policy alone
   until they are timed.** The counters are: desktop send-to-first-paint,
   model request-to-first-delta, Codex process lifetime, authorized
   guest start to dispatcher reply, and snapshot publication with reflink
   on and off. Laya stays off the chat path.

### Ease of use

1. **After connect, the next action is a conversation.** If no model is
   configured, the empty state offers a loopback server or one provider.
   Connection ids can be generated. Habitat, ports, birth review, safety,
   and service history stay in their current screens.
2. **Say the state the receipt actually has.** Saved, wake queued, and
   deferred are different. The chat surface can use those words and keep the
   operation id in the failure path, where lookup needs it.
3. **Label preview as sample data** and offer the existing local-Reef setup
   on Linux. Do not make preview write a real profile.
4. **Do not add a third client.** The Electron app is the everyday surface.
   The CLI remains the maintenance path already listed in
   [desktop entry points](desktop-entry-points.md).

### Do not copy

- A Firecracker or E2B guest in place of the member disk. Those designs
  resume a prepared session and can drop network state. This guest is a
  durable Debian machine.
- QEMU `microvm` for the current image. It has no PCI and expects a direct
  kernel boot.
- `cache=unsafe`, or writeback, without a host-crash trial.
- One subscription process shared by several account homes.
- AnythingLLM's account-free desktop. REEF's people and remote login are
  load-bearing.
- A mandatory container around every model step. OpenHands moved away from
  that because it slowed the common path and split state. REEF's guest stays
  the tool boundary.

Memory selection stays with
[long-term-memory-research.md](long-term-memory-research.md). This note does
not reopen it.

## What changed

The desktop draws an outgoing line when the operator sends it, and replaces
that line with the stored copy when history contains it. A missing receipt
still uses the original lookup and does not send a second copy. One clock
reads history once a second and the conversation directory every five
seconds. While a wake is admitted, running, or dispatching, the transcript
shows a provisional “writing” line. A reconnect shows only published
messages. Saved, queued, and deferred wakes use different words. Preview is
labeled as sample data. A new local Reef opens on the conversation, with the
existing member proposal one step away. Chat Completions calls to loopback
port 11434 send Ollama `keep_alive` of `30m`
([model connections](model-authentication.md)). The operator notes are in
[private chat](private-chat.md), [group chat](group-chat.md),
[desktop service](desktop-service.md), and
[desktop release](desktop-release.md).

## Sources

Comparison paths are at `f6fb49f`. [What changed](#what-changed) describes
this tree. External pages were read on 18 December 2026
and can move:

- Open WebUI Ollama router and nginx streaming notes, linked above.
- Zulip register, events, and real-time overview, linked above.
- Ollama quickstart, FAQ, and API, linked above.
- AnythingLLM desktop overview and Ollama connection, linked above.
- LibreChat Docker install, linked above.
- OpenHands design principles and README, linked above.
- Firecracker specification, project page, and snapshot support, linked above.
- E2B runtime README and persistence docs, linked above.
- QEMU microvm, network emulation, and man page cache table, linked above.
