# Optional Core reminder mailbox

The reminder mailbox is **off by default** under `B54`. With no mailbox option,
`Core` has no reminder sender and `CoreService` has no reply poller. Snapshots
report `mailbox_configured: false` and `paused_unconfigured`. Core sends no
email, starts no seven-day timeout clock, and leaves pending birth requests and
Stage-A terminations waiting rather than silently withdrawing them.

For each ready birth request or Stage A episode, the first delivery failure
leaves a formal event. Subsequent failures update one durable summary with
count, first and last times and next retry. The current retry intervals are
2, 4, 8, 16, 32 and then 60 minutes. They survive restart and never extend a
deadline. The service exposes the number of pending retries and their total
failed attempts without mailbox text. Only a successful send starts the
seven-day clock. Low disk space can defer new mail while existing clocks and
protective controls remain effective.

The adapter is a restricted Core operator integration. It does not give members
an email tool, an address book, or any outbound email capability. Enabling it
and performing a live SMTP/IMAP test are separate operator actions; offline
tests do not perform either one.

## Owner-private configuration

Keep the JSON configuration and each password file outside the repository and
outside recovery staging. Supply the configuration only at Core startup:

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" serve \
  --reminder-mailbox-config "$REEF_MAILBOX_CONFIG"
```

`REEF_REMINDER_MAILBOX_CONFIG` is the equivalent environment setting. An empty
or omitted setting leaves the mailbox paused. An explicitly named missing,
insecure, or malformed file is a startup error; Core does not silently
downgrade to the paused state. The example system unit contains a commented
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

Core starts the seven-day clock only after SMTP accepts the message. A
connection, TLS, authentication, recipient, or send failure leaves the clock
unstarted and records the existing non-private delivery-failure event. After
acceptance, Core's adapter atomically replaces that target's prior correlation
in `decisions/reminder_mailbox_state.json`. The owner-private state contains no
passwords, addresses, subjects, or message bodies and is not a recovery export
source. Replacement makes a reply to an earlier reminder cycle stale.
For termination reminders the local correlation also records `stage_a_id`.
That ID stays out of the message. A reply to a withdrawn Stage A cannot stop
a new request's clock. For reminders sent before this field was stored, use
the in-REEF clock stop after checking the active Stage A.

## Reply polling is clock-stop only

When configured, `CoreService.poll_reminders()` polls replies **before**
evaluating outbound reminders and timeout withdrawal. Thus a reply already at
the server can stop a clock at its timeout boundary. Once the seven-day
deadline has passed, a late reply cannot reopen a birth request or a Stage A
termination even if the timeout sweep has yet to run. Poll failures produce only
`reply_poll_state: unavailable` and do not prevent outbound evaluation or stop
the service. Snapshot status contains counts and state codes, never addresses,
credentials, subjects, authentication responses, or bodies.

The poller skips IMAP when no active reminder clock has an unconsumed
correlation. Otherwise it selects the configured folder read-only and fetches
only allowlisted headers with `BODY.PEEK[HEADER.FIELDS ...]`. It never requests
or stores a reply body. It requires exactly one `From` address matching the
named human, rejects automated and bounce mail, and correlates the exact active
Message-ID or per-reminder subject token. Guessing a bare member or request ID
is insufficient. Successful matches call only `stop_birth_clock` or
`stop_termination_clock` with `channel="email_reply"`; subject words such as
"approve", "commit", or "stage_b" have no effect.

UIDVALIDITY, the last seen UID, and consumption state are stored durably.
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

Periodic SMTP/IMAP work runs on one guarded, non-reentrant background reminder
thread, not on the local socket accept thread. Direct `poll_reminders()` calls
remain synchronous for deterministic tests. Shutdown stops the loop and joins
its thread before closing Core.

The offline suite uses injected fake SMTP/IMAP transports and no real
credentials. Run the normal repository checks:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

Live delivery and live reply checks require separate authorization and remain
part of [Linux VM acceptance](linux-acceptance.md); passing offline tests does
not complete them.
