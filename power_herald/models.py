# src/models.py
from __future__ import annotations

import datetime
import enum
import re
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass

class PowerSourceType(enum.Enum):
    ACTIVE = "active"       # Device pings bot
    PASSIVE = "passive"     # Bot pings device
    MANUAL = "manual"       # State is controlled manually by a user

class PingMethod(enum.Enum):
    HTTP = "http"
    PING = "ping"
    TCP = "tcp"

class GeneratorMode(enum.Enum):
    ON_DEMAND = "on_demand"
    SCHEDULED = "scheduled"

GENERATOR_RUNNING_START = "06:00"
GENERATOR_RUNNING_END = "24:00"

def parse_generator_running_time(value: Any) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError("generator running time must use HH:MM")
    hours, minutes = (int(part) for part in value.split(":"))
    if hours == 24 and minutes == 0:
        return 24 * 60
    if hours > 23 or minutes > 59:
        raise ValueError("generator running time must be between 00:00 and 24:00")
    return hours * 60 + minutes

def validate_generator_running_hours(start: Any, end: Any) -> tuple[str, str]:
    start_minutes = parse_generator_running_time(start)
    end_minutes = parse_generator_running_time(end)
    if start_minutes >= end_minutes:
        raise ValueError("generator running end must be after start")
    return start, end

def generator_running_window(
    at: datetime.datetime,
    running_start: str = GENERATOR_RUNNING_START,
    running_end: str = GENERATOR_RUNNING_END,
) -> tuple[datetime.datetime, datetime.datetime]:
    start_value, end_value = validate_generator_running_hours(running_start, running_end)
    start_minutes = parse_generator_running_time(start_value)
    end_minutes = parse_generator_running_time(end_value)
    local_at = at
    midnight = local_at.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight + datetime.timedelta(minutes=start_minutes)
    end = midnight + datetime.timedelta(minutes=end_minutes)
    if local_at < start:
        return start, end
    if local_at >= end:
        start += datetime.timedelta(days=1)
        end += datetime.timedelta(days=1)
    return start, end

def frame_generator_stop(
    started_at: datetime.datetime,
    stop_at: datetime.datetime,
    running_start: str = GENERATOR_RUNNING_START,
    running_end: str = GENERATOR_RUNNING_END,
) -> datetime.datetime:
    window_start, window_end = generator_running_window(
        started_at, running_start, running_end
    )
    return min(max(stop_at, window_start), window_end)

def frame_generator_start(
    start_at: datetime.datetime,
    running_start: str = GENERATOR_RUNNING_START,
    running_end: str = GENERATOR_RUNNING_END,
) -> datetime.datetime:
    window_start, window_end = generator_running_window(
        start_at, running_start, running_end
    )
    if start_at < window_start:
        return window_start
    if start_at >= window_end:
        return generator_running_window(
            window_end, running_start, running_end
        )[0]
    return start_at

def default_generator_schedule() -> list[dict[str, Any]]:
    return [
        {"start": "06:00", "end": "10:00", "generator": True},
        {"start": "10:00", "end": "11:00", "generator": False},
        {"start": "11:00", "end": "14:00", "generator": True},
        {"start": "14:00", "end": "15:00", "generator": False},
        {"start": "15:00", "end": "18:00", "generator": True},
        {"start": "18:00", "end": "19:00", "generator": False},
        {"start": "19:00", "end": "23:00", "generator": True},
    ]

def validate_generator_schedule(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("generator schedule must be a non-empty JSON array")
    schedule = []
    previous_end = None
    for index, window in enumerate(value):
        if (
            not isinstance(window, dict)
            or set(window) != {"start", "end", "generator"}
            or not isinstance(window["start"], str)
            or not isinstance(window["end"], str)
            or not isinstance(window["generator"], bool)
        ):
            raise ValueError(
                f"generator schedule item {index} must contain start, end, and boolean generator"
            )
        try:
            if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", window["start"]):
                raise ValueError
            if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", window["end"]):
                raise ValueError
            start = datetime.time.fromisoformat(window["start"])
            end = datetime.time.fromisoformat(window["end"])
        except ValueError as error:
            raise ValueError(
                f"generator schedule item {index} must use HH:MM times"
            ) from error
        if start >= end:
            raise ValueError(f"generator schedule item {index} end must be after start")
        if previous_end is not None and start < previous_end:
            raise ValueError("generator schedule items must be ordered and non-overlapping")
        previous_end = end
        schedule.append({
            "start": window["start"],
            "end": window["end"],
            "generator": window["generator"],
        })
    return schedule

def scheduled_generator_state(
    schedule: list[dict[str, Any]],
    at: datetime.datetime,
) -> bool:
    clock = at.time().replace(tzinfo=None)
    for window in validate_generator_schedule(schedule):
        start = datetime.time.fromisoformat(window["start"])
        end = datetime.time.fromisoformat(window["end"])
        if start <= clock < end:
            return window["generator"]
    return False

def next_generator_schedule_event(
    schedule: list[dict[str, Any]],
    at: datetime.datetime,
    running_start: str | None = None,
    running_end: str | None = None,
) -> tuple[bool, datetime.datetime] | None:
    validated = validate_generator_schedule(schedule)
    timezone = at.tzinfo or datetime.timezone.utc
    local_at = at.astimezone(timezone)
    if (running_start is None) != (running_end is None):
        raise ValueError("generator running start and end must be provided together")
    if running_start is not None and running_end is not None:
        validate_generator_running_hours(running_start, running_end)

    def effective_state(moment: datetime.datetime) -> bool:
        scheduled = scheduled_generator_state(validated, moment)
        if running_start is None or running_end is None or not scheduled:
            return scheduled
        window_start, window_end = generator_running_window(
            moment, running_start, running_end
        )
        return window_start <= moment < window_end

    boundaries: set[datetime.datetime] = set()
    for day_offset in range(3):
        date = local_at.date() + datetime.timedelta(days=day_offset)
        for window in validated:
            for field in ("start", "end"):
                clock = datetime.time.fromisoformat(window[field])
                boundaries.add(datetime.datetime.combine(date, clock, tzinfo=timezone))
        if running_start is not None and running_end is not None:
            for value in (running_start, running_end):
                minutes = parse_generator_running_time(value)
                boundaries.add(
                    datetime.datetime.combine(date, datetime.time.min, tzinfo=timezone)
                    + datetime.timedelta(minutes=minutes)
                )
    for boundary in sorted(boundaries):
        if boundary <= local_at:
            continue
        if (
            effective_state(boundary - datetime.timedelta(microseconds=1))
            != (next_state := effective_state(boundary))
        ):
            return next_state, boundary
    return None

class PowerSource(Base):
    __tablename__ = 'power_sources'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[PowerSourceType] = mapped_column(Enum(PowerSourceType), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_generator: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[ActiveSource | None] = relationship(
        back_populates='source', uselist=False, cascade='all, delete-orphan'
    )
    passive: Mapped[PassiveSource | None] = relationship(
        back_populates='source', uselist=False, cascade='all, delete-orphan'
    )
    generator: Mapped[GeneratorSource | None] = relationship(
        back_populates='source', uselist=False, cascade='all, delete-orphan'
    )
    groups: Mapped[list[PowerGroup]] = relationship(
        secondary='power_group_sources', back_populates='sources'
    )


class ActiveSource(Base):
    __tablename__ = 'active_sources'
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), primary_key=True)
    secret: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source: Mapped[PowerSource] = relationship(back_populates='active')


class PassiveSource(Base):
    __tablename__ = 'passive_sources'
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), primary_key=True)
    address: Mapped[str] = mapped_column(String(256), nullable=False)
    ping_method: Mapped[PingMethod] = mapped_column(
        Enum(PingMethod), nullable=False, default=PingMethod.PING
    )
    source: Mapped[PowerSource] = relationship(back_populates='passive')


class GeneratorSource(Base):
    __tablename__ = 'generator_sources'
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), primary_key=True)
    work_duration_minutes: Mapped[int] = mapped_column(Integer, default=240)
    maintenance_duration_minutes: Mapped[int] = mapped_column(Integer, default=60)
    running_start: Mapped[str] = mapped_column(
        String(5), default=GENERATOR_RUNNING_START, nullable=False
    )
    running_end: Mapped[str] = mapped_column(
        String(5), default=GENERATOR_RUNNING_END, nullable=False
    )
    mode: Mapped[GeneratorMode] = mapped_column(
        Enum(GeneratorMode), default=GeneratorMode.ON_DEMAND, nullable=False
    )
    schedule: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=default_generator_schedule, nullable=False
    )
    source: Mapped[PowerSource] = relationship(back_populates='generator')

class PowerGroup(Base):
    __tablename__ = 'power_groups'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[PowerSource]] = relationship(
        secondary='power_group_sources', back_populates='groups'
    )

class PowerGroupSource(Base):
    __tablename__ = 'power_group_sources'
    __table_args__ = (UniqueConstraint('group_id', 'source_id'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey('power_groups.id'), nullable=False)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)

class StateChangeType(enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"

class StateChange(Base):
    __tablename__ = 'state_changes'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    state: Mapped[StateChangeType] = mapped_column(Enum(StateChangeType), nullable=False)
    source: Mapped[PowerSource] = relationship()

class SourceState(Base):
    __tablename__ = 'source_states'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    state: Mapped[StateChangeType] = mapped_column(Enum(StateChangeType), nullable=False)
    last_updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    source: Mapped[PowerSource] = relationship()

class Period(Base):
    __tablename__ = 'periods'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[StateChangeType] = mapped_column(Enum(StateChangeType), nullable=False)  # ONLINE/OFFLINE
    source: Mapped[PowerSource] = relationship()

class Chat(Base):
    __tablename__ = 'chats'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    title: Mapped[str | None] = mapped_column(String(256))
    thread_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_id: Mapped[int | None] = mapped_column(ForeignKey('power_sources.id'), nullable=True)
    source: Mapped[PowerSource | None] = relationship()
    outage_group_id: Mapped[int | None] = mapped_column(ForeignKey('outage_groups.id'), nullable=True)
    outage_group: Mapped[OutageGroup | None] = relationship()

class GeneratorStopNotification(Base):
    __tablename__ = 'generator_stop_notifications'
    __table_args__ = (UniqueConstraint('state_change_id', 'chat_id'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state_change_id: Mapped[int] = mapped_column(ForeignKey('state_changes.id'), nullable=False)
    chat_id: Mapped[int] = mapped_column(ForeignKey('chats.id'), nullable=False)
    posted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

class GeneratorScheduleNotification(Base):
    __tablename__ = 'generator_schedule_notifications'
    __table_args__ = (UniqueConstraint('source_id', 'chat_id', 'scheduled_for'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    chat_id: Mapped[int] = mapped_column(ForeignKey('chats.id'), nullable=False)
    scheduled_for: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    posted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

class Subscription(Base):
    __tablename__ = 'subscriptions'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey('chats.id'), nullable=False)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    chat: Mapped[Chat] = relationship()
    source: Mapped[PowerSource] = relationship()

class MaintenanceMode(Base):
    __tablename__ = 'maintenance_modes'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey('power_sources.id'), nullable=True)  # Null = global
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    comment: Mapped[str | None] = mapped_column(Text)
    source: Mapped[PowerSource | None] = relationship()

class Emergency(Base):
    __tablename__ = 'emergencies'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    comment: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class OutageGroup(Base):
    __tablename__ = 'outage_groups'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    districts: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

class OutageData(Base):
    __tablename__ = 'outage_data'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    json: Mapped[dict] = mapped_column(JSON, nullable=False)

class Outage(Base):
    __tablename__ = 'outages'
    __table_args__ = (
        Index('ix_outages_outage_group_id_id', 'outage_group_id', 'id'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    outage_group_id: Mapped[int] = mapped_column(ForeignKey('outage_groups.id'), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    message_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[dict] = mapped_column(JSON, nullable=False)
    outage_group: Mapped[OutageGroup] = relationship()

class OutageNotificationType(enum.Enum):
    TODAY = "today"
    TOMORROW = "tomorrow"
    IMMEDIATE = "immediate"

class OutageNotification(Base):
    __tablename__ = 'outage_notifications'
    __table_args__ = (Index('ix_outage_notifications_posted_for_hash', 'posted_for', 'schedule_hash'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    posted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    type: Mapped[OutageNotificationType] = mapped_column(
        Enum(OutageNotificationType), nullable=False
    )
    posted_for: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    schedule_hash: Mapped[str] = mapped_column(String(64), nullable=False)

class OutageReminderNotification(Base):
    __tablename__ = 'outage_reminder_notifications'
    __table_args__ = (UniqueConstraint('chat_id', 'outage_group_id', 'starts_at'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey('chats.id'), nullable=False)
    outage_group_id: Mapped[int] = mapped_column(ForeignKey('outage_groups.id'), nullable=False)
    starts_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    posted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

class EmergencyNotification(Base):
    __tablename__ = 'emergency_notifications'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    posted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    state: Mapped[bool] = mapped_column(Boolean, nullable=False)

class WeeklyStatisticsNotification(Base):
    __tablename__ = 'weekly_statistics_notifications'
    __table_args__ = (UniqueConstraint('source_id', 'week_start'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('power_sources.id'), nullable=False)
    week_start: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    sent_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    source: Mapped[PowerSource] = relationship()
