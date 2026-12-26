# src/admin.py
import datetime
import logging
import re

from aiogram import Router, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from sqlalchemy.orm import sessionmaker
from sqlalchemy import create_engine
from power_herald.models import (
    Chat,
    GeneratorMode,
    PowerSource,
    MaintenanceMode,
    Subscription,
    PowerSourceType,
    StateChangeType,
)
from power_herald.config import get_config
from power_herald.messages import bot_greeting, generator_mode_change_message, get_message
from power_herald.generator import set_generator_mode, set_generator_state
from power_herald.notify import generator_notification_message
from power_herald.state_store import latest_change, latest_state

config = get_config()
engine = create_engine(config.db_url, **config.db_engine_options)
Session = sessionmaker(bind=engine)

router = Router()
logger = logging.getLogger("admin")


def _log_command(message: types.Message, command: str) -> None:
    user = message.from_user
    chat = message.chat
    logger.info(
        "Command %s executed by user_id=%s username=%s first_name=%s last_name=%s "
        "in chat_id=%s chat_type=%s chat_title=%s chat_username=%s thread_id=%s",
        command,
        user.id if user else None,
        user.username if user else None,
        user.first_name if user else None,
        user.last_name if user else None,
        chat.id,
        chat.type,
        chat.title,
        chat.username,
        message.message_thread_id,
    )


def _log_command_warning(message: types.Message, command: str, reason: str) -> None:
    user = message.from_user
    chat = message.chat
    logger.warning(
        "Command %s rejected or failed for user_id=%s username=%s first_name=%s "
        "last_name=%s in chat_id=%s chat_type=%s chat_title=%s chat_username=%s: %s",
        command,
        user.id if user else None,
        user.username if user else None,
        user.first_name if user else None,
        user.last_name if user else None,
        chat.id,
        chat.type,
        chat.title,
        chat.username,
        reason,
    )


def chat_is_enabled(chat_id: int) -> bool:
    session = Session()
    try:
        return session.query(Chat).filter_by(chat_id=str(chat_id), enabled=True).first() is not None
    finally:
        session.close()


def chat_is_admin(chat_id: int) -> bool:
    return str(chat_id) in config.admin_chat_ids


def _activation_requested_message(chat: Chat) -> str:
    source = chat.source
    if source is None:
        return get_message(
            "admin.activation_requested_without_source",
            title=chat.title,
            chat_id=chat.id,
        )
    return get_message(
        "admin.activation_requested",
        title=chat.title,
        chat_id=chat.id,
        source_id=chat.source_id,
        source_name=source.name,
    )


def generator_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=get_message("generator.start_button"))],
            [KeyboardButton(text=get_message("generator.pause_button"))],
            [KeyboardButton(text=get_message("generator.stop_button"))],
        ],
        resize_keyboard=True,
    )

@router.message(Command("activate"))
async def activate_cmd(message: types.Message):
    _log_command(message, "/activate")
    if chat_is_enabled(message.chat.id) and message.chat.type == "private":
        _log_command_warning(message, "/activate", "chat already activated")
        await message.answer(
            get_message("admin.error.chat_already_activated"),
            reply_markup=generator_keyboard(),
        )
        return
    if chat_is_enabled(message.chat.id) and message.chat.type != "private":
        _log_command_warning(message, "/activate", "chat already activated")
        await message.answer(get_message("admin.error.chat_already_activated"))
        return
    source_id = None
    if message.chat.type == "private":
        args = message.text.split()
        if len(args) < 2:
            _log_command_warning(message, "/activate", "missing source ID")
            await message.answer(get_message("bot.usage.activate"))
            return
        try:
            source_id = int(args[1])
        except ValueError:
            _log_command_warning(message, "/activate", "invalid source ID")
            await message.answer(get_message("admin.error.generator_not_found"))
            return
        with Session() as validation_session:
            source = validation_session.query(PowerSource).filter_by(
                id=source_id, type=PowerSourceType.MANUAL, enabled=True
            ).first()
        if source is None:
            _log_command_warning(message, "/activate", "generator source not found or disabled")
            await message.answer(get_message("admin.error.generator_not_found"))
            return
    session = Session()
    chat_id = str(message.chat.id)
    chat = session.query(Chat).filter_by(chat_id=chat_id).first()
    if not chat:
        chat = Chat(
            chat_id=chat_id,
            title=message.chat.title or "",
            thread_id=message.message_thread_id,
            is_private=message.chat.type == "private",
            enabled=False,
            source_id=source_id,
        )
        session.add(chat)
    else:
        chat.title = message.chat.title or ""
        chat.thread_id = message.message_thread_id
        chat.is_private = message.chat.type == "private"
        chat.source_id = source_id
    session.commit()
    # Notify admin
    for admin_id in config.admin_chat_ids:
        activation_message = _activation_requested_message(chat)
        await message.bot.send_message(admin_id, activation_message)
    response_message = get_message("admin.activation_request_sent")
    await message.answer(response_message)
    session.close()

@router.message(Command("approve"))
async def approve_cmd(message: types.Message):
    _log_command(message, "/approve")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/approve", "not authorized")
        response_message = get_message("admin.error.not_authorized")
        await message.answer(response_message)
        return
    args = message.text.split()
    if len(args) < 2:
        _log_command_warning(message, "/approve", "missing chat ID")
        response_message = get_message("bot.usage.approve")
        await message.answer(response_message)
        return
    chat_id = args[1]
    session = Session()
    chat = session.query(Chat).filter_by(id=chat_id).first()
    if chat:
        chat.enabled = True
        session.commit()
        response_message = get_message("admin.chat_activated", title=chat.title, chat_id=chat.id)
        await message.answer(response_message)
        activation_message = get_message("admin.chat_activated_for_user")
        await message.bot.send_message(
            chat.chat_id,
            activation_message,
            message_thread_id=chat.thread_id,
            reply_markup=generator_keyboard() if chat.is_private else None,
        )
    else:
        _log_command_warning(message, "/approve", "chat not found")
        response_message = get_message("admin.error.chat_not_found")
        await message.answer(response_message)
    session.close()


@router.message(Command("subscribe"))
async def subscribe_cmd(message: types.Message):
    _log_command(message, "/subscribe")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/subscribe", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return
    args = message.text.split()
    if len(args) < 3:
        _log_command_warning(message, "/subscribe", "missing chat ID or source ID")
        await message.answer(get_message("bot.usage.subscribe"))
        return

    chat_id, source_id_text = args[1:3]
    try:
        source_id = int(source_id_text)
    except ValueError:
        _log_command_warning(message, "/subscribe", "invalid source ID")
        await message.answer(get_message("admin.error.source_not_found"))
        return

    session = Session()
    chat = session.query(Chat).filter_by(id=chat_id).first()
    source = session.query(PowerSource).filter_by(id=source_id, enabled=True).first()
    if not chat:
        _log_command_warning(message, "/subscribe", "chat not found")
        await message.answer(get_message("admin.error.chat_not_found"))
    elif not source:
        _log_command_warning(message, "/subscribe", "source not found or disabled")
        await message.answer(get_message("admin.error.source_not_found"))
    else:
        subscription = session.query(Subscription).filter_by(
            chat_id=chat.id, source_id=source.id
        ).first()
        if subscription:
            subscription.enabled = True
        else:
            session.add(Subscription(chat_id=chat.id, source_id=source.id))
        session.commit()
        await message.answer(
            get_message("admin.subscription_added", chat_id=chat.id, title=chat.title, source_id=source.id, source_name=source.name)
        )
    session.close()


@router.message(Command("sources"))
async def sources_cmd(message: types.Message):
    _log_command(message, "/sources")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/sources", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return
    session = Session()
    sources = session.query(PowerSource).order_by(PowerSource.id).all()
    session.close()
    if not sources:
        _log_command_warning(message, "/sources", "no sources found")
        await message.answer(get_message("admin.error.no_sources"))
        return
    lines = [
        get_message(
            "admin.source_list_item",
            source_id=source.id,
            source_name=source.name,
            source_type=source.type.value,
            status="enabled" if source.enabled else "disabled",
        )
        for source in sources
    ]
    await message.answer("\n".join(lines))


@router.message(Command("chats"))
async def chats_cmd(message: types.Message):
    _log_command(message, "/chats")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/chats", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return
    session = Session()
    chats = session.query(Chat).order_by(Chat.id).all()
    session.close()
    if not chats:
        _log_command_warning(message, "/chats", "no chats found")
        await message.answer(get_message("admin.error.no_chats"))
        return
    lines = [
        get_message(
            "admin.chat_list_item",
            chat_id=chat.id,
            title=chat.title or "",
            status="enabled" if chat.enabled else "disabled",
        )
        for chat in chats
    ]
    await message.answer("\n".join(lines))

@router.message(Command("maintenance"))
async def maintenance_cmd(message: types.Message):
    _log_command(message, "/maintenance")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/maintenance", "not authorized")
        response_message = get_message("admin.error.not_authorized")
        await message.answer(response_message)
        return
    # Example: /maintenance <source_id> <on|off> [comment]
    args = message.text.split()
    if len(args) < 3:
        _log_command_warning(message, "/maintenance", "missing source ID or state")
        response_message = get_message("bot.usage.maintenance")
        await message.answer(response_message)
        return
    try:
        source_id = None if args[1] == "global" else int(args[1])
    except ValueError:
        _log_command_warning(message, "/maintenance", "invalid source ID")
        await message.answer(get_message("bot.usage.maintenance"))
        return
    enabled = args[2] == "on"
    comment = " ".join(args[3:]) if len(args) > 3 else None
    from power_herald.maintenance import set_maintenance
    set_maintenance(enabled, source_id, comment)
    response_message = get_message(
        "admin.maintenance_status",
        status="enabled" if enabled else "disabled",
        scope="global" if source_id is None else source_id,
    )
    await message.answer(response_message)


@router.message(Command("emergency"))
async def emergency_cmd(message: types.Message):
    _log_command(message, "/emergency")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/emergency", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return
    args = message.text.split()
    if len(args) < 2 or args[1] not in ("on", "off"):
        _log_command_warning(message, "/emergency", "missing state")
        await message.answer(get_message("bot.usage.emergency"))
        return
    enabled = args[1] == "on"
    comment = " ".join(args[2:]) if len(args) > 2 else None
    from power_herald.emergency import broadcast_emergency, set_emergency
    changed = set_emergency(enabled, comment)
    await message.answer(get_message(
        "admin.emergency_status",
        status="enabled" if enabled else "disabled",
    ))
    if changed:
        await broadcast_emergency(message.bot, enabled, comment)


@router.message(Command("publish_schedule"))
async def publish_schedule_cmd(message: types.Message):
    _log_command(message, "/publish_schedule")
    if str(message.chat.id) not in config.admin_chat_ids:
        _log_command_warning(message, "/publish_schedule", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return

    from power_herald.schedule import update_once

    try:
        await update_once(force=True)
    except Exception:
        logger.exception("Manual outage schedule update failed")
        _log_command_warning(message, "/publish_schedule", "schedule update failed")
        await message.answer(get_message("admin.error.schedule_update_failed"))
        return

    await message.answer(get_message("admin.schedule_update_completed"))


@router.message(Command("generator"))
async def generator_cmd(message: types.Message):
    _log_command(message, "/generator")
    args = message.text.split()
    if len(args) >= 3 and args[2] == "mode":
        if not chat_is_admin(message.chat.id):
            _log_command_warning(message, "/generator mode", "not authorized")
            await message.answer(get_message("admin.error.not_authorized"))
            return
        if len(args) != 4 or args[3] not in ("scheduled", "on-demand"):
            _log_command_warning(message, "/generator mode", "invalid generator mode command")
            await message.answer(get_message("bot.usage.generator"))
            return
        try:
            source_id = int(args[1])
        except ValueError:
            _log_command_warning(message, "/generator mode", "invalid source ID")
            await message.answer(get_message("admin.error.generator_not_found"))
            return
        mode = (
            GeneratorMode.SCHEDULED
            if args[3] == "scheduled"
            else GeneratorMode.ON_DEMAND
        )
        await _generator_mode_cmd(message, source_id, mode)
        return
    if not chat_is_enabled(message.chat.id):
        _log_command_warning(message, "/generator", "not authorized")
        await message.answer(get_message("admin.error.not_authorized"))
        return
    if message.chat.type != "private":
        _log_command_warning(message, "/generator", "generator is private-chat only")
        await message.answer(get_message("admin.error.generator_private_only"))
        return
    if len(args) > 1:
        if len(args) > 3 or args[1] not in ("start", "pause", "stop"):
            _log_command_warning(message, "/generator", "invalid generator command")
            await message.answer(get_message("bot.usage.generator"))
            return
        timestamp = None
        if len(args) == 3:
            timestamp = _generator_time(args[2], config.now())
            if timestamp is None:
                _log_command_warning(message, "/generator", "invalid generator time")
                await message.answer(get_message("bot.usage.generator"))
                return
        await _generator_state_cmd(
            message,
            StateChangeType.ONLINE if args[1] == "start" else StateChangeType.OFFLINE,
            maintenance_pause=args[1] == "pause",
            timestamp=timestamp,
        )
        return
    session = Session()
    chat = session.query(Chat).filter_by(chat_id=str(message.chat.id), enabled=True).first()
    source = session.query(PowerSource).filter_by(
        id=chat.source_id if chat else None,
        type=PowerSourceType.MANUAL,
        enabled=True,
    ).first()
    current_state = latest_state(session, source.id, stable_only=True) if source else None
    session.close()
    if not source:
        _log_command_warning(message, "/generator", "generator source not found or disabled")
        await message.answer(get_message("admin.error.generator_not_found"))
        return
    await message.answer(
        get_message(
            "admin.generator_status",
            source_name=source.name,
            status=current_state.state.value if current_state else "unknown",
        ),
        reply_markup=generator_keyboard(),
    )


def _generator_time(value: str, now: datetime.datetime) -> datetime.datetime | None:
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        return None
    try:
        clock = datetime.time.fromisoformat(value)
    except ValueError:
        return None
    timezone = config.timezone
    now_utc = now.astimezone(datetime.timezone.utc)
    local_now = now.astimezone(timezone)
    candidates = []
    for days_ago in (0, 1):
        date = local_now.date() - datetime.timedelta(days=days_ago)
        for fold in (0, 1):
            candidate = datetime.datetime.combine(date, clock, tzinfo=timezone).replace(fold=fold)
            utc = candidate.astimezone(datetime.timezone.utc)
            if utc <= now_utc and utc.astimezone(timezone).replace(tzinfo=None) == candidate.replace(tzinfo=None):
                candidates.append((utc, candidate))
    if not candidates:
        return None
    candidate = max(candidates, key=lambda item: item[0])[1]
    alternate = candidate.replace(fold=1 - candidate.fold)
    if alternate.utcoffset() != candidate.utcoffset():
        return None
    return candidate


async def _generator_state_cmd(
    message: types.Message,
    state: StateChangeType,
    maintenance_pause: bool = False,
    timestamp: datetime.datetime | None = None,
):
    if maintenance_pause:
        command = "/generator pause"
    elif state == StateChangeType.ONLINE:
        command = "/generator start"
    else:
        command = "/generator stop"
    session = Session()
    chat = session.query(Chat).filter_by(chat_id=str(message.chat.id), enabled=True).first()
    source = session.query(PowerSource).filter_by(
        id=chat.source_id if chat else None,
        type=PowerSourceType.MANUAL,
        enabled=True,
    ).first()
    if not chat or not source:
        session.close()
        _log_command_warning(message, command, "not authorized or generator source unavailable")
        response_message = get_message("admin.error.not_authorized") if not chat else get_message("admin.error.generator_not_found")
        await message.answer(response_message)
        return
    if timestamp is not None:
        previous_state = latest_state(session, source.id, stable_only=True)
        previous_change = latest_change(session, source.id, stable_only=True)
        previous_times = [
            value for value in (
                previous_state.last_updated_at if previous_state else None,
                previous_change.timestamp if previous_change else None,
            ) if value is not None
        ]
        timestamp_utc = timestamp.astimezone(datetime.timezone.utc)
        for previous in previous_times:
            if previous.tzinfo is None or previous.utcoffset() is None:
                previous = previous.replace(tzinfo=config.timezone)
            if (
                timestamp_utc < previous.astimezone(datetime.timezone.utc)
                or timestamp.astimezone(config.timezone).replace(tzinfo=None)
                < previous.astimezone(config.timezone).replace(tzinfo=None)
            ):
                session.close()
                _log_command_warning(message, command, "time precedes latest generator state")
                await message.answer(get_message("admin.error.generator_time_before_state"))
                return
    session.close()
    timestamp = timestamp if timestamp is not None else config.now()
    changed = await set_generator_state(
        source.id,
        state,
        maintenance_pause=maintenance_pause,
        timestamp=timestamp,
    )
    if changed:
        with Session() as session:
            source = session.query(PowerSource).filter_by(id=source.id).first()
            if source is None:
                logger.error("Generator source %s disappeared after its state changed", chat.source_id)
                await message.answer(get_message("admin.error.generator_not_found"))
                return
            status = generator_notification_message(
                session,
                source,
                state,
                timestamp,
                maintenance_pause,
            )
    else:
        status = get_message(
            "generator.already_in_state",
            source_name=source.name,
            state=state.value,
        )
    await message.answer(status, reply_markup=generator_keyboard())


async def _generator_mode_cmd(
    message: types.Message,
    source_id: int,
    mode: GeneratorMode,
) -> None:
    with Session() as session:
        source = session.query(PowerSource).filter_by(
            id=source_id,
            type=PowerSourceType.MANUAL,
            enabled=True,
            is_generator=True,
        ).first()
        if source is None or source.generator is None:
            _log_command_warning(message, "/generator mode", "generator source not found")
            await message.answer(get_message("admin.error.generator_not_found"))
            return
        source_name = source.name
        current_mode = source.generator.mode
        schedule = source.generator.schedule
    timestamp = config.now()
    if current_mode == mode:
        await message.answer(get_message(
            "generator.already_in_mode",
            source_name=source_name,
            mode=get_message(f"generator.mode_name.{mode.name.lower()}"),
        ))
        return
    changed = await set_generator_mode(source_id, mode, timestamp)
    if not changed:
        await message.answer(get_message("admin.error.generator_not_found"))
        return
    await message.answer(generator_mode_change_message(source_name, mode, schedule))


@router.message(F.text == get_message("generator.start_button"))
async def start_generator_cmd(message: types.Message):
    _log_command(message, "/generator start")
    await _generator_state_cmd(message, StateChangeType.ONLINE)


@router.message(F.text == get_message("generator.pause_button"))
async def pause_generator_cmd(message: types.Message):
    _log_command(message, "/generator pause")
    await _generator_state_cmd(message, StateChangeType.OFFLINE, maintenance_pause=True)


@router.message(F.text == get_message("generator.stop_button"))
async def stop_generator_cmd(message: types.Message):
    _log_command(message, "/generator stop")
    await _generator_state_cmd(message, StateChangeType.OFFLINE)
