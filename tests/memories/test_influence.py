"""Member-directed changes of view and practice across activities."""

from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile, RevisionKeys


class InfluenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "memory"
        self.context = Context("a" * 32, "members:ordinary", str(uuid4()))
        self.now = 100 * 86400 * 10**9
        self.head = 0
        MemoryStore.provision(self.root, scope=self.context.scope,
            profile=OrdinaryMemoryProfile(2**20, 2**21, 2**24, 0))
        self.reopen()

    def reopen(self):
        self.store = MemoryStore(self.root, authorize=lambda *args: True, clock=lambda: self.now,
            source_authority=lambda *args: True, keys=RevisionKeys(self.root.parent / "keys"))

    def commit(self, **changes):
        outcome = self.store.execute(self.context, "commit", {"expected_head": self.head, **changes}, uuid4().hex)
        self.assertEqual(outcome.status, "known", outcome)
        self.head += 1
        return outcome.result

    def save(self, kind, body, *, adopt=False, **fields):
        return self.commit(record={"kind": kind, "body": body, "record_id": uuid4().hex, **fields},
                           adopt=adopt)["record"]

    def read(self, ref):
        result = self.store.execute(self.context, "read", ref)
        self.assertEqual(result.status, "known", result)
        return result.result

    def standing(self, ref):
        return self.read(ref)["guidance"]["standing"]

    def test_correction_overrides_future_imports_and_restores_only_available_links(self):
        first, second = uuid4().hex, uuid4().hex
        original = self.save("experience", "First note.", event_id=first, topics=["music"])
        target = self.save("feeling", "An impression.", event_id=first, topics=["music"])

        def counts():
            value = self.store.execute(self.context, "recall", {"topic": "music"}).result
            return value["minimum_events"], value["uncertain_events"]

        self.assertEqual(counts(), (1, 0))
        split = self.save("event_assignment", "These were separate occasions.",
                          event_id=second, influence={"target": target})
        self.assertEqual(counts(), (2, 0))
        updated = self.commit(record={"record_id": target["record_id"], "kind": "feeling",
            "body": "An earlier import.", "event_id": first, "topics": ["music"]})["record"]
        self.assertEqual(self.read(updated)["record"]["event_id"], first)
        self.assertEqual(counts(), (2, 0))
        unsure = self.save("event_assignment", "I am unsure.", event_id=second,
                           possible_repeat_of=first, influence={"target": updated})
        self.assertEqual(counts(), (1, 1))
        self.commit(seal=[unsure])
        self.reopen()
        self.assertEqual(counts(), (2, 0))
        history = self.read({**updated, "history_limit": 1})["history"]
        self.assertEqual(history["event_assignment"]["revision"], split["revision"])
        self.assertNotIn(unsure["revision"], str(history))
        self.commit(seal=[target])
        self.assertEqual(counts(), (1, 0))
        self.assertIsNone(self.read({**updated, "history_limit": 1})["history"]["event_assignment"])
        self.assertEqual(self.read(original)["record"]["event_id"], first)

    def test_only_explicit_eligible_recollections_count_and_recent_entries_are_bounded(self):
        event = self.save("experience", "I composed a short melody.", topics=["music"])
        for _ in range(2):
            self.read(event)
            self.store.execute(self.context, "recall", {"topic": "music"})
        self.assertNotIn("history", self.read(event))
        self.assertEqual(self.read({**event, "history_limit": 2})["history"]["count"], 0)
        self.assertEqual(self.head, 1)
        notes = []
        for i in range(3):
            self.now += 10
            notes.append(self.save("recollection", f"Revisited melody {i}.", influence={"target": event}))
        self.reopen()
        value = self.read({**event, "history_limit": 2})["history"]
        self.assertEqual(value["count"], 3)
        self.assertEqual([item["revision"] for item in value["recent"]], [x["revision"] for x in notes[:0:-1]])
        self.assertEqual(value["recent"][0]["recorded_ns"], self.now)
        self.assertNotIn("Revisited melody", str(value))
        self.commit(withdraw=[notes[1]])
        self.assertEqual(self.read({**event, "history_limit": 2})["history"]["count"], 2)
        self.assertEqual(self.store.execute(self.context, "read", {**event, "history_limit": 33}).status, "rejected")
        with self.store.migration(self.root.parent / "new", profile=self.store.profile) as target:
            self.root = target
            self.reopen()
        review = self.store.execute(self.context, "review_forgetting", {"reference": event}).result
        self.assertEqual(review["dependent_count"], 2)
        forgotten = self.store.execute(self.context, "forget", {"reference": event,
            "confirmation": review["confirmation"], "accept_irreversible_loss": True,
            "remove_selection": True}, uuid4().hex)
        self.assertEqual(forgotten.status, "known", forgotten)
        for ref in [event, *notes]:
            self.assertEqual(self.store.execute(self.context, "read", {**ref, "history_limit": 1}).status, "rejected")

    def test_an_explicit_change_can_be_reversed_without_rewriting_experience(self):
        event = uuid4().hex
        feeling = self.save("feeling", "I felt disappointed.", event_id=event)
        old = self.save("judgment", "I should decline.", event_id=event, topics=["handoff"], adopt=True)
        new = self.save("preference", "I prefer trying again.", topics=["handoff"])
        self.assertEqual((self.standing(old), self.standing(new)), ("adopted", "considering"))
        result = self.commit(views=[{"reference": new, "standing": "adopted"},
                                    {"reference": old, "standing": "historical"}])
        self.reopen()
        self.assertEqual((self.standing(old), self.standing(new)), ("historical", "adopted"))
        self.assertEqual(self.read(feeling)["record"]["body"], "I felt disappointed.")
        self.assertIsNone(self.store.execute(self.context, "catalog", {}).result["current"])
        self.commit(views=[{"reference": old, "standing": "adopted"}])
        self.assertEqual((self.standing(old), self.standing(new)), ("adopted", "adopted"))
        change = self.read(result["changes"][1])["record"]
        self.assertEqual(change["body"], "historical")
        self.assertEqual(change["influence"]["target"], old)
        self.assertEqual(change["influence"]["recorded_ns"], self.now)

    def test_sealed_context_withholds_derivatives_and_leaves_independent_habit(self):
        first = self.save("experience", "The handoff failed.", topics=["team"])
        lesson = self.save("judgment", "It was a timing problem.", topics=["team"],
                           influence={"depends_on": [first]}, adopt=True)
        summary = self.save("reflection", "It was just that problem.", topics=["team"],
                            influence={"depends_on": [lesson]})
        habit = self.save("habit", "Check early.", topics=["team"], adopt=True)
        self.commit(seal=[first])
        self.reopen()
        for ref in (first, lesson, summary):
            self.assertEqual(self.store.execute(self.context, "read", ref).status, "rejected")
            self.assertNotIn(ref, self.store.execute(self.context, "catalog", {}).result["records"])
        self.assertEqual(self.store.execute(self.context, "recall", {"topic": "team"}).result["records"], [habit])
        self.commit(unseal=[first])
        self.assertIn("just that", self.read(summary)["record"]["body"])
        self.assertEqual(self.standing(lesson), "adopted")
        review = self.store.execute(self.context, "review_forgetting", {"reference": first}).result
        self.assertIn(lesson, review["dependent_memories"])
        forgotten = self.store.execute(self.context, "forget", {"reference": first,
            "confirmation": review["confirmation"], "accept_irreversible_loss": True, "remove_selection": True},
            uuid4().hex)
        self.assertEqual(forgotten.status, "known", forgotten)
        self.assertEqual(self.store.execute(self.context, "read", summary).status, "rejected")
        self.assertEqual(self.standing(habit), "adopted")

    def practice(self, target, outcome, event=None, **fields):
        return self.save("choice", "My actual choice.", event_id=event or uuid4().hex,
                         influence={"target": target, "outcome": outcome, **fields})

    def test_edits_keep_event_identity_and_corrections_do_not_boost_recall(self):
        original = uuid4().hex
        first = self.save("experience", "A lesson.", event_id=original, topics=["piano"])
        self.save("experience", "Swimming lessons.", topics=["swimming"])
        independent = self.save("experience", "Another pool.", topics=["swimming"])
        for index, edit in enumerate(({}, {"event_id": uuid4().hex}, {"event_id": uuid4().hex})):
            current = self.commit(record={"record_id": first["record_id"], "kind": "experience",
                "body": f"Same lesson, edit {index}.", "topics": ["piano"], **edit})["record"]
            self.reopen()
            self.assertEqual(self.read(current)["record"]["event_id"], edit.get("event_id", original))
            recall = self.store.execute(self.context, "recall", {"topics": ["piano", "swimming"]}).result
            self.assertEqual(recall["minimum_events"], 3)
            self.assertEqual(recall["records"][0], independent)
            self.assertIn(first, recall["records"])
        self.save("experience", "Separate lesson.", event_id=uuid4().hex, topics=["piano"])
        self.assertEqual(self.store.execute(self.context, "recall", {"topic": "piano"}).result["minimum_events"], 2)

    def test_one_edited_choice_does_not_count_as_multiple_practice_events(self):
        target = self.save("habit", "Plan first.")
        first = self.practice(target, "followed")
        self.commit(record={"record_id": first["record_id"], "kind": "choice",
            "body": "Edited account.", "event_id": uuid4().hex,
            "influence": {"target": target, "outcome": "followed"}})
        self.assertEqual(self.read(target)["guidance"]["followed"], 1)

    def test_real_choices_shift_recall_but_missed_opportunities_and_reads_do_not(self):
        new = self.save("habit", "Start writing immediately.", topics=["writing"])
        old = self.save("habit", "Plan first.", topics=["writing"], adopt=True)
        def recall():
            return self.store.execute(self.context, "recall", {"topic": "writing"}).result["records"]
        self.assertEqual(recall(), [old, new])
        self.practice(old, "blocked")
        self.practice(old, "unknown")
        self.assertEqual(self.read(old)["guidance"]["departed"], 0)
        event = uuid4().hex
        for _ in range(2):
            self.practice(old, "departed", event, alternative=new)
        self.reopen()
        for _ in range(5):
            self.assertEqual(recall(), [new, old])
        self.assertEqual(self.read(old)["guidance"]["departed"], 1)
        self.assertEqual(self.read(new)["guidance"]["followed"], 1)
        self.assertEqual((self.standing(old), self.standing(new)), ("adopted", "considering"))
        locked = self.save("habit", "Check citations.", influence={"learning": "confirm"})
        self.practice(locked, "followed")
        self.assertEqual(self.read(locked)["guidance"]["followed"], 0)
        self.practice(locked, "followed", confirmed=True)
        self.assertEqual(self.read(locked)["guidance"]["followed"], 1)

    def trial(self, target, measure, **options):
        return self.save("trial", "Try a different routine.", influence={
            "target": target, "measure": measure, **options})

    def progress(self, trial):
        return self.read(trial)["guidance"]["trial"]

    def update(self, trial, action, **fields):
        return self.save("trial_update", "Adjust practice.", influence={"target": trial, "action": action, **fields})

    def test_only_declared_in_scope_trial_holds_the_existing_habit(self):
        old = self.save("habit", "Plan first.", adopt=True)
        new = self.save("habit", "Improvise.")
        trial = self.trial(old, "attempts", limit=2, scope=["solo"], alternative=new)
        self.practice(old, "departed", situation=["team"], alternative=new)
        self.practice(old, "blocked", situation=["solo"])
        self.assertEqual(self.progress(trial)["progress"], 0)
        event = uuid4().hex
        for _ in range(2):
            self.practice(old, "departed", event, situation=["solo"], alternative=new)
        self.reopen()
        self.assertEqual(self.progress(trial)["progress"], 1)
        self.practice(old, "departed", situation=["solo"], alternative=new)
        self.assertFalse(self.progress(trial)["active"])
        self.assertEqual(self.read(old)["guidance"]["departed"], 1)
        self.assertEqual(self.standing(new), "considering")
        self.practice(old, "departed", situation=["solo"], alternative=new)
        self.assertEqual(self.read(old)["guidance"]["departed"], 2)
        self.assertEqual(self.standing(old), "adopted")

    def test_overlap_counts_once_rest_counts_only_toward_calendar(self):
        habit = self.save("habit", "Play scales.", adopt=True)
        start = self.now
        hour = 3600 * 10**9
        active = self.trial(habit, "active_ns", limit=3 * hour)
        days = self.trial(habit, "days", limit=3)
        month = self.trial(habit, "calendar", limit=start + 30 * 24 * hour)
        self.now += hour
        self.practice(habit, "followed", started_ns=start)
        self.now += hour
        self.practice(habit, "followed", started_ns=start + hour // 2)
        self.now += 31 * 24 * hour
        self.reopen()
        self.assertFalse(self.progress(month)["active"])
        self.assertEqual(self.progress(active)["progress"], 2 * hour)
        self.assertEqual(self.progress(days)["progress"], 1)
        self.update(days, "extend", limit=4)
        self.now += hour
        self.practice(habit, "followed", started_ns=self.now - hour)
        self.assertFalse(self.progress(active)["active"])
        self.assertEqual(self.progress(days)["limit"], 4)
        self.assertEqual(self.progress(days)["progress"], 2)
        self.update(days, "end")
        self.assertFalse(self.progress(days)["active"])
        self.assertEqual(self.read(habit)["guidance"]["followed"], 0)

    def test_event_and_open_trials_allow_member_control_and_natural_learning(self):
        habit = self.save("habit", "Sketch daily.")
        project = self.trial(habit, "event", event="delivery", scope=["work"])
        personal = self.trial(habit, "open", scope=["solo"], policy="evolve")
        self.practice(habit, "followed", situation=["solo"])
        self.update(project, "event", event="delivery")
        self.assertFalse(self.progress(project)["active"])
        self.assertTrue(self.progress(personal)["active"])
        self.assertEqual(self.read(habit)["guidance"]["followed"], 1)
        self.update(personal, "end")
        self.assertFalse(self.progress(personal)["active"])

    def test_later_suggestion_stays_tentative_until_separately_endorsed(self):
        before = self.save("judgment", "I should decline.", adopt=True)
        after = self.save("judgment", "I can try again.")
        saved = self.commit(record={"kind": "relationship", "record_id": uuid4().hex,
            "body": "My choice changed.", "influence": {"earlier": before, "later": after,
                                                          "relation": "replacement"}},
            views=[{"reference": before, "standing": "historical"},
                   {"reference": after, "standing": "adopted"}])
        change = saved["changes"][1]
        self.now += 60 * 86400 * 10**9
        why = self.save("explanation", "Perhaps I valued the early warning.",
            influence={"target": change, "origin": "program", "certainty": "possible"})
        self.assertEqual(self.standing(why), "considering")
        self.commit(views=[{"reference": why, "standing": "adopted"}])
        explanation = self.read(why)["record"]["influence"]
        self.assertEqual(explanation["recorded_ns"], self.now)
        self.assertEqual(explanation["timing"], "retrospective")
        self.assertEqual(explanation["origin"], "program")
        self.assertEqual(self.standing(why), "adopted")
        self.commit(seal=[why])
        self.assertEqual(self.standing(after), "adopted")
        self.assertEqual(self.read(saved["record"])["record"]["influence"]["relation"], "replacement")

    def test_replay_under_capacity_and_revoked_source_remove_only_eligible_influence(self):
        first = self.save("preference", "I usually sketch.", topics=["drawing"])
        other = self.save("preference", "Sometimes I paint.", topics=["drawing"])
        source = {"source_id": "conversation:" + "b" * 32 + ":" + "c" * 32,
                  "revision": "1", "content_sha256": "d" * 64}
        event = self.save("experience", "We painted.", source=source)
        arguments = {"expected_head": self.head, "record": {"record_id": uuid4().hex, "kind": "choice",
            "body": "Paint today.", "event_id": uuid4().hex, "influence": {
                "target": first, "alternative": other, "outcome": "departed", "depends_on": [event]}}}
        op = uuid4().hex
        result = self.store.execute(self.context, "commit", arguments, op)
        self.assertEqual(result.status, "known", result)
        self.reopen()
        self.now += 500
        self.assertEqual(self.store.execute(self.context, "commit", arguments, op), result)
        self.assertEqual(self.read(other)["guidance"]["followed"], 1)
        grant = self.store.update_source(self.context, source["source_id"], {
            "revision": "1", "content_sha256": source["content_sha256"], "current": True,
            "readable": False, "use_allowed": False, "recipients": []}, expected_epoch=1)
        self.assertEqual(grant.status, "known")
        self.assertEqual(self.read(first)["guidance"]["departed"], 0)
        self.assertEqual(self.read(other)["guidance"]["followed"], 0)
        self.assertEqual(self.store.execute(self.context, "read", result.result["record"]).status, "rejected")

    def test_a_lost_source_cannot_leave_a_required_derivative_pinned(self):
        source = self.save("experience", "A private event.")
        belief = self.save("judgment", "A dependent conclusion.", influence={"depends_on": [source]})
        pin = {"mode": "exact", "requirement": "required", **belief}
        self.commit(selection=[pin])
        denied = self.store.execute(self.context, "commit", {"expected_head": self.head, "seal": [source]}, uuid4().hex)
        self.assertEqual(denied.reason, "selection_decision_required")
        review = self.store.execute(self.context, "review_forgetting", {"reference": source}).result
        self.assertEqual(review["selection"], [pin])
        args = {"reference": source, "confirmation": review["confirmation"],
                "accept_irreversible_loss": True, "remove_selection": True}
        self.assertEqual(self.store.execute(self.context, "forget", args, uuid4().hex).status, "known")
        self.assertEqual(self.store.execute(self.context, "catalog", {}).result["selection"], [])

    def test_an_ended_trial_cannot_reopen_after_sealing_or_migration(self):
        routine = self.save("habit", "Plan first.")
        trial = self.trial(routine, "attempts", limit=1)
        attempt = self.practice(routine, "departed")
        self.assertFalse(self.progress(trial)["active"])
        self.commit(seal=[attempt])
        self.assertFalse(self.progress(trial)["active"])
        profile = self.store.profile
        with self.store.migration(self.root.parent / "migrated", profile=profile) as destination:
            self.root = destination
        self.reopen()
        self.assertFalse(self.progress(trial)["active"])
        self.practice(routine, "followed")
        self.assertEqual(self.read(routine)["guidance"]["followed"], 1)
        with self.store.recovery_snapshot([self.context]) as snapshot:
            self.assertEqual(snapshot["members"][0]["collection"]["head"], self.head)

    def test_only_a_member_standing_change_can_replace_a_view(self):
        old = self.save("judgment", "Try again.", adopt=True, topics=["effort"])
        newer = self.save("judgment", "Pause.")
        change = self.commit(views=[{"reference": old, "standing": "adopted"}])["changes"][0]
        def rejected(record):
            outcome = self.store.execute(self.context, "commit", {"expected_head": self.head,
                "record": record}, uuid4().hex)
            self.assertEqual(outcome.status, "rejected")
        rejected({"record_id": change["record_id"], "kind": "experience", "body": "Another record."})
        rejected({"record_id": uuid4().hex, "kind": "relationship", "body": "Invalid replacement.",
                  "influence": {"relation": "replacement", "earlier": old, "later": newer}})
        self.assertEqual(self.standing(old), "adopted")
        tip = self.commit(views=[{"reference": old, "standing": "historical"}])["changes"][0]
        self.commit(seal=[tip])
        self.assertNotIn(old, self.store.execute(self.context, "recall", {"topic": "effort"}).result["records"])
        self.commit(unseal=[tip])
        self.assertEqual(self.standing(old), "historical")

    def test_withdrawn_source_allows_independent_writes_and_detaches_affected_pins_on_forgetting(self):
        source = self.save("experience", "Private.")
        dependent = self.save("reflection", "My interpretation.", influence={"depends_on": [source]})
        pin = {"mode": "exact", "requirement": "required", **dependent}
        self.commit(selection=[pin])
        receipt = self.commit(withdraw=[source])
        for step in range(2):
            catalog = self.store.execute(self.context, "catalog", {}).result
            self.assertEqual(receipt["committed_head"], catalog["head"])
            self.assertEqual(receipt["resolved_initial"], [{**pin, "available": False}])
            self.assertEqual(receipt["resolved_initial"], catalog["resolved_initial"])
            self.assertEqual(receipt["initial"], catalog["initial"])
            if step == 0:
                self.reopen()
                receipt = self.commit(record={"record_id": uuid4().hex, "kind": "feeling", "body": "Unrelated."})
        review = self.store.execute(self.context, "review_forgetting", {"reference": source}).result
        self.assertEqual(review["selection"], [pin])
        args = {"reference": source, "confirmation": review["confirmation"],
                "accept_irreversible_loss": True, "remove_selection": False}
        self.assertEqual(self.store.execute(self.context, "forget", args, uuid4().hex).reason,
                         "selection_decision_required")

    def test_conflicting_trial_extensions_and_forged_attribution_fail_atomically(self):
        habit = self.save("habit", "Walk first.")
        trial = self.trial(habit, "attempts", limit=1)
        event = uuid4().hex
        updates = [{"record_id": uuid4().hex, "kind": "trial_update", "event_id": event,
                    "body": "Extend.", "influence": {"action": "extend", "target": trial, "limit": limit}}
                   for limit in (6, 2)]
        result = self.store.execute(self.context, "commit", {"expected_head": self.head, "records": updates}, uuid4().hex)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.progress(trial)["limit"], 1)
        change = self.commit(views=[{"reference": habit, "standing": "adopted",
            "reason": {"body": "I enjoy walking.", "certainty": "certain"}}])
        reason = self.read(change["reasons"][0])["record"]
        self.assertEqual(reason["influence"]["timing"], "at_change")
        self.assertEqual(reason["influence"]["origin"], "member")
        forged = {"record_id": uuid4().hex, "kind": "explanation", "body": "A later claim.",
                  "influence": {"target": change["changes"][0], "origin": "program", "timing": "at_change",
                                "certainty": "certain"}}
        outcome = self.store.execute(self.context, "commit", {"expected_head": self.head, "record": forged}, uuid4().hex)
        self.assertEqual(outcome.status, "rejected")
        foreign = Context("b" * 32, self.context.scope, self.context.guest_boot)
        self.assertEqual(self.store.execute(foreign, "commit", {"expected_head": 0,
            "views": [{"reference": habit, "standing": "adopted"}]}, uuid4().hex).status, "rejected")

    def test_unknown_or_incomplete_links_never_create_a_partial_change(self):
        known = self.save("judgment", "I prefer to start slowly.")
        missing = {"record_id": uuid4().hex, "revision": "0" * 64}
        result = self.store.execute(self.context, "commit", {"expected_head": self.head,
            "views": [{"reference": known, "standing": "adopted"}, {"reference": missing, "standing": "adopted"}]},
            uuid4().hex)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.standing(known), "considering")
        self.assertEqual(self.store.capacity(self.context).result["member_records"], 1)
