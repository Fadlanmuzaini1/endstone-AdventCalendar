import conftest  # noqa: F401
import unittest

from endstone_advent_calendar.command_manager import (
    ADMIN_PERMISSION, COMMANDS, PERMISSIONS, CommandManager, ParseError,
    is_admin, parse_day, parse_player_name, tokenize,
)
from fakes import FakeLogger


class Sender:
    def __init__(self, admin=False):
        self.admin, self.out = admin, []

    def send_message(self, m): self.out.append(m)
    def has_permission(self, name): return self.admin and name == ADMIN_PERMISSION
    def text(self): return "\n".join(self.out)


class PlayerSender(Sender):
    unique_id = "uuid-1"
    def send_form(self, form): pass


class ConsoleSender(Sender):
    def __init__(self, level=2, admin=False):
        super().__init__(admin)
        self.permission_level = level


class Actions:
    def __init__(self):
        self.calls = []
    def open_calendar(self, p, preview=False): self.calls.append(("open_calendar", preview))
    def admin_reload(self, s): self.calls.append(("reload",))
    def admin_open(self, s, t): self.calls.append(("open", t))
    def admin_reset(self, s, t, d): self.calls.append(("reset", t, d))
    def admin_claim(self, s, t, d): self.calls.append(("claim", t, d))


def make(days=24):
    a, log = Actions(), FakeLogger()
    msgs = {"prefix": "[A]", "no-permission": "NOPERM", "unknown-command": "UNKNOWN"}
    return CommandManager(a, lambda: msgs, lambda: days, log), a, log


def run(cm, sender, *args):
    assert cm.handle(sender, list(args)) is True
    return sender


class Tokenizer(unittest.TestCase):
    def test_basic_and_quotes(self):
        self.assertEqual(tokenize(["admin reset Steve 5"]), ["admin", "reset", "Steve", "5"])
        self.assertEqual(tokenize(['admin reset "Alex 7" 5']), ["admin", "reset", "Alex 7", "5"])
        self.assertEqual(tokenize(["admin", "open", "Steve"]), ["admin", "open", "Steve"])
        self.assertEqual(tokenize([]), [])
        self.assertEqual(tokenize(["   "]), [])
        self.assertEqual(tokenize(['""']), [""])

    def test_unbalanced_and_too_long(self):
        with self.assertRaises(ParseError):
            tokenize(['admin open "Alex'])
        with self.assertRaises(ParseError):
            tokenize(["a" * 5000])

    def test_parse_day_is_strict(self):
        self.assertEqual(parse_day("7", 24), 7)
        for bad in ("0", "25", "-1", "+5", "1.0", "1e1", "٣", "１２", "", " 5", "5 ", "0007x", "1000", "abc"):
            self.assertIsNone(parse_day(bad, 24), bad)
        self.assertEqual(parse_day("25", 25), 25)
        self.assertIsNone(parse_day("26", 25))

    def test_parse_player_name(self):
        self.assertEqual(parse_player_name(["Alex", "7"]), "Alex 7")
        for bad in ([], [""], ["@a"], ["@p"], ["x;y"], ['a"b'], ["a" * 40]):
            self.assertIsNone(parse_player_name(bad), bad)


class PlayerCommands(unittest.TestCase):
    def test_open_and_help(self):
        cm, a, _ = make()
        run(cm, PlayerSender())
        self.assertEqual(a.calls, [("open_calendar", False)])
        s = run(cm, PlayerSender(), "help")
        self.assertIn("/adventcalendar help", s.text())
        self.assertNotIn("Admin:", s.text())
        self.assertIn("Admin:", run(cm, PlayerSender(admin=True), "HELP").text())

    def test_console_cannot_open_calendar(self):
        cm, a, _ = make()
        s = run(cm, ConsoleSender())
        self.assertEqual(a.calls, [])
        self.assertIn("hanya bisa dipakai oleh pemain", s.text())

    def test_unknown_subcommand(self):
        cm, a, _ = make()
        self.assertIn("UNKNOWN", run(cm, PlayerSender(), "foo").text())
        self.assertIn("UNKNOWN", run(cm, PlayerSender(), "help", "me").text())
        self.assertEqual(a.calls, [])

    def test_prefix_is_prepended(self):
        cm, *_ = make()
        self.assertTrue(run(cm, PlayerSender(), "foo").out[0].startswith("[A] "))


class Authorization(unittest.TestCase):
    ATTEMPTS = [("admin",), ("admin", "reload"), ("admin", "open", "Steve"),
                ("admin", "reset", "Steve", "5"), ("admin", "reset", "Steve", "all"),
                ("admin", "claim", "Steve", "5"), ("admin", "preview"), ("ADMIN", "Reload"),
                ("admin", "bogus"), ("admin reload",), ("admin", "reset", "x", "99")]

    def test_non_admin_player_is_denied_everything_and_nothing_is_called(self):
        for attempt in self.ATTEMPTS:
            cm, a, _ = make()
            s = run(cm, PlayerSender(admin=False), *attempt)
            self.assertEqual(a.calls, [], attempt)
            self.assertEqual(s.out, ["[A] NOPERM"], attempt)       # tidak membocorkan detail usage

    def test_permission_check_failure_denies(self):
        class Broken(PlayerSender):
            def has_permission(self, name): raise RuntimeError("x")
        cm, a, _ = make()
        run(cm, Broken(), "admin", "reload")
        self.assertEqual(a.calls, [])

    def test_is_admin_variants(self):
        self.assertTrue(is_admin(PlayerSender(admin=True)))
        self.assertFalse(is_admin(PlayerSender(admin=False)))
        self.assertTrue(is_admin(ConsoleSender(level=2)))
        self.assertFalse(is_admin(ConsoleSender(level=0)))
        self.assertFalse(is_admin(ConsoleSender(level=None)))
        # player biasa tidak pernah lolos lewat jalur 'level'
        p = PlayerSender(); p.permission_level = 2
        self.assertFalse(is_admin(p))

    def test_player_name_in_args_cannot_grant_admin(self):
        cm, a, _ = make()
        run(cm, PlayerSender(), "admin", "reload", "OP")
        run(cm, PlayerSender(), "admin reload --force")
        self.assertEqual(a.calls, [])


class AdminCommands(unittest.TestCase):
    def go(self, *args, days=24, sender=None):
        cm, a, log = make(days)
        s = run(cm, sender or PlayerSender(admin=True), *args)
        return a.calls, s, log

    def test_admin_help(self):
        calls, s, _ = self.go("admin")
        self.assertEqual(calls, [])
        self.assertIn("admin reload", s.text())
        self.assertIn("admin reset", s.text())

    def test_reload_preview(self):
        self.assertEqual(self.go("admin", "reload")[0], [("reload",)])
        self.assertEqual(self.go("admin", "preview")[0], [("open_calendar", True)])
        self.assertEqual(self.go("admin", "reload", sender=ConsoleSender(2))[0], [("reload",)])

    def test_preview_from_console_rejected(self):
        calls, s, _ = self.go("admin", "preview", sender=ConsoleSender(2))
        self.assertEqual(calls, [])
        self.assertIn("hanya bisa dipakai oleh pemain", s.text())

    def test_open_variants(self):
        for args in (("admin", "open", "Alex 7"), ("admin open \"Alex 7\"",), ("admin", "open", "Alex", "7"),
                     ("admin open Alex 7",)):
            self.assertEqual(self.go(*args)[0], [("open", "Alex 7")], args)

    def test_reset_day_and_all_with_spaced_names(self):
        self.assertEqual(self.go("admin", "reset", "Steve", "5")[0], [("reset", "Steve", 5)])
        self.assertEqual(self.go("admin", "reset", "Steve", "ALL")[0], [("reset", "Steve", None)])
        self.assertEqual(self.go('admin reset "Alex 7" 5')[0], [("reset", "Alex 7", 5)])
        self.assertEqual(self.go("admin reset Alex 7 all")[0], [("reset", "Alex 7", None)])
        self.assertEqual(self.go("admin reset Alex 7 12")[0], [("reset", "Alex 7", 12)])

    def test_claim(self):
        self.assertEqual(self.go("admin", "claim", "Steve", "24")[0], [("claim", "Steve", 24)])
        self.assertEqual(self.go("admin", "claim", "Steve", "25", days=25)[0], [("claim", "Steve", 25)])

    def test_invalid_days_never_reach_actions(self):
        for bad in ("0", "25", "-3", "abc", "5.5", "+5", "１２", "99999"):
            for sub in ("reset", "claim"):
                calls, s, _ = self.go("admin", sub, "Steve", bad)
                self.assertEqual(calls, [], (sub, bad))
                self.assertIn("1-24", s.text())

    def test_invalid_names_never_reach_actions(self):
        for name in ("@a", "@e[type=player]", "x;y", 'a"b', "a" * 40):
            for args in (("admin", "open", name), ("admin", "reset", name, "1"), ("admin", "claim", name, "1")):
                calls, s, _ = self.go(*args)
                self.assertEqual(calls, [], args)
                self.assertTrue("Pemakaian" in s.text() or "kutip" in s.text(), (args, s.text()))

    def test_wrong_arity_shows_usage(self):
        for args in (("admin", "open"), ("admin", "reset", "Steve"), ("admin", "claim", "Steve"),
                     ("admin", "reload", "x"), ("admin", "preview", "x"), ("admin", "reset")):
            calls, s, _ = self.go(*args)
            self.assertEqual(calls, [], args)
            self.assertIn("Pemakaian", s.text(), args)

    def test_unknown_admin_subcommand(self):
        calls, s, _ = self.go("admin", "nuke")
        self.assertEqual(calls, [])
        self.assertIn("tidak dikenal", s.text())

    def test_unbalanced_quote_reports_error(self):
        calls, s, _ = self.go('admin open "Alex')
        self.assertEqual(calls, [])
        self.assertIn("kutip", s.text())

    def test_action_exception_is_contained(self):
        cm, a, log = make()
        def boom(*_): raise RuntimeError("db down")
        a.admin_reload = boom
        s = run(cm, PlayerSender(admin=True), "admin", "reload")
        self.assertIn("kesalahan internal", s.text())
        self.assertTrue(any(l == "error" for l, _ in log.lines))


class Definitions(unittest.TestCase):
    def test_endstone_definitions_shape(self):
        cmd = COMMANDS["adventcalendar"]
        self.assertEqual(cmd["usages"], ["/adventcalendar [args: message]"])
        self.assertIn("adventcalendar.command", cmd["permissions"])
        for perm in cmd["permissions"]:
            self.assertIn(perm, PERMISSIONS)

    def test_defaults(self):
        self.assertIs(PERMISSIONS["adventcalendar.command"]["default"], True)
        self.assertEqual(PERMISSIONS[ADMIN_PERMISSION]["default"], "op")


if __name__ == "__main__":
    unittest.main()
