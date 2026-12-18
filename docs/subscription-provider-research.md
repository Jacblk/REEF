# Subscription accounts for six coding services

Feasibility review for REEF at `a34725a`, 15 December 2026. Here `agy` means
Google Antigravity CLI and ZCode means the Z.ai / BigModel application.
**Kimi Code account access stays in scope. Kimi K3 and its variants are
excluded from the first release.** Existing Moonshot API profiles are
outside this proposal.

**The first implementation uses [Grok Build and Kimi Code on the Core host](model-authentication.md#grok-build-and-kimi-code-on-linux).**
Both official clients can sign in and handle one member step while REEF
executes the tools. MiniMax, Qoder, ZCode and Antigravity remain research
candidates. All six have a plausible integration path. The
evidence does not establish a general third-party OAuth grant or a guarantee
against extra charges for any of the six.

| Service | Account connection worth testing | Can REEF drive each model step? | Main release condition |
| --- | --- | --- | --- |
| [MiniMax Code](#minimax-code) | Device login through `mmx` for eligible plans, or `mcode` for agent sessions | Best candidate, via the platform SDK | Confirm the account, eligible plan and behavior when plan credits run out |
| [Grok](#grok) | Official Grok Build device login | Single-turn CLI request with local tools disabled | Check the provider's access gate, plan eligibility and overage settings |
| [Kimi Code](#kimi-code) | Official Kimi Code device login through KAP | One KAP prompt for a verified K2 model | Check the catalog, mapped model and effective selection before every prompt |
| [Qoder](#qoder) | CLI sign-in or a personal access token through the Agent SDK | An agent session is documented | Confirm subscription versus additional credits and isolate the daemon |
| [ZCode](#zcode) | Device authorization in the official ZCode CLI | The CLI manages the agent session | Isolate tools and disclose possible project key creation |
| [Antigravity](#antigravity) | User-installed, unmodified `agy` with its own sign-in | Exclude raw model access with personal sign-in | Single-user agent delegation only, with unattended REEF jobs disabled |

## What the desktop should offer

The [account dialog](../desktop/src/features/settings/AuthorizationPanel.tsx)
filters the [Core catalog](../reef/core/_impl/api_providers.py)
by `auth_method == "oauth"`. The baseline offered OpenAI and optional
GitHub Copilot. The pilot adds two entries with CLI installation guidance.
The existing xAI, Kimi, MiniMax, GLM, Gemini and Qwen presets
use [API keys](../reef/core/_impl/api_providers.py). Selecting one
does not register a subscription. [Core registration](../reef/core/_impl/service.py)
and [account verification](../reef/core/_impl/runtime.py)
also select provider-specific behavior.

Keep account sign-in and API key setup separate. Show who executes tools,
any missing prerequisite and the billing status before the user connects
a provider.

1. **Sign in** through the Authorization center when an installed integration
   can handle the provider's login, renewal, identity checks and sign-out.
   Offer a member model only after a
   separate check of its entitlement and spending policy.
2. **Add an API key** through Model providers for key-based access, including
   [GLM Coding Plan](#glm-coding-plan-api-key). Track the billing policy
   separately from the credential type. Today's
   [direct key route](../reef/core/_impl/routes.py) skips the
   [subscription ledger](activity-admission.md#admission-and-original-identity).
   A custom URL alone cannot enforce plan limits.
3. **Connect an external agent** when the official program runs the task.
   Agent Client Protocol (ACP) lets the host submit prompts, show results
   and handle requests for permission. The external program may run many
   model and tool steps. Label the connection accordingly and keep it out
   of the ordinary member model picker.

## MiniMax Code

MiniMax publishes two clients with different OAuth scopes. [MiniMax Code
(`mcode`)](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/README.md#L30-L37)
runs a complete agent through its CLI, SDKs or ACP. Its [agent-specific
grant](https://github.com/MiniMax-AI/minimax-code/blob/787f87af8420e55fb7f3c51e254db696e6eb3ab2/packages/oauth-core/src/contracts.ts#L1-L3)
differs from the platform CLI's [`coding_plan` scope](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/auth/oauth.ts#L6-L8).
Do not transfer sessions between them.

The platform [`mmx` CLI](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/README.md#L169-L204)
supports device authorization with PKCE, regional login, refresh, logout and
a separate `MMX_CONFIG_DIR`. Its [SDK](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/SDK.md#L21-L48)
offers a single text request with [tool declarations and results](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/types/api.ts#L1-L30).
This fits REEF's [one-step approach](model-authentication.md#optional-github-copilot-adapter-on-linux)
if the plan is eligible. Use an optional, isolated SDK process on the Core
host and keep tool execution with the member's Habitat.

Three issues affect a desktop pilot. The [login command](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/commands/auth/login.ts#L126-L140)
requires an interactive terminal even with the region shortcut. Start with
explicit operator enrollment into a fresh profile. [Account identity](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/config/schema.ts#L18-L26)
can be absent. Keep the registration unverified in that case. The
[credential resolver](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/auth/resolver.ts#L9-L25)
can select an API key, and the [Token Plan description](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/commands/agent/setup.ts#L119-L140)
mentions both quota and Credits. Reject mixed profiles and verify the billing
boundary independently of the [usage response](https://github.com/MiniMax-AI/cli/blob/95de8fee916b1f1ae1d96069b31b9d7be05ed391/src/client/endpoints.ts#L57-L96).

## Grok

[Grok Build](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/docs/user-guide/02-authentication.md#L7-L53)
has browser sign-in, `grok login --device-auth`, refresh and logout. Its
[ACP guide](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/docs/user-guide/15-agent-mode.md#L1-L53)
explicitly covers custom apps. The [authentication extension](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/extensions/auth.rs#L14-L25)
offers a login URL, cancellation, sign-out, account info and a subscription
check. Keep sign-in inside the official client. Limit the bridge to the
methods needed for those operations and agent sessions.

[OpenClaw documents direct Grok OAuth](https://github.com/openclaw/openclaw/blob/152b882a7d31d808920d863224af2bb40b4468a3/docs/providers/xai.md#L8-L18)
for eligible SuperGrok or X Premium users. This is an implementation example.
Its [client configuration](https://github.com/openclaw/openclaw/blob/152b882a7d31d808920d863224af2bb40b4468a3/extensions/xai/xai-oauth.ts#L33-L46)
does not establish permission for REEF to use that client identity. Seek xAI
guidance for a native grant. The official guide recommends API keys for
automation and documents fallback to a key when signed out. Remove that
fallback in isolated subscription sessions and check [credits and on-demand
spending](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/src/app/dispatch/billing.rs#L29-L56)
before dispatch.

## Kimi Code

Moonshot documents [`kimi login` device authorization and `kimi acp`](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/reference/kimi-command.md#L183-L199).
Use a dedicated [`KIMI_CODE_HOME`](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/configuration/env-vars.md#L15-L23).
[ACP](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/reference/kimi-acp.md#L39-L81)
can check an existing login and log out. The agent can execute a shell
locally when the client omits terminal support.

Moonshot [distinguishes personal Kimi Code keys and the Open Platform](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/AGENTS.md#L92-L106).
Its [regional presets](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/packages/app-core/src/lib/providerPresets.ts#L100-L104)
list `https://api.kimi.com/coding/v1` for China and
`https://api.kimi.ai/coding/v1` globally. Verify REEF's eligibility under
its own name before offering a key. A [third-party request
for device client registration](https://github.com/MoonshotAI/kimi-code/issues/1795)
was open at review time. The [in-tree SDK](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/packages/node-sdk/package.json#L1-L6)
is marked private. Neither establishes a public OAuth grant for REEF.

**First release.** Allow account registration independently of model
availability. The [example catalog](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/configuration/config-files.md#L34-L58)
lists `kimi-for-coding` and `kimi-for-coding-highspeed` separately from
`k3`. Those names alone do not identify the underlying model family.
Require a confirmed non-K3 model before enabling inference. If the account
only offers K3 or unresolved aliases, show “No eligible model” and keep
the registration. Do not use automatic selection or a paid fallback.

The CLI supports [pinning the default model](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/configuration/managed-policy.md#L79-L86)
and [model restrictions](https://github.com/MoonshotAI/kimi-code/blob/5c0256c929571fe17081c109a55d8882c48ac49c/docs/en/configuration/managed-policy.md#L153-L163).
Test the resolved model as well as the alias at selection, refresh, resume,
subagent creation and before dispatch. A local pin cannot guarantee what a
provider serves behind a changing alias.

## Qoder

The [official Agent SDK sample](https://github.com/QoderAI/qoder-agent-sdk-samples/blob/85807673a94ea2dc6d268d5c6db03a06c4f71f4c/typescript/web-ui-showcase/README.md#L40-L61)
accepts `qodercliAuth()` or a personal access token. The
[ACP demo](https://github.com/QoderAI/qoder-acp-demos/blob/3915960f9472a6d38560d226bb2ec7ba619d986d/typescript/README.md#L3-L27)
uses `qodercli --acp`. Its [session flow](https://github.com/QoderAI/qoder-acp-demos/blob/3915960f9472a6d38560d226bb2ec7ba619d986d/typescript/docs/integration-guide.md#L32-L53)
negotiates an advertised authentication method before retrying session creation.
Prefer an explicit sign-in for each isolated registration.

The [Python SDK 1.0.19](https://pypi.org/project/qoder-agent-sdk/1.0.19/) uses
a shared daemon by default. Isolate it per registration. The published
[TypeScript SDK 1.0.62](https://www.npmjs.com/package/@qoder-ai/qoder-agent-sdk/v/1.0.62)
declares `accountInfo()` and nullable `getUsageInfo()` in
`dist/types/options.d.ts` (lines 662 and 674). Its `dist/protocol/common.d.ts`
distinguishes user quota, add-ons and session credits. Require an identified account and
clear funding source. A personal access token alone cannot establish either
included usage or a raw model API.

## ZCode

[ZCode distinguishes Z.AI and BigModel, manual keys and Coding Plan entitlements](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/docs/model-provider-coding-plan.md#L3-L24).
The [CLI login flow](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/apps/zcode-cli/docs/design/v2/auth-login.md#L38-L51)
supports device authorization. The [official notice](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/NOTICE.md#L35-L39)
warns that login can create a project key and describes missing account
refresh-token exchange in this version. [Project access tokens](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/docs/model-provider-project-access-token.md#L7-L16)
depend on the ZCode client type and version. Keep this flow inside the
official client. Describe the possible project change before sign-in.
[Non-interactive prompts can default to broad tool permission without OS
isolation](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/NOTICE.md#L9-L11).

## GLM Coding Plan API key

The [official provider templates](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/docs/working-memory/provider-refactor/steps/todo-111-zhipu-coding-plan-api-key-and-standard-api-templates.md#L13-L25)
confirm that a manually entered GLM Coding Plan API key works independently
of ZCode OAuth. The API key authenticates requests. The plan determines
the applicable quota.

For REEF, place regional Coding Plan presets in
**Model providers → Add provider → API key** using
[`auth_method="api_credentials"`](../desktop/src/features/settings/ProvidersPanel.tsx).
Keep them out of the subscription account picker. A saved key must never
create or verify a ZCode account.

For Chat Completions, the published [GLM coding helper 0.2.1](https://registry.npmjs.org/@z_ai%2fcoding-helper/0.2.1)
uses `https://api.z.ai/api/coding/paas/v4` and
`https://open.bigmodel.cn/api/coding/paas/v4` in `dist/lib/tool-manager.js`
(lines 336–337). Keep these separate from the
[general GLM presets](../reef/core/_impl/api_providers.py)
under `/api/paas/v4`. Never switch to general API billing automatically.
The [quota display](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/docs/coding-plan-quota-remaining-api.md#L5-L45)
separates five-hour, weekly and MCP limits. Confirm supported applications,
region, project and unattended-use terms before enabling the presets.

## Antigravity

Google's [CLI issue assignee explained on December 2](https://github.com/google-antigravity/antigravity-cli/issues/2065#issuecomment-7354368702)
that a single user may delegate tasks through the official, unmodified
Antigravity harness. The reply explicitly excludes extracting OAuth tokens,
using the harness as a raw inference proxy and pooling personal entitlements
across users. Multiple sessions share the same quota. The [December 10
follow-up](https://github.com/google-antigravity/antigravity-cli/issues/2301#issuecomment-7595952362)
recommends a Gemini API key for externally scheduled and webhook-triggered
jobs without a user prompt. Exclude unattended REEF wakes from the personal
subscription integration. Any separate Gemini API connection should require
an explicit user choice.

Use an operator-installed `agy acp` as in [Google's example](https://github.com/google/agentmesh/blob/2cd63a2940231ab78ecb3b906af96bb149bce935/development/examples/remote-coding-acp/README.md#L1-L15).
The [CLI owns the keyring, browser or SSH login and logout](https://github.com/google-antigravity/antigravity-cli/blob/3fade4191389951bf75ebc7efee56f75258df9e2/README.md#L62-L68).
Verify isolation of the OS identity and keyring. Recheck the governing
[terms](https://antigravity.google/terms) before release. The dated replies
above are support guidance.

## Replacing the OpenAI browser flow

Each registration now keeps `accounts/<account_id>/codex` as its `CODEX_HOME`.
The official CLI owns that login. A check runs `codex login status` and
`codex debug models`. A member step runs one `codex exec` in that home and
stops when the process reports a local tool or a second model turn. Reef
reads the stored ChatGPT identity claims. The documented install pin remains
[`@openai/codex@0.179.0-alpha.3`](browser-signin.md#optional-profile-local-cli-installation).
See [local use](browser-signin.md#local-use).

### Earlier app-server review

The review at `a34725a` considered one host session through the
[app-server protocol](https://github.com/openai/codex/blob/74d685f14c11ba00b6e2b53e727348cf23be168d/codex-rs/app-server/README.md).
The client owned sign-in and renewal. Reef read a bounded account and workspace
projection and pinned the identity digest. There was no token importer or
fallback to a separately billed API key.

The review used the [isolated dynamic tools option](https://github.com/openai/codex/blob/74d685f14c11ba00b6e2b53e727348cf23be168d/codex-rs/app-server/README.md#L403-L416)
for a fresh ephemeral thread without built-in tools. It required the echoed
isolation settings, [workspace identity](https://github.com/openai/codex/blob/74d685f14c11ba00b6e2b53e727348cf23be168d/codex-rs/app-server/README.md#L918-L945),
model and effort support, and the usage evidence described at that time in
[provider evidence](activity-admission.md#provider-evidence).
The [usage check in app-server](https://github.com/openai/codex/blob/74d685f14c11ba00b6e2b53e727348cf23be168d/codex-rs/app-server/src/request_processors/account_processor.rs#L1323-L1350)
tied ordinary usage permission to the active account. Those checks were
the gate before one turn that could propose text or Reef tool calls.

The Linux CLI `0.179.0-alpha.3` with an empty home returned the expected
signed-out status, twelve catalog entries and an isolated thread. The
`0.177.4` schema did not confirm tool isolation. These are version-specific
protocol checks. In a separate loopback test, the same CLI read a synthetic
account and usage response with zero inference requests. A second local
test used a mock model endpoint and confirmed a single request with zero
CLI tools and the selected model and effort. Those tests substituted the
test endpoint outside the product. [Offline tests](../tests/core/test_codex_cli.py)
now exercise separate account homes, identity, the model catalog and one
`codex exec` step. A real subscribed account,
provider-side billing and the target VM remain separate acceptance work.

## What to verify before release

- **Login.** Bind provider, region, stable account, project if applicable
  and registration. Test sign-in, restart, cancellation, expiry, identity
  change, concurrent aliases and sign-out. Keep device codes ephemeral.
  Check [device challenges](../desktop/src/features/settings/AccountActions.tsx)
  against the [allowed pages for each provider](../desktop/electron/shared.ts)
  before [opening the browser](../desktop/electron/main.ts).
  Never open arbitrary URLs from CLI output.
- **Execution.** [REEF's ACP implementation](../reef/brains/_impl/acp.py#L326-L461)
  expects a local agent to select its own model, declares no filesystem or
  terminal delegation and reports authentication failures to the caller.
  Start with synthetic sessions. Verify that host tools cannot reach Core,
  other registrations or the user's home. Keep private credentials out of
  guests, logs, snapshots and tool messages. Require one-step adapters to
  return tool requests to REEF and to detect incomplete replies.
- **Cost.** Apply the [existing admission checks](activity-admission.md#provider-evidence)
  per account and route. Test exhausted quota, stale evidence, missing
  identity, paid overage enabled, revoked access and uncertain requests.
  Block dispatch when plan-only use cannot be established. Do not silently
  select API billing or replay an interrupted operation. A provider-managed
  session may need its own verifiable spending limit for the entire job.

## Evidence and limits

No real login, model call, account change or provider charge occurred.
Some vendor documentation sites returned HTTP 403 from the research
environment. The findings use the linked repositories, published packages
and dated support replies. The status of REEF-specific approval, live plan
eligibility and provider-side overage settings remains open.

- **Official Grok Build and Kimi Code clients** — Ran the npm releases
  [Grok Build 1.0.112](https://registry.npmjs.org/@xai-official/grok/1.0.112)
  and [Kimi Code 2.10.0](https://registry.npmjs.org/@moonshot-ai/kimi-code/2.10.0)
  on Linux with Node 24 and synthetic upstream responses. The
  [desktop bridge](../tools/reef_desktop_bridge.py) used Core's private
  Unix socket for account registration, device login, identity checks,
  model assignment, subscription checks and member activity. Missing
  evidence failed the subscription check. A matching test observation
  admitted the member to run two steps with a REEF tool result between them.
  Both steps reached each simulated provider without native tool
  declarations. The final answer and token counts matched the simulated
  replies. Both clients exchanged short-lived synthetic credentials for
  fresh ones through their own renewal paths. A separate Grok check
  covered long embedded resources, avoiding a second title request and
  attachment truncation. The Kimi catalog deliberately listed K3 first.
  Changing the K2 alias to K3 after login held the original activity
  before inference. A failed or empty catalog refresh also yielded no
  eligible models. Restoring K2 allowed the same activity to resume.
  The CLI profile directories no longer contained the synthetic conversation
  markers after cleanup. Both local logouts succeeded.
- **Connected desktop** — Ran the Simplified Chinese React interface in
  jsdom with the Electron bridge manager, the Python bridge and a temporary
  Core profile. For Grok and Kimi Code, the UI listed the expected providers,
  registered the account, requested device sign-in, refreshed the session
  and submitted one model connection and member assignment. The resulting
  member completed a tool request and returned the simulated answer.
  Browser approval, model traffic and the Habitat driver were simulated.
  A separate test with a synthetic Codex app-server covered linking,
  rechecking usage, selecting the model and reasoning effort, committing
  the assignment and returning a Reef tool result. No Codex browser login
  or inference was initiated during assignment.
- **Repeatable offline checks** — [Core service and member tests](../tests/core/test_coding_subscriptions.py)
  use synthetic executables. The [desktop access](../desktop/src/features/settings/Access.test.tsx)
  and [Electron bridge](../desktop/electron/bridge.test.ts) tests use simulated
  accounts and browser opening. These tests require no vendor package or
  login and cannot certify future CLI behavior.
- **MiniMax SDK** — Verified the [1.0.31 npm archive](https://registry.npmjs.org/mmx-cli/1.0.31)
  against its published SHA-512 digest. In Node 24, substituted an in-memory
  response for every `fetch` and used a synthetic profile. Nine checks
  covered missing credentials, tool requests, tool results, quota versus
  balance, token rotation, denied renewal, complete streams, truncated
  streams and key-only selection. A truncated stream ended without a
  terminal event or an SDK error. Require a terminal event before acting.
- **REEF protocol checks** — Used a fake transport and disabled socket
  creation. Six two-step fixtures covered Kimi's two protocol shapes and
  the global and China URL shapes for GLM and MiniMax. Tool identifiers and
  results survived. [Transcript conversion](../reef/brains/_impl/protocol_convert.py#L221-L347)
  discarded synthetic `reasoning_content` and `thinking` blocks. Verify
  the history requirements of any non-K3 model selected for a pilot.
