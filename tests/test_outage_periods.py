import datetime as dt
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from power_herald.models import Base, Period, StateChangeType
from power_herald.outage_periods import record_outage_transition
from power_herald.weekly_stats import compute_source_weekly_stats


class OutagePeriodTransitionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.config = SimpleNamespace(state_processor_fake=3 * 60)

    def tearDown(self):
        self.engine.dispose()

    def record(self, session, state, timestamp):
        with patch("power_herald.outage_periods.config", self.config):
            record_outage_transition(session, 3, state, timestamp)
        session.flush()

    def test_short_transition_is_merged_into_surrounding_state(self):
        with self.sessions() as session:
            start = dt.datetime(2026, 12, 27, 12, 11, 24)
            offline = dt.datetime(2026, 12, 27, 13, 10)
            online = dt.datetime(2026, 12, 27, 13, 12, 59)

            self.record(session, StateChangeType.ONLINE, start)
            self.record(session, StateChangeType.OFFLINE, offline)
            self.record(session, StateChangeType.ONLINE, online)

            periods = session.query(Period).order_by(Period.id).all()
            self.assertEqual([period.is_fake for period in periods], [True, True, False])
            self.assertEqual([period.started_at for period in periods], [start, offline, start])
            self.assertEqual(periods[2].started_at, start)
            self.assertIsNone(periods[2].finished_at)

    def test_short_first_period_is_not_marked_without_a_surrounding_period(self):
        with self.sessions() as session:
            start = dt.datetime(2026, 12, 27, 12, 0)

            self.record(session, StateChangeType.ONLINE, start)
            self.record(
                session,
                StateChangeType.OFFLINE,
                start + dt.timedelta(minutes=1),
            )

            periods = session.query(Period).order_by(Period.id).all()
            self.assertEqual([period.is_fake for period in periods], [False, False])

    def test_threshold_is_strict_and_replayed_transition_is_idempotent(self):
        with self.sessions() as session:
            start = dt.datetime(2026, 12, 27, 12, 0)
            offline = start + dt.timedelta(hours=1)
            online = offline + dt.timedelta(minutes=3)

            self.record(session, StateChangeType.ONLINE, start)
            self.record(session, StateChangeType.OFFLINE, offline)
            self.record(session, StateChangeType.ONLINE, online)
            self.record(session, StateChangeType.ONLINE, online)

            periods = session.query(Period).order_by(Period.id).all()
            self.assertEqual(len(periods), 3)
            self.assertEqual([period.is_fake for period in periods], [False, False, False])
            self.assertEqual(periods[2].started_at, online)

    def test_fake_periods_are_excluded_from_weekly_stats(self):
        with self.sessions() as session:
            session.add_all([
                Period(
                    source_id=3,
                    started_at=dt.datetime(2026, 11, 16),
                    finished_at=dt.datetime(2026, 11, 16, 1),
                    state=StateChangeType.OFFLINE,
                    is_fake=True,
                ),
                Period(
                    source_id=3,
                    started_at=dt.datetime(2026, 11, 16),
                    finished_at=dt.datetime(2026, 11, 16, 2),
                    state=StateChangeType.ONLINE,
                ),
            ])
            session.commit()

            days = compute_source_weekly_stats(
                session,
                3,
                dt.date(2026, 11, 16),
                dt.date(2026, 11, 23),
                dt.datetime(2026, 11, 23),
                dt.timezone.utc,
                deviation_seconds=60,
            )

            self.assertEqual(days[0][0][0], "online")
            self.assertEqual(days[0][1], dt.timedelta())


if __name__ == "__main__":
    unittest.main()
