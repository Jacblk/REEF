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

    def _prepare_chat(self, call, session, dependencies):
        if session.context.principal != call.member_id or session.context.scope != call.context.scope:
            raise PermissionError("Conversation context belongs to another member")
        catalog = self._catalog(session)
        catalog["practice"] = {}
        topics = getattr(call, "memory_topics", ())
        if topics and catalog["head"]:
            matches = self._query(session, "recall", {"topics": list(topics), "limit": 4, "perspectives": True})
            if any(matches[k] != catalog[k] for k in ("head", "source_epoch")):
                raise ValueError("Memory associations changed")
            catalog["practice"] = matches["practice"]
            for ref in matches["records"]:
                if ref not in catalog["records"]:
                    catalog["records"].append(ref)
                    catalog["resolved_initial"].append({**ref, "mode": "exact",
                        "requirement": "optional", "available": True})
        prepared = super()._prepare(call, session, catalog=catalog)
        manifest = prepared["manifest"]
        # A bounded selection is sufficient for context; older history remains
        # explicitly retrievable through the participant-scoped capability.
        messages = self.core.conversation_context(call.member_id, call.turn_id)
        if type(messages) is not list or len(messages) > 32:
            raise ValueError("Conversation context must be bounded")
        eligible = set(manifest["eligible_dependencies"])
        for token in dependencies:
            guidance = re.fullmatch(r"guidance:([0-9a-f]{32})@([0-9a-f]{64}):[0-9a-f]{64}", token)
            if guidance and token not in eligible:
                ref = {"record_id": guidance[1], "revision": guidance[2]}
                read = session.execute("memories", {"version": 1, "action": "read", "arguments": ref})
                if read["status"] == "known" and "guidance" in read["result"] and (
                        self._guidance_dependency(ref, read["result"]["guidance"]) == token):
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
            projected["source"] = reference
            prepared["items"].append({"role": "user", "content": json.dumps(
                {"type": "conversation_message", **projected}, sort_keys=True)})
            manifest["selection"].append({"mode": "exact", "requirement": "optional",
                "record_id": reference["source_id"].split(":")[2], "revision": reference["revision"],
                "dependencies": [token]})
            eligible.add(token)
        manifest["eligible_dependencies"] = sorted(eligible)
        self._prefer_cues(prepared, getattr(call, "memory_input_bytes", None))
        return prepared

    @staticmethod
    def _prefer_cues(prepared, budget):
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
        if (not set(dependencies) <= set(observed["eligible_dependencies"])
                or any(manifest.get(name) != observed[name] for name in (
                    "head", "source_epoch", "records", "selection", "required_unavailable"))
                or observed["required_unavailable"]):
            return False
        if manifest["purpose"] != "compaction" and any(
                selected["requirement"] == "required" and item not in payload["input_items"]
                for selected, item in zip(observed["selection"], fresh["items"])):
            return False
        return self._disclose(call, session, payload, manifest)

    def dependencies(self, call, session, binding, arguments, outcome):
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
