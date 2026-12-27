import datetime as dt
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

with patch("sqlalchemy.create_engine"), patch("aiogram.Bot"):
    from power_herald.notify import (
        generator_notification_message,
        notify_generator_daily_schedule,
        notify_generator_mode_change,
        notify_state_change,
    )
from power_herald.models import (
    Base,
    Chat,
    GeneratorMode,
    GeneratorScheduleNotification,
    GeneratorSource,
    Period,
    PowerSource,
    PowerSourceType,
    StateChangeType,
    Subscription,
    next_generator_schedule_event,
)
from tests.localization import mock_localization


@mock_localization
class GeneratorNotificationMessageTests(unittest.TestCase):
    def _message(self, state, period=None, maintenance_pause=False):
        source = Mock()
        source.id = 7
        source.name = "Generator"
        source.description = None
        source.generator.work_duration_minutes = 60
        source.generator.maintenance_duration_minutes = 30
        source.generator.running_start = "06:00"
        source.generator.running_end = "24:00"

        query = Mock()
        query.filter.return_value.order_by.return_value.first.return_value = period
        session = Mock()
        session.query.return_value = query

        timestamp = dt.datetime(2025, 1, 1, 8, 0, tzinfo=dt.timezone.utc)
        with patch(
            "power_herald.notify.round_datetime_to_interval",
            side_effect=[
                dt.datetime(2025, 1, 1, 9, 0, tzinfo=dt.timezone.utc),
                dt.datetime(2025, 1, 1, 9, 30, tzinfo=dt.timezone.utc),
            ],
        ) as round_time:
            message = generator_notification_message(
                session,
                source,
                state,
                timestamp,
                maintenance_pause,
            )
        return message, round_time

    def test_started_includes_maintenance_window(self):
        message, round_time = self._message(StateChangeType.ONLINE)

        self.assertTrue(message.startswith("Generator started Generator at 10:00"))
        self.assertIn("Maintenance 09:00 - 09:30", message)
        self.assertEqual(round_time.call_count, 2)

    def test_paused_includes_maintenance_duration_and_next_working_window(self):
        message, round_time = self._message(StateChangeType.OFFLINE, maintenance_pause=True)

        self.assertTrue(message.startswith("Generator paused Generator at 10:00"))
        self.assertIn("Maintenance for 30m", message)
        self.assertIn("Work resumes at 09:00", message)
        self.assertEqual(round_time.call_count, 1)

    def test_stopped_includes_offline_duration(self):
        period = Mock(
            started_at=dt.datetime(2025, 1, 1, 6, 0, tzinfo=dt.timezone.utc),
            finished_at=dt.datetime(2025, 1, 1, 8, 0, tzinfo=dt.timezone.utc),
        )

        message, round_time = self._message(StateChangeType.OFFLINE, period=period)

        self.assertTrue(message.startswith("Generator stopped Generator at 10:00"))
        self.assertIn("Generator ran for 2h", message)
        round_time.assert_not_called()

    def test_maintenance_window_is_framed_by_running_hours(self):
        timestamp = dt.datetime(2025, 1, 1, 20, 0, tzinfo=dt.timezone.utc)
        source = Mock()
        source.id = 7
        source.name = "Generator"
        source.description = None
        source.generator.mode = GeneratorMode.ON_DEMAND
        source.generator.work_duration_minutes = 240
        source.generator.maintenance_duration_minutes = 60
        source.generator.running_start = "06:00"
        source.generator.running_end = "24:00"
        session = Mock()
        session.query.return_value.filter.return_value.order_by.return_value.first.return_value = None

        message = generator_notification_message(
            session,
            source,
            StateChangeType.ONLINE,
            timestamp,
        )

        self.assertIn("00:00 - 06:00", message)

    def test_scheduled_transition_uses_schedule_wording(self):
        source = Mock()
        source.id = 7
        source.name = "Generator"
        source.description = None
        source.generator.mode = GeneratorMode.SCHEDULED
        source.generator.running_start = "06:00"
        source.generator.running_end = "24:00"
        source.generator.schedule = [
            {"start": "06:00", "end": "10:00", "generator": True},
            {"start": "10:00", "end": "11:00", "generator": False},
        ]
        session = Mock()
        session.query.return_value.filter.return_value.order_by.return_value.first.return_value = None

        message = generator_notification_message(
            session,
            source,
            StateChangeType.ONLINE,
            dt.datetime(2025, 1, 1, 6, tzinfo=dt.timezone.utc),
        )

        self.assertTrue(message.startswith("Generator started Generator at 08:00"))
        self.assertIn("Next generator stop Generator at 10:00", message)

    def test_scheduled_event_is_framed_by_running_hours(self):
        event = next_generator_schedule_event(
            [{"start": "02:00", "end": "10:00", "generator": True}],
            dt.datetime(2025, 1, 1, 3, tzinfo=dt.timezone.utc),
            "06:00",
            "24:00",
        )

        self.assertEqual(
            event,
            (True, dt.datetime(2025, 1, 1, 6, tzinfo=dt.timezone.utc)),
        )


@mock_localization
class GeneratorModeNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_notifies_controller_and_subscriber_once_with_schedule(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=7,
                    name="Generator",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                    is_generator=True,
                    generator=GeneratorSource(
                        mode=GeneratorMode.SCHEDULED,
                        schedule=[
                            {"start": "06:00", "end": "10:00", "generator": True},
                            {"start": "19:00", "end": "23:00", "generator": True},
                        ],
                    ),
                ),
                Chat(id=1, chat_id="101", source_id=7, enabled=True, is_private=True),
                Chat(id=2, chat_id="102", enabled=True),
                Subscription(chat_id=2, source_id=7, enabled=True),
            ])
            session.commit()
        bot = SimpleNamespace(send_message=AsyncMock())
        timestamp = dt.datetime(2026, 1, 1, 6, tzinfo=dt.timezone.utc)
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch(
                "power_herald.notify.config",
                SimpleNamespace(timezone=dt.timezone.utc),
            ),
        ):
            delivered = await notify_generator_mode_change(7, timestamp)

        self.assertTrue(delivered)
        self.assertEqual(
            [call.args[0] for call in bot.send_message.await_args_list],
            ["101", "102"],
        )
        self.assertIn("06:00 \\- 10:00", bot.send_message.await_args.args[1])
        self.assertIn("19:00 \\- 23:00", bot.send_message.await_args.args[1])
        self.assertTrue(all(
            item.kwargs["parse_mode"] == "MarkdownV2"
            for item in bot.send_message.await_args_list
        ))
        engine.dispose()

    async def test_daily_schedule_is_persisted_per_chat_and_day(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=7,
                    name="Generator",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                    is_generator=True,
                    generator=GeneratorSource(
                        mode=GeneratorMode.SCHEDULED,
                        schedule=[
                            {"start": "06:00", "end": "10:00", "generator": True},
                        ],
                    ),
                ),
                Chat(id=1, chat_id="101", source_id=7, enabled=True, is_private=True),
            ])
            session.commit()
        bot = SimpleNamespace(send_message=AsyncMock())
        timestamp = dt.datetime(2026, 1, 1, 6, tzinfo=dt.timezone.utc)
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch(
                "power_herald.notify.config",
                SimpleNamespace(timezone=dt.timezone.utc),
            ),
        ):
            await notify_generator_daily_schedule(7, timestamp)
            await notify_generator_daily_schedule(7, timestamp)

        bot.send_message.assert_awaited_once()
        self.assertEqual(
            bot.send_message.await_args.kwargs["parse_mode"],
            "MarkdownV2",
        )
        with sessions() as session:
            self.assertEqual(
                session.query(GeneratorScheduleNotification).count(),
                1,
            )
        engine.dispose()

    async def test_on_demand_mode_change_omits_schedule(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=7,
                    name="Generator",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                    is_generator=True,
                    generator=GeneratorSource(mode=GeneratorMode.ON_DEMAND),
                ),
                Chat(id=1, chat_id="101", source_id=7, enabled=True, is_private=True),
            ])
            session.commit()
        bot = SimpleNamespace(send_message=AsyncMock())
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch(
                "power_herald.notify.config",
                SimpleNamespace(timezone=dt.timezone.utc),
            ),
        ):
            delivered = await notify_generator_mode_change(
                7,
                dt.datetime(2026, 1, 1, 6, tzinfo=dt.timezone.utc),
            )

        self.assertTrue(delivered)
        message = bot.send_message.await_args.args[1]
        self.assertIn("on demand", message)
        self.assertNotIn("06:00 - 10:00", message)
        engine.dispose()

    async def test_daily_schedule_is_skipped_in_on_demand_mode(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=7,
                    name="Generator",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                    is_generator=True,
                    generator=GeneratorSource(mode=GeneratorMode.ON_DEMAND),
                ),
                Chat(id=1, chat_id="101", source_id=7, enabled=True, is_private=True),
            ])
            session.commit()
        bot = SimpleNamespace(send_message=AsyncMock())
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch(
                "power_herald.notify.config",
                SimpleNamespace(timezone=dt.timezone.utc),
            ),
        ):
            delivered = await notify_generator_daily_schedule(
                7,
                dt.datetime(2026, 1, 1, 6, tzinfo=dt.timezone.utc),
            )

        self.assertFalse(delivered)
        bot.send_message.assert_not_awaited()
        engine.dispose()


@mock_localization
class StateChangeNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_transition_reports_fake_duration(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=3,
                    name="Grid",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                ),
                Chat(id=1, chat_id="101", enabled=True),
                Subscription(chat_id=1, source_id=3, enabled=True),
                Period(
                    id=1,
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 12, 11),
                    finished_at=dt.datetime(2026, 12, 27, 13, 10),
                    state=StateChangeType.ONLINE,
                    is_fake=True,
                ),
                Period(
                    id=2,
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 13, 10),
                    finished_at=dt.datetime(2026, 12, 27, 13, 12),
                    state=StateChangeType.OFFLINE,
                    is_fake=True,
                ),
                Period(
                    id=3,
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 12, 11),
                    state=StateChangeType.ONLINE,
                ),
            ])
            session.commit()

        bot = SimpleNamespace(send_message=AsyncMock())
        settings = SimpleNamespace(
            admin_chat_ids=[],
            notifications_track_next_scheduled_outage=False,
            timezone=dt.timezone.utc,
        )
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch("power_herald.notify.config", settings),
        ):
            await notify_state_change(
                3,
                StateChangeType.ONLINE,
                dt.datetime(2026, 12, 27, 13, 12, tzinfo=dt.timezone.utc),
            )

        message = bot.send_message.await_args.args[1]
        self.assertIn("False outage: 2m", message)
        self.assertNotIn("Without power for", message)
        engine.dispose()

    async def test_duration_uses_last_non_fake_period(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            session.add_all([
                PowerSource(
                    id=3,
                    name="Grid",
                    type=PowerSourceType.MANUAL,
                    enabled=True,
                ),
                Chat(id=1, chat_id="101", enabled=True),
                Subscription(chat_id=1, source_id=3, enabled=True),
                Period(
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 12, 11),
                    finished_at=dt.datetime(2026, 12, 27, 13, 10),
                    state=StateChangeType.ONLINE,
                    is_fake=True,
                ),
                Period(
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 13, 10),
                    finished_at=dt.datetime(2026, 12, 27, 13, 12),
                    state=StateChangeType.OFFLINE,
                    is_fake=True,
                ),
                Period(
                    source_id=3,
                    started_at=dt.datetime(2026, 12, 27, 12, 11),
                    finished_at=dt.datetime(2026, 12, 27, 14),
                    state=StateChangeType.ONLINE,
                ),
            ])
            session.commit()

        bot = SimpleNamespace(send_message=AsyncMock())
        settings = SimpleNamespace(
            admin_chat_ids=[],
            notifications_track_next_scheduled_outage=False,
            timezone=dt.timezone.utc,
        )
        with (
            patch("power_herald.notify.Session", sessions),
            patch("power_herald.notify.bot", bot),
            patch("power_herald.notify.config", settings),
        ):
            await notify_state_change(
                3,
                StateChangeType.OFFLINE,
                dt.datetime(2026, 12, 27, 14, tzinfo=dt.timezone.utc),
            )

        message = bot.send_message.await_args.args[1]
        self.assertIn("Power was off for 1h 49m", message)
        self.assertNotIn("2m", message)
        engine.dispose()
