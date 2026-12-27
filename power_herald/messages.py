import datetime
import os
from pathlib import Path
from typing import Any
import yaml

from power_herald.config import get_config
from power_herald.models import GeneratorMode, validate_generator_schedule
from power_herald.outage_data import day_outages, is_unspecified

def _load_locale() -> dict[str, Any]:
    locale_path = Path(get_config().locale_file)
    with locale_path.open("r", encoding="utf-8") as locale_file:
        return yaml.safe_load(locale_file) or {}


_locale = _load_locale()


def _escape_markdown_v2(value: str) -> str:
    return value.replace("\\", "\\\\").translate(
        # Escape all Markdown V2 special characters except the bold marker.
        str.maketrans({character: f"\\{character}" for character in "_[]()~`>#+-=|{}.!"})
    )


def _escape_markdown_v2_code(value: str) -> str:
    return value.replace("\\", "\\\\").replace("`", "\\`")


def _is_outdated(date: str, end: str, as_of: datetime.datetime) -> bool:
    try:
        period_end = datetime.datetime.fromisoformat(f"{date}T{end}")
    except ValueError:
        return False
    return period_end <= as_of.replace(tzinfo=None)


def _locale_value(key: str) -> Any:
    value: Any = _locale
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            raise KeyError(f"Message not found: {key}")
        value = value[part]
    return value


def create_message(key: str, **parts: Any) -> str:
    """Create a complete localized message from a locale key and its pieces."""
    value = _locale_value(key)
    if not isinstance(value, str):
        raise TypeError(f"Message is not a string: {key}")
    return value.format(**parts)


get_message = create_message


def format_date(value: datetime.date | str) -> str:
    if isinstance(value, str):
        value = datetime.date.fromisoformat(value)
    return create_message("date", day=f"{value.day:02d}", month=f"{value.month:02d}", year=value.year)


def format_clock(value: str) -> str:
    hours, minutes = value.split(":")[:2]
    return create_message("time", hours=f"{int(hours):02d}", minutes=f"{int(minutes):02d}")


def format_timestamp(
    value: datetime.datetime,
    timezone: datetime.tzinfo | None = None,
) -> str:
    timezone = timezone or get_config().timezone
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone)
    else:
        value = value.astimezone(timezone)
    return create_message(
        "notification.timestamp",
        time=format_clock(value.strftime("%H:%M")),
        date=format_date(value.date()),
    )


def append_notification_timestamp(
    message: str,
    timestamp: datetime.datetime,
    *,
    markdown_v2: bool = False,
    message_escaped: bool = False,
    timezone: datetime.tzinfo | None = None,
) -> str:
    suffix = format_timestamp(timestamp, timezone)
    if markdown_v2:
        if not message_escaped:
            message = _escape_markdown_v2(message)
        suffix = _escape_markdown_v2(suffix)
    return f"{message}\n\n_{suffix}_"


def _clock_delta(start: str, end: str) -> datetime.timedelta:
    def minutes(value: str) -> int:
        hours, mins = value.split(":")[:2]
        return int(hours) * 60 + int(mins)

    return datetime.timedelta(minutes=minutes(end) - minutes(start))


def format_duration(value: datetime.timedelta, style: str = "long") -> str:
    total_minutes = int(value.total_seconds() // 60)
    days = 0
    if value >= datetime.timedelta(days=1):
        days, total_minutes = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(total_minutes, 60)
    if style == "short":
        parts = []
        if days:
            parts.append(create_message("duration.short.days", days=days))
        parts.append(create_message(
            "duration.short.clock",
            hours=f"{hours:02d}",
            minutes=f"{minutes:02d}",
        ))
        return "".join(parts)

    parts = [
        create_message(f"duration.long.{name}", **{name: amount})
        for name, amount in (("days", days), ("hours", hours), ("minutes", minutes))
        if amount
    ]
    if not parts:
        parts.append(create_message("duration.long.minutes", minutes=0))
    return " ".join(parts)


def bot_greeting(chat_id: int, thread_id: int | None) -> str:
    return get_message("bot.greeting", chat_id=chat_id, thread_id=thread_id)


def state_change_message(
    source_name: str,
    source_description: str | None,
    state: str,
    duration: datetime.timedelta | None = None,
    timestamp: datetime.datetime | None = None,
    fake: bool = False,
) -> str:
    state_key = state.lower()
    message_key = f"notification.source.{state_key}"
    parts = [get_message(message_key, source_name=source_name, state=state.upper(), source_description=source_description or "")]
    if duration:
        duration_key = f"notification.source.{state_key}_{'fake' if fake else 'duration'}"
        parts.append(get_message(duration_key, duration=format_duration(duration)))
    message = "\n".join(parts)
    return append_notification_timestamp(message, timestamp, markdown_v2=True) if timestamp else message


def generator_state_change_message(
    source_name: str,
    source_description: str | None,
    state: str,
    duration: datetime.timedelta | None = None,
    maintenance_window: tuple[str, str] | None = None,
    next_working_window: str | None = None,
    maintenance_duration: datetime.timedelta | None = None,
    timestamp: datetime.datetime | None = None,
    event_time: str = "",
    next_scheduled_event: tuple[bool, str] | None = None,
) -> str:
    state_key = state.lower()
    message_state_key = "paused" if maintenance_duration is not None else state_key
    message_key = f"notification.generator.{message_state_key}"
    parts = [get_message(
        message_key,
        source_name=source_name,
        state=state.upper(),
        source_description=source_description or "",
        time=event_time,
    )]
    if duration and state_key == "offline":
        duration_key = f"notification.generator.{state_key}_duration"
        parts.append(get_message(duration_key, duration=format_duration(duration)))
    if maintenance_duration is not None:
        parts.append(get_message(
            "notification.generator.maintenance_duration",
            duration=format_duration(maintenance_duration),
        ))
    if maintenance_window:
        parts.append(get_message(
            "notification.generator.maintenance_window",
            start=format_clock(maintenance_window[0]),
            end=format_clock(maintenance_window[1]),
        ))
    if next_working_window:
        parts.append(get_message("notification.generator.next_working_window", start=format_clock(next_working_window)))
    if next_scheduled_event:
        generator_on, start = next_scheduled_event
        event_key = "next_online" if generator_on else "next_offline"
        parts.append(get_message(
            f"notification.generator.{event_key}",
            source_name=source_name,
            time=start,
        ))
    message = "\n".join(parts)
    return append_notification_timestamp(message, timestamp, markdown_v2=True) if timestamp else message


def generator_mode_change_message(
    source_name: str,
    mode: GeneratorMode,
    schedule: list[dict[str, Any]] | None,
) -> str:
    parts = [
        get_message(
            f"generator.mode_changed.{mode.name.lower()}",
            source_name=source_name,
        )
    ]
    if mode == GeneratorMode.SCHEDULED:
        for window in validate_generator_schedule(schedule):
            key = "generator.schedule_window_generator" if window["generator"] else "generator.schedule_window_light"
            parts.append(get_message(
                key,
                start=format_clock(window["start"]),
                end=format_clock(window["end"]),
            ))
    return "\n".join(parts)

def generator_daily_schedule_message(
    source_name: str,
    schedule: list[dict[str, Any]] | None,
) -> str:
    parts = [get_message("generator.daily_schedule", source_name=source_name)]
    for window in validate_generator_schedule(schedule):
        key = "generator.schedule_window_generator" if window["generator"] else "generator.schedule_window_light"
        parts.append(get_message(
            key,
            start=format_clock(window["start"]),
            end=format_clock(window["end"]),
        ))
    return "\n".join(parts)


def group_state_change_message(
    group_name: str,
    group_description: str | None,
    state: str,
    source_durations: list[tuple[str, datetime.timedelta | None]],
    timestamp: datetime.datetime | None = None,
) -> str:
    state_key = state.lower()
    message_key = f"notification.group.{state_key}"
    parts = [get_message(message_key, group_name=group_name, state=state.upper(), group_description=group_description or "")]
    durations = [duration for _, duration in source_durations]
    minute = datetime.timedelta(minutes=1)
    common_duration_minutes = durations[0] // minute if durations and durations[0] is not None else None
    if (
        len(durations) > 1
        and common_duration_minutes is not None
        and all(duration is not None and duration // minute == common_duration_minutes for duration in durations)
    ):
        message_key = f"notification.group.{state_key}_duration"
        parts.append(get_message(
            message_key,
            duration=format_duration(datetime.timedelta(minutes=common_duration_minutes)),
        ))
        message = "\n".join(parts)
        return append_notification_timestamp(message, timestamp, markdown_v2=True) if timestamp else message

    for source_name, duration in source_durations:
        if duration:
            message_key = f"notification.group.source_{state_key}_duration"
            parts.append(get_message(message_key, source_name=source_name, duration=format_duration(duration)))
        else:
            message_key = f"notification.group.{state_key}_source"
            parts.append(get_message(message_key, source_name=source_name))
    message = "\n".join(parts)
    return append_notification_timestamp(message, timestamp, markdown_v2=True) if timestamp else message


def schedule_message(
    date: str,
    outages: list[dict],
    name: str,
    today: bool = True,
    as_of: datetime.datetime | None = None,
    updated: bool = False,
    unspecified: bool = False,
) -> str:
    title_key = "schedule.outages_today_updated" if today and updated else None
    title_key = title_key or ("schedule.outages_today" if today else "schedule.outages_tomorrow")
    empty_key = "schedule.no_outages_today" if today else "schedule.no_outages_tomorrow"
    as_of = as_of or get_config().now()
    if not outages and unspecified:
        key = "schedule.unspecified_today" if today else "schedule.unspecified_tomorrow"
        message = _escape_markdown_v2(get_message(key, date=format_date(date), name=name))
        return append_notification_timestamp(
            message, as_of, markdown_v2=True, message_escaped=True
        )
    if not outages:
        message = _escape_markdown_v2(get_message(empty_key, date=format_date(date), name=name))
        return append_notification_timestamp(
            message, as_of, markdown_v2=True, message_escaped=True
        )

    lines = [_escape_markdown_v2(get_message(title_key, date=format_date(date), name=name))]
    totals = {"offline": datetime.timedelta(), "online": datetime.timedelta()}
    for outage in outages:
        status = outage.get("status", "offline")
        if status in totals:
            totals[status] += _clock_delta(outage["start"], outage["end"])
        line = _escape_markdown_v2(
            get_message(
                f"schedule.outage_period_{outage.get('status', 'offline')}",
                start=format_clock(outage["start"]),
                end=format_clock(outage["end"]),
                duration=format_duration(_clock_delta(outage["start"], outage["end"])),
            )
        )
        if _is_outdated(date, outage["end"], as_of):
            line = f"~{line}~"
        lines.append(line)
    lines.append(_escape_markdown_v2(get_message(
        "schedule.summary",
        total_offline=format_duration(totals["offline"]),
        total_online=format_duration(totals["online"]),
    )))
    return append_notification_timestamp(
        "\n".join(lines), as_of, markdown_v2=True, message_escaped=True
    )


def schedule_message_from_json(
    message: dict[str, Any],
    today: bool = True,
    as_of: datetime.datetime | None = None,
    updated: bool = False,
    *,
    date: str | None = None,
) -> str:
    message_date = date or get_config().now().date().isoformat()
    parsed_date = datetime.date.fromisoformat(message_date)
    outages = day_outages(message, parsed_date)
    return schedule_message(
        message_date, outages, message["name"], today=today, as_of=as_of, updated=updated,
        unspecified=is_unspecified(message, parsed_date),
    )


def weekly_statistics_message(
    source_name: str,
    week_start: str,
    week_end: str,
    days: list[tuple[list[str], datetime.timedelta]],
    timestamp: datetime.datetime | None = None,
) -> str:
    weekdays = _locale_value("weekly_stats.weekdays")
    chart = _locale_value("weekly_stats.chart")
    title = get_message(
        "weekly_stats.title",
        source_name=source_name,
        week_start=format_date(week_start),
        week_end=format_date(week_end),
    )
    lines = [_escape_markdown_v2(title)]
    for index, (blocks, offline_duration) in enumerate(days):
        duration = format_duration(offline_duration, "short")
        line = create_message(
            "weekly_stats.line",
            weekday=weekdays[index],
            begin=chart["begin"],
            chart="".join(chart[block] for block in blocks),
            end=chart["end"],
            duration=duration,
        )
        lines.append(f"`{_escape_markdown_v2_code(line)}`")
    total_offline = sum((offline_duration for _, offline_duration in days), datetime.timedelta())
    total_online = datetime.timedelta(days=7) - total_offline
    summary = get_message(
        "weekly_stats.summary",
        total_offline=format_duration(total_offline),
        total_online=format_duration(total_online),
    )
    lines.append(_escape_markdown_v2(summary))
    message = "\n".join(lines)
    return append_notification_timestamp(
        message, timestamp, markdown_v2=True, message_escaped=True
    ) if timestamp else message
