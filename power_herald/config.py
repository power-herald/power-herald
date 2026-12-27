# power_herald/config.py
import yaml
import os
import datetime as dt
import logging
import re
import sys
from typing import Dict, Any
from dotenv import load_dotenv
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

load_dotenv()

DEFAULT_CONFIG_PATH = os.environ.get("POWER_HERALD_CONFIG", "./config.yaml")
DEFAULT_OUTAGE_STATISTIC_DEVIATION_SECONDS = 15 * 60


def parse_duration(value: Any, key: str) -> int:
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a duration in whole hours, minutes, or seconds (for example, 1h, 5m, or 10s)")
    match = re.fullmatch(r"([1-9]\d*)([smh])", value)
    if not match:
        raise ValueError(f"{key} must be a duration in whole hours, minutes, or seconds (for example, 1h, 5m, or 10s)")
    amount, unit = match.groups()
    return int(amount) * {"s": 1, "m": 60, "h": 3600}[unit]


def round_datetime_to_interval(value: dt.datetime, interval_seconds: int) -> dt.datetime:
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    interval_microseconds = interval_seconds * 1_000_000
    elapsed_microseconds = (
        (value.hour * 3600 + value.minute * 60 + value.second) * 1_000_000 + value.microsecond
    )
    rounded_microseconds = (
        (elapsed_microseconds + interval_microseconds // 2) // interval_microseconds
    ) * interval_microseconds
    midnight = value.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + dt.timedelta(microseconds=rounded_microseconds)


class Config:
    def __init__(self, config_path: str | None = None):
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self.data = self._load_config()

    def _load_config(self) -> Dict[str, Any]:
        if not os.path.exists(self.config_path):
            raise FileNotFoundError(f"Config file not found: {self.config_path}")
        with open(self.config_path, "r") as f:
            return yaml.safe_load(f) or {}

    def get(self, key: str, default=None) -> Any:
        keys = key.split(".")
        value = self.data
        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
            else:
                return default
        return value if value is not None else default

    @property
    def bot_token(self) -> str:
        return os.getenv("BOT_TOKEN") or self.get("telegram.token")

    @property
    def webhook_url(self) -> str:
        return os.getenv("WEBHOOK_URL") or self.get("telegram.webhook_url")

    @property
    def webhook_secret(self) -> str:
        return os.getenv("WEBHOOK_SECRET") or self.get("telegram.webhook_secret")

    @property
    def webhook_path(self) -> str:
        return self.get("telegram.webhook_path", "/webhook")

    @property
    def webhook_address(self) -> str:
        return self.get("telegram.webhook_address", "0.0.0.0")

    @property
    def webhook_port(self) -> int:
        return self.get("telegram.webhook_port", 8080)

    @property
    def db_driver(self) -> str:
        driver = self.get("database.driver", "sqlite")
        if driver not in {"sqlite", "mysql+pymysql"}:
            raise ValueError("database.driver must be either 'sqlite' or 'mysql+pymysql'")
        return driver

    @property
    def db_engine_options(self) -> dict[str, Any]:
        if self.db_driver == "sqlite":
            return {"connect_args": {"check_same_thread": False}}
        return {"pool_pre_ping": True}

    @property
    def db_file_path(self) -> str | None:
        if self.db_driver == "sqlite":
            file_path = self.get("database.sqlite.file_path", "./power_herald.db")
            if not isinstance(file_path, str) or not file_path:
                raise ValueError("database.sqlite.file_path must be a non-empty SQLite database path")
            if os.path.isabs(file_path):
                return file_path
            return os.path.join(os.path.dirname(os.path.abspath(self.config_path)), file_path)
        return None

    @property
    def db_url(self) -> str:
        db = self.get("database", {})
        if self.db_driver == "sqlite" and self.db_file_path:
            return f"sqlite:///{self.db_file_path}"

        mariadb = db.get("mariadb", {})
        return (
            f"{self.db_driver}://{mariadb['user']}:{mariadb['password']}"
            f"@{mariadb['host']}:{mariadb['port']}/{mariadb['database']}"
        )

    @property
    def timezone(self) -> ZoneInfo:
        value = self.get("timezone", "Europe/Kyiv")
        if not isinstance(value, str) or not value:
            raise ValueError("timezone must be a valid IANA timezone name")
        try:
            return ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError(f"Unknown timezone: {value}") from error

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.timezone)

    @property
    def locale_file(self) -> str:
        locale_file = self.get("locale_file", "locale.yaml")
        if os.path.isabs(locale_file):
            return locale_file
        return os.path.join(os.path.dirname(os.path.abspath(self.config_path)), locale_file)

    @property
    def admin_chat_ids(self) -> list:
        ids = os.getenv("ADMIN_CHAT_IDS")
        if ids:
            ids = [id.strip() for id in ids.split(",")]
        else:
            ids = self.get("admin.chat_ids", [])
        return [str(i) for i in ids]

    @property
    def passive_probe_enabled(self) -> bool:
        return self.get("probing.passive.enabled", True)

    @property
    def passive_probe_delay(self) -> int:
        return parse_duration(self.get("probing.passive.delay", "30s"), "probing.passive.delay")

    @property
    def passive_probe_timeout(self) -> int:
        return parse_duration(self.get("probing.passive.timeout", "2s"), "probing.passive.timeout")

    @property
    def passive_retry_count(self) -> int:
        count = self.get("probing.passive.retry_count", 3)
        if not isinstance(count, int) or count < 1:
            raise ValueError("probing.passive.retry_count must be a positive integer")
        return count

    @property
    def active_probe_enabled(self) -> bool:
        return self.get("probing.active.enabled", True)

    @property
    def active_probe_port(self) -> int:
        return self.get("probing.active.port", 8081)

    @property
    def active_probe_address(self) -> str:
        return self.get("probing.active.address", "0.0.0.0")

    @property
    def active_probe_endpoint(self) -> str:
        return self.get("probing.active.endpoint", "/ping")

    @property
    def active_probe_timeout(self) -> int:
        value = self.get("probing.active.timeout")
        return self.passive_probe_delay if value is None else parse_duration(value, "probing.active.timeout")

    @property
    def state_processor_delay(self) -> int:
        value = self.get("probing.processor.delay")
        return self.passive_probe_delay if value is None else parse_duration(value, "probing.processor.delay")

    @property
    def notifications_track_next_scheduled_outage(self) -> bool:
        return self.get("notifications.track_next_scheduled_outage", True)

    @property
    def notifications_next_scheduled_outage_reminder(self) -> int | None:
        value = self.get("notifications.next_scheduled_outage_reminder")
        if value is None or value is False or value == "":
            return None
        return parse_duration(value, "notifications.next_scheduled_outage_reminder")

    @property
    def outage_json_url(self) -> str:
        return self.get("outages.json_url")

    @property
    def outage_data_source(self) -> str:
        source = self.get("outages.source", "url")
        if source not in {"url", "file", "api"}:
            raise ValueError("outages.source must be 'url', 'file', or 'api'")
        return source

    @property
    def outage_json_file(self) -> str:
        return self.get("outages.json_file")

    @property
    def outage_json_api_url(self) -> str:
        url = self.get("outages.json_api.url")
        if not isinstance(url, str) or not url:
            raise ValueError("outages.json_api.url must be a non-empty URL")
        return url

    @property
    def outage_json_api_token(self) -> str:
        token = self.get("outages.json_api.token")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("outages.json_api.token must be a non-empty token")
        return token

    @property
    def outage_update_delay(self) -> int:
        return parse_duration(self.get("outages.delay", "30m"), "outages.delay")

    @property
    def generator_rounding(self) -> int:
        return parse_duration(self.get("generator.rounding", "10m"), "generator.rounding")

    @property
    def generator_stop_reminder(self) -> int | None:
        value = self.get("generator.stop_reminder")
        if value is None or value is False or value == "":
            return None
        return parse_duration(value, "generator.stop_reminder")

    @property
    def outage_schedule_send_time_tomorrow(self) -> dt.time | None:
        value = self.get("outages.schedule_send_time.tomorrow")
        if (isinstance(value, str) and value == "" ) or (isinstance(value, bool) and not value):
            return None
        if not isinstance(value, str):
            raise ValueError("outages.schedule_send_time.tomorrow must be in HH:MM format")
        try:
            return dt.datetime.strptime(value, "%H:%M").time()
        except ValueError as error:
            raise ValueError("outages.schedule_send_time.tomorrow must be in HH:MM format") from error

    @property
    def outage_schedule_send_time_today(self) -> dt.time | None:
        value = self.get("outages.schedule_send_time.today")
        if (isinstance(value, str) and value == "" ) or (isinstance(value, bool) and not value):
            return None
        if not isinstance(value, str):
            raise ValueError("outages.schedule_send_time.today must be in HH:MM format")
        try:
            return dt.datetime.strptime(value, "%H:%M").time()
        except ValueError as error:
            raise ValueError("outages.schedule_send_time.today must be in HH:MM format") from error

    @property
    def outage_statistic_send_time_weekly(self) -> dt.time | None:
        value = self.get("outages.statistic_send_time.weekly", "10:00")
        if (isinstance(value, str) and value == "") or (isinstance(value, bool) and not value):
            return None
        if not isinstance(value, str):
            raise ValueError("outages.statistic_send_time.weekly must be in HH:MM format")
        try:
            return dt.datetime.strptime(value, "%H:%M").time()
        except ValueError as error:
            raise ValueError("outages.statistic_send_time.weekly must be in HH:MM format") from error

    @property
    def outage_statistic_send_time_deviation(self) -> int:
        value = self.get("outages.statistic_send_time.deviation", "15m")
        deviation = parse_duration(value, "outages.statistic_send_time.deviation")
        if deviation > 2 * 60 * 60:
            raise ValueError(
                "outages.statistic_send_time.deviation must not exceed two hours"
            )
        return deviation

    @property
    def outage_statistic_deviation(self) -> int:
        return self.outage_statistic_send_time_deviation

    @property
    def logging_level(self) -> str:
        return self.get("logging.level", "INFO")

    @property
    def logging_format(self) -> str:
        return self.get("logging.format", "%(asctime)s [%(name)s] [%(levelname)s] %(message)s")


def configure_logging(settings: Config) -> None:
    level = getattr(logging, settings.logging_level.upper(), None)
    if not isinstance(level, int):
        raise ValueError(f"Invalid logging level: {settings.logging_level}")
    logging.basicConfig(
        stream=sys.stdout,
        level=level,
        format=settings.logging_format,
    )

# Global config instance
config = None

def load_config(config_path: str | None = None) -> Config:
    global config
    config = Config(config_path)
    configure_logging(config)
    return config

def get_config() -> Config:
    global config
    if config is None:
        config = load_config()
    return config
