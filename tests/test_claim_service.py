import conftest  # noqa: F401
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from endstone_advent_calendar.calendar_manager import CalendarManager
from endstone_advent_calendar.claim_service import ClaimService
from endstone_advent_calendar.config_validator import validate_config
from endstone_advent_calendar.database import AsyncDatabase, Database
from endstone_advent_calendar.form_manager import FormManager
from endstone_advent_calendar.reward_manager import RewardManager
from fakes import FakeLogger, FakePlayer, FakeServer

WIB = timezone(timedelta(hours=7))
Y, M = 2026, 12


def on(day, month=12, hour=10):
    return datetime(2026, month, day, hour, 0, tzinfo=WIB)


REWARDS = {
    "1": {"type": "item", "items": [{"identifier": "minecraft:diamond", "amount": 10}]},
    "2": {"type": "command", "commands": ['give "%player%" minecraft:emerald 16', "say %player% d%day%"]},
    "3": {"type": "item", "items": [{"identifier": "minecraft:emerald", "amount": 5}]},
    "4": {"type": "item", "items": [{"identifier": "minecraft:cake", "amount": 1}]},
    "5": {"type": "item", "items": [{"identifier": "minecraft:diamond", "amount": 1}]},
}


class Harness:
    def __init__(self, today, rewards=REWARDS, allow=0, ip_limit=3, scope="day", notify=True, days=24):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.log, self.server = FakeLogger(), FakeServer()
        self.raw = {"calendar": {"year": 2026, "month": 12, "days": days, "allow-expired-claims": allow,
                                 "max-claims-per-ip": ip_limit, "ip-limit-scope": scope},
                    "settings": {"notify-on-join": notify},
                    "messages": {"prefix": "[A]"}, "rewards": rewards}
        res = validate_config(self.raw)
        assert not res.errors, res.errors
        self.cfg = [res.config]
        self.now = [today]
        self.cal = CalendarManager(res.config.calendar, clock=lambda: self.now[0].astimezone(timezone.utc))
        self.rewards = RewardManager(self.server, self.log)
        self.reward_errors = self.rewards.refresh(res.config)
        self.db = AsyncDatabase(self.path, self.log)
        self.db.start()
        self.later = []
        self.reloads = []
        self.svc = ClaimService(self.cal, self.rewards, self.db, lambda: self.cfg[0], self.server, self.log,
                                lambda fn, t: self.later.append((fn, t)), lambda: self.reloads.append(1) or ([], []))
        self.svc.forms = FormManager(self.cal, self.rewards, lambda: self.cfg[0], self.svc, self.log)

    def player(self, name="Steve", ip="203.0.113.10", size=36):
        p = FakePlayer(name, size, ip)
        self.server.players.append(p)
        return p

    def pump(self):
        assert self.db.flush()

    def claimed(self, p):
        db = Database(self.path)
        try:
            return db.get_claimed_days(str(p.unique_id), Y, M)
        finally:
            db.close()

    def close(self):
        self.db.stop()
        self.tmp.cleanup()

    def last_text(self, p):
        return p.messages[-1] if p.messages else ""


class Base(unittest.TestCase):
    def make(self, today, **kw):
        h = Harness(today, **kw)
        self.addCleanup(h.close)
        return h


class NormalClaims(Base):
    def test_item_claim_end_to_end(self):
        h = self.make(on(1)); p = h.player()
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(p.inventory.count("minecraft:diamond"), 10)
        self.assertEqual(h.claimed(p), frozenset({1}))
        self.assertIn("berhasil diklaim", p.messages[-1])
        self.assertIn("Hadiah hari 1", p.forms[-1].content)          # form hasil
        self.assertEqual(h.reward_errors, [])

    def test_second_claim_is_refused_and_not_duplicated(self):
        h = self.make(on(1)); p = h.player()
        h.svc.claim(p, 1); h.pump()
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(p.inventory.count("minecraft:diamond"), 10)
        self.assertIn("sudah diklaim", p.messages[-1])

    def test_double_click_same_tick_gives_once(self):
        h = self.make(on(1)); p = h.player()
        for _ in range(5):
            h.svc.claim(p, 1)
        h.pump()
        self.assertEqual(p.inventory.count("minecraft:diamond"), 10)
        self.assertEqual(sum("berhasil" in m for m in p.messages), 1)

    def test_command_reward(self):
        h = self.make(on(2)); p = h.player("Alex 7")
        h.svc.claim(p, 2); h.pump()
        self.assertEqual(h.server.dispatched, ['give "Alex 7" minecraft:emerald 16', "say Alex 7 d2"])
        self.assertEqual(h.claimed(p), frozenset({2}))

    def test_locked_day_denied_and_nothing_stored(self):
        h = self.make(on(1)); p = h.player()
        h.svc.claim(p, 5); h.pump()
        self.assertIn("belum tersedia", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset())
        self.assertEqual(p.inventory.count("minecraft:diamond"), 0)

    def test_expired_and_missed_window(self):
        h = self.make(on(5), allow=1); p = h.player()
        h.svc.claim(p, 3); h.pump()                      # 2 hari lalu, batas 1 -> kedaluwarsa
        self.assertIn("kedaluwarsa", p.messages[-1])
        h.svc.claim(p, 4); h.pump()                      # 1 hari lalu -> boleh
        self.assertEqual(h.claimed(p), frozenset({4}))
        self.assertEqual(p.inventory.count("minecraft:cake"), 1)

    def test_calendar_not_active(self):
        h = self.make(on(30, month=11)); p = h.player()
        h.svc.open_calendar(p); h.pump()
        self.assertIn("belum aktif", p.messages[-1]); self.assertEqual(p.forms, [])
        h.svc.claim(p, 1); h.pump()
        self.assertIn("belum aktif", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset())

    def test_day_without_reward(self):
        h = self.make(on(9)); p = h.player()
        h.svc.claim(p, 9); h.pump()
        self.assertIn("belum dikonfigurasi", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset())

    def test_invalid_day_never_claims(self):
        h = self.make(on(24)); p = h.player()
        for bad in (0, 25, -1, True):
            h.svc.claim(p, bad); h.pump()
        self.assertEqual(h.claimed(p), frozenset())

    def test_open_calendar_and_day_forms(self):
        h = self.make(on(3), allow=-1); p = h.player()
        h.svc.claim(p, 1); h.pump()
        p.forms.clear()
        h.svc.open_calendar(p); h.pump()
        self.assertEqual(len(p.forms[-1].buttons), 24)
        self.assertIn("Sudah diklaim", p.forms[-1].buttons[0][0])
        p.forms[-1].click(2, p); h.pump()                  # tombol hari 3 -> detail
        self.assertIn("Ambil Hadiah", p.forms[-1].buttons[0][0])
        p.forms[-1].click(0, p); h.pump()                  # klaim lewat form
        self.assertEqual(h.claimed(p), frozenset({1, 3}))
        self.assertEqual(p.inventory.count("minecraft:emerald"), 5)

    def test_form_claim_cannot_bypass_server_validation(self):
        h = self.make(on(3)); p = h.player()
        h.svc.open_calendar(p); h.pump()
        h.svc.open_day(p, 5); h.pump()                      # hari 5 terkunci -> tak ada tombol klaim
        detail = p.forms[-1]
        self.assertNotIn("Ambil Hadiah", [b[0] for b in detail.buttons])
        h.svc.claim(p, 5); h.pump()                         # dipaksa langsung -> ditolak server
        self.assertEqual(h.claimed(p), frozenset())


class FailureHandling(Base):
    def test_inventory_full_not_marked_claimed_then_retry_works(self):
        h = self.make(on(1)); p = h.player(size=2)
        p.inventory.fill()
        before = p.inventory.snapshot()
        h.svc.claim(p, 1); h.pump()
        self.assertIn("Inventory kamu penuh", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset())
        self.assertEqual(p.inventory.snapshot(), before)
        p.inventory.slots[0] = None
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset({1}))
        self.assertEqual(p.inventory.count("minecraft:diamond"), 10)

    def test_first_command_fails_then_retry(self):
        h = self.make(on(2)); p = h.player()
        h.server.fail_on = {"give"}
        h.svc.claim(p, 2); h.pump()
        self.assertIn("Gagal memberikan", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset())
        h.server.fail_on = set()
        h.svc.claim(p, 2); h.pump()
        self.assertEqual(h.claimed(p), frozenset({2}))

    def test_partial_command_failure_is_committed_not_repeatable(self):
        h = self.make(on(2)); p = h.player()
        h.server.fail_on = {"say"}
        h.svc.claim(p, 2); h.pump()
        self.assertIn("diproses sebagian", p.messages[-1])
        self.assertEqual(h.claimed(p), frozenset({2}))
        h.server.fail_on = set(); h.server.dispatched.clear()
        h.svc.claim(p, 2); h.pump()
        self.assertEqual(h.server.dispatched, [])           # tidak ada hadiah ganda

    def test_player_leaves_before_reward_cancels_claim(self):
        h = self.make(on(1)); p = h.player()
        h.server.vanish_after = 1                           # akses ke-2 online_players -> kosong
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset())
        self.assertEqual(p.inventory.count("minecraft:diamond"), 0)
        h.server.vanish_after = None
        h.svc.claim(p, 1); h.pump()                         # tidak tertahan 'pending'
        self.assertEqual(h.claimed(p), frozenset({1}))

    def test_reward_exception_cancels_claim(self):
        h = self.make(on(1)); p = h.player()
        h.rewards.give = lambda *_: (_ for _ in ()).throw(RuntimeError("boom"))
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset())
        self.assertIn("Gagal memberikan", p.messages[-1])

    def test_database_stopped_reports_error_without_reward(self):
        h = self.make(on(1)); p = h.player()
        h.db.stop()
        h.svc.claim(p, 1)
        self.assertIn("penyimpanan data", p.messages[-1])
        self.assertEqual(p.inventory.count("minecraft:diamond"), 0)
        h.db.start()                                        # untuk cleanup

    def test_unknown_item_reward_is_disabled_at_load(self):
        h = self.make(on(1), rewards={"1": {"type": "item",
                      "items": [{"identifier": "minecraft:nonexistent", "amount": 1}]}})
        self.assertEqual(len(h.reward_errors), 1)
        p = h.player()
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset())


class IpLimits(Base):
    def test_limit_per_ip_day_scope(self):
        h = self.make(on(1), ip_limit=2)
        ps = [h.player(f"P{i}", ip="198.51.100.7") for i in range(3)]
        for p in ps:
            h.svc.claim(p, 1)
        h.pump()
        self.assertEqual([bool(h.claimed(p)) for p in ps], [True, True, False])
        self.assertIn("alamat IP", ps[2].messages[-1])
        self.assertEqual(ps[2].inventory.count("minecraft:diamond"), 0)

    def test_other_ip_not_affected(self):
        h = self.make(on(1), ip_limit=1)
        a, b = h.player("A", ip="198.51.100.7"), h.player("B", ip="198.51.100.8")
        h.svc.claim(a, 1); h.svc.claim(b, 1); h.pump()
        self.assertTrue(h.claimed(a) and h.claimed(b))

    def test_loopback_is_ignored_so_tunnel_servers_are_not_blocked(self):
        h = self.make(on(1), ip_limit=1)
        ps = [h.player(f"P{i}", ip="127.0.0.1") for i in range(4)]
        for p in ps:
            h.svc.claim(p, 1)
        h.pump()
        self.assertTrue(all(h.claimed(p) for p in ps))
        self.assertEqual(sum("IP pemain tidak tersedia" in m for _, m in h.log.lines), 1)   # warning sekali

    def test_missing_address_never_crashes(self):
        h = self.make(on(1), ip_limit=1)
        p = h.player("X"); p.address = None
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset({1}))

    def test_disabled_limit(self):
        h = self.make(on(1), ip_limit=-1)
        ps = [h.player(f"P{i}", ip="198.51.100.7") for i in range(5)]
        for p in ps:
            h.svc.claim(p, 1)
        h.pump()
        self.assertTrue(all(h.claimed(p) for p in ps))


class AdminActions(Base):
    def admin(self):
        class Console:
            name = "Console"
            def __init__(s): s.out = []
            def send_message(s, m): s.out.append(m)
        return Console()

    def test_force_claim_bypasses_date_and_ip_but_not_already_claimed(self):
        h = self.make(on(1), ip_limit=1)
        a, b = h.player("A", ip="198.51.100.7"), h.player("B", ip="198.51.100.7")
        h.svc.claim(a, 1); h.pump()
        con = self.admin()
        h.svc.admin_claim(con, "B", 5); h.pump()               # hari 5 masih terkunci, IP penuh
        self.assertEqual(h.claimed(b), frozenset({5}))
        self.assertEqual(b.inventory.count("minecraft:diamond"), 1)
        self.assertIn("hari 5", con.out[-1])
        h.svc.admin_claim(con, "B", 5); h.pump()
        self.assertEqual(b.inventory.count("minecraft:diamond"), 1)       # tidak ganda
        self.assertIn("sudah diklaim", con.out[-1])
        self.assertEqual(b.forms, [])                                     # admin claim tak membuka form

    def test_admin_claim_requires_online_target(self):
        h = self.make(on(1)); con = self.admin()
        h.svc.admin_claim(con, "Ghost", 1); h.pump()
        self.assertIn("harus online", con.out[-1])

    def test_reset_day_all_and_reclaim(self):
        h = self.make(on(3), allow=-1); p = h.player(); con = self.admin()
        for d in (1, 3):
            h.svc.claim(p, d)
        h.pump()
        h.svc.admin_reset(con, "steve", 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset({3}))
        self.assertIn("Reset 1", con.out[-1])
        h.svc.admin_reset(con, "Steve", None); h.pump()
        self.assertEqual(h.claimed(p), frozenset())
        h.svc.admin_reset(con, "Steve", None); h.pump()
        self.assertIn("Tidak ada klaim", con.out[-1])
        h.svc.claim(p, 1); h.pump()
        self.assertEqual(p.inventory.count("minecraft:diamond"), 20)       # reset memang mengizinkan klaim ulang

    def test_reset_offline_player_via_players_table(self):
        h = self.make(on(1)); p = h.player("Off Line"); con = self.admin()
        h.svc.on_join(p); h.svc.claim(p, 1); h.pump()
        h.server.players.clear()                                           # keluar
        h.svc.admin_reset(con, "off line", 1); h.pump()
        self.assertEqual(h.claimed(p), frozenset())
        h.svc.admin_reset(con, "Never Seen", 1); h.pump()
        self.assertIn("tidak ditemukan", con.out[-1])

    def test_admin_open_notifies_target_and_opens_their_calendar(self):
        h = self.make(on(3)); p = h.player(); con = self.admin()
        h.svc.admin_open(con, "STEVE"); h.pump()
        self.assertTrue(any("Admin membuka" in m for m in p.messages))
        self.assertEqual(len(p.forms[-1].buttons), 24)
        h.svc.admin_open(con, "Nobody"); h.pump()
        self.assertIn("tidak sedang online", con.out[-1])

    def test_preview_mode_has_no_claim_path(self):
        h = self.make(on(30, month=11)); p = h.player()
        h.svc.open_calendar(p, preview=True)
        self.assertIn("PREVIEW", p.forms[-1].content)
        h.svc.open_day(p, 1, preview=True)
        self.assertNotIn("Ambil Hadiah", [b[0] for b in p.forms[-1].buttons])
        self.assertEqual(h.claimed(p), frozenset())

    def test_reload_reports_counts_and_swallows_failure(self):
        h = self.make(on(1)); con = self.admin()
        h.svc.admin_reload(con)
        self.assertEqual(h.reloads, [1]); self.assertIn("Data pemain tidak berubah", con.out[0])
        h.svc._reload = lambda: (_ for _ in ()).throw(ValueError("toml rusak"))
        h.svc.admin_reload(con)
        self.assertIn("Konfigurasi lama tetap dipakai", con.out[-1])

    def test_player_sender_gets_reply_only_while_online(self):
        h = self.make(on(1)); admin_p = h.player("Adm"); h.player("Tgt")
        h.svc.admin_reset(admin_p, "Tgt", None)
        h.server.players.remove(admin_p)                                   # admin keluar sebelum balasan
        h.pump()                                                           # tidak boleh crash
        self.assertEqual(admin_p.messages, [])


class JoinReminder(Base):
    def run_reminder(self, h, p):
        h.svc.on_join(p); h.pump()
        self.assertEqual([t for _, t in h.later], [60][:len(h.later)])
        for fn, _ in h.later:
            fn()
        h.pump()

    def test_reminder_when_unclaimed(self):
        h = self.make(on(3)); p = h.player()
        self.run_reminder(h, p)
        self.assertIn("Hadiah hari ke-3", p.messages[-1])

    def test_no_reminder_when_claimed_disabled_noreward_or_inactive(self):
        h = self.make(on(3)); p = h.player()
        h.svc.claim(p, 3); h.pump(); n = len(p.messages)
        self.run_reminder(h, p); self.assertEqual(len(p.messages), n)

        h = self.make(on(3), notify=False); p = h.player()
        h.svc.on_join(p); h.pump(); self.assertEqual(h.later, [])

        h = self.make(on(9)); p = h.player()                               # hari 9 tanpa reward
        self.run_reminder(h, p); self.assertEqual(p.messages, [])

        h = self.make(on(30, month=11)); p = h.player()
        self.run_reminder(h, p); self.assertEqual(p.messages, [])

    def test_join_records_name_for_offline_lookup(self):
        h = self.make(on(1)); p = h.player("Newbie")
        h.svc.on_join(p); h.pump()
        db = Database(h.path)
        self.assertEqual(db.lookup_player("newbie")[1], "Newbie"); db.close()

    def test_player_leaving_before_reminder_is_safe(self):
        h = self.make(on(3)); p = h.player()
        h.svc.on_join(p); h.server.players.clear()
        for fn, _ in h.later:
            fn()
        h.pump()
        self.assertEqual(p.messages, [])


if __name__ == "__main__":
    unittest.main()
