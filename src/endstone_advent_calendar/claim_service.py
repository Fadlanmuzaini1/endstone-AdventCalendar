"""Orkestrasi alur klaim: kalender + hadiah + database + form.

Seluruh method berjalan di THREAD SERVER. Operasi database berjalan di worker
dan hasilnya kembali lewat callback (AsyncDatabase.drain).

ATURAN KESELAMATAN
  * Objek Player adalah referensi ke objek native. Callback async TIDAK PERNAH
    menyimpan Player; yang disimpan hanya UUID/nama, lalu pemain dicari ulang
    dari server.online_players pada saat dibutuhkan. Bila sudah keluar, aksi
    yang belum berefek dibatalkan.
  * Urutan klaim: cek tanggal -> begin_claim (DB, atomik) -> beri hadiah ->
    commit_claim / cancel_claim. Hadiah TIDAK PERNAH diberikan sebelum baris
    'pending' tersimpan, dan baris tidak di-commit bila hadiah gagal.
"""

from __future__ import annotations

from typing import Any, Callable

from endstone_advent_calendar.calendar_manager import CalendarManager, ClaimDenial
from endstone_advent_calendar.config_validator import DEFAULT_MESSAGES, PluginConfig
from endstone_advent_calendar.database import AsyncDatabase, BeginStatus, DatabaseError
from endstone_advent_calendar.reward_manager import RewardManager, RewardResult, RewardStatus
from endstone_advent_calendar.utils import apply_placeholders, normalize_ip

Reporter = Callable[[str], None]

DENIAL_KEYS: dict[ClaimDenial, str] = {
    ClaimDenial.NOT_ACTIVE: "calendar-not-active",
    ClaimDenial.INVALID_DAY: "invalid-day",
    ClaimDenial.NO_REWARD: "no-reward",
    ClaimDenial.ALREADY_CLAIMED: "already-claimed",
    ClaimDenial.NOT_UNLOCKED: "not-unlocked",
    ClaimDenial.EXPIRED: "expired",
}
BEGIN_KEYS: dict[BeginStatus, str] = {
    BeginStatus.ALREADY_CLAIMED: "already-claimed",
    BeginStatus.IN_PROGRESS: "claim-in-progress",
    BeginStatus.IP_LIMIT: "ip-limit-reached",
}


def _is_player(sender: Any) -> bool:
    return hasattr(sender, "unique_id") and hasattr(sender, "send_form")


class ClaimService:
    def __init__(self, calendar: CalendarManager, rewards: RewardManager, db: AsyncDatabase,
                 get_config: Callable[[], PluginConfig], server: Any, logger: Any,
                 schedule_later: Callable[[Callable[[], None], int], Any],
                 reload_fn: Callable[[], tuple[list[str], list[str]]]) -> None:
        self._cal = calendar
        self._rewards = rewards
        self._db = db
        self._config = get_config
        self._server = server
        self._log = logger
        self._later = schedule_later
        self._reload = reload_fn
        self.forms: Any = None            # diisi plugin setelah FormManager dibuat
        self._warned_no_ip = False

    # ================================================================ helpers
    def _msg(self, key: str, *, player: str | None = None, day: int | None = None) -> str:
        cfg = self._config()
        text = cfg.messages.get(key) or DEFAULT_MESSAGES.get(key, key)
        return apply_placeholders(text, player=player, day=day, prefix=cfg.messages.get("prefix", ""))

    def _chat(self, player: Any, text: str) -> None:
        prefix = self._config().messages.get("prefix", "")
        try:
            player.send_message(f"{prefix} {text}".strip())
        except Exception as exc:  # noqa: BLE001
            self._log.error(f"AdventCalendar: gagal mengirim pesan: {exc!r}")

    def _online(self, uuid: str) -> Any | None:
        for p in self._server.online_players:
            try:
                if str(p.unique_id) == uuid:
                    return p
            except Exception:  # noqa: BLE001
                continue
        return None

    def _online_by_name(self, name: str) -> Any | None:
        wanted = name.lower()
        for p in self._server.online_players:
            try:
                if p.name.lower() == wanted:
                    return p
            except Exception:  # noqa: BLE001
                continue
        return None

    def _player_ip(self, player: Any) -> str | None:
        """IP ternormalisasi, atau None bila tidak tersedia/diabaikan (limit tak berlaku)."""
        cfg = self._config().calendar
        ip = None
        try:
            addr = player.address
            ip = normalize_ip(getattr(addr, "hostname", None) or str(addr), cfg.ip_limit_ignored)
        except Exception:  # noqa: BLE001
            ip = None
        if ip is None and cfg.max_claims_per_ip != -1 and not self._warned_no_ip:
            self._warned_no_ip = True
            self._log.warning(
                "AdventCalendar: IP pemain tidak tersedia/diabaikan (mis. server di belakang tunnel); "
                "batas klaim per IP tidak diberlakukan untuk pemain tersebut.")
        return ip

    def _reporter(self, sender: Any) -> Reporter:
        """Pengirim pesan yang aman lintas-tick (pemain dicari ulang lewat UUID)."""
        if _is_player(sender):
            uuid = str(sender.unique_id)

            def send(text: str) -> None:
                p = self._online(uuid)
                if p is not None:
                    self._chat(p, text)
            return send

        def send_console(text: str) -> None:
            try:
                sender.send_message(text)
            except Exception as exc:  # noqa: BLE001
                self._log.error(f"AdventCalendar: gagal mengirim pesan ke sender: {exc!r}")
        return send_console

    def _sender_name(self, sender: Any) -> str:
        return str(getattr(sender, "name", "console"))

    def _submit(self, fn: Callable[[Any], Any], cb: Callable[[Any, Exception | None], None] | None = None,
                on_unavailable: Callable[[], None] | None = None) -> bool:
        try:
            self._db.submit(fn, cb)
            return True
        except DatabaseError as exc:
            self._log.error(f"AdventCalendar: database tidak tersedia: {exc}")
            if on_unavailable is not None:
                on_unavailable()
            return False

    # ============================================================ GUI actions
    def open_calendar(self, player: Any, preview: bool = False) -> None:
        uuid, today = str(player.unique_id), self._cal.today()
        if preview:                                   # admin: tak perlu DB, tak ada klaim
            self.forms.show_calendar(player, frozenset(), True)
            return
        if not self._cal.is_active(today):
            self._chat(player, self._msg("calendar-not-active", player=player.name))
            return
        year, month = self._cal.period(today)

        def done(claimed: Any, err: Exception | None) -> None:
            p = self._online(uuid)
            if p is None:
                return
            if err is not None:
                self._log.error(f"AdventCalendar: gagal membaca klaim {uuid}: {err!r}")
                self._chat(p, self._msg("database-error"))
                return
            self.forms.show_calendar(p, claimed, False)

        self._submit(lambda db: db.get_claimed_days(uuid, year, month), done,
                     lambda: self._chat(player, self._msg("database-error")))

    def open_day(self, player: Any, day: int, preview: bool = False) -> None:
        if not self._cal.is_valid_day(day):
            self._chat(player, self._msg("invalid-day"))
            return
        if preview:
            self.forms.show_day_detail(player, day, frozenset(), True)
            return
        uuid = str(player.unique_id)
        year, month = self._cal.period()

        def done(claimed: Any, err: Exception | None) -> None:
            p = self._online(uuid)
            if p is None:
                return
            if err is not None:
                self._log.error(f"AdventCalendar: gagal membaca klaim {uuid}: {err!r}")
                self._chat(p, self._msg("database-error"))
                return
            self.forms.show_day_detail(p, day, claimed, False)

        self._submit(lambda db: db.get_claimed_days(uuid, year, month), done,
                     lambda: self._chat(player, self._msg("database-error")))

    # ================================================================== claim
    def claim(self, player: Any, day: int, *, force: bool = False,
              report: Reporter | None = None, show_form: bool = True) -> None:
        """Alur klaim lengkap. `force` hanya dipakai command admin (lewati tanggal & batas IP;
        TIDAK melewati 'sudah diklaim')."""
        uuid, name = str(player.unique_id), player.name
        today = self._cal.today()
        year, month = self._cal.period(today)
        cfg = self._config().calendar
        ip = None if force else self._player_ip(player)
        ip_limit = -1 if force else cfg.max_claims_per_ip

        def deliver(text: str, ok: bool = False) -> None:
            p = self._online(uuid)
            try:
                if p is not None:
                    self._chat(p, text)
                    if show_form and not force:
                        self.forms.show_result(p, text)
                if report is not None:
                    report(f"{'§a' if ok else '§c'}{name}, hari {day}: §r{text}")
            except Exception as exc:  # noqa: BLE001
                self._log.error(f"AdventCalendar: gagal menyampaikan hasil klaim: {exc!r}")

        def db_unavailable() -> None:
            deliver(self._msg("database-error"))

        # ---- tahap 1: baca status klaim & validasi tanggal
        def on_claimed(claimed: Any, err: Exception | None) -> None:
            if self._online(uuid) is None:
                return
            if err is not None:
                self._log.error(f"AdventCalendar: gagal membaca klaim {uuid}: {err!r}")
                return deliver(self._msg("database-error"))
            check = self._cal.check_claim(day, day in claimed, has_reward=self._rewards.has_reward(day),
                                          force=force, today=today)
            if not check.allowed:
                return deliver(self._msg(DENIAL_KEYS[check.denial], player=name, day=day))
            self._submit(
                lambda db: db.begin_claim(uuid, name, year, month, day, today.isoformat(),
                                          ip, ip_limit, cfg.ip_limit_scope),
                on_begin, db_unavailable)

        # ---- tahap 2: klaim 'pending' tersimpan -> beri hadiah
        def on_begin(res: Any, err: Exception | None) -> None:
            if err is not None:
                self._log.error(f"AdventCalendar: begin_claim gagal untuk {uuid}: {err!r}")
                return deliver(self._msg("database-error"))
            if res.status is not BeginStatus.OK:
                return deliver(self._msg(BEGIN_KEYS[res.status], player=name, day=day))

            claim_id = res.claim_id
            p = self._online(uuid)
            if p is None:                              # keluar sebelum hadiah: batalkan
                self._finish(lambda db: db.cancel_claim(claim_id), f"cancel (pemain keluar) {uuid} hari {day}")
                return
            try:
                result = self._rewards.give(p, day)
            except Exception as exc:  # noqa: BLE001
                self._log.error(f"AdventCalendar: error tak terduga saat memberi hadiah hari {day} ke {name}: {exc!r}")
                result = RewardResult(RewardStatus.FAILED, str(exc))

            if result.should_commit:
                # Commit DIJADWALKAN dulu, baru pesan - agar status DB tak bergantung pada UI.
                self._finish(lambda db: db.commit_claim(claim_id), f"commit {uuid} hari {day}", critical=True)
                if result.status is RewardStatus.PARTIAL:
                    self._log.error(f"AdventCalendar: klaim hari {day} oleh {name} PARTIAL: {result.detail}")
                    deliver(self._msg("reward-partial", player=name, day=day))
                else:
                    self._log.info(f"{name} mengklaim hadiah hari {day}" + (" (admin)" if force else ""))
                    deliver(self._msg("claim-success", player=name, day=day), ok=True)
            else:
                self._finish(lambda db: db.cancel_claim(claim_id), f"cancel {uuid} hari {day}", critical=True)
                key = "inventory-full" if result.status is RewardStatus.INVENTORY_FULL else "reward-failed"
                deliver(self._msg(key, player=name, day=day))

        self._submit(lambda db: db.get_claimed_days(uuid, year, month), on_claimed, db_unavailable)

    def _finish(self, fn: Callable[[Any], Any], what: str, critical: bool = False) -> None:
        """Commit/cancel baris klaim dan pastikan kegagalannya terlihat."""
        def cb(ok: Any, err: Exception | None) -> None:
            if err is not None or ok is not True:
                self._log.critical(
                    f"AdventCalendar: operasi database '{what}' GAGAL ({err!r}). "
                    f"Baris klaim mungkin tertahan; periksa dan gunakan '/adventcalendar admin reset' bila perlu.")
        if not self._submit(fn, cb) and critical:
            self._log.critical(f"AdventCalendar: tidak dapat menjadwalkan '{what}' (database tidak aktif).")

    # ================================================================== admin
    def admin_reload(self, sender: Any) -> None:
        say = self._reporter(sender)
        try:
            errors, warnings = self._reload()
        except Exception as exc:  # noqa: BLE001
            self._log.error(f"AdventCalendar: reload gagal: {exc!r}")
            say(f"§cReload gagal: {exc}. Konfigurasi lama tetap dipakai.")
            return
        self._log.info(f"{self._sender_name(sender)} me-reload konfigurasi ({len(errors)} error, {len(warnings)} peringatan)")
        say(f"§aKonfigurasi dimuat ulang. §7Error: §f{len(errors)}§7, peringatan: §f{len(warnings)}§7. Data pemain tidak berubah.")
        for line in errors[:5]:
            say(f"§c- {line}")
        if len(errors) > 5:
            say(f"§c... dan {len(errors) - 5} error lain (lihat console).")

    def admin_open(self, sender: Any, target: str) -> None:
        say = self._reporter(sender)
        p = self._online_by_name(target)
        if p is None:
            say(f"§cPemain '{target}' tidak sedang online.")
            return
        self._log.info(f"{self._sender_name(sender)} membuka kalender untuk {p.name}")
        self._chat(p, "§7Admin membuka Advent Calendar untukmu.")
        self.open_calendar(p, False)
        say(f"§aKalender dibuka untuk {p.name}.")

    def _resolve(self, target: str, say: Reporter, cont: Callable[[str, str], None]) -> None:
        p = self._online_by_name(target)
        if p is not None:
            return cont(str(p.unique_id), p.name)

        def done(found: Any, err: Exception | None) -> None:
            if err is not None:
                self._log.error(f"AdventCalendar: lookup pemain gagal: {err!r}")
                return say(self._msg("database-error"))
            if found is None:
                return say(f"§cPemain '{target}' tidak ditemukan (belum pernah bergabung sejak plugin dipasang).")
            cont(found[0], found[1])

        self._submit(lambda db: db.lookup_player(target), done, lambda: say(self._msg("database-error")))

    def admin_reset(self, sender: Any, target: str, day: int | None) -> None:
        say = self._reporter(sender)
        admin = self._sender_name(sender)

        def go(uuid: str, name: str) -> None:
            year, month = self._cal.period()
            scope = "semua hari" if day is None else f"hari {day}"

            def done(count: Any, err: Exception | None) -> None:
                if err is not None:
                    self._log.error(f"AdventCalendar: reset gagal: {err!r}")
                    return say(self._msg("database-error"))
                self._log.info(f"{admin} reset klaim {name} ({scope}, {year}-{month:02d}): {count} baris")
                say(f"§aReset {count} klaim untuk {name} ({scope}, {year}-{month:02d})." if count
                    else f"§eTidak ada klaim {name} yang cocok ({scope}).")

            fn = ((lambda db: db.reset_all(uuid, year, month)) if day is None
                  else (lambda db: db.reset_day(uuid, year, month, day)))
            self._submit(fn, done, lambda: say(self._msg("database-error")))

        self._resolve(target, say, go)

    def admin_claim(self, sender: Any, target: str, day: int) -> None:
        say = self._reporter(sender)
        p = self._online_by_name(target)
        if p is None:
            say(f"§cPemain '{target}' harus online untuk menerima hadiah.")
            return
        self._log.info(f"{self._sender_name(sender)} memberikan hadiah hari {day} ke {p.name} (force)")
        self.claim(p, day, force=True, report=say, show_form=False)

    # ================================================================= events
    def on_join(self, player: Any) -> None:
        uuid, name = str(player.unique_id), player.name
        self._submit(lambda db: db.upsert_player(uuid, name))          # error dicatat oleh drain()
        if not self._config().settings.notify_on_join:
            return

        def remind() -> None:
            p = self._online(uuid)
            today = self._cal.today()
            day = self._cal.todays_day(today)
            if p is None or day is None or not self._cal.is_active(today) or not self._rewards.has_reward(day):
                return
            year, month = self._cal.period(today)

            def done(claimed: Any, err: Exception | None) -> None:
                p2 = self._online(uuid)
                if err is not None or p2 is None or day in claimed:
                    return
                self._chat(p2, self._msg("join-reminder", player=p2.name, day=day))

            self._submit(lambda db: db.get_claimed_days(uuid, year, month), done)

        self._later(remind, 60)        # ~3 detik setelah join, agar pesan tidak hilang saat pemain masih loading
