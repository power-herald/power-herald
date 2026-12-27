from unittest.mock import patch


MOCK_LOCALE = {
    "date": "{day}.{month}.{year}",
    "time": "{hours}:{minutes}",
    "duration": {
        "long": {
            "days": "{days}d",
            "hours": "{hours}h",
            "minutes": "{minutes}m",
        },
        "short": {
            "days": "{days}d ",
            "clock": "{hours}:{minutes}",
        },
    },
    "generator": {
        "start_button": "Start generator",
        "pause_button": "Pause generator",
        "stop_button": "Stop generator",
        "time_to_stop": "In {duration}, stop generator {source_name} for maintenance.",
        "mode_changed": {
            "scheduled": "Generator {source_name}: scheduled.",
            "on_demand": "Generator {source_name}: on demand.",
        },
        "schedule_window_generator": "{start} - {end} generator",
        "schedule_window_light": "{start} - {end} light",
        "daily_schedule": "Generator {source_name} schedule:",
        "mode_name": {"scheduled": "scheduled", "on_demand": "on demand"},
    },
    "notification": {
        "timestamp": "{time}, {date}",
        "source": {
            "online": "Power online: {source_name}",
            "offline": "Power offline: {source_name}",
            "online_duration": "Without power for {duration}",
            "offline_duration": "Power was off for {duration}",
            "online_fake": "False outage: {duration}",
            "offline_fake": "False power restoration: {duration}",
        },
        "generator": {
            "online": "Generator started {source_name} at {time}",
            "offline": "Generator stopped {source_name} at {time}",
            "paused": "Generator paused {source_name} at {time}",
            "offline_duration": "Generator ran for {duration}",
            "maintenance_duration": "Maintenance for {duration}",
            "maintenance_window": "Maintenance {start} - {end}",
            "next_working_window": "Work resumes at {start}",
            "next_online": "Next generator start {source_name} at {time}",
            "next_offline": "Next generator stop {source_name} at {time}",
        },
        "group": {
            "online": "Group online: {group_name}",
            "offline": "Group offline: {group_name}",
            "offline_duration": "Group was off for {duration}",
            "online_duration": "Group was without power for {duration}",
            "source_offline_duration": "{source_name} was off for {duration}",
            "source_online_duration": "{source_name} was without power for {duration}",
            "offline_source": "Power is off for {source_name}",
            "online_source": "Power is on for {source_name}",
        },
        "outage": {
            "reminder": "Outage in {duration}, scheduled at {start}.",
            "next_online": "Power resumes at {start}",
            "next_offline": "Power goes off at {start}",
        },
        "emergency": {
            "enabled": "Emergency enabled.",
            "disabled": "Emergency disabled.",
            "comment": "Comment: {comment}",
        },
    },
    "schedule": {
        "outages_today_updated": "*Today* {date} {name}",
        "outages_today": "Today {date} {name}",
        "outages_tomorrow": "Tomorrow {date} {name}",
        "no_outages_today": "No outages today {date} {name}",
        "no_outages_tomorrow": "No outages tomorrow {date} {name}",
        "unspecified_today": "Stabilizing today {date} {name}",
        "unspecified_tomorrow": "Stabilizing tomorrow {date} {name}",
        "outage_period_offline": "Off {start} - {end} ({duration})",
        "outage_period_online": "On {start} - {end} ({duration})",
        "summary": "Off {total_offline}; on {total_online}",
    },
    "weekly_stats": {
        "weekdays": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "chart": {"begin": "[", "end": "]"},
        "title": "{source_name}: {week_start} - {week_end}",
        "line": "{weekday} {begin}{chart}{end} {duration}",
        "summary": "{total_offline} offline; {total_online} online",
    },
    "bot": {
        "usage": {"generator": "Usage: generator"},
    },
    "admin": {
        "activation_requested": "Activation requested for chat [{chat_id}] {title} for source [{source_id}] {source_name}.",
        "activation_requested_without_source": "Activation requested for chat [{chat_id}] {title}.",
        "generator_status": "Generator {source_name}: {status}.",
        "error": {
            "not_authorized": "Not authorized.",
            "generator_private_only": "Generator control is private-chat only.",
            "generator_time_before_state": "Generator time precedes the latest state.",
        },
    },
}


def mock_localization(test_class):
    return patch("power_herald.messages._locale", MOCK_LOCALE)(test_class)
