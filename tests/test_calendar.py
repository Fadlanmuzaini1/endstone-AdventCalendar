import conftest  # noqa: F401  (stub endstone + sys.path)
import tomllib
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from endstone_advent_calendar.calendar_manager import (
    CalendarManager, ClaimDenial, DayStatus,
)
from endstone_advent_calendar.config_validator import CalendarSettings, validate_config
from endstone_advent_calendar.utils import apply_placeholders, safe_player_name

WIB = timezone(timedelta(hours=7))


def make(today_wib: datetime, **kw) -> CalendarManager:
    s = CalendarSettings(**{"year": 2026, "month": 12, "timezone": "Asia/Jakarta",
                            "days": 24, "allow_expired_claims": 0, "max_claims_per_ip": 3, **kw})
    return CalendarManager(s, clock=lambda: today_wib.astimezone(timezone.utc))


def dec(day, hour=12):
    return datetime(2026, 12, day, hour, 0, tzinfo=WIB)


class CalendarRules(unittest.TestCase):
    def test_before_month_not_active(self):
        c = make(datetime(2026, 11, 30, 23, 59, tzinfo=WIB))
        self.assertFalse(c.is_active())
        self.assertEqual(c.check_claim(1, False).denial, ClaimDenial.NOT_ACTIVE)
        self.assertEqual(c.status(1, False), DayStatus.LOCKED)

    def test_today_available_future_locked(self):
        c = make(dec(10))
        self.assertTrue(c.check_claim(10, False).allowed)
        self.assertEqual(c.check_claim(11, False).denial, ClaimDenial.NOT_UNLOCKED)
        self.assertEqual(c.status(11, False), DayStatus.LOCKED)

    def test_already_claimed(self):
        c = make(dec(10))
        self.assertEqual(c.check_claim(10, True).denial, ClaimDenial.ALREADY_CLAIMED)
        self.assertEqual(c.status(10, True), DayStatus.CLAIMED)

    def test_window_zero_blocks_missed(self):
        c = make(dec(10), allow_expired_claims=0)
        self.assertEqual(c.check_claim(9, False).denial, ClaimDenial.EXPIRED)
        self.assertEqual(c.status(9, False), DayStatus.EXPIRED)

    def test_window_counts_back_from_today(self):
        c = make(dec(20), allow_expired_claims=3)
        for d in (17, 18, 19, 20):
            self.assertTrue(c.check_claim(d, False).allowed, d)
        self.assertEqual(c.check_claim(16, False).denial, ClaimDenial.EXPIRED)
        self.assertEqual(c.status(18, False), DayStatus.MISSED)
        self.assertEqual(c.status(16, False), DayStatus.EXPIRED)

    def test_window_minus_one_unlimited(self):
        c = make(dec(24), allow_expired_claims=-1)
        self.assertTrue(c.check_claim(1, False).allowed)

    def test_invalid_day(self):
        c = make(dec(24))
        for d in (0, 25, -3):
            self.assertEqual(c.check_claim(d, False).denial, ClaimDenial.INVALID_DAY)
        self.assertFalse(c.check_claim(True, False).allowed)  # bool bukan hari

    def test_25_day_mode(self):
        c = make(dec(25), days=25)
        self.assertTrue(c.check_claim(25, False).allowed)
        self.assertEqual(c.todays_day(), 25)
        self.assertIsNone(make(dec(25)).todays_day())  # mode 24: tgl 25 tak ada hadiah

    def test_force_bypasses_date_not_claimed(self):
        c = make(dec(5))
        self.assertTrue(c.check_claim(20, False, force=True).allowed)
        self.assertEqual(c.check_claim(20, True, force=True).denial, ClaimDenial.ALREADY_CLAIMED)

    def test_no_reward(self):
        self.assertEqual(make(dec(5)).check_claim(5, False, has_reward=False).denial,
                         ClaimDenial.NO_REWARD)

    def test_timezone_is_calendar_tz_not_host(self):
        # 2026-12-09 18:00 UTC == 10 Des 01:00 WIB -> hari ke-10
        c = make(dec(1))
        c._clock = lambda: datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)
        self.assertEqual(c.today(), date(2026, 12, 10))
        self.assertEqual(c.todays_day(), 10)

    def test_midnight_rollover(self):
        c = make(dec(1))
        c._clock = lambda: datetime(2026, 12, 9, 16, 59, 59, tzinfo=timezone.utc)  # 23:59:59 WIB
        self.assertEqual(c.todays_day(), 9)
        c._clock = lambda: datetime(2026, 12, 9, 17, 0, 0, tzinfo=timezone.utc)    # 00:00:00 WIB
        self.assertEqual(c.todays_day(), 10)

    def test_year_zero_follows_current_year(self):
        c = make(dec(10), year=0)
        self.assertEqual(c.period(), (2026, 12))

    def test_claimable_days(self):
        c = make(dec(6), allow_expired_claims=2)
        self.assertEqual(c.claimable_days({5}), [4, 6])

    def test_period_end_after_month(self):
        c = make(datetime(2027, 1, 3, 12, tzinfo=WIB), allow_expired_claims=-1)
        self.assertTrue(c.check_claim(24, False).allowed)  # year=2026 dikunci
        self.assertIsNone(c.todays_day())


class ConfigValidation(unittest.TestCase):
    def test_default_config_is_clean(self):
        p = Path(__file__).parents[1] / "src/endstone_advent_calendar/config.toml"
        res = validate_config(tomllib.loads(p.read_text(encoding="utf-8")))
        self.assertEqual(res.errors, [])
        self.assertEqual(len(res.config.rewards), 24)       # hari 25 diabaikan (days=24)
        self.assertTrue(any("rewards.25" in w for w in res.warnings))

    def test_bad_values_fall_back(self):
        res = validate_config({"calendar": {"month": 13, "days": 30, "timezone": "Mars/Olympus",
                                            "max-claims-per-ip": 0, "allow-expired-claims": "x"}})
        self.assertEqual(res.config.calendar.month, 12)
        self.assertEqual(res.config.calendar.days, 24)
        self.assertEqual(res.config.calendar.max_claims_per_ip, -1)
        self.assertEqual(res.config.calendar.allow_expired_claims, 0)
        self.assertGreaterEqual(len(res.errors), 5)

    def test_bad_rewards_disabled(self):
        res = validate_config({"rewards": {
            "1": {"type": "item", "items": [{"identifier": "minecraft:diamond", "amount": -5}]},
            "2": {"type": "item", "items": [{"identifier": "BAD ID!", "amount": 1}]},
            "3": {"type": "item", "items": []},
            "4": {"type": "command", "commands": []},
            "5": {"type": "teleport"},
            "x": {"type": "item"},
            "6": {"type": "item", "items": [{"identifier": "diamond", "amount": 2}]},
        }})
        self.assertEqual(sorted(res.config.rewards), [6])
        self.assertEqual(res.config.rewards[6].items[0].identifier, "minecraft:diamond")
        self.assertEqual(len(res.errors), 6)

    def test_command_warnings_and_cleanup(self):
        res = validate_config({"rewards": {"1": {"type": "command",
                              "commands": ["/give %player% diamond 1", 'say "%player%" %oops%']}}})
        self.assertEqual(res.config.rewards[1].commands[0], "give %player% diamond 1")
        msgs = " ".join(res.warnings)
        self.assertIn("tanpa tanda kutip", msgs)
        self.assertIn("%oops%", msgs)

    def test_non_dict_root(self):
        self.assertTrue(validate_config(None).errors)


class Utils(unittest.TestCase):
    def test_placeholders(self):
        self.assertEqual(apply_placeholders("%prefix% hi %player% d%day% %x%",
                         player="Bob", day=3, prefix="[A]"), "[A] hi Bob d3 %x%")
        self.assertEqual(apply_placeholders("%player%"), "%player%")

    def test_safe_name(self):
        self.assertEqual(safe_player_name("Steve 123"), "Steve 123")
        for bad in ('a"b', "x\ny", "", "a" * 40, "x;y"):
            self.assertIsNone(safe_player_name(bad))


if __name__ == "__main__":
    unittest.main()
