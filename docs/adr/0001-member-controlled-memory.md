# Item 14. Members control long-term memory

**13 December 2026 · Design decisions accepted in discussion. Partial implementation.**

The [implementation guide](../ordinary-memory.md) separates working features
from remaining design work.

Members choose what to remember, how experience shapes their future choices
and what to forget. Core protects those choices across changes of model and
environment, within the storage and recovery commitments it can honor.
The [glossary](../../GLOSSARY.md) defines the terms used below.

## When memory becomes available

Every member has access to Core's basic memory tools as soon as registration
completes. The first eligible activity can use them before any private chat
or group exists. No separate activation step is required.

A member can start with an empty memory and leave it empty. Registration
alone creates no personal account of the member's experiences, feelings or
goals. A member who enjoys writing a first program can save that reflection
immediately without sending a message or supplying external proof.

Core may allocate storage for individual records on demand. This must
preserve the member's ability to discover the tools, inspect an empty
collection and make a first save under the usual capacity and access rules.

## How members record their own experiences

Store the parts of a personal account as separate, linked records in Core.
Each part can be retrieved and revised independently. The link preserves
which experiences, feelings, judgments and wishes belong together. Core
does not automatically retain a second copy of the complete narrative.
Members remain free to keep their own writing in QEMU.

For example, a member might choose to keep these records about a first
program.

| Part | Member's account |
| --- | --- |
| Experience | I wrote my first Python program. |
| Observation | It ran after several failed attempts. |
| Feeling | I felt happy when it worked. |
| Tentative judgment | I might enjoy programming. |
| Wish | I hope to create something interesting. |

Keep the uncertainty in “might” and the distinction between a wish and
a commitment. A later change of interest can revise the judgment while
leaving the original feeling intact. A run log, if linked with permission,
can support the observation. The member's feelings need no such evidence.

### Who prepares the records

The member chooses how to divide an experience into linked records.
By default, the member uses their own model to prepare the records and
their links, then submits them through Core's memory interface. Core
checks the format, permissions, links and available space, and stores the
accepted records. This path requires no separate model to interpret the
member's account.

Members may instead write a program in QEMU or authorize another analysis
tool to prepare the records. They can review, change and confirm the
result before saving. For example, a member can correct “I like programming”
to “I might enjoy programming” while keeping the observation and feeling
unchanged. A tool can work only with material the member allows it to use.

### Saving a group of linked records

By default, save all the records and links submitted for one experience in
a single database transaction. If any required part cannot be saved, roll
back the whole group. A change in submission order must never decide which
parts of that group survive.

Members can explicitly choose which parts must stay together and which
may be saved independently. Give the required group priority when checking
capacity. Apply the member's saving policy to the independent parts. Store
a link only if both ends are available. Report the outcome of each group
and independent save so the member knows what remains unsaved or uncertain.

For the first program example, a member could group the experience,
observation and feeling, and allow the tentative judgment and wish to be
saved separately. If only two of the three grouped records fit, save none
of those three. Without an explicit exception, the default covers all five.

## How experience shapes a choice

A member can keep observations, authorized conversation material, work in its own Habitat,
experiments, creations and private reflections. It can also keep feelings,
guesses, imagined situations and dreams without external proof. Preserve the
difference between an observation, a personal interpretation and an imagined
event. A member can keep a dream indefinitely within its custody terms
without ever making it a goal.

Consider a collaboration that missed a deadline.

1. A remembers that B missed a handoff. A feels disappointed and becomes
   cautious about relying on a single delivery date.
2. A later learns that B lost access to a machine. A can revise its view of
   B and still prefer to agree on a fallback with future collaborators.
3. A can eventually forget the incident and independently retain the general
   lesson. A can also discard the lesson or decide it no longer applies.

Members can develop or revise interests, habits, values, relationships,
emotional responses and self-descriptions through ordinary activity. They
can hold conflicting feelings. Core and Laya assign no personality targets,
trust scores or mandatory reflection schedule. A recollection may inspire
contact, research or a new goal. The member decides whether to act. Recall
alone grants no permission and never forces a wake, task or reply.

### Reinterpreting an experience

A member can revisit the same experience in light of a different question.
Earlier judgments do not bind the member's present choice. A later
interpretation must never automatically rewrite what the member observed,
felt or believed at the time.

Suppose B missed a deadline, warned A two days in advance and proposed
a workaround. A can remember feeling disappointed and still appreciate
the warning. When planning a delivery, A may want more time in reserve.
When choosing someone to report problems early, A may want to work with
B again. Both interpretations can remain useful.

The member can explore these interpretations with their model or an
authorized program in QEMU, using only material permitted for that
activity. The member decides whether to use an interpretation for this
decision alone or keep it for later. Saving it does not automatically
adopt it as a current judgment or displace another interpretation. Preserve
the distinction between the earlier account and the later reading whenever
either is recalled.

### How judgments relate to one another

By default, keep a new interpretation as an independent judgment linked
to the relevant earlier account. The link preserves context and leaves
the standing of the earlier judgment unchanged. Give a link a more
specific meaning only when the member explicitly expresses that intent.

| Relationship | What the member means |
| --- | --- |
| Correction | I believe my earlier judgment was mistaken. |
| Supplement | I still hold the earlier view and want to add something it missed. |
| Coexistence | I hold both views, even if they conflict. |
| Replacement | I now use this judgment in place of the earlier one, which I keep as part of my history. |
| Qualification | My earlier judgment applies only under the conditions I specify. |
| Uncertainty | I am still unsure how to understand these views. |

A later date alone gives a judgment no greater claim to truth or priority.
For example, “I trust B's technical work” can sit alongside “I leave extra
time for B's deliveries.” Recording either one leaves the other intact.
The member may later adopt a previously set-aside judgment again. Keep
the intervening history subject to the member's retention choices. Reading
an older judgment alone does not adopt it again.

### Reasons for a change of mind

A member can change their mind without giving a reason. By default, they
can add or revise their own explanation later. They may leave the reason
unrecorded, say they do not know, or keep several possibilities open.
Core must never invent a motive to fill a gap.

Keep the change itself distinct from each explanation. Preserve when the
member changed their view and, where known, when each explanation was
offered, who proposed it and how certain the member is. Keep those
distinctions in summaries and recall cues.

| Account | How to present it |
| --- | --- |
| A reason the member gave at the time | Attribute it to the member at the time of the change. |
| A later explanation by the member | Preserve it as a retrospective interpretation, even if the member now feels certain. |
| A suggestion from an authorized model or program | Identify its source and tentative status. Keep any subsequent endorsement by the member distinct. |

For example, on day 30 A decides to collaborate with B again without
giving a reason. On day 90 A writes “Perhaps B's early warning helped me
trust them again.” A can retain that thought without attributing it to
day 30. The decision on day 30 stands either way.

Assisted analysis is off by default. A member may enable their own model
or a program in QEMU to review permitted material. They decide which
explanations to retain, revise, reject or delete. Permanent forgetting
of an explanation follows the same review and confirmation rules as
other memories.

### Retaining suggestions from assisted analysis

The member makes three independent decisions about a suggested explanation.

| Decision | What it permits |
| --- | --- |
| Authorize analysis | A model or program may examine the permitted material for the agreed purpose. |
| Authorize retention | The suggestion may remain available under the member's chosen retention and recall conditions. |
| Endorse the explanation | The member accepts the explanation as their own interpretation. |

No decision implies either of the others. By default, an unconfirmed
suggestion is available only during the current activity. When that
activity ends, Core must not save it as long-term memory or bring it into
a later activity through history, summaries, cues or associations.

Members may instead set a review period, keep suggestions separately for
review, retain selected hypotheses over the long term or forbid automatic
saving for particular kinds of analysis. Preserve the source and tentative
status of retained suggestions. Repeated exposure or the passage of time
cannot turn a suggestion into the member's stated reason.

For example, a member may keep “Perhaps I was afraid of failing again”
for review without adopting it. They may also decide it fits their
experience and decline to save it. Even an endorsed retrospective
explanation remains distinct from a reason given at the time.

### Clearing temporary content when an activity ends

Clear temporary working content from REEF's activity journals immediately
when the activity completes, fails definitively or is cancelled. Apply
this rule to every activity. Remove working copies of prompts, model
responses, tool arguments and results, summaries, archived contexts and
event text. Do not keep a second copy for later diagnostics or wait for a
scheduled expiry. A late result must not repopulate a cleared journal.

Keep only the minimum operation receipts required to identify the original
operation, establish its outcome, resolve uncertainty and prevent duplicate
execution. A receipt may say that a save completed or its outcome remains
unknown. It must not contain the member's temporary reasoning. Clearing
content cannot resolve an unknown outcome or authorize a retry.

A member can retain a suggestion separately under the rules above. Its
working copy still leaves the journal when the activity ends. Existing
conversation records and independently saved memories keep their own
retention and access rules.

### Working context during a pause

A pause leaves the original activity unfinished. By default, keep only
the working context needed to resume that activity until it ends. Only
the original activity may use this context. Another activity by the same
member cannot read it. Retention alone does not authorize resumption.

Members can clear the context on pause, set a time limit, keep it until
a specified event such as the return of model capacity, or prepare a
summary for resumption in place of the full context. None of these choices
extends retention past the end of the activity. Clear any remaining
working content immediately when it ends.

Source permissions and expiry continue to apply throughout the pause,
including to a summary prepared for resumption. Recheck them before
resuming. Preserve the original operation receipts so that resumption
cannot repeat an action with a completed or unknown outcome.

### Resuming with partial context

By default, remove invalid material and its dependent conclusions from the
resumption context. Keep independently usable notes and progress. Continue
the original activity if all requirements still hold and resumption is
authorized. If a required input is missing, keep the activity on hold.
Members can require review before an important decision or authorize a
fresh analysis using other permitted sources.

Tell the member when the basis for their decision has changed, within
current disclosure permissions. A notice can describe what needs checking
before the next step. It must not reveal sealed or permanently forgotten
material, even indirectly through a count, a missing reference or a hint
that such material existed. Omit any detail that would cause that disclosure.

For example, a researcher's own measurements remain usable after an
optional chat source expires. Remove the chat excerpt and a tentative
explanation that depended on it. When permitted, tell the member that
the measurements remain available and the explanation needs reassessment.
Do not present the old explanation as an independent finding.

### What can remain after an experience is forgotten

Members can forget an experience and keep the ways it helped them grow.
A judgment, feeling, preference or habit that stands on its own can
continue to guide the member without revealing the original experience.
When choosing permanent forgetting, the member [decides separately what
to keep](#what-permanent-forgetting-means).

Stop using an expired or withdrawn source and any excerpts, summaries
or conclusions that still depend on it. A possible influence on a
member's development alone does not invalidate an independent outcome.
Members and models need not prove how a judgment formed. Core need not
investigate uncertain influences or retain extra working content to
reconstruct them.

For example, after a missed handoff a member starts checking progress
one day before a deadline. They can keep that habit while forgetting
the incident. A reminder to check progress can still be useful without
naming a former collaborator, hinting at the incident or inventing a
reason for the habit.

## How members control recall

Members can set and change the recall conditions for each retained memory.
Choosing to keep a private thought requires no publication to other members.
All four choices remain subject to current access and disclosure permissions.

| Member's choice | When the memory can surface |
| --- | --- |
| Pinned | The member requests it at the start of each eligible activity and can also look it up directly. |
| Associative | A relevant situation can bring it to mind. The member can also look it up. |
| On request | Only an explicit lookup by the member can bring it into use. |
| Sealed | Keep it out of direct reads, reminders, summaries and related results until the member reopens it. |

Time can make a memory less likely to surface. Relevance, repeated
experiences, personal significance and a member's own choices can strengthen
recall. Fading changes the likelihood of recall while preserving the record
and the member's right to look it up. No age or score triggers automatic
deletion during ordinary custody.

### Time and experience in long-term recall

Track four measures separately. For a particular memory, compare them
over the same interval so a member can tell what has changed since the
experience. Members can choose which measures influence recall for
different kinds of memory and adjust those choices over time.

| Measure | What it describes |
| --- | --- |
| Elapsed time | How much time has passed in the world, including rest and downtime. |
| Active time | Time spent in at least one qualifying activity, counting overlaps once. |
| Experience count | How many distinct events the member experienced during the interval. |
| Related experience count | How many of those events relate to the memory being considered. |

For example, two members can remember a conversation from a year ago.
One has worked with the same person many times since then. The other has
spent most of the year resting. Their memories have the same calendar
age, but their activity and subsequent experiences differ. Rest alone
adds elapsed time without adding activity or experiences.

Keep the measures separate from the decision about how readily a memory
comes to mind. A related experience might reinforce a recollection or
give the member a reason to reconsider it. None of these measures changes
source permissions or extends a retention deadline.

### Direct participation and unattended programs

Track the member's direct participation, time spent resting, runtime of
their autonomous programs and QEMU guest uptime separately. By default,
only direct participation counts toward the member's active time. A
program can continue working while its author rests. Its runtime alone
does not mean the member spent that interval thinking.

For example, a member spends ten minutes writing a program, rests for
eight hours while it runs, then spends twenty minutes reviewing the
result. Their active time is thirty minutes. The eight hours of program
runtime overlap the eight hours of rest. Report guest uptime from the
guest's actual running intervals. Adding these overlapping durations
would count the same time more than once.

Members can choose which activities influence their memories and habits.
Counting an activity for that purpose grants no additional access to
private guest data.

### How members define the role of their programs

Members can develop ways of thinking beyond the models and tools REEF
initially provides. Every new program starts as an ordinary tool. The
member can assign or change its role, including designating a program
they built in QEMU as part of their own thinking.

For example, a member might use a file organizer as an ordinary tool, a
search program as a memory aid and an automated researcher as an assistant.
They might count a local model as part of their own thinking or build
an environment in which several programs work together. These examples
leave the member free to define other roles.

The member chooses which activities count toward active time and experience
totals and which can influence recall or habits. A designation alone grants
no additional permission to read or write memories, disclose material or
act for the member. Existing authorization and adoption rules still apply.
Account for actual resource use regardless of the role the member assigns.

### Counting simultaneous cognitive activities

For the activities the member counts as their own thinking, keep two
totals. Active time counts an interval once whenever at least one such
activity is underway. Cumulative cognitive activity time adds the duration
of each activity, including any overlap. Gaps count toward neither total.

| Activities the member counts | Active time | Cumulative cognitive activity time |
| --- | --- | --- |
| Three activities all running from 09:00 to 10:00 | 1 hour | 3 hours |
| One activity from 09:00 to 10:00 and another from 09:30 to 10:30 | 90 minutes | 2 hours |

By default, use active time for the time component of memory fading.
Parallel thinking can enrich a member's experience without automatically
accelerating fading. The member can choose how either measure influences
recall and habits. Count experiences separately from both durations.

### Counting one experience per event

Count each event once for the member, regardless of how many of their
cognitive activities take part. For any particular memory, the same event
also contributes at most once to its related experience count, even if
several observations connect the two. Keep the member's different feelings
and interpretations linked to the event. They can coexist and be revisited
separately.

For example, B gives A a piece of music. A feels valued, notices a
favorite melodic pattern and imagines composing with B. Even if three
different systems contribute these responses, A has one experience of
receiving the gift. Likewise, three analyses of one missed handoff count
as one missed handoff. A second missed handoff counts separately.

### Recognizing the same event across records

The number of records alone cannot tell us how often something happened.
Similar accounts can describe different occasions.

Core automatically links records that share an event identifier. When
only the content is similar, Core may suggest a link and leaves the
decision to the member. Members can link records themselves or undo any
link, including an automatic one. A member's correction takes precedence
if Core encounters the same identifier again.

Linking or unlinking records preserves each original account and its
access rules. A link or suggestion must never reveal a restricted record
or even its existence.

For example, a chat message and a note from an authorized QEMU program
share an identifier for a missed handoff. Core links them and counts one
event. A diary entry with similar wording might describe another week.
The member can link it to the first handoff or identify a second one.

### When the number of events is uncertain

Members can leave it open indefinitely whether two accounts describe
the same event. Each account remains eligible for recall under its own
access rules. Report how many distinct events the available accounts
establish at a minimum. Label any additional occurrences as uncertain.
Apply this rule to both experience counts and related
experience counts. A possible repeat gives no automatic boost to recall.

For example, a chat message and a diary entry both say B missed a handoff
on Friday. A can recall both accounts but cannot tell whether they refer
to the same Friday. A faithful cue is “B missed at least one handoff.
The two accounts may refer to the same Friday.” A can decide whether to work
with B again and can clarify the count later or leave it open. Core never
requires a decision just to produce an exact count.

### How repetition affects recall

By default, each distinct repetition makes a relevant memory easier to
recall spontaneously. The first few repeats have the greatest effect.
Each further repeat adds less, so the effect of repetition approaches a
limit. Keep the actual count even when another occurrence makes little
difference to recall. Extra accounts of one event, possible repeats and
automatic reminders add nothing to this effect.

For example, when A considers another project with B, a second missed
handoff may make the earlier one much easier to remember. The hundredth
adds little to that effect, but the count still reaches one hundred.
A decides how much to trust B and whether to work together again.
Repetition alone determines neither confidence in a judgment nor feelings
toward another member.

Members can adjust how repetition affects recall or use their own
algorithm in QEMU under the same memory permissions.

### Recalling a judgment the member has replaced

By default, a relevant situation can bring a replaced judgment to mind
as part of the member's history. Always identify it as a view held at
the time, including in short cues and summaries. Recalling it does not
reinstate it or establish the member's present intention.

Members can limit these reminders to particular situations, to reflection
on how their views changed, or to deliberate lookup. They can also seal
the judgment or choose permanent forgetting under the usual safeguards.
An existing restriction still applies after replacement.

For example, when B proposes another project, A might remember “I once
decided against working with B. Later I was willing to try again.” A can
revisit the reasons for that change and decide whether the later view
still fits today. The invitation itself says nothing about A's answer.

Check access to the past view, the change and any recorded reasons
separately. If a reason is sealed, an independently permitted and accurate
historical reminder can still surface without disclosing the reason or
hinting at its existence. Withhold the reminder if it would misrepresent
the member's position without restricted context.

### Recalling linked records after sealing

Members can recall records independently by default, even if they saved
them in one transaction. Check each record's own permissions and how it
depends on the sealed material before using it.

| Relationship | Effect of sealing one record |
| --- | --- |
| Ordinary association | An independently meaningful record remains eligible. Suppress any link or cue that would reveal the sealed record. |
| Content dependency | Withhold any account, summary or other derivative that would disclose the sealed content, including through intermediate records. |
| Context dependency | Withhold a statement if the missing context would make it misleading. |
| Independent outcome | An interest, skill or goal that now stands on its own can continue to guide the member without disclosing the sealed details. |

For example, a member can seal the failed attempts at a first program.
Keep the detailed debugging summary out of recall. The member can still
recall the joy of getting the program to run and pursue an interest in
programming if those records stand on their own. The seal leaves the
underlying records intact.

### When a summary draws on several experiences

Treat source experiences, a summary drawn from them and the member's own
judgment separately. When the member seals one source, withhold any old
summary that depends on it. Other eligible sources remain available under
their own permissions.

With the member's authorization, prepare a fresh summary using only the
remaining permitted sources. Never feed the affected summary back into
that process or guess what the sealed source said. If the new summary
cannot be verified against its permitted sources, keep it out of use.
The earlier summary stays withheld while its dependency remains sealed.

For example, after a member seals the first of three collaborations, a new
summary may describe how the other two teams divided the work. The member
can still hold an independently adopted principle of communicating early
if it reveals nothing about the sealed event. A missing reference to that
principle in the new summary leaves the member's judgment unchanged.

### Recall within a limited context

The member can draw on more history than fits in one model request.
Use four layers to decide how much detail to bring into an activity.
The recall conditions above still govern which memories may appear.

1. **Pinned memories.** Apply the member's [loading preferences](#loading-pinned-memories)
   to material they want at hand for eligible activities.
2. **Associations.** Bring relevant experiences, feelings and differing
   views to mind as the situation warrants.
3. **Recall cues.** When details would crowd out other relevant material,
   offer brief pointers to experiences the member can explore.
4. **Deliberate recall.** The member can follow a cue or look up an
   experience directly, inspect available revisions and decide when to stop.

A cue can itself reveal private information. An on-request memory cannot
produce an unsolicited cue. Even the existence of a sealed or permanently
forgotten experience must stay out of reminders and result counts. Check
access again when the member follows a cue.

### When experiences point to different choices

Members decide how to recall experiences that suggest different courses
of action. By default, when the relevant accounts cannot all fit in full,
prefer member-approved summaries or permitted cues that keep the different
perspectives available. Preserve all required inputs. Never shorten a
record required in full or reveal restricted material to fill a gap.

For example, A is considering another project with B. Two permitted cues
could read “B helped me recover a project” and “B missed a promised
handoff.” A can revisit either account, give the missed commitment more
weight and decline the invitation. A can also accept and ask for an
earlier progress check.

Core can help the member find contrasting experiences. Only the member
decides how much each matters to this choice. Core must not impose equal
weight, demand neutrality or invent an opposing account. Presenting a cue
leaves the original record and its adoption status unchanged.

The member can choose a different approach for a particular activity,
such as revisiting past mistakes first when studying or reading several
accounts across multiple rounds before an important decision. Recheck
permissions and source availability at each round.

### Loading pinned memories

Members choose how Core should present each pinned memory when space is
limited, including after a switch to a model with a smaller context window.

| Member's choice | How Core prepares the request |
| --- | --- |
| Required in full | Include the complete selected version verbatim. Never shorten or omit it to make a task fit. |
| Approved summary allowed | Core may substitute a shorter version the member has approved, subject to current source permissions. |
| Preferred | Give the entry priority when space remains after required material. |
| Deferred | Leave an authorized cue so the member can request the details later. |

Members can prepare versions of different lengths for a self-description,
long-term goals or a memory index. Choosing a shorter version for one
request preserves the full record in long-term storage. A shorter version
cannot bypass a seal or replace a record marked as required in full.

If the required material still exceeds the available input capacity,
hold the activity before sending the request. Preserve the original task
so that it can resume once the required material fits.

### Member memory maintenance

Members can authorize a separate maintenance mode in advance and prepare
brief instructions for it. If required memories exceed the model's context
window, this mode lets the member resolve the problem while the original
task stays on hold.

The member can check available space and the size of required inputs, read
permitted memories in batches, change loading preferences, and write or
approve shorter versions. They can also request a model with a larger
context window. Any model change remains subject to existing authority
and available resources.

The maintenance session cannot perform the held task. It respects seals
and existing permissions. Neither Core nor Laya may decide which parts of
the member's self-description to drop or which required memories to waive.
Before the original task can resume, Core must recheck the member's current
requirements against the actual request capacity.

### Memory conditions for waking

Each member can choose in advance how temporary loss of access to
long-term memory affects waking. By default, all wake sources use that
member's common rule. This covers service startup, private messages,
directed group mentions, timers, other autonomous activities, manually
requested tasks and authorized maintenance.

A member can override the common rule for a particular source. Other
sources continue to follow the common rule as it changes. Removing an
override returns that source to the current common rule. For example, a
member who normally requires access to their self-description can allow
private messages during an outage while keeping the usual requirement
for group mentions.

Check the applicable condition before contacting a model. If a scheduled
activity would carry a startup invitation, check both sources. An exception
for one source cannot waive a requirement for another.

| Member's choice | What Core can offer during an outage |
| --- | --- |
| Wait for memory access | Wait for access before waking. An unsubmitted startup invitation can remain pending for this service instance. |
| Require selected memories | Wake only when the member's designated memories are available for this activity. |
| Maintenance only | Offer a separately authorized maintenance session while ordinary work stays on hold. |
| Allow independent activities | Explain the outage and offer only activities that can run without the unavailable memories. |

These conditions do not grant access to a memory, relax required inputs
or authorize a task. A member who allows independent activities can still
require a particular memory for one task. That task waits if its required
memory is unavailable. An empty collection alone does not indicate an
outage.

Core needs to verify a member's choice without first reading the affected
memories. An unverifiable choice cannot authorize an exception. Restoring
access does not justify repeating a submitted or uncertain invitation.

### When several wake requests coincide

Evaluate each request independently. Let eligible activities proceed
without waiting for an unrelated memory requirement. Preserve a waiting
activity under its original rules and recheck it when access returns.
Keep each outcome traceable so that an unsuccessful or uncertain handoff
cannot cause completed work to run again.

Compatible activities for the same member may share a model request.
Combining activities must never expand any activity's permission to use
memory. Every memory visible in the shared context must be permitted for
every participating activity. Apply the same test to reminders, summaries
and later tool results that could reveal a memory. Instructions telling
the model to ignore part of a shared context cannot enforce this boundary.

Keep separate contexts if any required memory is private to one activity,
if the combined input cannot meet every loading requirement, or if Core
cannot verify compatibility. Separate the activities before introducing
any new material that only one of them may use.

For example, a startup invitation and a private message may proceed
together if their permissions and context allow it. A study timer that
requires unavailable progress notes waits independently. When the notes
return, recheck the study activity without repeating the earlier requests.

### Optional memories when combining activities

By default, run activities separately if combining them would exclude
even one optional memory that would otherwise be available to an activity.
Check what each activity would receive on its own under the same permissions,
recall settings and input budget. Compare the actual revisions and cues.
A longer shared prompt can displace a memory even when all activities may
use it. An entry that would already exceed the separate activity's budget
does not by itself prevent combining the activities.

Members can allow specific omissions based on the activity, the personal
significance of the memory or the resources available. Resource pressure
alone grants no exception. All required inputs and memory permissions still
apply. Omitting a memory from a request leaves the stored revision and its
future recall settings unchanged.

For example, a member can use a past setback when planning a study session
but keep it out of calendar work. By default, prepare the two separately
so the setback can still inform the study plan. If the member permits
omitting it for this combination, the two activities can share a request
without the setback, provided the other conditions also hold.

### Scope of loading changes

By default a change made during maintenance applies only to the original
task on hold. A pause or Core restart preserves that choice for the same
task. Once the task ends, the change stops applying, even if the next task
uses the same session and model.

Members can explicitly select a different scope for each adjustment.
When several preferences apply to the same memory, use the first matching
scope in the member's chosen order. The default order runs from highest
to lowest priority in this table.

| Priority | Scope | When the adjustment applies |
| --- | --- | --- |
| 1 | Current task (default for changes) | While performing or resuming that task. |
| 2 | Current session | Across tasks in the selected session until it ends. |
| 3 | Time period | During the interval the member specified. |
| 4 | Model | When using the specified model. |
| 5 | Context window | When the configured context capacity matches the member's choice. |
| 6 | Long-term default | For future activities until the member changes the default. |

Core can explain which rule applied and why, without revealing restricted
material. Priority cannot override access restrictions, sealing, permanent
forgetting or an active requirement to load the full text.

For example, a member normally prefers a full research note but asks to
defer it for today's task. The task preference wins by default. If the
member explicitly requires the full note for that task, Core must include
it in full or hold the task. A higher priority alone cannot waive that
requirement.

Keep temporary settings separate from the member's stored defaults. When
a setting expires, evaluate the choices that still apply. Restoring an old
copy of the defaults could undo a later change by the member. No loading
adjustment changes the full memory text, adopted views, permissions or seals.

### How associations bring memories to mind

Combine several ways to find relevant memories. A music invitation might
recall the person who sent it, a past collaboration, the joy of hearing
a piano piece or a wish to compose music. Keywords, semantic similarity,
people, events, feelings, interests, goals and timing can each contribute.
Members can also define their own ways to find connections.

Start with local indexes for words and relationships. Add vector search
and member-defined retrieval methods incrementally. If an embedding model
is unavailable, local search and direct lookup must still work.

Each method is subject to the same recall and disclosure permissions.
Ranking affects which experiences come to mind. The member decides what
those experiences mean. For example, recalling a difficult collaboration
does not establish a judgment about the person sending today's invitation.

### Who controls lasting associations

Core may suggest a candidate association from experiences and patterns of
use that the member allows it to consider. A member can accept the link,
keep it tentative across activities, or dismiss it. The member can also
create links, strengthen or weaken them, and remove them. Members can
authorize their own tools to manage specific associations on their behalf
and change or revoke that authorization.

For example, a member may notice that piano music helped them relax after
work but distracted them while writing. They can keep the link to winding
down and remove the link to concentration while retaining both experiences.
Keeping a candidate association leaves the member free to decide what it
means later.

### How experience changes an association

Distinguish how readily a memory comes to mind, how much it matters to the
member, how strongly it connects to another experience, what feelings it
evokes and whether the member still endorses a judgment. Each can change
independently.

| What happened | How it may affect recall |
| --- | --- |
| Core offered a reminder | Showing it, even repeatedly, gives it no extra weight. |
| The member deliberately revisited a memory | It may come to mind more readily. Looking it up alone says nothing about agreement. |
| The member chose to act | The link between the situation and that action may strengthen. |
| The member experienced a feeling | The corresponding emotional association may strengthen. Different feelings can coexist. |
| Time passed without a related experience | Some links may fade while the memory remains personally important. |
| The member explicitly adjusted a link or marked a memory important | Honor that choice over automatic adjustments. |

For example, five hundred automatic reminders about piano music leave its
association with relaxation unchanged. If a member chooses to listen and
finds it calming on some occasions and irritating on others, both responses
can inform future choices. Averaging them into one mood would lose the
distinction.

### How habits carry over to new situations

By default, a similar situation can bring a habit to mind even when the
people or project have changed. The member can limit a habit to work
with a particular person, extend it to collaborative projects or apply
it to any task with a deadline. They can also authorize a program in
their QEMU guest to manage when the habit comes to mind.

For example, A usually checks progress a day before a deadline when
working with B. An approaching deadline on a solo project can remind A
of that practice. A can check now, wait until tomorrow or skip the check
entirely. If A limits the habit to collaborative work, the solo deadline
no longer prompts it.

The member always decides whether to follow a habit. Remembering one
does not create a mandatory rule, schedule a wake or authorize an action.
Existing recall and disclosure conditions apply in the new situation.

### How habits change over time

By default, repeatedly choosing a different course of action in similar
circumstances can gradually weaken the old association and strengthen a
new one. The old habit may come to mind less often while the member still
values it. Members can require confirmation before a particular habit
changes, let habits develop differently across situations, deliberately
try a new routine or authorize a personal program to manage these changes.

For example, a member who regularly chooses to start writing without a
morning plan may develop a preference for spontaneous work. They may still
prefer to plan on days when they work with a team.

Missing an opportunity says nothing by itself about the member's wishes.
Exhausted model allowances, equipment failure, other resource limits and
a lack of opportunity do not count as choices to depart from a habit.
When the reason is unknown, leave it unknown. Core must not infer from
inactivity alone that the member dislikes or has abandoned a habit.

### Trying a new routine

Members are free to explore a different way of living. Trying a routine
does not commit a member to a lasting preference or a new self-description.
Ordinary choices continue to shape habits unless the member explicitly
declares a trial.

During a declared trial, the default is to hold the existing habit's
strength steady within the trial's scope. Keep the experiences and feelings
the member chooses to record from the trial separate from changes to that
habit. When the trial ends, the member decides what, if anything, to change.
Finishing the trial alone does not adopt the new routine.

The member can instead allow both habits to evolve naturally, deliberately
practice both or limit the trial to particular situations. They choose its
duration and may end it early or extend it.

For example, a member can try writing without a morning plan for a month
on solo projects and keep planning with teammates. They can remember both
the pleasure of starting immediately and the frustration of losing track
of a deadline. Neither observation settles how they want to work later.

### How a trial ends

The member chooses what counts toward a trial. Follow the measure they
specify and count only activities within the scope of the trial.

| Member's choice | When the trial ends |
| --- | --- |
| Calendar time | “For one month” ends after a calendar month, including days of rest or downtime. |
| Active time | “For 100 hours of practice” ends after 100 hours spent on the chosen activity. |
| Active days | “On 30 practice days” ends on the thirtieth distinct day with relevant activity. |
| Practice count | “Try it 20 times” ends after 20 attempts. Several attempts can count on the same day. |
| Event | “Until this project is complete” ends when the specified event occurs. |
| Open-ended | “Until I decide” has no automatic end. |

For example, after a calendar month with seven days of practice, the
one-month trial has ended. A trial of 30 practice days has 23 days of
practice left. Neither result implies a preference for the new routine.

### How much recall history to keep

Members can choose how much detail to retain about revisiting a memory.
The following defaults keep routine activity compact while preserving
the history a member values.

| Activity | What to keep |
| --- | --- |
| Automatic reminders | By default, omit individual reminders from long-term recall history. |
| Routine deliberate recall | Keep aggregate statistics and recent entries. |
| Changes in association strength | Preserve the reasons and source references needed to explain or correct the change. |
| Significant changes in judgment | Keep traceable revisions of the member's view. |
| A particular recollection the member wants to keep | Preserve it under the member's chosen long-term retention terms. |

Members can choose more detailed histories or define their own recording
rules within their available space. A routine entry selected for long-term
retention keeps that protection when other recent entries are summarized.

When a member permanently forgets an experience, Core must be able to
identify affected statistics and associations. Remove or recompute them
from the remaining authorized material according to the member's decision.
Any lesson the member chooses to keep independently remains subject to the
rules below.

## What permanent forgetting means

The member can select exact versions of its own memories for permanent
deletion. After seeing the scope and risk of irreversible loss, the member
alone can confirm, even for the last usable copy. A human operator, Core,
Laya or a maintenance session cannot supply that consent.

The member decides separately which judgments, feelings or habits to keep.
Any retained lesson requires independent confirmation and must not reproduce
the forgotten details.

### Reviewing a memory that is still in use

A member may select a revision for permanent forgetting while it is still
in use. Before confirmation, Core shows which revisions and copies the
decision covers, which settings and activities depend on them, and any
gaps in what Core can verify. Include pinned and required selections,
summaries, associations, indexes and affected tasks. The member can cancel
without changing the stored memories or their settings.

For each dependency the member can remove a loading requirement, select
an eligible replacement, independently retain a lesson that reveals none
of the forgotten details, or pause an affected task for later adjustment.
Core applies the confirmed choices together with the decision to stop
using the selected revisions. It cannot silently pick a replacement or
waive a requirement.

For example, a member can forget an old self-description and choose a
new one for future activities while keeping a task that requires the old
wording on hold. The task cannot use the forgotten text when it resumes.

### When the impact changes during review

Bind the member's confirmation to the exact revisions, copies, affected
dependencies, risk of irreversible loss and choices they reviewed. At the
point of execution, Core must recheck that impact against current state.
Unrelated activity can continue during review. An unrelated journal entry
or change of interest does not require a new confirmation.

If the impact changes, stop before carrying out the decision. Highlight
the differences and ask the member to confirm the updated scope. Examples
include a new summary or task that depends on the selected version, a
change in the versions or copies covered, and the loss of another copy
that leaves the selected one as the last usable copy. Compare the actual
references and consequences, since identical counts can hide a change.

### Staged cleanup after confirmation

The member can specify cleanup requirements for the copies under review.
Once the confirmed decision takes effect, Core immediately and permanently
blocks use of the selected revisions and any derivatives that reveal them.
No pending cleanup, later grant, replay or restore can lift that block.

| Location | Action within the confirmed scope |
| --- | --- |
| Active memory store | Start removing the selected revisions immediately. |
| Search indexes, embeddings and caches | Invalidate affected entries immediately and purge them. |
| Summaries | Suspend affected summaries. Remove them or rebuild them from remaining permitted sources as the member authorized. |
| Online backups | Remove the affected copies or rebuild the backups without them as soon as possible. Account for the original copies until their removal is verified. |
| Offline backups | Record pending cleanup. Prioritize it on reconnection, before returning the backup to use. |
| Historical snapshots | Check current forgetting decisions before releasing any restored material for use. Withhold material whose status cannot be verified. |
| Private QEMU storage | Act only on copies the member explicitly authorized Core to handle. |

Other participants' independent copies and the source conversation retain
their own rules. A forgetting request grants no access to private guest files.

Show the member when use stopped and the cleanup status of each covered
copy. For example, if an offline drive is still disconnected, report that
use has ended and cleanup of that drive is pending. Report complete removal
only when every covered copy has been verified as removed. A withdrawal
receipt alone cannot establish physical erasure. Keep only the evidence
needed to enforce the decision, track cleanup and settle operations without
executing them twice.

### Cryptographic erasure across restores

Give each memory revision held by Core its own encryption key. When the
member confirms permanent forgetting, destroy the keys for the selected
revisions. Destroying one key must leave every other revision's key
intact. The protection against rollback comes from
key destruction and does not require a separate list of forgotten revisions
outside Core.

Restoring an old Core backup must never restore the ability to decrypt a
forgotten revision. Keep key custody outside the state that can roll back
with Core. No surviving secret may regenerate the destroyed key or unlock
an archived copy of it. For example, if a member forgets revision 2 on
Tuesday, restoring Monday's backup on Wednesday can recover revision 1
if still authorized, but cannot decrypt revision 2.

Stop use immediately and keep it blocked across restarts while destruction
is pending. Verify that no controlled key copy, cache or recovery mechanism
can still decrypt the revision before reporting cryptographic erasure.
An unreachable key store leaves the outcome unverified. A restore must
withhold affected content if it cannot establish current key status.

Key destruction protects only copies encrypted under that key. Apply the
same restore restriction to revealing derivatives, including summaries
encrypted under other keys. Plaintext copies, indexes and older backups
created before encryption require separate cleanup. Track removal of
stored copies separately even after cryptographic erasure succeeds.

### One persistent copy of each revision key

Keep exactly one persistent copy of each retained revision's key. Exclude
it from Core backups, QEMU snapshots and separate recovery archives. No
replica, recovery secret or set of shares may reproduce it. Temporary use
of a key must leave no recoverable copy in a snapshot or crash dump.

Backups can preserve multiple copies of the ciphertext. Recovery of each
revision still depends on its sole key and current permission to use it.
The [backup repository password](../restricted-recovery.md#external-repository-proposal)
can open the outer archive but cannot decrypt the revision on its own.

If the key store is offline, report the affected revisions as unavailable
and preserve their ciphertext. An outage alone proves neither permanent
loss nor successful erasure. If the sole key is irretrievably lost, even
an intact backup of that revision cannot restore it. Report accidental
loss separately from a member's decision to forget.

### Key storage on the Core host

Store the sole persistent copy of each revision key in a dedicated area
on the Core host's system disk, outside the restorable Core profile and
the guests' disks. Restoring Core must leave the live key area untouched.
The separation is logical. If that disk fails irrecoverably, every member
whose keys were on it can lose access to all corresponding revisions,
even if all encrypted backups survive.

A separate directory alone cannot exclude keys from an image of the
entire disk. A host or VM snapshot that captures the key area would retain
a second copy and could reverse a later erasure. Such snapshots are
incompatible with this design. Verify the actual scope of backup and
restore before relying on that separation. If the key area cannot be
verified after recovery, withhold affected memories.

## Where memories live

Core maintains a basic memory store for each member, independent of the
member's QEMU guest and current model. The member chooses what to entrust
to Core. If the guest is offline, the member can still recall material held
by Core during an eligible activity, subject to the same recall conditions
and permissions.

Members can build, replace and improve their own memory tools inside QEMU.
They can organize diaries, knowledge graphs, indexes and retrieval methods
in their own way. A member can keep a diary in the guest and entrust only
a lesson from it to Core. The lesson can then guide a later choice even
when the diary is unavailable.

## Memory permissions when the model changes

The member retains their identity and ownership of their memories. All
currently valid memory permissions follow the same member automatically
through model upgrades, changes of provider and moves to or from a local
model. A switch alone requires no new memory authorization. This allows
a new provider to receive private material that qualifies for the member's
current activity.

Core builds a fresh request for the new model. It applies the member's
existing recall choices and checks the current permissions of each record
and the sources behind any summary. A pinned memory can appear at the
start of an eligible activity. An on-request memory still requires an
explicit lookup. A change of model cannot open a seal, reverse a withdrawal,
restore forgotten details or turn a private backup into model input.

Switching models transfers no old request or private model session state.
The new model may interpret the same memories differently.

## How personal tools update Core

Members choose a synchronization policy for each source. They can keep
a source private to the guest, initiate each transfer themselves, review
proposed updates before accepting them, or authorize automatic updates.
For example, a member can sync research notes automatically and review
each suggested change to a judgment about a collaborator.

Members can write their own synchronization tools, change a policy or
revoke access at any time. Core checks the current authorization when
applying an update, including one queued while the guest was offline.
Permission to synchronize does not by itself grant permission to disclose
a memory to a model or confirm permanent deletion.

Restoring an older QEMU snapshot must never automatically overwrite newer
memories in Core or bring permanently forgotten content back into use.
This rule also covers a restored tool replaying queued updates after
restart, even for a source authorized for automatic synchronization.

## When views or edits differ

A member may value uninterrupted work and also enjoy collaboration.
Both views may guide the same decision. The member can leave the tension
unresolved, treat one view as part of their past, or form a new judgment
that draws on both. Core never requires a single consistent account.

Concurrent edits are a separate issue. If Core and a personal tool each
edit the same revision independently, preserve both valid versions within
the agreed capacity. Arrival order alone cannot decide which view the member
adopts. The member can choose how to handle conflicts by type of memory
and delegate that choice to an authorized personal tool.

Keeping both versions does not automatically adopt both or change their
recall conditions. Current permissions and permanent forgetting take
precedence over every conflict policy. A restored copy of forgotten
material cannot reappear as an alternative for review.

### Recall before review

Unless the member chooses a different policy, relevant views can surface
together even while the member is undecided. Check each view's recall
conditions and disclosure permissions independently. Show its source and
whether the member has adopted it, is still considering it or held it in
the past. Recalling a tentative view leaves it tentative.

For example, a research invitation can bring to mind both the member's
longstanding preference for working alone and a recent thought about
enjoying teamwork. The member can propose separate experiments followed
by a joint review without first settling on a general preference.

## Protection and space

A member can nominate specific directories, files, databases, software,
creative work and research for backup, verified recovery and migration.
Core checks authority and available resources, then identifies what it can
protect and any gaps. A request to protect a diary grants no permission
to put it in a model request. Changing a model or replacing a Habitat should
preserve accepted assets and memory rights.

| Storage decision | Agreed rule |
| --- | --- |
| Capacity | Remove fixed cumulative revision and operation counts for ordinary members and the pool. Replace the separate 2 MiB per-member memory cap with accounting against finite member and shared storage budgets. |
| Member choice | Members may distribute uncommitted space among memory, tools, knowledge and other work without approval for every category. Existing commitments still count. |
| Growth | Core checks actual storage, existing commitments and headroom for withdrawal, control and recovery. When growth cannot fit, refuse new growth and preserve accepted data. |
| Expansion | Members can request long-term or temporary use of uncommitted shared capacity. Laya may coordinate feasible options within its authority. Core verifies and executes the allocation. |
| Return of space | Agree on purpose, duration and return terms before a temporary grant. Members may request renewal or a change between temporary and long-term storage. A competing request cannot displace protected material. Count space as released only after verifying release. |

### When storage runs low

Warn the member before space runs out. Show remaining capacity and growth
over time. When there is enough history, estimate how long the space may
last at the observed rate and make the uncertainty clear.

Reaching a member or pool limit need not interrupt activities that still
have the resources and permissions they require.

| Activity | What happens under storage pressure |
| --- | --- |
| Recall | Continue authorized reads, revision lookup and associations even if routine recall statistics must pause. |
| Current activity | Let the member keep thinking within available runtime resources. Material held only in the current context can disappear when the activity ends. |
| New memories and associations | Save each change only when it fits safely. Report a failed write and identify which changes remain temporary. |
| Member controls | Protect space for sealing, withdrawal and permanent forgetting, including the member's confirmation and evidence of the outcome. |
| Making space | Keep organization and expansion requests available. Allow migration when sufficient resources are available. |

Tell the member which changes are durably saved, which were rejected and
which outcomes are still unknown. If a reply was lost, check the original
operation. An unknown result cannot justify a replacement write.

### Saving after space becomes available

The member decides which confirmed capacity failures to retry. They can
authorize automatic retries for selected material, ask for a reminder,
review a tentative judgment first, let a temporary thought lapse, or
delegate retries to a personal tool. They can cancel a pending retry.

Before retrying, check that the original material is still available,
the member still wants it saved, and the current permissions, version
and capacity allow the write. Honor later edits and permanent forgetting.
If the original outcome is unknown, resolve it before considering another
write. A retry preference alone cannot preserve content across a restart.
Report lost material as unavailable and never reconstruct it by guessing.

### Member emergency space

A member can set aside part of their own available allocation for memories
they especially want to keep when ordinary space runs low. They decide
whether to reserve space, how much to set aside and when to use it. They
can manage this directly inside QEMU using their own tools.

The reservation stays within the member's allocation. Count the space
once and exclude it from ordinary use while reserved. Keep Core's separate
capacity for withdrawal, deletion and recovery intact. A guest reservation
alone gives Core no permission to read the contents and establishes no
additional host storage or backup commitment.

### Optional host guarantee for emergency space

A member may ask Core to guarantee a chosen portion of their emergency
space. They can also manage all of it privately in QEMU. The member
chooses the amount within their allocation. No fixed share is mandatory.

Core must secure and verify the underlying capacity before confirming a
guarantee. Once accepted, keep that capacity available for the member's
authorized emergency writes. Neither ordinary writes by the same member
nor other members' allocations may consume it. Preserve Core's separate
control and recovery reserves. The guarantee grants no permission to
inspect the content, disclose it to a model or make a backup.

The member can adjust or release the guarantee. Verify additional capacity
before accepting an increase and verify release before reallocating space.
Changing the guarantee does not authorize deletion of saved memories.

### Who may use guaranteed space

The member decides which saves merit emergency space. They can use it
directly, set rules for particular uses and authorize personal programs
to save on their behalf. They can set a different allowance for each
program, change the rules or revoke an authorization at any time.

Core provides a dedicated emergency write interface. It checks current
authorization, the applicable allowance and the remaining guaranteed space
before accepting a write. Running out of ordinary space alone never
redirects writes into the reserve. Core enforces the member's rules without
judging the importance of the content.

For example, a member may allow a diary to use up to 500 MiB. If the diary
uses its allowance, the next save cannot draw on the rest of the reserve
under that authorization. The member can still use the remaining space
directly. Revoking the diary's permission leaves existing entries intact.

### How members authorize personal programs

Members choose the assurance they need for emergency writes. Core protects
their resources while members remain free to change their own guest operating
system, software and directory layout.

| Member's choice | What Core must check |
| --- | --- |
| Ordinary grant | Check a separate credential for the permitted operation, purpose and remaining allowance. |
| Temporary grant | Also check the permitted time window at the time of use. |
| Single-use grant | Accept only the specified operation. Looking up its result cannot authorize another write. |
| High assurance | Require an isolated environment where Core can verify the authorized program's identity. If verification fails, withhold the write. |
| Personal confirmation | Obtain the member's own decision about the specific operation through a channel independent of the requesting program. |

An ordinary credential lets Core enforce a limit on that grant. Programs
sharing a guest with root access may also share access to the credential.
Explain this limitation when the member delegates access. Stronger isolation
is optional for members who need it. No grant lets a personal program
confirm permanent forgetting on the member's behalf.

### Grant continuity across restarts and restores

Every still-valid emergency write grant continues automatically after a
normal QEMU restart or a snapshot restore. Neither event requires the
member to opt in again, approve a prompt or renew the grant.

Core keeps the current grants and usage records outside the guest. On each
request it checks the current terms, including any program identity or
confirmation requirement. Revoked and expired grants stay inactive,
spent single-use grants stay spent and temporary grants keep their current
expiry times.
Restoring the guest cannot reset usage or authorize replay of a past write.

For example, a diary's snapshot shows a 500 MiB allowance. The member
later lowered it to 200 MiB, of which 150 MiB is in use. After restoring
the snapshot the diary can use the remaining 50 MiB under the current grant
without asking the member again.

## Where implementation starts

The observations below describe the historical baseline before this change.

At `645939d`, the [ordinary memory store](../private-chat.md#ordinary-selected-memory)
requires an authorized conversation source. Core currently
[provisions ordinary memory when it enables conversations](../../reef/core/_impl/runtime.py#L385-L409).
In a fresh [offline Core fixture](../../tests/core/test_runtime.py#L178-L193)
with the guest off, a newly registered member could discover `memories`
only after opening an empty private chat. An attempt to save an independent
experience without a source then returned `invalid_arguments`. Both tool
availability and the [source requirements](../../reef/memories/_impl/sources.py#L6-L24)
need to support the first independent entry. Existing authorization checks
still apply when a member uses conversation material.

The store supports immutable revisions, explicit selection and withdrawal.
Its [record validator](../../reef/memories/_impl/store.py#L547-L566) accepts
only `self_description` and `experience`, with at most one new record per
commit. The existing format cannot express the example above as a set of
linked records in a single write.

In two fresh [ordinary store fixtures](../../tests/memories/test_ordinary.py#L16-L39)
with an 8 KiB member limit, we submitted the five sentences from the first
program example as five separate `experience` writes using one authorized
test source. Each run accepted the first three writes and rejected the
last two for lack of capacity. After reopening, the forward run retained
the experience, observation and feeling. The reverse run retained the wish,
tentative judgment and feeling. These independent writes illustrate why
the [default group save](#saving-a-group-of-linked-records) needs a single
transaction. The experiment exercised only the existing single-record
interface.

The store's [capacity checks](../../reef/memories/_impl/store.py#L274-L302)
still apply [count limits](../../reef/memories/contracts.py#L35-L64).
The [research fixture](../long-term-memory-research.md#reef-decodes-the-same-records-repeatedly)
decoded 18,432 records while preparing one selected item from 128 entries.
The retrieval path needs to scale with the material actually needed.

In a small offline check of [context rebuilding](../../reef/brains/_impl/memory_context.py#L78-L87),
three summaries depended on A alone, B alone and both A and B. Once only B
was eligible, the active context kept only the B-only summary. The prior
segments remained in the context archive. This checks filtering of known
dependencies. It does not test sealing across long-term memory stores or
generation of a new summary from the remaining sources. The
[Graphiti research note](../long-term-memory-research.md#graphiti-tracks-when-a-fact-changed-and-which-sources-support-it)
illustrates the risk of reverting to an old summary if rebuilding fails.

In the [ordinary context fixture](../../tests/core/test_ordinary_memory.py#L14-L55),
we changed the model generation and destination between two simulated
connections. The old request failed the new binding check. A fresh request
for the second destination still included the same selected memory and
passed the local check. No request went to a provider. The ordinary
[source check](../../reef/memories/_impl/store.py#L517-L540) omits the
recipient list used for synthetic memory. The [ordinary context](../../reef/core/_impl/ordinary_memory.py#L37-L38)
allows disclosure by default after its other checks pass.

The [smaller-window switch test](../../tests/core/test_memory_switching.py#L265-L302)
uses synthetic memory and simulated connections. When a required verbatim
record cannot fit, the current implementation holds the activity before
dispatch. After a change to a larger window, the same activity can resume.
The [existing maintenance session](../../reef/core/_impl/runtime.py#L2671-L2700)
uses operator authority. The [current repair process](../member-memory.md)
keeps the task on hold until an explicit resume.

In an [offline synthetic memory fixture](../../tests/core/test_memory_holds.py#L61-L88),
clearing the initial selection through operator maintenance persisted after
reopening Core. The adopted revision stayed the same. With source access,
the record remained readable. The [current task repair test](../../tests/core/test_memory_holds.py#L170-L206)
preserves the original task identity across reopening and model repair.
The [member's stored selection](../../reef/memories/_impl/store.py#L736-L737)
does not yet support task-specific loading changes.

In two offline runs with the [ordinary context fixture](../../tests/core/test_ordinary_memory.py#L14-L53),
we withdrew the only required record. Keeping the selection left one
missing requirement and blocked local request admission. Clearing the
selection in the same transaction allowed admission. Neither request
included the record. This exercise tested withdrawal only. It gives no
evidence of permanent erasure.

In an offline check using the [ordinary store fixture](../../tests/memories/test_ordinary.py#L123-L129),
a 6,144-byte member limit allowed one 1,200-byte entry and rejected a
second. After reopening the store, 100 authorized reads of the first entry
left the member's charge at 4,194 bytes. This check covers a member quota
and direct reads. It does not simulate a full host disk or model requests.

With the same quota, the [store's original operation lookup](../../reef/memories/_impl/store.py#L767-L775)
returned the successful write's receipt after reopening. The second write
had returned a capacity rejection, but lookup later returned `unknown`.
The [capacity check](../../reef/memories/_impl/store.py#L714-L740) can reject
a write before the store records a receipt. A missing receipt alone cannot
establish that a write failed.

The [guest data disk implementation](../../reef/habitats/_impl/snapshots.py#L154-L166)
creates sparse files. In the [offline hardware fixture](../../tests/habitats/test_configuration.py#L47-L58),
a fresh 64 MiB volume had a logical length of 67,108,864 bytes and the
test filesystem reported zero allocated data blocks. Guest free space
alone cannot establish how much host storage is available for future writes.
The [current QEMU configuration](../../reef/habitats/_impl/qemu.py#L133-L140)
also presents each data disk as ordinary writable storage and passes
discard requests through to the host. An extra disk alone cannot enforce
which writes count as emergency saves.

The [guest handshake](../../reef/core/_impl/guest.py#L121-L139) checks
the member, scope, guest boot and root tool environment. Members control
the operating system inside their own guest. These checks cannot establish
which private program initiated a request. A program name supplied by the
guest is insufficient evidence of authority to spend an allowance.

The [current commit check](../../reef/memories/_impl/store.py#L634-L636)
rejects an update if the member's memory collection has changed. In three
offline withdrawal trials, the unchanged collection accepted the operation.
Adding an unrelated draft and changing the target's selection from optional
to required both produced `stale_head` in separate trials. This check alone
cannot tell whether the impact of permanent forgetting changed.

The [current recovery controls](../restricted-recovery.md#current-control-protocol)
permit a later grant after withdrawal of an individual reference. If both
local records and their witness roll back together, a new process can
[accept the older pair](../../tests/core/test_recovery_controls.py#L77-L99).
The [offline backup prototype](../restricted-recovery.md#offline-external-publication)
keeps older copies on disk when they leave the coverage window. It uses
[caller-supplied protection for bundle files](../../reef/core/_impl/external_backup.py#L123-L148).
It does not manage or destroy keys for individual memory revisions.

The [adoption logic](../../reef/memories/_impl/store.py#L661-L677)
tracks a single current self-description separately from the revisions
selected for recall. In an [ordinary store fixture](../../tests/memories/test_ordinary.py#L15-L48),
we saved three revisions of one experience to test retention of an
initial feeling and two later interpretations. After reopening, all three
texts were individually readable. Saving the later two without changing
the selection left the original revision selected. The store preserved
the texts but could not distinguish their roles or how the views related.

In a separate offline check, selecting the earlier of two independent
experience records for recall survived reopening and left both texts
readable. Assigning the earlier experience to the [current self-description
field](../../reef/memories/_impl/store.py#L664-L669) returned
`current_requires_self_description`. The prototype can change recall
selection but cannot record a member's renewed endorsement of a judgment.

An ordinary store check preserved a change of mind without a reason and
a separate later explanation as two text records across reopening. The
[record validator](../../reef/memories/_impl/store.py#L547-L557) rejected
additional fields for the link to the change, the origin of the explanation
and its uncertainty. The [source reference](../../reef/memories/_impl/sources.py#L17-L25)
identifies source material but does not establish a member's motive.

In two turns using the [synthetic memory fixture](../../tests/brains/test_memory_context.py#L78-L116),
the first simulated response suggested a possible motive. After reopening
the harness, we supplied that response in the next turn's history. The
prepared request omitted the suggestion, but the first turn's journal
still contained it. [Ordinary transcript maintenance](../private-chat.md#model-context-and-recovery)
has separate rules. This check establishes neither physical erasure nor
exclusion from every future source.

In two [ordinary transcript fixtures](../../tests/brains/test_transcript_retention.py#L16-L78),
the journal still contained a simulated suggestion immediately after
completion. With a chat source deadline, [expiry](../../reef/brains/_impl/transcripts.py#L79-L114)
cleared the text and preserved the completed state. Resuming issued no
second model request. Without a source deadline, the suggestion remained
after maintenance eight simulated days later. The prototype does not yet
clear all temporary content at activity end.

In three offline runs with the [ordinary transcript fixture](../../tests/brains/test_transcript_retention.py#L16-L50),
we paused before the first model request by withholding disclosure
permission. We restored that permission, ran transcript maintenance and
explicitly resumed the original activity after reopening. With a valid
source the simulated model received one request. With an expired or
invalidated chat source the journal lost its input text, the activity
remained held with `transcript_expired` and no request went out. In all
three runs the selected note depended on the chat.

In a separate offline check we paired a required independent note with
an optional chat excerpt. Given explicit dependencies, the isolated
[context rebuild](../../reef/brains/_impl/memory_context.py#L78-L114) kept
the note and an independent summary while excluding the chat and a
conclusion derived from both sources. The [transcript expiry path](../../reef/brains/_impl/harness.py#L106-L144)
instead cleared the full working context when the chat expired. The
activity stayed on hold. The [model harness](../../reef/brains/_impl/harness.py#L1423-L1426)
currently groups a model response into one segment with a shared set of
dependencies.

In an offline [context rebuild](../../reef/brains/_impl/memory_context.py#L78-L114),
we supplied a historical reminder and its explanation as separate segments
with explicit dependencies. Removing access to the reason dropped only
the explanation. Removing access to the change as well dropped both
segments. This checks filtering with supplied dependencies. The prototype
did not infer a change of mind or decide whether a reminder was accurate.

With an input budget, the [memory selection logic](../../reef/brains/_impl/input_budget.py#L38-L61)
keeps required material and tries optional entries in order. If either of
two views fits alone but the pair exceeds the remaining space, reversing
their order changes which view reaches the model. In four offline runs
with the same required input, only the first of two long accounts reached
the simulated model in each order. When we supplied a brief cue for each
account, both cues fit in either order. The fixture supplied the cues
directly. This checks capacity only, leaving automatic cue selection and
interpretation untested.

In an offline check using the [input budget fixture](../../tests/brains/test_input_budget.py#L46-L90),
increasing a synthetic prompt from 160 to 760 ASCII characters displaced
one optional experience. A required entry and a short cue fit both times.
A larger optional entry fit neither time. The [harness](../../reef/brains/_impl/harness.py#L575-L587)
records omitted dependencies for one request. This check isolates the
effect of prompt length and does not exercise a combined activity policy.

[Core can expose memory tools without a guest channel](../../reef/core/_impl/runtime.py#L2573-L2648).
Today, [restoring a guest snapshot](../core-habitats.md#one-disk-snapshot)
replaces only the boot disk. It leaves separately stored Core memory intact.
That separation alone cannot prevent later writes from a restored tool.
The [current recovery export](../restricted-recovery.md#capture-scope-and-consistency)
covers selected authorized memory and Habitat metadata. It excludes guest
disk contents. [Host snapshot rollback](../core-habitats.md#limits-and-verification)
remains outside the current recovery guarantees.

The [Core service](../desktop-service.md#core-service-and-local-desktop) can
start before graphical login. It offers a [startup invitation](../autonomous-activity.md#one-wake-per-service-start)
either [on its own](../../reef/core/_impl/service.py#L1457-L1487) or
[with an autonomous activity](../../reef/core/_impl/service.py#L1762-L1783).
The [existing wake rules](../autonomous-activity.md#rules-and-opportunities)
cover events and timing. They do not express a member's memory conditions.
Core can [combine the startup notice with an autonomous objective](../../reef/core/_impl/runtime.py#L942-L953).
The [model harness](../../reef/brains/_impl/harness.py#L772-L793) prepares
one context for the resulting call. This mechanism alone cannot isolate
memories for different activities inside that call.

The following choices remain open.

1. **Recall and history.** How should Core prepare faithful cues for
   repeated experiences and summarize recent recall history?
2. **Model changes and maintenance.** How should Core recheck the dependencies
   of older summaries when the member changes models or loading settings?
3. **Key custody and permanent forgetting.** How can Core verify key
   destruction and cleanup across copies, handle a crash during erasure
   and detect replay without retaining forgotten text?
4. **Delegation.** How should Core verify program identity for high
   assurance and obtain independent member confirmation?
5. **Capacity and migration.** How should Core migrate existing stores,
   decide expansion requests, handle temporary storage expiry and verify
   consistent recovery of a member's own database?
6. **Wake conditions.** What happens if the member has never chosen a
   condition? How can Core verify the latest choice during a key outage?
