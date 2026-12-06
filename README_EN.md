#### (Choose your language below / Pilih bahasa dibawah)
[![English](https://img.shields.io/badge/Language-English-blue)](README_EN.md)
[![Bahasa Indonesia](https://img.shields.io/badge/Language-Indonesia-green)](README.md)
---

# AdventCalendar for Endstone (Minecraft Bedrock)

A Christmas-themed daily reward calendar for **Minecraft Bedrock Dedicated Server** using the **Endstone** plugin framework (Python). This is an adaptation of the Java AdventCalendar plugin concept (24/25 days, item or command rewards, missed-day claims, IP limits), rewritten for the Endstone API.

---

## Table of Contents

1. [Features](#1-features)
2. [Requirements](#2-requirements)
3. [Installation](#3-installation)
4. [Configuration: `config.toml`](#4-configuration-configtoml)
5. [Configuring Rewards](#5-configuring-rewards)
6. [Commands and Permissions](#6-commands-and-permissions)
7. [Workflow, Security, and Failure Handling](#7-workflow-security-and-failure-handling)
8. [Endstone API Used and Verification Status](#8-endstone-api-used-and-verification-status)
9. [Differences from the Java Plugin](#9-differences-from-the-java-plugin)
10. [Manual Testing on a Bedrock Server](#10-manual-testing-on-a-bedrock-server)
11. [Database, Backups, and Maintenance](#11-database-backups-and-maintenance)
12. [Development](#12-development)
13. [Troubleshooting](#13-troubleshooting)

---

## 1. Features

- **24- or 25-day** calendar mode; month and year are configurable (December by default), and the time zone is configurable (`Asia/Jakarta` by default).
- Day N's reward becomes available on date N. Days that have not yet unlocked cannot be claimed.
- Optional **missed-day claims**: `0` = not allowed, `N` = up to N days back **counting from today**, `-1` = unlimited.
- Two reward types: **item** (amount, name, lore, enchantments) and **command** (executed by the server console).
- Calendar GUI using Endstone's **Form API**: one button per day showing the day number, reward name, and status (Available / Missed / Already claimed / Expired / Not available yet).
- **SQLite** storage (WAL), two-phase atomic claims, resilient to restarts and crashes.
- Claim limits per **IP address** (stored as a salted hash, not the raw IP).
- Notification when a player joins if they have not claimed today's reward.
- Admin commands: `reload`, `open`, `reset`, `claim`, `preview`.
- All validation is performed **on the server**; the form only sends requests and never makes decisions.

## 2. Requirements

| Component | Details |
|---|---|
| Server | Minecraft Bedrock Dedicated Server with **Endstone**, `api_version = "0.11"` |
| Python | `requires-python >= 3.10` (follows the Python version used by Endstone) |
| Dependencies | Standard library only. On **Windows**, the `tzdata` package is required (automatically declared in package metadata) |
| Resource pack / mod | **Not** required |

If Windows reports an `unknown time zone` error, manually install `tzdata` in the Python environment used by Endstone: `pip install tzdata`.

## 3. Installation

### a. Use the prebuilt wheel

File: `dist/endstone_advent_calendar-0.1.0-py3-none-any.whl`.

1. Copy the `.whl` file into your Endstone server's **`plugins/`** folder.
2. Start the server. The plugin creates `config.toml` and `advent_calendar.db` in the **plugin data folder** (determined by Endstone; the exact location depends on your Endstone version. Find the newly created `config.toml` file).
3. Check the console log. It should contain a line similar to:
   `AdventCalendar active | month=12 ... reward=24/24 ...`.
4. Edit `config.toml`, then run `/adventcalendar admin reload`.

### b. Build from source

```bash
pip install build          # or: pip install hatchling
cd AdventCalendar
python -m build --wheel    # output: dist/*.whl
# alternative: pip wheel . --no-deps -w dist
```

The default `config.toml` is packaged with the distribution and copied to the data folder the first time the plugin is enabled (`save_default_config`). Existing files are **not** overwritten.

## 4. Configuration: `config.toml`

> Endstone uses **TOML** for plugin configuration (not YAML). Its structure and options are equivalent to the `config.yml` example in the specification.

### `[calendar]`

| Key | Default | Description |
|---|---|---|
| `year` | `0` | `0` = current year. Set a specific year, e.g. `2026`, to lock the calendar to that year (see note below) |
| `month` | `12` | Calendar month (1–12). The calendar cannot open before the 1st of this month |
| `timezone` | `"Asia/Jakarta"` | IANA time zone name. **All** dates are calculated in this time zone |
| `days` | `24` | `24` or `25` |
| `allow-expired-claims` | `0` | `0` = today only · `N` = up to N days back from today · `-1` = unlimited |
| `max-claims-per-ip` | `3` | `-1` = disabled · `>= 1` = limit (see `ip-limit-scope`) |
| `ip-limit-scope` | `"day"` | `"day"`: max N accounts per IP for the same day's reward · `"period"`: max N accounts per IP for the entire calendar · `"total"`: max N total claims per IP during the calendar |
| `ip-limit-ignored-addresses` | `["127.0.0.1","::1","localhost"]` | Addresses treated as "IP unavailable," so the IP limit does not apply |

**Example for `allow-expired-claims = 3`:** If today is the 20th, days 17, 18, 19, and 20 can be claimed; day 16 has expired.

**Note for `year = 0`:** The calendar follows the current year. On January 1 of the following year, the previous December calendar is no longer active (the new calendar is "not active yet"). If you want missed rewards to remain claimable in January, explicitly set `year` (e.g. `year = 2026`) and `allow-expired-claims = -1`.

### `[settings]`

| Key | Default | Description |
|---|---|---|
| `notify-on-join` | `true` | Remind players who have not claimed today's reward (about 3 seconds after joining) |
| `display-numbers-on-gifts` | `true` | Show a `[N]` prefix on calendar buttons |

### `[messages]`

All messages can be customized. Placeholders: `%player%`, `%day%`, `%prefix%`. The `§` color codes are supported.

Keys: `prefix`, `claim-success`, `already-claimed`, `not-unlocked`, `expired`, `calendar-not-active`, `inventory-full`, `ip-limit-reached`, `join-reminder`, `no-permission`, `unknown-command`, `no-reward`, `reward-failed`, `reward-partial`, `claim-in-progress`, `invalid-day`, `database-error`.

Missing keys use their default values.

### Validation

The configuration is validated when the plugin is enabled and whenever it is reloaded. The policy is designed to prevent server crashes:

| Problem | Result |
|---|---|
| Invalid global value (month 13, `days = 30`, invalid time zone, negative amount, etc.) | Use the default value + **ERROR** in console |
| Incomplete reward / invalid item identifier / rejected by server | Disable **that day only** + ERROR |
| Reward for a day outside `days` | Ignore + WARNING |
| Day without a valid reward | WARNING; that day cannot be claimed (shown as "Not configured") |
| `config.toml` is corrupted at startup | Plugin stays enabled without rewards + ERROR; fix it and reload |
| `config.toml` is corrupted during reload | Keep the previous configuration; notify the admin |

## 5. Configuring Rewards

Use one `[rewards.<day>]` table per day. The reward name in the GUI is taken from `name` (optional); if empty, it is generated automatically from the item (e.g. `10x Diamond`).

### Item rewards

```toml
[rewards.1]
type = "item"

[[rewards.1.items]]
identifier = "minecraft:diamond"   # Bedrock item ID; if no namespace is provided, minecraft: is assumed
amount = 10                        # 1 - 2304; amounts above the stack limit are automatically split
name = "§bChristmas Diamond"       # optional
lore = ["§7Advent Calendar - Day 1"]   # optional

[[rewards.1.items]]                # more than one item per day is allowed
identifier = "minecraft:diamond_sword"
amount = 1
enchantments = { "minecraft:sharpness" = 3, "minecraft:unbreaking" = 2 }   # optional
```

- If the **inventory does not have enough space**, all items that were already added are **removed**, and the claim is **not** recorded. The player can try again after making room in their inventory.
- Item/enchantment IDs are tested ("dry-run") when the plugin is enabled. IDs rejected by the server are reported in the console, and only that day is disabled.

### Command rewards

```toml
[rewards.2]
type = "command"
name = "16 Emerald"                # name shown in the GUI (the command itself is never shown to players)
commands = [
  "give \"%player%\" minecraft:emerald 16",
  "say %prefix% %player% claimed the reward for day %day%!",
]
```

- Commands are executed by the **server console** (`server.command_sender`), **not** by the player.
- Placeholders: `%player%`, `%day%`, `%prefix%`.
- **Always enclose `"%player%"` in quotation marks.** Bedrock player names may contain spaces. The validator warns if the name is not quoted.
- Player names are substituted only if they contain letters, numbers, spaces, `_`, `.`, and `-`. Other names cause the reward to be rejected and logged (prevents command injection).
- A leading `/` is automatically removed from commands. Multi-line commands are rejected.

### Reward failures

| Situation | Result | Is the claim recorded? |
|---|---|---|
| Everything succeeds | `OK` | Yes |
| Inventory full (items rolled back) | `INVENTORY_FULL` | **No**, can retry |
| First command fails / errors | `FAILED` (no effect) | **No**, can retry |
| Second command or later fails (an earlier command has already run) | `PARTIAL` | **Yes** (prevents duplicate rewards) + ERROR log |
| Item rollback is incomplete | `PARTIAL` | **Yes** + CRITICAL log |

For `PARTIAL`, the admin must follow up manually (fix the command, then use `reset` and `claim` again if necessary).

Limitation: the return value of `dispatch_command` only indicates that the command was found/executed; an in-game failure (e.g. a selector with no target) may not be detected.

## 6. Commands and Permissions

### Players

| Command | Function |
|---|---|
| `/adventcalendar` | Open the calendar |
| `/adventcalendar help` | Help |

### Admins

| Command | Function |
|---|---|
| `/adventcalendar admin` | Admin help |
| `/adventcalendar admin reload` | Reload `config.toml` (player data is unchanged) |
| `/adventcalendar admin open <player>` | Open the calendar for an **online** player (the player is notified that an admin opened it) |
| `/adventcalendar admin reset <player> <day>` | Reset one day's claim (active calendar) |
| `/adventcalendar admin reset <player> all` | Reset all claims for the active calendar |
| `/adventcalendar admin claim <player> <day>` | Give the reward using the same claim mechanism, **bypassing date and IP-limit checks** but **not** the "already claimed" check. The player must be online |
| `/adventcalendar admin preview` | View the calendar without giving rewards (players only; can be opened before the calendar month) |

Notes:

- Names containing spaces can be quoted or unquoted: `admin reset "Alex 7" 5` and `admin reset Alex 7 5` are equivalent.
- `reset` works for **offline** players as long as they have joined at least once since the plugin was installed (their name is recorded on join).
- Selectors (`@a`, `@p`, etc.) are **not** supported; enter a player name.
- Day numbers must be ASCII digits `1..days`. Regular players do not have a day argument.
- Subcommands do not have client-side autocomplete (a single usage `[args: message]`); use `help`.
- The console can run all admin commands except `preview` (which requires a player).

### Permissions

| Node | Default | Function |
|---|---|---|
| `adventcalendar.command` | all players | Use `/adventcalendar` |
| `adventcalendar.admin` | `op` | All `admin` subcommands |

Admin permission is checked **on the server** (`has_permission`) before admin arguments are read; players without permission receive only the `no-permission` message. If the permission check fails/errors, access is **denied**. To grant permission to non-OP players, use your server's permission system (e.g. a permission plugin) for the `adventcalendar.admin` node.

## 7. Workflow, Security, and Failure Handling

**Claim flow (all on the server thread; database on a worker thread):**

1. The player selects a day in the form → `claim` is called. The form **does not** make any decisions.
2. Read previously claimed days → validate the date, missed-claim limit, and whether a reward exists.
3. `begin_claim` ( `BEGIN IMMEDIATE` transaction): reject if already claimed/in progress/IP limit reached; if allowed, store a **`pending`** row.
4. Give the reward.
5. On success (or `PARTIAL`) → `commit_claim`; on failure → `cancel_claim` (delete the row).

**Layered duplicate-claim prevention:** one serialized worker thread; `BEGIN IMMEDIATE` transaction; `UNIQUE(uuid, year, month, day)`; `pending` status blocks repeated clicks. Tested with 12 parallel connections (exactly one succeeds) and 5 clicks in one tick (one reward).

**Crash during a claim:** leftover `pending` rows are changed to `claimed` on startup (better for the player to ask an admin for a `reset` than to receive duplicate rewards). A WARNING is logged with the player and day.

**Time:** dates are calculated from UTC time converted to the calendar's time zone, so changing the OS time zone does not shift the day. *Limitation:* if the host admin **moves the system clock forward**, the next day becomes available earlier (cannot be safely detected without an external time source); duplicate rewards are still impossible due to `UNIQUE`.

**Player object safety:** async callbacks do not retain `Player` objects; the player is looked up again by UUID. If the player has left before the reward is given, the claim is cancelled.

**IP privacy:** raw IPs are not stored; HMAC-SHA256 with a random per-database salt is stored. This is *pseudonymization*, not full anonymization: the IPv4 address space is small, so someone with the database **and** salt may be able to guess the original address. Players whose `address` is empty or included in `ip-limit-ignored-addresses` are **not** subject to IP limits (a warning is logged once).

**Servers behind a tunnel/proxy** (e.g. playit.gg): all players may appear to come from one IP. Add that address to `ip-limit-ignored-addresses` or set `max-claims-per-ip = -1`; otherwise, the IP limit may block legitimate players.

## 8. Endstone API Used and Verification Status

Source: official documentation at `endstone.dev/latest` (Plugin, Server, Player, Inventory, Permissions, Scheduler, Misc, and the tutorials *Register commands / Register event listeners / Schedule tasks*) consulted during development.

**"Documented"** means the name and signature match the documentation; it does **not** prove that behavior has been tested on a server.

| API | Used for | Status |
|---|---|---|
| `Plugin`: `api_version`, `prefix`, `commands`, `permissions`, `on_enable`, `on_disable`, `logger`, `server`, `data_folder`, `config`, `reload_config()`, `save_default_config()`, `register_events()` | Lifecycle, TOML configuration | Documented |
| Entry point `[project.entry-points."endstone"]` + `.whl` package in `plugins/` | Plugin loading | Documented (official template) |
| `on_command(sender, command, args)`, `commands` definitions (`description`, `usages`, `permissions`), `message` argument type | Commands | Documented (tutorial) |
| `permissions` with `default: True` / `"op"` | Permissions | Documented (tutorial) |
| `Permissible.has_permission(name)`, `permission_level` | Admin authorization and console | Documented |
| `@event_handler`, `PlayerJoinEvent.player` | Name recording and reminders | Documented (tutorial) |
| `server.scheduler.run_task(plugin, fn, delay=, period=)` | Drain database each tick; delayed reminders | Documented (tutorial). Behavior of `period=0` as a one-shot task **needs verification** |
| `server.online_players`, `server.dispatch_command(sender, line)`, `server.command_sender` | Find players, execute reward commands | Documented |
| `Player`: `name`, `unique_id`, `address.hostname`, `inventory`, `send_form()`, `send_message()` | Identity, IP, rewards, forms | Documented. Whether `address.hostname` contains the expected value on Bedrock **needs verification** |
| `endstone.form.ActionForm(title=, content=)`, `add_button(text, icon, on_click)` | GUI | Documented (tutorial) |
| `ItemStack(type, amount)`, `ItemType.get()`, `ItemType.max_stack_size`, `ItemStack.item_meta`, `set_item_meta()`, `ItemMeta.display_name/lore`, `ItemMeta.add_enchant(id, level, force)`, `Inventory.add_item()/remove_item()` | Item rewards | Documented. Result of `ItemType.get()` for unknown IDs **needs verification** |
| Enchantment ID format such as `minecraft:sharpness` | Enchantments | **Indirect evidence** (third-party plugin); startup dry-run reports if rejected |
| `server.plugin_manager.disable_plugin(plugin)` | Disable plugin if DB fails to open | `PluginManager.disable_plugin` is documented; access through `server.plugin_manager` is based on a third-party example |
| `server.item_factory.get_item_meta()` | Fallback if `item_meta` is empty | `ItemFactory.get_item_meta` is documented; access through `server.item_factory` is **not verified** (fallback path only) |
| `task.cancel()` | Stop periodic task on disable | Wrapped in try/except; Endstone also stops plugin tasks when disabled |

Python standard library: `sqlite3`, `zoneinfo`, `threading`, `queue`, `hmac`, `hashlib`, `ipaddress`.

## 9. Differences from the Java Plugin

This comparison is based on the project specification, not on an examination of the original Java plugin's code.

| Aspect | Java plugin | This Endstone version |
|---|---|---|
| GUI | Chest inventory with slots | **Bedrock Form**: vertical list of buttons (Form API has no inventory slots/grid). No item icons on buttons |
| Configuration | `config.yml` | `config.toml` (Endstone's default configuration format) |
| Subcommand autocomplete | Available (Bukkit) | Not available (single usage `[args: message]`); use `help` |
| Claim confirmation | — | Day detail screen with a "Claim Reward" button (two-button ActionForm) |
| Storage | — | Required SQLite (WAL), two-phase atomic claims |
| IP limit | Player IP address | Depends on `player.address`; unavailable/ignored → no limit applies |
| Reward placeholders | Follows Java plugin | `%player%`, `%day%`, `%prefix%` only |
| Other plugin dependencies | May exist | None |

Other features in Java plugin 1.5.6 that are not listed in the specification have not been implemented.

## 10. Manual Testing on a Bedrock Server

Perform the tests in order on a **test server**. To simulate December during another month, set `month` to the current month and `allow-expired-claims = -1` in `config.toml`, then run `admin reload`.

**A. Startup**
1. Install the wheel and start the server. ✔ Log: `AdventCalendar active | ... reward=24/24`; no ERROR.
2. ✔ `config.toml` and `advent_calendar.db` are created.
3. If an `unknown item` ERROR appears for an item that should be valid, record its ID (check the Bedrock item ID spelling).
4. Add an enchantment to one reward and reload. ✔ No `enchantment rejected` error. If one appears, the enchantment ID format needs to be adjusted.

**B. Commands and permissions**
5. As a regular player: `/adventcalendar` → form opens. `/adventcalendar help` → help appears.
6. As a regular player: `/adventcalendar admin reload` → only the "no permission" message.
7. As OP/console: `/adventcalendar admin` → admin help. Try a name containing spaces, both quoted and unquoted.
8. ✔ Confirm that the `message` argument receives the entire remaining line (if a subcommand is not recognized, record how `args` behaves).

**C. Item claims**
9. Open the calendar, select today's day → detail screen → **Claim Reward**. ✔ Item is added, success message appears, status changes to "Already claimed".
10. Claim again → ✔ rejected; no additional item.
11. **Fill the inventory**, then claim another day → ✔ inventory-full message, claim not recorded; clear space and claim again → succeeds.
12. ✔ **Items are not added to armor slots** (e.g. a diamond reward when the helmet slot is empty). *(`PlayerInventory` includes armor slots; report this if an item is equipped in an armor slot.)*
13. Reward with `name`/`lore` → ✔ appears on the item.

**D. Command claims**
14. Claim a command-type day → ✔ command runs, `say` message appears, and player names containing spaces work correctly.
15. Change one command to an invalid command (`not_a_command`) and claim → ✔ fails and is not recorded; make the second command invalid → `PARTIAL`.

**E. Dates**
16. Click a day that has not arrived → ✔ no Claim Reward button; forced claiming through the GUI is impossible.
17. Test `allow-expired-claims` values `0`, `3`, and `-1` → ✔ behavior matches the rules for today.
18. Set `month` to next month → ✔ "Calendar not active".

**F. IP limits**
19. Two accounts on the same network, `max-claims-per-ip = 1` → ✔ the second account is rejected **only if** the real IP is detected. If the server is behind a tunnel and the limit does not work or blocks everyone, configure `ip-limit-ignored-addresses`.
20. Check the log: a WARNING `Player IP unavailable` appears if `address` is empty.

**G. Admin**
21. `admin claim <player> <day>` for a locked day → ✔ reward is given; repeat → "already claimed".
22. `admin reset <player> <day>` and `all` → ✔ the player can claim again. Test with an offline player.
23. `admin open <player>` → ✔ player receives a message and the form opens.
24. `admin preview` → ✔ PREVIEW banner appears; no claim button.

**H. Stability**
25. Join the server without having claimed today's reward → ✔ reminder appears (about 3 seconds later). If it does not appear, the join message may have been sent too early; increase the delay in `claim_service.py` (`self._later(remind, 60)`).
26. Restart the server → ✔ claims remain saved; no duplicate rewards.
27. Stop the server (`stop`) while a claim is in progress → ✔ no log errors; after startup, no `pending` WARNING.
28. Corrupt `config.toml` (e.g. `[[[`) → run `admin reload` → ✔ previous configuration remains in use; server stays running.

## 11. Database, Backups, and Maintenance

The `advent_calendar.db` file (plus `-wal`/`-shm` while the server is running) is in the plugin data folder.

| Table | Contents |
|---|---|
| `claims` | `uuid`, `player_name`, `year`, `month`, `day`, `status` (`pending`/`claimed`), `claim_date`, `claimed_at` (UTC epoch), `ip_hash`; `UNIQUE(uuid, year, month, day)` |
| `players` | `uuid`, `name`, `last_seen` (for resetting offline players) |
| `meta` | `schema_version`, `ip_salt` |

- **Backup:** stop the server, then copy `advent_calendar.db` **along with** `-wal` and `-shm` if present; or use `sqlite3 advent_calendar.db ".backup backup.db"`.
- **View claims:** `sqlite3 advent_calendar.db "SELECT player_name, day, status, claim_date FROM claims ORDER BY claimed_at DESC LIMIT 20;"`
- **Reset the entire calendar:** stop the server and delete the database rows/file (player data will be permanently lost).
- Databases from newer plugin versions are rejected (`schema_version` is higher).

## 12. Development

```
AdventCalendar/
├── pyproject.toml
├── README.md
├── dist/                      # built wheel
├── src/endstone_advent_calendar/
│   ├── __init__.py            # exports AdventCalendarPlugin (entry point)
│   ├── plugin.py              # assembler, lifecycle, events, commands
│   ├── claim_service.py       # claim flow, admin actions, join reminder
│   ├── calendar_manager.py    # dates, time zones, day status, claim rules
│   ├── reward_manager.py      # item/command rewards, rollback
│   ├── database.py            # SQLite + async worker thread
│   ├── form_manager.py        # ActionForm GUI
│   ├── command_manager.py     # command definitions, parser, authorization
│   ├── config_validator.py    # config.toml validation
│   ├── utils.py               # placeholders, IP, time zones, dates
│   └── config.toml            # default configuration (packaged in wheel)
└── tests/                     # 162 unit tests + fake Endstone API model
```

The structure uses the `src/` layout required by the Endstone entry point (not the Bukkit/Paper plugin pattern).

```bash
python -m unittest discover -s tests     # from the AdventCalendar folder
```

Tests run without a server because the `endstone` module is stubbed in `tests/conftest.py` and `tests/fakes.py`. The fake model imitates **documented** semantics; passing tests is not a substitute for testing on a server (section 10).

## 13. Troubleshooting

| Symptom | Possible cause / solution |
|---|---|
| `Calendar not active` | `month`/`year` in the config has not been reached according to the calendar time zone; check `timezone` |
| All days show "Not configured" | Rewards are invalid/missing; check `[config]` ERROR/WARNING messages in the console |
| `unknown time zone` | Time zone is misspelled, or on Windows run `pip install tzdata` |
| `unknown item: ...` | Item identifier is incorrect or unavailable in your Bedrock server version |
| All players hit the `IP claim limit` | Server is behind a tunnel/proxy; configure `ip-limit-ignored-addresses` or set `max-claims-per-ip = -1` |
| Player says they did not receive a reward after a crash | Check for the `Crash-leftover 'pending' claim` WARNING; use `admin reset` then `admin claim` |
| CRITICAL log `database operation ... FAILED` | Disk full/file permissions; check the data folder. Claim rows may be stuck → use `admin reset` |
| Admin cannot use admin commands | Grant the `adventcalendar.admin` node or make the player OP |

---

License: MIT (declared in `pyproject.toml`; add a `LICENSE` file if the plugin is published).
