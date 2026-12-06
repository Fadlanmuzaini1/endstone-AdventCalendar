"""Validasi config.toml -> objek PluginConfig yang bertipe.

Kebijakan kegagalan (agar server tidak crash):
  * Nilai global tidak valid  -> pakai default + catat ERROR.
  * Reward tidak valid        -> reward hari itu dinonaktifkan + catat ERROR.
  * Reward hari > calendar.days -> diabaikan + catat WARNING.
Modul ini tidak mengimpor Endstone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Union

from endstone_advent_calendar.utils import resolve_timezone

DEFAULT_MESSAGES: dict[str, str] = {
    "prefix": "§a[Advent Calendar]§r",
    "claim-success": "§aHadiah hari %day% berhasil diklaim!",
    "already-claimed": "§cHadiah ini sudah diklaim.",
    "not-unlocked": "§cHadiah ini belum tersedia.",
    "expired": "§cHadiah ini sudah kedaluwarsa.",
    "calendar-not-active": "§cKalender belum aktif. Kembali lagi nanti!",
    "inventory-full": "§cInventory kamu penuh! Kosongkan dulu lalu coba lagi.",
    "ip-limit-reached": "§cBatas klaim untuk alamat IP ini sudah tercapai.",
    "join-reminder": "§eHai %player%! Hadiah hari ke-%day% menunggumu. Ketik §6/adventcalendar",
    "no-permission": "§cKamu tidak punya izin untuk perintah ini.",
    "unknown-command": "§cPerintah tidak dikenal. Ketik §e/adventcalendar help",
    "no-reward": "§cHadiah hari ini belum dikonfigurasi. Hubungi admin.",
    "reward-failed": "§cGagal memberikan hadiah. Coba lagi atau hubungi admin.",
    "reward-partial": "§eHadiah hari %day% diproses sebagian. Mohon hubungi admin.",
    "claim-in-progress": "§eKlaim sedang diproses, mohon tunggu sebentar.",
    "invalid-day": "§cHari tidak valid.",
    "database-error": "§cTerjadi masalah pada penyimpanan data. Hubungi admin.",
}

IP_LIMIT_SCOPES = ("day", "period", "total")
MAX_ITEM_AMOUNT = 2304  # 36 slot x 64
MAX_COMMAND_LEN = 500
_IDENT_RE = re.compile(r"^[a-z0-9_.\-]+:[a-z0-9_.\-/]+$")
_KNOWN_PLACEHOLDERS = {"player", "day", "prefix"}
_ANY_PLACEHOLDER_RE = re.compile(r"%([A-Za-z0-9_]+)%")
_UNQUOTED_PLAYER_RE = re.compile(r'(?<!")%player%(?!")')


@dataclass(frozen=True)
class CalendarSettings:
    year: int = 0
    month: int = 12
    timezone: str = "Asia/Jakarta"
    days: int = 24
    allow_expired_claims: int = 0
    max_claims_per_ip: int = 3
    ip_limit_scope: str = "day"
    ip_limit_ignored: tuple[str, ...] = ("127.0.0.1", "::1", "localhost")


@dataclass(frozen=True)
class GeneralSettings:
    notify_on_join: bool = True
    display_numbers: bool = True


@dataclass(frozen=True)
class ItemSpec:
    identifier: str
    amount: int
    name: str | None = None
    lore: tuple[str, ...] = ()
    enchantments: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class ItemReward:
    items: tuple[ItemSpec, ...]
    display_name: str | None = None


@dataclass(frozen=True)
class CommandReward:
    commands: tuple[str, ...]
    display_name: str | None = None


Reward = Union[ItemReward, CommandReward]


@dataclass(frozen=True)
class PluginConfig:
    calendar: CalendarSettings
    settings: GeneralSettings
    messages: Mapping[str, str]
    rewards: Mapping[int, Reward]


@dataclass
class ValidationResult:
    config: PluginConfig
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ----------------------------------------------------------------- helpers
def _table(raw: Any, key: str, errors: list[str]) -> dict[str, Any]:
    value = raw.get(key, {}) if isinstance(raw, dict) else {}
    if not isinstance(value, dict):
        errors.append(f"[{key}] harus berupa tabel; memakai default.")
        return {}
    return value


def _int(table: dict, key: str, path: str, default: int, lo: int | None,
         hi: int | None, errors: list[str]) -> int:
    if key not in table:
        return default
    v = table[key]
    if isinstance(v, bool) or not isinstance(v, int):
        errors.append(f"{path}: harus bilangan bulat (nilai: {v!r}); memakai {default}.")
        return default
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        errors.append(f"{path}: {v} di luar rentang [{lo}, {hi}]; memakai {default}.")
        return default
    return v


def _bool(table: dict, key: str, path: str, default: bool, errors: list[str]) -> bool:
    if key not in table:
        return default
    v = table[key]
    if not isinstance(v, bool):
        errors.append(f"{path}: harus true/false (nilai: {v!r}); memakai {default}.")
        return default
    return v


def _check_placeholders(text: str, where: str, warnings: list[str]) -> None:
    for name in _ANY_PLACEHOLDER_RE.findall(text):
        if name not in _KNOWN_PLACEHOLDERS:
            warnings.append(f"{where}: placeholder tidak dikenal %{name}% (tidak akan diganti).")


# ----------------------------------------------------------------- rewards
def _parse_item_reward(day: int, table: dict, errors: list[str]) -> ItemReward | None:
    path = f"rewards.{day}"
    raw_items = table.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        errors.append(f"{path}: type=item membutuhkan daftar [[{path}.items]] yang tidak kosong.")
        return None
    specs: list[ItemSpec] = []
    for i, entry in enumerate(raw_items, 1):
        p = f"{path}.items[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{p}: harus berupa tabel.")
            return None
        ident = entry.get("identifier")
        if not isinstance(ident, str) or not ident.strip():
            errors.append(f"{p}: 'identifier' wajib diisi (mis. minecraft:diamond).")
            return None
        ident = ident.strip().lower()
        if ":" not in ident:
            ident = f"minecraft:{ident}"
        if not _IDENT_RE.match(ident):
            errors.append(f"{p}: identifier tidak valid: {ident!r}.")
            return None
        amount = entry.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= MAX_ITEM_AMOUNT:
            errors.append(f"{p}: 'amount' harus bilangan bulat 1-{MAX_ITEM_AMOUNT} (nilai: {amount!r}).")
            return None
        name = entry.get("name")
        if name is not None and not isinstance(name, str):
            errors.append(f"{p}: 'name' harus teks.")
            return None
        lore = entry.get("lore", [])
        if not isinstance(lore, list) or not all(isinstance(x, str) for x in lore):
            errors.append(f"{p}: 'lore' harus daftar teks.")
            return None
        raw_ench = entry.get("enchantments", {})
        if not isinstance(raw_ench, dict):
            errors.append(f"{p}: 'enchantments' harus tabel, mis. {{ \"minecraft:sharpness\" = 3 }}.")
            return None
        ench: list[tuple[str, int]] = []
        for eid, lvl in raw_ench.items():
            eid_n = eid.strip().lower() if isinstance(eid, str) else ""
            if eid_n and ":" not in eid_n:
                eid_n = f"minecraft:{eid_n}"
            if not _IDENT_RE.match(eid_n):
                errors.append(f"{p}.enchantments: ID tidak valid {eid!r}.")
                return None
            if isinstance(lvl, bool) or not isinstance(lvl, int) or not 1 <= lvl <= 255:
                errors.append(f"{p}.enchantments.{eid}: level harus bilangan bulat 1-255 (nilai: {lvl!r}).")
                return None
            ench.append((eid_n, lvl))
        specs.append(ItemSpec(ident, amount, name, tuple(lore), tuple(ench)))
    return ItemReward(tuple(specs))


def _parse_command_reward(day: int, table: dict, errors: list[str],
                          warnings: list[str]) -> CommandReward | None:
    path = f"rewards.{day}"
    raw = table.get("commands")
    if not isinstance(raw, list) or not raw:
        errors.append(f"{path}: type=command membutuhkan 'commands' (daftar teks, tidak kosong).")
        return None
    cmds: list[str] = []
    for i, c in enumerate(raw, 1):
        p = f"{path}.commands[{i}]"
        if not isinstance(c, str) or not c.strip():
            errors.append(f"{p}: command harus teks tidak kosong.")
            return None
        c = c.strip().lstrip("/").strip()
        if not c or "\n" in c or "\r" in c or len(c) > MAX_COMMAND_LEN:
            errors.append(f"{p}: command kosong, multi-baris, atau > {MAX_COMMAND_LEN} karakter.")
            return None
        _check_placeholders(c, p, warnings)
        if _UNQUOTED_PLAYER_RE.search(c):
            warnings.append(
                f'{p}: %player% tanpa tanda kutip. Nama pemain Bedrock bisa mengandung spasi; '
                f'gunakan "%player%".'
            )
        cmds.append(c)
    return CommandReward(tuple(cmds))


# -------------------------------------------------------------------- main
def validate_config(raw: Any) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        errors.append("Config kosong/rusak; memakai semua nilai default.")
        raw = {}

    # [calendar]
    t = _table(raw, "calendar", errors)
    d = CalendarSettings()
    year = _int(t, "year", "calendar.year", d.year, 0, 9999, errors)
    if year != 0 and year < 2000:
        errors.append(f"calendar.year: {year} tidak masuk akal; memakai 0 (tahun berjalan).")
        year = 0
    month = _int(t, "month", "calendar.month", d.month, 1, 12, errors)
    days = _int(t, "days", "calendar.days", d.days, 24, 25, errors)
    if "days" in t and t["days"] not in (24, 25):
        errors.append(f"calendar.days: hanya 24 atau 25 (nilai: {t['days']!r}); memakai {d.days}.")
        days = d.days
    expired = _int(t, "allow-expired-claims", "calendar.allow-expired-claims",
                   d.allow_expired_claims, -1, 3660, errors)
    ip_max = _int(t, "max-claims-per-ip", "calendar.max-claims-per-ip",
                  d.max_claims_per_ip, -1, 1000, errors)
    if ip_max == 0:
        errors.append("calendar.max-claims-per-ip: 0 tidak valid (gunakan -1 untuk nonaktif atau >= 1); memakai -1.")
        ip_max = -1
    scope = t.get("ip-limit-scope", d.ip_limit_scope)
    if scope not in IP_LIMIT_SCOPES:
        errors.append(f"calendar.ip-limit-scope: {scope!r} tidak valid; pilih salah satu dari "
                      f"{', '.join(IP_LIMIT_SCOPES)}. Memakai {d.ip_limit_scope!r}.")
        scope = d.ip_limit_scope
    ignored = t.get("ip-limit-ignored-addresses", list(d.ip_limit_ignored))
    if not isinstance(ignored, list) or not all(isinstance(x, str) for x in ignored):
        errors.append("calendar.ip-limit-ignored-addresses: harus daftar teks; memakai default.")
        ignored = list(d.ip_limit_ignored)
    tz_name = t.get("timezone", d.timezone)
    if not isinstance(tz_name, str) or not resolve_timezone(tz_name)[1]:
        errors.append(
            f"calendar.timezone: zona waktu tidak dikenal {tz_name!r}. "
            f"Di Windows pastikan paket 'tzdata' terpasang. Memakai {d.timezone}."
        )
        tz_name = d.timezone
        if not resolve_timezone(tz_name)[1]:
            errors.append("Zona waktu bawaan juga tidak tersedia; sementara memakai UTC.")
    calendar = CalendarSettings(year, month, tz_name, days, expired, ip_max, scope, tuple(ignored))

    # [settings]
    s = _table(raw, "settings", errors)
    general = GeneralSettings(
        notify_on_join=_bool(s, "notify-on-join", "settings.notify-on-join", True, errors),
        display_numbers=_bool(s, "display-numbers-on-gifts", "settings.display-numbers-on-gifts", True, errors),
    )

    # [messages]
    m = _table(raw, "messages", errors)
    messages = dict(DEFAULT_MESSAGES)
    for key, value in m.items():
        if isinstance(value, str):
            messages[key] = value
        else:
            errors.append(f"messages.{key}: harus teks; memakai default.")
    for key, value in messages.items():
        _check_placeholders(value, f"messages.{key}", warnings)

    # [rewards]
    r = _table(raw, "rewards", errors)
    rewards: dict[int, Reward] = {}
    for key, table in r.items():
        try:
            day = int(key)
        except (TypeError, ValueError):
            errors.append(f"rewards.{key}: nama tabel harus nomor hari (1-25).")
            continue
        if not 1 <= day <= 25:
            errors.append(f"rewards.{day}: hari harus 1-25.")
            continue
        if day > days:
            warnings.append(f"rewards.{day}: diabaikan karena calendar.days = {days}.")
            continue
        if not isinstance(table, dict):
            errors.append(f"rewards.{day}: harus berupa tabel.")
            continue
        rtype = table.get("type")
        display_name = table.get("name")
        if display_name is not None and not isinstance(display_name, str):
            errors.append(f"rewards.{day}.name: harus teks; diabaikan.")
            display_name = None
        parsed: Reward | None = None
        if rtype == "item":
            parsed = _parse_item_reward(day, table, errors)
        elif rtype == "command":
            parsed = _parse_command_reward(day, table, errors, warnings)
        else:
            errors.append(f"rewards.{day}: 'type' harus \"item\" atau \"command\" (nilai: {rtype!r}).")
        if parsed is not None:
            rewards[day] = replace(parsed, display_name=display_name)
    for day in range(1, days + 1):
        if day not in rewards:
            warnings.append(f"rewards.{day}: tidak ada reward valid; hari ini tidak dapat diklaim.")

    return ValidationResult(PluginConfig(calendar, general, messages, rewards), errors, warnings)
