"""Bounded synthetic-memory projection through public member capabilities.

This first milestone deliberately starts each turn without inherited dialogue.
Every retained immutable record is a conservative dependency of the active turn,
including records read or saved by tools. Revision/withdrawal and compaction need
the later context invalidation implementation before ordinary activation.
"""

import json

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
        return {"version": 1, "profile_id": self.core.profile["profile_id"],
                "member_id": call.member_id, "scope": call.context.scope,
                "generation": call.generation,
                "recipient": {"connection_id": call.connection.connection_id,
                              "revision": call.connection.revision,
                              "provider": call.connection.provider, "model": call.connection.model,
                              "endpoint": call.connection.endpoint}}

    def prepare(self, call, session):
        self.core._current()
        catalog = self._query(session, "catalog", {})
        records = {}
        for reference in catalog["records"]:
            record = self._query(session, "read", reference)["record"]
            records[(record["record_id"], record["revision"])] = record
        items = []
        for selected in catalog["initial"]:
            record = records[(selected["record_id"], selected["revision"])]
            # User-role data preserves provenance without granting instruction authority.
            items.append({"role": "user", "content": json.dumps({"type": "member_memory",
                "requirement": selected["requirement"], "record": record}, sort_keys=True)})
        manifest = {**self._binding(call), "head": catalog["head"],
                    "records": [{"record_id": record["record_id"], "revision": record["revision"],
                                 "source": record["source"]} for record in records.values()]}
        return {"items": items, "manifest": manifest}

    def check(self, call, session, payload, manifest):
        self.core._current()
        if any(manifest.get(key) != value for key, value in self._binding(call).items()):
            return False
        catalog = self._query(session, "catalog", {})
        if (catalog["head"] != manifest["head"] or catalog["records"] != [
                {"record_id": record["record_id"], "revision": record["revision"]}
                for record in manifest["records"]]):
            return False
        return self.disclose(session.context, json_copy(manifest["recipient"]),
                             json_copy(payload, 262144), json_copy(manifest)) is True
