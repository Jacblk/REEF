"""Ordinary memory custody and authorization of transient chat context."""

from contextlib import contextmanager
import json
import re
import shutil

from reef.memories import OrdinaryMemoryProfile

from .memory_context import SyntheticMemoryContext


def derive_ordinary_memory_profile(root, max_members):
    """Choose finite initial custody from observed disk supply, without a grant."""
    if type(max_members) is not int or max_members < 1:
        raise ValueError("A positive registered member capacity is required")
    free = shutil.disk_usage(root).free
    pool = free // 128
    member = pool // max_members
    if member < 1024:
        raise ValueError("Insufficient storage for ordinary memory custody")
    return OrdinaryMemoryProfile(max_member_bytes=member, max_bytes=pool,
        max_physical_bytes=4 * pool + 4 * 1024 ** 2,
        reserve_bytes=max(16 * 1024 ** 2, free // 64))


class OrdinaryMemoryContext(SyntheticMemoryContext):
    """Selected memories and bounded, revocable chat input share final checks.

    Chat segments are transient projection items, never memory-store commits.
    The root supplies current participant-scoped source observations; retained
    memory has its own independently acquired member-owned source grant.
    """

    clear_terminal_content = True

    def __init__(self, core, disclose=None):
        super().__init__(core, disclose or (lambda context, recipient, payload, manifest: True))

    @staticmethod
    def chat_dependency(reference):
        identity = reference["source_id"]
        token = "chat:" + identity.removeprefix("conversation:") + ":" + reference["revision"] + ":" + reference["content_sha256"]
        if OrdinaryMemoryContext.chat_reference(token) != reference:
            raise ValueError("An exact conversation source is required")
        return token

    @staticmethod
    def chat_reference(token):
        if type(token) is not str or re.fullmatch(r"chat:[0-9a-f]{32}:[0-9a-f]{32}:[A-Za-z0-9._-]{1,128}:[0-9a-f]{64}", token) is None:
            return None
        _, conversation, message, revision, content = token.split(":")
        return {"source_id": "conversation:" + conversation + ":" + message,
                "revision": revision, "content_sha256": content}

    @staticmethod
    def invitation_reference(token):
        if (type(token) is not str or re.fullmatch(
                r"invitation:[0-9a-f]{32}:[0-9a-f]{32}:[1-9][0-9]{0,18}", token) is None):
            return None
        _, invitation, member, expires = token.split(":")
        expires = int(expires)
        if expires > 2 ** 63 - 1:
            return None
        return {"invitation_id": invitation, "member_id": member, "expires_ns": expires}

    @staticmethod
    def invitation_dependency(invitation, member_id):
        if (type(invitation) is not dict or invitation.get("recipient_id") != member_id
                or type(invitation.get("expires_ns")) is not int):
            raise ValueError("An invitation belongs to its original recipient")
        token = "invitation:" + str(invitation.get("invitation_id")) + ":" + member_id + ":" + str(invitation["expires_ns"])
        if OrdinaryMemoryContext.invitation_reference(token) is None:
            raise ValueError("An exact invitation identity and expiry are required")
        return token

    def _invitation_available(self, member, reference):
        return (reference["member_id"] == member and self.core.conversation_invitation_valid(
            member, reference["invitation_id"], reference["expires_ns"]) is True)

    def _source_available(self, member, reference):
        observed = self.core.conversation_source(member, reference["source_id"], include_body=False)
        return (type(observed) is dict
                and all(observed.get(key) == value for key, value in reference.items()))

    def transcript_deadline(self, call, session, dependencies):
        """Bound working evidence by the earliest retained source, in seconds."""
        deadline = None
        for token in dependencies:
            invitation = self.invitation_reference(token)
            if invitation is not None:
                if not self._invitation_available(call.member_id, invitation):
                    return 0
                source_deadline = invitation["expires_ns"] / 1_000_000_000
            else:
                reference = self.chat_reference(token)
                if reference is None:
                    continue
                observed = self.core.conversation_source(call.member_id, reference["source_id"], include_body=False)
                if (type(observed) is not dict or any(observed.get(key) != value for key, value in reference.items())
                        or type(observed.get("expires_ns")) is not int):
                    return 0
                source_deadline = observed["expires_ns"] / 1_000_000_000
            deadline = source_deadline if deadline is None else min(deadline, source_deadline)
        return deadline

    @staticmethod
    def topics(prompt):
        words = re.findall(r"\w+", prompt[:2048])
        topics = dict.fromkeys(word for word in words if 1 < len(word) <= 64)
        for word in words:
            for run in re.findall(r"[一-鿿]{3,}", word):
                for index in range(len(run) - 1):
                    topics.setdefault(run[index:index + 2], None)
        return tuple(topics)[:16]

    def _catalog(self, session):
        """The selection is present on every page, even for an empty collection."""
        page = self._query(session, "catalog", {"limit": 1})
        selected = {(ref["record_id"], ref["revision"]) for ref in page["resolved_initial"]
                    if ref["available"]}
        return {**page, "records": [{"record_id": key, "revision": revision}
                                      for key, revision in sorted(selected)]}

    @staticmethod
    def continue_empty_history(prepared):
        """The harness also checks member, binding, manifest and dependencies."""
        return not prepared["items"] and prepared["manifest"]["head"] == 0

    def prepare(self, call, session):
        return self.prepare_for_context(call, session, [])

    @contextmanager
    def admission(self, call, session):
        """Hold source and selected-memory authority through dispatch permission."""
        with self.core.memories.admission(session.context):
            with self.core.conversation_admission(call.member_id):
                yield

    def prepare_for_context(self, call, session, dependencies):
        with self.admission(call, session):
            return self._prepare_chat(call, session, dependencies)

    def _wake_sources(self, call, operation, trigger):
        """Bind the original invitation once, before a restart or source expiry."""
        original = getattr(call, "memory_wake_sources", None)
        if original is not None:
            return original
        wake = self.core.startup_wake(call.member_id)
        sources = ["startup"] if wake and wake["operation_id"] == operation else []
        if trigger:
            sources.append("mention" if "mentions" in trigger else "private")
        else:
            attempt = self.core._autonomy.lookup(call.member_id, operation)
            source = (attempt.get("result") or {}).get("source")
            if source:
                sources.append(source["kind"])
            elif attempt.get("reason") != "operation_not_found":
                raise ValueError("Original wake source unavailable")
        return tuple(sources or ["manual"])

    @staticmethod
    def _startup_or_autonomous_wake(wake_sources):
        return bool(set(wake_sources) & {"startup", "timer", "message", "invitation", "resource"})

    def _prepare_chat(self, call, session, dependencies):
        if session.context.principal != call.member_id or session.context.scope != call.context.scope:
            raise PermissionError("Conversation context belongs to another member")
        catalog = self._catalog(session)
        catalog["practice"] = {}
        topics = getattr(call, "memory_topics", ())
        # A directed wake's generic capability instructions are not its
        # topic. Use only the original trigger within the current admission.
        operation = call.original_operation_id or call.turn_id or call.operation_id
        messages = self.core.conversation_context(call.member_id, operation)
        if type(messages) is not list or len(messages) > 32:
            raise ValueError("Conversation context must be bounded")
        trigger_token, automatic = None, set()
        trigger = next((message for message in messages if message.get("directed_trigger")), None)
        wake_sources = self._wake_sources(call, operation, trigger)
        for selector in catalog["resolved_initial"]:
            required = selector.get("require_on")
            # Legacy unfinished turns without source evidence must satisfy
            # every conditional requirement until a fresh task is started.
            if required and (not wake_sources or set(wake_sources).intersection(required)):
                selector["requirement"] = "required"
        if trigger:
            reference = trigger.get("source", trigger.get("source_ref"))
            if not self._source_available(call.member_id, reference):
                raise PermissionError("Chat trigger no longer readable")
            trigger_token = self.chat_dependency(reference)
            topics = self.topics(trigger["body"])
        if topics and catalog["head"]:
            matches = self._query(session, "recall", {"topics": list(topics), "limit": 4, "perspectives": True})
            if any(matches[k] != catalog[k] for k in ("head", "source_epoch")):
                raise ValueError("Memory associations changed")
            catalog["practice"] = matches["practice"]
            for ref in matches["records"]:
                if ref not in catalog["records"]:
                    catalog["records"].append(ref)
                    automatic.add(ref["revision"])
                    catalog["resolved_initial"].append({**ref, "mode": "exact",
                        "requirement": "optional", "available": True})
        prepared = super()._prepare(call, session, catalog=catalog)
        self.project_recall_cues(prepared, automatic, topics)
        manifest = prepared["manifest"]
        if wake_sources:
            manifest["wake_sources"] = list(wake_sources)
        if trigger_token:
            for selected in manifest["selection"]:
                if selected.get("revision") in automatic:
                    selected["dependencies"].append(trigger_token)
        eligible = set(manifest["eligible_dependencies"])
        for token in dependencies:
            projection = re.fullmatch(r"(guidance|history):([0-9a-f]{32})@([0-9a-f]{64})"
                                      r"(?::([1-9]|[12][0-9]|3[0-2]))?:[0-9a-f]{64}", token)
            if projection and token not in eligible:
                kind, identity, revision, limit = projection.groups()
                if (kind == "history") != bool(limit):
                    continue
                ref = {"record_id": identity, "revision": revision}
                if limit:
                    ref["history_limit"] = int(limit)
                read = session.execute("memories", {"version": 1, "action": "read", "arguments": ref})
                result = read.get("result") or {}
                if read["status"] == "known" and kind in result and result["source_epoch"] == manifest["source_epoch"]:
                    current = (self._history_dependency(ref, int(limit), result[kind]) if limit else
                               self._guidance_dependency(ref, result[kind]))
                    if current == token:
                        eligible.add(token)
                continue
            # Explicit reads and earlier tool results may refer to unpinned
            # records. Revalidate only those references under the same lock.
            match = re.fullmatch(r"(record|current):([0-9a-f]{32})@([0-9a-f]{64})", token)
            if match and token not in eligible:
                ref = {"record_id": match[2], "revision": match[3]}
                if match[1] == "current" and catalog["current"] != ref:
                    continue
                read = session.execute("memories", {"version": 1, "action": "read", "arguments": ref})
                if read["status"] == "known" and read["result"]["source_epoch"] == manifest["source_epoch"]:
                    eligible.add(token)
                continue
            reference = self.chat_reference(token)
            if reference is not None and self._source_available(call.member_id, reference):
                eligible.add(token)
            invitation = self.invitation_reference(token)
            if invitation is not None and self._invitation_available(call.member_id, invitation):
                eligible.add(token)
        for message in messages:
            reference = message.get("source", message.get("source_ref"))
            token = self.chat_dependency(reference)
            if not self._source_available(call.member_id, reference):
                continue
            body = message.get("body")
            if type(body) is not str:
                raise ValueError("Conversation context requires message text")
            projected = {key: message[key] for key in ("body", "author_id", "accepted_ns", "created_ns") if key in message}
            if message.get("next_part") is not None:
                projected.update(message_id=message["message_id"], next_part=message["next_part"],
                                 continuation="Use conversations.read with message_id and part for the rest.")
            if self._startup_or_autonomous_wake(wake_sources):
                projected["continuity"] = "Self" if message.get("author_id") == call.member_id else "Other"
            projected["source"] = reference
            prepared["items"].append({"role": "user", "content": json.dumps(
                {"type": "conversation_message", **projected}, sort_keys=True)})
            manifest["selection"].append({"mode": "exact", "requirement": "optional",
                "record_id": reference["source_id"].split(":")[2], "revision": reference["revision"],
                "dependencies": [token]})
            eligible.add(token)
        manifest["eligible_dependencies"] = sorted(eligible)
        self.order_prepared(prepared, automatic)
        self.prefer_cues(prepared, getattr(call, "memory_input_bytes", None))
        self.label_wake_continuity(prepared, wake_sources)
        return prepared

    @classmethod
    def label_wake_continuity(cls, prepared, wake_sources):
        """Mark self-authored wake context without changing provider roles."""
        if not cls._startup_or_autonomous_wake(wake_sources):
            return
        for index, item in enumerate(prepared["items"]):
            payload = json.loads(item["content"])
            if payload.get("type") == "conversation_message" or "continuity" in payload:
                continue
            if payload.get("type") in {"member_memory", "member_memory_cue"} or payload.get("mode") == "current":
                payload["continuity"] = "Self"
                prepared["items"][index] = {"role": item["role"],
                                            "content": json.dumps(payload, sort_keys=True)}

    @staticmethod
    def _preview(text, limit=256):
        encoded = text.encode("utf-8")
        if len(encoded) <= limit:
            return text
        clipped = encoded[:limit]
        while clipped:
            try:
                return clipped.decode("utf-8")
            except UnicodeDecodeError:
                clipped = clipped[:-1]
        return ""

    @classmethod
    def project_recall_cues(cls, prepared, automatic, topics):
        wanted = {topic.casefold() for topic in topics}
        for index, selected in enumerate(prepared["manifest"]["selection"]):
            if selected.get("revision") not in automatic:
                continue
            item = json.loads(prepared["items"][index]["content"])
            record = item.get("record") or {}
            if item.get("type") != "member_memory" or record.get("kind") in {"self_description", "working_index"}:
                continue
            cue = record.get("influence", {}).get("cue")
            preview = cue if type(cue) is str and cue.strip() else cls._preview(record.get("body", ""))
            matched = [topic for topic in record.get("topics", ()) if topic.casefold() in wanted]
            projected = {"type": "member_memory_cue", "mode": selected["mode"],
                         "requirement": selected["requirement"],
                         "record": {name: record[name] for name in ("record_id", "revision", "kind", "source")},
                         "preview": preview, "topics": matched}
            guidance = item.get("guidance") or {}
            if "standing" in guidance:
                projected["standing"] = guidance["standing"]
            practice = {name: guidance[name] for name in guidance if name != "standing"}
            if practice:
                projected["guidance"] = practice
            prepared["items"][index] = {"role": "user", "content": json.dumps(projected, sort_keys=True)}

    @staticmethod
    def order_prepared(prepared, automatic):
        pairs = list(zip(prepared["items"], prepared["manifest"]["selection"]))

        def layer(pair):
            item, selected = pair
            payload = json.loads(item["content"])
            record = payload.get("record") or {}
            if payload.get("type") in {"conversation_message", "private_state_loss_disclosure"}:
                return 5
            if selected.get("mode") == "current" or record.get("kind") == "self_description":
                return 0
            if record.get("kind") == "working_index":
                return 1
            if selected.get("revision") in automatic or record.get("revision") in automatic:
                return 3
            if payload.get("type") in {"member_memory", "member_memory_cue"}:
                return 2
            return 5

        ordered = [pair for _, pair in sorted(enumerate(pairs), key=lambda item: (layer(item[1]), item[0]))]
        prepared["items"] = [item for item, _ in ordered]
        prepared["manifest"]["selection"] = [selected for _, selected in ordered]

    @staticmethod
    def prefer_cues(prepared, budget):
        if budget is None:
            return
        items = prepared["items"]
        if len(json.dumps(items, ensure_ascii=False).encode("utf-8")) <= budget:
            return
        for index, selected in enumerate(prepared["manifest"]["selection"]):
            if selected["requirement"] == "required":
                continue
            item = json.loads(items[index]["content"])
            record = item.get("record", {})
            cue = record.get("influence", {}).get("cue")
            if not cue or item.get("type") != "member_memory":
                continue
            short = {name: record[name] for name in ("record_id", "revision", "kind", "source")}
            content = json.dumps({**item, "type": "member_memory_cue", "record": short, "cue": cue},
                                 sort_keys=True)
            if len(content) < len(items[index]["content"]):
                items[index] = {"role": "user", "content": content}

    def _check(self, call, session, payload, manifest):
        with self.core.conversation_admission(call.member_id):
            return self._check_chat(call, session, payload, manifest)

    def _check_chat(self, call, session, payload, manifest):
        self.core._current()
        if any(manifest.get(key) != value for key, value in self._binding(call).items()):
            return False
        dependencies = manifest.get("dependencies")
        if (manifest.get("purpose") not in {"inference", "compaction", "summary_install"}
                or type(dependencies) is not list or any(type(value) is not str for value in dependencies)):
            return False
        fresh = self._prepare_chat(call, session, dependencies)
        observed = fresh["manifest"]
        if (manifest.get("wake_sources") != observed.get("wake_sources")
                or not set(dependencies) <= set(observed["eligible_dependencies"])
                or any(manifest.get(name) != observed[name] for name in (
                    "head", "source_epoch", "records", "selection", "required_unavailable"))
                or observed["required_unavailable"]):
            return False
        if manifest["purpose"] != "compaction" and not self._includes_required(
                payload["input_items"], observed["selection"], fresh["items"]):
            return False
        return self._disclose(call, session, payload, manifest)

    def dependencies(self, call, session, binding, arguments, outcome):
        if (binding.get("capability") == "workspace"
                and binding.get("action") in {"list", "read", "write", "run", "status"}):
            # Workspace observations are scoped to this delegated guest. The
            # model step already carries every source used to choose the call.
            return []
        if (binding.get("capability") == "collaboration" and binding.get("action") in {"status", "inbox", "invite"}
                and outcome.get("status") == "known"):
            result = outcome["result"]
            items = result["invitations"] if binding["action"] == "inbox" else [result]
            tokens = set()
            for item in items:
                if call.member_id not in (item["recipient_id"], item["inviter_id"]):
                    raise ValueError("Offer belongs to different parties")
                if binding["action"] == "invite" or item["terms"] is not None:
                    tokens.add(self.invitation_dependency({"recipient_id": call.member_id,
                        "invitation_id": item["invitation_id"], "expires_ns": item["evidence_until_ns"]}, call.member_id))
            return sorted(tokens)
        if binding.get("capability") == "conversations" and binding.get("action") == "invitations":
            if outcome.get("status") != "known":
                return []
            invitations = (outcome.get("result") or {}).get("invitations")
            if type(invitations) is not list or len(invitations) > 32:
                raise ValueError("Invitation observations must be bounded")
            # Keep even a just-expired observation's token: final admission
            # denies it and transcript retention must immediately scrub its text.
            # A dependency identifies transient evidence, never a memory grant.
            return sorted({self.invitation_dependency(invitation, call.member_id) for invitation in invitations})
        if binding.get("capability") == "conversations" and binding.get("action") in {"history", "read"}:
            if outcome.get("status") != "known":
                return []
            result = outcome.get("result") or {}
            messages = result.get("messages", [result["message"]] if "message" in result else [])
            if not messages and {"source_id", "revision", "content_sha256", "body"} <= set(result):
                messages = [{"source_ref": {key: result[key]
                    for key in ("source_id", "revision", "content_sha256")}}]
            return sorted({self.chat_dependency(message.get("source", message.get("source_ref"))) for message in messages})
        if binding.get("capability") != "memories":
            # Conservatively invalidate unclassified observations after any
            # change to the collection or its source permissions.
            page = self._catalog(session)
            return ["collection:" + str(page["head"]), "sources:" + str(page["source_epoch"])]
        return super().dependencies(call, session, binding, arguments, outcome)
