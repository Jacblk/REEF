import math
import unittest

from reef.brains._impl.progress import PROGRESS_REMINDER, ProgressReminder


class TestProgressReminder(unittest.TestCase):
    def test_triggers_by_silent_response_count_and_respects_max(self) -> None:
        now = [0.0]
        reminder = ProgressReminder(clock=lambda: now[0], silent_responses=3, silent_seconds=60.0, max_reminders=2)

        reminder.observe("")
        self.assertIsNone(reminder.note())
        reminder.observe("   ")
        self.assertIsNone(reminder.note())
        reminder.observe("")
        self.assertEqual(reminder.note(), PROGRESS_REMINDER)
        # Re-armed immediately; no back-to-back reminder.
        self.assertIsNone(reminder.note())

        for _ in range(3):
            reminder.observe("")
        self.assertEqual(reminder.note(), PROGRESS_REMINDER)

        # Max reminders exhausted until visible text resets the budget.
        for _ in range(5):
            reminder.observe("")
        self.assertIsNone(reminder.note())

        reminder.observe("Found the root cause.")
        for _ in range(3):
            reminder.observe("")
        self.assertEqual(reminder.note(), PROGRESS_REMINDER)

    def test_triggers_by_elapsed_time(self) -> None:
        now = [10.0]
        reminder = ProgressReminder(clock=lambda: now[0], silent_responses=10, silent_seconds=30.0)
        reminder.observe("")
        now[0] = 35.0
        self.assertIsNone(reminder.note())
        now[0] = 40.0
        self.assertEqual(reminder.note(), PROGRESS_REMINDER)
        # No second reminder immediately after re-arming.
        reminder.observe("")
        self.assertIsNone(reminder.note())

    def test_invalid_configuration_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ProgressReminder(silent_responses=0)
        with self.assertRaises(ValueError):
            ProgressReminder(silent_seconds=math.nan)
        with self.assertRaises(ValueError):
            ProgressReminder(max_reminders=-1)
        with self.assertRaises(ValueError):
            ProgressReminder(reminder_text="   ")


if __name__ == "__main__":
    unittest.main()
