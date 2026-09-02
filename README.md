# Claude Session

Home Assistant integration for a [claude.ai](https://claude.ai) account: it keeps
the session alive on a schedule and exposes the usage windows as sensors.

## Features

- **Scheduled session resume** — add any number of times of day; at each one a
  minimal ping message is sent to keep the session warm. No times = off.
- **Usage monitoring** — polls the usage windows at a configurable interval
  (`0` = off, minimum 1 second).
- **Automatic re-login** — the session cookie is used until claude.ai rejects
  it, then a new one is fetched over the magic-link flow. The login mail is read
  from the account's IMAP mailbox and deleted afterwards.
- **Everything through the UI** — no YAML.

## Entities

| Entity | Type | Description |
| --- | --- | --- |
| `Claude usage 5-hour` | sensor | Utilization of the 5-hour window in % |
| `Claude usage 7-day` | sensor | Utilization of the 7-day window in % |
| `Claude usage Extra` | sensor | Utilization of the extra-usage window in % |
| `Claude last ping` | sensor | Timestamp of the last successful ping, scheduled or manual |
| `Claude session valid` | binary_sensor | Whether the stored session cookie still works |
| `Claude ping now` | button | Send a ping immediately |

Further usage windows reported by the API get a sensor of their own. Sensors
expose `resets_at` and `resets_in_minutes` as attributes where the API provides
them.

## Installation

1. Add this repository to HACS as a custom repository (category: Integration).
2. Install **Claude Session** and restart Home Assistant.
3. Go to *Settings → Devices & Services → Add Integration* and pick
   **Claude Session**.

## Configuration

Set up asks for:

- **claude.ai email address** — also the identity of the config entry, so it
  cannot be changed later.
- **IMAP host** — optional; derived as `imap.` plus the email domain when empty.
- **IMAP port** — defaults to 993.
- **IMAP password** — an app password where the provider requires one.
- **Usage poll interval** — seconds; `0` turns usage monitoring off.
- **Ping times** — use the add button to append a time picker per ping.
- **Model used for ping** — defaults to `claude-opus-4-8`.

Logging in sends a magic link to the address and reads it back over IMAP, so the
mailbox has to be reachable from Home Assistant. The login mail is deleted once
the link has been used.

Interval, ping times, IMAP settings and the ping model stay editable afterwards
under *Configure*; changes apply immediately without reloading the entry.

## Notes

- The integration talks to the claude.ai web API with a session cookie; there is
  no official public API, so a claude.ai change can break it.
- Session cookie and IMAP password live in the Home Assistant config entry.
- A short poll interval means a lot of requests: 20 seconds is roughly 4,300 per
  day.
