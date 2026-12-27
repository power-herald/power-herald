# src/notify.py
import logging
import asyncio
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy import create_engine
from power_herald.models import (
    Chat,
    GeneratorMode,
    GeneratorScheduleNotification,
    Outage,
    Period,
    PowerGroup,
    PowerSource,
    StateChangeType,
    Subscription,
    frame_generator_start,
    frame_generator_stop,
    next_generator_schedule_event,
)
import os
import datetime
from power_herald.config import get_config, round_datetime_to_interval
from power_herald.emergency import is_emergency
from power_herald.outage_data import day_outages
from power_herald.messages import (
    append_notification_timestamp,
    format_clock,
    generator_daily_schedule_message,
    generator_mode_change_message,
    generator_state_change_message,
    get_message,
    group_state_change_message,
    state_change_message,
)

config = get_config()
logger = logging.getLogger("notifier")

engine = create_engine(config.db_url, **config.db_engine_options)
Session = sessionmaker(bind=engine)
bot = Bot(token=config.bot_token)


def close_resources() -> None:
    engine.dispose()


def next_outage_message(
    session,
    source: PowerSource | None,
    state: StateChangeType,
    timestamp: datetime.datetime,
) -> str | None:
    if not config.notifications_track_next_scheduled_outage or (source and source.is_generator):
        return None
    if is_emergency():
        return None

    timestamp = timestamp.astimezone(config.timezone) if timestamp.tzinfo else timestamp.replace(tzinfo=config.timezone)
    outage = session.query(Outage).order_by(Outage.id.desc()).first()
    if outage is None or outage.message.get("emergency", False):
        return None
    next_state = StateChangeType.ONLINE if state == StateChangeType.OFFLINE else StateChangeType.OFFLINE
    for period in day_outages(outage.message, timestamp.date()):
        if period.get("status") != next_state.value:
            continue
        try:
            start_time = datetime.time.fromisoformat(period["start"])
        except (KeyError, TypeError, ValueError):
            continue
        start = datetime.datetime.combine(timestamp.date(), start_time, tzinfo=config.timezone)
        if start > timestamp:
            return get_message(f"notification.outage.next_{next_state.value}", start=format_clock(period["start"]))
    return None


def generator_notification_message(
    session,
    source: PowerSource,
    state: StateChangeType,
    timestamp: datetime.datetime,
    maintenance_pause: bool = False,
    scheduled: bool = False,
) -> str:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=config.timezone)
    else:
        timestamp = timestamp.astimezone(config.timezone)
    maintenance_window = None
    next_working_window = None
    maintenance_duration = None
    next_scheduled_event = None
    if source.generator is not None:
        generator_mode = source.generator.mode
        if not isinstance(generator_mode, GeneratorMode):
            generator_mode = GeneratorMode.ON_DEMAND
        if generator_mode == GeneratorMode.SCHEDULED:
            event = next_generator_schedule_event(
                source.generator.schedule,
                timestamp,
                source.generator.running_start,
                source.generator.running_end,
            )
            if event is not None:
                generator_on, event_at = event
                next_scheduled_event = (
                    generator_on,
                    format_clock(event_at.strftime("%H:%M")),
                )
        elif state == StateChangeType.ONLINE:
            maint_start = round_datetime_to_interval(
                timestamp + datetime.timedelta(minutes=source.generator.work_duration_minutes),
                config.generator_rounding,
            )
            maint_start = frame_generator_stop(
                timestamp,
                maint_start,
                source.generator.running_start,
                source.generator.running_end,
            )
            maint_end = round_datetime_to_interval(
                timestamp + datetime.timedelta(
                    minutes=source.generator.work_duration_minutes
                    + source.generator.maintenance_duration_minutes
                ),
                config.generator_rounding,
            )
            maint_end = frame_generator_start(
                maint_end,
                source.generator.running_start,
                source.generator.running_end,
            )
            maint_end = max(maint_end, maint_start)
            maintenance_window = (maint_start.strftime("%H:%M"), maint_end.strftime("%H:%M"))
        elif (
            state == StateChangeType.OFFLINE
            and maintenance_pause
        ):
            maintenance_duration = datetime.timedelta(
                minutes=source.generator.maintenance_duration_minutes
            )
            work_start = round_datetime_to_interval(
                timestamp + maintenance_duration,
                config.generator_rounding,
            )
            work_start = frame_generator_start(
                work_start,
                source.generator.running_start,
                source.generator.running_end,
            )
            next_working_window = work_start.strftime("%H:%M")

    period = session.query(Period).filter(
        Period.source_id == source.id,
        Period.finished_at.isnot(None),
        Period.is_fake.is_(False),
    ).order_by(Period.started_at.desc()).first()
    duration = period.finished_at - period.started_at if period and period.finished_at else None
    return generator_state_change_message(
        source.name,
        source.description,
        state.value,
        duration,
        maintenance_window,
        next_working_window,
        maintenance_duration,
        event_time=format_clock(timestamp.strftime("%H:%M")),
        next_scheduled_event=next_scheduled_event,
    )


def related_generator_chats(session, source_id: int) -> dict[int, Chat]:
    chats = {
        chat.id: chat
        for chat in session.query(Chat).filter_by(
            source_id=source_id, enabled=True, is_private=True
        ).all()
    }
    subscriptions = session.query(Subscription).filter_by(
        source_id=source_id, enabled=True
    ).all()
    for subscription in subscriptions:
        chat = session.query(Chat).filter_by(
            id=subscription.chat_id, enabled=True
        ).first()
        if chat is not None:
            chats[chat.id] = chat
    return chats


async def notify_generator_mode_change(source_id: int, timestamp: datetime.datetime) -> bool:
    session = Session()
    try:
        source = session.get(PowerSource, source_id)
        if source is None or source.generator is None:
            return False
        chats = related_generator_chats(session, source.id)
        if not chats:
            logger.warning("Generator %s mode changed but no related chats were found", source.name)
        message = append_notification_timestamp(
            generator_mode_change_message(
                source.name,
                source.generator.mode,
                source.generator.schedule,
            ),
            timestamp,
            markdown_v2=True,
            timezone=config.timezone,
        )
        delivered = False
        for chat in chats.values():
            try:
                await bot.send_message(
                    chat.chat_id,
                    message,
                    message_thread_id=chat.thread_id,
                    parse_mode="MarkdownV2",
                )
            except TelegramAPIError:
                logger.exception(
                    "Failed to notify chat %s about generator %s mode change",
                    chat.chat_id,
                    source.name,
                )
                continue
            delivered = True
            logger.info(
                "Notified chat %s about generator %s mode change",
                chat.chat_id,
                source.name,
            )
        return delivered
    finally:
        session.close()


async def notify_generator_daily_schedule(
    source_id: int,
    timestamp: datetime.datetime,
) -> bool:
    session = Session()
    try:
        source = session.get(PowerSource, source_id)
        if (
            source is None
            or source.generator is None
            or source.generator.mode != GeneratorMode.SCHEDULED
        ):
            return False
        local_timestamp = (
            timestamp.replace(tzinfo=config.timezone)
            if timestamp.tzinfo is None or timestamp.utcoffset() is None
            else timestamp.astimezone(config.timezone)
        )
        scheduled_for = local_timestamp.date()
        chats = related_generator_chats(session, source.id)
        message = append_notification_timestamp(
            generator_daily_schedule_message(
                source.name,
                source.generator.schedule,
            ),
            timestamp,
            markdown_v2=True,
            timezone=config.timezone,
        )
        delivered = False
        for chat in chats.values():
            notification = session.query(GeneratorScheduleNotification).filter_by(
                source_id=source.id,
                chat_id=chat.id,
                scheduled_for=scheduled_for,
            ).first()
            if notification is not None:
                continue
            try:
                await bot.send_message(
                    chat.chat_id,
                    message,
                    message_thread_id=chat.thread_id,
                    parse_mode="MarkdownV2",
                )
            except TelegramAPIError:
                logger.exception(
                    "Failed to send daily generator schedule for %s to chat %s",
                    source.name,
                    chat.chat_id,
                )
                continue
            session.add(GeneratorScheduleNotification(
                source_id=source.id,
                chat_id=chat.id,
                scheduled_for=scheduled_for,
            ))
            session.commit()
            delivered = True
        return delivered
    finally:
        session.close()


async def notify_state_change(
    source_id: int,
    state: StateChangeType,
    timestamp: datetime.datetime,
    maintenance_pause: bool = False,
    scheduled: bool = False,
):
    session = Session()
    try:
        source = session.query(PowerSource).get(source_id)
        if source is None:
            return
        subs = session.query(Subscription).filter_by(source_id=source.id, enabled=True).all()
        generator_message = (
            generator_notification_message(
                session,
                source,
                state,
                timestamp,
                maintenance_pause,
                scheduled,
            )
            if source.is_generator
            else None
        )

        for sub in subs:
            chat = session.query(Chat).filter_by(enabled=True, id=sub.chat_id).first()
            if chat is None or chat.chat_id in config.admin_chat_ids:
                continue
            if not source.is_generator:
                period = session.query(Period).filter(
                    Period.source_id == source.id,
                    Period.finished_at.isnot(None),
                ).order_by(Period.id.desc()).first()
                duration = period.finished_at - period.started_at if period and period.finished_at else None
                msg = state_change_message(
                    source.name,
                    source.description,
                    state.value,
                    duration,
                    fake=period.is_fake if period else False,
                )
            else:
                msg = generator_message
            outage_message = next_outage_message(session, source, state, timestamp)
            if outage_message:
                msg = f"{msg}\n{outage_message}"
            msg = append_notification_timestamp(
                msg, timestamp, markdown_v2=True, timezone=config.timezone
            )
            await bot.send_message(
                chat.chat_id,
                msg,
                message_thread_id=chat.thread_id,
                parse_mode="MarkdownV2",
            )
            logger.warning("Notified %s: %s", chat.title or chat.chat_id, msg.replace("\n", "↵"))
    finally:
        session.close()


async def notify_group_state_change(
    group_id: int,
    state: StateChangeType,
    timestamp: datetime.datetime,
    source_ids: list[int],
):
    session = Session()
    try:
        group = session.query(PowerGroup).get(group_id)
        if group is None:
            return
        sources = {source.id: source for source in group.sources if source.id in source_ids}
        durations = []
        for source in sources.values():
            period = session.query(Period).filter(
                Period.source_id == source.id,
                Period.finished_at.isnot(None),
                Period.is_fake.is_(False),
            ).order_by(Period.started_at.desc()).first()
            durations.append((source.name, period.finished_at - period.started_at if period and period.finished_at else None))

        subscriptions = session.query(Subscription).filter(
            Subscription.source_id.in_(sources), Subscription.enabled == True
        ).all()
        chats = {}
        for subscription in subscriptions:
            chat = session.query(Chat).get(subscription.chat_id)
            if chat and chat.enabled:
                chats[chat.id] = chat

        message = group_state_change_message(group.name, group.description, state.value, durations)
        outage_message = next_outage_message(session, None, state, timestamp)
        if outage_message:
            message = f"{message}\n{outage_message}"
        message = append_notification_timestamp(
            message, timestamp, markdown_v2=True, timezone=config.timezone
        )
        for chat in chats.values():
            await bot.send_message(
                chat.chat_id,
                message,
                message_thread_id=chat.thread_id,
                parse_mode="MarkdownV2",
            )
            logger.warning("Notified %s: %s", chat.title or chat.chat_id, message.replace("\n", "↵"))
    finally:
        session.close()

# Example usage: asyncio.run(notify_state_change(source_id, state, timestamp))
