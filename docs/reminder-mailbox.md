# Optional Core reminder mailbox

The reminder mailbox is **off by default** under `B54`. With neither a saved mailbox
nor an operator-supplied sender, Core has no sender or reply poller. Snapshots
report `mailbox_configured: false` and `paused_unconfigured`. Core sends no
email, starts no seven-day timeout clock, and leaves pending birth requests and
Stage-A terminations waiting.

For each ready birth request or Stage A episode, the first delivery failure
leaves a formal event. Subsequent failures update one durable summary with
count, first and last times and next retry. The current retry intervals are
2, 4, 8, 16, 32 and then 60 minutes. They survive restart and never extend a
deadline. The service exposes the number of pending retries and their total
failed attempts without mailbox text. Only a successful send starts the
seven-day clock. Low disk space can defer new mail while existing clocks and
protective controls remain effective.

If delivery cannot be confirmed, the mailbox panel shows the number of
outstanding confirmations. Review the affected requests in Reef. A clock
started with reply checking enabled waits for the required mailbox scan
even after a restart or an unreadable configuration. A missing scan cannot
authorize an automatic withdrawal.

The adapter is a restricted Core operator integration. It does not give members
an email tool, an address book, or any outbound email capability. Enabling it
and performing a live SMTP/IMAP test are separate operator actions. The offline
suite only exercises synthetic accounts and transports.

## Set up email in the desktop

Connect to the intended Linux Core profile. **Interactive Preview** simulates
these steps in memory. Use example values there.

1. Open **Settings & System → Email & notifications → Set up email**.
2. Enter a dedicated sender address and the named human's recipient address.
   Use the provider's SMTP host, port, TLS mode and app password. A blank
   username defaults to the sender address.
3. Regular users must configure read-only IMAP over TLS for the same inbox
   before submitting a birth request. Both servers must have public addresses.
   An administrator can configure SMTP alone. The administrator's externally
   supplied mailbox is read-only in the desktop. A matched reply can stop a
   countdown. Decisions still require the named human in Reef.
4. Confirm and choose **Enable reminders**. Core applies the settings immediately
   and reloads them on service restart. Saving checks the configuration locally.
   It sends no test email and makes no claim about delivery. Eligible reminders
   can be sent on the next background evaluation.

**Replace settings** requires all fields again. **Disable reminders** stops
sending and reply polling and removes managed credentials. Already started
clocks remain active. Use the controls in Reef to stop them. If cleanup is
pending, check disk capacity and permissions on the Core host. Core retries
cleanup on the next managed load or change.

The private service actions are `mailbox_status`, `mailbox_configure` and
`mailbox_disable`. Changes require the last observed `expected_revision`
(including `null` for a new profile) and refuse a stale revision or an in-flight
reminder evaluation. The `configuration` object for the desktop contains exactly
`sender_address`, `recipient_address`, `smtp` and optionally `imap`. Each
server contains `host`, `port`, `security`, `username` and `password`.
The startup file's version, password paths, timeout and optional polling
settings are excluded from this request. The bridge carries the values in the request only. Responses
expose flags, source and revision without addresses, hostnames or credentials.

Core maintains `reminder-mailbox/` under the selected private profile (0700).
A replacement stages 0600 password files and atomically publishes
`active.json` with the corresponding file names. A disabled configuration
retains its revision to reject stale writes. Keep these files out of backups
that lack equivalent protection. Damaged storage blocks changes and leaves
managed sending paused.

## Owner-private startup configuration

Keep the JSON configuration and each password file outside the repository and
outside recovery staging. To manage the mailbox outside the desktop, supply
an explicit file when starting Core.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" serve \
  --reminder-mailbox-config "$REEF_MAILBOX_CONFIG"
```

`REEF_REMINDER_MAILBOX_CONFIG` is the equivalent environment setting. An
explicit configuration takes precedence and is read-only in the desktop.
Removing it on restart restores any previously saved desktop settings. Disable
the managed mailbox first if it should remain off. An explicitly named missing,
insecure, or malformed file is a startup error. The example system unit contains a commented
`Environment=` line that remains disabled by default.

A version-1 configuration has this shape:

```json
{
  "version": 1,
  "sender_address": "reef-sender@example.invalid",
  "recipient_address": "named-human@example.invalid",
  "smtp": {
    "host": "smtp.example.invalid",
    "port": 465,
    "security": "ssl",
    "username": "REPLACE_SMTP_USERNAME",
    "password_file": "/REPLACE/SMTP_PASSWORD_FILE",
    "timeout_seconds": 10
  },
  "imap": {
    "host": "imap.example.invalid",
    "port": 993,
    "security": "ssl",
    "username": "REPLACE_IMAP_USERNAME",
    "password_file": "/REPLACE/IMAP_PASSWORD_FILE",
    "folder": "INBOX",
    "timeout_seconds": 10,
    "require_auth_pass": false
  }
}
```

Use the dedicated REEF mailbox as `sender_address` and the named human's own
single address as `recipient_address`. Display names, multiple addresses,
lists, CC, BCC, and header-injected values are invalid. `smtp` is required;
`imap` is optional. Both support `ssl` and `starttls`, always with the default
verified TLS context, certificate checks, and hostname checks. Plaintext-only
SMTP is refused. Timeouts are integers from 1 through 30 seconds.

On POSIX, the configuration and password files must be canonical regular
files, not symlinks, with one hard link, the current effective UID as owner,
and no group or other permissions (`0600` or `0400`). Configuration files are
limited to 16,384 bytes, reject unknown and duplicate JSON keys, and must match
the schema exactly. Each password file contains exactly one non-empty trimmed
secret line and has its own size bound. Passwords are never accepted through
CLI arguments, `core.json`, or SQLite.

If `imap` is omitted, outbound reminders still work. In-REEF clock-stop
commands remain available, reply polling returns `imap_not_configured`, and no
IMAP connection is attempted.

## Fixed, non-private reminders

The sender accepts only the exact versioned birth and Stage-A termination
payloads emitted by Core. Extra fields, including `initial_note`,
`reviewer_note`, or other private member data, invalidate the whole payload.

Each plain-text email has only the configured sender and one configured
recipient, a fresh per-send Message-ID, and a subject correlation tag:

```text
[REEF-REMINDER:birth:REQUEST_ID:PER_REMINDER_TOKEN]
[REEF-REMINDER:termination:MEMBER_ID:PER_REMINDER_TOKEN]
```

The fixed body contains only the reminder kind, non-private identifier, state,
UTC issue time, and this boundary: a reply **only stops the seven-day timeout
clock**; it **does not commit birth or Stage B termination**. Those effects
require formal confirmation inside REEF.

Before SMTP, Core validates the proposed state and durably reserves the
target, token, Message-ID and reminder episode. A new delivery must fit both
the 4,096-record and 1 MiB limits, including space for IMAP progress. Consumed
and inactive records can be reclaimed. A transport failure before submission
or a definite refusal releases the reservation for the usual retry schedule.
Only SMTP acceptance followed by durable confirmation starts a seven-day
clock. Confirmation replaces the previous correlation for that target.

If acceptance is uncertain, including interruption after submission or
failure to save confirmation or an unreadable DATA acknowledgement,
Core leaves the clock unstarted. The same
episode cannot send again automatically, even after restart. The service
reports `delivery_uncertain_count` separately from delivery failures. A
verified reply to a pending reservation retains only a derived operation ID
and contributes to `unconfirmed_reply_count`. It cannot establish a clock
or act as a decision. Check the provider's delivery records before resolving
the episode in Reef. Keep the reservation until the episode is resolved.

The owner-private `reminder_mailbox_state.json` lives under `decisions/`
for the administrator and under `humans/<human_id>/` for each other owner.
It contains no passwords, addresses, subjects or bodies. It is excluded
from recovery exports. Version 1 loads without manual conversion. The next
write uses version 2 with episode, reservation and scan metadata. Mailbox
configuration stays at version 1. Older binaries cannot load version 2.
Before upgrading, stop Core and retain a protected, consistent profile
snapshot. Roll back to it only if no subsequent delivery or decision would
be lost or replayed. Otherwise retain the newer state and reconcile pending
deliveries and clocks before downgrading. Do not delete the cursor or
pending records to force retries.

For termination reminders the local correlation also records `stage_a_id`.
That ID stays out of the message. A reply to a withdrawn Stage A cannot stop
a new request's clock. For reminders sent before this field was stored, use
the in-REEF clock stop after checking the active Stage A.

## Reply polling is clock-stop only

The administrator's reply poll precedes outbound evaluation in
`CoreService.poll_reminders()`. Other owners have independent background
polls. Each timeout check requires coverage for its own active correlation,
including when the worker is unavailable or still processing a page.
A competing approval or Stage B is refused with `reminder_scan_pending`
while that check is outstanding. Unrelated outbound evaluation continues.
An SMTP-only mailbox or intentionally disabled mailbox retains the usual
in-Reef clock and timeout behavior.

When IMAP is configured, a missing correlation or lost progress file
keeps the matching deadline pending. Recover the original private state
and poll again. For a lost checkpoint, an empty inbox cannot prove that
all mail at the deadline was inspected.

Each poll examines at most 256 messages. At the first observation at or
after a deadline, Core saves that clock's deadline, highest UID to examine
and highest UID already observed on time before fetching the page. New mail
cannot extend that range. For mail first seen after the boundary, the poller
uses IMAP `INTERNALDATE` at the server's one-second resolution. It ignores
the sender's `Date`. Correct server time and preservation of delivery dates
across mailbox moves are important. A missing required timestamp or failed
page leaves coverage unresolved. The next poll resumes from the last
durable UID. A timely reply can stop its original clock on a later page.

- `reply_poll_state` is `incomplete` while more mail remains and `polled`
  after coverage completes. `reply_scan_complete` indicates completion.
- `unavailable` indicates an unsuccessful poll. This provides no evidence
  of silence. A sustained outage can defer the affected withdrawal until
  access returns.
- `no_reply_count` counts due clocks with a completed scan and no valid
  reply. The separate timeout counts report actual withdrawals.

Status contains counts and state codes only. The poller skips IMAP when
there is no eligible clock or pending delivery to check. Otherwise it
selects the configured folder read-only and fetches server timestamps and
only allowlisted headers with `BODY.PEEK[HEADER.FIELDS ...]`. It never requests
or stores a reply body. It requires exactly one `From` address matching the
named human, rejects automated and bounce mail, and correlates the exact active
Message-ID or per-reminder subject token. Guessing a bare member or request ID
is insufficient. Matches use the birth or Stage A clock-stop logic
with `channel="email_reply"`. Subject words such as
"approve", "commit", or "stage_b" have no effect.

Core stores UIDVALIDITY, the last seen UID, and consumption state durably.
The cursor also carries a digest of the IMAP host, port, username, and
folder. A change to any of them or a legacy cursor without this digest
forces a new scan, even when the new folder reports the same UIDVALIDITY.
The new scan uses server delivery times for past deadlines. Consumed
correlations cannot become active again.
Repeated polls, UIDVALIDITY changes, and Core restarts therefore cannot replay
a clock stop or let an old reply stop a later cycle. Words in an email can never
invoke birth approval, Stage B, deletion, or another commit path.

### Email authentication trust boundary

Email headers are not independently trustworthy merely because they arrived
in the mailbox. The recipient check and random per-reminder correlation narrow
what Core accepts, but they do not prove a person's intent to approve a
lifecycle commitment. Operators should enforce SPF, DKIM, and DMARC at the
mail provider and understand which host inserts and protects
`Authentication-Results`. Setting `imap.require_auth_pass` to `true` requires
an explicit SPF, DKIM, or DMARC `pass` signal in that header; it is useful only
when the receiving trusted infrastructure reliably adds it. A remote or
unverified header is not proof.

This trust limitation is why email replies **never commit birth or Stage B
termination**, even with valid correlation and authentication signals. Use the
protected in-REEF interfaces for those formal decisions.

## Service behavior and verification

Periodic reminder evaluation runs on a guarded background thread. Direct
`poll_reminders()` calls synchronously evaluate the administrator mailbox
and dispatch independent polls for other owners. While an owner's IMAP poll
is still running, changing that mailbox returns `mailbox_busy`. Another
owner can change their own settings once the shared evaluation finishes.
Core rechecks the owner's access before applying a matched reply. If access
was suspended during the fetch, the reply stays unconsumed and the cursor
does not advance past it. A later authorized poll can check the same clock
and deadline again. Shutdown joins the workers before closing Core.

The offline suite uses injected fake SMTP/IMAP transports and no real
credentials. Run the normal repository checks:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

Live delivery and live reply checks require separate authorization and remain
part of [Linux VM acceptance](linux-acceptance.md); passing offline tests does
not complete them.
