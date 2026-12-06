"""AdventCalendar - entry point plugin Endstone.

Hanya merakit komponen dan menghubungkan ke API Endstone:
  on_enable   : konfigurasi -> manager -> database -> event -> scheduler
  on_disable  : hentikan scheduler, flush & tutup database
  on_command  : diteruskan ke CommandManager
  on_player_join : pencatatan nama + pengingat klaim
Logika bisnis ada di ClaimService, CalendarManager, RewardManager, Database.
"""

from typing import Any

from endstone.event import PlayerJoinEvent, event_handler
from endstone.plugin import Plugin

from endstone_advent_calendar.calendar_manager import CalendarManager
from endstone_advent_calendar.claim_service import ClaimService
from endstone_advent_calendar.command_manager import COMMANDS, PERMISSIONS, CommandManager
from endstone_advent_calendar.config_validator import PluginConfig, validate_config
from endstone_advent_calendar.database import AsyncDatabase, DatabaseError
from endstone_advent_calendar.form_manager import FormManager
from endstone_advent_calendar.reward_manager import RewardManager

DB_FILENAME = "advent_calendar.db"


class AdventCalendarPlugin(Plugin):
    api_version = "0.11"
    prefix = "AdventCalendar"
    commands = COMMANDS
    permissions = PERMISSIONS

    def __init__(self) -> None:
        super().__init__()
        self._cfg: PluginConfig | None = None
        self._cal: CalendarManager | None = None
        self._rewards: RewardManager | None = None
        self._db: AsyncDatabase | None = None
        self._service: ClaimService | None = None
        self._commands: CommandManager | None = None
        self._task: Any = None

    # ================================================================ lifecycle
    def on_enable(self) -> None:
        self.save_default_config()
        self.data_folder.mkdir(parents=True, exist_ok=True)

        # 1) Konfigurasi (tidak pernah membuat plugin crash; lihat _apply_config)
        initial = validate_config({})
        self._cfg = initial.config
        self._cal = CalendarManager(self._cfg.calendar)
        self._rewards = RewardManager(self.server, self.logger)
        try:
            raw = self.config
        except Exception as exc:  # noqa: BLE001 - TOML rusak
            self.logger.error(f"config.toml tidak dapat dibaca: {exc}. Memakai nilai default (tanpa reward). "
                              f"Perbaiki file lalu jalankan /adventcalendar admin reload.")
            raw = {}
        self._apply_config(raw)

        # 2) Database
        self._db = AsyncDatabase(self.data_folder / DB_FILENAME, self.logger)
        try:
            self._db.start()
        except DatabaseError as exc:
            self.logger.error(f"Database tidak dapat dibuka: {exc}. Plugin dinonaktifkan.")
            self._db = None
            self.server.plugin_manager.disable_plugin(self)
            return
        self._db.submit(lambda db: db.recover_pending(), self._on_recovered)

        # 3) Layanan
        self._service = ClaimService(
            self._cal, self._rewards, self._db, lambda: self._cfg, self.server, self.logger,
            schedule_later=lambda fn, ticks: self.server.scheduler.run_task(self, fn, delay=ticks, period=0),
            reload_fn=self.reload_settings,
        )
        forms = FormManager(self._cal, self._rewards, lambda: self._cfg, self._service, self.logger)
        self._service.forms = forms
        self._commands = CommandManager(
            self._service, lambda: self._cfg.messages, lambda: self._cfg.calendar.days, self.logger)

        # 4) Event & scheduler (drain hasil database di thread server, tiap tick)
        self.register_events(self)
        self._task = self.server.scheduler.run_task(self, self._tick, delay=0, period=1)

        cal = self._cfg.calendar
        self.logger.info(
            f"AdventCalendar aktif | bulan={cal.month} tahun={cal.year or 'berjalan'} zona={cal.timezone} "
            f"hari={cal.days} reward={self._rewards.count()}/{cal.days} "
            f"klaim-terlewat={cal.allow_expired_claims} batas-ip={cal.max_claims_per_ip}")

    def on_disable(self) -> None:
        if self._task is not None:
            try:
                self._task.cancel()
            except Exception:  # noqa: BLE001 - Endstone juga membatalkan task plugin saat disable
                pass
            self._task = None
        if self._db is not None:
            self._db.stop()          # flush: callback + commit/cancel yang masih antre dituntaskan
            self._db = None
        self._service = None
        self._commands = None
        self.logger.info("AdventCalendar dinonaktifkan.")

    # ================================================================== config
    def _apply_config(self, raw: Any) -> tuple[list[str], list[str]]:
        result = validate_config(raw)
        for e in result.errors:
            self.logger.error(f"[config] {e}")
        for w in result.warnings:
            self.logger.warning(f"[config] {w}")
        self._cfg = result.config
        self._cal.update_settings(result.config.calendar)
        reward_errors = self._rewards.refresh(result.config)
        for e in reward_errors:
            self.logger.error(f"[config] {e}")
        return result.errors + reward_errors, result.warnings

    def reload_settings(self) -> tuple[list[str], list[str]]:
        """Muat ulang config.toml. Data pemain/klaim TIDAK disentuh.
        Bila file tidak bisa dibaca (exception), konfigurasi lama tetap dipakai."""
        raw = self.reload_config()
        return self._apply_config(raw)

    # ================================================================== hooks
    def _tick(self) -> None:
        if self._db is None:
            return
        try:
            self._db.drain()
        except Exception as exc:  # noqa: BLE001 - jangan sampai task periodik mati
            self.logger.error(f"drain database gagal: {exc!r}")

    def _on_recovered(self, rows: Any, err: Exception | None) -> None:
        if err is not None:
            self.logger.error(f"recover_pending gagal: {err!r}")
            return
        for r in rows or []:
            self.logger.warning(
                f"Klaim 'pending' sisa crash dijadikan 'claimed': {r['player_name']} ({r['uuid']}) "
                f"hari {r['day']} {r['year']}-{r['month']:02d}. Jika pemain tidak menerima hadiah, "
                f"gunakan /adventcalendar admin reset \"{r['player_name']}\" {r['day']} lalu claim ulang.")

    def on_command(self, sender: Any, command: Any, args: list[str]) -> bool:
        if command.name != "adventcalendar":
            return False
        if self._commands is None:
            sender.send_message("§cAdvent Calendar belum siap.")
            return True
        return self._commands.handle(sender, args)

    @event_handler
    def on_player_join(self, event: PlayerJoinEvent) -> None:
        if self._service is None:
            return
        try:
            self._service.on_join(event.player)
        except Exception as exc:  # noqa: BLE001
            self.logger.error(f"on_player_join gagal: {exc!r}")
