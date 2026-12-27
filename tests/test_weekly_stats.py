import datetime as dt
import unittest
from unittest.mock import MagicMock

from power_herald.models import Period, StateChangeType
from power_herald.weekly_stats import compute_source_weekly_stats


class WeeklyStatisticsTests(unittest.TestCase):
    def test_two_hour_blocks_apply_deviation_threshold_strictly(self):
        week_start = dt.date(2026, 11, 16)
        timezone = dt.timezone.utc
        periods = [
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 0, 0, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 0, 10, tzinfo=timezone),
                state=StateChangeType.ONLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 0, 10, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 2, 0, tzinfo=timezone),
                state=StateChangeType.OFFLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 2, 0, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 3, 50, tzinfo=timezone),
                state=StateChangeType.ONLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 3, 50, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 4, 0, tzinfo=timezone),
                state=StateChangeType.OFFLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 4, 0, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 4, 15, tzinfo=timezone),
                state=StateChangeType.OFFLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 4, 15, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 16, 6, 0, tzinfo=timezone),
                state=StateChangeType.ONLINE,
            ),
            Period(
                source_id=1,
                started_at=dt.datetime(2026, 11, 16, 6, 0, tzinfo=timezone),
                finished_at=dt.datetime(2026, 11, 23, 0, 0, tzinfo=timezone),
                state=StateChangeType.ONLINE,
            ),
        ]
        session = MagicMock()
        session.query.return_value.filter.return_value.order_by.return_value.all.return_value = periods

        days = compute_source_weekly_stats(
            session,
            1,
            week_start,
            week_start + dt.timedelta(days=7),
            dt.datetime(2026, 11, 23, 10, 0, tzinfo=timezone),
            timezone,
            deviation_seconds=15 * 60,
        )

        self.assertEqual(len(days[0][0]), 12)
        self.assertEqual(days[0][0][:3], ["offline", "online", "mixed"])
        self.assertEqual(days[0][0][3:], ["online"] * 9)
        self.assertEqual(days[0][1], dt.timedelta(minutes=135))
        self.assertTrue(all(len(blocks) == 12 for blocks, _ in days))

    def test_deviation_must_fit_within_a_two_hour_block(self):
        with self.assertRaisesRegex(ValueError, "at most two hours"):
            compute_source_weekly_stats(
                MagicMock(),
                1,
                dt.date(2026, 11, 16),
                dt.date(2026, 11, 23),
                dt.datetime(2026, 11, 23, tzinfo=dt.timezone.utc),
                dt.timezone.utc,
                deviation_seconds=2 * 60 * 60 + 1,
            )
