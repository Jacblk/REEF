"""Synthetic subscription identity and credential seam for offline Core fixtures."""

import time

from reef.brains import CredentialBroker, ModelStepError, OpenAIResponsesModel
from reef.core._impl.model_access import _MemberModelPolicy


class SyntheticSubscriptionAccess(_MemberModelPolicy):
    endpoint = OpenAIResponsesModel.endpoint
    _credential_ref = "reef-core-openai-plan"

    def __init__(self, root, *, oauth_factory, model_factory=OpenAIResponsesModel,
                 reasoning_effort=None, clock=time.time_ns, **options):
        super().__init__(model_factory=model_factory, clock=clock, **options)
        self._load = lambda: oauth_factory(root)
        self._reasoning_effort = reasoning_effort

    def identity(self):
        return self._load().identity()

    def status(self):
        return self._load().status()

    def logout(self):
        return self._load().logout()

    def refresh(self):
        return self._load().refresh()

    def catalog(self):
        if not self._models:
            raise ModelStepError("model_not_configured")
        return [item for item in self._model().catalog(self._credential_ref) if item["slug"] in self._models]

    def _model(self):
        broker = CredentialBroker(clock=self._clock, refresh_window_seconds=0)
        self._load().bind(broker, self._credential_ref)
        options = {} if self._reasoning_effort is None else {"reasoning_effort": self._reasoning_effort}
        return self._model_factory(broker, **options)
