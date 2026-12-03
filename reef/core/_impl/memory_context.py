"""Versioned synthetic-memory projection and trusted observation dependencies."""

import json

from reef.capabilities.contracts import json_copy
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES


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
        return {"version": 2, "profile_id": self.core.profile["profile_id"],
                "member_id": call.member_id, "scope": call.context.scope,
                "generation": call.generation,
                "recipient": {"connection_id": call.connection.connection_id,
                              "revision": call.connection.revision,
                              "provider": call.connection.provider, "model": call.connection.model,
                              "endpoint": call.connection.endpoint}}

    @staticmethod
    def _dependency(reference, kind="record"):
        return kind + ":" + reference["record_id"] + "@" + reference["revision"]

    def _catalog(self, session):
        """Never combine pages from different heads into a complete observation."""
        first, records, cursor = None, [], 0
        for _ in range(4):
            arguments = {"cursor": cursor, "limit": 8}
            if first is not None:
                arguments["expected_head"] = first["head"]
            page = self._query(session, "catalog", arguments)
            if first is None:
                first = page
            if page["head"] != first["head"]:
                raise ValueError("Memory catalog changed during pagination")
            records.extend(page["records"])
            if page["complete"] is True and page["next_cursor"] is None:
                return {**first, "records": records}
            if type(page["next_cursor"]) is not int or page["next_cursor"] <= cursor:
                raise ValueError("Memory catalog did not advance")
            cursor = page["next_cursor"]
        raise ValueError("Memory catalog evaluation is incomplete")

    def prepare(self, call, session):
        self.core._current()
        catalog = self._catalog(session)
        records = {}
        for reference in catalog["records"]:
            record = self._query(session, "read", reference)["record"]
            records[(record["record_id"], record["revision"])] = record
        items, selection, missing = [], [], []
        eligible = ["collection:" + str(catalog["head"]),
                    *(self._dependency(record) for record in records.values())]
        current = catalog["current"]
        if current is not None:
            current_record = records.get((current["record_id"], current["revision"]))
            if current_record is not None and current_record["kind"] == "self_description":
                eligible.append(self._dependency(current, "current"))
        for selected in catalog["resolved_initial"]:
            if selected["available"] is not True:
                if selected["requirement"] == "required":
                    missing.append(selected)
                continue
            record = records[(selected["record_id"], selected["revision"])]
            dependencies = [self._dependency(record)]
            if selected["mode"] == "current":
                dependencies.append(self._dependency(record, "current"))
            selection.append({"record_id": record["record_id"], "revision": record["revision"],
                "mode": selected["mode"], "requirement": selected["requirement"],
                "dependencies": dependencies})
            # User-role data preserves provenance without granting instruction authority.
            items.append({"role": "user", "content": json.dumps({"type": "member_memory",
                "mode": selected["mode"], "requirement": selected["requirement"],
                "record": record}, sort_keys=True)})
        manifest = {**self._binding(call), "head": catalog["head"],
                    "records": [{"record_id": record["record_id"], "revision": record["revision"],
                                 "source": record["source"]} for record in records.values()],
                    "eligible_dependencies": eligible, "selection": selection,
                    "required_unavailable": missing}
        return {"items": items, "manifest": manifest}

    def check(self, call, session, payload, manifest):
        self.core._current()
        if any(manifest.get(key) != value for key, value in self._binding(call).items()):
            return False
        fresh = self.prepare(call, session)
        observed = fresh["manifest"]
        dependencies = manifest.get("dependencies")
        if (manifest.get("purpose") not in {"inference", "compaction", "summary_install"}
                or type(dependencies) is not list or any(type(item) is not str for item in dependencies)
                or not set(dependencies) <= set(observed["eligible_dependencies"])
                or any(manifest.get(name) != observed[name] for name in (
                    "head", "records", "selection", "eligible_dependencies", "required_unavailable"))
                or observed["required_unavailable"]):
            return False
        if manifest["purpose"] != "compaction" and any(
                selected["requirement"] == "required" and item not in payload["input_items"]
                for selected, item in zip(observed["selection"], fresh["items"])):
            return False
        return self.disclose(session.context, json_copy(manifest["recipient"]),
                             json_copy(payload, MODEL_REQUEST_MAX_BYTES), json_copy(manifest, 262144)) is True

    def dependencies(self, call, session, binding, arguments, outcome):
        """Only trusted adapter observations can introduce exact memory lineage."""
        if binding.get("capability") == "memories":
            if outcome.get("status") != "known":
                return []
            result = outcome.get("result") or {}
            if binding.get("action") == "catalog":
                # A directory is an observation of current state, including the
                # absence of a current adoption. Receipts remain historical.
                return ["collection:" + str(result["head"])]
            if binding.get("action") == "read":
                record = result["record"]
                if (record["member_id"] != call.member_id
                        or any(record[name] != arguments[name] for name in ("record_id", "revision"))):
                    raise ValueError("Memory read provenance differs from its original request")
                return [self._dependency(record)]
            # Original receipts establish effects, not current eligibility. Keep
            # their exact references even after withdrawal, so filtering cannot
            # accidentally reclassify them as independent current observations.
            references = [result.get("record"), result.get("current"),
                          *result.get("initial", []), *result.get("records", []),
                          *result.get("withdrawn", [])]
            return sorted({self._dependency(ref) for ref in references if isinstance(ref, dict)
                           and "record_id" in ref and "revision" in ref})
        return [self._dependency(reference) for reference in self._catalog(session)["records"]]
