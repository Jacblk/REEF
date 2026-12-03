# ChatGPT subscription allowance experiment

Status: draft experiment plan. The user has authorized this document, not a new
runtime controller or a live validation run. The 15% limit is a confirmed
experiment requirement; its implementation and effectiveness remain unverified.

## Purpose and confirmed conditions

Define and verify a Reef experiment that may consume at most 15% of the connected
account's total weekly subscription allowance. The percentage is not a fraction
of the account's currently remaining allowance and is not a monetary budget.

The user supplied these conditions during Core interface planning:

- The initial account is ChatGPT Pro 100. The supplied account screen shows
  $100/month and subscription management through Apple.
- One member already uses this same account through OAuth.
- The experiment's 15% setting belongs to Reef's experiment configuration.
  Its configuration key and controller have not yet been located.
- Only included subscription allowance may be used. Extra credits, additional
  purchases, paid continuation, and automatic account switching are excluded.
- Each member binds to one account. An account may serve several members within
  its aggregate concurrency limit.
- This experiment does not introduce a general cumulative model-call allowance
  for every member. It does not assign a separate 15% share to each future member.

The provider account, a provider application, a Reef experiment, and a Reef member
are distinct scopes. The experiment's configured percentage does not establish a
provider-enforced app cap, reserved capacity, or verified remaining allowance.

## Baseline and evidence

This document starts on `experiments` at
`468b404bab566cd72bb26a627bb44e836ddf6b03`. The separately inspected `main` baseline
was `6fedc4be47360fd3b0dabb2f03d3b1c7aa360fc4`. No branch synchronization or code
integration is included in this document change. Follow the
[development workflow](../../docs/development.md) before implementation and record
the exact source revision used by any later experiment run.

| Evidence | What it establishes | Limitation |
| --- | --- | --- |
| User account screen | The displayed plan, price, and subscription manager | Its 54% remaining reading and relative reset time are historical observations |
| User's report | A member already uses this account through OAuth; the experiment limit is 15% and belongs to Reef configuration | It does not identify the executable configuration or establish enforcement |
| Read-only deployment inspection | One located Core configuration contains per-task limits of 16 model steps, 32 tool calls, 32,768 observed tokens, 600 elapsed seconds, and a 90-second request timeout | No weekly percentage setting was found in that configuration; another controller may exist |
| Static source and deployment searches | The checked material records task budgets and observed model usage | The 15% measurement and stopping logic have not been located |

Machine-specific paths and account identifiers are omitted. No credentials,
private conversations, or new provider responses are included as evidence.

## Parameters still to determine

The selected value and its basis are fixed: 15% of total weekly account allowance.
The following details are needed to make that requirement executable.

| Parameter | Decision or evidence needed |
| --- | --- |
| Configuration owner | The experiment profile, configuration key, controller, and authority to change the limit |
| Charged activity | Which member activities and model requests count; how existing activity and later members enter the experiment |
| Measurement source | A reliable measure of subscription consumption attributable to the experiment; its unit, precision, freshness, and access method |
| Weekly period | The provider period identifier, reset boundary, treatment of a mid-period start, and handling of changed or missing period observations |
| Attribution | Treatment of use by other applications or members sharing the account; account-wide changes alone do not identify experiment consumption |
| Admission and stopping | Where new requests are admitted, how simultaneous requests are counted, and what margin is needed for delayed measurements or in-flight consumption |
| Unknown state | What further activity is allowed when observations or request outcomes are missing, stale, or uncertain, and how bounded verification works |
| Recovery | What evidence survives restart or rebinding; how unknown operations are reconciled without replay or resetting prior consumption |
| Evidence custody | The minimal retained observations and decisions, their access scope, and a finite retention period |

Local token totals, request counts, or elapsed time can be useful observations.
Without a validated conversion, they cannot demonstrate that the experiment has
used a particular percentage of the subscription allowance. If only an estimate
is available, document its method and uncertainty and revisit the enforcement
claim; do not label it an exact 15% hard cap.

## Proposed Core and interface contract

Expose the configured limit separately from measured consumption. A resource
snapshot should identify the account and experiment scope, configured fraction,
weekly basis, observation source and time, measurement status, admission state,
and actual reason for a restriction. Show unavailable values as unknown.

Members should receive trustworthy changes to their applicable resource state
and may adapt their activity. Core remains responsible for enforcing admission.
This does not require periodic model calls to inspect usage.

Reaching a reliably measured experiment limit should stop new affected requests.
It must not be presented as proof that the entire account has no allowance.
Already-started or uncertain requests retain their original operation identity;
a local timeout does not establish remote cancellation or zero consumption.

The selected chat behavior also applies: when reliable evidence denies an
unstarted human-triggered wake for no usable allowance, member activity, or full
account concurrency, return that recipient's actual failure reason immediately.
Do not queue or automatically revive the failed wake when resources recover.
Keep the saved message and other recipients' results separate.

These interface proposals do not establish an implemented protocol, a verified
meter, or a concurrency value. Provider restrictions and the included-only policy
need their own evidence for the actual route.

## Proposed verification and acceptance

1. Identify the configuration and controller, or design the missing mechanism.
   Record the source revision, scope, weekly basis, and observation method.
2. Use deterministic local observations to exercise available, near-limit,
   limit-reached, unknown, reset, and recovered states. Cover concurrent admission,
   duplicate observations, external account use, and restart.
3. Verify that unauthorized paid routes and account switching cannot be selected,
   and that member notices match the actual restriction and measurement status.
4. Check delayed results and uncertain requests without issuing replacement work
   or declaring their consumption zero. Preserve accepted messages and prevent
   automatic replay of previously failed human wakes.
5. Before a separately authorized live run, establish that the observation method
   and in-flight allowance can support the claimed cap. If they cannot, record
   that limitation and obtain a decision on a different experiment boundary.
6. Record observed outcomes and limitations separately from this plan. Synthetic
   checks alone do not establish the subscription percentage or provider controls.

Creating this document changes no running member, credentials, account settings,
or experiment configuration. No live usage or enforcement result is claimed.
