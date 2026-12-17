"""Versioned synthetic-memory projection and trusted observation dependencies."""

import json

from reef._foundation import digest
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES
from reef.capabilities.contracts import json_copy


class SyntheticMemoryContext:
    def __init__(self, core, disclose):
        self.core, self.disclose = core, disclose

    @staticmethod
    def _query(session, action, arguments):
        result = session.execute("memories", {"version": 1, "action": action, "arguments": arguments})
        if result["status"] != "known":
            raise ValueError("Synthetic memory is unavailable")
        return result["result"]

    def _binding(self, call):
        return {"version": 2, "source_policy_version": 1, "profile_id": self.core.profile["profile_id"],
                "member_id": call.member_id, "scope": call.context.scope,
                "generation": call.generation,
                "recipient": self.core.memory_recipient(call.connection.connection_id)}

    @staticmethod
    def _dependency(reference, kind="record"):
        return kind + ":" + reference["record_id"] + "@" + reference["revision"]

    def _guidance_dependency(self, record, guidance):
        return self._dependency(record, "guidance") + ":" + digest(guidance)

    def _history_dependency(self, record, limit, history):
        # The count includes eligible notes outside the returned window.
        return self._dependency(record, "history") + ":" + str(limit) + ":" + digest(history)

    def _catalog(self, session):
        """Never combine pages from different heads into a complete observation."""
        first, records, cursor = None, [], 0
        for _ in range(4):
            arguments = {"cursor": cursor, "limit": 8}
            if first is not None:
                arguments["expected_head"] = first["head"]
                arguments["expected_source_epoch"] = first["source_epoch"]
            page = self._query(session, "catalog", arguments)
            if first is None:
                first = page
            if (page["head"], page["source_epoch"]) != (first["head"], first["source_epoch"]):
                raise ValueError("Memory catalog changed during pagination")
            records.extend(page["records"])
            if page["complete"] is True and page["next_cursor"] is None:
                return {**first, "records": records}
            if type(page["next_cursor"]) is not int or page["next_cursor"] <= cursor:
                raise ValueError("Memory catalog did not advance")
            cursor = page["next_cursor"]
        raise ValueError("Memory catalog evaluation is incomplete")

    def prepare(self, call, session):
        with self.core.memories.admission(session.context):
            return self._prepare(call, session)

    def _prepare(self, call, session, *, catalog=None):
        """Caller holds the shared memory/source admission transaction."""
        self.core._current()
        if catalog is None:
            catalog = self._catalog(session)
        records, guidance = {}, {}
        for reference in catalog["records"]:
            result = self._query(session, "read", reference)
            if result["source_epoch"] != catalog["source_epoch"]:
                raise ValueError("Memory source observation changed")
            record = result["record"]
            records[(record["record_id"], record["revision"])] = record
            if "guidance" in result:
                data = result["guidance"]
                if "practice" in catalog and "followed" in data:
                    data = {"standing": data["standing"], **catalog["practice"].get(record["revision"], {})}
                guidance[record["revision"]] = data
        sourced = {key: record for key, record in records.items() if record["source"] is not None}
        references = [record["source"] for record in sourced.values()]
        observed = {"epoch": catalog["source_epoch"], "observations": []}
        for start in range(0, max(1, len(references)), 32):
            snapshot = self.core.memories.source_snapshot(session.context,
                references[start:start + 32], recipient=self._binding(call)["recipient"])
            if (snapshot.status != "known" or snapshot.result.get("complete") is not True
                    or snapshot.result["epoch"] != observed["epoch"]):
                raise ValueError("Memory source evaluation is incomplete")
            observed["observations"].extend(snapshot.result["observations"])
        if (observed["epoch"] != catalog["source_epoch"]
                or len(observed["observations"]) != len(sourced)):
            raise ValueError("Memory source observation changed")
        for (key, record), source in zip(sourced.items(), observed["observations"]):
            if source["source"] != record["source"] or source["eligible"] is not True:
                del records[key]
        items, selection, missing = [], [], []
        source_dependency = "sources:" + str(observed["epoch"])
        eligible = ["collection:" + str(catalog["head"]), source_dependency,
                    *(self._dependency(record) for record in records.values())]
        current = catalog["current"]
        if current is not None:
            current_record = records.get((current["record_id"], current["revision"]))
            if current_record is not None and current_record["kind"] == "self_description":
                eligible.append(self._dependency(current, "current"))
        for selected in catalog["resolved_initial"]:
            record = records.get((selected.get("record_id"), selected.get("revision")))
            if selected["available"] is not True or record is None:
                if selected["requirement"] == "required":
                    missing.append({**selected, "available": False})
                continue
            dependencies = [self._dependency(record), source_dependency]
            if selected["mode"] == "current":
                dependencies.append(self._dependency(record, "current"))
            details = {}
            if record["revision"] in guidance:
                details["guidance"] = guidance[record["revision"]]
                # An automatic reminder is specific to this situation. Only a
                # fresh projection of the same reminder can renew this token.
                token = "auto:" + self._guidance_dependency(record, details["guidance"])
                eligible.append(token)
                dependencies.append(token)
            selection.append({"record_id": record["record_id"], "revision": record["revision"],
                "mode": selected["mode"], "requirement": selected["requirement"],
                "dependencies": dependencies})
            if selected.get("presentation") == "cue":
                # Only the member's exact selection can replace required text.
                # Keep the normal dependencies and check the exact cue on wire.
                cue = record.get("influence", {}).get("cue")
                if not cue or selected["mode"] != "exact":
                    raise ValueError("Selected memory cue is unavailable")
                selection[-1]["presentation"] = "cue"
                record = {key: record[key] for key in ("record_id", "revision", "kind", "source")}
                items.append({"role": "user", "content": json.dumps({"type": "member_memory_cue",
                    "mode": selected["mode"], "requirement": selected["requirement"], "record": record,
                    "cue": cue}, sort_keys=True)})
                continue
            # User-role data preserves provenance without granting instruction authority.
            items.append({"role": "user", "content": json.dumps({"type": "member_memory",
                "mode": selected["mode"], "requirement": selected["requirement"],
                "record": record, **details}, sort_keys=True)})
        disclosure_reader = getattr(self.core, "state_loss_disclosures", None)
        if callable(disclosure_reader):
            response = disclosure_reader(call.member_id)
            disclosures = (response.get("result", {}).get("disclosures", [])
                           if type(response) is dict else response)
            for disclosure in disclosures:
                token = "state_loss:" + disclosure["event_id"]
                eligible.append(token)
                selection.append({
                    "mode": "exact",
                    "requirement": "required",
                    "record_id": disclosure["event_id"],
                    "revision": digest(disclosure),
                    "dependencies": [token],
                })
                items.append({
                    "role": "user",
                    "content": json.dumps({
                        "type": "private_state_loss_disclosure",
                        "member_id": call.member_id,
                        "event_id": disclosure["event_id"],
                        "what_lost": disclosure["what_lost"],
                        "detected_at_ns": disclosure["detected_at_ns"],
                        "continued_from": disclosure["continued_from"],
                        "is_fresh_birth": False,
                        "reconstructed_private_state": False,
                    }, sort_keys=True),
                })
        manifest = {**self._binding(call), "head": catalog["head"], "source_epoch": observed["epoch"],
                    "records": [{"record_id": record["record_id"], "revision": record["revision"],
                                 "source": record["source"]} for record in records.values()],
                    "eligible_dependencies": eligible, "selection": selection,
                    "required_unavailable": missing}
        return {"items": items, "manifest": manifest}

    @staticmethod
    def _includes_required(inputs, selection, items):
        """Match only top-level user text in the exact transport projection."""
        if len(items) != len(selection):
            return False
        texts = set()
        for message in inputs:
            if type(message) is not dict or set(message) != {"role", "content"} or message["role"] != "user":
                continue
            content = message["content"]
            if type(content) is str:
                texts.add(content)
            elif type(content) is list:
                # Messages adapters wrap user data in text blocks. Nested
                # tool results and assistant quotes carry different authority.
                for block in content:
                    if (type(block) is dict and set(block) == {"type", "text"}
                            and block["type"] == "text" and type(block["text"]) is str):
                        texts.add(block["text"])
        return all(item.get("role") == "user" and item.get("content") in texts
                   for selected, item in zip(selection, items) if selected["requirement"] == "required")

    def check(self, call, session, payload, manifest):
        # The final transport guard's successful check is local admission.
        # Source/recipient changes and memory writes use this same writer lock.
        # Release before external I/O; admission does not promise cancellation.
        with self.core.memories.admission(session.context):
            return self._check(call, session, payload, manifest)

    def _check(self, call, session, payload, manifest):
        self.core._current()
        if any(manifest.get(key) != value for key, value in self._binding(call).items()):
            return False
        fresh = self._prepare(call, session)
        observed = fresh["manifest"]
        dependencies = manifest.get("dependencies")
        if (manifest.get("purpose") not in {"inference", "compaction", "summary_install"}
                or type(dependencies) is not list or any(type(item) is not str for item in dependencies)
                or not set(dependencies) <= set(observed["eligible_dependencies"])
                or any(manifest.get(name) != observed[name] for name in (
                    "head", "source_epoch", "records", "selection", "eligible_dependencies", "required_unavailable"))
                or observed["required_unavailable"]):
            return False
        if manifest["purpose"] != "compaction" and not self._includes_required(
                payload["input_items"], observed["selection"], fresh["items"]):
            return False
        return self._disclose(call, session, payload, manifest)

    def _disclose(self, call, session, payload, manifest):
        limit = getattr(call, "request_limit_bytes", MODEL_REQUEST_MAX_BYTES)
        return self.disclose(session.context, json_copy(manifest["recipient"]),
                             json_copy(payload, limit), json_copy(manifest, 262144)) is True

    def dependencies(self, call, session, binding, arguments, outcome):
        """Only trusted adapter observations can introduce exact memory lineage."""
        if binding.get("capability") == "memories":
            if outcome.get("status") != "known":
                return []
            result = outcome.get("result") or {}
            if binding.get("action") in {"catalog", "recall"}:
                # A directory is an observation of current state, including the
                # absence of a current adoption. Receipts remain historical.
                references = [result.get("current"), *result.get("selection", []),
                              *result.get("resolved_initial", []), *result.get("records", []),
                              *result.get("withdrawn", [])]
                # A local maintenance directory can mention held references.
                # Drop its complete model-facing exchange if any is ineligible
                # for this recipient, including body-free restricted metadata.
                return sorted({"collection:" + str(result["head"]),
                    "sources:" + str(result["source_epoch"]),
                    *(self._dependency(ref) for ref in references if isinstance(ref, dict)
                      and "record_id" in ref and "revision" in ref)})
            if binding.get("action") == "review_forgetting":
                return [self._dependency(result["reference"]),
                        *(self._dependency(ref) for ref in result.get("dependent_memories", []))]
            if binding.get("action") == "read":
                record = result["record"]
                if (record["member_id"] != call.member_id
                        or any(record[name] != arguments[name] for name in ("record_id", "revision"))):
                    raise ValueError("Memory read provenance differs from its original request")
                deps = [self._dependency(record), "sources:" + str(result["source_epoch"])]
                if "history" in result:
                    history = result["history"]
                    deps.append(self._history_dependency(record, arguments["history_limit"], history))
                    deps.append("collection:" + str(history["head"]))
                    deps.extend(self._dependency(item) for item in history["recent"])
                    if history["event_assignment"]:
                        deps.append(self._dependency(history["event_assignment"]))
                if "guidance" in result:
                    deps.append(self._guidance_dependency(record, result["guidance"]))
                return deps
            # Original receipts establish effects, not current eligibility. Keep
            # their exact references even after withdrawal, so filtering cannot
            # accidentally reclassify them as independent current observations.
            references = [result.get("record"), result.get("current"),
                          *result.get("changes", []), *result.get("reasons", []),
                          *result.get("initial", []), *result.get("records", []),
                          *result.get("selection", []), *result.get("resolved_initial", []),
                          *result.get("withdrawn", [])]
            return sorted({self._dependency(ref) for ref in references if isinstance(ref, dict)
                           and "record_id" in ref and "revision" in ref})
        catalog = self._catalog(session)
        return ["sources:" + str(catalog["source_epoch"]),
                *(self._dependency(reference) for reference in catalog["records"])]
