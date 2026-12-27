# Power Herald Bot

![_](_.png)

With glory from Ukraine! 🇺🇦

A Python-based Telegram bot for notifying subscribers about power outages, generator events with maintenance windows, outages schedule, etc. Supports multiple chats, admin-controlled activation, and flexible power source management.

User-facing messages are configured in `locale.yaml`. Message templates use
Python format placeholders such as `{chat_id}` and `{source_name}`; keep the
placeholder names intact when customizing a message.

## Table of Contents

- [Features](#features)
- [Architecture](#architecture)
- [Installation](#installation)
  - [Gentoo (recommended)](#gentoo-recommended)
  - [Debian / Ubuntu / Linux Mint](#debian--ubuntu--linux-mint)
  - [Manual / development setup](#manual--development-setup)
  - [Running tests](#running-tests)
  - [Docker](#docker)
  - [Database CLI](#database-cli)
- [Configuration](#configuration)
- [Usage](#usage)
  - [Telegram Bot Commands (Admin Only)](#telegram-bot-commands-admin-only)
  - [Power Source Types](#power-source-types)
  - [HTTP Endpoints](#http-endpoints)
  - [Daemon Management (OpenRC)](#daemon-management-openrc)
- [Database Schema](#database-schema)
- [Database Security](#database-security)
- [Workflow Examples](#workflow-examples)
- [Troubleshooting](#troubleshooting)
- [Future Enhancements](#future-enhancements)
- [License](#license)
- [Support](#support)

## Features

- **Multi-source monitoring**: Support for passive probing (bot pings device), active probing (device pings bot), and manual notifications.
- **Grouped notifications**: Group power sources into one named, described group; when every enabled source changes to the same state, one message includes per-source outage durations, otherwise only changed sources are notified
- **Smart notifications**: Includes state changes, outage durations, and generator maintenance schedules
- **Per-chat subscriptions**: Different buildings/groups can subscribe to specific power sources
- **Admin controls**: Manual activation approval, maintenance mode management, generator event configuration
- **Scheduled outages**: Daily posting of outage schedules (third-party source, aggregated from Yasno/DTEK); see [notification types and de-duplication](docs/outage-notifications.md)
- **Weekly outage statistics**: Monday reports based on recorded `periods`, with two-hour power-state charts and weekly outage totals
- **Database persistence**: ORM-based MariaDB/MySQL or SQLite storage of state changes, outages, and subscriptions
- **OpenRC integration**: Systemd-free daemon management for Gentoo Linux
- **Webhook-based**: No long polling; efficient webhook integration with Telegram

## Architecture

```
├── power_herald/
│   ├── models.py           # ORM models (PowerSource, Chat, Subscription, etc.)
│   ├── config.py           # Configuration loader (YAML)
│   ├── bot.py              # Telegram webhook bot & it's main entry point
│   ├── admin.py            # Admin commands (activation, maintenance, generator)
│   ├── probe.py            # Passive probing daemon (bot pings devices)
│   ├── processor.py        # State processor and notification daemon
│   ├── active_probe.py     # Active probe HTTP endpoint (devices ping bot)
│   ├── generator.py        # Generator state control used by the bot
│   ├── notify.py           # Notification logic (state changes + maintenance windows)
│   ├── outage_data.py      # Third-party source of outage schedule retrieving and parsing
│   ├── outage_periods.py   # Outage period tracking & duration calculation
│   ├── maintenance.py      # Maintenance mode management
│   ├── emergency.py        # Emergency mode management
│   ├── schedule.py         # Outage schedule notifications (today, tomorrow, and weekly statistics)
│   ├── weekly_stats.py     # Previous-week outage statistics and two-hour charts
│   ├── cli.py              # Console management client application for database entities
│   ├── server.py           # All-in-one daemon to run separated modules
│   ├── lifecycle.py        # Daemon utils
│   ├── messages.py         # User messages interpolation and preparation
│   └── state_store.py      # Power source state changes recording routines
├── pyproject.toml          # Python packaging metadata (console scripts, dependencies)
├── config.yaml             # Configuration file (secrets & settings, installed to /etc/power-herald/)
├── locale.yaml             # Localization for user messages (installed to /etc/power-herald/)
└── README.md               # This file
```

The OpenRC init script, conf.d defaults, and Gentoo ebuild live in the
separate `power-herald` overlay (see the `portage/` repository next to this
project) rather than in this source tree.

---

## Installation

### Gentoo (recommended)

Power Herald ships as a Gentoo ebuild in the companion `power-herald` overlay.
The ebuild pulls in all Python dependencies from the main tree, creates the
`power-herald` system user/group, and installs the OpenRC service:

```bash
emerge --sync power-herald-overlay   # or eselect repository add power-herald-overlay <url>
emerge --ask app-misc/power-herald
```

This installs:
- the `ph-cli` and `ph-server` executables into `/usr/bin`
- `config.yaml` and `locale.yaml` into `/etc/power-herald/` (edit these in place)
- the OpenRC init script and `/etc/conf.d/power-herald` defaults

See `OPENRC_SETUP.md` for enabling and managing the service.

### Debian / Ubuntu / Linux Mint

Power Herald is available as a `.deb` package for Debian-based systems. Prebuilt
packages are available in the releases section. Install with:

```bash
sudo dpkg -i power-herald-0.1.0-1_amd64.deb
sudo apt-get install -f  # Install any missing dependencies
```

This installs:
- the `ph-cli` and `ph-server` executables into `/usr/bin`
- `config.yaml` and `locale.yaml` into `/etc/power-herald/` (edit these in place)
- the systemd service unit

Enable and start the service:

```bash
sudo systemctl enable power-herald
sudo systemctl start power-herald
sudo systemctl status power-herald
```

View logs with:

```bash
sudo journalctl -u power-herald -f
```

❗ Check [PING3 troubleshooting page][ping3-ts] to permit raw sockets usage.

### Manual / development setup

- Python 3.12+
- SQLite (built into Python), or MariaDB 10.2 / MySQL 5.7+
- Telegram bot token (from @BotFather)
- Domain with SSL certificate (for webhooks)

```bash
git clone <repo> power-herald
cd power-herald
python3 -m venv venv
source venv/bin/activate
# Only SQLite support:
pip install -e .
# Extra driver for MariaDB/MySQL support:
# pip install -e ".[mariadb]"
# Edit config.yaml with your bot token, database settings, webhook URL, etc.
# For SQLite, set database.driver to sqlite and database.sqlite.file_path to a file path.
# The tables are created automatically by the CLI:
./ph-cli db restore
./ph-cli outage-groups add --external-id GPV38.1 --name "Kyiv GPV 38.1" --districts '["Дарницький", "Дарницкого"]'
# assets/schema.sql is only for MariaDB/MySQL deployments.
```

### Running tests

From the project root, run the full `unittest` suite in the virtual environment:

```bash
venv/bin/python -m unittest discover -s tests
```

To run one test module, replace `discover -s tests` with its module name, for
example `venv/bin/python -m unittest tests.test_config`.

### Docker

Build the image with Python 3.14 slim:

```bash
docker build --tag power-herald:latest .
```

Provide `config.yaml` at runtime so secrets are not included in the image. The
container creates its SQLite tables on startup. To configure database entities,
mount shell scripts into `/docker-init.d`; they run in filename order and can
make sequential `ph-cli` calls. For example, create `docker-init.d/10-sources.sh`:

```sh
if [ ! -e /app/power_herald.db ]; then
  ph-cli db restore
  ph-cli groups add --name "Main buildings" --description "Primary sites"
  ph-cli outage-groups add --external-id GPV38.1 --name "Kyiv GPV 38.1" --districts '["Дарницький", "Дарницкого"]'
  ph-cli sources add --name grid-a --type passive --address 192.0.2.10 --ping-method ping
  ph-cli group-sources add --group-id 1 --source-id 1
fi
```

This guard uses the default SQLite path. Update `/app/power_herald.db` when
`database.sqlite.file_path` in `config.yaml` uses a different path.

Mount that directory when starting the container:

```bash
docker run --detach --name power-herald \
  --restart unless-stopped \
  --publish 8080:8080 --publish 8081:8081 \
  --volume "$(pwd)/config.yaml:/app/config.yaml:ro" \
  --volume "$(pwd)/docker-init.d:/docker-init.d:ro" \
  power-herald:latest
```

The administrator chat ID is not known before the first startup. Start the
container, send the bot a message from the intended administrator chat, and
retrieve that chat's ID from the container logs. Add the ID to
`admin.chat_ids` in the mounted `config.yaml`, then restart the container.

Initialization scripts execute each time the container starts, so make them
idempotent or remove the initialization mount after the first successful
startup. SQLite state is intentionally ephemeral; mount a writable data volume
and configure `database.sqlite.file_path` with its path only when state must persist.
Set `POWER_HERALD_CONFIG` when mounting the configuration at a different path.

### Database CLI

`ph-cli` provides database administration without opening a Python shell. Use
`--db-url` for a one-off database or omit it to use `config.yaml`:

```bash
./ph-cli db restore
./ph-cli groups add --name "Main buildings" --description "Primary sites"
./ph-cli outage-groups add --external-id GPV38.1 --name "Kyiv GPV 38.1" --districts '["Дарницький", "Дарницкого"]'
./ph-cli outage-groups list --json
./ph-cli outage-groups update 1 --districts '["Дарницький"]'
./ph-cli outage-groups remove 1
./ph-cli sources add --name grid-a --type passive --address 192.0.2.10 --ping-method ping
./ph-cli sources add --name controller-a --type active --secret "CHANGE_ME"
./ph-cli sources add --name generator-a --type manual --is-generator 1 \
  --mode scheduled \
  --running-start 06:00 --running-end 24:00 \
  --schedule '[{"start":"06:00","end":"10:00","generator":true}]'
./ph-cli group-sources add --group-id 1 --source-id 1
./ph-cli group-sources list
./ph-cli chats add --chat-id 123456789 --outage-group-id 1
./ph-cli chats update 1 --outage-group-id 1
./ph-cli chats update 1 --outage-group-id null
./ph-cli sources list --json
./ph-cli sources update 1 --enabled 0
./ph-cli sources remove 1
./ph-cli subscriptions list
./ph-cli power-states --source-id 1 --state offline
./ph-cli state-changes --from 2026-01-01T00:00:00Z --to 2026-01-31T23:59:59Z
./ph-cli outage-periods --source-id 1 --json
./ph-cli outage-notifications --posted-for 2026-01-01 --json
./ph-cli emergency-notifications --state 1 --json
./ph-cli emergencies --enabled 1
```

The CRUD resources are `groups`, `outage-groups`, `sources`, `group-sources`, `subscriptions`,
`chats`, and `maintenances`. Use `group-sources` to assign sources to groups;
source subtype options are accepted on `sources add` and `sources update` and
are optional. Assign an outage group by database ID using `--outage-group-id`;
use `null` to clear it. Only enabled chats with an assigned outage group receive
that group's schedule. Outage group names must be distinct. State snapshots, state
changes, and outage periods are list-only and support
`--source-id`, `--state`, `--from`, `--to`, and `--json` filters.
`emergencies` is list-only and supports `--enabled`, `--from`,
`--to`, and `--json`.
`outage-notifications` is list-only and supports `--type`, `--posted-for`,
`--from`, `--to`, and `--json`; its records include the notification type,
related date, and schedule hash. `immediate` records are created when an
updated schedule is posted, while `today` and `tomorrow` record scheduled posts.
`emergency-notifications` lists automatic emergency broadcast attempts and supports
`--state` (0 or 1), `--from`, `--to`, and `--json`.
`outage-reminders` lists sent reminders and supports `--chat-id`,
`--outage-group-id`, `--from`, `--to`, and `--json`.

**OpenRC installation** (see OPENRC_SETUP.md): the ebuild installs the init
script automatically; just enable and start it:
```bash
sudo rc-update add power-herald default
sudo rc-service power-herald start
```

---

## Configuration

Edit `config.yaml` to change the needed minimum that must be defined:

```yaml
telegram:
  token: "YOUR_BOT_TOKEN"
  webhook_url: "https://your.domain/webhook"
  webhook_secret: "YOUR_WEBHOOK_SECRET"

database:
  driver: "sqlite"  # or "mysql+pymysql"
  sqlite:
    file_path: "./power_herald.db"
  # For mysql+pymysql:
  mariadb:
    host: "localhost"
    port: 3306
    user: "power_herald"
    password: "YOUR_PASSWORD"
    database: "power_herald"

admin:
  chat_ids: [123456789, 987654321]

```

See `config.yaml` for all available options.

Set `generator.rounding` to a duration such as `10m` (default), `30m`, or `1h`
to round calculated generator event times (maintenance start/end and next
working time) to the nearest interval before they are included in notifications.
Durations use integer `s`, `m`, or `h` units.

Set `probing.processor.fake` to the minimum stable state duration. It defaults
to `5m`. Shorter periods are marked as fake, and the surrounding original-state
period continues from its original start time. Fake periods remain in history
but are excluded from state-change durations and weekly statistics.

Set `notifications.next_scheduled_outage_reminder` to a duration such as `10m`
to remind enabled chats before their assigned outage group's next scheduled
offline period. Set it to `false` or omit it to disable reminders. Reminders use
the latest saved schedule, including the next day, and are suppressed during
global or group emergency mode and for unspecified schedules. A missed reminder
is sent with the remaining time if the outage has not started. Successful sends
are recorded per chat, group, and start time; a crash between sending and
recording can cause a duplicate. Run `./ph-cli db restore` after upgrading to
create the reminder table. Custom locale files must define
`notification.outage.reminder` with `{duration}` and `{start}`. Notification
messages end with the localized `notification.timestamp` value, which supports
`{time}` and `{date}`.

Set `generator.stop_reminder` to a duration such as `15m` to notify enabled
private chats assigned to a running generator before its rounded maintenance
start. Set it to `false` or omit it to disable reminders. If a reminder is
missed during downtime, it is sent with the remaining time if the generator
is still running and the maintenance start has not passed. Remaining time is
rounded to the nearest minute, with 30 seconds rounded up. Sent reminders are
recorded per chat and run; a crash between sending and recording can cause a
duplicate. Run `./ph-cli db restore` after upgrading to
create the reminder table in an existing database. Use
`./ph-cli generator-stop-notifications --json` to inspect sent reminders.
Custom locale files must define `generator.time_to_stop` as shown in `locale.yaml`.
Stop reminders are disabled in scheduled mode.
`./ph-cli generator-schedule-notifications --json` lists daily schedule posts.

Manual generator sources support `on-demand` and `scheduled` modes. On-demand
mode uses calculated maintenance windows and does not append the stored
schedule. `--running-start` and `--running-end` frame calculated generator
stops and restarts in both modes; their defaults are `06:00` and `24:00`.
The limits affect calculated maintenance notifications and scheduled
start/stop events only, not control requests or schedule enforcement.
Scheduled mode operates by a daily JSON schedule:

```json
[
  {"start": "06:00", "end": "10:00", "generator": true},
  {"start": "10:00", "end": "11:00", "generator": false},
  {"start": "11:00", "end": "14:00", "generator": true},
  {"start": "14:00", "end": "15:00", "generator": false},
  {"start": "15:00", "end": "18:00", "generator": true},
  {"start": "18:00", "end": "19:00", "generator": false},
  {"start": "19:00", "end": "23:00", "generator": true}
]
```

Scheduled gaps and times outside all windows mean generator off. Scheduled
notifications show the current normal generator event, duration, and the next
scheduled start/stop. Set schedules with `ph-cli sources --schedule`.
For existing databases, add the generator running-hour columns before starting
the updated application:

```sql
ALTER TABLE generator_sources
  ADD COLUMN running_start VARCHAR(5) NOT NULL DEFAULT '06:00',
  ADD COLUMN running_end VARCHAR(5) NOT NULL DEFAULT '24:00';
```

Create each hourly outage group (GPV) in the database after configuring it:

```bash
./ph-cli db restore
./ph-cli outage-groups add --external-id GPV38.1 --name "Kyiv GPV 38.1" \
  --description "Example group" --districts '["Дарницький", "Дарницкого"]'
```

The external ID is the group key in the outage JSON. `--districts` is an optional
JSON array of aliases (default `[]`), matched case-insensitively against the feed's
emergency district text. A global emergency or matching district triggers the
same alert as `/emergency`; an all-clear is sent when no group remains affected.
Schedules are suppressed for affected groups. Automatic alerts do not change
manual emergency mode. Changes to database groups take effect on the next run.
Automatic alerts use the latest `emergency_notifications` record as their
previous state; with no record, the previous state is assumed to be clear.
Existing installations may therefore receive a fresh alert when the table is
first created while an emergency is active.

### Outage Data Sources

Set `outages.source` to `url` for an unauthenticated JSON URL, `file` for a local JSON file, or `api` for a GitHub-authenticated JSON URL. The default is `url`.

```yaml
outages:
  source: "api"
  json_api:
    url: "https://raw.githubusercontent.com/OWNER/REPOSITORY/refs/heads/main/data/kyiv.json"
    token: "github_pat_YOUR_TOKEN_HERE"
```

The API source sends `Authorization: token github_pat_YOUR_TOKEN_HERE`. Use a token with access to the repository and keep it out of version control. The endpoint must return the outage data as a JSON object.

---

## Usage

### Telegram Bot Commands (Admin Only)

- `/activate` - Request chat activation (notifies admin)
- `/approve <chat_id>` - Approve chat activation (admin only)
- `/maintenance <source_id|global> <on|off> [comment]` - Toggle maintenance mode
- `/emergency <on|off> [comment]` - Toggle global emergency mode (disables scheduled-outage features: schedule messages and next outage hints) and notify all enabled chats
- `/publish_schedule` - Publish the current outage schedule now, even if unchanged (admin only)
- `/generator <source_id> mode <scheduled|on-demand>` - Switch a generator mode from an admin chat. Mode changes notify subscribers and the linked private controller chat; the schedule is included only in scheduled mode.
- `Start Generator` / `Pause Generator` / `Stop Generator` - Control the generator from an activated private chat
- `/generator` - Show generator status; `/generator <start|pause|stop> [HH:MM]` changes its state. The optional time is the most recent occurrence in the configured timezone (today or yesterday) and must not precede the latest recorded state. Ambiguous times during the daylight-saving fall-back are rejected. Without a time, the current time is used.

Operator start/stop/pause remains available in both modes. In scheduled mode,
the complete schedule is posted once per local day from the first configured
operation time; successful posts are stored per generator, chat, and date.
Custom locale files must also define the generator mode and schedule keys shown
in `locale.yaml`.

### Power Source Types

#### 1. Passive (Bot pings device)
- Bot periodically checks the device using the source's `ping_method`: `HTTP`, `PING`, or `TCP`
- Use `HTTP` with a URL, `PING` with a hostname/IP, or `TCP` with a `host:port` address
- State: ONLINE/OFFLINE
- Use case: Devices, those are reachable from the Internet 

#### 2. Active (Device pings bot)
- Device sends HTTP POST to `/ping` endpoint
- Payload: `{"name": "source_name", "state": "online|offline", "secret": "..."}`
- Set an optional per-source secret with `ph-cli sources add|update --secret`; requests for configured secrets must include a matching value
- Use case: Smart devices, controllers, etc.

#### 3. Manual control (By user via chat)
- Manual start/stop via the localized buttons shown after chat activation
- Auto-generates maintenance windows:
  - Start: shows maintenance window (default is +4 hours from now)
  - Stop: shows next working window (default is +1 hour from now)
- Use case: Backup generators with scheduled maintenance

### HTTP Endpoints

**Active Probe** (port 8081):
```bash
POST /ping
{
  "name": "source_name",
  "state": "online|offline",
  "secret": "source_secret"
}
```

**Bot Webhook** (port 8080):
- Telegram webhook for bot commands and messages
- Automatically configured on startup

### Daemon Management (OpenRC)

```bash
sudo rc-service power-herald start
sudo rc-service power-herald stop
sudo rc-service power-herald restart

# Check status
sudo rc-service power-herald status

# View logs
sudo tail -f /var/log/power-herald/server.log
```

For debugging, the individual workers remain available as standalone module
entry points, for example `venv/bin/python -m power_herald.bot` or
`venv/bin/python -m power_herald.processor`.

---

## Database Schema

### Key Tables

- `power_sources` - Device/generator definitions
- `active_sources` - Optional active-probe secrets mapped to power sources
- `state_changes` - State transitions (online/offline)
- `periods` - Online/offline source state periods with start/stop timestamps
- `outage_groups` - Hourly outage groups, feed IDs, and emergency district aliases
- `outages` - Schedule snapshots associated with an outage group by its database ID
- `outage_notifications` - Schedule notification history, deduplicated by related date and schedule hash across notification types
- `outage_reminder_notifications` - Sent scheduled outage reminders, deduplicated per chat, group, and UTC start time
- `emergency_notifications` - Automatic emergency broadcast history and previous state
- `weekly_statistics_notifications` - Deduplication records for weekly statistics reports
- `chats` - Telegram chats subscribed to service, with an optional outage group
- `subscriptions` - Chat-to-source mappings
- `maintenance_modes` - Global or per-source maintenance toggles
- `emergencies` - History of emergency mode changes

## Database Security

Power Herald accesses its SQLite, MariaDB, and MySQL storage through SQLAlchemy
ORM query builders. Values from HTTP requests, Telegram updates, CLI arguments,
and configuration are bound as query parameters rather than interpolated into
SQL statements, protecting supported database operations from SQL injection.

When adding database access, continue using SQLAlchemy expressions or bound
parameters for `text()` queries. Do not construct SQL by concatenating or
formatting untrusted values into a statement.

## Workflow Examples

### Example 1: City Power Line Outage
1. Bot detects line is offline
2. Notification: "Line A: OFFLINE\nPrevious period: 2:15:30"
3. (Optional) Daily schedule posted at 07:00
4. (Optional) Weekly statistics posted on Monday at the configured time

### Weekly Outage Statistics

The weekly report covers the previous Monday through Sunday and is calculated
from the `periods` table. It contains one line for each weekday. Each chart
character represents two hours. A range is online when its total offline time is
less than the configured deviation and offline when its total online time is
less than the deviation; otherwise, it is mixed. Every line ends with the total
outage duration for that day in `hh:mm` format. Chart characters are localized
in the `weekly_stats` section of `locale.yaml`.

Configure the send time with `outages.statistic.weekly`; it defaults
to Monday at `10:00`. Set it to an empty string or `false` to disable the report.
Configure the two-hour deviation with `outages.statistic.deviation`;
it defaults to `15m` and may be set to at most `2h`.

### Example 2: Generator Activation
1. An activated chat presses `Start Generator`
2. Notification: "Generator: ONLINE\nMaintenance window: 14:00 - 15:00"
3. An activated chat presses `Stop Generator`
4. Notification: "Generator: OFFLINE\nNext working window: 19:00 onwards"

### Example 3: Multi-Building Setup
- Building A subscribed to: Line A, Line B, Generator 1
- Building B subscribed to: Line C, Generator 2
- Each receives relevant notifications independently
- Each activated chat receives own generator notifications through its own subscription

---

## Troubleshooting

### Bot not responding
- Check webhook URL is accessible
- Verify bot token in config.yaml
- Check Telegram bot @BotFather settings

## Regular ping is not working
- Check [PING3 Troubleshooting][ping3-ts], especially on Debian-based systems

### No state changes recorded
- Verify passive probe interval (default 30s)
- Check device addresses in config
- Review logs for ping timeouts

### Notifications not sending
- Verify chat is activated (admin `/approve`)
- Check subscription is enabled in database
- Review bot token permissions

### Generator maintenance windows not showing
- Verify generator source type is "MANUAL", it is marked as generator, and it is linked to the chat
- Check work_duration_minutes and maintenance_duration_minutes in database

---

## Future Enhancements

- [ ] Web dashboard for status monitoring
- [ ] Telegram inline keyboards for quick actions
- [x] Historical stats and analytics notifications
- [ ] Other messangers integration
- [ ] Email fallback notifications
- [x] Docker image
- [x] Systemd integration
- [x] Debian-based package distribution (`*.deb`) 

## License

MIT License at [LICENSE](LICENSE)

## Support

For questions, contact the administrator.

For issues use issue tracker.

---
[ping3-ts]: https://github.com/kyan001/ping3/blob/master/TROUBLESHOOTING.md
