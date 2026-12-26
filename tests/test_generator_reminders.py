import datetime as dt
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiogram.exceptions import TelegramAPIError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

with patch("sqlalchemy.create_engine"), patch("aiogram.Bot"):
    from power_herald.generator import apply_generator_schedules, send_stop_reminders

from power_herald.models import (
    Base, Chat, GeneratorSource, GeneratorStopNotification, PowerSource,
    GeneratorMode, PowerSourceType, SourceState, StateChange, StateChangeType,
)
from power_herald.cli import build_parser, list_notifications


class GeneratorReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.start = dt.datetime(2026, 1, 1, 8, 3, tzinfo=dt.timezone.utc)
        self.now = dt.datetime(2026, 1, 1, 8, 44, tzinfo=dt.timezone.utc)
        self.config = SimpleNamespace(
            generator_stop_reminder=900, generator_rounding=600,
            timezone=dt.timezone.utc, now=lambda: self.now,
        )
        self.bot = SimpleNamespace(send_message=AsyncMock())
        with self.sessions() as session:
            session.add_all([
                PowerSource(id=1, name="Generator", type=PowerSourceType.MANUAL,
                            enabled=True, is_generator=True,
                            generator=GeneratorSource(work_duration_minutes=60)),
                PowerSource(id=2, name="Other", type=PowerSourceType.MANUAL,
                            enabled=True, is_generator=False,
                            generator=GeneratorSource(work_duration_minutes=60)),
                Chat(id=1, chat_id="101", source_id=1, enabled=True, is_private=True),
                Chat(id=2, chat_id="102", source_id=1, enabled=False, is_private=True),
                Chat(id=3, chat_id="103", source_id=1, enabled=True, is_private=False),
                Chat(id=4, chat_id="104", source_id=2, enabled=True, is_private=True),
                StateChange(id=1, source_id=1, state=StateChangeType.ONLINE, timestamp=self.start),
                SourceState(source_id=1, state=StateChangeType.ONLINE, last_updated_at=self.start),
                StateChange(id=2, source_id=2, state=StateChangeType.ONLINE, timestamp=self.start),
                SourceState(source_id=2, state=StateChangeType.ONLINE, last_updated_at=self.start),
            ])
            session.commit()
        self.patches = [
            patch("power_herald.generator.Session", self.sessions),
            patch("power_herald.generator.config", self.config),
            patch("power_herald.generator.bot", self.bot),
            patch(
                "power_herald.generator.notify_generator_daily_schedule",
                new_callable=AsyncMock,
            ),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.engine.dispose()

    async def test_reminder_uses_rounded_deadline_and_is_persisted_per_chat_and_run(self):
        await send_stop_reminders()
        self.bot.send_message.assert_not_awaited()

        self.now += dt.timedelta(minutes=1)
        await send_stop_reminders()
        self.bot.send_message.assert_awaited_once_with(
            "101",
            "За 15 хв\\. необхідно зупинити генератор Generator на технічну перерву\\.\n\n"
            "_08:45, 01\\.01\\.2026_",
            message_thread_id=None,
            parse_mode="MarkdownV2",
        )
        await send_stop_reminders()
        self.assertEqual(self.bot.send_message.await_count, 1)
        with self.sessions() as session:
            self.assertEqual(session.query(GeneratorStopNotification).count(), 1)
            arguments = build_parser().parse_args([
                "generator-stop-notifications", "--state-change-id", "1", "--chat-id", "1",
            ])
            self.assertEqual(len(list_notifications(session, GeneratorStopNotification, arguments)), 1)
            session.add_all([
                StateChange(source_id=1, state=StateChangeType.OFFLINE, timestamp=self.now),
                SourceState(source_id=1, state=StateChangeType.OFFLINE, last_updated_at=self.now),
            ])
            session.commit()
        await send_stop_reminders()
        self.assertEqual(self.bot.send_message.await_count, 1)

        self.now += dt.timedelta(minutes=1)
        with self.sessions() as session:
            session.add_all([
                StateChange(source_id=1, state=StateChangeType.ONLINE, timestamp=self.now),
                SourceState(source_id=1, state=StateChangeType.ONLINE, last_updated_at=self.now),
            ])
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 9, 36, tzinfo=dt.timezone.utc)
        await send_stop_reminders()
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_late_reminder_uses_remaining_time_and_skips_expired_deadline(self):
        self.now = dt.datetime(2026, 1, 1, 8, 59, 30, tzinfo=dt.timezone.utc)
        await send_stop_reminders()
        self.assertIn("1 хв\\.", self.bot.send_message.await_args.args[1])
        with self.sessions() as session:
            session.query(GeneratorStopNotification).delete()
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 9, 0, tzinfo=dt.timezone.utc)
        await send_stop_reminders()
        self.assertEqual(self.bot.send_message.await_count, 1)

    async def test_remaining_time_rounds_to_nearest_minute(self):
        deadline = dt.datetime(2026, 1, 1, 9, 0, tzinfo=dt.timezone.utc)
        for seconds, expected in ((29.999, "0 хв."), (30, "1 хв."),
                                  (89.999, "1 хв."), (90, "2 хв.")):
            with self.subTest(seconds=seconds):
                with self.sessions() as session:
                    session.query(GeneratorStopNotification).delete()
                    session.commit()
                self.bot.send_message.reset_mock()
                self.now = deadline - dt.timedelta(seconds=seconds)
                await send_stop_reminders()
                timestamp = self.now.strftime("%H:%M, %d.%m.%Y")
                self.bot.send_message.assert_awaited_once_with(
                    "101",
                    f"За {expected.replace('.', '\\.')} необхідно зупинити генератор Generator на технічну перерву\\."
                    f"\n\n_{timestamp.replace('.', '\\.')}_",
                    message_thread_id=None,
                    parse_mode="MarkdownV2",
                )

    async def test_short_run_is_reminded_immediately_with_actual_remaining_time(self):
        with self.sessions() as session:
            session.get(GeneratorSource, 1).work_duration_minutes = 10
            session.commit()
        self.now = self.start
        await send_stop_reminders()
        self.assertIn("7 хв\\.", self.bot.send_message.await_args.args[1])

    async def test_reminder_uses_running_end_boundary(self):
        with self.sessions() as session:
            session.get(GeneratorSource, 1).running_end = "08:30"
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 8, 15, tzinfo=dt.timezone.utc)

        await send_stop_reminders()

        self.assertIn("15 хв\\.", self.bot.send_message.await_args.args[1])

    def test_running_hours_are_accepted_by_cli(self):
        arguments = build_parser().parse_args([
            "sources", "add",
            "--name", "Generator",
            "--type", "manual",
            "--running-start", "06:00",
            "--running-end", "24:00",
        ])

        self.assertEqual(arguments.running_start, "06:00")
        self.assertEqual(arguments.running_end, "24:00")

    async def test_disabled_reminder_does_not_send(self):
        self.config.generator_stop_reminder = None
        await send_stop_reminders()
        self.bot.send_message.assert_not_awaited()

    async def test_scheduled_mode_applies_boundaries_and_skips_stop_reminder(self):
        with self.sessions() as session:
            generator = session.get(GeneratorSource, 1)
            generator.mode = GeneratorMode.SCHEDULED
            generator.schedule = [
                {"start": "06:00", "end": "10:00", "generator": True},
                {"start": "10:00", "end": "11:00", "generator": False},
                {"start": "11:00", "end": "14:00", "generator": True},
                {"start": "14:00", "end": "15:00", "generator": False},
                {"start": "15:00", "end": "18:00", "generator": True},
                {"start": "18:00", "end": "19:00", "generator": False},
                {"start": "19:00", "end": "23:00", "generator": True},
            ]
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 10, 0, tzinfo=dt.timezone.utc)
        with patch(
            "power_herald.generator.notify_state_change",
            new_callable=AsyncMock,
        ) as notify:
            changed = await apply_generator_schedules()

        self.assertEqual(changed, [1])
        notify.assert_awaited_once_with(
            1,
            StateChangeType.OFFLINE,
            self.now,
            maintenance_pause=False,
            scheduled=True,
        )
        self.now = dt.datetime(2026, 1, 1, 19, 0, tzinfo=dt.timezone.utc)
        self.bot.send_message.reset_mock()
        await send_stop_reminders()
        self.bot.send_message.assert_not_awaited()

    async def test_scheduled_mode_requires_non_empty_schedule(self):
        with self.sessions() as session:
            session.get(GeneratorSource, 1).mode = GeneratorMode.SCHEDULED
            session.commit()

        with self.assertRaisesRegex(
            ValueError,
            "generator schedule must be a non-empty JSON array",
        ):
            await apply_generator_schedules()

    async def test_failed_send_is_retried_without_blocking_other_chats(self):
        with self.sessions() as session:
            session.add(Chat(id=5, chat_id="105", source_id=1, enabled=True, is_private=True))
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 8, 50, tzinfo=dt.timezone.utc)
        self.bot.send_message.side_effect = [
            TelegramAPIError(method=Mock(), message="failed"), None, None,
        ]
        await send_stop_reminders()
        await send_stop_reminders()
        self.assertEqual([call.args[0] for call in self.bot.send_message.await_args_list],
                         ["101", "105", "101"])
        with self.sessions() as session:
            self.assertEqual(session.query(GeneratorStopNotification).count(), 2)

    async def test_stop_during_send_cancels_reminders_for_other_chats(self):
        with self.sessions() as session:
            session.add(Chat(id=5, chat_id="105", source_id=1, enabled=True, is_private=True))
            session.commit()
        self.now = dt.datetime(2026, 1, 1, 8, 50, tzinfo=dt.timezone.utc)

        async def stop_generator(*args, **kwargs):
            with self.sessions() as session:
                session.add_all([
                    StateChange(source_id=1, state=StateChangeType.OFFLINE, timestamp=self.now),
                    SourceState(source_id=1, state=StateChangeType.OFFLINE, last_updated_at=self.now),
                ])
                session.commit()

        self.bot.send_message.side_effect = stop_generator
        await send_stop_reminders()
        self.bot.send_message.assert_awaited_once()
