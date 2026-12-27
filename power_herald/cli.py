"""Command-line administration client for the Power Herald database."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from power_herald.models import (
    Base,
    ActiveSource,
    Chat,
    Emergency,
    EmergencyNotification,
    GeneratorMode,
    GeneratorScheduleNotification,
    GeneratorSource,
    GeneratorStopNotification,
    GENERATOR_RUNNING_END,
    GENERATOR_RUNNING_START,
    MaintenanceMode,
    Period,
    PassiveSource,
    PingMethod,
    PowerSource,
    PowerGroupSource,
    PowerGroup,
    PowerSourceType,
    SourceState,
    StateChange,
    StateChangeType,
    Subscription,
    Outage,
    OutageNotification,
    OutageNotificationType,
    OutageGroup,
    OutageReminderNotification,
    WeeklyStatisticsNotification,
    parse_generator_running_time,
    validate_generator_running_hours,
    validate_generator_schedule,
)


ENTITY_MODELS = {
    "groups": PowerGroup,
    "sources": PowerSource,
    "group-sources": PowerGroupSource,
    "subscriptions": Subscription,
    "chats": Chat,
    "maintenances": MaintenanceMode,
    "outage-groups": OutageGroup,
}


def parse_datetime(value: str) -> dt.datetime:
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("use an ISO-8601 datetime") from error


def parse_date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("use an ISO-8601 date") from error


def parse_districts(value: str) -> list[str]:
    try:
        districts = json.loads(value)
    except json.JSONDecodeError as error:
        raise argparse.ArgumentTypeError("districts must be a JSON array of strings") from error
    if not isinstance(districts, list) or not all(isinstance(district, str) for district in districts):
        raise argparse.ArgumentTypeError("districts must be a JSON array of strings")
    return districts


def parse_outage_group_id(value: str) -> int | None:
    if value.lower() == "null":
        return None
    try:
        return int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("use an outage group ID or null") from error


def parse_generator_mode(value: str) -> GeneratorMode:
    try:
        return GeneratorMode[value.lower().replace("-", "_").upper()]
    except KeyError as error:
        raise argparse.ArgumentTypeError("must be one of: on-demand, scheduled") from error


def parse_generator_schedule(value: str) -> list[dict[str, Any]]:
    try:
        return validate_generator_schedule(json.loads(value))
    except (json.JSONDecodeError, ValueError) as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parse_generator_running_clock(value: str) -> str:
    try:
        parse_generator_running_time(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    return value


def enum_value(enum_type: type, value: str) -> Any:
    try:
        return enum_type[value.upper()]
    except KeyError as error:
        choices = ", ".join(member.name.lower() for member in enum_type)
        raise argparse.ArgumentTypeError(f"must be one of: {choices}") from error


def add_common_id(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", type=int)


def add_entity_commands(subparsers: Any, name: str, fields: dict[str, dict[str, Any]]) -> None:
    entity = subparsers.add_parser(name, help=f"manage {name}")
    actions = entity.add_subparsers(dest="action", required=True)

    add = actions.add_parser("add")
    for field, options in fields.items():
        add.add_argument(f"--{field.replace('_', '-')}", required=options.get("required", False),
                         type=options.get("type", str), default=options.get("default"))

    list_parser = actions.add_parser("list")
    list_parser.add_argument("--json", action="store_true")

    update = actions.add_parser("update")
    add_common_id(update)
    for field, options in fields.items():
        update.add_argument(f"--{field.replace('_', '-')}", type=options.get("type", str),
                            default=options.get("default"))

    remove = actions.add_parser("remove")
    add_common_id(remove)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ph-cli", description="Manage Power Herald database records")
    parser.add_argument("--config", default="/etc/power-herald/config.yaml", help="configuration file")
    parser.add_argument("--db-url", help="SQLAlchemy database URL, overriding config.yaml")
    commands = parser.add_subparsers(dest="command", required=True)

    database = commands.add_parser("db", help="database operations")
    database.add_subparsers(dest="action", required=True).add_parser("restore", help="create all tables from the model schema")

    add_entity_commands(commands, "groups", {
        "name": {"required": True}, "description": {},
    })
    add_entity_commands(commands, "outage-groups", {
        "external_id": {"required": True}, "name": {"required": True},
        "description": {}, "districts": {"type": parse_districts},
    })
    add_entity_commands(commands, "sources", {
        "name": {"required": True}, "type": {"required": True, "type": lambda value: enum_value(PowerSourceType, value)},
        "secret": {}, "address": {}, "ping_method": {"type": lambda value: enum_value(PingMethod, value)},
        "enabled": {"type": int}, "is_generator": {"type": int}, "description": {}, "work_duration_minutes": {"type": int},
        "maintenance_duration_minutes": {"type": int},
        "running_start": {"type": parse_generator_running_clock},
        "running_end": {"type": parse_generator_running_clock},
        "mode": {"type": parse_generator_mode}, "schedule": {"type": parse_generator_schedule},
    })
    add_entity_commands(commands, "group-sources", {
        "group_id": {"required": True, "type": int},
        "source_id": {"required": True, "type": int},
    })
    add_entity_commands(commands, "subscriptions", {
        "chat_id": {"required": True, "type": int}, "source_id": {"required": True, "type": int},
        "enabled": {"type": int},
    })
    add_entity_commands(commands, "chats", {
        "chat_id": {"required": True}, "title": {}, "thread_id": {"type": int},
        "enabled": {"type": int}, "is_private": {"type": int}, "source_id": {"type": int},
        "outage_group_id": {"type": parse_outage_group_id, "default": argparse.SUPPRESS},
    })
    add_entity_commands(commands, "maintenances", {
        "source_id": {"type": int}, "enabled": {"type": int}, "comment": {},
    })

    for name, model in (("power-states", SourceState), ("state-changes", StateChange), ("outage-periods", Period)):
        listing = commands.add_parser(name, help=f"list {name}")
        listing.add_argument("--source-id", type=int)
        if model in (SourceState, StateChange, Period):
            listing.add_argument("--state", type=lambda value: enum_value(StateChangeType, value))
        if model is Period:
            listing.add_argument("--is-fake", type=int, choices=(0, 1))
        listing.add_argument("--from", dest="from_time", type=parse_datetime)
        listing.add_argument("--to", dest="to_time", type=parse_datetime)
        listing.add_argument("--json", action="store_true")

    notifications = commands.add_parser("outage-notifications", help="list outage notifications")
    notifications.add_argument("--type", type=lambda value: enum_value(OutageNotificationType, value))
    notifications.add_argument("--posted-for", type=parse_date)
    notifications.add_argument("--from", dest="from_time", type=parse_datetime)
    notifications.add_argument("--to", dest="to_time", type=parse_datetime)
    notifications.add_argument("--json", action="store_true")

    emergency_notifications = commands.add_parser(
        "emergency-notifications", help="list automatic emergency notifications"
    )
    emergency_notifications.add_argument("--state", type=int, choices=(0, 1))
    emergency_notifications.add_argument("--from", dest="from_time", type=parse_datetime)
    emergency_notifications.add_argument("--to", dest="to_time", type=parse_datetime)
    emergency_notifications.add_argument("--json", action="store_true")

    emergencies = commands.add_parser("emergencies", help="list emergency mode records")
    emergencies.add_argument("--enabled", type=int, choices=(0, 1))
    emergencies.add_argument("--from", dest="from_time", type=parse_datetime)
    emergencies.add_argument("--to", dest="to_time", type=parse_datetime)
    emergencies.add_argument("--json", action="store_true")

    weekly_notifications = commands.add_parser(
        "weekly-notifications", help="list weekly outage statistics notifications"
    )
    weekly_notifications.add_argument("--source-id", type=int)
    weekly_notifications.add_argument("--from", dest="from_time", type=parse_datetime)
    weekly_notifications.add_argument("--to", dest="to_time", type=parse_datetime)
    weekly_notifications.add_argument("--json", action="store_true")

    generator_notifications = commands.add_parser(
        "generator-stop-notifications", help="list generator stop reminders"
    )
    generator_notifications.add_argument("--state-change-id", type=int)
    generator_notifications.add_argument("--chat-id", type=int)
    generator_notifications.add_argument("--from", dest="from_time", type=parse_datetime)
    generator_notifications.add_argument("--to", dest="to_time", type=parse_datetime)
    generator_notifications.add_argument("--json", action="store_true")

    generator_schedules = commands.add_parser(
        "generator-schedule-notifications",
        help="list daily generator schedule notifications",
    )
    generator_schedules.add_argument("--source-id", type=int)
    generator_schedules.add_argument("--chat-id", type=int)
    generator_schedules.add_argument("--scheduled-for", type=parse_date)
    generator_schedules.add_argument("--from", dest="from_time", type=parse_datetime)
    generator_schedules.add_argument("--to", dest="to_time", type=parse_datetime)
    generator_schedules.add_argument("--json", action="store_true")

    outage_reminders = commands.add_parser(
        "outage-reminders", help="list scheduled outage reminders"
    )
    outage_reminders.add_argument("--chat-id", type=int)
    outage_reminders.add_argument("--outage-group-id", type=int)
    outage_reminders.add_argument("--from", dest="from_time", type=parse_datetime)
    outage_reminders.add_argument("--to", dest="to_time", type=parse_datetime)
    outage_reminders.add_argument("--json", action="store_true")

    return parser


def serialize(record: Any) -> dict[str, Any]:
    result = {}
    for column in record.__table__.columns:
        value = getattr(record, column.name)
        if isinstance(value, (dt.datetime, dt.date)):
            value = value.isoformat()
        elif hasattr(value, "name"):
            value = value.name.lower()
        result[column.name] = value
    if isinstance(record, PowerSource):
        active = record.active
        passive = record.passive
        generator = record.generator
        result.update({
            "secret": None if active is None else active.secret,
            "address": None if passive is None else passive.address,
            "ping_method": None if passive is None else passive.ping_method.name.lower(),
            "work_duration_minutes": None if generator is None else generator.work_duration_minutes,
            "maintenance_duration_minutes": None if generator is None else generator.maintenance_duration_minutes,
            "running_start": None if generator is None else generator.running_start,
            "running_end": None if generator is None else generator.running_end,
            "mode": None if generator is None else generator.mode.value,
            "schedule": None if generator is None else generator.schedule,
        })
    return result


def json_text(value: Any) -> str:
    encoding = (sys.stdout.encoding or "").lower().replace("-", "")
    return json.dumps(value, default=str, ensure_ascii=encoding != "utf8", indent=2)


def output(records: list[Any], as_json: bool) -> None:
    data = [serialize(record) for record in records]
    if as_json:
        print(json_text(data))
        return
    if not data:
        print("No records found.")
        return
    columns = list(data[0])
    print("\t".join(columns))
    for row in data:
        print("\t".join("" if row[column] is None else str(row[column]) for column in columns))


def apply_values(record: Any, arguments: argparse.Namespace) -> None:
    for column in record.__table__.columns:
        if column.name == "id":
            continue
        value = getattr(arguments, column.name, None)
        if value is not None or (column.name == "outage_group_id" and hasattr(arguments, column.name)):
            if column.name in {"enabled", "is_private", "is_generator"}:
                value = bool(value)
            setattr(record, column.name, value)


def apply_source_type_values(source: PowerSource, arguments: argparse.Namespace) -> None:
    if source.type == PowerSourceType.ACTIVE:
        source.passive = None
        source.generator = None
        if source.active is None:
            source.active = ActiveSource()
        if source.active is not None and getattr(arguments, "secret", None) is not None:
            source.active.secret = arguments.secret
        return
    source.active = None
    if source.type == PowerSourceType.PASSIVE:
        source.generator = None
        subtype = source.passive
        fields = ("address", "ping_method")
        subtype_model = PassiveSource
    elif source.type == PowerSourceType.MANUAL and source.is_generator:
        source.passive = None
        subtype = source.generator
        fields = (
            "work_duration_minutes",
            "maintenance_duration_minutes",
            "running_start",
            "running_end",
            "mode",
            "schedule",
        )
        subtype_model = GeneratorSource
    else:
        source.passive = None
        source.generator = None
        return

    values = {field: getattr(arguments, field, None) for field in fields}
    if subtype is None and (
        any(value is not None for value in values.values())
        or subtype_model is GeneratorSource
    ):
        subtype = subtype_model()
        if source.type == PowerSourceType.PASSIVE:
            source.passive = subtype
        else:
            source.generator = subtype
    if subtype is not None:
        for field, value in values.items():
            if value is not None:
                setattr(subtype, field, value)
        if subtype_model is GeneratorSource:
            subtype.running_start = subtype.running_start or GENERATOR_RUNNING_START
            subtype.running_end = subtype.running_end or GENERATOR_RUNNING_END
            validate_generator_running_hours(subtype.running_start, subtype.running_end)
            if subtype.mode == GeneratorMode.SCHEDULED:
                validate_generator_schedule(subtype.schedule)


def list_history(session: Session, model: Any, arguments: argparse.Namespace) -> list[Any]:
    query = session.query(model)
    if arguments.source_id is not None:
        query = query.filter(model.source_id == arguments.source_id)
    if arguments.state is not None:
        query = query.filter(model.state == arguments.state)
    if model is Period and arguments.is_fake is not None:
        query = query.filter(Period.is_fake == bool(arguments.is_fake))
    time_column = {SourceState: SourceState.last_updated_at, StateChange: StateChange.timestamp,
                   Period: Period.started_at}[model]
    if arguments.from_time is not None:
        query = query.filter(time_column >= arguments.from_time)
    if arguments.to_time is not None:
        query = query.filter(time_column <= arguments.to_time)
    return query.order_by(time_column.desc(), model.id.desc()).all()


def list_notifications(session: Session, model: Any, arguments: argparse.Namespace) -> list[Any]:
    query = session.query(model)
    if model is OutageNotification and arguments.type is not None:
        query = query.filter(model.type == arguments.type)
    if model is OutageNotification and arguments.posted_for is not None:
        query = query.filter(model.posted_for == arguments.posted_for)
    if model is EmergencyNotification and arguments.state is not None:
        query = query.filter(model.state == bool(arguments.state))
    if model is GeneratorStopNotification:
        if arguments.state_change_id is not None:
            query = query.filter(model.state_change_id == arguments.state_change_id)
        if arguments.chat_id is not None:
            query = query.filter(model.chat_id == arguments.chat_id)
    if model is GeneratorScheduleNotification:
        if arguments.chat_id is not None:
            query = query.filter(model.chat_id == arguments.chat_id)
        if arguments.scheduled_for is not None:
            query = query.filter(model.scheduled_for == arguments.scheduled_for)
    if model is OutageReminderNotification:
        if arguments.chat_id is not None:
            query = query.filter(model.chat_id == arguments.chat_id)
        if arguments.outage_group_id is not None:
            query = query.filter(model.outage_group_id == arguments.outage_group_id)
    if hasattr(arguments, "source_id") and arguments.source_id is not None:
        query = query.filter(model.source_id == arguments.source_id)
    time_column = WeeklyStatisticsNotification.sent_at if model is WeeklyStatisticsNotification else model.posted_at
    if arguments.from_time is not None:
        query = query.filter(time_column >= arguments.from_time)
    if arguments.to_time is not None:
        query = query.filter(time_column <= arguments.to_time)
    return query.order_by(time_column.desc(), model.id.desc()).all()


def list_emergencies(session: Session, arguments: argparse.Namespace) -> list[Any]:
    query = session.query(Emergency)
    if arguments.enabled is not None:
        query = query.filter(Emergency.enabled == bool(arguments.enabled))
    if arguments.from_time is not None:
        query = query.filter(Emergency.started_at >= arguments.from_time)
    if arguments.to_time is not None:
        query = query.filter(Emergency.started_at <= arguments.to_time)
    return query.order_by(Emergency.started_at.desc(), Emergency.id.desc()).all()


def run(arguments: argparse.Namespace) -> int:
    db_url = arguments.db_url
    engine_options = {}
    if db_url is None:
        from power_herald.config import Config

        settings = Config(arguments.config)
        db_url = settings.db_url
        engine_options = settings.db_engine_options
    engine = create_engine(db_url, **engine_options)
    session_factory = sessionmaker(bind=engine)
    if arguments.command == "db":
        Base.metadata.create_all(engine)
        print("Database restored.")
        return 0

    with session_factory() as session:
        if arguments.command in ENTITY_MODELS:
            model = ENTITY_MODELS[arguments.command]
            if arguments.action == "list":
                output(session.query(model).order_by(model.id).all(), arguments.json)
            elif arguments.action == "add":
                record = model()
                apply_values(record, arguments)
                if model is Chat and record.outage_group_id is not None:
                    if session.get(OutageGroup, record.outage_group_id) is None:
                        raise ValueError(f"outage group {record.outage_group_id} was not found")
                if model is PowerSource:
                    apply_source_type_values(record, arguments)
                session.add(record)
                session.commit()
                print(json_text(serialize(record)))
            elif arguments.action == "update":
                record = session.get(model, arguments.id)
                if record is None:
                    raise ValueError(f"{arguments.command} record {arguments.id} was not found")
                apply_values(record, arguments)
                if model is Chat and record.outage_group_id is not None:
                    if session.get(OutageGroup, record.outage_group_id) is None:
                        raise ValueError(f"outage group {record.outage_group_id} was not found")
                if model is PowerSource:
                    apply_source_type_values(record, arguments)
                session.commit()
                print(json_text(serialize(record)))
            else:
                record = session.get(model, arguments.id)
                if record is None:
                    raise ValueError(f"{arguments.command} record {arguments.id} was not found")
                if model is OutageGroup and session.query(Chat).filter_by(outage_group_id=record.id).first():
                    raise ValueError(f"outage group {record.id} is assigned to a chat")
                if model is OutageGroup and session.query(Outage).filter_by(
                    outage_group_id=record.id
                ).first():
                    raise ValueError(f"outage group {record.id} has outage records")
                session.delete(record)
                session.commit()
                print(f"Removed {arguments.command} record {arguments.id}.")
        else:
            history_models = {"power-states": SourceState, "state-changes": StateChange,
                              "outage-periods": Period}
            notification_models = {"outage-notifications": OutageNotification,
                                   "emergency-notifications": EmergencyNotification,
                                   "weekly-notifications": WeeklyStatisticsNotification,
                                   "generator-stop-notifications": GeneratorStopNotification,
                                   "generator-schedule-notifications": GeneratorScheduleNotification,
                                   "outage-reminders": OutageReminderNotification}
            if arguments.command in history_models:
                output(list_history(session, history_models[arguments.command], arguments), arguments.json)
            elif arguments.command == "emergencies":
                output(list_emergencies(session, arguments), arguments.json)
            else:
                output(list_notifications(session, notification_models[arguments.command], arguments), arguments.json)
    return 0


def main() -> int:
    parser = build_parser()
    try:
        return run(parser.parse_args())
    except (IntegrityError, ValueError) as error:
        print(f"ph-cli: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())