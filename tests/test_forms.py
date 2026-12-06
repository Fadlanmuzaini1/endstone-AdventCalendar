import conftest  # noqa: F401
import unittest
from datetime import datetime, timedelta, timezone

from endstone_advent_calendar.calendar_manager import CalendarManager
from endstone_advent_calendar.config_validator import validate_config
from endstone_advent_calendar.form_manager import BTN_BACK, BTN_CLAIM, FormManager
from endstone_advent_calendar.reward_manager import RewardManager
from endstone_advent_calendar.utils import format_date_id
from fakes import FakeLogger, FakeServer, RecordingPlayer

WIB = timezone(timedelta(hours=7))


class Actions:
    def __init__(self):
        self.calls = []

    def open_calendar(self, player, preview=False): self.calls.append(("calendar", preview))
    def open_day(self, player, day, preview=False): self.calls.append(("day", day, preview))
    def claim(self, player, day): self.calls.append(("claim", day))


def setup(today, days=24, numbers=True, allow=0, rewards=None):
    raw = {"calendar": {"year": 2026, "month": 12, "days": days, "allow-expired-claims": allow},
           "settings": {"display-numbers-on-gifts": numbers},
           "rewards": rewards if rewards is not None else {
               "1": {"type": "item", "items": [{"identifier": "minecraft:diamond", "amount": 10}]},
               "2": {"type": "command", "name": "16 Emerald", "commands": ["secret-admin-cmd"]},
               "3": {"type": "item", "items": [{"identifier": "minecraft:emerald", "amount": 5}]},
               "5": {"type": "item", "items": [{"identifier": "minecraft:cake", "amount": 1}]}}}
    res = validate_config(raw)
    assert not res.errors, res.errors
    cal = CalendarManager(res.config.calendar, clock=lambda: today.astimezone(timezone.utc))
    log = FakeLogger()
    rm = RewardManager(FakeServer(), log)
    rm.refresh(res.config)
    actions = Actions()
    return FormManager(cal, rm, lambda: res.config, actions, log), actions, log


def on(day, month=12):
    return datetime(2026, month, day, 10, 0, tzinfo=WIB)


class CalendarForm(unittest.TestCase):
    def test_24_and_25_buttons(self):
        self.assertEqual(len(setup(on(3))[0].build_calendar(set()).buttons), 24)
        self.assertEqual(len(setup(on(3), days=25)[0].build_calendar(set()).buttons), 25)

    def test_button_text_has_number_status_and_reward(self):
        fm, *_ = setup(on(3))
        f = fm.build_calendar({1})
        t = [b[0] for b in f.buttons]
        self.assertIn("[1] Hadiah Hari 1", t[0]); self.assertIn("Sudah diklaim", t[0])
        self.assertIn("10x Diamond", t[0])
        self.assertIn("Kedaluwarsa", t[1])                 # hari 2 lewat, window 0
        self.assertIn("Tersedia", t[2]); self.assertIn("5x Emerald", t[2])
        self.assertIn("Belum tersedia", t[4])              # hari 5, masa depan
        self.assertIn("Belum diatur", t[3])                # hari 4 tanpa reward

    def test_missed_window(self):
        fm, *_ = setup(on(5), allow=3)
        t = [b[0] for b in fm.build_calendar(set()).buttons]
        self.assertIn("Terlewat", t[2])                    # hari 3
        self.assertIn("16 Emerald", t[1])                  # nama hadiah command

    def test_numbers_can_be_hidden(self):
        fm, *_ = setup(on(3), numbers=False)
        self.assertNotIn("[1]", fm.build_calendar(set()).buttons[0][0])

    def test_before_month_everything_locked_and_header_says_when(self):
        fm, *_ = setup(on(30, month=11))
        f = fm.build_calendar(set())
        self.assertIn("1 Desember 2026", f.content)
        self.assertTrue(all("Belum tersedia" in b[0] or "Belum diatur" in b[0] for b in f.buttons))

    def test_counter_and_preview_banner(self):
        fm, *_ = setup(on(3))
        self.assertIn("§f2/24", fm.build_calendar({1, 3}).content)
        pv = fm.build_calendar({1, 3}, preview=True)
        self.assertIn("PREVIEW", pv.content)
        self.assertIn("Tersedia", pv.buttons[2][0])        # preview mengabaikan klaim pemain

    def test_click_routes_to_open_day_with_correct_day(self):
        fm, actions, _ = setup(on(3))
        p = RecordingPlayer()
        f = fm.build_calendar(set())
        f.click(6, p)
        self.assertEqual(actions.calls, [("day", 7, False)])

    def test_show_calendar_sends_form(self):
        fm, *_ = setup(on(3))
        p = RecordingPlayer()
        fm.show_calendar(p, set())
        self.assertEqual(len(p.forms), 1)


class DetailForm(unittest.TestCase):
    def buttons(self, form):
        return [b[0] for b in form.buttons]

    def test_available_has_claim_button_that_calls_claim(self):
        fm, actions, _ = setup(on(3))
        f = fm.build_day_detail(3, set())
        self.assertEqual(self.buttons(f), [BTN_CLAIM, BTN_BACK])
        f.click(0, RecordingPlayer())
        self.assertEqual(actions.calls, [("claim", 3)])

    def test_back_button_returns_to_calendar(self):
        fm, actions, _ = setup(on(3))
        fm.build_day_detail(3, set()).click(1, RecordingPlayer())
        self.assertEqual(actions.calls, [("calendar", False)])

    def test_no_claim_button_for_claimed_locked_expired_noreward(self):
        fm, *_ = setup(on(3))
        for day, claimed in ((3, {3}), (5, set()), (2, set()), (4, set())):
            self.assertEqual(self.buttons(fm.build_day_detail(day, claimed)), [BTN_BACK], day)

    def test_missed_in_window_can_claim(self):
        fm, *_ = setup(on(5), allow=3)
        f = fm.build_day_detail(3, set())
        self.assertIn(BTN_CLAIM, self.buttons(f))
        self.assertIn("Terlewat 2 hari", f.content)

    def test_preview_never_offers_claim(self):
        fm, *_ = setup(on(3))
        f = fm.build_day_detail(3, set(), preview=True)
        self.assertEqual(self.buttons(f), [BTN_BACK])
        fm.build_day_detail(3, set(), preview=True).click(0, RecordingPlayer())

    def test_command_text_is_never_shown(self):
        fm, *_ = setup(on(3))
        f = fm.build_day_detail(2, set(), preview=True)
        self.assertNotIn("secret-admin-cmd", f.content)
        self.assertIn("16 Emerald", f.content)

    def test_locked_shows_unlock_date(self):
        fm, *_ = setup(on(3))
        self.assertIn("5 Desember 2026", fm.build_day_detail(5, set()).content)


class ResultAndSafety(unittest.TestCase):
    def test_result_form_buttons(self):
        fm, actions, _ = setup(on(3))
        f = fm.build_result("§aBerhasil")
        self.assertEqual([b[0] for b in f.buttons], [BTN_BACK, "Tutup"])
        f.click(0, RecordingPlayer())
        self.assertEqual(actions.calls, [("calendar", False)])

    def test_callback_errors_are_contained(self):
        fm, actions, log = setup(on(3))
        def boom(*a, **k): raise RuntimeError("x")
        actions.claim = boom
        fm.build_day_detail(3, set()).click(0, RecordingPlayer())   # tidak boleh melempar
        self.assertTrue(any(l == "error" for l, _ in log.lines))

    def test_date_format_is_locale_independent(self):
        self.assertEqual(format_date_id(datetime(2026, 12, 1)), "1 Desember 2026")
        self.assertEqual(format_date_id(datetime(2026, 8, 17)), "17 Agustus 2026")


if __name__ == "__main__":
    unittest.main()
