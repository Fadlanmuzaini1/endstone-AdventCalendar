"""Logika kalender: tanggal, zona waktu, status hari, dan aturan klaim.

Murni (tanpa Endstone). Semua keputusan tanggal ada di sini, dan SELALU
dihitung di zona waktu kalender, bukan zona waktu mesin host:
waktu diambil sebagai UTC lalu dikonversi, sehingga mengganti zona waktu OS
tidak menggeser hari. Duplikasi klaim dicegah terpisah oleh UNIQUE di database.

Keterbatasan yang didokumentasikan: bila jam sistem (UTC) dimajukan oleh
admin host, hari berikutnya ikut terbuka lebih awal. Itu tidak bisa dideteksi
dengan aman tanpa sumber waktu eksternal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone, tzinfo
from enum import Enum
from typing import Callable, Collection

from endstone_advent_calendar.config_validator import CalendarSettings
from endstone_advent_calendar.utils import resolve_timezone


class DayStatus(Enum):
    CLAIMED = "claimed"        # sudah diklaim
    AVAILABLE = "available"    # hari ini, belum diklaim
    MISSED = "missed"          # lewat, masih dalam batas klaim terlewat
    EXPIRED = "expired"        # lewat, di luar batas
    LOCKED = "locked"          # belum terbuka (atau kalender belum aktif)


class ClaimDenial(Enum):
    NOT_ACTIVE = "calendar-not-active"
    INVALID_DAY = "invalid-day"
    NO_REWARD = "no-reward"
    ALREADY_CLAIMED = "already-claimed"
    NOT_UNLOCKED = "not-unlocked"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ClaimCheck:
    allowed: bool
    denial: ClaimDenial | None = None


class CalendarManager:
    def __init__(
        self,
        settings: CalendarSettings,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._settings = settings
        self._tz: tzinfo = resolve_timezone(settings.timezone)[0]

    # ------------------------------------------------------------- settings
    @property
    def settings(self) -> CalendarSettings:
        return self._settings

    def update_settings(self, settings: CalendarSettings) -> None:
        """Dipakai saat reload config. Tidak menyentuh data pemain."""
        self._settings = settings
        self._tz = resolve_timezone(settings.timezone)[0]

    # ----------------------------------------------------------------- time
    def now(self) -> datetime:
        n = self._clock()
        if n.tzinfo is None:  # jaga-jaga: anggap UTC
            n = n.replace(tzinfo=timezone.utc)
        return n.astimezone(self._tz)

    def today(self) -> date:
        return self.now().date()

    def calendar_year(self, today: date | None = None) -> int:
        """Tahun kalender: nilai config bila diisi, jika 0 -> tahun berjalan."""
        return self._settings.year or (today or self.today()).year

    def period(self, today: date | None = None) -> tuple[int, int]:
        """(tahun, bulan) kalender aktif -> dipakai sebagai kunci database."""
        return self.calendar_year(today), self._settings.month

    # ---------------------------------------------------------------- dates
    def day_date(self, day: int, today: date | None = None) -> date:
        return date(self.calendar_year(today), self._settings.month, day)

    def is_valid_day(self, day: int) -> bool:
        return isinstance(day, int) and not isinstance(day, bool) and 1 <= day <= self._settings.days

    def is_active(self, today: date | None = None) -> bool:
        """Kalender sudah boleh dibuka (tanggal >= tanggal 1 bulan kalender)."""
        today = today or self.today()
        return today >= date(self.calendar_year(today), self._settings.month, 1)

    def todays_day(self, today: date | None = None) -> int | None:
        """Nomor hari kalender untuk hari ini, atau None bila di luar bulan/rentang."""
        today = today or self.today()
        year, month = self.period(today)
        if today.year == year and today.month == month and 1 <= today.day <= self._settings.days:
            return today.day
        return None

    def _elapsed(self, day: int, today: date) -> int:
        """Selisih hari: >0 sudah lewat, 0 hari ini, <0 belum tiba."""
        return (today - self.day_date(day, today)).days

    def _within_window(self, elapsed: int) -> bool:
        """Apakah hari yang sudah lewat `elapsed` hari lalu masih boleh diklaim.

        Dihitung dari HARI INI: N=3 pada tanggal 20 -> hari 17..20 boleh.
        """
        limit = self._settings.allow_expired_claims
        if elapsed <= 0:
            return True
        if limit == -1:
            return True
        return elapsed <= limit  # limit 0 -> hanya hari ini

    # --------------------------------------------------------------- status
    def status(self, day: int, claimed: bool, today: date | None = None) -> DayStatus:
        today = today or self.today()
        if claimed:
            return DayStatus.CLAIMED
        if not self.is_active(today):
            return DayStatus.LOCKED
        elapsed = self._elapsed(day, today)
        if elapsed < 0:
            return DayStatus.LOCKED
        if elapsed == 0:
            return DayStatus.AVAILABLE
        return DayStatus.MISSED if self._within_window(elapsed) else DayStatus.EXPIRED

    def statuses(self, claimed_days: Collection[int],
                 today: date | None = None) -> dict[int, DayStatus]:
        today = today or self.today()
        return {d: self.status(d, d in claimed_days, today)
                for d in range(1, self._settings.days + 1)}

    # ---------------------------------------------------------------- claim
    def check_claim(
        self,
        day: int,
        claimed: bool,
        *,
        has_reward: bool = True,
        force: bool = False,
        today: date | None = None,
    ) -> ClaimCheck:
        """Validasi server-side sebuah klaim. `force` (admin) melewati cek
        tanggal/kedaluwarsa tetapi TIDAK melewati 'sudah diklaim'."""
        today = today or self.today()
        if not self.is_valid_day(day):
            return ClaimCheck(False, ClaimDenial.INVALID_DAY)
        if claimed:
            return ClaimCheck(False, ClaimDenial.ALREADY_CLAIMED)
        if not has_reward:
            return ClaimCheck(False, ClaimDenial.NO_REWARD)
        if force:
            return ClaimCheck(True)
        if not self.is_active(today):
            return ClaimCheck(False, ClaimDenial.NOT_ACTIVE)
        elapsed = self._elapsed(day, today)
        if elapsed < 0:
            return ClaimCheck(False, ClaimDenial.NOT_UNLOCKED)
        if not self._within_window(elapsed):
            return ClaimCheck(False, ClaimDenial.EXPIRED)
        return ClaimCheck(True)

    def claimable_days(self, claimed_days: Collection[int],
                       today: date | None = None) -> list[int]:
        """Hari yang saat ini boleh diklaim pemain (terurut)."""
        today = today or self.today()
        return [d for d in range(1, self._settings.days + 1)
                if self.check_claim(d, d in claimed_days, today=today).allowed]
