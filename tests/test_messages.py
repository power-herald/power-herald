import datetime as dt
import unittest

from power_herald.messages import (
    append_notification_timestamp,
    generator_state_change_message,
    group_state_change_message,
    schedule_message,
    weekly_statistics_message,
)
from tests.localization import mock_localization


@mock_localization
class ScheduleMessageTests(unittest.TestCase):
    def test_updated_schedule_uses_markdown_v2_bold_markers(self):
        message = schedule_message(
            "2026-11-21",
            [{"start": "08:00", "end": "12:00"}],
            "group",
            updated=True,
            as_of=dt.datetime(2026, 11, 20),
        )

        self.assertIn("*Today*", message)
        self.assertNotIn("**Today**", message)
        self.assertTrue(message.endswith("\n\n_00:00, 20\\.11\\.2026_"))


@mock_localization
class WeeklyStatisticsMessageTests(unittest.TestCase):
    def test_summary_reports_online_and_offline_durations(self):
        days = [([], dt.timedelta()) for _ in range(7)]
        days[0] = ([], dt.timedelta(hours=1))

        message = weekly_statistics_message("source", "2026-11-16", "2026-11-22", days)

        self.assertIn("1h offline", message)
        self.assertIn("6d 23h online", message)

    def test_report_includes_markdown_v2_timestamp(self):
        days = [([], dt.timedelta()) for _ in range(7)]

        message = weekly_statistics_message(
            "source",
            "2026-11-16",
            "2026-11-22",
            days,
            dt.datetime(2026, 11, 23, 8, 5),
        )

        self.assertTrue(message.endswith("\n\n_08:05, 23\\.11\\.2026_"))


@mock_localization
class NotificationTimestampTests(unittest.TestCase):
    def test_timestamp_is_appended_in_configured_timezone(self):
        message = append_notification_timestamp(
            "message",
            dt.datetime(2026, 1, 1, 7, 5, tzinfo=dt.timezone.utc),
            timezone=dt.timezone(dt.timedelta(hours=2)),
        )

        self.assertEqual(message, "message\n\n_09:05, 01.01.2026_")

    def test_markdown_v2_escapes_message_and_footer_without_escaping_italics(self):
        message = append_notification_timestamp(
            "Generator (main).",
            dt.datetime(2026, 1, 1, 9, 5),
            markdown_v2=True,
            timezone=dt.timezone.utc,
        )

        self.assertEqual(
            message,
            "Generator \\(main\\)\\.\n\n_09:05, 01\\.01\\.2026_",
        )


@mock_localization
class GeneratorStateChangeMessageTests(unittest.TestCase):
    def test_pause_includes_maintenance_duration_and_end_time(self):
        message = generator_state_change_message(
            "generator",
            None,
            "offline",
            maintenance_duration=dt.timedelta(minutes=90),
            next_working_window="12:30",
            event_time="11:00",
        )

        self.assertEqual(
            message,
            "Generator paused generator at 11:00\n"
            "Maintenance for 1h 30m\n"
            "Work resumes at 12:30",
        )

    def test_stop_does_not_mention_maintenance(self):
        message = generator_state_change_message(
            "generator", None, "offline", event_time="11:00"
        )

        self.assertEqual(message, "Generator stopped generator at 11:00")

    def test_scheduled_event_is_added_after_duration(self):
        message = generator_state_change_message(
            "generator",
            None,
            "offline",
            dt.timedelta(hours=1),
            event_time="10:00",
            next_scheduled_event=(True, "11:00"),
        )

        self.assertEqual(
            message,
            "Generator stopped generator at 10:00\n"
            "Generator ran for 1h\n"
            "Next generator start generator at 11:00",
        )


@mock_localization
class GroupStateChangeMessageTests(unittest.TestCase):
    def test_same_durations_are_reported_once(self):
        message = group_state_change_message(
            "group",
            None,
            "offline",
            [("first", dt.timedelta(hours=2)), ("second", dt.timedelta(hours=2))],
        )

        self.assertEqual(message, "Group offline: group\nGroup was off for 2h")

    def test_durations_with_same_minute_period_are_reported_once(self):
        message = group_state_change_message(
            "group",
            None,
            "offline",
            [
                ("first", dt.timedelta(minutes=1, seconds=10)),
                ("second", dt.timedelta(minutes=1, seconds=59)),
            ],
        )

        self.assertEqual(message, "Group offline: group\nGroup was off for 1m")

    def test_different_durations_are_reported_per_source(self):
        message = group_state_change_message(
            "group",
            None,
            "online",
            [("first", dt.timedelta(hours=2)), ("second", dt.timedelta(hours=1))],
        )

        self.assertEqual(
            message,
            "Group online: group\nfirst was without power for 2h\nsecond was without power for 1h",
        )

    def test_single_source_keeps_its_name_and_duration(self):
        message = group_state_change_message(
            "group",
            None,
            "offline",
            [("first", dt.timedelta(hours=2))],
        )

        self.assertEqual(message, "Group offline: group\nfirst was off for 2h")

    def test_unknown_duration_prevents_combining(self):
        message = group_state_change_message(
            "group",
            None,
            "online",
            [("first", None), ("second", dt.timedelta(hours=2))],
        )

        self.assertEqual(
            message,
            "Group online: group\nPower is on for first\nsecond was without power for 2h",
        )
