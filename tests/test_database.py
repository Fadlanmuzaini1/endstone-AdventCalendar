import conftest  # noqa: F401
import tempfile
import threading
import unittest
from pathlib import Path

from endstone_advent_calendar.config_validator import validate_config
from endstone_advent_calendar.database import (
    AsyncDatabase, BeginStatus, Database, DatabaseError,
)
from endstone_advent_calendar.utils import normalize_ip
from fakes import FakeLogger

Y, M = 2026, 12
U1, U2, U3, U4 = ("u1", "u2", "u3", "u4")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "advent.db"
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def begin(self, uuid=U1, day=1, ip=None, limit=-1, scope="day", name="Steve"):
        return self.db.begin_claim(uuid, name, Y, M, day, "2026-12-01", ip, limit, scope)


class TwoPhaseClaims(Base):
    def test_begin_commit_then_already_claimed(self):
        r = self.begin()
        self.assertEqual(r.status, BeginStatus.OK)
        self.assertEqual(self.begin().status, BeginStatus.IN_PROGRESS)   # masih pending
        self.assertTrue(self.db.commit_claim(r.claim_id))
        self.assertEqual(self.begin().status, BeginStatus.ALREADY_CLAIMED)
        self.assertFalse(self.db.commit_claim(r.claim_id))                # tak bisa commit dua kali

    def test_cancel_allows_retry(self):
        r = self.begin()
        self.assertTrue(self.db.cancel_claim(r.claim_id))
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset())
        self.assertEqual(self.begin().status, BeginStatus.OK)

    def test_cancel_cannot_delete_committed(self):
        r = self.begin()
        self.db.commit_claim(r.claim_id)
        self.assertFalse(self.db.cancel_claim(r.claim_id))
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset({1}))

    def test_claimed_days_include_pending_and_are_scoped(self):
        self.begin(day=1)
        self.db.commit_claim(self.begin(day=2).claim_id)
        self.begin(uuid=U2, day=3)
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset({1, 2}))
        self.assertEqual(self.db.get_claimed_days(U1, Y + 1, M), frozenset())
        self.assertEqual(self.db.get_claimed_days(U1, Y, 11), frozenset())

    def test_same_day_other_period_is_independent(self):
        self.assertEqual(self.begin().status, BeginStatus.OK)
        r = self.db.begin_claim(U1, "Steve", Y + 1, M, 1, "2027-12-01")
        self.assertEqual(r.status, BeginStatus.OK)

    def test_persists_across_restart(self):
        self.db.commit_claim(self.begin().claim_id)
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset({1}))
        self.assertEqual(self.begin().status, BeginStatus.ALREADY_CLAIMED)

    def test_recover_pending_fails_closed(self):
        self.begin(day=5, name="Crashy")
        self.db.close()                                    # simulasi crash sebelum commit
        self.db = Database(self.path)
        rec = self.db.recover_pending()
        self.assertEqual([(r["player_name"], r["day"]) for r in rec], [("Crashy", 5)])
        self.assertEqual(self.begin(day=5).status, BeginStatus.ALREADY_CLAIMED)
        self.assertEqual(self.db.recover_pending(), [])

    def test_sql_injection_is_inert(self):
        evil = "Robert'); DROP TABLE claims;--"
        self.db.commit_claim(self.begin(name=evil).claim_id)
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset({1}))
        self.db.upsert_player(U1, evil)
        self.assertEqual(self.db.lookup_player(evil), (U1, evil))

    def test_newer_schema_refused(self):
        self.db._conn.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        with self.assertRaises(DatabaseError):
            Database(self.path)


class Admin(Base):
    def test_reset_day_and_all(self):
        for d in (1, 2, 3):
            self.db.commit_claim(self.begin(day=d).claim_id)
        self.begin(uuid=U2, day=1)
        self.assertEqual(self.db.reset_day(U1, Y, M, 2), 1)
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset({1, 3}))
        self.assertEqual(self.db.reset_all(U1, Y, M), 2)
        self.assertEqual(self.db.get_claimed_days(U1, Y, M), frozenset())
        self.assertEqual(self.db.get_claimed_days(U2, Y, M), frozenset({1}))   # pemain lain aman
        self.assertEqual(self.begin(day=2).status, BeginStatus.OK)             # bisa klaim lagi

    def test_player_lookup(self):
        self.db.upsert_player(U1, "Steve")
        self.assertEqual(self.db.lookup_player("sTeVe"), (U1, "Steve"))
        self.db.upsert_player(U1, "SteveNew")                                  # ganti nama
        self.assertIsNone(self.db.lookup_player("Steve"))
        self.assertEqual(self.db.lookup_player("stevenew"), (U1, "SteveNew"))
        self.assertIsNone(self.db.lookup_player("Nobody"))


class IpLimits(Base):
    def test_scope_day(self):
        ip = "203.0.113.5"
        for u in (U1, U2):
            self.assertEqual(self.begin(uuid=u, ip=ip, limit=2).status, BeginStatus.OK)
        self.assertEqual(self.begin(uuid=U3, ip=ip, limit=2).status, BeginStatus.IP_LIMIT)
        self.assertEqual(self.begin(uuid=U3, day=2, ip=ip, limit=2).status, BeginStatus.OK)  # hari lain
        self.assertEqual(self.begin(uuid=U3, ip="203.0.113.6", limit=2).status, BeginStatus.OK)

    def test_account_already_counted_is_not_blocked(self):
        ip = "203.0.113.5"
        self.begin(uuid=U1, ip=ip, limit=2); self.begin(uuid=U2, ip=ip, limit=2)
        self.assertEqual(self.begin(uuid=U1, day=1, ip=ip, limit=2).status, BeginStatus.IN_PROGRESS)

    def test_pending_counts_toward_limit(self):
        ip = "203.0.113.5"
        self.begin(uuid=U1, ip=ip, limit=1)                                   # masih pending
        self.assertEqual(self.begin(uuid=U2, ip=ip, limit=1).status, BeginStatus.IP_LIMIT)

    def test_cancel_frees_ip_slot(self):
        ip = "203.0.113.5"
        r = self.begin(uuid=U1, ip=ip, limit=1)
        self.db.cancel_claim(r.claim_id)
        self.assertEqual(self.begin(uuid=U2, ip=ip, limit=1).status, BeginStatus.OK)

    def test_scope_period(self):
        ip = "203.0.113.5"
        self.begin(uuid=U1, day=1, ip=ip, limit=2, scope="period")
        self.begin(uuid=U2, day=2, ip=ip, limit=2, scope="period")
        self.assertEqual(self.begin(uuid=U3, day=3, ip=ip, limit=2, scope="period").status,
                         BeginStatus.IP_LIMIT)
        # akun yang sudah terhitung tetap boleh klaim hari lain
        self.assertEqual(self.begin(uuid=U1, day=4, ip=ip, limit=2, scope="period").status,
                         BeginStatus.OK)

    def test_scope_total(self):
        ip = "203.0.113.5"
        for d in (1, 2, 3):
            self.assertEqual(self.begin(uuid=U1, day=d, ip=ip, limit=3, scope="total").status,
                             BeginStatus.OK)
        self.assertEqual(self.begin(uuid=U2, day=4, ip=ip, limit=3, scope="total").status,
                         BeginStatus.IP_LIMIT)

    def test_disabled_or_no_ip_never_blocks(self):
        for u in (U1, U2, U3, U4):
            self.assertEqual(self.begin(uuid=u, ip="203.0.113.5", limit=-1).status, BeginStatus.OK)
        for u in ("a", "b", "c", "d"):
            self.assertEqual(self.begin(uuid=u, day=2, ip=None, limit=1).status, BeginStatus.OK)

    def test_raw_ip_never_stored(self):
        ip = "198.51.100.77"
        self.db.commit_claim(self.begin(ip=ip, limit=3).claim_id)
        self.db._conn.execute("PRAGMA wal_checkpoint(FULL)")
        blob = b"".join(p.read_bytes() for p in self.path.parent.glob("advent.db*"))
        self.assertNotIn(ip.encode(), blob)
        h = self.db._conn.execute("SELECT ip_hash FROM claims").fetchone()[0]
        self.assertEqual(len(h), 64)

    def test_hash_is_salted_per_database(self):
        other = Database(Path(self.tmp.name) / "other.db")
        try:
            self.assertNotEqual(self.db._hash_ip("203.0.113.5"), other._hash_ip("203.0.113.5"))
        finally:
            other.close()


class Races(unittest.TestCase):
    def test_many_connections_one_winner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.db"
            Database(path).close()                       # inisialisasi skema lebih dulu
            out, barrier = [], threading.Barrier(12)

            def work():
                db = Database(path)
                barrier.wait()
                out.append(db.begin_claim(U1, "Steve", Y, M, 7, "2026-12-07").status)
                db.close()

            ts = [threading.Thread(target=work) for _ in range(12)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(out.count(BeginStatus.OK), 1)
            self.assertEqual(len(out), 12)

    def test_ip_limit_not_exceeded_under_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.db"
            Database(path).close()
            out, barrier = [], threading.Barrier(10)

            def work(i):
                db = Database(path)
                barrier.wait()
                out.append(db.begin_claim(f"u{i}", f"P{i}", Y, M, 1, "2026-12-01",
                                          "203.0.113.9", 3, "day").status)
                db.close()

            ts = [threading.Thread(target=work, args=(i,)) for i in range(10)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(out.count(BeginStatus.OK), 3)
            self.assertEqual(out.count(BeginStatus.IP_LIMIT), 7)


class AsyncLayer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = FakeLogger()
        self.adb = AsyncDatabase(Path(self.tmp.name) / "a.db", self.log)
        self.adb.start()

    def tearDown(self):
        self.adb.stop()
        self.tmp.cleanup()

    def test_callbacks_only_run_on_drain_in_caller_thread(self):
        seen = []
        self.adb.submit(lambda db: 41 + 1, lambda r, e: seen.append((r, e, threading.current_thread())))
        import time; time.sleep(0.2)
        self.assertEqual(seen, [])                          # worker tidak memanggil callback
        self.adb.drain()
        self.assertEqual(seen, [(42, None, threading.current_thread())])

    def test_fifo_and_error_propagation(self):
        order = []
        for i in range(5):
            self.adb.submit(lambda db, i=i: i, lambda r, e: order.append(r))
        errs = []
        self.adb.submit(lambda db: 1 / 0, lambda r, e: errs.append(e))
        self.assertTrue(self.adb.flush())
        self.assertEqual(order, [0, 1, 2, 3, 4])
        self.assertIsInstance(errs[0], ZeroDivisionError)

    def test_error_without_callback_is_logged(self):
        self.adb.submit(lambda db: 1 / 0)
        self.adb.flush()
        self.assertTrue(any(l == "error" for l, _ in self.log.lines))

    def test_raising_callback_does_not_break_drain(self):
        ok = []
        self.adb.submit(lambda db: 1, lambda r, e: 1 / 0)
        self.adb.submit(lambda db: 2, lambda r, e: ok.append(r))
        self.adb.flush()
        self.assertEqual(ok, [2])

    def test_full_claim_flow_with_followup_and_flush_on_stop(self):
        results = []

        def after_begin(res, err):
            results.append(res.status)
            if res.status == BeginStatus.OK:     # follow-up dari dalam callback
                self.adb.submit(lambda db: db.commit_claim(res.claim_id),
                                lambda ok, e: results.append(("committed", ok)))

        self.adb.submit(lambda db: db.begin_claim(U1, "S", Y, M, 1, "2026-12-01"), after_begin)
        self.adb.stop()                          # stop() harus menuntaskan follow-up
        self.assertEqual(results, [BeginStatus.OK, ("committed", True)])
        with self.assertRaises(DatabaseError):
            self.adb.submit(lambda db: 1)
        db = Database(Path(self.tmp.name) / "a.db")
        self.assertEqual(db.get_claimed_days(U1, Y, M), frozenset({1}))
        db.close()
        self.adb.start()                         # agar tearDown stop() tetap valid

    def test_concurrent_submits_single_winner(self):
        statuses, lock = [], threading.Lock()

        def cb(res, err):
            with lock:
                statuses.append(res.status)

        def work():
            self.adb.submit(lambda db: db.begin_claim(U1, "S", Y, M, 9, "2026-12-09"), cb)

        ts = [threading.Thread(target=work) for _ in range(30)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.adb.flush()
        self.assertEqual(statuses.count(BeginStatus.OK), 1)
        self.assertEqual(len(statuses), 30)

    def test_open_failure_raises(self):
        bad = AsyncDatabase(Path(self.tmp.name) / "no" / "such" / "dir" / "x.db", self.log)
        with self.assertRaises(DatabaseError):
            bad.start()


class IpNormalization(unittest.TestCase):
    def test_cases(self):
        ign = ("127.0.0.1", "::1", "localhost")
        self.assertEqual(normalize_ip("203.0.113.5", ign), "203.0.113.5")
        self.assertEqual(normalize_ip("203.0.113.5:19132", ign), "203.0.113.5")
        self.assertEqual(normalize_ip(" [2001:DB8::1]:19132 ", ign), "2001:db8::1")
        self.assertEqual(normalize_ip("::ffff:203.0.113.5", ign), "203.0.113.5")
        for bad in ("127.0.0.1", "127.0.0.1:19132", "::1", "localhost", "", "   ", None, 5,
                    "not-an-ip", "0.0.0.0"):
            self.assertIsNone(normalize_ip(bad, ign), bad)

    def test_config_scope_validation(self):
        res = validate_config({"calendar": {"ip-limit-scope": "weird",
                                            "ip-limit-ignored-addresses": "x"}})
        self.assertEqual(res.config.calendar.ip_limit_scope, "day")
        self.assertEqual(len(res.errors), 2)
        ok = validate_config({"calendar": {"ip-limit-scope": "period"}})
        self.assertEqual(ok.config.calendar.ip_limit_scope, "period")


if __name__ == "__main__":
    unittest.main()
