"""Piggyback progress reminders for long-running agent turns.

Adapted from microsoft/FreeHand (src/freehand/runtime/progress.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Reminders ride existing model requests and never initiate standalone model calls.
"""

from __future__ import annotations

import math
import time
from typing import Callable


PROGRESS_PROMPT = (
    "\n## Progress updates\n"
    "Before your first tool call, state in one sentence what you are about to do. While working, give short "
    "updates at key moments: when you find something, change direction, or hit a blocker. Brief is good; silent "
    "is not. One sentence per update is almost always enough. Use the person's language.\n"
    "Share useful findings, decisions and next steps, not your internal deliberation. Group related operations "
    "into one update rather than narrating each tool call. Do not invent progress or repeat an update when "
    "nothing has changed.\n"
    "Before a lengthy operation, briefly say what you are doing and why. If work remains, include your update "
    "with the next tool call in the same response: a reply without a tool call ends your turn. Finish with the "
    "result, not a promise to keep working.\n"
)

PROGRESS_REMINDER = (
    "[harness] The user hasn't heard from you in a while. As you continue, keep them updated when there's "
    "something to tell: a finding, a change of plan, or a blocker. One short sentence is enough; don't "
    "narrate internal deliberation or invent progress. If work remains, include the update with your next "
    "tool call in the same response."
)

DEFAULT_SILENT_RESPONSES = 5
DEFAULT_SILENT_SECONDS = 60.0
DEFAULT_MAX_REMINDERS = 3


class ProgressReminder:
    """Tracks one turn's silence budget across tool-only model steps."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        silent_responses: int = DEFAULT_SILENT_RESPONSES,
        silent_seconds: float = DEFAULT_SILENT_SECONDS,
        max_reminders: int = DEFAULT_MAX_REMINDERS,
        reminder_text: str = PROGRESS_REMINDER,
    ) -> None:
        if type(silent_responses) is not int or silent_responses <= 0:
            raise ValueError("silent_responses must be a positive integer")
        if type(silent_seconds) not in (int, float) or not math.isfinite(silent_seconds) or silent_seconds <= 0:
            raise ValueError("silent_seconds must be a finite positive number")
        if type(max_reminders) is not int or max_reminders < 0:
            raise ValueError("max_reminders must be a non-negative integer")
        if type(reminder_text) is not str or not reminder_text.strip():
            raise ValueError("reminder_text must be a non-empty string")
        self.clock = clock or time.monotonic
        self.silent_responses = silent_responses
        self.silent_seconds = float(silent_seconds)
        self.max_reminders = max_reminders
        self.reminder_text = reminder_text
        self.since = self.clock()
        self.silent = 0
        self.sent = 0

    def observe(self, text: str) -> None:
        """Record visible assistant text from a step; non-empty text resets the budget."""
        if isinstance(text, str) and text.strip():
            self.since = self.clock()
            self.silent = 0
            self.sent = 0
        else:
            self.silent += 1

    def note(self) -> str | None:
        """Return a reminder string when the silence threshold is exceeded, else None."""
        if not self.silent or self.sent >= self.max_reminders:
            return None
        elapsed = self.clock() - self.since
        if self.silent < self.silent_responses and elapsed < self.silent_seconds:
            return None
        self.sent += 1
        # Re-arm from this reminder so time-based reminders cannot pile up back-to-back.
        self.silent = 0
        self.since = self.clock()
        return self.reminder_text
