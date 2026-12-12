# Unified brain connections

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/brains/README.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

This prototype adds the `brains` capability alongside the unchanged `members`
version 1 capability. [Member registration and the fixed local bootstrap](../members/README.md)
remain separate from model conversations and external Agent runtimes. All use
the existing [capability Session interface](../../experiments/task_lifecycle/README.md#public-interface).

## Connection contract

A `BrainConnection` pins a connection ID and revision, provider label, protocol
and version, execution kind, location, model, credential reference and allowed
capabilities. The provider label never selects business logic.

| Independent dimension | Supported choices |
| --- | --- |
| Authentication | `api_credentials`, `oauth`, explicitly local `none` |
| Execution | `reef_loop`, `external_runtime` |
| Protocol | Explicit registration in `ProtocolRegistry` |
| Location | `local`, `remote`, subject to the selected adapter's constraints |

API credentials and vendor OAuth are peers. Neither selects a protocol or an
execution kind. The registry rejects unsupported combinations and capability
claims. A provider using an existing protocol and authentication strategy needs
a new connection configuration; a different protocol needs an adapter. Connection
changes require a new revision. A fingerprint prevents silent replacement of an
existing revision after process restart.

`CredentialBroker` holds trusted credential-loader registrations. Its `status`
and `acquire` methods never log in or refresh. API loaders return a token. OAuth
registrations supply protected load/save and refresh callbacks and a pinned
account subject. An explicit login callback is optional. Login/refresh callbacks must
implement their provider's actual flow and validate identity and granted scopes.
No vendor login flow or subscription entitlement is implied by this prototype.
Login, refresh and credential storage are trusted embedding responsibilities;
they are not additional member-facing `brains` commands.

OAuth refresh is serialized within a broker and writes a pending marker before
exchanging a rotating token. An uncertain exchange remains unknown, including
after broker reconstruction. The embedding application must give a registration
one owner or supply cross-process locking and atomic protected storage. Credentials
remain in that protected store; the public connection profile and brain operation
schema contain no credential records.

## Implemented adapters

| Registration | Implementation and limits |
| --- | --- |
| `chat_completions`, `1`, `reef_loop` | Bounded HTTP text turns with REEF-owned conversation history. API credentials, OAuth bearer tokens and explicitly local unauthenticated endpoints use the same adapter. Usage is reported when available. Streaming, model tools, remote cancellation and recovery of uncertain provider requests are not advertised. |
| `acp`, `1`, `external_runtime` | ACP JSON-RPC over a trusted subprocess's standard input/output. Supports streamed text, permission exchange, cancellation requests and capability-negotiated session loading. Loading history does not prove an unresolved prompt completed. |

A connection declaring `resume` requires the ACP initialization response to
advertise session loading. A mismatch fails before creating a backend session;
an operator can register a different revision without that optional capability.

The model endpoint is a complete Chat Completions URL. Remote connections require
HTTPS; local HTTP is restricted to loopback. Response sizes and input sizes are
bounded. The adapter performs no transport retry and does not forward credentials
across redirects. Token-limit parameter compatibility is configured per connection.
These configuration limits are not proof that every provider enforces a spending
cap. Missing token usage remains `null`, not zero.

ACP uses a trusted operator-configured executable and working directory. Client
filesystem and terminal RPCs are denied. Native tools inside the external runtime
still require an operator-provided sandbox; this module does not create a Habitat
or OS isolation. Permission responses recheck both the original request's
authority and current tool authority. Callback events and approvals are bound to
the current member generation. Only runtime versions passing their own contract
tests should be listed as supported; this repository does not claim live support
for particular commercial products.

The ACP child receives a fixed allowlist of system, path, directory and locale
environment variables, plus the selected credential in its configured variable.
Unrelated host credential variables are not inherited. Both adapters redact the
selected access token from public text output; ACP also handles a token split
across stream chunks. These boundaries do not replace the runtime sandbox.

## Public capability

All effects require the existing stable operation ID. Queries do not take one.
The command envelope and operation reference are those of
[Session](../capabilities/_impl/session.py). The trusted embedding application explicitly
registers [BrainsAdapter](_impl/capability.py) and supplies authorization.

| Action | Arguments | Result |
| --- | --- | --- |
| `bind` | `member_id`, `connection_id`, `revision`, `expected_generation` | Management-only binding, advancing the generation. Initial expected generation is 0. |
| `open` | `member_id`, `generation` | Asynchronously establish the bound session. |
| `submit` | `member_id`, `generation`, `prompt` | Asynchronously submit one original text turn, with at most 4096 prompt characters. |
| `read` | `member_id` | Current metadata, state and usage; no dispatch or remote poll. |
| `events` | `member_id`, `generation`, `cursor`, `limit` | Bounded event page, `next_cursor` and `has_more`. Start at cursor 0; `limit` is 1 to 32. |
| `interrupt` | `member_id`, `generation` | Request cancellation of the original turn. An interrupted turn can leave a guest effect unknown. |
| `respond` | `member_id`, `generation`, `request_id`, `response` | Resolve an original permission with `{"option_id": "..."}` or `{"cancelled": true}`. |
| `resume` | `member_id`, `generation` | Explicitly reconcile the original session and turn using declared backend support. |

There is at most one active turn per member. A binding cannot change while the
original turn is unresolved. A new generation fences old callbacks and tool
permission checks. Member creation does not need a connection; model execution
does. Member expiry and current authorization are checked again at dispatch.
Authentication does not confer member, storage, outbound or tool permissions.

Before binding, `read` reports generation 0 and state `unbound`; `events` requires
a bound generation. Event pages contain `events`, `next_cursor` and `has_more`.
Each event has a persisted `cursor` and one normalized payload:

| Event kind | Payload |
| --- | --- |
| `output` | `text` |
| `permission` | `request_id`, `description`, and `options`, each with `option_id`, `kind` and `label` |

Use the returned cursor for the next page. Previously bound generations remain
queryable under current authority; a future generation is rejected. Event text
and permission details require the `events` permission and are not included in
metadata reads. `respond` must select an option from the original pending request
or explicitly cancel it. Optional `interrupt`, `respond` and `resume` actions
are rejected before dispatch when the connection lacks their declared capability.

Long effects return their original reference for `Session.lookup`. `known` means
the observation is established; inspect `operation_state` and `brain.state`
separately. `unknown` is never converted into a fresh task automatically. A
read or lookup never launches or resumes a runtime. Permission responses and
cancellation have a separate executor so blocked prompts do not starve them.
Completed operation references retain their original turn and result even after
later turns or rebinding; use `read` to observe the current member brain.
Control-operation failure is separate from evidence that the original turn has
ended. Adapters must explicitly mark confirmed original-turn observations before
the manager reconciles that turn.

Core's QEMU workspace can return an explicit `unknown` tool observation and
continue the original turn without a complete guest record. A completed turn
can therefore contain an unconfirmed guest effect. The harness retains its
original identity and never retries it. See the [guest evidence policy](../../docs/reef-agent.md#durability-and-limits).

| Recovery point | Behavior |
| --- | --- |
| Reserved before dispatch | Query remains inert; explicitly replay the exact original command to dispatch. |
| Durable dispatch intent, no reliable result | Preserve `unknown`; neither replay nor a new submission sends a replacement. |
| Output persisted before lost completion | Output remains queryable, but is not evidence of task completion. |
| Credential absent before any task effect | Preserve `auth_required`; explicit login/refresh and exact original replay can retry. |
| Original turn definitively completed/cancelled | Preserve the terminal state against late callbacks and retain the original operation reference. |

Private prompts, output events and conversation history are stored in the brain
SQLite directory. The operator must protect it like the member private stores.
`read` and `lookup` return metadata; `events` requires its own current permission.
The member's registered storage allowance no longer limits cumulative output
or permission events. New events use UTF-8 JSON. Existing escaped JSON and
previously stored answers remain readable. New completed turns use the event
stream as their only answer copy in the manager. A single event still has an
8 KiB frame limit, and each response page carries up to 20,000 bytes of events.
Past operation count never prevents a new command. Completed receipts share
public connection snapshots and preserve their original results across
generations. New work leaves storage headroom for permission replies,
interruption and recovery. Continuing inference still needs room for output.
Members plan their own work. Physical storage and chat deadlines still apply. See the
[operation history contract](../../docs/contracts.md#operation-history).

An independent Core turn may leave an output marker with
`output_reclaimed: true`, its original cursor and item ID, and no text. A
marker is an observation of a past event. Continue from the returned cursor.
Reading an event never acknowledges delivery or starts cleanup. See the
[output lifecycle](../../docs/contracts.md#member-output-events) for the
storage checks, scope and recovery rules.

## Embedding example

Run from the repository root with Python 3.11 or later. No third-party package is
required. Use a task-owned ignored directory such as `.reef-brains-local/`.
Provision its parent first, then call `BrainManager.provision` once for the new
brain-store directory. Reopen existing stores without provisioning them again.

```python
import os

from prototypes.brains.auth import CredentialBroker
from prototypes.brains.contracts import BrainConnection, ProtocolRegistry
from prototypes.brains.manager import BrainManager
from prototypes.brains.model import ChatCompletionsBackend
from prototypes.capabilities import Session
from prototypes.capabilities.brains import BrainsAdapter

broker = CredentialBroker()
broker.register_api("primary-account", lambda: os.environ.get("REEF_MODEL_API_KEY"))
protocols = ProtocolRegistry()
protocols.register("chat_completions", "1", "reef_loop", ChatCompletionsBackend(broker))
connection = BrainConnection(
    connection_id="primary", revision=1, provider="ConfiguredProvider",
    auth_method="api_credentials", credential_ref="primary-account",
    protocol="chat_completions", protocol_version="1", execution_kind="reef_loop",
    location="remote", model=os.environ["REEF_MODEL_NAME"],
    endpoint=os.environ["REEF_MODEL_ENDPOINT"], capabilities=("usage",),
)
# context, members and authorize are supplied by the authenticated embedding
# application. authorize must explicitly grant each action and current member.
manager = BrainManager(
    ".reef-brains-local/store", members=members, connections=[connection],
    protocols=protocols, authorize=authorize,
)
session = Session(context, [BrainsAdapter(context, manager)], authorize=authorize)
# Submit bind/open/submit commands through session, using distinct durable IDs.
# Reuse each exact command and ID only when reconciling its original operation.
# On shutdown, resolve/cancel outstanding work, then manager.close().
```

OAuth uses `register_oauth` and `auth_method="oauth"` with the same protocol and
execution configuration when that endpoint actually accepts its token. Do not
assume a subscription token authorizes arbitrary API endpoints. ACP uses an
`ACPBackend` registered as `acp/1/external_runtime`; its `command`, `cwd` and optional
`credential_env` belong to trusted connection options, never member arguments.
The embedding application owns injected adapters and must close ACP processes
after outstanding operations have been resolved.

## Verification

The [validation record](VALIDATION.md) lists the observed test counts, regression
checks and evidence limits for this implementation. Earlier native and live
results retain their original scope and do not validate these new adapters.

```sh
python -B -m unittest discover -s prototypes/brains -t . -v
python -B -m unittest discover -s prototypes/members -t . -v
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

Tests cross the public Session, real SQLite stores, local HTTP servers and real
ACP fixture subprocesses. External-kill tests stop coordinators at reservation,
dispatch intent and lost-completion barriers. They check original-only execution,
durable events and refusal to conceal uncertainty with a replacement. Fixture
servers test protocol behavior, not real local model weights, commercial account
entitlement, live OAuth or native Habitat isolation.

Protocol references: [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create),
[ACP lifecycle](https://agentclientprotocol.com/protocol/v1/prompt-turn),
[ACP initialization](https://agentclientprotocol.com/protocol/v1/initialization).
