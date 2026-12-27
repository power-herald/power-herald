import datetime as dt
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

with patch("sqlalchemy.create_engine"), patch("aiogram.Bot"):
    from power_herald.admin import (
        _activation_requested_message,
        _generator_state_cmd,
        _generator_time,
        generator_cmd,
        pause_generator_cmd,
        start_generator_cmd,
        stop_generator_cmd,
    )
from power_herald.messages import get_message
from power_herald.models import (
    Base, Chat, GeneratorSource, Period, PowerSource, PowerSourceType,
    GeneratorMode, SourceState, StateChange, StateChangeType,
)
from tests.localization import mock_localization


@mock_localization
class ActivationRequestedMessageTests(unittest.TestCase):
    def test_chat_without_source_uses_source_independent_message(self):
        chat = Chat(id=12, title="Community")

        message = _activation_requested_message(chat)

        self.assertEqual(message, "Activation requested for chat [12] Community.")

    def test_chat_with_source_includes_source_details(self):
        source = PowerSource(id=7, name="Generator", type=PowerSourceType.MANUAL)
        chat = Chat(id=12, title="Private", source_id=7, source=source)

        message = _activation_requested_message(chat)

        self.assertEqual(
            message,
            "Activation requested for chat [12] Private for source [7] Generator.",
        )


@mock_localization
class GeneratorCommandTests(unittest.IsolatedAsyncioTestCase):
    async def _invoke_generator_command(self, current_state):
        chat = Mock(source_id=7)
        source = Mock()
        source.id = 7
        source.name = "Generator"
        session = Mock()
        chat_query, source_query = Mock(), Mock()
        session.query.side_effect = [chat_query, source_query]
        chat_query.filter_by.return_value.first.return_value = chat
        source_query.filter_by.return_value.first.return_value = source
        message = Mock()
        message.chat.id = 123
        message.chat.type = "private"
        message.text = "/generator"
        message.answer = AsyncMock()
        keyboard = object()

        with (
            patch("power_herald.admin.Session", return_value=session),
            patch("power_herald.admin.chat_is_enabled", return_value=True),
            patch("power_herald.admin.latest_state", return_value=current_state),
            patch("power_herald.admin.generator_keyboard", return_value=keyboard),
            patch("power_herald.admin._log_command"),
        ):
            await generator_cmd(message)

        return message, session, keyboard

    async def test_displays_current_generator_state(self):
        message, session, keyboard = await self._invoke_generator_command(
            Mock(state=StateChangeType.ONLINE)
        )

        message.answer.assert_awaited_once_with(
            get_message(
                "admin.generator_status",
                source_name="Generator",
                status="online",
            ),
            reply_markup=keyboard,
        )
        session.close.assert_called_once()

    async def test_displays_unknown_when_generator_state_is_not_recorded(self):
        message, _, keyboard = await self._invoke_generator_command(None)

        message.answer.assert_awaited_once_with(
            get_message(
                "admin.generator_status",
                source_name="Generator",
                status="unknown",
            ),
            reply_markup=keyboard,
        )


@mock_localization
class GeneratorControlHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def _invoke_handler(self, handler):
        message = Mock()
        with (
            patch("power_herald.admin._generator_state_cmd", new_callable=AsyncMock) as state_cmd,
            patch("power_herald.admin._log_command"),
        ):
            await handler(message)
        return state_cmd, message

    async def test_start_keeps_online_behavior(self):
        state_cmd, message = await self._invoke_handler(start_generator_cmd)

        state_cmd.assert_awaited_once_with(message, StateChangeType.ONLINE)

    async def test_pause_requests_maintenance_pause(self):
        state_cmd, message = await self._invoke_handler(pause_generator_cmd)

        state_cmd.assert_awaited_once_with(
            message,
            StateChangeType.OFFLINE,
            maintenance_pause=True,
        )

    async def test_stop_requests_offline_without_maintenance_pause(self):
        state_cmd, message = await self._invoke_handler(stop_generator_cmd)

        state_cmd.assert_awaited_once_with(message, StateChangeType.OFFLINE)

    async def test_changed_generator_command_replies_with_notification_message(self):
        source = Mock(id=7, name="Generator")
        chat = Mock(source_id=7)
        initial_session = Mock()
        chat_query, source_query = Mock(), Mock()
        initial_session.query.side_effect = [chat_query, source_query]
        chat_query.filter_by.return_value.first.return_value = chat
        source_query.filter_by.return_value.first.return_value = source

        notification_session = Mock()
        notification_session.query.return_value.filter_by.return_value.first.return_value = source
        session_context = Mock()
        session_context.__enter__ = Mock(return_value=notification_session)
        session_context.__exit__ = Mock(return_value=False)
        timestamp = dt.datetime(2025, 1, 1, 8, 0)
        message = Mock()
        message.chat.id = 123
        message.answer = AsyncMock()
        keyboard = object()

        with (
            patch("power_herald.admin.Session", side_effect=[initial_session, session_context]),
            patch("power_herald.admin.set_generator_state", new_callable=AsyncMock, return_value=True) as set_state,
            patch("power_herald.admin.generator_notification_message", return_value="notification") as build_message,
            patch("power_herald.admin.config.now", return_value=timestamp),
            patch("power_herald.admin.generator_keyboard", return_value=keyboard),
        ):
            await _generator_state_cmd(message, StateChangeType.ONLINE)

        set_state.assert_awaited_once_with(7, StateChangeType.ONLINE, maintenance_pause=False, timestamp=timestamp)
        build_message.assert_called_once_with(
            notification_session,
            source,
            StateChangeType.ONLINE,
            timestamp,
            False,
        )
        message.answer.assert_awaited_once_with("notification", reply_markup=keyboard)

    async def test_admin_can_switch_generator_mode(self):
        session = Mock()
        source = Mock()
        source.id = 7
        source.name = "Generator"
        source.generator.mode = GeneratorMode.ON_DEMAND
        source.generator.schedule = [
            {"start": "06:00", "end": "10:00", "generator": True},
        ]
        session.query.return_value.filter_by.return_value.first.return_value = source
        context = Mock()
        context.__enter__ = Mock(return_value=session)
        context.__exit__ = Mock(return_value=False)
        message = Mock()
        message.text = "/generator 7 mode scheduled"
        message.chat.id = 123
        message.answer = AsyncMock()
        with (
            patch("power_herald.admin.Session", return_value=context),
            patch("power_herald.admin.chat_is_admin", return_value=True),
            patch(
                "power_herald.admin.set_generator_mode",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "power_herald.admin.config.now",
                return_value=dt.datetime.now(dt.timezone.utc),
            ),
            patch("power_herald.admin._log_command"),
        ):
            await generator_cmd(message)

        self.assertIn("06:00 - 10:00 generator", message.answer.await_args.args[0])

    async def test_non_admin_cannot_switch_generator_mode(self):
        message = Mock()
        message.text = "/generator 7 mode scheduled"
        message.chat.id = 123
        message.answer = AsyncMock()
        with (
            patch("power_herald.admin.chat_is_admin", return_value=False),
            patch("power_herald.admin._log_command"),
            patch("power_herald.admin._log_command_warning"),
        ):
            await generator_cmd(message)

        message.answer.assert_awaited_once_with(
            get_message("admin.error.not_authorized")
        )


@mock_localization
class GeneratorTimedCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.now = dt.datetime(2026, 1, 2, 0, 30, tzinfo=ZoneInfo("Europe/Kyiv"))
        with self.sessions() as session:
            session.add_all([
                PowerSource(
                    id=7, name="Generator", type=PowerSourceType.MANUAL,
                    enabled=True, is_generator=True,
                    generator=GeneratorSource(work_duration_minutes=60, maintenance_duration_minutes=30),
                ),
                Chat(chat_id="123", source_id=7, enabled=True, is_private=True),
            ])
            session.commit()
        self.patches = [
            patch("power_herald.admin.Session", self.sessions),
            patch("power_herald.generator.Session", self.sessions),
            patch("power_herald.admin.config.now", return_value=self.now),
            patch("power_herald.generator.notify_state_change", new_callable=AsyncMock),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.engine.dispose()

    async def command(self, text, chat_type="private"):
        message = Mock()
        message.text = text
        message.chat.id = 123
        message.chat.type = chat_type
        message.answer = AsyncMock()
        await generator_cmd(message)
        return message

    async def test_timed_transitions_update_records_and_notifications(self):
        message = await self.command("/generator start 23:45")
        self.assertIn("00:00 - 06:00", message.answer.await_args.args[0])
        message = await self.command("/generator pause 00:15")
        self.assertIn("30m", message.answer.await_args.args[0])
        self.assertIn("06:00", message.answer.await_args.args[0])
        notify = self.patches[-1].target.notify_state_change
        self.assertEqual(notify.await_count, 2)
        notify.assert_awaited_with(
            7, StateChangeType.OFFLINE,
            dt.datetime(2026, 1, 2, 0, 15, tzinfo=self.now.tzinfo),
            maintenance_pause=True,
            scheduled=False,
        )
        with self.sessions() as session:
            changes = session.query(StateChange).order_by(StateChange.id).all()
            states = session.query(SourceState).order_by(SourceState.id).all()
            periods = session.query(Period).order_by(Period.id).all()
            self.assertEqual([x.timestamp for x in changes], [
                dt.datetime(2026, 1, 1, 23, 45), dt.datetime(2026, 1, 2, 0, 15),
            ])
            self.assertEqual([x.last_updated_at for x in states], [x.timestamp for x in changes])
            self.assertEqual(periods[0].finished_at, changes[1].timestamp)
            self.assertEqual(periods[1].started_at, changes[1].timestamp)

    async def test_stop_without_time_uses_now(self):
        await self.command("/generator start 00:00")
        message = await self.command("/generator stop")
        self.assertIn("30m", message.answer.await_args.args[0])
        with self.sessions() as session:
            self.assertEqual(
                session.query(StateChange).order_by(StateChange.id.desc()).first().timestamp,
                self.now.replace(tzinfo=None),
            )

    async def test_rejects_bad_input_and_time_before_last_transition(self):
        await self.command("/generator start 00:10")
        for text, expected in (
            ("/generator stop 00:05", "admin.error.generator_time_before_state"),
            ("/generator stop 24:00", "bot.usage.generator"),
            ("/generator stop 9:00", "bot.usage.generator"),
            ("/generator stop 00:20 extra", "bot.usage.generator"),
            ("/generator invalid 00:20", "bot.usage.generator"),
        ):
            with self.subTest(text=text):
                message = await self.command(text)
                message.answer.assert_awaited_once_with(get_message(expected))
        with self.sessions() as session:
            self.assertEqual(session.query(StateChange).count(), 1)

    async def test_group_cannot_control_generator(self):
        message = await self.command("/generator start 00:15", "group")
        message.answer.assert_awaited_once_with(get_message("admin.error.generator_private_only"))
        with self.sessions() as session:
            self.assertEqual(session.query(StateChange).count(), 0)

    async def test_manual_start_is_allowed_in_scheduled_mode(self):
        with self.sessions() as session:
            generator = session.get(GeneratorSource, 7)
            generator.mode = GeneratorMode.SCHEDULED
            generator.schedule = [
                {"start": "06:00", "end": "10:00", "generator": True},
            ]
            session.commit()

        message = await self.command("/generator start 00:15")

        self.assertIn("Generator started Generator", message.answer.await_args.args[0])

    def test_dst_ambiguous_time_is_rejected_and_nonexistent_time_uses_yesterday(self):
        zone = ZoneInfo("Europe/Kyiv")
        now = dt.datetime(2026, 10, 25, 3, 45, tzinfo=zone, fold=1)
        self.assertIsNone(_generator_time("03:30", now))
        now = now.replace(fold=0)
        self.assertIsNone(_generator_time("03:30", now))
        now = dt.datetime(2026, 3, 29, 4, 30, tzinfo=zone)
        result = _generator_time("03:30", now)
        self.assertEqual(result.date(), dt.date(2026, 3, 28))
