"""Fungsi bantu murni (tanpa dependensi Endstone, agar mudah diuji)."""

from __future__ import annotations

import ipaddress
import re
from datetime import timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_PLACEHOLDER_RE = re.compile(r"%(player|day|prefix)%")
# Gamertag Bedrock: huruf, angka, spasi, underscore. '.' dan '-' diizinkan longgar.
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9 _.\-]{1,32}$")


def apply_placeholders(
    text: str,
    *,
    player: str | None = None,
    day: int | None = None,
    prefix: str | None = None,
) -> str:
    """Ganti %player%, %day%, %prefix%. Placeholder yang tidak diberikan dibiarkan."""
    values = {
        "player": player,
        "day": None if day is None else str(day),
        "prefix": prefix,
    }

    def _sub(match: re.Match[str]) -> str:
        value = values[match.group(1)]
        return match.group(0) if value is None else value

    return _PLACEHOLDER_RE.sub(_sub, text)


def safe_player_name(name: str) -> str | None:
    """Kembalikan nama jika aman disisipkan ke command, selain itu None.

    Mencegah nama aneh (kutip, baris baru, dll.) merusak/menyisipkan command.
    """
    return name if isinstance(name, str) and _SAFE_NAME_RE.match(name) else None


def resolve_timezone(name: str) -> tuple[tzinfo, bool]:
    """Kembalikan (tzinfo, berhasil). Gagal -> UTC dan False.

    Di Windows zoneinfo butuh paket `tzdata`; bila tidak ada kita jatuh ke UTC.
    """
    try:
        return ZoneInfo(name), True
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return timezone.utc, False


def describe_delta(delta: timedelta) -> str:
    """Format durasi singkat untuk pesan (mis. '3 jam 5 menit')."""
    total = max(0, int(delta.total_seconds()))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days} hari")
    if hours:
        parts.append(f"{hours} jam")
    if minutes or not parts:
        parts.append(f"{minutes} menit")
    return " ".join(parts)


def normalize_ip(raw: object, ignored: tuple[str, ...] | frozenset[str] = ()) -> str | None:
    """Normalisasi alamat IP dari Endstone; None bila tidak tersedia/tak bisa dipakai.

    Menangani 'ip:port', '[ipv6]:port', IPv4-mapped IPv6, dan daftar alamat yang
    diabaikan (mis. 127.0.0.1 untuk server di belakang tunnel/proxy, di mana
    semua pemain tampak berasal dari satu IP).
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    ignored_set = {i.strip().lower() for i in ignored}
    if not text or text in ignored_set:
        return None
    if text.startswith("["):
        end = text.find("]")
        if end > 0:
            text = text[1:end]
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_unspecified:
        return None
    result = str(addr)
    return None if result in ignored_set else result


_MONTHS_ID = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
              "Agustus", "September", "Oktober", "November", "Desember")


def format_date_id(d) -> str:
    """date -> '10 Desember 2026' (tanpa bergantung pada locale sistem)."""
    return f"{d.day} {_MONTHS_ID[d.month - 1]} {d.year}"
