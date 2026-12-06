"""GUI kalender berbasis Form API Endstone.

CATATAN: Form Bedrock TIDAK punya slot inventory seperti GUI chest di plugin
Java. Kalender ditampilkan sebagai ActionForm: daftar vertikal tombol (satu
per hari), tiap tombol berisi nomor, status, dan nama hadiah.

FormManager hanya MENAMPILKAN dan meneruskan permintaan. Ia tidak pernah
memberi hadiah dan tidak menyimpan status klaim. Semua klik diteruskan ke
`FormActions` (diimplementasikan plugin di Tahap 7) yang memvalidasi ulang
di server dan membaca status terbaru dari database.

Konfirmasi memakai ActionForm dua tombol dengan on_click masing-masing
(bukan MessageForm) agar tidak bergantung pada konvensi indeks tombol.
"""

from __future__ import annotations

from typing import Any, Callable, Collection, Protocol

from endstone.form import ActionForm

from endstone_advent_calendar.calendar_manager import CalendarManager, DayStatus
from endstone_advent_calendar.config_validator import CommandReward, ItemReward, PluginConfig
from endstone_advent_calendar.reward_manager import RewardManager, humanize_identifier
from endstone_advent_calendar.utils import format_date_id

TITLE = "§l§cAdvent §aCalendar"

# Label & warna status. Kunci 'no-reward' dipakai bila hari belum punya hadiah valid.
STATUS_TEXT: dict[str, str] = {
    DayStatus.AVAILABLE.value: "§aTersedia",
    DayStatus.MISSED.value: "§6Terlewat (masih bisa diklaim)",
    DayStatus.CLAIMED.value: "§2Sudah diklaim",
    DayStatus.EXPIRED.value: "§cKedaluwarsa",
    DayStatus.LOCKED.value: "§7Belum tersedia",
    "no-reward": "§8Belum diatur",
}

BTN_CLAIM = "§l§aAmbil Hadiah"
BTN_BACK = "Kembali ke Kalender"
BTN_CLOSE = "Tutup"


class FormActions(Protocol):
    """Diimplementasikan oleh plugin. Dipanggil di thread server."""

    def open_calendar(self, player: Any, preview: bool = False) -> None: ...
    def open_day(self, player: Any, day: int, preview: bool = False) -> None: ...
    def claim(self, player: Any, day: int) -> None: ...


class FormManager:
    def __init__(self, calendar: CalendarManager, rewards: RewardManager,
                 get_config: Callable[[], PluginConfig], actions: FormActions,
                 logger: Any) -> None:
        self._cal = calendar
        self._rewards = rewards
        self._config = get_config
        self._actions = actions
        self._log = logger

    # ------------------------------------------------------------- helpers
    def _safe(self, fn: Callable[..., None]) -> Callable[..., None]:
        """Bungkus callback form agar error tidak merambat ke Endstone."""
        def wrapper(*args: Any) -> None:
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001
                self._log.error(f"AdventCalendar: error pada callback form: {exc!r}")
        return wrapper

    def _status_key(self, day: int, status: DayStatus) -> str:
        if status is not DayStatus.CLAIMED and not self._rewards.has_reward(day):
            return "no-reward"
        return status.value

    def _statuses(self, claimed: Collection[int], preview: bool) -> dict[int, DayStatus]:
        return self._cal.statuses(frozenset() if preview else claimed)

    # ----------------------------------------------------------- calendar
    def build_calendar(self, claimed: Collection[int], preview: bool = False) -> ActionForm:
        cfg = self._config()
        today = self._cal.today()
        statuses = self._statuses(claimed, preview)
        days = self._cal.settings.days

        lines: list[str] = []
        if preview:
            lines.append("§e[MODE PREVIEW] §7Hadiah tidak akan diberikan.")
        lines.append(f"§7Hari ini: §f{format_date_id(today)}")
        if not self._cal.is_active(today):
            lines.append(f"§cKalender dibuka pada {format_date_id(self._cal.day_date(1, today))}.")
        elif not preview:
            done = sum(1 for d in range(1, days + 1) if d in claimed)
            lines.append(f"§7Diklaim: §f{done}/{days}")
        lines.append("§7Pilih sebuah hari untuk melihat hadiahnya.")

        form = ActionForm(title=TITLE, content="\n".join(lines))
        for day in range(1, days + 1):
            status_key = self._status_key(day, statuses[day])
            head = (f"§l[{day}] Hadiah Hari {day}§r" if cfg.settings.display_numbers
                    else "§lHadiah§r")
            text = f"{head} §8— {STATUS_TEXT[status_key]}\n§r§7{self._rewards.describe(day)}"
            form.add_button(text, on_click=self._safe(
                lambda player, d=day: self._actions.open_day(player, d, preview)))
        return form

    def show_calendar(self, player: Any, claimed: Collection[int], preview: bool = False) -> None:
        player.send_form(self.build_calendar(claimed, preview))

    # ------------------------------------------------------------- detail
    def _reward_lines(self, day: int) -> list[str]:
        reward = self._rewards.get_reward(day)
        if isinstance(reward, ItemReward):
            return [f"§f- {s.amount}x {s.name or humanize_identifier(s.identifier)}"
                    for s in reward.items]
        if isinstance(reward, CommandReward):
            # Isi command sengaja tidak ditampilkan ke pemain.
            return [f"§f- {reward.display_name or 'Hadiah kejutan'}"]
        return ["§8- Belum diatur"]

    def build_day_detail(self, day: int, claimed: Collection[int], preview: bool = False) -> ActionForm:
        today = self._cal.today()
        status = self._cal.status(day, day in claimed and not preview, today)
        key = self._status_key(day, status)
        date_text = format_date_id(self._cal.day_date(day, today))

        lines = []
        if preview:
            lines.append("§e[MODE PREVIEW]")
        lines += [f"§l§fHari {day} §r§7({date_text})", "", "§7Hadiah:", *self._reward_lines(day), "",
                  f"§7Status: {STATUS_TEXT[key]}"]
        if key == DayStatus.LOCKED.value:
            if self._cal.is_active(today):
                lines.append(f"§7Terbuka pada {date_text}.")
            else:
                lines.append(f"§7Kalender dibuka pada {format_date_id(self._cal.day_date(1, today))}.")
        elif key == DayStatus.MISSED.value:
            ago = (today - self._cal.day_date(day, today)).days
            lines.append(f"§7Terlewat {ago} hari yang lalu.")
        elif key == DayStatus.EXPIRED.value:
            lines.append("§7Batas waktu klaim hari ini sudah habis.")

        form = ActionForm(title=f"{TITLE} §r§7- Hari {day}", content="\n".join(lines))
        if not preview and key in (DayStatus.AVAILABLE.value, DayStatus.MISSED.value):
            form.add_button(BTN_CLAIM, on_click=self._safe(
                lambda player, d=day: self._actions.claim(player, d)))
        form.add_button(BTN_BACK, on_click=self._safe(
            lambda player: self._actions.open_calendar(player, preview)))
        return form

    def show_day_detail(self, player: Any, day: int, claimed: Collection[int],
                        preview: bool = False) -> None:
        player.send_form(self.build_day_detail(day, claimed, preview))

    # ------------------------------------------------------------- result
    def build_result(self, text: str, preview: bool = False) -> ActionForm:
        form = ActionForm(title=TITLE, content=text)
        form.add_button(BTN_BACK, on_click=self._safe(
            lambda player: self._actions.open_calendar(player, preview)))
        form.add_button(BTN_CLOSE)
        return form

    def show_result(self, player: Any, text: str, preview: bool = False) -> None:
        player.send_form(self.build_result(text, preview))
