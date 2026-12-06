import conftest  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from endstone_advent_calendar import AdventCalendarPlugin
from endstone_advent_calendar.command_manager import COMMANDS, PERMISSIONS
from endstone_advent_calendar.database import Database
from fakes import FakePlayer, FakePlayerJoinEvent


class Cmd:
    name = "adventcalendar"


class Op(FakePlayer):
    def has_permission(self, name):
        return True


class Pleb(FakePlayer):
    def has_permission(self, name):
        return False


def make(tmp, config_text=None):
    plugin = AdventCalendarPlugin()
    plugin.fake_data_dir = tmp
    if config_text is not None:
        Path(tmp).mkdir(parents=True, exist_ok=True)
        (Path(tmp) / "config.toml").write_text(config_text, encoding="utf-8")
    return plugin


DEFAULT_CONFIG_ITEMS = {
    "minecraft:cooked_beef": 64, "minecraft:iron_ingot": 64, "minecraft:golden_carrot": 64,
    "minecraft:gold_ingot": 64, "minecraft:experience_bottle": 64, "minecraft:cookie": 64,
    "minecraft:snowball": 16, "minecraft:cooked_salmon": 64, "minecraft:lapis_lazuli": 64,
    "minecraft:golden_apple": 64, "minecraft:cooked_porkchop": 64, "minecraft:enchanted_golden_apple": 64,
    "minecraft:netherite_scrap": 64, "minecraft:totem_of_undying": 1, "minecraft:netherite_ingot": 64,
    "minecraft:diamond_block": 64,
}


class PluginWiring(unittest.TestCase):
    def setUp(self):
        import fakes
        saved = dict(fakes.KNOWN)
        fakes.KNOWN.update(DEFAULT_CONFIG_ITEMS)           # registry palsu mengenal semua item bawaan
        self.addCleanup(lambda: (fakes.KNOWN.clear(), fakes.KNOWN.update(saved)))
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def enable(self, config_text=None):
        p = make(self.tmp, config_text)
        p.on_enable()
        self.addCleanup(lambda: p._db and p.on_disable())
        return p

    def tick(self, p):
        for fn, delay, period, task in p.server.scheduler.tasks:
            if period == 1 and not task.cancelled:
                fn()

    def test_class_attributes_match_endstone_contract(self):
        self.assertEqual(AdventCalendarPlugin.api_version, "0.11")
        self.assertIs(AdventCalendarPlugin.commands, COMMANDS)
        self.assertIs(AdventCalendarPlugin.permissions, PERMISSIONS)

    def test_enable_creates_config_db_task_and_registers_events(self):
        p = self.enable()
        self.assertTrue((Path(self.tmp) / "config.toml").exists())
        self.assertTrue((Path(self.tmp) / "advent_calendar.db").exists())
        self.assertEqual(p.registered, [p])
        self.assertTrue(any(period == 1 for _, _, period, _ in p.server.scheduler.tasks))
        info = [m for lvl, m in p.logger.lines if lvl == "info" and "AdventCalendar aktif" in m]
        self.assertEqual(len(info), 1)
        self.assertIn("reward=24/24", info[0])
        self.assertFalse([m for lvl, m in p.logger.lines if lvl == "error"])

    def test_unknown_item_in_registry_disables_only_that_day(self):
        import fakes
        del fakes.KNOWN["minecraft:totem_of_undying"]          # hari 23 memakai item ini
        p = self.enable()
        self.assertEqual(p._rewards.count(), 23)
        self.assertFalse(p._rewards.has_reward(23))
        self.assertTrue(any("rewards.23" in m for lvl, m in p.logger.lines if lvl == "error"))

    def test_command_routing_and_unknown_command(self):
        p = self.enable()
        admin = Op("Boss")
        p.server.players.append(admin)
        self.assertTrue(p.on_command(admin, Cmd(), ["admin", "reload"]))
        self.assertTrue(any("dimuat ulang" in m for m in admin.messages))
        self.assertFalse(p.on_command(admin, type("C", (), {"name": "other"})(), []))

    def test_non_admin_cannot_reload_via_plugin_entrypoint(self):
        p = self.enable()
        pleb = Pleb("Pleb")
        p.on_command(pleb, Cmd(), ["admin", "reload"])
        self.assertTrue(any("izin" in m for m in pleb.messages))
        self.assertFalse(any("dimuat ulang" in m for m in pleb.messages))

    def test_player_command_opens_calendar_through_tick(self):
        p = self.enable()
        # Majukan kalender ke tengah Desember agar aktif regardless of real date
        import datetime as dt
        p._cal._clock = lambda: dt.datetime(2026, 12, 10, 5, 0, tzinfo=dt.timezone.utc)
        pl = Pleb("Steve"); p.server.players.append(pl)
        p.on_command(pl, Cmd(), [])
        import time; time.sleep(0.1)
        self.tick(p)
        self.assertEqual(len(pl.forms), 1)
        self.assertEqual(len(pl.forms[0].buttons), 24)

    def test_join_event_records_player_and_schedules_reminder(self):
        p = self.enable()
        pl = Pleb("Joiner"); p.server.players.append(pl)
        p.on_player_join(FakePlayerJoinEvent(pl))
        p._db.flush()
        self.assertTrue(any(delay == 60 and period == 0 for _, delay, period, _ in p.server.scheduler.tasks))
        db = Database(Path(self.tmp) / "advent_calendar.db")
        self.assertEqual(db.lookup_player("joiner")[1], "Joiner"); db.close()

    def test_reload_keeps_player_data_and_applies_new_config(self):
        p = self.enable()
        pl = Pleb("Keeper"); p.server.players.append(pl)
        import datetime as dt
        p._cal._clock = lambda: dt.datetime(2026, 12, 1, 5, 0, tzinfo=dt.timezone.utc)
        p._service.claim(pl, 1); p._db.flush()
        self.assertEqual(pl.inventory.count("minecraft:diamond"), 10)
        cfg = (Path(self.tmp) / "config.toml")
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("days = 24", "days = 25")
                       .replace('max-claims-per-ip = 3', 'max-claims-per-ip = 7'), encoding="utf-8")
        errors, warnings = p.reload_settings()
        self.assertEqual(p._cfg.calendar.days, 25)
        self.assertEqual(p._cal.settings.days, 25)
        self.assertEqual(p._cfg.calendar.max_claims_per_ip, 7)
        db = Database(Path(self.tmp) / "advent_calendar.db")
        self.assertEqual(db.get_claimed_days(str(pl.unique_id), 2026, 12), frozenset({1})); db.close()
        # klaim ulang hari 1 tetap ditolak setelah reload
        p._service.claim(pl, 1); p._db.flush()
        self.assertEqual(pl.inventory.count("minecraft:diamond"), 10)

    def test_broken_toml_on_enable_does_not_crash(self):
        p = make(self.tmp, "ini = bukan toml [[[")
        p.on_enable()
        self.addCleanup(lambda: p._db and p.on_disable())
        self.assertTrue(any("tidak dapat dibaca" in m for lvl, m in p.logger.lines if lvl == "error"))
        self.assertEqual(p._rewards.count(), 0)
        self.assertIsNotNone(p._commands)             # plugin tetap hidup, admin bisa memperbaiki + reload

    def test_invalid_config_values_report_errors_but_run(self):
        p = self.enable('[calendar]\nmonth = 99\ndays = 31\n[rewards.1]\ntype = "item"\n')
        errs = [m for lvl, m in p.logger.lines if lvl == "error"]
        self.assertTrue(any("calendar.month" in m for m in errs))
        self.assertTrue(any("rewards.1" in m for m in errs))
        self.assertEqual(p._cfg.calendar.month, 12)

    def test_database_failure_disables_plugin(self):
        p = make(Path(self.tmp) / "x")
        (Path(self.tmp) / "x").mkdir()
        (Path(self.tmp) / "x" / "advent_calendar.db").mkdir()      # path DB berupa direktori -> gagal dibuka
        p.on_enable()
        self.assertEqual(p.server.plugin_manager.disabled, [p])
        self.assertIsNone(p._commands)
        sender = Pleb("S")
        self.assertTrue(p.on_command(sender, Cmd(), []))
        self.assertIn("belum siap", sender.messages[-1])

    def test_disable_flushes_pending_work_and_cancels_task(self):
        p = self.enable()
        pl = Pleb("Quick"); p.server.players.append(pl)
        import datetime as dt
        p._cal._clock = lambda: dt.datetime(2026, 12, 1, 5, 0, tzinfo=dt.timezone.utc)
        p._service.claim(pl, 1)          # belum ada tick -> masih antre
        p.on_disable()                   # flush harus menuntaskan: begin -> beri hadiah -> commit
        self.assertEqual(pl.inventory.count("minecraft:diamond"), 10)
        db = Database(Path(self.tmp) / "advent_calendar.db")
        self.assertEqual(db.get_claimed_days(str(pl.unique_id), 2026, 12), frozenset({1})); db.close()
        self.assertTrue(all(t.cancelled for _, _, period, t in p.server.scheduler.tasks if period == 1))
        self.assertIsNone(p._db)

    def test_restart_keeps_claims_and_recovers_pending(self):
        p = self.enable()
        db_path = Path(self.tmp) / "advent_calendar.db"
        p.on_disable()
        raw = Database(db_path)
        raw.begin_claim("ghost-uuid", "Ghost", 2026, 12, 4, "2026-12-04")      # simulasi crash: pending
        raw.close()
        p2 = AdventCalendarPlugin(); p2.fake_data_dir = self.tmp
        p2.on_enable(); self.addCleanup(lambda: p2._db and p2.on_disable())
        p2._db.flush()
        self.assertTrue(any("Ghost" in m and "pending" in m for lvl, m in p2.logger.lines if lvl == "warning"))
        db = Database(db_path)
        self.assertEqual(db.get_claimed_days("ghost-uuid", 2026, 12), frozenset({4})); db.close()

    def test_tick_survives_drain_errors(self):
        p = self.enable()
        original = p._db.drain
        p._db.drain = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
        try:
            self.tick(p)                                   # tidak boleh melempar
        finally:
            p._db.drain = original
        self.assertTrue(any("drain database gagal" in m for lvl, m in p.logger.lines))


if __name__ == "__main__":
    unittest.main()
