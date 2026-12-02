"""Expose the existing enrolled-B rule profile through a capability adapter.

This profile retains the legacy fixed candidate and generation 6-to-7 revision.
The trusted embedding application supplies the authenticated private entry and
publisher; constructing this adapter does not grant operating-system access.
"""

from reef.capabilities.contracts import CommandSpec, Field, Outcome


class RulesAdapter:
    name = "rules"
    version = 1
    lookup_effects = ("private_rule_read", "safety_pause")
    lookup_fields = {"receipt": Field(dict)}
    commands = {
        "read": CommandSpec("Read the effective rule or one historical rule without activating it.",
                            {"version": Field(str, required=False, max_length=128)},
                            effects=("private_rule_read", "safety_pause"),
                            result_fields={"rule": Field(dict), "generation": Field(int, required=False),
                                           "head_sha256": Field(str, required=False)}),
        "revise": CommandSpec(
            "Publish the legacy B-only fixed v1-to-v2 candidate once, from generation 6 to 7.",
            {"expected_generation": Field(int, choices=(6,)),
             "expected_head_sha256": Field(str, pattern="[0-9a-f]{64}"),
             "parent_rule_version": Field(str, choices=("bounded-rest-deferral-v1",)),
             "parent_rule_sha256": Field(str, pattern="[0-9a-f]{64}"),
             "rule_version": Field(str, choices=("bounded-rest-deferral-v2",)),
             "rule_sha256": Field(str, pattern="[0-9a-f]{64}"),
             "rule_text": Field(str, max_length=1024, pattern="[\\x00-\\x7f]{1,1024}"),
             "reason": Field(str, max_length=160, pattern="[ -~]{1,160}")},
            mutating=True, effects=("private_rule_publication", "safety_pause"),
            result_fields={"receipt": Field(dict)}),
    }

    def __init__(self, context, api):
        if context.principal != "B":
            raise ValueError("The legacy rule profile supports only enrolled B")
        self.context = context
        self.api = api

    def execute(self, action, arguments, operation_id):
        view = self.api.open()
        if view.get("status") != "ready" or view.get("writes_paused"):
            return Outcome("unknown", {"writes_paused": view["writes_paused"]}
                           if type(view.get("writes_paused")) is bool else None,
                           reason="private_state_unavailable")
        if action == "read":
            if "version" in arguments:
                for rule in (view.get("adoption"), view.get("revision")):
                    if isinstance(rule, dict) and rule.get("rule_version") == arguments["version"]:
                        return Outcome("known", {"rule": rule})
                return Outcome("unknown", reason="rule_version_unavailable")
            return Outcome("known", {"rule": view["rule"], "generation": view["generation"],
                                     "head_sha256": view["head_sha256"]})
        if action == "revise":
            request = {**arguments, "op": "submit-revision", "operation": operation_id,
                       "guest_boot": self.context.guest_boot}
            original_revision = view.get("revision")
            if (isinstance(original_revision, dict) and original_revision.get("operation") == operation_id
                    and any(original_revision.get(key) != value for key, value in request.items() if key != "op")):
                return Outcome("rejected", reason="operation_conflict")
            authorization = self.api.authorize(dict(request))
            if authorization.get("status") == "unknown":
                return Outcome("unknown", {"writes_paused": authorization["writes_paused"]}
                               if type(authorization.get("writes_paused")) is bool else None,
                               reason="revision_authorization_unavailable")
            if authorization != {"status": "authorized", "request": request}:
                return Outcome("rejected", reason="revision_not_authorized")
            publication = self.api.publish(dict(request))
            adoption = view["adoption"]
            expected = {**{key: value for key, value in request.items() if key != "op"},
                        "generation": 7, "choice": "revise", "contact": adoption["contact"],
                        "adoption_operation": adoption["operation"], "provenance": adoption["provenance"]}
            if publication.get("receipt") != expected:
                return Outcome("unknown", reason="publication_receipt_mismatch")
            original = self.api.lookup(operation_id)
            if original != {"status": "ready", "receipt": expected}:
                return Outcome("unknown", reason="original_receipt_unavailable")
            return Outcome("known", {"receipt": expected})
        return Outcome("rejected", reason="unsupported_action")

    def lookup(self, operation_id):
        view = self.api.open()
        if view.get("status") != "ready" or view.get("writes_paused"):
            return Outcome("unknown", {"writes_paused": view["writes_paused"]}
                           if type(view.get("writes_paused")) is bool else None,
                           reason="private_state_unavailable")
        receipt = view.get("revision")
        if (not isinstance(receipt, dict) or receipt.get("operation") != operation_id
                or receipt.get("choice") != "revise" or receipt.get("generation") != 7
                or receipt.get("rule_version") != "bounded-rest-deferral-v2"):
            return Outcome("unknown", reason="revision_not_found")
        if self.api.lookup(operation_id) != {"status": "ready", "receipt": receipt}:
            return Outcome("unknown", reason="original_receipt_unavailable")
        return Outcome("known", {"receipt": receipt})
